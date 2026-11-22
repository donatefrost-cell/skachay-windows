"""Install or uninstall Скачай as a native Windows user-level application."""

import argparse
import base64
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import winreg

from updater import APP_VERSION


APP_NAME = "Скачай"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Skachay"
APP_PATHS_KEY = r"Software\Microsoft\Windows\CurrentVersion\App Paths\Skachay.exe"
SHORTCUT_NAME = "Скачай.lnk"


def run_powershell(script):
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "PowerShell завершился с ошибкой.")
    return result.stdout.strip()


def special_folders():
    script = (
        "$OutputEncoding = [Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
        "$s = New-Object -ComObject WScript.Shell\n"
        "$d = @{ Desktop = $s.SpecialFolders.Item('Desktop'); Programs = $s.SpecialFolders.Item('Programs') }\n"
        "$d | ConvertTo-Json -Compress\n"
    )
    data = json.loads(run_powershell(script))
    return Path(data["Desktop"]), Path(data["Programs"])


def create_shortcut(shortcut_path, target_exe, working_dir, icon_path, description):
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)
    ps_shortcut = str(shortcut_path).replace("'", "''")
    ps_target = str(target_exe).replace("'", "''")
    ps_workdir = str(working_dir).replace("'", "''")
    ps_icon = str(icon_path).replace("'", "''")
    ps_desc = description.replace("'", "''")
    script = (
        "$s = New-Object -ComObject WScript.Shell\n"
        f"$sc = $s.CreateShortcut('{ps_shortcut}')\n"
        f"$sc.TargetPath = '{ps_target}'\n"
        f"$sc.WorkingDirectory = '{ps_workdir}'\n"
        f"$sc.IconLocation = '{ps_icon},0'\n"
        f"$sc.Description = '{ps_desc}'\n"
        "$sc.Save()\n"
    )
    run_powershell(script)


def notify_shell():
    try:
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except (AttributeError, OSError):
        pass
    try:
        subprocess.run(["ie4uinit.exe", "-show"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


def install_dir_path():
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise RuntimeError("Не найдена переменная среды LOCALAPPDATA.")
    return Path(local) / "Programs" / "Skachay"


def write_uninstaller(install_dir):
    ps1_path = install_dir / "uninstall.ps1"
    cmd_path = install_dir / "uninstall.cmd"
    ps1_body = r"""$ErrorActionPreference = 'SilentlyContinue'
$InstallDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Shell = New-Object -ComObject WScript.Shell
foreach ($Folder in @($Shell.SpecialFolders.Item('Desktop'), $Shell.SpecialFolders.Item('Programs'))) {
    if ($Folder) {
        $Link = Join-Path $Folder 'Скачай.lnk'
        if (Test-Path -LiteralPath $Link) {
            Remove-Item -LiteralPath $Link -Force
        }
    }
}
Remove-Item -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Skachay' -Recurse -Force
Remove-Item -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\App Paths\Skachay.exe' -Recurse -Force
Add-Type -MemberDefinition '[DllImport("shell32.dll")] public static extern void SHChangeNotify(int wEventId, int uFlags, IntPtr dwItem1, IntPtr dwItem2);' -Name 'Shell32Util' -Namespace 'Win32' -ErrorAction SilentlyContinue
try { [Win32.Shell32Util]::SHChangeNotify(0x08000000, 0, [IntPtr]::Zero, [IntPtr]::Zero) } catch {}
if (Test-Path -LiteralPath $InstallDir) {
    Start-Process -FilePath 'cmd.exe' -WindowStyle Hidden -ArgumentList "/c ping 127.0.0.1 -n 2 >nul & rmdir /s /q `"$InstallDir`""
}
"""
    ps1_path.write_text(ps1_body, encoding="utf-8-sig")
    cmd_path.write_text(
        '@echo off\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0uninstall.ps1"\r\n',
        encoding="utf-8",
    )
    return ps1_path


def register_windows(install_dir, exe_path, ps1_path):
    size_kb = max(1, sum(f.stat().st_size for f in install_dir.rglob("*") if f.is_file()) // 1024)
    uninstall_cmd = f'powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{ps1_path}"'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, f"{exe_path},0")
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, uninstall_cmd)
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, size_kb)
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APP_PATHS_KEY) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(exe_path))
        winreg.SetValueEx(key, "Path", 0, winreg.REG_SZ, str(install_dir))


def delete_reg_key(subkey):
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
    except FileNotFoundError:
        pass


def close_running():
    try:
        subprocess.run(
            ["taskkill.exe", "/IM", "Skachay.exe", "/T", "/F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
    time.sleep(0.5)


def install(close_existing=False):
    root = Path(__file__).resolve().parent
    source = root / "dist" / "Skachay"
    source_exe = source / "Skachay.exe"
    if not source_exe.is_file():
        raise FileNotFoundError(f"Не найдена сборка {source_exe}. Сначала выполните сборку PyInstaller.")

    if close_existing:
        close_running()

    install_dir = install_dir_path()
    install_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = install_dir.parent / (install_dir.name + ".staging")
    backup = install_dir.parent / (install_dir.name + ".old")
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(backup, ignore_errors=True)
    shutil.copytree(source, staging)
    try:
        if install_dir.exists():
            try:
                install_dir.rename(backup)
            except OSError as error:
                shutil.rmtree(staging, ignore_errors=True)
                raise RuntimeError(
                    "Не удалось обновить установленное приложение. Закройте запущенный «Скачай» и повторите попытку."
                ) from error
        staging.rename(install_dir)
    except BaseException:
        if not install_dir.exists() and backup.exists():
            backup.rename(install_dir)
        shutil.rmtree(staging, ignore_errors=True)
        raise
    shutil.rmtree(backup, ignore_errors=True)

    exe_path = install_dir / "Skachay.exe"
    icon_asset = install_dir / "_internal" / "assets" / "skachay.ico"
    icon_path = icon_asset if icon_asset.is_file() else exe_path
    ps1_path = write_uninstaller(install_dir)
    desktop, programs = special_folders()
    desktop_lnk = desktop / SHORTCUT_NAME
    start_lnk = programs / SHORTCUT_NAME
    create_shortcut(desktop_lnk, exe_path, install_dir, icon_path, "Скачай — загрузка видео и фото")
    create_shortcut(start_lnk, exe_path, install_dir, icon_path, "Скачай — загрузка видео и фото")
    register_windows(install_dir, exe_path, ps1_path)
    notify_shell()

    print(f"Установлено: {exe_path}")
    print(f"Ярлык на Рабочем столе: {desktop_lnk}")
    print(f"Ярлык в меню «Пуск»: {start_lnk}")


def uninstall():
    desktop, programs = special_folders()
    for folder in (desktop, programs):
        shortcut = folder / SHORTCUT_NAME
        if shortcut.exists():
            shortcut.unlink()
    delete_reg_key(UNINSTALL_KEY)
    delete_reg_key(APP_PATHS_KEY)
    install_dir = install_dir_path()
    if install_dir.exists():
        shutil.rmtree(install_dir)
    notify_shell()
    print(f"Удалено: {install_dir}")


def main():
    parser = argparse.ArgumentParser(description="Установка и удаление «Скачай» на Windows.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--install", action="store_true", help="Установить приложение и создать ярлыки (по умолчанию).")
    group.add_argument("--uninstall", action="store_true", help="Удалить приложение, ярлыки и записи реестра.")
    parser.add_argument("--close-running", action="store_true", help="Закрыть запущенный процесс Skachay.exe перед установкой.")
    args = parser.parse_args()
    if args.uninstall:
        uninstall()
    else:
        install(close_existing=args.close_running)


if __name__ == "__main__":
    main()
