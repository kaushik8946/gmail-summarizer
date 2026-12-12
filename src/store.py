"""Local record of which emails were summarized (references only, no bodies)."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from .imap_client import Mail

log = logging.getLogger(__name__)
STORE = Path(__file__).resolve().parent.parent / "state" / "summarized.jsonl"


def record(mails: list[Mail], digest: dict, subject: str) -> None:
    """Append one line per summarized email. Failure to write never fails the run."""
    cats = {e.get("id"): e for e in digest.get("emails", []) if isinstance(e, dict)}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)  # recreated if state/ was deleted
        with STORE.open("a", encoding="utf-8") as f:
            for m in mails:
                e = cats.get(m.id, {})
                f.write(json.dumps({
                    "message_id": m.message_id, "sender": m.sender, "subject": m.subject,
                    "email_date": m.date.isoformat(timespec="seconds"),
                    "category": e.get("category"), "action_required": bool(e.get("action_required")),
                    "digest_subject": subject, "summarized_at": now,
                }, ensure_ascii=False) + "\n")
    except Exception as ex:  # state is best-effort: never fail a run that already sent the digest
        log.warning("Could not update state/%s (%s); continuing without it", STORE.name,
                    getattr(ex, "strerror", None) or type(ex).__name__)
