"""LLM classification + digest via Anthropic SDK (custom gateway base_url)."""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import anthropic

from .errors import AppError
from .imap_client import Mail
from .llm_errors import is_too_large, translate

PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "digest_prompt.md"


def _prompt(cats: list[dict], mails: list[Mail], window: str) -> tuple[str, str]:
    try:
        text = PROMPT.read_text()
        system = text.split("## SYSTEM")[1].split("## USER")[0].strip()
        user = text.split("## USER")[1].strip()
    except OSError as e:
        raise AppError(f"Cannot read prompt file {PROMPT.name}: {e.strerror}", "Restore prompts/digest_prompt.md") from e
    except IndexError as e:
        raise AppError("prompts/digest_prompt.md must contain '## SYSTEM' and '## USER' sections") from e
    cat_txt = "\n".join(f"- {c['name']}: {c['description']}" for c in cats)
    blocks = []
    for m in mails:
        b = f"[id={m.id}] From: {m.sender}\nDate: {m.date:%Y-%m-%d %H:%M} UTC\nSubject: {m.subject}\n{m.body}"
        for a in m.attachments:
            b += f"\n[Attachment {a.filename}]: {a.text or '(no extractable text)'}"
        blocks.append(b)
    return system, user.format(categories=cat_txt, window=window, emails="\n\n---\n\n".join(blocks))


class _TooBig(Exception):
    """This batch was cut off or exceeded the context window; split it and retry."""


def _parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise AppError(f"Model returned no JSON: {text[:200]!r}", "Retry; if it persists, check LLM_MODEL")
    try:
        digest = json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise AppError(f"Model returned malformed JSON: {e}", "Retry the command") from e
    if not isinstance(digest, dict) or not isinstance(digest.get("emails", []), list):
        raise AppError("Model returned JSON in an unexpected shape", "Retry the command")
    return digest


def _call(client, mails, cfg, window, model, base_url) -> dict:
    system, user = _prompt(cfg["categories"], mails, window)
    kw = {"output_config": {"effort": cfg["llm_effort"]}} if cfg.get("llm_effort") else {}
    try:
        with client.messages.stream(model=model, max_tokens=cfg["llm_max_tokens"], system=system,
                                    messages=[{"role": "user", "content": user}], **kw) as stream:
            resp = stream.get_final_message()
    except Exception as e:
        if is_too_large(e):
            raise _TooBig() from e
        raise translate(e, model, base_url or "") from e
    if resp.stop_reason == "refusal":
        raise AppError("The model declined to process this batch", "Try a smaller window or exclude sensitive senders")
    if resp.stop_reason == "max_tokens":
        raise _TooBig()
    return _parse_json("".join(b.text for b in resp.content if b.type == "text"))


def _batches(client, mails, cfg, window, model, base_url) -> list[dict]:
    """Summarize `mails`; on 'too big' split in half and recurse until each piece fits."""
    try:
        return [_call(client, mails, cfg, window, model, base_url)]
    except _TooBig:
        if len(mails) == 1:
            m = mails[0]
            raise AppError(f"Even a single email did not fit: \"{m.subject}\" from {m.sender}",
                           "Raise LLM_MAX_TOKENS, or lower BODY_CHAR_LIMIT / ATTACHMENT_CHAR_LIMIT in .env") from None
        mid = len(mails) // 2
        logging.info("Batch of %d emails was too large; splitting into %d + %d and retrying",
                     len(mails), mid, len(mails) - mid)
        return (_batches(client, mails[:mid], cfg, window, model, base_url)
                + _batches(client, mails[mid:], cfg, window, model, base_url))


def _merge(client, parts: list[dict], cfg, model) -> tuple[str, list[str]]:
    """Ask for one overview + highlights across batches; fall back to simple joining."""
    overviews = [str(p.get("overview") or "").strip() for p in parts]
    highlights = [str(h) for p in parts for h in (p.get("highlights") or [])]
    joined = (" ".join(o for o in overviews if o), highlights[:6])
    payload = json.dumps({"overviews": overviews, "highlights": highlights}, ensure_ascii=False)
    try:
        with client.messages.stream(
            model=model, max_tokens=1500,
            system="You merge partial email-digest summaries into one. Output ONLY valid JSON.",
            messages=[{"role": "user", "content": (
                'Merge these partial results into {"overview": "1-2 sentence overall summary", '
                '"highlights": ["3-6 most important/time-sensitive items, most urgent first"]}. '
                "Do not invent facts.\n" + payload)}],
            **({"output_config": {"effort": cfg["llm_effort"]}} if cfg.get("llm_effort") else {})) as stream:
            resp = stream.get_final_message()
        if resp.stop_reason != "end_turn":
            return joined
        d = _parse_json("".join(b.text for b in resp.content if b.type == "text"))
        hl = [str(h) for h in d.get("highlights") or []]
        return (str(d.get("overview") or joined[0]), hl or joined[1])
    except Exception as e:  # merging is cosmetic; never fail the run over it
        logging.warning("Could not merge batch summaries (%s); joining them instead", type(e).__name__)
        return joined


def summarize(mails: list[Mail], cfg: dict, window: str, base_url: str | None,
              api_key: str, model: str) -> dict:
    client = anthropic.Anthropic(base_url=base_url or None, api_key=api_key)
    parts = _batches(client, mails, cfg, window, model, base_url)
    if len(parts) == 1:
        return parts[0]
    logging.info("Summarized in %d batches; merging", len(parts))
    overview, highlights = _merge(client, parts, cfg, model)
    return {"overview": overview, "highlights": highlights,
            "emails": [e for p in parts for e in p.get("emails", [])]}
