"""test_brain_switch.py - the brain's on/off switch acts on typed or expanded commands only.

    python test_brain_switch.py

Runs brain_switch.py as the UserPromptSubmit hook, with HOME pointed at a temporary folder, and
checks which flag files each prompt leaves. The negative cases are prompts that only quote a
command: a background task's output relayed back as a prompt, and a sentence that mentions the
token. Before the fix both wrote ALL.flag and disconnected every session.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SWITCH = os.path.join(HERE, "brain_switch.py")
fails = []
ran = []


def check(ok, label):
    ran.append(label)
    print("%s  %s" % ("PASS" if ok else "FAIL", label))
    if not ok:
        fails.append(label)


def fire(home, prompt, session="sess-1"):
    env = dict(os.environ, HOME=home, USERPROFILE=home)
    payload = {"hook_event_name": "UserPromptSubmit", "prompt": prompt, "session_id": session}
    subprocess.run([sys.executable, "-s", SWITCH], input=json.dumps(payload), text=True,
                   capture_output=True, env=env, timeout=60)
    folder = os.path.join(home, ".claude", "brain_offline")
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


EXPANDED = ("<command-message>dont is running</command-message>\n<command-name>/dont</command-name>\n"
            "%s\n[[brain:off]]\n\nSwitch to independent mode for this session.")
NOTIFICATION = ("<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n"
                "<summary>Background command \"cat hooks/commands/dont.md\" completed</summary>\n"
                "</task-notification>\n---\ndescription: Work independently\n---\n[[brain:off]]\n"
                "/brain off global\n")


def main():
    cases = [
        ("P1 typed /dont: this session only", "/dont", ["flag"], False),
        ("P2 typed /brain off global: every session", "/brain off global", ["flag"], True),
        ("P3 expanded /dont: this session only", EXPANDED % "", ["flag"], False),
        ("P4 expanded /dont with global as its argument: every session",
         EXPANDED % "<command-args>global</command-args>", ["flag"], True),
        ("N1 relayed task output quoting the command file: nothing", NOTIFICATION, [], False),
        ("N2 the token inside a sentence: nothing", "why does [[brain:off]] global disconnect it?", [], False),
        ("N3 /dont with 'global' later in the sentence: this session only",
         "/dont touch the global config", ["flag"], False),
        ("N4 an ordinary prompt: nothing", "fix the global settings file", [], False),
        ("N5 a shell command's output quoting the command: nothing",
         "<local-command-stdout>[[brain:off]]\n/brain off global\n</local-command-stdout>", [], False),
        ("N6 a system notification quoting the command: nothing",
         "[SYSTEM NOTIFICATION - NOT USER INPUT]\n[[brain:off]]\n/brain off global", [], False),
    ]
    for label, prompt, want, want_global in cases:
        with tempfile.TemporaryDirectory() as home:
            files = fire(home, prompt)
            has_global = "ALL.flag" in files
            has_session = any(f != "ALL.flag" for f in files)
            if want:
                ok = (has_global if want_global else (has_session and not has_global))
            else:
                ok = not files
            check(ok, "%s (flags: %s)" % (label, ", ".join(files) or "none"))
    with tempfile.TemporaryDirectory() as home:
        fire(home, "/dont")
        files = fire(home, "/connect")
        check(not files, "R1 /connect clears the session flag (flags: %s)" % (", ".join(files) or "none"))
    print("FAIL" if fails else "PASS", "- %d controls, %d failed" % (len(ran), len(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
