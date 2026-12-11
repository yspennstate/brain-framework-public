"""test_merge_hooks_update.py - re-running the installer over an older hooks file wires nothing twice.

    python bootstrap/test_merge_hooks_update.py

 U1 one changed line in a group adds only that line; the unchanged handlers in the group stay single
 U2 the old ungated error-graph line is replaced by the gated one, not kept beside it
 U3 a second run with the same template changes nothing
 U4 a line whose Windows command changed is updated in place
 U5 a fresh file gets every generated group
 U6 the same on a POSIX install, where the old line names the graph only by ERROR_GRAPH_MODE (hex path, no
    commandWindows)
 U7 a hook whose command line changed (a new flag) is rewritten in place, not wired twice
 U8 a hook of the user's own on a script of the same name in another folder is kept
Only a temporary folder is written.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("install", os.path.join(HERE, "install.py"))
inst = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inst)
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + detail[:300]))
    if not ok:
        FAILS.append(name)


def h(cmd, win=None):
    d = {"type": "command", "command": cmd}
    if win:
        d["commandWindows"] = win
    return d


OLD_GRAPH = h("py -B -c \"import runpy;runpy.run_path('error_graph/hook.py')\"", "py -B C:\\d\\error_graph\\hook.py")
NEW_GRAPH = h("py -B -c \"import os,sys;os.path.exists('error_graph_runtime/ENABLED') or sys.exit(0)\"",
              "py -B C:\\d\\error_graph_gate.py")


def scripts(cfg, event):
    return [x.get("commandWindows") or x["command"] for g in cfg["hooks"].get(event, []) for x in g.get("hooks", [])]


def main():
    tmp = tempfile.mkdtemp(prefix="mh_")
    try:
        p = os.path.join(tmp, "hooks.json")
        old = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [h("py -B reflex.py", "py -B C:\\d\\reflex.py"),
                                                                     OLD_GRAPH,
                                                                     h("py -B guard.py", "py -B C:\\d\\guard.py")]}]}}
        json.dump(old, open(p, "w"))
        gen = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [h("py -B reflex.py", "py -B C:\\d\\reflex2.py"),
                                                                     NEW_GRAPH,
                                                                     h("py -B guard.py", "py -B C:\\d\\guard.py")]}]}}
        inst.merge_hooks(p, gen, True)
        cur = json.load(open(p))
        s = scripts(cur, "PreToolUse")
        check("U1 unchanged handlers stay single", len(s) == 3 and len(set(s)) == 3, str(s))
        check("U2 the ungated graph line is replaced", not any("error_graph\\hook.py" in x for x in s)
              and sum("error_graph_gate.py" in x for x in s) == 1, str(s))
        check("U4 a changed Windows command is updated in place", "py -B C:\\d\\reflex2.py" in s, str(s))
        before = open(p).read()
        n = inst.merge_hooks(p, gen, True)
        check("U3 a second run changes nothing", n == 0 and open(p).read() == before)
        q = os.path.join(tmp, "fresh.json")
        inst.merge_hooks(q, gen, True)
        check("U5 a fresh file gets every group", len(scripts(json.load(open(q)), "PreToolUse")) == 3)
        hexp = "2f686f6d652f612f2e636c617564652f647265616d696e672f6572726f725f6772617068"
        old_posix = h("py -B -c \"import os,runpy,sys;os.environ['ERROR_GRAPH_MODE']='shadow';"
                      "p=bytes.fromhex('%s').decode('utf-8');runpy.run_path(os.path.join(p,'hook.py'))\"" % hexp)
        new_posix = h("py -B -c \"import os,runpy,sys;p=bytes.fromhex('%s').decode('utf-8');"
                      "f=os.path.join(os.path.dirname(p),'error_graph_runtime','ENABLED');os.path.exists(f) or sys.exit(0);"
                      "os.environ['ERROR_GRAPH_MODE']='shadow';runpy.run_path(os.path.join(p,'hook.py'))\"" % hexp)
        r = os.path.join(tmp, "posix.json")
        json.dump({"hooks": {"Stop": [{"hooks": [h("py -B stop.py"), old_posix]}]}}, open(r, "w"))
        inst.merge_hooks(r, {"hooks": {"Stop": [{"hooks": [h("py -B stop.py"), new_posix]}]}}, True)
        s = scripts(json.load(open(r)), "Stop")
        check("U6 a POSIX install's old graph line is replaced, not kept beside the new one",
              len(s) == 2 and sum("ENABLED" in x for x in s) == 1 and sum("ERROR_GRAPH_MODE" in x for x in s) == 1, str(s))
        u = os.path.join(tmp, "flag.json")
        json.dump({"hooks": {"Stop": [{"hooks": [h("py -B /h/.claude/dreaming/stop.py --old"),
                                                 h("py -B /h/mine/stop.py")]}]}}, open(u, "w"))
        inst.merge_hooks(u, {"hooks": {"Stop": [{"hooks": [h("py -B /h/.claude/dreaming/stop.py --new")]}]}}, True)
        s = scripts(json.load(open(u)), "Stop")
        check("U7 a changed command line is rewritten in place", s.count("py -B /h/.claude/dreaming/stop.py --new") == 1
              and not any("--old" in x for x in s), str(s))
        check("U8 the user's own hook in another folder is kept", "py -B /h/mine/stop.py" in s and len(s) == 2, str(s))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("FAIL" if FAILS else "PASS", "- 8 controls, %d failed" % len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    if "-h" in sys.argv[1:] or "--help" in sys.argv[1:]:
        print(__doc__)
        raise SystemExit(0)
    sys.exit(main())
