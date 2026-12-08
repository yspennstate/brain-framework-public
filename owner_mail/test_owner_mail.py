import base64
import tempfile
import unittest
from pathlib import Path

from common import append_jsonl, signer
from replies import classify, open_items, own_words
from send import check

ME = "owner@example.org"


class OwnerMailTests(unittest.TestCase):
    def test_signer_takes_last_id(self):
        self.assertEqual(signer("quoting claude-11111111 ... signed claude-eeeeeeee"), "claude-eeeeeeee")
        self.assertIsNone(signer("no id here"))

    def test_send_refuses_unsigned_and_over_cap(self):
        self.assertIn("unsigned", check("s", "<p>hi</p>", [], [], 5))
        rows = [{"t": 1000.0}] * 5
        self.assertIn("cap", check("s", "claude-ffffffff", [], rows, 5, t=1001.0))
        self.assertIsNone(check("s", "claude-ffffffff", [], rows, 5, t=1000.0 + 90000))

    def test_reply_goes_to_last_signer_in_thread(self):
        h = {"from": ME, "to": ME, "in-reply-to": "<x@y>", "message-id": "<a@b>"}
        self.assertEqual(classify(h, "do it", ME, ["codex-aaaaaaaa", "claude-bbbbbbbb"]),
                         ("reply", "claude-bbbbbbbb"))

    def test_order_and_agent_report_are_told_apart(self):
        h = {"from": ME, "to": ME, "message-id": "<a@b>"}
        report = dict(h, **{"x-agent-report": "claude-cccccccc"})
        self.assertEqual(classify(report, "disk report, claude-cccccccc", ME, []), (None, None))
        self.assertEqual(classify(h, "please look at the disk", ME, []), ("order", None))
        self.assertEqual(classify(h, "claude-cccccccc please look at the disk", ME, []), ("order", "claude-cccccccc"))

    def test_built_report_carries_the_marker(self):
        from send import build_message
        m = build_message(ME, "s", "<p>signed claude-dddddddd</p>", [])
        self.assertEqual(m["X-Agent-Report"], "claude-dddddddd")

    def test_thread_fallback_finds_the_signer_in_the_plain_part(self):
        import email
        from send import build_message
        from replies import text_of
        raw = build_message(ME, "s", "<p>report, signed claude-dddddddd</p>", []).as_bytes()
        msg = email.message_from_bytes(raw)

        def payload(part):
            p = {"mimeType": part.get_content_type(), "parts": [payload(x) for x in part.get_payload()]
                 if part.is_multipart() else []}
            if not part.is_multipart():
                p["body"] = {"data": base64.urlsafe_b64encode(part.get_payload(decode=True)).decode()}
            return p
        self.assertEqual(signer(text_of(payload(msg))), "claude-dddddddd")

    def test_mail_to_a_third_party_is_ignored(self):
        h = {"from": ME, "to": "someone@else.org", "in-reply-to": "<x@y>", "message-id": "<a@b>"}
        self.assertEqual(classify(h, "hi", ME, ["claude-bbbbbbbb"]), (None, None))

    def test_quote_is_cut(self):
        self.assertEqual(own_words("yes go\n\nOn Tue, 8 Dec 2026, someone wrote:\n> report"), "yes go")

    def test_open_items_take_and_ack(self):
        d = Path(tempfile.mkdtemp())
        append_jsonl(d / "replies.jsonl", {"msg_id": "m1", "kind": "order", "agent": None, "subject": "", "words": ""})
        append_jsonl(d / "replies.jsonl", {"msg_id": "m2", "kind": "reply", "agent": "claude-aaaaaaaa", "subject": "", "words": ""})
        self.assertEqual({r["msg_id"] for r in open_items("claude-aaaaaaaa", d)}, {"m1", "m2"})
        self.assertEqual({r["msg_id"] for r in open_items("claude-bbbbbbbb", d)}, {"m1"})
        append_jsonl(d / "acks.jsonl", {"msg_id": "m1", "agent": "claude-bbbbbbbb", "action": "take"})
        self.assertEqual({r["msg_id"] for r in open_items("claude-aaaaaaaa", d)}, {"m2"})
        append_jsonl(d / "acks.jsonl", {"msg_id": "m2", "agent": "claude-aaaaaaaa", "action": "ack"})
        self.assertEqual(open_items("claude-aaaaaaaa", d), [])


if __name__ == "__main__":
    unittest.main()
