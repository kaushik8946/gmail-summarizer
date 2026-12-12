"""Translate Anthropic SDK / gateway failures into specific, actionable AppErrors."""
from __future__ import annotations

import anthropic

from .errors import AppError


def _chain_text(e: BaseException) -> str:
    parts, seen = [], set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        parts.append(f"{type(e).__name__}: {e}")
        e = e.__cause__ or e.__context__
    return " | ".join(parts).lower()


def _clean(msg: str, limit: int = 200) -> str:
    msg = " ".join((msg or "").split())
    return msg if len(msg) <= limit else msg[:limit] + "..."


def _is_html(msg: str) -> bool:
    low = (msg or "").lower()
    return "<html" in low or "<!doctype" in low or "<body" in low


TOO_LARGE_WORDS = ("too long", "context", "too many tokens", "prompt is too", "exceed", "maximum")


def is_too_large(e: Exception) -> bool:
    """True when a 400 means the input batch is too big for the model's context."""
    return isinstance(e, anthropic.BadRequestError) and any(k in (e.message or "").lower() for k in TOO_LARGE_WORDS) \
        and not any(k in (e.message or "").lower() for k in ("output_config", "effort"))


def translate(e: Exception, model: str, base_url: str) -> AppError:
    where = base_url or "api.anthropic.com (default)"
    if isinstance(e, ValueError) and "streaming is required" in str(e).lower():
        return AppError("The SDK refused a non-streaming request this large",
                        "Lower LLM_MAX_TOKENS in .env (this tool streams, so this should not normally happen)")
    if isinstance(e, anthropic.AuthenticationError):
        return AppError("Invalid API key (401 from the LLM gateway)",
                        "Check LLM_API_KEY in .env: no quotes, no spaces, and it must be valid for LLM_BASE_URL")
    if isinstance(e, anthropic.PermissionDeniedError):
        return AppError("API key is not allowed to do this (403)",
                        f"Your key may lack access to model {model!r} or this gateway route")
    if isinstance(e, anthropic.NotFoundError):
        hint = f"Check LLM_MODEL ({model!r}) and LLM_BASE_URL ({where})"
        if base_url.rstrip("/").endswith("/v1"):
            hint = "LLM_BASE_URL ends with /v1; the SDK adds that itself. Remove the trailing /v1 and retry"
        return AppError("Gateway returned 404: invalid base URL path or unknown model", hint)
    if isinstance(e, anthropic.BadRequestError):
        msg = e.message or ""
        low = msg.lower()
        if "output_config" in low or "effort" in low:
            hint = "Your gateway rejects `effort`: set LLM_EFFORT=none in .env"
        elif "model" in low:
            hint = f"Check LLM_MODEL ({model!r}) in .env"
        else:
            hint = ""
        return AppError(f"Gateway rejected the request (400): {_clean(msg)}", hint)
    if isinstance(e, anthropic.RateLimitError):
        return AppError("Rate limit / quota exceeded (429)", "Wait and retry, lower MAX_EMAILS, or check your gateway quota")
    if isinstance(e, anthropic.APITimeoutError):
        return AppError(f"Timed out talking to {where}", "Gateway is slow or unreachable; retry or lower MAX_EMAILS")
    if isinstance(e, anthropic.APIConnectionError):
        t = _chain_text(e)
        if any(k in t for k in ("name or service not known", "nodename nor servname", "getaddrinfo", "temporary failure in name")):
            return AppError(f"Invalid gateway: host not found for {where}",
                            "Check the hostname in LLM_BASE_URL for typos (and your DNS/internet)")
        if "refused" in t:
            return AppError(f"Gateway refused the connection at {where}",
                            "Nothing is listening there: check host and port in LLM_BASE_URL, and that the gateway is running")
        if "certificate" in t or "ssl" in t or "tls" in t:
            return AppError(f"TLS/certificate error connecting to {where}",
                            "Check https vs http in LLM_BASE_URL; for a self-signed gateway cert, add it to the system trust store")
        if "unsupported protocol" in t or "invalid url" in t or "no scheme" in t:
            return AppError(f"LLM_BASE_URL is malformed: {where}", "Use a full URL like https://gateway.example.com")
        return AppError(f"Cannot reach the LLM gateway at {where}", "Check LLM_BASE_URL and your network")
    if isinstance(e, anthropic.APIStatusError):
        code, msg = e.status_code, e.message or ""
        path = getattr(getattr(e, "request", None), "url", None)
        if _is_html(msg) or code in (405, 301, 302, 307, 308):
            hint = f"LLM_BASE_URL ({where}) is not an Anthropic-compatible API endpoint: use the gateway's API base URL"
            if path and "/v1/v1" in str(path):
                hint = "LLM_BASE_URL ends with /v1 and the SDK adds it again. Remove the trailing /v1"
            return AppError(f"Invalid gateway: {code} response that is not an API reply (web page / wrong path)", hint)
        if code in (502, 503, 504):
            return AppError(f"Gateway is down or overloaded ({code})", "Retry later; check the gateway's status")
        if code >= 500:
            return AppError(f"Gateway server error ({code}): {_clean(msg)}", "Retry later")
        return AppError(f"Gateway error ({code}): {_clean(msg)}")
    if isinstance(e, anthropic.AnthropicError) or "json" in type(e).__name__.lower():
        return AppError(f"Gateway returned an unreadable response: {e}",
                        f"LLM_BASE_URL ({where}) may not be an Anthropic-compatible endpoint (got HTML or non-JSON)")
    return AppError(f"Unexpected LLM error: {type(e).__name__}: {e}")
