"""test_task_checklist_store_flag.py - the command the checklist hook prints reaches the store the hook wrote to.

A brain that runs with HOME set to a generation folder keeps its checklist there, while an agent's shell has the
account's HOME. The hook printed a bare command, so `working <id>` read another store and answered "no entry" for an
id the hook had just made. Now the printed command carries --store when the hook's store is not the one the account's
home would use, and --store names the store outright.

    python test_task_checklist_store_flag.py

 S1 the hook, run with HOME at a throwaway generation folder, registers an ask and prints --store "<that store>"
    (POSIX only: on Windows HOME is the account profile and the line stays bare)
 S2 the printed command, run with HOME at a second throwaway folder, finds the entry: working, then done
 S3 --store with a folder that holds no entry answers "no entry" and writes nothing into the first store
 S4 a bare command (no --store) from the account's home finds the entry through the pointer the hook left there
 S5 an account with a store of its own is not redirected by a pointer: the bare command answers from its own store
 S6 only a hook run writes the pointer: a command run under the generation HOME leaves it alone
The account's home is a throwaway folder too (TASK_CHECKLIST_ACCOUNT_HOME), so this runs on Windows as well;
the real account's store and home are never opened.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "task_checklist_hook.py")
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  " + detail[:300]) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


ACCT = None


def run(home, args, stdin=None):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("TASK_CHECKLIST", "CODEX_", "CLAUDE_", "AGENT_MESH"))}
    env.update(HOME=home, USERPROFILE=home, PYTHONIOENCODING="utf-8", TASK_CHECKLIST_ACCOUNT_HOME=ACCT)
    p = subprocess.run([sys.executable, "-I", HOOK] + args, input=stdin, capture_output=True, text=True,
                       encoding="utf-8", env=env, cwd=home, timeout=120)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def main():
    global ACCT
    gen = tempfile.mkdtemp(prefix="tc_gen_")
    other = tempfile.mkdtemp(prefix="tc_shell_")
    empty = tempfile.mkdtemp(prefix="tc_empty_")
    ACCT = tempfile.mkdtemp(prefix="tc_acct_")
    own = tempfile.mkdtemp(prefix="tc_own_")
    try:
        os.makedirs(os.path.join(ACCT, ".claude"))
        os.makedirs(os.path.join(gen, "brain-repo", "12_cognitive_architecture"))
        store = os.path.join(gen, "brain-repo", "12_cognitive_architecture", "task_checklist")
        payload = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "11111111-2222-3333-4444-555555555555",
                              "prompt": "please write a short summary of the quarterly sales figures and email it to the team",
                              "cwd": gen, "transcript_path": os.path.join(gen, "t.jsonl")})
        rc, out = run(gen, ["--hook", "--runtime", "claude"], payload)
        st_p = os.path.join(store, "state.json")
        entries = {}
        if os.path.exists(st_p):
            st = json.load(open(st_p, encoding="utf-8"))
            entries = st.get("entries") or st.get("tasks") or {}
        ids = list(entries.keys()) if isinstance(entries, dict) else [e.get("id") for e in entries]
        m = re.search(r'--store "([^"]+)"', out)
        check("S1 the hook registers the ask in the generation store and prints --store for it",
              rc == 0 and bool(ids) and bool(m) and os.path.realpath(m.group(1)) == os.path.realpath(store),
              "rc %d ids %s out %s" % (rc, ids, out))
        if not (ids and m):
            return 1
        tid = ids[-1]
        rc1, o1 = run(other, ["--store", m.group(1), "working", tid, "writing the summary"])
        rc2, o2 = run(other, ["--store", m.group(1), "done", tid, "summary sent"])
        view = open(os.path.join(store, "CHECKLIST.md"), encoding="utf-8").read() \
            if os.path.exists(os.path.join(store, "CHECKLIST.md")) else ""
        check("S2 the printed command, from another HOME, finds the entry",
              rc1 == 0 and rc2 == 0 and "no entry" not in (o1 + o2).lower() and "summary sent" in view,
              (o1 + o2)[:300])
        before = open(st_p, encoding="utf-8").read()
        rc3, o3 = run(other, ["--store", os.path.join(empty, "tc"), "working", tid, "wrong store"])
        check("S3 --store at an empty folder answers no entry and leaves the first store alone",
              "no entry" in o3.lower() and open(st_p, encoding="utf-8").read() == before, o3[:300])
        ptr = os.path.join(ACCT, ".claude", "task_checklist_store")
        run(gen, ["--hook", "--runtime", "claude"], payload)   # the store exists from the first run, the pointer from the second
        ptr_written = os.path.isfile(ptr)
        os.remove(ptr) if ptr_written else None
        run(gen, ["note", tid, "a command, not a hook run"])
        check("S6 only a hook run writes the pointer", ptr_written and not os.path.isfile(ptr))
        run(gen, ["--hook", "--runtime", "claude"], payload)
        rc4, o4 = run(ACCT, ["note", tid, "noted from the account shell"])
        view = open(os.path.join(store, "CHECKLIST.md"), encoding="utf-8").read()
        check("S4 a bare command from the account's home reaches the store through the pointer",
              os.path.isfile(ptr) and rc4 == 0 and "no entry" not in o4.lower()
              and "noted from the account shell" in open(st_p, encoding="utf-8").read(), o4[:300])
        before = open(st_p, encoding="utf-8").read()
        saved = ACCT
        ACCT = own
        run(own, ["--hook", "--runtime", "claude"], payload.replace(gen, own))
        os.makedirs(os.path.join(own, ".claude"), exist_ok=True)
        shutil.copy(ptr, os.path.join(own, ".claude", "task_checklist_store"))
        rc5, o5 = run(own, ["working", tid, "should not reach the generation store"])
        ACCT = saved
        check("S5 an account with its own store ignores the pointer",
              os.path.isfile(os.path.join(own, ".claude", "task_checklist", "state.json"))
              and open(st_p, encoding="utf-8").read() == before, o5[:300])
    finally:
        for d in (gen, other, empty, ACCT, own):
            shutil.rmtree(d, ignore_errors=True)
    print("FAIL" if FAILS else "PASS", "- 6 controls, %d failed" % len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    if "-h" in sys.argv[1:] or "--help" in sys.argv[1:]:
        print(__doc__)
        raise SystemExit(0)
    sys.exit(main())
