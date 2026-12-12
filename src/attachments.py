"""Extract text from email attachments, unlocking protected files with secrets."""
from __future__ import annotations

import io
import logging
import zipfile
from dataclasses import dataclass

from .secrets_store import Secrets

log = logging.getLogger(__name__)

PROTECTED_TEXT = "[password-protected attachment: could not be opened]"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico")


@dataclass
class Extract:
    text: str = ""
    status: str = "ok"   # ok | protected | unreadable | empty | unsupported
    detail: str = ""


class _Protected(Exception):
    pass


def _pdf(data: bytes, pwds: list[str]) -> str:
    from pypdf import PdfReader

    r = PdfReader(io.BytesIO(data))
    if r.is_encrypted:
        for p in [""] + pwds:
            if r.decrypt(p):
                break
        else:
            raise _Protected
    return "\n".join((pg.extract_text() or "") for pg in r.pages)


def _office(data: bytes, pwds: list[str]) -> str:
    import msoffcrypto

    f = msoffcrypto.OfficeFile(io.BytesIO(data))
    if f.is_encrypted():
        for p in pwds:
            try:
                f.load_key(password=p)
                out = io.BytesIO()
                f.decrypt(out)
                data = out.getvalue()
                break
            except Exception:
                f = msoffcrypto.OfficeFile(io.BytesIO(data))
        else:
            raise _Protected
    return _ooxml_text(data)


def _ooxml_text(data: bytes) -> str:
    from bs4 import BeautifulSoup

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        parts = [n for n in z.namelist() if n.endswith(".xml") and (
            n.startswith(("word/document", "xl/sharedStrings", "xl/worksheets/", "ppt/slides/slide")))]
        return " ".join(BeautifulSoup(z.read(n), "html.parser").get_text(" ") for n in parts)


def _zip(data: bytes, pwds: list[str], limit: int, depth: int) -> str:
    import pyzipper

    out: list[str] = []
    with pyzipper.AESZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if not n.endswith("/")][:10]
        pw = None
        if any(i.flag_bits & 1 for i in z.infolist()):
            for p in pwds:
                try:
                    z.read(names[0], pwd=p.encode())
                    pw = p.encode()
                    break
                except Exception:
                    continue
            else:
                raise _Protected
        for n in names:
            r = extract(n, z.read(n, pwd=pw), pwds, limit, depth + 1)
            if r.status == "protected":
                raise _Protected
            if r.text:
                out.append(f"[{n}]\n{r.text}")
    return "\n".join(out)


def extract(filename: str, data: bytes, pwds: list[str], limit: int, depth: int = 0) -> Extract:
    name = filename.lower()
    try:
        if name.endswith(".pdf"):
            text = _pdf(data, pwds)
        elif name.endswith((".docx", ".xlsx", ".pptx")):
            text = _office(data, pwds)
        elif name.endswith(".zip") and depth < 2:
            text = _zip(data, pwds, limit, depth)
        elif name.endswith((".txt", ".csv", ".md", ".html", ".htm")):
            text = data.decode("utf-8", "replace")
        else:
            return Extract("", "unsupported")
    except _Protected:
        return Extract(PROTECTED_TEXT, "protected")
    except Exception as e:  # corrupt file, unsupported encryption, etc.
        log.warning("attachment %s: %s", filename, e)
        return Extract(f"[attachment could not be read: {type(e).__name__}]", "unreadable", f"{type(e).__name__}: {e}")
    text = " ".join(text.split())
    if not text:
        return Extract("", "empty")
    return Extract(text[:limit])


def read_attachment(filename: str, data: bytes, sender: str, secrets: Secrets, limit: int) -> Extract:
    return extract(filename, data, secrets.candidates(sender, filename), limit)
