"""Local record of which emails were summarized (references only, no bodies)."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from .imap_client import Mail

log = logging.getLogger(__name__)
STORE = Path(__file__).resolve().parent.parent / "state" / "summarized.jsonl"


def load_seen(account: str = "", include_legacy: bool = True) -> set[str]:
    """Message-IDs already summarized and sent for `account`. Missing or damaged state never fails a run.

    The same email delivered to two of your accounts has one Message-ID, so records are kept per account.
    Records written before multi-account support have no `account` field; they belong to the primary account
    (`include_legacy=True`).
    """
    want = account.strip().lower()
    seen: set[str] = set()
    try:
        with STORE.open(encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    mid, owner = rec.get("message_id"), str(rec.get("account") or "").strip().lower()
                except (ValueError, AttributeError):   # skip a damaged line, keep the rest
                    continue
                if owner != want and not (include_legacy and not owner):
                    continue
                if isinstance(mid, str) and mid.strip():
                    seen.add(mid.strip())
    except FileNotFoundError:
        pass
    except OSError as ex:
        log.warning("Could not read state/%s (%s); duplicates are possible this run", STORE.name,
                    ex.strerror or type(ex).__name__)
    return seen


def record(mails: list[Mail], digest: dict, subject: str, account: str = "") -> None:
    """Append one line per summarized email. Failure to write never fails the run."""
    cats = {e.get("id"): e for e in digest.get("emails", []) if isinstance(e, dict)}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)  # recreated if state/ was deleted
        with STORE.open("a", encoding="utf-8") as f:
            for m in mails:
                e = cats.get(m.id, {})
                f.write(json.dumps({
                    "account": account, "message_id": m.message_id, "sender": m.sender, "subject": m.subject,
                    "email_date": m.date.isoformat(timespec="seconds"),
                    "category": e.get("category"), "action_required": bool(e.get("action_required")),
                    "digest_subject": subject, "summarized_at": now,
                }, ensure_ascii=False) + "\n")
    except Exception as ex:  # state is best-effort: never fail a run that already sent the digest
        log.warning("Could not update state/%s (%s); continuing without it", STORE.name,
                    getattr(ex, "strerror", None) or type(ex).__name__)
