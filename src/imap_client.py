"""Read-only Gmail IMAP fetch."""
from __future__ import annotations

import email
import imaplib
import socket
import ssl
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime

from bs4 import BeautifulSoup

from .attachments import read_attachment
from .errors import AppError
from .secrets_store import Secrets

log = logging.getLogger(__name__)

DIGEST_SUBJECT_PREFIX = "Gmail Digest - "
DIGEST_HEADER = "X-Gmail-Summarizer"


@dataclass
class Attachment:
    filename: str
    text: str
    status: str = "ok"
    detail: str = ""
    tried: int = 0


@dataclass
class Mail:
    id: int
    sender: str
    subject: str
    date: datetime
    body: str
    attachments: list[Attachment] = field(default_factory=list)
    message_id: str = ""
    truncated: bool = False


def _h(v: str | None) -> str:
    return str(make_header(decode_header(v))) if v else ""


def is_own_digest(msg, addr: str) -> bool:
    """True for digests this tool sent: tagged header, or (older ones) our subject prefix from our own address."""
    if msg.get(DIGEST_HEADER):
        return True
    sender = parseaddr(_h(msg["From"]))[1].lower()
    return _h(msg["Subject"]).startswith(DIGEST_SUBJECT_PREFIX) and sender == addr.lower()


def _html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "head"]):
        t.decompose()
    return soup.get_text("\n")


def _clean(t: str) -> str:
    return "\n".join(l.strip() for l in t.splitlines() if l.strip())


def _parse(msg, idx: int, cfg: dict, secrets: Secrets) -> Mail:
    sender = parseaddr(_h(msg["From"]))[1].lower()
    plain, html, atts = "", "", []
    max_bytes = cfg["max_attachment_mb"] * 1024 * 1024 if cfg["max_attachment_mb"] else None
    for part in msg.walk():
        if part.is_multipart():
            continue
        fn = _h(part.get_filename())
        ctype = part.get_content_type()
        if fn:
            data = part.get_payload(decode=True) or b""
            if max_bytes is None or len(data) <= max_bytes:
                r = read_attachment(fn, data, sender, secrets, cfg["attachment_char_limit"])
                tried = len(secrets.candidates(sender, fn)) if r.status == "protected" else 0
                atts.append(Attachment(fn, r.text, r.status, r.detail, tried))
            else:
                atts.append(Attachment(fn, "[too large, skipped]", "too_large"))
        elif ctype in ("text/plain", "text/html"):
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", "replace")
            if ctype == "text/plain":
                plain += text
            else:
                html += text
    body = _clean(plain or (_html_to_text(html) if html else ""))
    try:
        date = parsedate_to_datetime(msg["Date"]).astimezone(timezone.utc)
    except Exception:
        date = datetime.now(timezone.utc)
    return Mail(idx, sender, _h(msg["Subject"]) or "(no subject)", date,
                body[: cfg["body_char_limit"]], atts,
                _h(msg["Message-ID"]).strip(), bool(cfg["body_char_limit"]) and len(body) > cfg["body_char_limit"])


def _login_msg(raw: str) -> tuple[str, str]:
    low = raw.lower()
    if "application-specific password" in low:
        return ("Gmail requires an App Password (your normal password was rejected)",
                "Create one at https://myaccount.google.com/apppasswords (needs 2-Step Verification)")
    if "imap" in low and ("disabled" in low or "not enabled" in low):
        return ("IMAP is disabled for this Gmail account",
                "Gmail Settings -> See all settings -> Forwarding and POP/IMAP -> Enable IMAP")
    if "web login required" in low or "unlock" in low or "suspicious" in low:
        return ("Google blocked the sign-in attempt",
                "Open https://accounts.google.com/DisplayUnlockCaptcha, approve, and retry")
    if "too many" in low or "rate" in low:
        return ("Gmail is throttling logins", "Wait a few minutes and retry")
    return ("Invalid Gmail address or App Password",
            "Check GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env (16 chars, App Password, 2-Step Verification on)")


def connect(addr: str, app_password: str) -> imaplib.IMAP4_SSL:
    try:
        M = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30)
    except socket.gaierror as e:
        raise AppError("Cannot resolve imap.gmail.com (DNS failure)", "Check your internet connection") from e
    except (socket.timeout, TimeoutError) as e:
        raise AppError("Timed out connecting to imap.gmail.com:993", "A firewall may block port 993") from e
    except (ssl.SSLError, OSError) as e:
        raise AppError(f"Cannot connect to imap.gmail.com:993: {e}", "Check your network / firewall / proxy") from e
    try:
        M.login(addr, app_password)
    except imaplib.IMAP4.error as e:
        try:
            M.shutdown()
        except Exception:
            pass
        raise AppError(*_login_msg(_s(e))) from e
    return M


def fetch_recent(addr: str, app_password: str, hours: int, cfg: dict, secrets: Secrets,
                 issues: list[str] | None = None, seen: set[str] | None = None) -> list[Mail]:
    """`seen`: Message-IDs already summarized; those emails are skipped before parsing."""
    issues = issues if issues is not None else []
    seen = seen or set()
    capped = 0
    ignored = 0
    duplicates = 0
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    ignore = {s.lower() for s in cfg.get("ignore_senders", [])}
    mailbox = cfg.get("mailbox", "INBOX")
    mails: list[Mail] = []
    skipped = 0
    M = connect(addr, app_password)
    try:
        try:
            typ, info = M.select(mailbox, readonly=True)  # read-only: flags untouched
        except imaplib.IMAP4.error as e:
            raise AppError(f"Cannot open mailbox {mailbox!r}: {_s(e)}", "Check MAILBOX in .env") from e
        if typ != "OK":
            raise AppError(f"Cannot open mailbox {mailbox!r}: {_s(info)}",
                           "Check MAILBOX in .env (Gmail labels use e.g. \"[Gmail]/All Mail\")")
        day = (since - timedelta(days=1)).strftime("%d-%b-%Y")  # SINCE is date-granular
        typ, data = M.search(None, "SINCE", day)
        if typ != "OK":
            raise AppError(f"Mailbox search failed: {_s(data)}")
        ids = data[0].split() if data and data[0] else []
        for i, num in enumerate(reversed(ids)):  # newest first
            if cfg["max_emails"] and len(mails) >= cfg["max_emails"]:
                capped = len(ids) - i
                break
            try:
                typ, d = M.fetch(num, "(BODY.PEEK[])")
                if typ != "OK" or not d or not isinstance(d[0], tuple):
                    raise ValueError("empty fetch response")
                msg = email.message_from_bytes(d[0][1])
                if is_own_digest(msg, addr):   # never summarize previous summary mails
                    ignored += 1
                    continue
                if seen and _h(msg["Message-ID"]).strip() in seen:   # already in an earlier digest
                    duplicates += 1
                    continue
                m = _parse(msg, len(mails) + 1, cfg, secrets)
            except (imaplib.IMAP4.abort, socket.timeout, TimeoutError, ConnectionError):
                raise
            except Exception as e:  # one bad email must not kill the run
                skipped += 1
                log.warning("skipped message %s: %s: %s", num.decode(), type(e).__name__, e)
                issues.append(f"Message #{num.decode()} could not be read and was skipped ({type(e).__name__}).")
                continue
            if m.date < since or m.sender in ignore:
                continue
            mails.append(m)
    except (imaplib.IMAP4.abort, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
        if isinstance(e, AppError):
            raise
        raise AppError(f"Connection to Gmail was lost: {_s(e)}", "Retry; check your network") from e
    finally:
        try:
            M.logout()
        except Exception:
            pass
    if ignored:
        log.info("ignored %d previous digest email(s)", ignored)
    if duplicates:
        log.info("skipped %d email(s) already summarized in earlier digests", duplicates)
    if capped:
        issues.append(f"Reached MAX_EMAILS={cfg['max_emails']}: up to {capped} older message(s) in the window were "
                      "not processed. Raise MAX_EMAILS in .env or use --max-emails.")
    if skipped:
        log.warning("%d message(s) could not be parsed and were skipped", skipped)
    log.info("fetched %d emails", len(mails))
    return mails


def _s(x) -> str:
    if isinstance(x, BaseException):
        x = x.args[0] if x.args else ""
    if isinstance(x, (list, tuple)):
        x = b" ".join(i if isinstance(i, bytes) else str(i).encode() for i in x)
    return x.decode("utf-8", "replace") if isinstance(x, bytes) else str(x)
