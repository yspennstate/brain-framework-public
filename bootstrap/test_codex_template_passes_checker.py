"""test_codex_template_passes_checker.py - the Codex template, rendered as the installer renders it, passes the checker.

    python bootstrap/test_codex_template_passes_checker.py

dreaming/codex_warning_acceptance.py keeps its own list of approved Codex hooks and their counts. A hook added to
hooks/hooks.codex.template.json without a matching line there turned every public install's start-of-session check
red (24 failures until 11 Dec 2026). This test renders the template with the installer's own expand() into a
throwaway home, copies the dreaming scripts there, and runs the checker on it, the Windows contract on Windows and
the simpler POSIX one elsewhere.

 C1 the rendered template passes the checker
 C2 the same file with one unknown hook added is refused (the check can fail)
Only a temporary folder is written.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + detail[:600]))
    if not ok:
        FAILS.append(name)


def main():
    spec = importlib.util.spec_from_file_location("install", os.path.join(HERE, "install.py"))
    inst = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inst)
    tmp = tempfile.mkdtemp(prefix="cx_")
    try:
        dreaming = os.path.join(tmp, ".claude", "dreaming")
        shutil.copytree(os.path.join(REPO, "dreaming"), dreaming,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "logs", "tests"))
        tok = {"{{PYTHON}}": sys.executable, "{{DREAMING}}": dreaming,
               "{{ERROR_GRAPH_HEX}}": os.path.join(dreaming, "error_graph").encode("utf-8").hex()}
        text = open(os.path.join(REPO, "hooks", "hooks.codex.template.json"), encoding="utf-8").read()
        cfg = json.loads(inst.expand(text, tok, as_json=True))
        if os.name != "nt":                       # what install.py does to the rendered file off Windows
            for groups in cfg.get("hooks", {}).values():
                for g in groups:
                    for h in g.get("hooks", []):
                        h.pop("commandWindows", None)
                        if "-c " not in h.get("command", ""):
                            h["command"] = h.get("command", "").replace(chr(92), "/")
        good = os.path.join(tmp, "hooks.json")
        json.dump(cfg, open(good, "w", encoding="utf-8"), indent=2)
        env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, PYTHONIOENCODING="utf-8")
        checker = os.path.join(dreaming, "codex_warning_acceptance.py")

        def run(path):
            p = subprocess.run([sys.executable, checker, path, "--skip-wrapper-selftest"], capture_output=True,
                               text=True, encoding="utf-8", env=env, cwd=tmp, timeout=300)
            return p.returncode, (p.stdout or "") + (p.stderr or "")

        rc, out = run(good)
        check("C1 the rendered Codex template passes the checker", rc == 0, out)
        bad_cfg = json.loads(json.dumps(cfg))
        first = bad_cfg["hooks"]["UserPromptSubmit"][0]["hooks"]
        unknown = os.path.join(dreaming, "not_a_brain_hook.py")
        open(unknown, "w").write("pass\n")
        extra = {"type": "command", "timeout": 5, "command": '"%s" -B %s' % (sys.executable, unknown.replace(chr(92), "/"))}
        if os.name == "nt":
            extra["commandWindows"] = "%s -B %s" % (sys.executable, unknown)
        first.append(extra)
        bad = os.path.join(tmp, "hooks_bad.json")
        json.dump(bad_cfg, open(bad, "w", encoding="utf-8"), indent=2)
        rc2, out2 = run(bad)
        if os.name == "nt":
            check("C2 an unknown hook added to it is refused", rc2 != 0, out2)
        else:
            print("SKIP C2 - the POSIX contract checks that scripts exist and compile, not which scripts they are")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("FAIL" if FAILS else "PASS", "- %d failed" % len(FAILS))
    return 1 if FAILS else 0


if __name__ == "__main__":
    if "-h" in sys.argv[1:] or "--help" in sys.argv[1:]:
        print(__doc__)
        raise SystemExit(0)
    sys.exit(main())
