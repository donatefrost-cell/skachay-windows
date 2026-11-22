"""Package dist/Skachay into an end-user Windows ZIP with a standalone PowerShell installer."""

import hashlib
from pathlib import Path
import shutil
import zipfile

from updater import APP_VERSION, CHECKSUM_ASSET, RELEASE_ASSET


ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
SOURCE_DIR = DIST / "Skachay"
STAGE_DIR = DIST / "release_stage"
ZIP_PATH = DIST / RELEASE_ASSET
SUMS_PATH = DIST / CHECKSUM_ASSET


INSTALL_PS1 = f"""param([switch]$Quiet)
$ErrorActionPreference = 'Stop'
$BundleDir = Join-Path $PSScriptRoot 'Skachay'
$ExeSrc = Join-Path $BundleDir 'Skachay.exe'
if (-not (Test-Path -LiteralPath $ExeSrc)) {{
    throw "Не найден файл $ExeSrc. Распакуйте весь архив перед установкой."
}}

Write-Host "Закрываю запущенный «Скачай» (если открыт)..." -ForegroundColor Cyan
Get-Process -Name 'Skachay' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 500

$InstallDir = Join-Path $env:LOCALAPPDATA 'Programs\\Skachay'
$ParentDir = Split-Path -Parent $InstallDir
$StagingDir = Join-Path $ParentDir 'Skachay.staging'
$BackupDir = Join-Path $ParentDir 'Skachay.old'
New-Item -ItemType Directory -Path $ParentDir -Force | Out-Null

foreach ($Dir in @($StagingDir, $BackupDir)) {{
    if (Test-Path -LiteralPath $Dir) {{
        Remove-Item -LiteralPath $Dir -Recurse -Force
    }}
}}

Write-Host "Копирую файлы программы в $InstallDir..." -ForegroundColor Cyan
Copy-Item -LiteralPath $BundleDir -Destination $StagingDir -Recurse -Force

try {{
    if (Test-Path -LiteralPath $InstallDir) {{
        Move-Item -LiteralPath $InstallDir -Destination $BackupDir -Force
    }}
    Move-Item -LiteralPath $StagingDir -Destination $InstallDir -Force
}} catch {{
    if ((-not (Test-Path -LiteralPath $InstallDir)) -and (Test-Path -LiteralPath $BackupDir)) {{
        Move-Item -LiteralPath $BackupDir -Destination $InstallDir -Force -ErrorAction SilentlyContinue
    }}
    if (Test-Path -LiteralPath $StagingDir) {{
        Remove-Item -LiteralPath $StagingDir -Recurse -Force -ErrorAction SilentlyContinue
    }}
    throw
}}

if (Test-Path -LiteralPath $BackupDir) {{
    Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
}}

$ExePath = Join-Path $InstallDir 'Skachay.exe'
$IconAsset = Join-Path $InstallDir '_internal\\assets\\skachay.ico'
$IconPath = if (Test-Path -LiteralPath $IconAsset) {{ $IconAsset }} else {{ $ExePath }}

$UninstallPs1 = Join-Path $InstallDir 'uninstall.ps1'
$UninstallCmd = Join-Path $InstallDir 'uninstall.cmd'
$UninstallBody = @'
$ErrorActionPreference = 'SilentlyContinue'
$InstallDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Get-Process -Name 'Skachay' -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 400
$Shell = New-Object -ComObject WScript.Shell
foreach ($Folder in @($Shell.SpecialFolders.Item('Desktop'), $Shell.SpecialFolders.Item('Programs'))) {{
    if ($Folder) {{
        $Link = Join-Path $Folder 'Скачай.lnk'
        if (Test-Path -LiteralPath $Link) {{ Remove-Item -LiteralPath $Link -Force }}
    }}
}}
Remove-Item -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Skachay' -Recurse -Force
Remove-Item -Path 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\Skachay.exe' -Recurse -Force
Add-Type -MemberDefinition '[DllImport("shell32.dll")] public static extern void SHChangeNotify(int wEventId, int uFlags, IntPtr dwItem1, IntPtr dwItem2);' -Name 'Shell32Util' -Namespace 'Win32' -ErrorAction SilentlyContinue
try {{ [Win32.Shell32Util]::SHChangeNotify(0x08000000, 0, [IntPtr]::Zero, [IntPtr]::Zero) }} catch {{}}
if (Test-Path -LiteralPath $InstallDir) {{
    Start-Process -FilePath 'cmd.exe' -WindowStyle Hidden -ArgumentList "/c ping 127.0.0.1 -n 2 >nul & rmdir /s /q `"$InstallDir`""
}}
'@
[System.IO.File]::WriteAllText($UninstallPs1, $UninstallBody, [System.Text.UTF8Encoding]::new($true))
[System.IO.File]::WriteAllText($UninstallCmd, "@echo off`r`npowershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"%~dp0uninstall.ps1`"`r`n", [System.Text.Encoding]::ASCII)

$Shell = New-Object -ComObject WScript.Shell
foreach ($Folder in @($Shell.SpecialFolders.Item('Desktop'), $Shell.SpecialFolders.Item('Programs'))) {{
    if ($Folder) {{
        New-Item -ItemType Directory -Path $Folder -Force | Out-Null
        $Shortcut = $Shell.CreateShortcut((Join-Path $Folder 'Скачай.lnk'))
        $Shortcut.TargetPath = $ExePath
        $Shortcut.WorkingDirectory = $InstallDir
        $Shortcut.IconLocation = "$IconPath,0"
        $Shortcut.Description = 'Скачай — загрузка видео, аудио и фото'
        $Shortcut.Save()
    }}
}}

$SizeBytes = (Get-ChildItem -LiteralPath $InstallDir -Recurse -File | Measure-Object Length -Sum).Sum
$SizeKb = [Math]::Max(1, [int][Math]::Floor($SizeBytes / 1024))
$RegUninstall = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Skachay'
New-Item -Path $RegUninstall -Force | Out-Null
Set-ItemProperty -Path $RegUninstall -Name 'DisplayName' -Value 'Скачай'
Set-ItemProperty -Path $RegUninstall -Name 'DisplayVersion' -Value '{APP_VERSION}'
Set-ItemProperty -Path $RegUninstall -Name 'Publisher' -Value 'Скачай'
Set-ItemProperty -Path $RegUninstall -Name 'DisplayIcon' -Value "$ExePath,0"
Set-ItemProperty -Path $RegUninstall -Name 'InstallLocation' -Value $InstallDir
Set-ItemProperty -Path $RegUninstall -Name 'UninstallString' -Value "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$UninstallPs1`""
Set-ItemProperty -Path $RegUninstall -Name 'EstimatedSize' -Value $SizeKb -Type DWord
Set-ItemProperty -Path $RegUninstall -Name 'NoModify' -Value 1 -Type DWord
Set-ItemProperty -Path $RegUninstall -Name 'NoRepair' -Value 1 -Type DWord

$RegAppPath = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\Skachay.exe'
New-Item -Path $RegAppPath -Force | Out-Null
Set-ItemProperty -Path $RegAppPath -Name '(Default)' -Value $ExePath
Set-ItemProperty -Path $RegAppPath -Name 'Path' -Value $InstallDir

Add-Type -MemberDefinition '[DllImport("shell32.dll")] public static extern void SHChangeNotify(int wEventId, int uFlags, IntPtr dwItem1, IntPtr dwItem2);' -Name 'Shell32Util2' -Namespace 'Win32' -ErrorAction SilentlyContinue
try {{ [Win32.Shell32Util2]::SHChangeNotify(0x08000000, 0, [IntPtr]::Zero, [IntPtr]::Zero) }} catch {{}}

Write-Host ""
Write-Host "Готово! «Скачай {APP_VERSION}» установлен в $InstallDir" -ForegroundColor Green
Write-Host "Настройки, очередь и история загрузок сохраняются отдельно в %LOCALAPPDATA%\\Скачай."
if (-not $Quiet) {{
    $Answer = Read-Host "Запустить «Скачай» сейчас? (Y/n)"
    if ($Answer -eq '' -or $Answer -match '^[YyДд]') {{
        Start-Process -FilePath $ExePath -WorkingDirectory $InstallDir
    }}
}}
"""


INSTALL_CMD = (
    "@echo off\r\n"
    "chcp 65001 >nul\r\n"
    "powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"%~dp0install_release.ps1\"\r\n"
    "if errorlevel 1 (\r\n"
    "    echo.\r\n"
    "    echo Установка завершилась с ошибкой.\r\n"
    "    pause\r\n"
    ")\r\n"
)


README_TXT = f"""Скачай {APP_VERSION} для Windows 10 / 11 (x64)
=========================================

Способ 1 (рекомендуется — установка с ярлыками):
1. Распакуйте весь архив в любую временную папку.
2. Запустите файл «Установить Скачай.cmd» (Python не требуется).
3. Программа установится в %LOCALAPPDATA%\\Programs\\Skachay и создаст ярлыки на Рабочем столе и в меню «Пуск».

Способ 2 (без установки):
- Откройте папку Skachay и запустите Skachay.exe.

Обновления:
- В будущих версиях «Скачай» сам сообщит о выходе обновления в Настройках («О приложении»)
  и обновит программу в один клик с проверкой SHA-256 — без удаления старой версии и потери истории.

Лицензии встроенных компонентов (yt-dlp, FFmpeg, Node.js) указаны в Skachay\\_internal\\THIRD-PARTY.txt.
"""


def main():
    exe = SOURCE_DIR / "Skachay.exe"
    if not exe.is_file():
        raise FileNotFoundError(f"Сначала выполните сборку PyInstaller: отсутствует {exe}")

    shutil.rmtree(STAGE_DIR, ignore_errors=True)
    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copytree(SOURCE_DIR, STAGE_DIR / "Skachay")
        (STAGE_DIR / "install_release.ps1").write_text(INSTALL_PS1, encoding="utf-8-sig")
        (STAGE_DIR / "Установить Скачай.cmd").write_text(INSTALL_CMD, encoding="utf-8")
        (STAGE_DIR / "README.txt").write_text(README_TXT, encoding="utf-8-sig")

        ZIP_PATH.unlink(missing_ok=True)
        with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in sorted(STAGE_DIR.rglob("*")):
                if item.is_file():
                    zf.write(item, item.relative_to(STAGE_DIR).as_posix())

        with ZIP_PATH.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest().lower()
        SUMS_PATH.write_text(f"{digest}  {RELEASE_ASSET}\n", encoding="utf-8")

        size_mb = ZIP_PATH.stat().st_size / (1024 * 1024)
        print(f"Упакован релиз: {ZIP_PATH} ({size_mb:.1f} MB)")
        print(f"SHA-256: {digest}")
    finally:
        shutil.rmtree(STAGE_DIR, ignore_errors=True)


if __name__ == "__main__":
    main()
