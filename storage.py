from dataclasses import asdict, dataclass, field, fields
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time
import uuid

from model import Preferences, Request, source_for


def read_json(path, default):
    try:
        with path.open(encoding="utf-8") as file:
            return json.load(file)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", delete=False, dir=path.parent) as file:
        temp = Path(file.name)
        try:
            json.dump(value, file, ensure_ascii=False, indent=2)
        except BaseException:
            file.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        for attempt in range(3):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.05)
    finally:
        temp.unlink(missing_ok=True)


def configured(cls, saved):
    defaults = cls() if cls == Preferences else None
    actual = {}
    if not isinstance(saved, dict):
        saved = {}
    for item in fields(cls):
        if item.name not in saved:
            continue
        value = saved[item.name]
        if defaults and type(value) is not type(getattr(defaults, item.name)):
            continue
        actual[item.name] = value
    result = cls(**actual)
    if isinstance(result, Preferences):
        result.parallel = max(1, min(4, result.parallel))
        result.connections = max(1, min(24, result.connections))
        result.retries = max(0, min(5, result.retries))
        result.channel = result.channel if result.channel in {"stable", "nightly"} else "stable"
    return result


@dataclass
class Job:
    request: Request
    key: str = field(default_factory=lambda: uuid.uuid4().hex)
    state: str = "queued"
    phase: str = "В очереди"
    created: float = field(default_factory=time.time)
    started: float = 0
    ended: float = 0
    first_bytes: float = 0
    current: int = 0
    total: int = 0
    speed: float = 0
    error: str = ""
    detail: str = ""
    files: list = field(default_factory=list)

    @property
    def title(self):
        return self.request.title or source_for(self.request.url)

    def encode(self):
        value = asdict(self)
        value["request"].pop("media", None)
        value["request"].pop("streams", None)
        return value


class Store:
    def __init__(self, directory):
        self.directory = directory
        self.settings_path = directory / "настройки.json"
        self.jobs_path = directory / "загрузки.json"
        self.settings = configured(Preferences, read_json(self.settings_path, {}))
        self.jobs = []
        saved = read_json(self.jobs_path, [])
        if not isinstance(saved, list):
            return
        for value in saved:
            try:
                if not isinstance(value, dict) or not isinstance(value.get("request"), dict):
                    continue
                request = value.pop("request")
                request["media"] = []
                request["streams"] = []
                for key in ("subtitles", "indices"):
                    request[key] = tuple(request.get(key, ()))
                job = Job(configured(Request, request), **value)
                if len(job.key) != 32 or any(ch not in "0123456789abcdef" for ch in job.key):
                    continue
                if job.state in {"running", "queued", "stopping"}:
                    job.state, job.phase = "interrupted", "Загрузка прервана"
                self.jobs.append(job)
            except (ValueError, TypeError, KeyError):
                continue

    def save(self):
        write_json(self.jobs_path, [job.encode() for job in self.jobs])

    def save_settings(self):
        write_json(self.settings_path, asdict(self.settings))


def wifi_connected():
    if os.name != "nt":
        return True

    class Interface(ct.Structure):
        _fields_ = [("guid", ct.c_byte * 16), ("description", wt.WCHAR * 256),
                    ("state", ct.c_uint)]

    class InterfaceList(ct.Structure):
        _fields_ = [("count", wt.DWORD), ("index", wt.DWORD), ("first", Interface)]

    try:
        api = ct.windll.wlanapi
        api.WlanOpenHandle.argtypes = [wt.DWORD, ct.c_void_p, ct.POINTER(wt.DWORD), ct.POINTER(wt.HANDLE)]
        api.WlanOpenHandle.restype = wt.DWORD
        api.WlanEnumInterfaces.argtypes = [wt.HANDLE, ct.c_void_p, ct.POINTER(ct.c_void_p)]
        api.WlanEnumInterfaces.restype = wt.DWORD
        api.WlanFreeMemory.argtypes = [ct.c_void_p]
        api.WlanFreeMemory.restype = None
        api.WlanCloseHandle.argtypes = [wt.HANDLE, ct.c_void_p]
        api.WlanCloseHandle.restype = wt.DWORD
    except OSError:
        return False

    handle, version = wt.HANDLE(), wt.DWORD()
    interfaces = ct.c_void_p()
    try:
        if api.WlanOpenHandle(2, None, ct.byref(version), ct.byref(handle)):
            return False
    except OSError:
        return False
    try:
        if api.WlanEnumInterfaces(handle, None, ct.byref(interfaces)) or not interfaces.value:
            return False
        listing = InterfaceList.from_address(interfaces.value)
        start = interfaces.value + InterfaceList.first.offset
        return any(Interface.from_address(start + i * ct.sizeof(Interface)).state == 1
                   for i in range(min(listing.count, 64)))
    except OSError:
        return False
    finally:
        if interfaces.value:
            api.WlanFreeMemory(interfaces)
        api.WlanCloseHandle(handle, None)

