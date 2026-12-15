"""Gmail summarizer CLI.  Run from the project directory: ./summary [--hours N] [--dry-run]"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

import yaml
from dotenv import load_dotenv

from . import accounts as accounts_mod, imap_client, issues as issues_mod, preflight, smtp_sender, store, summarizer
from .errors import AppError
from .secrets_store import load_secrets

ROOT = Path(__file__).resolve().parent.parent
REQUIRED_ENV = ("LLM_API_KEY",)
PLACEHOLDERS = {"your-gateway-key"}


# name in .env -> (key in cfg, type, default). Precedence: CLI flag > .env > config.yaml > default.
SETTINGS = {
    "LOOKBACK_HOURS": ("lookback_hours", int, 24),
    "MAX_EMAILS": ("max_emails", int, 50),
    "MAILBOX": ("mailbox", str, "INBOX"),
    "BODY_CHAR_LIMIT": ("body_char_limit", int, 3000),
    "ATTACHMENT_CHAR_LIMIT": ("attachment_char_limit", int, 2000),
    "MAX_ATTACHMENT_MB": ("max_attachment_mb", int, 10),
    "LLM_MAX_TOKENS": ("llm_max_tokens", int, 8000),
    "LLM_EFFORT": ("llm_effort", str, "low"),
}
EFFORTS = {"low", "medium", "high", "xhigh", "max"}
UNLIMITABLE = {"MAX_EMAILS", "BODY_CHAR_LIMIT", "ATTACHMENT_CHAR_LIMIT", "MAX_ATTACHMENT_MB"}
UNLIMITED_WORDS = {"unlimited", "no_limit", "nolimit", "none", "off"}


def load_config(a) -> dict:
    path = ROOT / "config.yaml"
    try:
        cfg = yaml.safe_load(path.read_text())
    except FileNotFoundError:
        raise AppError("config.yaml not found", "Restore it from git or the README") from None
    except yaml.YAMLError as e:
        raise AppError(f"config.yaml is not valid YAML: {e}") from e
    if not isinstance(cfg, dict):
        raise AppError("config.yaml must be a YAML mapping")
    legacy_llm = cfg.get("llm") if isinstance(cfg.get("llm"), dict) else {}
    cfg.setdefault("llm_max_tokens", legacy_llm.get("max_tokens"))
    cfg.setdefault("llm_effort", legacy_llm.get("effort"))
    cfg.setdefault("ignore_senders", [])
    for env_name, (key, typ, default) in SETTINGS.items():
        raw = os.environ.get(env_name, "").strip()
        if raw and env_name in UNLIMITABLE and raw.lower() in UNLIMITED_WORDS:
            cfg[key] = None   # no limit
        elif raw:
            try:
                cfg[key] = typ(raw)
            except ValueError:
                what = "a whole number" + (" or `unlimited`" if env_name in UNLIMITABLE else "") if typ is int else "text"
                raise AppError(f"{env_name} in .env must be {what}, got {raw!r}",
                               f"Fix or remove {env_name} (default: {default})") from None
        elif cfg.get(key) in (None, ""):
            cfg[key] = default
    if not isinstance(cfg["ignore_senders"], list):
        raise AppError("config.yaml: `ignore_senders` must be a list")
    cats = cfg.get("categories")
    if not (isinstance(cats, list) and cats and all(isinstance(c, dict) and "name" in c for c in cats)):
        raise AppError("config.yaml: `categories` must be a list of {name, description}")
    for c in cats:
        c.setdefault("description", "")
    if a.max_emails:
        cfg["max_emails"] = a.max_emails
    for env_name, (key, typ, _) in SETTINGS.items():
        if typ is int and env_name in UNLIMITABLE and cfg[key] is None:
            continue
        if typ is int and (not isinstance(cfg[key], (int, float)) or cfg[key] <= 0):
            hint = "Use a positive number" + (" or `unlimited`" if env_name in UNLIMITABLE else "") + " in .env"
            raise AppError(f"{env_name} must be a positive number (got {cfg[key]!r})", hint)
    eff = str(cfg["llm_effort"]).strip().lower()
    if eff in ("none", "off", "false", "no"):
        eff = ""
    elif eff not in EFFORTS:
        raise AppError(f"LLM_EFFORT must be one of {', '.join(sorted(EFFORTS))} or 'none', got {eff!r}", "Fix it in .env")
    cfg["llm_effort"] = eff
    return cfg


def load_env() -> dict:
    env_file = ROOT / ".env"
    if not env_file.exists():
        raise AppError(".env not found", "Create it:  cp .env.example .env  then fill in the values")
    load_dotenv(env_file)
    env = {k: os.environ.get(k, "").strip() for k in (*REQUIRED_ENV, "LLM_MODEL", "LLM_BASE_URL")}
    missing = [k for k in REQUIRED_ENV if not env[k]]
    if missing:
        raise AppError(f"Missing in .env: {', '.join(missing)}", "Fill them in (see .env.example)")
    placeholder = [k for k in REQUIRED_ENV if env[k] in PLACEHOLDERS]
    if placeholder:
        raise AppError(f".env still has placeholder values for: {', '.join(placeholder)}", "Replace them with real values")
    if env["LLM_BASE_URL"] and not env["LLM_BASE_URL"].startswith(("http://", "https://")):
        raise AppError("LLM_BASE_URL must start with http:// or https://")
    return env


def process_account(acct: accounts_mod.Account, many: bool, a, env: dict, cfg: dict, secrets, hours: int, model: str) -> int:
    """Fetch, summarize and deliver one account's digest. Returns the number of emails summarized."""
    issues: list[str] = []
    seen = set() if a.no_dedup else store.load_seen(acct.address, include_legacy=acct.is_primary)
    if seen:
        logging.debug("%s: %d previously summarized Message-IDs loaded", acct.address, len(seen))
    logging.info("[%s] Fetching emails from the last %sh (read-only)...", acct.address, hours)
    mails = imap_client.fetch_recent(acct.address, acct.password, hours, cfg, secrets, issues, seen)
    if not mails:
        print(f"[{acct.address}] No new emails in the last {hours}h."
              + ("" if a.no_dedup else " (already-summarized ones are skipped; use --no-dedup to include them)"))
        return 0

    now = datetime.now()
    window = f"last {hours}h ending {now:%Y-%m-%d %H:%M}"
    logging.info("[%s] Summarizing %d emails with %s...", acct.address, len(mails), model)
    digest = summarizer.summarize(mails, cfg, window, env["LLM_BASE_URL"], env["LLM_API_KEY"], model)
    issues += issues_mod.collect(mails, digest, secrets, cfg)
    text, html = smtp_sender.render(digest, mails, cfg["categories"], issues,
                                    {"when": now, "hours": hours, "account": acct.address if many else ""})
    flagged = f", {len(issues)} issue(s)" if issues else ""
    subject = f"{imap_client.DIGEST_SUBJECT_PREFIX}{now:%Y-%m-%d %H:%M} ({len(mails)} emails, last {hours}h{flagged})"
    if many:
        subject += f" - {acct.address}"

    try:
        logs = ROOT / "logs"
        logs.mkdir(exist_ok=True)
        tag = f"-{acct.address.split('@')[0]}-{acct.address.split('@')[-1].split('.')[0]}" if many else ""
        (logs / f"digest-{now:%Y%m%d-%H%M%S}{tag}.txt").write_text(f"{subject}\n\n{text}")
    except OSError as e:
        logging.warning("Could not save digest copy to logs/: %s", e.strerror)

    if a.dry_run:
        print(f"Subject: {subject}\n\n{text}")
        return len(mails)
    smtp_sender.send(acct.address, acct.password, acct.digest_to, subject, text, html)
    store.record(mails, digest, subject, acct.address)
    print(f"[{acct.address}] Digest sent to {acct.digest_to} ({len(mails)} emails). References saved to state/summarized.jsonl")
    return len(mails)


def run(a) -> int:
    env = load_env()          # also loads .env into os.environ, so settings below can read it
    accounts = accounts_mod.select_accounts(accounts_mod.load_accounts(os.environ), a.account)
    many = len(accounts) > 1
    cfg = load_config(a)
    hours = a.hours or cfg["lookback_hours"]
    model = env["LLM_MODEL"] or "claude-haiku-5-5"
    secrets = load_secrets(ROOT / "secrets.yaml")

    logging.info("Checking %s and LLM gateway access...", f"{len(accounts)} Gmail accounts" if many else "Gmail")
    bad, llm_ok = preflight.run(accounts, env, model, cfg, with_smtp=(not a.dry_run) or a.check)
    if a.check:
        if bad or not llm_ok:
            return 1
        print("\nAll checks passed. Ready to run.")
        return 0
    if not llm_ok:
        return 1
    good = [x for x in accounts if x.address not in bad]
    if not good:
        return 1
    if bad:
        logging.warning("Skipping %d account(s) that failed the check: %s", len(bad), ", ".join(sorted(bad)))

    unl = [n for n, (k, _, _) in SETTINGS.items() if n in UNLIMITABLE and cfg[k] is None]
    if unl:
        logging.info("No limit set for: %s (large mailboxes use more tokens and may exceed the model's context)", ", ".join(unl))

    failed = set(bad)
    for acct in good:    # one account failing must not stop the others
        try:
            process_account(acct, many, a, env, cfg, secrets, hours, model)
        except AppError as e:
            failed.add(acct.address)
            print(f"\nERROR [{acct.address}]: {e}", file=sys.stderr)
            if e.hint:
                print(f"  -> {e.hint}", file=sys.stderr)
            if a.verbose and e.__cause__:
                logging.debug("cause", exc_info=e.__cause__)
        except Exception as e:
            if isinstance(e, KeyboardInterrupt):
                raise
            failed.add(acct.address)
            print(f"\nUNEXPECTED ERROR [{acct.address}]: {type(e).__name__}: {e}", file=sys.stderr)
            print("  -> Re-run with -v for details", file=sys.stderr)
            if a.verbose:
                logging.exception("traceback")
    if many:
        print(f"\nAccounts: {len(accounts) - len(failed)} ok, {len(failed)} failed" + (f" ({', '.join(sorted(failed))})" if failed else ""))
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="summary", description="Summarize recent Gmail into a digest email.")
    ap.add_argument("--hours", type=int, help="lookback window in hours (default: LOOKBACK_HOURS in .env, else 24)")
    ap.add_argument("--dry-run", action="store_true", help="print digest, don't send email")
    ap.add_argument("--check", action="store_true", help="only test Gmail (IMAP+SMTP) and LLM gateway access, then exit")
    ap.add_argument("--account", metavar="EMAIL", help="only process this configured Gmail account (default: all)")
    ap.add_argument("--no-dedup", action="store_true", help="include emails already summarized in earlier digests")
    ap.add_argument("--max-emails", type=int, help="cap emails processed")
    ap.add_argument("-v", "--verbose", action="store_true", help="debug logging with tracebacks")
    a = ap.parse_args()
    if (a.hours is not None and a.hours <= 0) or (a.max_emails is not None and a.max_emails <= 0):
        ap.error("--hours and --max-emails must be positive")
    fmt = "%(levelname)s: %(message)s" if sys.stderr.isatty() else "%(asctime)s %(levelname)s: %(message)s"
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format=fmt)
    for noisy in ("pypdf", "httpx", "httpx2", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING if a.verbose else logging.ERROR)
    try:
        return run(a)
    except AppError as e:
        print(f"\nERROR: {e}", file=sys.stderr)
        if e.hint:
            print(f"  -> {e.hint}", file=sys.stderr)
        if a.verbose and e.__cause__:
            logging.debug("cause", exc_info=e.__cause__)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except Exception as e:  # last resort: never show a bare traceback unless -v
        print(f"\nUNEXPECTED ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        print("  -> Re-run with -v for details", file=sys.stderr)
        if a.verbose:
            logging.exception("traceback")
        return 1


if __name__ == "__main__":
    sys.exit(main())
