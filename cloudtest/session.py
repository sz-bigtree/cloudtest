"""One occupied phone: scrcpy screen/control plus a LAN adb proxy."""

import asyncio
import collections
import os
import socket
import time

from . import adb
from . import hdc
from . import protocol
from .harmony import HarmonySession

SCRCPY_VERSION = "4.0"
SERVER_REMOTE = "/data/local/tmp/scrcpy-server.jar"
IDLE_RELEASE_SECONDS = 15


def _harmony_model(text):
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        lower = line.lower()
        if not line or "fail" in lower or "please wait" in lower or "error" in lower:
            continue
        if len(line) > 40:
            continue
        return line
    return ""


def _port_free(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


class PortPool:
    def __init__(self):
        self._used = set()

    def alloc(self):
        for index in range(0, 50):
            public = 27183 + index
            video = 38183 + index
            bridge = 39183 + index
            if public in self._used or video in self._used or bridge in self._used:
                continue
            if not (_port_free(public) and _port_free(video) and _port_free(bridge)):
                continue
            self._used.update((public, video, bridge))
            return public, video, bridge
        raise RuntimeError("没有空闲端口，请先释放正在使用的手机")

    def release(self, *ports):
        for port in ports:
            self._used.discard(port)


class Session:
    def __init__(self, serial, model, token, ports):
        self.serial = serial
        self.model = model
        self.token = token
        self.public_port, self.video_port, self.bridge_port = ports
        self.created = time.time()
        self.width = 0
        self.height = 0
        self.device_name = ""
        self.logs = collections.deque(maxlen=80)
        self.config_msg = None
        self.key_msg = None
        self.meta_msg = None
        self.frames = collections.deque(maxlen=60)
        self.frame_event = asyncio.Event()
        self.ws = None
        self.alive = True
        self.adb_ready = False
        self.adb_error = ""
        self._tasks = []
        self._proc = None
        self._video_writer = None
        self._control_writer = None
        self._proxy = None
        self._idle_task = None
        self._tcpip_enabled = False
        self._active_serial = serial
        self._closed = False

    def adb_command(self, host):
        return "adb connect %s:%s" % (host, self.public_port)

    def snapshot(self, host):
        return {
            "serial": self.serial,
            "model": self.model,
            "adbPort": self.public_port,
            "adb": self.adb_command(host) if self.adb_ready else "",
            "adbError": self.adb_error,
            "width": self.width,
            "height": self.height,
            "name": self.device_name or self.model,
        }

    def _log(self, line):
        text = line.rstrip()
        if not text:
            return
        self.logs.append(text)
        print("[%s] %s" % (time.strftime("%H:%M:%S"), text), flush=True)

    def log_text(self):
        return "\n".join(self.logs)

    async def start(self, adb_bin, jar_path):
        self._active_serial = await self._prepare_transport(adb_bin)
        await self._push_server(adb_bin, jar_path)
        await self._forward(adb_bin, self.video_port, "localabstract:scrcpy")
        await self._start_server(adb_bin)
        self._tasks.append(asyncio.create_task(self._read_server_log()))
        await self._open_sockets()
        self._tasks.append(asyncio.create_task(self._read_video()))
        self._tasks.append(asyncio.create_task(self._drain_control()))
        try:
            await asyncio.wait_for(self._wait_video_size(), 12)
        except asyncio.TimeoutError:
            raise RuntimeError("手机没有送来画面。\n%s" % self.log_text())
        await self._open_adb_bridge(adb_bin)
        self.arm_idle(20)

    async def _prepare_transport(self, adb_bin):
        code, out, err = await adb.run_adb(
            adb_bin, "-s", self.serial, "shell", "getprop", "service.adb.tcp.port"
        )
        port = (out or "").strip()
        wlan = ""
        code, ip_text, _err = await adb.run_adb(
            adb_bin, "-s", self.serial, "shell", "ip", "-f", "inet", "addr", "show", "wlan0"
        )
        wlan = adb.parse_wlan_ip(ip_text)
        if port != "5555":
            code, out, err = await adb.run_adb(adb_bin, "-s", self.serial, "tcpip", "5555")
            self._log(out or err or "tcpip 5555")
            if code != 0:
                raise RuntimeError("无法打开手机的网络调试：%s" % (err or out))
            self._tcpip_enabled = True
            await asyncio.sleep(1.0)
        else:
            self._tcpip_enabled = True

        if await self._wait_state(adb_bin, self.serial, 10):
            return self.serial
        if wlan:
            await adb.run_adb(adb_bin, "connect", "%s:5555" % wlan)
            remote = "%s:5555" % wlan
            if await self._wait_state(adb_bin, remote, 8):
                self._log("USB 断开，改用 %s" % remote)
                return remote
        raise RuntimeError(
            "手机切换网络调试后没有重新连上。请重新插拔数据线，并在手机上点允许 USB 调试。"
        )

    async def _wait_state(self, adb_bin, serial, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            code, out, _err = await adb.run_adb(adb_bin, "devices")
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0] == serial and parts[1] == "device":
                    return True
            await asyncio.sleep(0.4)
        return False

    async def _push_server(self, adb_bin, jar_path):
        code, out, err = await adb.run_adb(
            adb_bin, "-s", self._active_serial, "push", jar_path, SERVER_REMOTE, timeout=40
        )
        self._log(out or err)
        if code != 0:
            raise RuntimeError("推送投屏服务失败：%s" % (err or out))

    async def _forward(self, adb_bin, local_port, remote):
        await adb.run_adb(
            adb_bin, "-s", self._active_serial, "forward", "--remove", "tcp:%s" % local_port
        )
        code, out, err = await adb.run_adb(
            adb_bin,
            "-s",
            self._active_serial,
            "forward",
            "tcp:%s" % local_port,
            remote,
        )
        if code != 0:
            raise RuntimeError("端口转发失败：%s" % (err or out))

    async def _start_server(self, adb_bin):
        options = [
            SCRCPY_VERSION,
            "log_level=info",
            "audio=false",
            "video=true",
            "control=true",
            "tunnel_forward=true",
            "stay_awake=false",
            "power_on=true",
            "show_touches=true",
            "max_size=1280",
            "max_fps=30",
            "video_bit_rate=6000000",
            "video_codec=h264",
            "send_device_meta=true",
            "send_frame_meta=true",
            "send_dummy_byte=true",
            "send_stream_meta=true",
            "video_codec_options=profile:int=1,level:int=4096,i-frame-interval:int=1",
        ]
        self._proc = await asyncio.create_subprocess_exec(
            adb_bin,
            "-s",
            self._active_serial,
            "shell",
            "CLASSPATH=%s" % SERVER_REMOTE,
            "app_process",
            "/",
            "com.genymobile.scrcpy.Server",
            *options,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

    async def _open_sockets(self):
        # adb forward accepts immediately, before the phone is listening.
        # Retry the pair of connections until the dummy byte actually arrives.
        deadline = time.monotonic() + 10
        last_error = "投屏服务没有响应"
        while time.monotonic() < deadline:
            if self._proc and self._proc.returncode not in (None, 0):
                await asyncio.sleep(0.4)
                break
            video_writer = None
            control_writer = None
            try:
                video_reader, video_writer = await asyncio.open_connection("127.0.0.1", self.video_port)
                control_reader, control_writer = await asyncio.open_connection("127.0.0.1", self.video_port)
                self._nodelay(video_writer)
                self._nodelay(control_writer)
                dummy = await asyncio.wait_for(video_reader.readexactly(1), 1.2)
                name = await asyncio.wait_for(video_reader.readexactly(64), 2)
                codec = await asyncio.wait_for(video_reader.readexactly(4), 2)
            except Exception as exc:
                last_error = str(exc)
                for writer in (video_writer, control_writer):
                    if writer is None:
                        continue
                    try:
                        writer.close()
                    except Exception:
                        pass
                await asyncio.sleep(0.25)
                continue
            self._video_reader = video_reader
            self._video_writer = video_writer
            self._control_reader = control_reader
            self._control_writer = control_writer
            self.device_name = protocol.parse_device_name(name)
            codec_id = int.from_bytes(codec, "big")
            self._log("dummy=%s codec=%08x name=%s" % (dummy.hex(), codec_id, self.device_name))
            if codec_id != protocol.CODEC_H264:
                raise RuntimeError("手机返回了不支持的视频编码（%08x）。\n%s" % (codec_id, self.log_text()))
            self._demux = protocol.VideoDemuxer()
            return
        raise RuntimeError("投屏握手失败：%s\n%s" % (last_error, self.log_text()))

    async def _connect(self, port):
        deadline = time.monotonic() + 8
        last = None
        while time.monotonic() < deadline:
            if self._proc and self._proc.returncode not in (None, 0):
                raise RuntimeError("投屏进程已退出。\n%s" % self.log_text())
            try:
                return await asyncio.open_connection("127.0.0.1", port)
            except OSError as exc:
                last = exc
                await asyncio.sleep(0.15)
        raise RuntimeError("连接投屏端口失败：%s\n%s" % (last, self.log_text()))

    @staticmethod
    def _nodelay(writer):
        sock = writer.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    @staticmethod
    async def _read_exact(reader, size):
        data = await reader.readexactly(size)
        return data

    async def _wait_video_size(self):
        while self.width <= 0 or self.height <= 0:
            await asyncio.sleep(0.05)
            if self._proc and self._proc.returncode not in (None, 0):
                raise RuntimeError("投屏进程已退出。\n%s" % self.log_text())

    async def _read_server_log(self):
        if not self._proc or not self._proc.stdout:
            return
        while True:
            line = await self._proc.stdout.readline()
            if not line:
                return
            self._log(line.decode("utf-8", "replace"))

    async def _read_video(self):
        try:
            while self.alive:
                chunk = await self._video_reader.read(65536)
                if not chunk:
                    self._log("视频流结束")
                    return
                for event in self._demux.feed(chunk):
                    self._on_video_event(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._log("读视频失败: %s" % exc)

    def _on_video_event(self, event):
        kind = event[0]
        if kind == "session":
            _kind, width, height = event
            self.width = width
            self.height = height
            self.meta_msg = ("text", {"type": "screen", "width": width, "height": height, "name": self.device_name})
            self._enqueue(("text", self.meta_msg[1]), important=True)
            return
        payload = event[1]
        flag = {"config": 1, "key": 2}.get(kind, 0)
        msg = ("bin", bytes([flag]) + payload)
        if kind == "config":
            self.config_msg = msg
        elif kind == "key":
            self.key_msg = msg
            self.frames.clear()
        if self.ws is None and kind == "delta":
            return
        self._enqueue(msg, important=(kind != "delta"))

    def _enqueue(self, msg, important):
        if important and len(self.frames) > 20:
            self.frames.clear()
        self.frames.append(msg)
        self.frame_event.set()

    async def _drain_control(self):
        try:
            while self.alive:
                data = await self._control_reader.read(4096)
                if not data:
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            return

    async def _open_adb_bridge(self, adb_bin):
        try:
            await self._forward(adb_bin, self.bridge_port, "tcp:5555")
            self._proxy = await asyncio.start_server(
                self._proxy_client, "0.0.0.0", self.public_port
            )
            self.adb_ready = True
        except Exception as exc:
            self.adb_error = "远程 adb 端口没有打开：%s" % exc
            self._log(self.adb_error)

    async def _proxy_client(self, reader, writer):
        remote_reader = None
        remote_writer = None
        try:
            remote_reader, remote_writer = await asyncio.open_connection(
                "127.0.0.1", self.bridge_port
            )

            async def pipe(src, dst):
                try:
                    while True:
                        data = await src.read(65536)
                        if not data:
                            break
                        dst.write(data)
                        await dst.drain()
                except Exception:
                    pass
                finally:
                    try:
                        dst.close()
                    except Exception:
                        pass

            await asyncio.gather(pipe(reader, remote_writer), pipe(remote_reader, writer))
        except Exception:
            pass
        finally:
            for item in (writer, remote_writer):
                if item is None:
                    continue
                try:
                    item.close()
                except Exception:
                    pass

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
        if self.config_msg:
            await ws.send_bytes(self.config_msg[1])
        if self.key_msg:
            await ws.send_bytes(self.key_msg[1])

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
            self._log("推送画面失败: %s" % exc)

    async def send_control(self, data):
        if not self._control_writer:
            return
        self._control_writer.write(data)
        await self._control_writer.drain()

    async def handle_input(self, message):
        kind = message.get("type")
        width = int(message.get("w") or self.width or 0)
        height = int(message.get("h") or self.height or 0)
        if kind == "touch":
            if width <= 0 or height <= 0:
                return
            action = int(message.get("action", 0))
            if action not in (protocol.ACTION_DOWN, protocol.ACTION_UP, protocol.ACTION_MOVE):
                return
            x = max(0, min(width - 1, int(message.get("x", 0))))
            y = max(0, min(height - 1, int(message.get("y", 0))))
            await self.send_control(protocol.pack_touch(action, x, y, width, height))
        elif kind == "scroll":
            if width <= 0 or height <= 0:
                return
            x = max(0, min(width - 1, int(message.get("x", 0))))
            y = max(0, min(height - 1, int(message.get("y", 0))))
            await self.send_control(
                protocol.pack_scroll(
                    x,
                    y,
                    width,
                    height,
                    float(message.get("hx") or 0),
                    float(message.get("v") or 0),
                )
            )
        elif kind == "key":
            await self.send_control(protocol.pack_key(int(message.get("code", 0))))
        elif kind == "text":
            text = message.get("text") or ""
            if text:
                await self.send_control(protocol.pack_text(str(text)))
        elif kind == "panel":
            name = message.get("name")
            mapping = {
                "notifications": protocol.TYPE_EXPAND_NOTIFICATION,
                "settings": protocol.TYPE_EXPAND_SETTINGS,
                "collapse": protocol.TYPE_COLLAPSE_PANELS,
            }
            if name in mapping:
                await self.send_control(protocol.pack_type(mapping[name]))
        elif kind == "power":
            await self.send_control(protocol.pack_display_power(bool(message.get("on", True))))

    async def close(self, adb_bin):
        if self._closed:
            return
        self._closed = True
        self.alive = False
        self.cancel_idle()
        self.ws = None
        for task in self._tasks:
            task.cancel()
        for writer in (self._video_writer, self._control_writer):
            if writer is None:
                continue
            try:
                writer.close()
            except Exception:
                pass
        if self._proxy is not None:
            self._proxy.close()
            try:
                await self._proxy.wait_closed()
            except Exception:
                pass
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), 2)
            except asyncio.TimeoutError:
                self._proc.kill()
        serial = self._active_serial
        for port in (self.video_port, self.bridge_port):
            try:
                await adb.run_adb(adb_bin, "-s", serial, "forward", "--remove", "tcp:%s" % port)
            except Exception:
                pass
        if self._tcpip_enabled:
            try:
                await adb.run_adb(adb_bin, "-s", serial, "usb")
            except Exception:
                pass
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass


# Bound by DeviceHub so the session can drop itself when the page is gone.
Session.on_idle = None


class DeviceHub:
    def __init__(self, adb_bin, jar_path):
        self.adb_bin = adb_bin
        self.jar_path = jar_path
        self.ports = PortPool()
        self.sessions = {}
        self.starting = set()
        self._props = {}
        self._lock = asyncio.Lock()
        Session.on_idle = self._idle_release
        HarmonySession.on_idle = self._idle_release

    async def _idle_release(self, session):
        current = self.sessions.get(session.serial)
        if current is session:
            await self.release(session.serial, session.token)

    async def list_devices(self):
        code, out, err = await adb.run_adb(self.adb_bin, "devices", "-l")
        if code != 0:
            raise RuntimeError(err or out or "adb devices 失败")
        devices = adb.parse_devices(out)
        for device in devices:
            device["platform"] = "android"
        devices.extend(await self._harmony_devices(devices))
        for device in devices:
            serial = device["serial"]
            if device["state"] == "device" and device.get("platform") != "harmony":
                props = await self._props_for(serial)
                device.update(props)
            device["busy"] = serial in self.sessions or serial in self.starting
            device["starting"] = serial in self.starting
        return devices

    async def _props_for(self, serial):
        cached = self._props.get(serial)
        if cached and time.time() - cached["at"] < 20:
            return cached["props"]
        code, out, _err = await adb.run_adb(
            self.adb_bin,
            "-s",
            serial,
            "shell",
            "getprop ro.product.model; getprop ro.build.version.release; wm size",
        )
        lines = [line.strip() for line in out.splitlines() if line.strip()]
        props = {
            "model": lines[0] if lines else "",
            "android": lines[1] if len(lines) > 1 else "",
            "size": adb.parse_wm_size(lines[2] if len(lines) > 2 else ""),
        }
        self._props[serial] = {"at": time.time(), "props": props}
        return props

    async def _harmony_devices(self, android_devices):
        binary = hdc.find_hdc()
        if not binary:
            return []
        try:
            code, out, err = await hdc.run_hdc(binary, "list", "targets", "-v", timeout=8)
        except Exception as exc:
            print("[%s] 读取鸿蒙设备失败: %s" % (time.strftime("%H:%M:%S"), exc), flush=True)
            return []
        if code != 0 and not out:
            return []
        seen = {device["serial"] for device in android_devices}
        found = []
        for device in hdc.parse_targets(out or err):
            if device["serial"] in seen:
                continue
            if device["state"] == "device":
                cached = self._props.get("harmony:" + device["serial"])
                if cached and time.time() - cached["at"] < 20:
                    device.update(cached["props"])
                else:
                    props = await self._harmony_props(binary, device["serial"])
                    self._props["harmony:" + device["serial"]] = {"at": time.time(), "props": props}
                    device.update(props)
            found.append(device)
        return found

    async def _harmony_props(self, binary, serial):
        code, out, _err = await hdc.run_hdc(
            binary, "-t", serial, "shell", "param", "get", "const.product.name", timeout=8
        )
        model = _harmony_model(out if code == 0 else "")
        return {"model": model or serial, "android": "", "size": ""}

    async def occupy(self, serial, token):
        adb.check_serial(serial)
        async with self._lock:
            if serial in self.sessions or serial in self.starting:
                raise BusyError("这台手机正在被使用")
            devices = await self.list_devices()
            found = None
            for device in devices:
                if device["serial"] == serial:
                    found = device
                    break
            if not found:
                raise RuntimeError("没有这台手机。请确认 USB 还插着。")
            if found["state"] != "device":
                raise RuntimeError("手机还没有授权。请在手机上点允许 USB 调试。")
            ports = self.ports.alloc()
            self.starting.add(serial)
        model = found.get("model") or serial
        if found.get("platform") == "harmony":
            binary = hdc.find_hdc()
            if not binary:
                self.ports.release(*ports)
                self.starting.discard(serial)
                raise RuntimeError("找不到 hdc。请安装 DevEco Studio，或设置环境变量 HDC。")
            session = HarmonySession(serial, model, token, ports)
            try:
                await session.start(binary)
            except Exception:
                await session.close(self.adb_bin)
                self.ports.release(*ports)
                self.starting.discard(serial)
                raise
            self.sessions[serial] = session
            self.starting.discard(serial)
            return session
        session = Session(serial, model, token, ports)
        try:
            await session.start(self.adb_bin, self.jar_path)
        except Exception:
            await session.close(self.adb_bin)
            self.ports.release(*ports)
            self.starting.discard(serial)
            raise
        self.sessions[serial] = session
        self.starting.discard(serial)
        return session

    def session_for_token(self, token):
        if not token:
            return None
        for session in self.sessions.values():
            if session.token == token:
                return session
        return None

    async def release(self, serial, token):
        async with self._lock:
            session = self.sessions.get(serial)
            if session is None:
                return False
            if session.token != token:
                raise PermissionError("不能释放别人正在用的手机")
            self.sessions.pop(serial, None)
            self.ports.release(session.public_port, session.video_port, session.bridge_port)
        await session.close(self.adb_bin)
        return True

    async def release_all(self):
        async with self._lock:
            items = list(self.sessions.values())
            self.sessions.clear()
            for session in items:
                self.ports.release(session.public_port, session.video_port, session.bridge_port)
        for session in items:
            await session.close(self.adb_bin)

    async def close(self):
        await self.release_all()


class BusyError(Exception):
    pass
