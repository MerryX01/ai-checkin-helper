' Silently runs the daily check-in for one platform (no console window).
' Usage: wscript.exe run_hidden.vbs <platform>
' Logs: logs\checkin_console.log (stdout) + logs\checkin.log (structured).
Option Explicit
Dim fso, shell, scriptDir, platform, args

Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)

platform = ""
If WScript.Arguments.Count > 0 Then platform = WScript.Arguments(0)

args = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & scriptDir & "\run_daily.ps1"""
If Len(platform) > 0 Then
    args = args & " -Platform """ & platform & """"
End If

Set shell = CreateObject("WScript.Shell")
shell.Run "powershell.exe " & args, 0, False
