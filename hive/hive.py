"""A shared thought stream for several agents working on one machine (the "hive").

Each agent appends one short status line per step (what it is doing, what comes next, what it needs). Every agent can
read the newest line of each of the others, plus pinned standing context whose keywords touch its own work. Lines are
status only: a line that looks like it carries a credential, a key file or a test/solution path is refused before it
is written, and agents running as evaluation arms see nothing.

    python hive/hive.py say --agent <id> --doing "..." [--next "..."] [--needs "..."]
    python hive/hive.py show [--agent <id>] [--n 8] [--chars 1200]
    python hive/hive.py needs
    python hive/hive.py pins [--context "<text>"]
    python hive/hive.py hook          # PostToolUse: post the tool's own description as this session's step
    python hive/hive.py prompt-hook   # UserPromptSubmit: show the others' newest lines and any matching pins

Files live in <brain home>/hive/: STREAM.jsonl (one JSON object per line) and PINNED.json (a list of
{"id", "keys", "text"}; a key is a word or phrase matched as a whole word, "re:<regex>", or "*" for everyone).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

SECRET_RE = re.compile(
    r"(gh[pousr]_[A-Za-z0-9_]{8,}|github_pat_[A-Za-z0-9_]{8,}|sk-(?:ant-|proj-)?[A-Za-z0-9_-]{8,}|"
    r"AIza[0-9A-Za-z_-]{16,}|(?:AKIA|ASIA)[0-9A-Z]{12,}|xox[a-z]-[0-9A-Za-z-]{10,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|-----BEGIN [A-Z0-9 ]*(?:PRIVATE KEY|CERTIFICATE)|"
    r"https?://[^/\s:@]+:[^/\s@]+@|"
    r"\b(?:api[_-]?key|refresh_token|access_token|client_secret|private_key|password|passwd|bearer\s+\S{8,})\b|"
    r"\.(?:pem|p12|pfx|key)\b)", re.I)
EVAL_RE = re.compile(
    r"(?:(?:^|[/\s\"'`])(?:solutions?|tests?|answers?|verifiers?|oracles?)/|"
    r"\b(?:solve\.(?:sh|py)|solution\.(?:md|py|txt|json)|test_outputs\.py|answer\.(?:txt|json|md)|"
    r"answer\s+key|ground[_\s-]?truth)\b)", re.I)
ARM_ENV = ("HIVE_OFF", "EVAL_ARM", "BRAIN_OFF", "NO_BRAIN")
ARM_PATH = re.compile(r"(?:^|/)(?:arm[^/]*|trials?|harbor|cold[_-]?arm|no[_-]?brain|eval[_-]?arm)(?:/|$)", re.I)
POST_EVERY = 10
SHOW_EVERY = 5 * 60


def hive_dir() -> Path:
    try:
        from .config import resolve_home
        base = Path(resolve_home())
    except Exception:
        base = Path(os.environ.get("BRAIN_HOME") or (Path.home() / ".brain"))
    d = base / "hive"
    d.mkdir(parents=True, exist_ok=True)
    return d


def is_blocked(text: str) -> bool:
    """Checked on the full text, before any cleaning or truncation."""
    norm = (text or "").replace("\\", "/")
    return bool(SECRET_RE.search(norm) or EVAL_RE.search(norm))


def is_eval_arm(payload: dict | None = None) -> bool:
    if any(os.environ.get(k) for k in ARM_ENV):
        return True
    payload = payload or {}
    for raw in (payload.get("cwd"), os.getcwd()):
        if raw and ARM_PATH.search(str(raw).replace("\\", "/")):
            return True
    return False


def _clean(s: str, limit: int = 300) -> str:
    return " ".join(str(s or "").split())[:limit]


def say(agent: str, doing: str, next_: str = "", needs: str = "", auto: bool = False) -> bool:
    raw = " ".join((agent, doing, next_, needs))
    if is_blocked(raw) or not doing.strip():
        return False
    rec = {"ts": time.time(), "at": time.strftime("%Y-%m-%d %H:%M"), "agent": _clean(agent, 60),
           "doing": _clean(doing), "next": _clean(next_), "needs": _clean(needs)}
    if auto:
        rec["auto"] = True
    with open(hive_dir() / "STREAM.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return True


def read(tail_bytes: int = 400_000) -> list[dict]:
    p = hive_dir() / "STREAM.jsonl"
    if not p.exists():
        return []
    with open(p, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - tail_bytes))
        lines = f.read().decode("utf-8", "replace").splitlines()
    if size > tail_bytes:
        lines = lines[1:]
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def show(me: str = "", n: int = 8, chars: int = 1200) -> str:
    newest: dict[str, dict] = {}
    for r in read():
        if r.get("agent") and r.get("agent") != me:
            newest[r["agent"]] = r
    rows = sorted(newest.values(), key=lambda r: r.get("ts", 0), reverse=True)[:n]
    out, used = [], 0
    for r in rows:
        line = "%s %s: %s" % (str(r.get("at", ""))[-5:], r.get("agent"), r.get("doing", ""))
        if r.get("needs"):
            line += " | needs: " + r["needs"]
        if used + len(line) > chars:
            break
        out.append(line)
        used += len(line) + 1
    return "\n".join(out)


def needs() -> list[str]:
    newest: dict[str, dict] = {}
    for r in read():
        if r.get("agent"):
            newest[r["agent"]] = r
    return ["%s: %s" % (a, r["needs"]) for a, r in newest.items() if r.get("needs")]


def _key_hit(key: str, ctx: str) -> bool:
    if key == "*":
        return True
    if key.startswith("re:"):
        return bool(re.search(key[3:], ctx))
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(key.lower()) + r"(?![a-z0-9])", ctx))


def pins(context: str = "", me: str = "", limit: int = 2) -> list[tuple[str, str]]:
    try:
        data = json.loads((hive_dir() / "PINNED.json").read_text(encoding="utf-8"))
    except Exception:
        return []
    mine = " ".join(r.get("doing", "") for r in read() if me and r.get("agent") == me)
    ctx = (context + " " + mine).lower()
    out = []
    for p in data:
        if any(_key_hit(str(k), ctx) for k in p.get("keys", [])):
            out.append((str(p.get("id", "?")), _clean(p.get("text", ""), 600)))
        if len(out) >= limit:
            break
    return out


def _state() -> tuple[Path, dict]:
    p = hive_dir() / ".hook_state.json"
    try:
        return p, json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return p, {}


def _save_state(p: Path, st: dict) -> None:
    now = time.time()
    st = {k: v for k, v in st.items() if now - v < 86400}
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st), encoding="utf-8")
    os.replace(tmp, p)


def _session_agent(d: dict) -> str:
    return "agent-" + str(d.get("session_id") or "")[:8]


def post_tool_hook(d: dict) -> None:
    if d.get("agent_id") or d.get("agent_type") or is_eval_arm(d) or not d.get("session_id"):
        return
    ti = d.get("tool_input") or {}
    raw = " ".join(str(ti.get(k) or "") for k in ("description", "file_path", "command"))
    if is_blocked(raw):
        return
    tool = str(d.get("tool_name") or "")
    if tool in ("Bash", "PowerShell"):
        doing = str(ti.get("description") or "")
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        doing = ("edited " if tool != "Write" else "wrote ") + os.path.basename(str(ti.get("file_path") or ""))
    else:
        return
    p, st = _state()
    key = "p:" + str(d["session_id"])[:8]
    now = time.time()
    if now - st.get(key, 0) < POST_EVERY:
        return
    if say(_session_agent(d), doing, auto=True):
        st[key] = now
        _save_state(p, st)


def prompt_hook(d: dict) -> str:
    if d.get("agent_id") or d.get("agent_type") or is_eval_arm(d):
        return ""
    me = _session_agent(d) if d.get("session_id") else ""
    p, st = _state()
    key = "s:" + me
    now = time.time()
    if me and now - st.get(key, 0) < SHOW_EVERY:
        return ""
    lines = ["[hive-pin %s] %s" % pin for pin in pins(str(d.get("prompt") or ""), me)]
    body = show(me)
    if body:
        lines.append("[hive] what the other agents are doing:\n" + body)
    if me:
        st[key] = now
        _save_state(p, st)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m brain.hive")
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("say")
    s.add_argument("--agent", required=True)
    s.add_argument("--doing", required=True)
    s.add_argument("--next", default="")
    s.add_argument("--needs", default="")
    s = sp.add_parser("show")
    s.add_argument("--agent", default="")
    s.add_argument("--n", type=int, default=8)
    s.add_argument("--chars", type=int, default=1200)
    sp.add_parser("needs")
    s = sp.add_parser("pins")
    s.add_argument("--context", default="")
    sp.add_parser("hook")
    sp.add_parser("prompt-hook")
    x = ap.parse_args(argv)
    if x.cmd == "say":
        if not say(x.agent, x.doing, x.next, x.needs):
            print("refused: empty, or the line looks like it carries a credential or a test/solution path")
            return 1
        print("said")
    elif x.cmd == "show":
        print(show(x.agent, x.n, x.chars) or "(nobody has posted yet)")
    elif x.cmd == "needs":
        print("\n".join(needs()) or "(no open needs)")
    elif x.cmd == "pins":
        for pid, text in pins(x.context):
            print("[%s] %s" % (pid, text))
    elif x.cmd in ("hook", "prompt-hook"):
        try:
            d = json.load(sys.stdin) or {}
        except Exception:
            return 0
        try:
            if x.cmd == "hook":
                post_tool_hook(d)
            else:
                out = prompt_hook(d)
                if out:
                    print(out)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
