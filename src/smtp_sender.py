"""Render the digest (text + HTML) and send it via Gmail SMTP."""
from __future__ import annotations

import smtplib
import socket
from email.message import EmailMessage
from html import escape

from .errors import AppError
from .imap_client import DIGEST_HEADER, Mail


import textwrap
from datetime import datetime

WIDTH = 78
PALETTE = ["#2b6cb0", "#2f855a", "#b7791f", "#718096", "#805ad5", "#c05621"]


def _group(digest: dict, mails: list[Mail], cats: list[dict]):
    by_id = {m.id: m for m in mails}
    groups: dict[str, list[tuple[dict, Mail | None]]] = {c["name"]: [] for c in cats}
    seen = set()
    for e in digest.get("emails", []):
        if not isinstance(e, dict):
            continue
        seen.add(e.get("id"))
        groups.setdefault(e.get("category") or "Other", []).append((e, by_id.get(e.get("id"))))
    for m in mails:  # anything the model skipped still shows up
        if m.id not in seen:
            groups.setdefault("Uncategorized", []).append(
                ({"id": m.id, "summary": "(not summarized by the model)"}, m))
    for k in groups:  # action-required first, original order otherwise
        groups[k].sort(key=lambda t: not t[0].get("action_required"))
    return {k: v for k, v in groups.items() if v}


def _strs(v) -> list[str]:
    return [str(x) for x in v] if isinstance(v, list) else ([str(v)] if v else [])


def _wrap(text: str, indent: str = "    ") -> str:
    return textwrap.fill(" ".join(str(text).split()), WIDTH, initial_indent=indent, subsequent_indent=indent)


def render(digest: dict, mails: list[Mail], cats: list[dict], issues: list[str] | None = None,
           meta: dict | None = None) -> tuple[str, str]:
    meta = meta or {}
    groups = _group(digest, mails, cats)
    compact = {c["name"] for c in cats if c.get("compact")}
    total = sum(len(v) for v in groups.values())
    actions = [(e, m) for v in groups.values() for e, m in v if e.get("action_required")]
    when = meta.get("when") or datetime.now()
    sub = f"{when:%a %d %b %Y, %H:%M}"
    if meta.get("hours"):
        sub += f"  |  last {meta['hours']}h"
    if meta.get("account"):
        sub += f"  |  {meta['account']}"
    sub += f"  |  {total} emails"
    sub += f"  |  {len(actions)} need action" if actions else ""
    overview = str(digest.get("overview") or "").strip()
    highlights = _strs(digest.get("highlights"))
    issues = issues or []

    def subj(m): return m.subject if m else "(unknown email)"
    def frm(m): return m.sender if m else ""

    # ------------------------------------------------------------------ text
    bar, thin = "=" * WIDTH, "-" * WIDTH
    t = ["GMAIL DIGEST", sub, bar, ""]
    if overview:
        t += ["OVERVIEW", _wrap(overview, "  "), ""]
    if highlights:
        t += ["HIGHLIGHTS"] + [textwrap.fill(h, WIDTH, initial_indent="  * ", subsequent_indent="    ") for h in highlights] + [""]
    if actions:
        t += [f"ACTION REQUIRED ({len(actions)})"]
        t += [textwrap.fill(f"{subj(m)} ({frm(m)})", WIDTH, initial_indent="  [!] ", subsequent_indent="      ") for _, m in actions] + [""]
    if issues:
        t += [f"NEEDS ATTENTION ({len(issues)})"]
        t += [textwrap.fill(i, WIDTH, initial_indent="  ! ", subsequent_indent="    ") for i in issues] + [""]
    for cat, items in groups.items():
        t += [bar, f"{cat.upper()} ({len(items)})", thin]
        for n, (e, m) in enumerate(items):
            flag = "  [ACTION]" if e.get("action_required") else ""
            if cat in compact:
                t += [textwrap.fill(f"{subj(m)}{flag} - {frm(m)}", WIDTH, initial_indent="  * ", subsequent_indent="    "),
                      _wrap(e.get("summary", ""), "    ")]
            else:
                t += [textwrap.fill(f"{subj(m)}{flag}", WIDTH, initial_indent="  ", subsequent_indent="  "),
                      f"  from {frm(m)}", _wrap(e.get("summary", ""), "    ")]
                for pt in _strs(e.get("key_points"))[:4]:
                    t.append(textwrap.fill(pt, WIDTH, initial_indent="      - ", subsequent_indent="        "))
                if e.get("amounts"):
                    t.append(f"    Amounts:   {', '.join(_strs(e['amounts']))}")
                if e.get("deadlines"):
                    t.append(f"    Deadlines: {', '.join(_strs(e['deadlines']))}")
            if n < len(items) - 1:
                t.append("")
        t.append("")
    text = "\n".join(t).rstrip() + "\n"

    # ------------------------------------------------------------------ html
    font = "font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif"
    def chip(label, val, bg, fg):
        return (f'<span style="display:inline-block;margin:4px 6px 0 0;padding:2px 8px;border-radius:10px;'
                f'background:{bg};color:{fg};font-size:12px">{escape(label)}{escape(val)}</span>')
    h = [f'<html><body style="margin:0;padding:0;background:#f3f4f6;{font}">',
         '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6"><tr><td align="center" style="padding:16px 8px">',
         '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:640px;background:#ffffff;border-radius:8px;color:#1a202c">',
         f'<tr><td style="padding:20px 24px;background:#1a365d;border-radius:8px 8px 0 0">'
         f'<div style="font-size:20px;font-weight:700;color:#ffffff">Gmail Digest</div>'
         f'<div style="font-size:13px;color:#bee3f8;margin-top:4px">{escape(sub.replace("  |  ", " · "))}</div></td></tr>']
    def block(inner, pad="16px 24px 0"):
        h.append(f'<tr><td style="padding:{pad}">{inner}</td></tr>')
    if overview:
        block(f'<div style="font-size:15px;line-height:1.5">{escape(overview)}</div>')
    if highlights:
        lis = "".join(f'<li style="margin:4px 0">{escape(x)}</li>' for x in highlights)
        block('<div style="font-size:12px;font-weight:700;letter-spacing:.06em;color:#4a5568">HIGHLIGHTS</div>'
              f'<ul style="margin:6px 0 0;padding-left:20px;font-size:14px;line-height:1.45">{lis}</ul>')
    if actions:
        lis = "".join(f'<li style="margin:4px 0"><b>{escape(subj(m))}</b> <span style="color:#718096">({escape(frm(m))})</span></li>'
                      for _, m in actions)
        block('<div style="padding:10px 14px;background:#fff5f5;border-left:4px solid #e53e3e;border-radius:4px">'
              f'<div style="font-size:12px;font-weight:700;letter-spacing:.06em;color:#c53030">ACTION REQUIRED ({len(actions)})</div>'
              f'<ul style="margin:6px 0 0;padding-left:20px;font-size:14px">{lis}</ul></div>')
    if issues:
        lis = "".join(f'<li style="margin:4px 0">{escape(i)}</li>' for i in issues)
        block('<div style="padding:10px 14px;background:#fffaf0;border-left:4px solid #dd6b20;border-radius:4px">'
              f'<div style="font-size:12px;font-weight:700;letter-spacing:.06em;color:#9c4221">NEEDS ATTENTION ({len(issues)})</div>'
              f'<ul style="margin:6px 0 0;padding-left:20px;font-size:13px;line-height:1.4">{lis}</ul></div>')
    for i, (cat, items) in enumerate(groups.items()):
        color = PALETTE[i % len(PALETTE)]
        block(f'<div style="border-bottom:2px solid {color};padding-bottom:4px;font-size:16px;font-weight:700;color:{color}">'
              f'{escape(cat)} <span style="font-weight:400;color:#718096;font-size:13px">({len(items)})</span></div>', "22px 24px 0")
        for e, m in items:
            badge = ('<span style="background:#e53e3e;color:#fff;font-size:11px;font-weight:700;padding:1px 6px;'
                     'border-radius:3px;margin-left:6px">ACTION</span>') if e.get("action_required") else ""
            summ = escape(str(e.get("summary", "")))
            if cat in compact:
                block(f'<div style="font-size:13px;line-height:1.4"><b>{escape(subj(m))}</b>{badge} '
                      f'<span style="color:#718096">- {escape(frm(m))}</span><br>'
                      f'<span style="color:#4a5568">{summ}</span></div>', "8px 24px 0")
                continue
            pts = "".join(f'<li>{escape(x)}</li>' for x in _strs(e.get("key_points"))[:4])
            chips = "".join(chip("", a, "#edf2f7", "#2d3748") for a in _strs(e.get("amounts")))
            chips += "".join(chip("Due ", d, "#feebc8", "#7b341e") for d in _strs(e.get("deadlines")))
            block(f'<div style="border:1px solid #e2e8f0;border-radius:6px;padding:10px 12px">'
                  f'<div style="font-size:14px;font-weight:600">{escape(subj(m))}{badge}</div>'
                  f'<div style="font-size:12px;color:#718096;margin-top:2px">{escape(frm(m))}</div>'
                  f'<div style="font-size:14px;line-height:1.45;margin-top:6px">{summ}</div>'
                  + (f'<ul style="margin:6px 0 0;padding-left:18px;font-size:13px;color:#4a5568">{pts}</ul>' if pts else "")
                  + (f'<div style="margin-top:4px">{chips}</div>' if chips else "") + '</div>', "8px 24px 0")
    h.append('<tr><td style="padding:24px;font-size:11px;color:#a0aec0;text-align:center">Generated by gmail-summarizer</td></tr>')
    h.append("</table></td></tr></table></body></html>")
    return text, "".join(h)


def send(addr: str, app_password: str, to: str, subject: str, text: str, html: str) -> None:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = addr, to, subject
    msg[DIGEST_HEADER] = "digest"   # lets future runs skip this mail
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as s:
            s.starttls()
            s.login(addr, app_password)
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        from .preflight import smtp_login_msg
        raise AppError(*smtp_login_msg(e)) from e
    except smtplib.SMTPServerDisconnected as e:
        raise AppError("Gmail SMTP closed the connection",
                       "Usually rejected credentials or a network cutting port 587; digest copy is saved in logs/") from e
    except smtplib.SMTPRecipientsRefused as e:
        raise AppError(f"Recipient rejected: {to}", "Check DIGEST_TO in .env") from e
    except smtplib.SMTPException as e:
        raise AppError(f"Sending failed: {e}", "Retry; the digest copy is saved in logs/") from e
    except (socket.gaierror, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
        raise AppError(f"Cannot reach smtp.gmail.com: {e}", "Check your network (port 587); the digest copy is saved in logs/") from e
