#!/usr/bin/env python3
"""schedule_brain.py - install the background jobs that keep an installed brain learning.

Several layers of the brain are built by jobs that run on a clock, not inside a session (docs/LINKING.md):

  dream          nightly         dreaming/run_dream.py: indexes, reflexes, and the night edge builders
  bm25-refresh   every 15 min    dreaming/bm25.py refresh: new memories become searchable, fresh wiki links
  graph-fast     every 5 min     brain_graph/bin/run_graph.py fast: new transcript touches into the fast layer
  graph-capture  every hour      brain_graph/bin/run_graph.py capture: touch events, then the learner
  graph-build    every 6 hours   brain_graph/bin/run_graph.py build: rebuild the use-learned graph store

If none of these run, the brain still answers, but recall's graph lane never learns from use and the night
builders only run when someone starts a dream by hand. This script writes one job per line above for the
operating system it runs on:

  macOS    launchd agents in ~/Library/LaunchAgents (label prefix local.brain.)
  Linux    systemd user units in ~/.config/systemd/user (brain-<job>.service / .timer)
  Windows  the task definitions in docs/brain_for_all/windows_tasks/, registered with schtasks /Create /XML

It prints what it would do and changes nothing unless --apply is given. --apply writes the files; it loads
them only with --load as well, so a person can read the files first. --remove takes them away again.

Usage:
  python scripts/schedule_brain.py                    # show the plan
  python scripts/schedule_brain.py --apply            # write the job files
  python scripts/schedule_brain.py --apply --load     # write and start them
  python scripts/schedule_brain.py --remove [--load]  # delete them (and unload)
  options: --only dream,graph-capture   --python /path/to/python   --home DIR (for a test home)

Before the first graph capture: it reads up to 40 days of transcripts, so check free disk first.
"""
import argparse
import os
import platform
import shlex
import shutil
import subprocess
import sys

JOBS = [
    # name, script under the brain home, arguments, kind, value
    # kind "interval": seconds between runs; kind "daily": (hour, minute)
    ("dream", "dreaming/run_dream.py", [], "daily", (4, 30)),
    ("bm25-refresh", "dreaming/bm25.py", ["refresh"], "interval", 15 * 60),
    ("graph-fast", "brain_graph/bin/run_graph.py", ["fast"], "interval", 5 * 60),
    ("graph-capture", "brain_graph/bin/run_graph.py", ["capture"], "interval", 60 * 60),
    ("graph-build", "brain_graph/bin/run_graph.py", ["build"], "interval", 6 * 60 * 60),
]
WINDOWS_XML = {
    "dream": "BrainDream.xml",
    "graph-fast": "BrainGraphFast5m.xml",
    "graph-capture": "BrainGraphCapture1h.xml",
    "graph-build": "BrainGraphBuild6h.xml",
    "bm25-refresh": "BrainBM25Refresh15m.xml",
}
# hidden launchers the Windows tasks call: shipped name -> where it goes under the brain home, and which jobs need it
WINDOWS_VBS = [
    ("run_graph.vbs", ("brain_graph", "bin"), ("graph-fast", "graph-capture", "graph-build")),
    ("run_bm25.vbs", ("dreaming",), ("bm25-refresh",)),
]
LABEL = "local.brain."
SOURCE = "schedule_brain.py"  # written into each Windows task it creates; --remove deletes only tasks carrying it


def existing_launchd(agents, job):
    """Another LaunchAgent that already runs this job's script with its arguments (any path), or None."""
    import plistlib
    script = job[1].rsplit("/", 1)[-1]
    try:
        names = sorted(os.listdir(agents))
    except OSError:
        return None
    for n in names:
        if not n.endswith(".plist") or n.startswith(LABEL):
            continue
        try:
            with open(os.path.join(agents, n), "rb") as fh:
                argv = [str(x) for x in plistlib.load(fh).get("ProgramArguments", [])]
        except Exception:
            continue
        for i, a in enumerate(argv):
            if os.path.basename(a) == script and argv[i + 1:i + 1 + len(job[2])] == job[2]:
                return n
    return None


def windows_xml_marked(src):
    """The shipped task definition with SOURCE in its RegistrationInfo, as UTF-16 text for schtasks."""
    import re
    raw = open(src, "rb").read()
    t = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig")
    t = re.sub(r'encoding="[^"]*"', 'encoding="UTF-16"', t, count=1)
    # the task runs as the person installing it: schtasks refuses a definition whose UserId is the placeholder
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    domain = os.environ.get("USERDOMAIN") or ""
    t = t.replace("{{USER}}", ("%s\\%s" % (domain, user)) if domain and user else user)
    if "<Source>" in t:
        t = re.sub(r"<Source>.*?</Source>", "<Source>%s</Source>" % SOURCE, t, count=1, flags=re.S)
    else:
        t = t.replace("<RegistrationInfo>", "<RegistrationInfo>\n    <Source>%s</Source>" % SOURCE, 1)
    return t


def windows_task_is_ours(task):
    p = subprocess.run(["schtasks", "/Query", "/TN", task, "/XML"], capture_output=True)
    if p.returncode != 0:
        return None  # no such task
    out = p.stdout
    try:
        text = out.decode("utf-16") if out[:2] in (b"\xff\xfe", b"\xfe\xff") else out.decode("utf-8", "replace")
    except Exception:
        text = out.decode("latin-1")
    return ("<Source>%s</Source>" % SOURCE) in text


def brain_home(home):
    return os.path.join(home, ".claude")


def job_cmd(py, home, job):
    name, script, args, _, _ = job
    path = os.path.join(brain_home(home), *script.split("/"))
    return [py, "-B", path] + args, path


def plist(label, argv, workdir, log, kind, value):
    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    args = "\n".join("    <string>%s</string>" % esc(a) for a in argv)
    if kind == "interval":
        when = "  <key>StartInterval</key>\n  <integer>%d</integer>" % value
    else:
        when = ("  <key>StartCalendarInterval</key>\n  <dict>\n    <key>Hour</key>\n    <integer>%d</integer>\n"
                "    <key>Minute</key>\n    <integer>%d</integer>\n  </dict>" % value)
    return """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>%s</string>
  <key>ProgramArguments</key>
  <array>
%s
  </array>
  <key>WorkingDirectory</key>
  <string>%s</string>
%s
  <key>RunAtLoad</key>
  <false/>
  <key>Nice</key>
  <integer>10</integer>
  <key>LowPriorityIO</key>
  <true/>
  <key>ProcessType</key>
  <string>Background</string>
  <key>StandardOutPath</key>
  <string>%s</string>
  <key>StandardErrorPath</key>
  <string>%s</string>
</dict>
</plist>
""" % (esc(label), args, esc(workdir), when, esc(log), esc(log))


def systemd_units(name, argv, workdir, kind, value):
    service = """[Unit]
Description=brain %s

[Service]
Type=oneshot
WorkingDirectory=%s
ExecStart=%s
Nice=10
IOSchedulingClass=idle
""" % (name, workdir, " ".join(shlex.quote(a) for a in argv))
    if kind == "interval":
        when = "OnBootSec=%ds\nOnUnitActiveSec=%ds" % (min(value, 600), value)
    else:
        when = "OnCalendar=*-*-* %02d:%02d:00\nPersistent=true" % value
    timer = """[Unit]
Description=brain %s timer

[Timer]
%s

[Install]
WantedBy=timers.target
""" % (name, when)
    return service, timer


def run(cmd, load):
    print("   $ " + " ".join(shlex.quote(c) for c in cmd))
    if load:
        p = subprocess.run(cmd, capture_output=True, text=True)
        out = (p.stdout + p.stderr).strip()
        print("     rc %d%s" % (p.returncode, (": " + out[:300]) if out else ""))
        return p.returncode
    return 0


def main():
    ap = argparse.ArgumentParser(description="install the brain's background jobs")
    ap.add_argument("--apply", action="store_true", help="write the job files")
    ap.add_argument("--load", action="store_true", help="also start (or with --remove, stop) them")
    ap.add_argument("--remove", action="store_true", help="delete the job files")
    ap.add_argument("--only", default="", help="comma-separated job names")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--home", default=os.path.expanduser("~"))
    ap.add_argument("--os", default=platform.system(), help=argparse.SUPPRESS)
    a = ap.parse_args()
    home = os.path.abspath(a.home)
    want = set(x.strip() for x in a.only.split(",") if x.strip())
    jobs = [j for j in JOBS if not want or j[0] in want]
    unknown = want - set(j[0] for j in JOBS)
    if unknown:
        sys.exit("unknown job(s): %s" % ", ".join(sorted(unknown)))
    write = a.apply or a.remove
    mode = "remove" if a.remove else ("apply" if a.apply else "plan only (nothing changes; add --apply)")
    print("brain jobs, %s, home %s: %s" % (a.os, home, mode))
    missing = 0
    for job in jobs:
        argv, path = job_cmd(a.python, home, job)
        if not os.path.exists(path) and not (a.os == "Windows" and job[0] in WINDOWS_XML):
            print("  [missing] %s: %s is not installed; run bootstrap/install.py first" % (job[0], path))
            missing += 1
    logdir = os.path.join(brain_home(home), "logs", "scheduled")
    rc = 0

    if a.os == "Darwin":
        agents = os.path.join(home, "Library", "LaunchAgents")
        uid = str(os.getuid()) if hasattr(os, "getuid") else "UID"
        for job in jobs:
            name, _, _, kind, value = job
            argv, path = job_cmd(a.python, home, job)
            label = LABEL + name
            dest = os.path.join(agents, label + ".plist")
            print("  %s -> %s" % (name, dest))
            if a.remove:
                rc |= run(["launchctl", "bootout", "gui/%s/%s" % (uid, label)], a.load)
                if write and os.path.exists(dest):
                    os.remove(dest)
                continue
            other = existing_launchd(agents, job)
            if other:
                print("     skipped: %s already runs this job" % other)
                continue
            body = plist(label, argv, os.path.dirname(path), os.path.join(logdir, name + ".log"), kind, value)
            if write:
                os.makedirs(agents, exist_ok=True)
                os.makedirs(logdir, exist_ok=True)
                with open(dest, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(body)
                if shutil.which("plutil"):
                    run(["plutil", "-lint", dest], True)
            rc |= run(["launchctl", "bootstrap", "gui/%s" % uid, dest], a.load)

    elif a.os == "Linux":
        units = os.path.join(home, ".config", "systemd", "user")
        for job in jobs:
            name, _, _, kind, value = job
            argv, path = job_cmd(a.python, home, job)
            svc, tmr = systemd_units(name, argv, os.path.dirname(path), kind, value)
            base = os.path.join(units, "brain-" + name)
            print("  %s -> %s.service / .timer" % (name, base))
            if a.remove:
                rc |= run(["systemctl", "--user", "disable", "--now", "brain-%s.timer" % name], a.load)
                for ext in (".service", ".timer"):
                    if write and os.path.exists(base + ext):
                        os.remove(base + ext)
                continue
            if write:
                os.makedirs(units, exist_ok=True)
                for ext, body in ((".service", svc), (".timer", tmr)):
                    with open(base + ext, "w", encoding="utf-8", newline="\n") as fh:
                        fh.write(body)
        if not a.remove:
            rc |= run(["systemctl", "--user", "daemon-reload"], a.load)
            for job in jobs:
                rc |= run(["systemctl", "--user", "enable", "--now", "brain-%s.timer" % job[0]], a.load)
        print("  (jobs stop at logout unless lingering is on: loginctl enable-linger $USER)")

    elif a.os == "Windows":
        here = os.path.dirname(os.path.abspath(__file__))
        xmldir = os.path.join(os.path.dirname(here), "docs", "brain_for_all", "windows_tasks")
        # the launchers name pythonw by path; write the one beside --python (no console), else --python itself
        pyw = os.path.join(os.path.dirname(os.path.abspath(a.python)), "pythonw.exe")
        if not os.path.exists(pyw):
            pyw = os.path.abspath(a.python)
        for vbs, sub, needed_by in WINDOWS_VBS:
            vbs_src = os.path.join(xmldir, vbs)
            vbs_dst = os.path.join(brain_home(home), *(sub + (vbs,)))
            if a.remove or not any(j[0] in needed_by for j in jobs):
                continue
            import re
            if os.path.exists(vbs_dst):
                # An existing launcher is kept, unless the pythonw it names by full path is gone (an older
                # install wrote one machine's path, and its task then fails every run without a window).
                with open(vbs_dst, encoding="utf-8", newline="") as fh:
                    old = re.search(r'^pyw = "([^"\r\n]*)"', fh.read(), flags=re.M)
                if not old or not os.path.isabs(old.group(1)) or os.path.exists(old.group(1)):
                    continue
                print("  %s names a missing %s; rewriting its pythonw line" % (vbs_dst, old.group(1)))
                vbs_src = vbs_dst
            print("  %s -> %s (pythonw %s)" % (vbs, vbs_dst, pyw))
            if a.apply and os.path.exists(vbs_src):
                with open(vbs_src, encoding="utf-8", newline="") as fh:  # keep the CRLF line ends
                    text = fh.read()
                text = re.sub(r'^pyw = "[^"\r\n]*"', lambda m: 'pyw = "%s"' % pyw.replace('"', ""), text,
                              count=1, flags=re.M)
                os.makedirs(os.path.dirname(vbs_dst), exist_ok=True)
                with open(vbs_dst, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
        for job in jobs:
            name = job[0]
            xml = WINDOWS_XML.get(name)
            task = os.path.splitext(xml)[0] if xml else "Brain" + name.replace("-", "")
            if a.remove:
                ours = windows_task_is_ours(task)
                if ours is None:
                    print("  %s: no task %s" % (name, task))
                elif not ours:
                    print("  %s: task %s was not made by this script; left as it is" % (name, task))
                else:
                    rc |= run(["schtasks", "/Delete", "/TN", task, "/F"], a.load)
                continue
            if not xml:
                argv, path = job_cmd(a.python, home, job)
                print("  %s: no task definition shipped; create a task that runs: %s (every %d min), launched "
                      "through a hidden wscript launcher so no console window appears"
                      % (name, " ".join(argv), job[4] // 60))
                continue
            src = os.path.join(xmldir, xml)
            exists = subprocess.run(["schtasks", "/Query", "/TN", task], capture_output=True).returncode == 0
            if exists:
                print("  %s: task %s already exists; left as it is" % (name, task))
                continue
            marked = os.path.join(logdir, task + ".xml")
            print("  %s -> task %s from %s" % (name, task, src))
            if a.apply:
                os.makedirs(logdir, exist_ok=True)
                with open(marked, "w", encoding="utf-16") as fh:
                    fh.write(windows_xml_marked(src))
            rc |= run(["schtasks", "/Create", "/TN", task, "/XML", marked], a.load and a.apply)
    else:
        sys.exit("no scheduler support for %s; run the jobs above with your own scheduler" % a.os)

    if not write:
        print("plan only: nothing was written. --apply writes the files, --apply --load also starts them.")
    elif a.remove:
        print("removed what this script had made%s." % ("" if a.load else "; add --load to also stop running jobs"))
    elif not a.load:
        print("files written; nothing started. Read them, then run the commands above or add --load.")
    if missing:
        print("%d job(s) point at scripts that are not installed yet." % missing)
    return 1 if rc else 0


if __name__ == "__main__":
    sys.exit(main())
