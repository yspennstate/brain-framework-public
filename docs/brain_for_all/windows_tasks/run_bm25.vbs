' Refreshes the recall index (bm25.py refresh) with no window at all: SW_HIDE at creation, and pythonw has no console.
' Task action: wscript.exe //B "%USERPROFILE%\.claude\dreaming\run_bm25.vbs"
' The run's exit code becomes the task's result, so a failed refresh shows in Task Scheduler instead of reading as 0.
' schedule_brain.py writes the pythonw path below when it installs this file.
Dim sh, home, pyw
Set sh = CreateObject("WScript.Shell")
home = sh.ExpandEnvironmentStrings("%USERPROFILE%")
pyw = "pythonw.exe"
sh.CurrentDirectory = home & "\.claude\dreaming"
WScript.Quit sh.Run("""" & pyw & """ -B """ & home & "\.claude\dreaming\bm25.py"" refresh", 0, True)
