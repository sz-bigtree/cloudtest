"""Find hdc and describe a connected HarmonyOS phone."""

import asyncio
import os
import re
import shutil
import sys

_TARGET_RE = re.compile(r"^(\S+)\s+(\S+)\s+(\S+)")
_AGENT_FILE_RE = re.compile(r"uitest_agent_v(\d+(?:\.\d+)*)")
_LIBRARY_RE = re.compile(r"UITEST_AGENT_LIBRARY@[^#\s]*#(\d+(?:\.\d+)*)")
_MAC_AGENT_DIR = (
    "/Applications/DevEco_Testing_for_App.app/Contents/Python/"
    "lib/python3.12/site-packages/devicetest/res/prototype/native"
)


def find_hdc():
    env = os.environ.get("HDC")
    if env and os.path.isfile(env):
        return env
    found = shutil.which("hdc")
    if found:
        return found
    candidates = []
    if sys.platform == "darwin":
        candidates.append(
            "/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony/toolchains/hdc"
        )
    sdk = os.environ.get("OHOS_SDK_HOME") or os.environ.get("DEVECO_SDK_HOME")
    if sdk:
        candidates.append(os.path.join(sdk, "toolchains", "hdc"))
        candidates.append(os.path.join(sdk, "openharmony", "toolchains", "hdc"))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return ""


def _is_agent_dir(path):
    if not path or not os.path.isdir(path):
        return False
    try:
        names = os.listdir(path)
    except OSError:
        return False
    return any(name.startswith("uitest_agent_v") for name in names)


def _search_agent_dir(root):
    if _is_agent_dir(root):
        return root
    if not root or not os.path.isdir(root):
        return ""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if not name.startswith(".")]
        if os.path.basename(dirpath) == "native" and any(
            name.startswith("uitest_agent_v") for name in filenames
        ):
            return dirpath
        if os.path.relpath(dirpath, root).count(os.sep) >= 6:
            dirnames.clear()
    return ""


def find_agent_dir():
    env = os.environ.get("HARMONY_AGENT_DIR")
    if _is_agent_dir(env):
        return env
    if sys.platform == "darwin" and _is_agent_dir(_MAC_AGENT_DIR):
        return _MAC_AGENT_DIR
    if sys.platform != "win32":
        return ""
    for env_name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        root = os.environ.get(env_name) or ""
        if not os.path.isdir(root):
            continue
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            if "deveco" not in name.lower() and "huawei" not in name.lower():
                continue
            found = _search_agent_dir(os.path.join(root, name))
            if found:
                return found
    return ""


def agent_version(filename):
    match = _AGENT_FILE_RE.search(filename or "")
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def library_version(text):
    match = _LIBRARY_RE.search(text or "")
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def agent_is_usable(library_text, filename):
    have = library_version(library_text)
    need = agent_version(filename)
    if not have or not need:
        return False
    width = max(len(have), len(need))
    have = have + (0,) * (width - len(have))
    need = need + (0,) * (width - len(need))
    return have >= need


def uitest_uses_unix_socket(version, arch):
    nums = []
    for part in (version or "").strip().split("."):
        if not part.isdigit():
            break
        nums.append(int(part))
    while len(nums) < 4:
        nums.append(0)
    return tuple(nums[:4]) > (6, 0, 2, 1) and "x86_64" not in (arch or "")


def agent_filename(version, arch):
    if "x86_64" in (arch or ""):
        return "uitest_agent_v1.1.9.x86_64_so"
    if uitest_uses_unix_socket(version, arch):
        return "uitest_agent_v1.2.2.so"
    nums = []
    for part in (version or "").strip().split("."):
        if not part.isdigit():
            break
        nums.append(int(part))
    while len(nums) < 4:
        nums.append(0)
    current = tuple(nums[:4])
    if current >= (5, 1, 1, 3):
        return "uitest_agent_v1.1.10.so"
    if current >= (5, 1, 1, 2):
        return "uitest_agent_v1.1.5.so"
    return "uitest_agent_v1.1.3.so"


async def run_hdc(hdc, *args, timeout=20):
    proc = await asyncio.create_subprocess_exec(
        hdc,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise TimeoutError("hdc 命令超时: %s" % " ".join(args[:8]))
    return (
        proc.returncode,
        out.decode("utf-8", "replace"),
        err.decode("utf-8", "replace"),
    )


def parse_targets(text):
    devices = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("[") or "Empty" in line:
            continue
        match = _TARGET_RE.match(line)
        if not match:
            continue
        serial, _transport, state = match.groups()
        if serial in ("-", "connectkey"):
            continue
        devices.append(
            {
                "serial": serial,
                "state": "device" if state.lower() == "connected" else "unauthorized",
                "platform": "harmony",
            }
        )
    return devices
