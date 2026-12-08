"""Shared settings and small helpers for the owner mail loop.

Everything is configured by environment variables, so nothing personal lives in the code:

    OWNER_MAIL_ADDRESS     the one mailbox the loop talks to (agents mail it, the owner answers from it)
    OWNER_MAIL_SEND_TOKEN  OAuth token file with the gmail.send scope
    OWNER_MAIL_READ_TOKEN  OAuth token file with the gmail.readonly scope (may be the same file)
    OWNER_MAIL_DIR         where the registry, replies and acks are kept (default: state/ beside these scripts)
    OWNER_MAIL_DAILY_CAP   sends per 24 hours across all agents (default 200)
"""
import json
import os
import re
import time
from pathlib import Path

AGENT_RE = re.compile(r"\b((?:claude|codex|gemini|agent)-[0-9a-f]{8})\b")


def address():
    a = os.environ.get("OWNER_MAIL_ADDRESS", "").strip()
    if not a:
        raise SystemExit("set OWNER_MAIL_ADDRESS to the mailbox the agents report to")
    return a


def state_dir():
    d = Path(os.environ.get("OWNER_MAIL_DIR") or Path(__file__).resolve().parent / "state")
    d.mkdir(parents=True, exist_ok=True)
    return d


def read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def append_jsonl(path, row):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def signer(text):
    """The agent that signed a mail: the last agent id written in it (a report may quote other agents first)."""
    ids = AGENT_RE.findall(text or "")
    return ids[-1] if ids else None
