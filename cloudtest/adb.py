"""Small wrappers around the host adb binary."""

import asyncio
import os
import re
import shutil

_SERIAL_RE = re.compile(r"^[A-Za-z0-9:._-]{1,128}$")


def find_adb():
    env = os.environ.get("ADB")
    if env and os.path.isfile(env):
        return env
    found = shutil.which("adb")
    if found:
        return found
    names = ["adb.exe", "adb"] if os.name == "nt" else ["adb"]
    candidates = []
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            candidates.append(os.path.join(local, "Android", "Sdk", "platform-tools", "adb.exe"))
    else:
        candidates.append(os.path.expanduser("~/Library/Android/sdk/platform-tools/adb"))
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if sdk:
        for name in names:
            candidates.append(os.path.join(sdk, "platform-tools", name))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError("找不到 adb。请安装 Android platform-tools，或设置环境变量 ADB。")


def check_serial(serial):
    if not serial or not _SERIAL_RE.match(serial):
        raise ValueError("设备序列号不合法")
    return serial


async def run_adb(adb, *args, timeout=20):
    proc = await asyncio.create_subprocess_exec(
        adb,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise TimeoutError("adb 命令超时: %s" % " ".join(args[:8]))
    return (
        proc.returncode,
        out.decode("utf-8", "replace"),
        err.decode("utf-8", "replace"),
    )


def parse_devices(text):
    """Return USB (and emulator) devices. Skip ip:port entries created by adb connect."""
    devices = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        if ":" in serial:
            continue
        model = ""
        for part in parts[2:]:
            if part.startswith("model:"):
                model = part.split(":", 1)[1].replace("_", " ")
        devices.append({"serial": serial, "state": state, "model": model})
    return devices


_INET_RE = re.compile(r"inet (\d+\.\d+\.\d+\.\d+)/")
_SIZE_RE = re.compile(r"(\d+)x(\d+)")


def parse_wlan_ip(text):
    match = _INET_RE.search(text or "")
    if not match:
        return ""
    ip = match.group(1)
    if ip.startswith("127."):
        return ""
    return ip


def parse_wm_size(text):
    match = _SIZE_RE.search(text or "")
    if not match:
        return ""
    return "%sx%s" % (match.group(1), match.group(2))
