"""Put the owner's email answers in front of the agent that asked.

The owner answers an agent's report from Gmail. That answer is a message Gmail itself wrote in the report's thread: it
carries In-Reply-To, while the API-sent report does not. scan finds those answers, looks up which agent signed the
report (registry.jsonl, written by send.py, or else the last agent id quoted in the thread), and keeps them in
replies.jsonl. hook.py shows each open answer to its agent on every prompt until the agent runs ack.

A new mail the owner writes to himself (no In-Reply-To) is an order. If it names an agent id it goes to that agent;
if it names none it is shown to every agent until one runs take.

    python replies.py scan [--days 3]                       # read-only Gmail; run it every few minutes
    python replies.py list [--agent ID]                     # open answers and orders
    python replies.py take MSGID --agent ID                 # claim an unassigned order
    python replies.py ack MSGID --agent ID --did "what I did"
"""
import argparse
import base64
import html as htmlmod
import os
import re
import time

from common import AGENT_RE, address, append_jsonl, now, read_jsonl, signer, state_dir

QUOTE_CUT = re.compile(r"\n\s*On .{5,200}wrote:\s*\n|\n-{2,} ?Original Message", re.S)


def own_words(body):
    """The answer without the quoted report under it."""
    return QUOTE_CUT.split(body or "", maxsplit=1)[0].strip()


def text_of(payload):
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "replace")
    for part in payload.get("parts", []) or []:
        t = text_of(part)
        if t:
            return t
    if payload.get("mimeType") == "text/html" and payload.get("body", {}).get("data"):
        raw = base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "replace")
        return htmlmod.unescape(re.sub(r"<[^>]+>", " ", raw))
    return ""


def classify(headers, body, me, thread_agents):
    """Decide what a message is. Returns (kind, agent) with kind in {"reply", "order", None}.

    headers: dict of lower-case header names. thread_agents: agents that signed
    earlier messages in the same thread, newest last."""
    sender = re.sub(r".*<|>.*", "", headers.get("from", "")).strip().lower()
    if sender != me.lower():
        return None, None
    tos = [re.sub(r".*<|>.*", "", x).strip().lower() for x in headers.get("to", "").split(",") if x.strip()]
    if any(t != me.lower() for t in tos):
        return None, None          # mail to anyone else is not part of this loop
    if headers.get("x-agent-report"):
        return None, None          # an agent's own report (send.py marks every one), not something the owner typed
    if not headers.get("in-reply-to"):
        ids = AGENT_RE.findall(own_words(body))
        return "order", (ids[0] if ids else None)
    return "reply", (thread_agents[-1] if thread_agents else None)


def scan(days):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    me = address()
    d = state_dir()
    creds = Credentials.from_authorized_user_file(os.environ["OWNER_MAIL_READ_TOKEN"],
                                                  ["https://www.googleapis.com/auth/gmail.readonly"])
    g = build("gmail", "v1", credentials=creds, cache_discovery=False)
    registry = {r["gmail_id"]: r["agent"] for r in read_jsonl(d / "registry.jsonl") if r.get("agent")}
    known = {r["msg_id"] for r in read_jsonl(d / "replies.jsonl")}
    res = g.users().messages().list(userId="me", q=f"newer_than:{days}d from:{me}", maxResults=200).execute()
    added = 0
    for ref in res.get("messages", []):
        if ref["id"] in known or ref["id"] in registry:
            continue
        m = g.users().messages().get(userId="me", id=ref["id"], format="full").execute()
        h = {x["name"].lower(): x["value"] for x in m["payload"].get("headers", [])}
        body = text_of(m["payload"])
        thread_agents = []
        if h.get("in-reply-to"):
            t = g.users().threads().get(userId="me", id=m["threadId"], format="full").execute()
            for tm in t.get("messages", []):
                if tm["id"] == m["id"]:
                    break
                th = {x["name"].lower(): x["value"] for x in tm["payload"].get("headers", [])}
                a = registry.get(tm["id"]) or signer(th.get("x-agent-report", "")) or signer(text_of(tm["payload"]))
                if a:
                    thread_agents.append(a)
        kind, agent = classify(h, body, me, thread_agents)
        if not kind:
            continue
        append_jsonl(d / "replies.jsonl", {"msg_id": m["id"], "thread": m["threadId"], "kind": kind, "agent": agent,
                                          "subject": h.get("subject", "")[:200], "words": own_words(body)[:4000],
                                          "date": h.get("date", ""), "seen_at": now()})
        added += 1
    print(f"scan: {added} new")


def open_items(agent, d=None, t=None):
    d = d or state_dir()
    t = time.time() if t is None else t
    acks = read_jsonl(d / "acks.jsonl")
    done = {(a["msg_id"], a["agent"]) for a in acks if a.get("action") == "ack"}
    done_any = {a["msg_id"] for a in acks if a.get("action") == "ack"}
    taken = {a["msg_id"]: a["agent"] for a in acks if a.get("action") == "take"}
    out = []
    for r in read_jsonl(d / "replies.jsonl"):
        owner = r.get("agent") or taken.get(r["msg_id"])
        if owner:
            if owner == agent and (r["msg_id"], agent) not in done:
                out.append(r)
        elif r["msg_id"] not in done_any:
            out.append(r)          # nobody's yet: everyone sees it until someone takes it
    return out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("scan"); a.add_argument("--days", type=int, default=3)
    a = sub.add_parser("list"); a.add_argument("--agent", default="")
    for name in ("take", "ack"):
        a = sub.add_parser(name); a.add_argument("msg_id"); a.add_argument("--agent", required=True)
        a.add_argument("--did", default="")
    x = ap.parse_args()
    if x.cmd == "scan":
        scan(x.days)
    elif x.cmd == "list":
        for r in open_items(x.agent):
            print(r["msg_id"], r["kind"], r.get("agent") or "(unassigned)", "|", r["subject"], "|", r["words"][:300])
    else:
        if x.cmd == "ack" and not x.did:
            raise SystemExit("ack needs --did: say what you did with the answer")
        append_jsonl(state_dir() / "acks.jsonl", {"msg_id": x.msg_id, "agent": x.agent, "action": x.cmd,
                                                 "did": x.did, "at": now()})
        print(x.cmd, x.msg_id, "by", x.agent)


if __name__ == "__main__":
    main()
