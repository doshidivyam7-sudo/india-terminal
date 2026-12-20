' Starts the India Terminal server in the background, with no window.
' Does nothing if it is already running, so the startup shortcut and the logon task can both call it safely.
Set wmi = GetObject("winmgmts:\\.\root\cimv2")
Set running = wmi.ExecQuery("SELECT ProcessId FROM Win32_Process WHERE Name = 'cmd.exe' AND CommandLine LIKE '%india-terminal%serve.bat%'")
If running.Count > 0 Then WScript.Quit 0
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
CreateObject("WScript.Shell").Run """" & dir & "\serve.bat""", 0, False
