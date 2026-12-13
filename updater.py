"""GitHub Releases auto-updater and SHA-256 verified self-update helper."""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request as UrlRequest, build_opener
import zipfile


APP_VERSION = "0.1.1"
GITHUB_REPO = "donatefrost-cell/skachay-windows"
RELEASE_ASSET = "Skachay-Windows-x64.zip"
CHECKSUM_ASSET = "SHA256SUMS.txt"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"
LATEST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
ALLOWED_HOSTS = {
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    tag: str
    release_url: str
    asset_url: str
    checksum_url: str
    asset_size: int = 0
    notes: str = ""


def parse_version(value):
    cleaned = str(value or "").strip().lstrip("vV")
    nums = [int(part) for part in re.findall(r"\d+", cleaned)]
    return tuple(nums) if nums else (0,)


def is_newer(remote, current=APP_VERSION):
    r_parts = list(parse_version(remote))
    c_parts = list(parse_version(current))
    size = max(len(r_parts), len(c_parts))
    r_parts.extend([0] * (size - len(r_parts)))
    c_parts.extend([0] * (size - len(c_parts)))
    return tuple(r_parts) > tuple(c_parts)


def _safe_github_url(url):
    parsed = urlsplit(str(url or ""))
    host = (parsed.hostname or "").lower()
    allowed = host in ALLOWED_HOSTS or host.endswith(".githubusercontent.com")
    return (
        parsed.scheme == "https"
        and allowed
        and not parsed.username
        and not parsed.password
        and parsed.port in (None, 443)
    )


def _open(url, timeout=12, headers=None, opener=None):
    if not _safe_github_url(url):
        raise ValueError("Недопустимый адрес обновления GitHub.")
    req_headers = {"User-Agent": f"Skachay/{APP_VERSION}"}
    if headers:
        req_headers.update(headers)
    req = UrlRequest(url, headers=req_headers)
    client = opener or build_opener()
    return client.open(req, timeout=timeout)


def check_app_update(current=APP_VERSION, timeout=12, opener=None):
    try:
        with _open(LATEST_API, timeout=timeout, headers={"Accept": "application/vnd.github+json"}, opener=opener) as resp:
            payload = json.loads(resp.read(1_000_000).decode("utf-8"))
    except HTTPError as err:
        if err.code == 404:
            return None
        raise
    if not isinstance(payload, dict) or payload.get("draft") or payload.get("prerelease"):
        return None
    tag = str(payload.get("tag_name") or "").strip()
    version = tag.lstrip("vV")
    if not version or not is_newer(version, current):
        return None

    release_url = str(payload.get("html_url") or RELEASES_URL)
    if not _safe_github_url(release_url):
        release_url = RELEASES_URL

    asset_url = ""
    checksum_url = ""
    asset_size = 0
    for item in payload.get("assets") or []:
        name = item.get("name", "")
        dl_url = item.get("browser_download_url", "")
        if not _safe_github_url(dl_url):
            continue
        if name == RELEASE_ASSET:
            asset_url = dl_url
            asset_size = int(item.get("size") or 0)
        elif name == CHECKSUM_ASSET:
            checksum_url = dl_url

    if not asset_url or not checksum_url:
        return None
    return UpdateInfo(
        version=version,
        tag=tag or f"v{version}",
        release_url=release_url,
        asset_url=asset_url,
        checksum_url=checksum_url,
        asset_size=asset_size,
        notes=str(payload.get("body") or "").strip(),
    )


def can_self_update():
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return False
    install_dir = Path(sys.executable).resolve().parent
    return install_dir.is_dir() and os.access(install_dir, os.W_OK)


def parse_sha256(text, filename=RELEASE_ASSET):
    for line in str(text or "").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            candidate = parts[1].lstrip("*").replace("\\", "/").split("/")[-1]
            if candidate == filename:
                return parts[0].lower()
    raise RuntimeError(f"В файле {CHECKSUM_ASSET} не найдена контрольная сумма для {filename}.")


def safe_extract_zip(zip_path, target_dir):
    root = Path(target_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member_path = (root / info.filename).resolve()
            if member_path != root and not member_path.is_relative_to(root):
                raise RuntimeError("Небезопасный путь внутри архива обновления.")
            if info.is_dir():
                member_path.mkdir(parents=True, exist_ok=True)
                continue
            member_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, member_path.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=256 * 1024)
    exe = next((p for p in root.rglob("Skachay.exe") if p.is_file()), None)
    if exe is None:
        raise RuntimeError("В архиве обновления отсутствует Skachay.exe.")
    return exe.parent


def download_and_stage_update(info, work_dir, control, on_progress=None, opener=None):
    if not info.asset_url or not info.checksum_url:
        raise RuntimeError("Выпуск не содержит полного набора файлов для обновления.")
    stage = Path(work_dir)
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True, exist_ok=True)

    control.check()
    with _open(info.checksum_url, timeout=20, opener=opener) as resp:
        sums_text = resp.read(256 * 1024).decode("utf-8", errors="replace")
    expected = parse_sha256(sums_text, RELEASE_ASSET)

    zip_path = stage / RELEASE_ASSET
    downloaded = 0
    total = int(info.asset_size or 0)
    with _open(info.asset_url, timeout=60, opener=opener) as resp, zip_path.open("wb") as out:
        if not total:
            try:
                total = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
        while True:
            control.check()
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            downloaded += len(chunk)
            if on_progress:
                on_progress(downloaded, total)

    with zip_path.open("rb") as fh:
        actual = hashlib.file_digest(fh, "sha256").hexdigest().lower()
    if actual != expected:
        zip_path.unlink(missing_ok=True)
        raise RuntimeError("Контрольная сумма архива обновления не совпала.")

    control.check()
    staged = safe_extract_zip(zip_path, stage / "extracted")
    zip_path.unlink(missing_ok=True)
    return staged


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def launch_windows_updater(staged_dir, install_dir, version, pid, execute=True):
    staged_path = Path(staged_dir).resolve()
    target_path = Path(install_dir).resolve()
    stage_root = staged_path.parent
    backup_path = target_path.parent / (target_path.name + ".old")
    script_path = stage_root / "apply_update.ps1"

    ps_body = f"""$ErrorActionPreference = 'Stop'
$PidToWait = {int(pid)}
$StagedDir = {_ps_quote(staged_path)}
$InstallDir = {_ps_quote(target_path)}
$BackupDir = {_ps_quote(backup_path)}
$StageRoot = {_ps_quote(stage_root)}
$AppVersion = {_ps_quote(version)}

for ($i = 0; $i -lt 40; $i++) {{
    if (-not (Get-Process -Id $PidToWait -ErrorAction SilentlyContinue)) {{ break }}
    Start-Sleep -Milliseconds 500
}}

if (Test-Path -LiteralPath $BackupDir) {{
    Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
}}

if (Test-Path -LiteralPath $InstallDir) {{
    Move-Item -LiteralPath $InstallDir -Destination $BackupDir -Force
}}

try {{
    try {{
        Move-Item -LiteralPath $StagedDir -Destination $InstallDir -Force
    }} catch {{
        Copy-Item -LiteralPath $StagedDir -Destination $InstallDir -Recurse -Force
    }}
    if (-not (Test-Path -LiteralPath (Join-Path $InstallDir 'Skachay.exe'))) {{
        throw 'Skachay.exe missing after update'
    }}
}} catch {{
    if ((-not (Test-Path -LiteralPath $InstallDir)) -and (Test-Path -LiteralPath $BackupDir)) {{
        Move-Item -LiteralPath $BackupDir -Destination $InstallDir -Force -ErrorAction SilentlyContinue
    }}
    throw
}}

$RegKey = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Skachay'
if (Test-Path -LiteralPath $RegKey) {{
    Set-ItemProperty -LiteralPath $RegKey -Name 'DisplayVersion' -Value $AppVersion -ErrorAction SilentlyContinue
}}

$UninstallPs1 = Join-Path $InstallDir 'uninstall.ps1'
if (-not (Test-Path -LiteralPath $UninstallPs1) -and (Test-Path -LiteralPath (Join-Path $BackupDir 'uninstall.ps1'))) {{
    Copy-Item -LiteralPath (Join-Path $BackupDir 'uninstall.ps1') -Destination $UninstallPs1 -Force -ErrorAction SilentlyContinue
}}
$UninstallCmd = Join-Path $InstallDir 'uninstall.cmd'
if (-not (Test-Path -LiteralPath $UninstallCmd) -and (Test-Path -LiteralPath (Join-Path $BackupDir 'uninstall.cmd'))) {{
    Copy-Item -LiteralPath (Join-Path $BackupDir 'uninstall.cmd') -Destination $UninstallCmd -Force -ErrorAction SilentlyContinue
}}

Remove-Item -LiteralPath $BackupDir -Recurse -Force -ErrorAction SilentlyContinue
$ExePath = Join-Path $InstallDir 'Skachay.exe'
Start-Process -FilePath $ExePath -WorkingDirectory $InstallDir
Start-Process -FilePath 'cmd.exe' -WindowStyle Hidden -ArgumentList "/c ping 127.0.0.1 -n 3 >nul & rmdir /s /q `"$StageRoot`""
"""
    script_path.write_text(ps_body, encoding="utf-8-sig")

    if execute and os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(script_path)],
            creationflags=flags,
            close_fds=True,
        )
    return script_path
