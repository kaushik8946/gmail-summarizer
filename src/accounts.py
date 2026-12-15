"""Gmail accounts: the primary account (GMAIL_ADDRESS) plus optional numbered extras (GMAIL_ADDRESS_2, ...)."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from .errors import AppError

log = logging.getLogger(__name__)

PLACEHOLDERS = {"you@gmail.com", "abcdefghijklmnop", "second@gmail.com"}
_SLOT_VAR = re.compile(r"^(?:GMAIL_ADDRESS|GMAIL_APP_PASSWORD|DIGEST_TO)_(\d+)$")


@dataclass(frozen=True)
class Account:
    address: str
    password: str
    digest_to: str      # where this account's digest is sent (defaults to the account itself)
    slot: str = ""      # "" for the primary account, "_2", "_3", ... for extras (used in messages)

    @property
    def is_primary(self) -> bool:
        return self.slot == ""


def load_accounts(environ) -> list[Account]:
    """Read every configured account from environment variables. The primary one is required."""
    def get(name: str) -> str:
        return (environ.get(name) or "").strip()

    numbers = sorted({int(m.group(1)) for k in environ if (m := _SLOT_VAR.match(k))})
    slots = [""] + [f"_{n}" for n in numbers if n >= 2]
    accounts: list[Account] = []
    for slot in slots:
        addr, pw, to = get(f"GMAIL_ADDRESS{slot}"), get(f"GMAIL_APP_PASSWORD{slot}"), get(f"DIGEST_TO{slot}")
        if slot and not (addr or pw or to):
            continue                    # template line left blank: not an account
        for name, val in ((f"GMAIL_ADDRESS{slot}", addr), (f"GMAIL_APP_PASSWORD{slot}", pw)):
            if not val:
                raise AppError(f"Missing in .env: {name}",
                               f"Fill it in, or delete the other GMAIL_*{slot} lines if you don't want this account")
        pw = pw.replace(" ", "")
        if addr in PLACEHOLDERS or pw in PLACEHOLDERS:
            raise AppError(f".env still has placeholder values for account GMAIL_ADDRESS{slot}",
                           "Replace them with real values, or remove/blank those lines")
        if "@" not in addr:
            raise AppError(f"GMAIL_ADDRESS{slot} is not an email address: {addr!r}")
        if len(pw) != 16:
            log.warning("GMAIL_APP_PASSWORD%s is %d chars (App Passwords are 16); login may fail", slot, len(pw))
        accounts.append(Account(addr, pw, to or addr, slot))

    seen: dict[str, str] = {}
    for acct in accounts:
        key = acct.address.lower()
        if key in seen:
            raise AppError(f"{acct.address} is configured twice (GMAIL_ADDRESS{seen[key]} and GMAIL_ADDRESS{acct.slot})",
                           "Remove the duplicate account")
        seen[key] = acct.slot
    return accounts


def select_accounts(accounts: list[Account], wanted: str | None) -> list[Account]:
    """All accounts, or just the one named by --account."""
    if not wanted:
        return accounts
    for acct in accounts:
        if acct.address.lower() == wanted.strip().lower():
            return [acct]
    raise AppError(f"--account {wanted!r} is not configured in .env",
                   "Configured accounts: " + ", ".join(a.address for a in accounts))
