"""Loads user-provided personal details (PAN, DOB, ...) and builds candidate
passwords for opening protected attachments. Values never leave this machine."""
from __future__ import annotations

import os
import re
import stat
import sys
from datetime import datetime
from pathlib import Path

import yaml

from .errors import AppError


class Secrets:
    def __init__(self, data: dict | None = None):
        data = data or {}
        self.profile: dict = {k: str(v) for k, v in (data.get("profile") or {}).items() if v not in (None, "")}
        self.templates: list[str] = list(data.get("templates") or [])
        self.passwords: list[str] = [str(p) for p in (data.get("passwords") or [])]
        self.sender_rules: list[dict] = list(data.get("sender_rules") or [])

    # ---- placeholder values -------------------------------------------------
    def _values(self) -> dict[str, str]:
        v: dict[str, str] = {}
        for k, val in self.profile.items():
            v[k] = val
            v[k.upper()] = val.upper()
            v[f"{k}_lower"] = val.lower()
        name = re.sub(r"[^A-Za-z]", "", self.profile.get("name", ""))
        if name:
            v["name4"], v["NAME4"], v["name4_lower"] = name[:4], name[:4].upper(), name[:4].lower()
        dob = self.profile.get("dob", "")
        for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d%m%Y"):
            try:
                d = datetime.strptime(dob, fmt)
            except ValueError:
                continue
            v.update(
                dob_ddmmyyyy=d.strftime("%d%m%Y"), dob_ddmm=d.strftime("%d%m"),
                dob_ddmmyy=d.strftime("%d%m%y"), dob_yyyy=d.strftime("%Y"),
                dob_mmyy=d.strftime("%m%y"),
            )
            break
        mob = re.sub(r"\D", "", self.profile.get("mobile", ""))[-10:]
        if mob:
            v.update(mobile=mob, mobile_last4=mob[-4:], mobile_last5=mob[-5:])
        return v

    def _expand(self, templates: list[str]) -> list[str]:
        vals = self._values()
        out: list[str] = []
        for t in templates:
            try:
                p = t.format_map(vals)
            except (KeyError, IndexError, ValueError):
                continue  # template needs a field the user didn't provide
            if p and p not in out:
                out.append(p)
        return out

    def candidates(self, sender: str = "", filename: str = "") -> list[str]:
        """Ordered, de-duplicated password guesses; sender-specific first."""
        hay = f"{sender} {filename}".lower()
        out: list[str] = []
        for rule in self.sender_rules:
            m = str(rule.get("match", "")).lower()
            if m and m in hay:
                out += [str(p) for p in rule.get("passwords") or []]
                out += self._expand(list(rule.get("templates") or []))
        out += self.passwords + self._expand(self.templates)
        seen: set[str] = set()
        return [p for p in out if not (p in seen or seen.add(p))]


def load_secrets(path: Path) -> Secrets:
    if not path.exists():
        return Secrets()
    if os.name == "posix" and path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        print(f"warning: {path} is readable by others; run: chmod 600 {path}", file=sys.stderr)
    try:
        with path.open() as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise AppError(f"{path.name} is not valid YAML: {e}", f"Fix the syntax, or recopy from secrets.example.yaml") from e
    except OSError as e:
        raise AppError(f"Cannot read {path.name}: {e.strerror}", f"Check permissions: chmod 600 {path}") from e
    if data is not None and not isinstance(data, dict):
        raise AppError(f"{path.name} must be a YAML mapping (profile/templates/passwords)", "Recopy from secrets.example.yaml")
    return Secrets(data)
