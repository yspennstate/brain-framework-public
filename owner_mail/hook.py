"""Prompt hook: print the owner's open answers for this agent before it does anything else.

Wire it as a UserPromptSubmit hook (Claude Code) or the equivalent in another runtime. The agent id comes from
AGENT_ID, or from the hook's JSON input (session_id, shortened to its first eight hex digits).
"""
import json
import os
import sys

from replies import open_items


def agent_id(stdin_text):
    if os.environ.get("AGENT_ID"):
        return os.environ["AGENT_ID"]
    try:
        sid = json.loads(stdin_text or "{}").get("session_id", "")
    except ValueError:
        sid = ""
    return "claude-" + sid.replace("-", "")[:8] if sid else ""


def render(items):
    if not items:
        return ""
    lines = [f"[owner-mail] The owner answered ({len(items)} open). Do what his words say first, then ack:"]
    for r in items[:5]:
        who = "" if r.get("agent") else " (unassigned: take it if it is yours)"
        lines.append(f"  {r['msg_id']} {r['kind']}{who} | {r['subject'][:80]}")
        lines.append("    " + r["words"][:400].replace("\n", " "))
    lines.append("  python replies.py ack <id> --agent <your id> --did \"what you did\"")
    return "\n".join(lines)


if __name__ == "__main__":
    out = render(open_items(agent_id(sys.stdin.read() if not sys.stdin.isatty() else "")))
    if out:
        print(out)
