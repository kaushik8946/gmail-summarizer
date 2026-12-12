"""Build the 'Challenges' list shown in the digest email."""
from __future__ import annotations

from .attachments import IMAGE_EXT
from .imap_client import Mail
from .secrets_store import Secrets


def collect(mails: list[Mail], digest: dict, secrets: Secrets, cfg: dict) -> list[str]:
    out: list[str] = []
    for m in mails:
        for a in m.attachments:
            who = f'"{a.filename}" (email "{m.subject}" from {m.sender})'
            if a.status == "protected":
                if a.tried:
                    out.append(f"Password not found for {who}: tried {a.tried} password(s) from secrets.yaml. "
                               f"Add the right pattern, e.g. a sender_rules entry matching {m.sender}.")
                else:
                    out.append(f"Could not open password-protected {who}: no passwords configured. "
                               "Fill in secrets.yaml (profile + templates).")
            elif a.status == "too_large":
                out.append(f"Skipped {who}: larger than {cfg['max_attachment_mb']} MB (MAX_ATTACHMENT_MB in .env).")
            elif a.status == "unreadable":
                out.append(f"Could not read {who}: {a.detail or 'corrupt or unsupported encryption'}.")
            elif a.status == "empty":
                out.append(f"No text found in {who}; it may be a scanned or image-only file.")
            elif a.status == "unsupported" and not a.filename.lower().endswith(IMAGE_EXT):
                out.append(f"Attachment type not supported, content not read: {who}.")
    truncated = sum(1 for m in mails if m.truncated)
    if truncated:
        out.append(f"{truncated} long email(s) were truncated to {cfg['body_char_limit']} characters "
                   "before summarizing. Raise BODY_CHAR_LIMIT in .env to include more (uses more tokens).")
    seen = {e.get("id") for e in digest.get("emails", []) if isinstance(e, dict)}
    missed = [m for m in mails if m.id not in seen]
    if missed:
        out.append(f"The model did not summarize {len(missed)} email(s); listed as Uncategorized: "
                   + "; ".join(f'"{m.subject}"' for m in missed[:5]) + ("..." if len(missed) > 5 else "") + ".")
    return out
