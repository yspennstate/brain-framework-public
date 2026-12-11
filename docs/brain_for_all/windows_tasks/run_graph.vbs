' Runs the brain graph's capture or build with no window at all: SW_HIDE at creation, and pythonw has no console.
' Task action: wscript.exe //B "%USERPROFILE%\.claude\brain_graph\bin\run_graph.vbs" capture   (or build, or fast)
' The run's exit code becomes the task's result, so a failed run shows in Task Scheduler instead of reading as 0.
' Public copy: the home folder is read from %USERPROFILE%; schedule_brain.py writes your pythonw path below.
Dim sh, mode, home, pyw
Set sh = CreateObject("WScript.Shell")
home = sh.ExpandEnvironmentStrings("%USERPROFILE%")
pyw = "pythonw.exe"
mode = "capture"
If WScript.Arguments.Count > 0 Then mode = WScript.Arguments(0)
sh.CurrentDirectory = home & "\.claude\brain_graph"
WScript.Quit sh.Run("""" & pyw & """ """ & home & "\.claude\brain_graph\bin\run_graph.py"" " & mode, 0, True)