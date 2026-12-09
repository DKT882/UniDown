' Launches Universal Downloader silently without opening a CMD console window
Set fso = CreateObject("Scripting.FileSystemObject")
rootDir = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
exeDist = fso.BuildPath(rootDir, "dist\UniversalDownloader\UniversalDownloader.exe")
venvGui = fso.BuildPath(rootDir, ".venv\Scripts\universal-downloader.exe")

Set shell = CreateObject("WScript.Shell")
If fso.FileExists(exeDist) Then
    shell.Run Chr(34) & exeDist & Chr(34), 1, False
ElseIf fso.FileExists(venvGui) Then
    shell.Run Chr(34) & venvGui & Chr(34), 1, False
Else
    MsgBox "Universal Downloader is not built or installed in .venv yet.", vbExclamation, "Universal Downloader"
End If

