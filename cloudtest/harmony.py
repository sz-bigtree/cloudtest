"""HarmonyOS NEXT screen mirror. Android sessions stay in session.py."""

import asyncio
import collections
import json
import os
import re
import signal
import time

from . import hdc

UI_SOCKET = "uitest_socket"
NEED_DEV_ECO_TESTING = "这台鸿蒙还不能连续投屏，需要先安装 DevEco Testing"
_RES_RE = re.compile(r"render resolution=(\d+)x(\d+)")


class HarmonySession:
    def __init__(self, serial, model, token, ports):
        self.serial = serial
        self.model = model
        self.token = token
        self.public_port, self.video_port, self.bridge_port = ports
        self.width = 0
        self.height = 0
        self.device_name = model
        self.logs = collections.deque(maxlen=80)
        self.meta_msg = None
        self.config_msg = None
        self.key_msg = None
        self.frames = collections.deque(maxlen=8)
        self.frame_event = asyncio.Event()
        self.ws = None
        self.alive = True
        self.adb_ready = False
        self.adb_error = ""
        self.platform = "harmony"
        self._tasks = []
        self._idle_task = None
        self._closed = False
        self._reader = None
        self._writer = None
        self._last_jpeg = None
        self._down = None
        self._hdc = ""
        self._forward_remote = ""
        self._frame_count = 0
        self._refresh_logged = False
        self._io_lock = asyncio.Lock()

    def adb_command(self, host):
        if not self.adb_ready:
            return ""
        return "hdc -s %s:%s list targets" % (host, self.public_port)

    def snapshot(self, host):
        return {
            "serial": self.serial,
            "model": self.model,
            "platform": "harmony",
            "adbPort": self.public_port if self.adb_ready else 0,
            "adb": self.adb_command(host),
            "adbError": self.adb_error,
            "width": self.width,
            "height": self.height,
            "name": self.device_name or self.model,
        }

    def _log(self, line):
        text = (line or "").rstrip()
        if not text:
            return
        self.logs.append(text)
        print("[%s] %s" % (time.strftime("%H:%M:%S"), text), flush=True)

    async def start(self, hdc_bin):
        self._hdc = hdc_bin
        self.width, self.height = await self._screen_size()
        await self._open_hdc_sub()
        await self._start_uitest()
        await self._forward()
        await self._open_capture()
        self._tasks.append(asyncio.create_task(self._read_frames()))
        try:
            await asyncio.wait_for(self._wait_frame(), 8)
        except asyncio.TimeoutError:
            raise RuntimeError("鸿蒙没有送来画面。请确认这台手机打开了 USB 调试。")
        self._remember_screen()
        self.arm_idle(20)

    async def _hdc_cmd(self, *args, timeout=20):
        if self.adb_ready:
            return await hdc.run_hdc(
                self._hdc, "-s", "127.0.0.1:%s" % self.public_port, *args, timeout=timeout
            )
        return await hdc.run_hdc(self._hdc, "-t", self.serial, *args, timeout=timeout)

    async def _screen_size(self):
        code, out, err = await self._hdc_cmd(
            "shell", "hidumper", "-s", "RenderService", "-a", "screen", timeout=15
        )
        match = _RES_RE.search(out or "")
        if not match:
            self._log(err or out or "没有读到分辨率")
            return 1260, 2720
        return int(match.group(1)), int(match.group(2))

    async def _start_uitest(self):
        code, version, _err = await self._hdc_cmd("shell", "/system/bin/uitest", "--version")
        version = (version or "").strip().splitlines()[-1] if version else ""
        _code, arch, _err = await self._hdc_cmd("shell", "file", "/system/bin/uitest")
        agent_dir = hdc.find_agent_dir()
        agent_name = hdc.agent_filename(version, arch or "")
        agent_path = ""
        if agent_dir:
            candidate = os.path.join(agent_dir, agent_name)
            if os.path.isfile(candidate):
                agent_path = candidate
        library = await self._phone_agent_text()
        if agent_path:
            await self._stop_uitest()
            await self._hdc_cmd("shell", "rm", "-f", "/data/local/tmp/agent.so", timeout=8)
            code, out, err = await self._hdc_cmd(
                "file", "send", agent_path, "/data/local/tmp/agent.so", timeout=40
            )
            if code != 0 or "Fail" in (out + err):
                raise RuntimeError("投屏组件没有拷到手机上：%s" % ((out or err).strip() or "file send 失败"))
        elif hdc.agent_is_usable(library, agent_name):
            self._log("手机里已有投屏组件，本机未安装 DevEco Testing，保留不删。")
            await self._stop_uitest()
        else:
            raise RuntimeError(NEED_DEV_ECO_TESTING)
        code, out, err = await self._hdc_cmd("shell", "uitest", "start-daemon", "singleness")
        if (out or err).strip():
            self._log(out or err)
        await asyncio.sleep(0.6)

    async def _phone_agent_text(self):
        code, out, err = await self._hdc_cmd(
            "shell", "grep", "-a", "UITEST_AGENT_LIBRARY", "/data/local/tmp/agent.so", timeout=8
        )
        if code != 0 and not out:
            return err or ""
        return out or ""

    async def _stop_uitest(self):
        code, out, _err = await self._hdc_cmd("shell", "ps", "-ef", timeout=8)
        if code != 0:
            return
        for line in (out or "").splitlines():
            if "uitest" not in line or "start-daemon" not in line or "grep" in line:
                continue
            parts = line.split()
            if len(parts) > 1 and parts[1].isdigit():
                await self._hdc_cmd("shell", "kill", "-9", parts[1], timeout=8)

    async def _forward(self):
        await self._hdc_cmd("fport", "rm", "tcp:%s" % self.video_port, "localabstract:%s" % UI_SOCKET)
        code, out, err = await self._hdc_cmd(
            "fport", "tcp:%s" % self.video_port, "localabstract:%s" % UI_SOCKET
        )
        text = out or err
        remote = "localabstract:%s" % UI_SOCKET
        if code != 0 or "OK" not in text:
            remote = "tcp:8012"
            code, out, err = await self._hdc_cmd(
                "fport", "tcp:%s" % self.video_port, remote
            )
            text = out or err
            if code != 0 or "OK" not in text:
                raise RuntimeError("鸿蒙投屏端口没有打开：%s" % text.strip())
        self._forward_remote = remote
        self._log(text.strip())

    async def _open_capture(self):
        self._reader, self._writer = await asyncio.open_connection("127.0.0.1", self.video_port)
        payload = self._capture_request()
        self._writer.write(payload)
        await self._writer.drain()

    async def _read_frames(self):
        buf = bytearray()
        try:
            while self.alive:
                chunk = await self._reader.read(65536)
                if not chunk:
                    self._log("鸿蒙画面连接已结束，已收到 %s 帧" % self._frame_count)
                    break
                buf.extend(chunk)
                self._drain_buffer(buf)
            if self.alive:
                await self._refresh_frames()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._log("鸿蒙画面中断: %s" % exc)
            if self.alive:
                await self._refresh_frames()

    async def _refresh_frames(self):
        self._log("改为持续刷新画面")
        request = self._capture_request()
        while self.alive:
            try:
                frame = await self._grab_frame(request)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not self._refresh_logged:
                    self._refresh_logged = True
                    self._log("刷新画面失败: %s" % exc)
                try:
                    await self._forward()
                except Exception:
                    pass
                await asyncio.sleep(0.4)
                continue
            if frame:
                if frame == self._last_jpeg and not self._refresh_logged:
                    self._refresh_logged = True
                    self._log("画面仍在刷新")
                self._publish_frame(frame)
            await asyncio.sleep(0.05)

    def _capture_request(self):
        request = {
            "module": "com.ohos.devicetest.hypiumApiHelper",
            "method": "Captures",
            "params": {"api": "startCaptureScreen", "args": {"options": {"scale": 0.5}}},
            "call": "xdevice",
            "request_id": "cloudtest",
        }
        return json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"

    async def _grab_frame(self, request):
        async with self._io_lock:
            reader, writer = await asyncio.open_connection("127.0.0.1", self.video_port)
            try:
                writer.write(request)
                await writer.drain()
                buf = bytearray()
                deadline = time.monotonic() + 1.2
                while time.monotonic() < deadline and self.alive:
                    timeout = max(0.05, deadline - time.monotonic())
                    try:
                        chunk = await asyncio.wait_for(reader.read(65536), timeout)
                    except asyncio.TimeoutError:
                        break
                    if not chunk:
                        break
                    buf.extend(chunk)
                    frame = self._first_jpeg(buf)
                    if frame:
                        return frame
            finally:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
        return None

    def _first_jpeg(self, buf):
        while True:
            while buf[:1] in (b"\n", b"\r", b" "):
                del buf[:1]
            if buf.startswith(b"1{"):
                del buf[:1]
                continue
            if buf.startswith(b"{"):
                if not self._take_json(buf):
                    return None
                continue
            start = buf.find(b"\xff\xd8")
            if start < 0:
                return None
            if start:
                del buf[:start]
            end = buf.find(b"\xff\xd9")
            if end < 0:
                return None
            frame = bytes(buf[: end + 2])
            del buf[: end + 2]
            return frame

    def _publish_frame(self, frame):
        if frame == self._last_jpeg:
            return
        self._last_jpeg = frame
        self._frame_count += 1
        if self._frame_count <= 3 or self._frame_count % 20 == 0:
            self._log("收到画面第 %s 帧" % self._frame_count)
        self.frames.append(("bytes", frame))
        self.frame_event.set()

    def _drain_buffer(self, buf):
        while True:
            while buf[:1] in (b"\n", b"\r", b" "):
                del buf[:1]
            if buf.startswith(b"1{") or buf.startswith(b"1\n"):
                del buf[:1]
                continue
            if buf.startswith(b"{"):
                if not self._take_json(buf):
                    return
                continue
            start = buf.find(b"\xff\xd8")
            if start < 0:
                if len(buf) > 4:
                    del buf[:-4]
                return
            if start:
                del buf[:start]
            end = buf.find(b"\xff\xd9")
            if end < 0:
                return
            frame = bytes(buf[: end + 2])
            del buf[: end + 2]
            self._publish_frame(frame)

    def _take_json(self, buf):
        text = buf.decode("utf-8", "replace")
        try:
            message, end = json.JSONDecoder().raw_decode(text)
        except json.JSONDecodeError:
            newline = buf.find(b"\n")
            jpeg = buf.find(b"\xff\xd8")
            if 0 <= newline and (jpeg < 0 or newline < jpeg):
                del buf[: newline + 1]
                return True
            if jpeg > 0:
                del buf[:jpeg]
                return True
            return False
        raw = text[:end].encode("utf-8")
        if not buf.startswith(raw):
            return False
        del buf[: len(raw)]
        while buf[:1] in (b"\n", b"\r", b" "):
            del buf[:1]
        return True

    async def _wait_frame(self):
        while self._last_jpeg is None:
            await asyncio.sleep(0.05)

    async def _open_hdc_sub(self):
        code, out, err = await hdc.run_hdc(
            self._hdc,
            "spawn-sub",
            "-i",
            self.serial,
            "-o",
            "0.0.0.0:%s" % self.public_port,
            timeout=15,
        )
        text = (out or err).strip()
        if text:
            self._log(text)
        if code == 0 and "Fail" not in text:
            self.adb_ready = True
            return
        self.adb_error = "远程 hdc 没有打开：%s" % (text or "spawn-sub 失败")
        self._log(self.adb_error)

    def _remember_screen(self):
        message = json.dumps(
            {
                "type": "screen",
                "platform": "harmony",
                "width": self.width,
                "height": self.height,
                "name": self.device_name or self.model,
            },
            ensure_ascii=False,
        )
        self.meta_msg = ("text", message)

    def arm_idle(self, seconds):
        if self._idle_task and not self._idle_task.done():
            self._idle_task.cancel()

        async def _fire():
            try:
                await asyncio.sleep(seconds)
            except asyncio.CancelledError:
                return
            if self.ws is None:
                self.alive = False
                if self.on_idle:
                    await self.on_idle(self)

        self._idle_task = asyncio.create_task(_fire())

    def cancel_idle(self):
        if self._idle_task and not self._idle_task.done():
            self._idle_task.cancel()
            self._idle_task = None

    async def attach_ws(self, ws):
        self.cancel_idle()
        self.ws = ws
        self.frames.clear()
        if self.meta_msg:
            await ws.send_text(self.meta_msg[1])
        if self._last_jpeg:
            self.frames.append(("bytes", self._last_jpeg))
            self.frame_event.set()

    async def pump_ws(self, ws):
        try:
            while self.alive and self.ws is ws:
                while self.frames and self.ws is ws:
                    kind, payload = self.frames.popleft()
                    if kind == "text":
                        await ws.send_text(payload)
                    else:
                        await ws.send_bytes(payload)
                self.frame_event.clear()
                if self.frames:
                    continue
                await self.frame_event.wait()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._log("推送鸿蒙画面失败: %s" % exc)

    async def handle_input(self, message):
        kind = message.get("type")
        if kind == "touch":
            await self._touch(message)
        elif kind == "key":
            await self._key(int(message.get("code") or 0))
        elif kind == "text":
            text = str(message.get("text") or "")
            if text:
                await self._ui("text", text)
        elif kind == "panel" and message.get("name") == "notifications":
            await self._ui("dircFling", "3")

    async def _touch(self, message):
        width = int(message.get("w") or self.width or 0)
        height = int(message.get("h") or self.height or 0)
        if width <= 0 or height <= 0:
            return
        x = max(0, min(width - 1, int(message.get("x") or 0)))
        y = max(0, min(height - 1, int(message.get("y") or 0)))
        action = int(message.get("action") or 0)
        if action == 0:
            self._down = (x, y, time.monotonic())
            return
        if action == 2 or not self._down:
            return
        x0, y0, started = self._down
        self._down = None
        if abs(x - x0) + abs(y - y0) < 24:
            await self._ui("click", str(x), str(y))
            return
        await self._ui("swipe", *self._swipe_args(x0, y0, x, y, started))

    def _swipe_args(self, x0, y0, x, y, started):
        dx = x - x0
        dy = y - y0
        horizontal = abs(dx) >= abs(dy)
        if horizontal and abs(dx) > 80:
            sign = 1 if dx > 0 else -1
            travel = max(abs(dx), int(self.width * 0.42))
            x = max(0, min(self.width - 1, x0 + sign * travel))
            dx = x - x0
        distance = max(1, int((dx * dx + dy * dy) ** 0.5))
        elapsed = max(0.08, time.monotonic() - started)
        speed = int(distance / elapsed)
        # uitest 不带速度时大约每秒 600 像素，左右翻页会拖很久，也经常滑不到下一页。
        speed = max(speed, 8000 if horizontal else 3500)
        speed = min(speed, 20000)
        return str(x0), str(y0), str(x), str(y), str(speed)

    async def _ui(self, *args):
        async with self._io_lock:
            _code, out, err = await self._hdc_cmd("shell", "uitest", "uiInput", *args, timeout=8)
        text = (out or err).strip()
        if text:
            self._log(text)

    async def _key(self, code):
        if code == 4:
            await self._ui("keyEvent", "Back")
        elif code == 3:
            await self._ui("keyEvent", "Home")
        elif code == 26:
            await self._ui("keyEvent", "Power")
        elif code == 24:
            await self._ui("keyEvent", "VolumeUp")
        elif code == 25:
            await self._ui("keyEvent", "VolumeDown")
        elif code == 187:
            x = max(1, self.width // 2)
            await self._ui(
                "swipe",
                str(x),
                str(int(self.height * 0.9)),
                str(x),
                str(int(self.height * 0.45)),
                "5000",
            )

    async def close(self, _adb_bin=None):
        if self._closed:
            return
        self._closed = True
        self.alive = False
        self.cancel_idle()
        self.ws = None
        self.frame_event.set()
        for task in self._tasks:
            task.cancel()
        if self._writer is not None:
            try:
                self._writer.close()
            except Exception:
                pass
        if self._hdc and self._forward_remote:
            try:
                await self._hdc_cmd(
                    "fport", "rm", "tcp:%s" % self.video_port, self._forward_remote
                )
            except Exception:
                pass
        if self.adb_ready:
            await self._stop_local_sub()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _stop_local_sub(self):
        """Stop the local hdc spawn-sub listener. Do not send kill to the phone."""
        port = int(self.public_port)
        try:
            if os.name == "nt":
                proc = await asyncio.create_subprocess_exec(
                    "netstat", "-ano", "-p", "tcp",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                out, _err = await proc.communicate()
                text = out.decode("utf-8", "replace")
                pids = set()
                needle = ":%s" % port
                for line in text.splitlines():
                    if needle not in line:
                        continue
                    upper = line.upper()
                    if "LISTENING" not in upper and "侦听" not in line:
                        continue
                    parts = line.split()
                    if parts and parts[-1].isdigit():
                        pids.add(int(parts[-1]))
            else:
                proc = await asyncio.create_subprocess_exec(
                    "lsof", "-nP", "-iTCP:%s" % port, "-sTCP:LISTEN", "-t",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                out, _err = await proc.communicate()
                pids = {int(item) for item in out.split() if item.isdigit()}
        except Exception as exc:
            self._log("远程 hdc 端口没有关掉: %s" % exc)
            return
        for pid in pids:
            if pid <= 0 or pid == os.getpid():
                continue
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass


HarmonySession.on_idle = None
