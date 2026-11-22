from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import re
import shutil
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / ".vendor"
YTDLP = "2026.10.26"
NODE = "24.18.0"
FFMPEG = "9.1"
FFMPEG_SHA = "6bc6f09cd4379ed914489728044c1e0115861a9d47f7a1c07d71b8bec02708d7"


def checksum(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def read(url):
    with urlopen(url, timeout=30) as request:
        return request.read().decode("utf-8")


def digest(url, name):
    for row in read(url).splitlines():
        values = row.split()
        if len(values) == 2 and re.fullmatch(r"[0-9a-f]{64}", values[0]) and values[1].lstrip("*") == name:
            return values[0]
    raise RuntimeError(f"Контрольная сумма для {name} отсутствует")


def fetch(url, target, expected):
    if target.is_file() and checksum(target) == expected:
        return
    with NamedTemporaryFile(dir=target.parent, prefix=target.name + ".", suffix=".download",
                            delete=False) as file:
        temporary = Path(file.name)
    try:
        with urlopen(url, timeout=75) as response, temporary.open("wb") as file:
            shutil.copyfileobj(response, file, length=1024 * 1024)
        if checksum(temporary) != expected:
            raise RuntimeError(f"Контрольная сумма {target.name} не совпала")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def engine():
    url = f"https://github.com/yt-dlp/yt-dlp/releases/download/{YTDLP}/"
    target = TOOLS / "yt-dlp.exe"
    fetch(url + target.name, target, digest(url + "SHA2-256SUMS", target.name))
    print("yt-dlp", YTDLP, flush=True)


def node():
    url = f"https://nodejs.org/dist/v{NODE}/"
    target = TOOLS / "node.exe"
    fetch(url + "win-x64/node.exe", target, digest(url + "SHASUMS256.txt", "win-x64/node.exe"))
    license_url = f"https://raw.githubusercontent.com/nodejs/node/v{NODE}/LICENSE"
    (TOOLS / "Node-LICENSE.txt").write_text(read(license_url), encoding="utf-8")
    print("Node.js", NODE, flush=True)


def ffmpeg():
    stamp = TOOLS / "ffmpeg-version.txt"
    if stamp.is_file() and stamp.read_text().strip() == FFMPEG and (TOOLS / "ffprobe.exe").exists() and list(TOOLS.glob("avcodec-*.dll")):
        return
    name = f"ffmpeg-{FFMPEG}-full_build-shared.7z"
    with TemporaryDirectory(dir=TOOLS) as directory:
        destination = Path(directory)
        url = f"https://github.com/GyanD/codexffmpeg/releases/download/{FFMPEG}/{name}"
        archive = destination / name
        fetch(url, archive, FFMPEG_SHA)
        subprocess.run(["tar.exe", "-xf", str(archive), "-C", str(destination)], check=True)
        source = next(destination.glob("ffmpeg-*/bin"))
        executables = [file for file in source.iterdir()
                       if file.suffix == ".dll" or file.name in {"ffmpeg.exe", "ffprobe.exe"}]
        for file in executables:
            file.replace(TOOLS / file.name)
        (source.parent / "LICENSE").replace(TOOLS / "FFmpeg-LICENSE.txt")
        stamp.write_text(FFMPEG)
    print("FFmpeg", FFMPEG, flush=True)


if __name__ == "__main__":
    TOOLS.mkdir(exist_ok=True)
    with ThreadPoolExecutor(3) as workers:
        futures = [workers.submit(fn) for fn in (engine, node, ffmpeg)]
        for future in futures:
            future.result()

