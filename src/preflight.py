"""Up-front connectivity/credential checks. Collects ALL problems instead of stopping at the first."""
from __future__ import annotations

import logging
import smtplib
import socket
import ssl

import anthropic

from . import imap_client
from .errors import AppError
from .llm_errors import translate

log = logging.getLogger(__name__)


def check_imap(addr: str, pw: str) -> None:
    M = imap_client.connect(addr, pw)
    try:
        M.logout()
    except Exception:
        pass


def check_smtp(addr: str, pw: str) -> None:
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as s:
            s.starttls()
            s.login(addr, pw)
    except smtplib.SMTPAuthenticationError as e:
        raise AppError(*smtp_login_msg(e)) from e
    except smtplib.SMTPServerDisconnected as e:
        raise AppError("Gmail SMTP closed the connection during login",
                       "Usually rejected credentials (check GMAIL_ADDRESS / App Password) or a network/proxy cutting port 587") from e
    except smtplib.SMTPException as e:
        raise AppError(f"Gmail SMTP error: {e}", "Retry; check network (port 587)") from e
    except socket.gaierror as e:
        raise AppError("Cannot resolve smtp.gmail.com (DNS failure)", "Check your internet connection") from e
    except (socket.timeout, TimeoutError) as e:
        raise AppError("Timed out connecting to smtp.gmail.com:587", "A firewall may block port 587") from e
    except (ssl.SSLError, OSError) as e:
        raise AppError(f"Cannot connect to smtp.gmail.com:587: {e}", "Check your network / firewall") from e


def smtp_login_msg(e: smtplib.SMTPAuthenticationError) -> tuple[str, str]:
    detail = (e.smtp_error or b"")
    detail = detail.decode("utf-8", "replace") if isinstance(detail, bytes) else str(detail)
    low = detail.lower()
    if "application-specific password" in low or e.smtp_code == 534:
        return ("Gmail SMTP: an App Password is required",
                "Create one at https://myaccount.google.com/apppasswords (needs 2-Step Verification)")
    return ("Gmail SMTP login failed: invalid email or App Password",
            "Check GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env")


def check_llm(env: dict, model: str, cfg: dict) -> None:
    kw = {}
    if cfg.get("llm_effort"):
        kw["output_config"] = {"effort": cfg["llm_effort"]}
    base = env["LLM_BASE_URL"]
    try:
        client = anthropic.Anthropic(base_url=base or None, api_key=env["LLM_API_KEY"], max_retries=0, timeout=30.0)
        client.messages.create(model=model, max_tokens=64,
                               messages=[{"role": "user", "content": "Reply with: ok"}], **kw)
    except Exception as e:
        raise translate(e, model, base) from e


def run(accounts: list, env: dict, model: str, cfg: dict, with_smtp: bool) -> tuple[set[str], bool]:
    """Check every account and the LLM. Returns (addresses of accounts that failed, llm_ok); prints all problems."""
    llm_name = f"LLM gateway ({model})"
    checks = []   # (label, owner address or None for the LLM, check function)
    for acct in accounts:
        checks.append((f"Gmail IMAP (read mail) - {acct.address}", acct.address, lambda a=acct: check_imap(a.address, a.password)))
        if with_smtp:
            checks.append((f"Gmail SMTP (send digest) - {acct.address}", acct.address, lambda a=acct: check_smtp(a.address, a.password)))
    checks.append((llm_name, None, lambda: check_llm(env, model, cfg)))
    failures = []
    bad_accounts: set[str] = set()
    for name, owner, fn in checks:
        try:
            fn()
            log.info("OK   %s", name)
        except AppError as e:
            failures.append((name, e))
            if owner:
                bad_accounts.add(owner)
        except Exception as e:  # never let a check crash the run
            failures.append((name, AppError(f"{type(e).__name__}: {e}")))
            if owner:
                bad_accounts.add(owner)
    if failures:
        import sys
        print(f"\nSetup check failed ({len(failures)} problem{'s' if len(failures) > 1 else ''}):", file=sys.stderr)
        for name, e in failures:
            print(f"\n  FAIL {name}\n       {e}", file=sys.stderr)
            if e.hint:
                print(f"       -> {e.hint}", file=sys.stderr)
    return bad_accounts, not any(n == llm_name for n, _ in failures)
