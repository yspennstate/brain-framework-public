"""Send a report from an agent to the owner.

    python send.py "<subject>" body.html [attachment ...]

The mail goes from OWNER_MAIL_ADDRESS to OWNER_MAIL_ADDRESS and to nobody else: the owner reads his own inbox, and an
agent cannot use this script to write to a third party. Sign the body with your agent id. The id is recorded against the
Gmail message id in registry.jsonl, which is how replies.py later knows whose question the owner is answering.
"""
import base64
import mimetypes
import sys
import time
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import make_msgid
import os

from common import address, append_jsonl, now, read_jsonl, signer, state_dir

MAX_ATTACH = 18_000_000


def build_message(to, subject, html, files):
    m = MIMEMultipart("mixed")
    m["To"], m["From"], m["Subject"] = to, to, subject
    m["Message-ID"] = make_msgid()
    m["X-Agent-Report"] = signer(html) or "unsigned"
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText("The report is the HTML part of this email. Sent by " + (signer(html) or "an unsigned agent") + ".",
                         "plain", "utf-8"))
    alt.attach(MIMEText(html, "html", "utf-8"))
    m.attach(alt)
    for f in files:
        major, minor = (mimetypes.guess_type(f)[0] or "application/octet-stream").split("/")
        p = MIMEBase(major, minor)
        with open(f, "rb") as fh:
            p.set_payload(fh.read())
        encoders.encode_base64(p)
        p.add_header("Content-Disposition", "attachment", filename=os.path.basename(f))
        m.attach(p)
    return m


def check(subject, html, files, sent_rows, cap, t=None):
    """Return None if the send may go, else the reason it may not."""
    t = time.time() if t is None else t
    if not subject.strip():
        return "empty subject"
    if not signer(html):
        return "unsigned body: write your agent id in it so the reply can find you"
    if sum(os.path.getsize(f) for f in files) > MAX_ATTACH:
        return "attachments over 18 MB"
    if len([r for r in sent_rows if r.get("t", 0) > t - 86400]) >= cap:
        return f"daily cap of {cap} reached"
    return None


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    subject, body, files = argv[0], argv[1], argv[2:]
    html = open(body, encoding="utf-8").read()
    d = state_dir()
    cap = int(os.environ.get("OWNER_MAIL_DAILY_CAP", "200"))
    why = check(subject, html, files, read_jsonl(d / "sent.jsonl"), cap)
    if why:
        raise SystemExit("refused: " + why)
    to = address()
    msg = build_message(to, subject, html, files)
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(os.environ["OWNER_MAIL_SEND_TOKEN"],
                                                  ["https://www.googleapis.com/auth/gmail.send"])
    g = build("gmail", "v1", credentials=creds, cache_discovery=False)
    r = g.users().messages().send(userId="me", body={"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}).execute()
    gid = r.get("id")
    append_jsonl(d / "sent.jsonl", {"t": time.time(), "at": now(), "subject": subject[:200], "id": gid})
    append_jsonl(d / "registry.jsonl", {"gmail_id": gid, "thread": r.get("threadId"), "agent": signer(html), "at": now()})
    print("sent", gid, "thread", r.get("threadId"))


if __name__ == "__main__":
    main(sys.argv[1:])
