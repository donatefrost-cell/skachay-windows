from pathlib import Path

root = Path(SPECPATH)
vendor = root / ".vendor"
tools = [vendor / name for name in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "node.exe",
                                   "FFmpeg-LICENSE.txt", "Node-LICENSE.txt")]
tools += list(vendor.glob("*.dll"))
datas = [(str(path), "tools") for path in tools]
datas += [(str(root / "assets"), "assets"), (str(root / "THIRD-PARTY.txt"), ".")]
a = Analysis(["app.py"], pathex=[str(root)], binaries=[], datas=datas, hiddenimports=[],
             hookspath=[], runtime_hooks=[], excludes=["numpy", "pytest", "IPython"], noarchive=False)
vendor_dlls = {p.name.lower() for p in vendor.glob("*.dll")}
a.binaries = [
    item for item in a.binaries
    if not (Path(item[0]).parent == Path(".") and Path(item[0]).name.lower() in vendor_dlls)
]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Skachay", debug=False,
          bootloader_ignore_signals=False, strip=False, upx=False, console=False,
          version=str(root / "version.txt"), icon=str(root / "assets" / "skachay.ico"))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Skachay")
