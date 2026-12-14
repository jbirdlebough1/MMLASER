[Setup]
AppName=MMLASER - MillMage Laser Extension
AppVersion=0.1.0
AppPublisher=CLE Open Source
DefaultDirName={autopf}\MMLASER
DefaultGroupName=MMLASER
PrivilegesRequired=admin
OutputDir=D:\MMLASER\dist
OutputBaseFilename=MMLASER_Setup
Compression=lzma2/normal
SolidCompression=yes
SetupIconFile=D:\MMLASER\mmlaser.ico
UninstallDisplayIcon={app}\mmlaser.ico
DisableDirPage=no
DisableProgramGroupPage=yes
DisableWelcomePage=no
CloseApplications=no
RestartApplications=no
ArchitecturesInstallIn64BitMode=x64compatible
UsedUserAreasWarning=no

[Dirs]
Name: "{app}"; Permissions: users-modify
Name: "{app}\config"; Permissions: users-modify
Name: "{app}\output"; Permissions: users-modify

[Files]
Source: "D:\MMLASER\core\*"; DestDir: "{app}\core"; Flags: recursesubdirs createallsubdirs ignoreversion; Excludes: "__pycache__, *.pyc"
Source: "D:\MMLASER\tools\*"; DestDir: "{app}\tools"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "D:\MMLASER\config\lasers.json"; DestDir: "{app}\config"; Flags: onlyifdoesntexist uninsneveruninstall
Source: "D:\MMLASER\installer\webtools_mm_laser.json"; DestDir: "{app}\installer"; Flags: ignoreversion
Source: "D:\MMLASER\installer\post_install.py"; DestDir: "{app}\installer"; Flags: ignoreversion
Source: "D:\MMLASER\mmlaser.ico"; DestDir: "{app}"; Flags: ignoreversion

; Bundled Python 3.11 minimal runtime for stdlib + HTTP/XML/Win32 execution
Source: "D:\MMLASER\installer\python311._pth"; DestDir: "{app}\python_runtime"; Flags: ignoreversion
Source: "C:\Program Files\CLE\python_runtime\*.exe"; DestDir: "{app}\python_runtime"; Flags: onlyifdoesntexist
Source: "C:\Program Files\CLE\python_runtime\*.dll"; DestDir: "{app}\python_runtime"; Flags: onlyifdoesntexist
Source: "C:\Program Files\CLE\python_runtime\LICENSE.txt"; DestDir: "{app}\python_runtime"; Flags: onlyifdoesntexist
Source: "C:\Program Files\CLE\python_runtime\DLLs\*"; DestDir: "{app}\python_runtime\DLLs"; Flags: recursesubdirs createallsubdirs onlyifdoesntexist
Source: "C:\Program Files\CLE\python_runtime\Lib\*"; DestDir: "{app}\python_runtime\Lib"; Flags: recursesubdirs createallsubdirs ignoreversion; Excludes: "*.pyc, __pycache__, test, tests, site-packages\*"

[Icons]
Name: "{commonprograms}\MMLASER\MMLASER Laser Extension"; Filename: "{app}\python_runtime\pythonw.exe"; Parameters: """{app}\core\server.py"""; WorkingDir: "{app}"; IconFilename: "{app}\mmlaser.ico"
Name: "{commonprograms}\MMLASER\Uninstall MMLASER"; Filename: "{uninstallexe}"; IconFilename: "{app}\mmlaser.ico"
Name: "{commonstartup}\MMLASER Server"; Filename: "{app}\python_runtime\pythonw.exe"; Parameters: """{app}\core\server.py"""; WorkingDir: "{app}"

[Run]
Filename: "{app}\python_runtime\python.exe"; Parameters: """{app}\installer\post_install.py"" --skip-server-start"; WorkingDir: "{app}"; StatusMsg: "Registering MillMage WebTools -> Laser and Tool Library..."; Flags: runhidden waituntilterminated
Filename: "{app}\python_runtime\pythonw.exe"; Parameters: """{app}\core\server.py"""; WorkingDir: "{app}"; StatusMsg: "Starting MMLASER daemon on port 8085..."; Flags: runasoriginaluser nowait

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command ""Get-NetTCPConnection -LocalPort 8085 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {{ Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }}; Get-CimInstance Win32_Process | Where-Object {{ ($_.Name -like 'python*') -and ($_.CommandLine -like '*MMLASER*server.py*') }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}"""; Flags: runhidden; RunOnceId: "MMLASER_StopServer"

[Registry]
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "MMLASER_Server"; ValueData: """{app}\python_runtime\pythonw.exe"" ""{app}\core\server.py"""; Flags: uninsdeletevalue
