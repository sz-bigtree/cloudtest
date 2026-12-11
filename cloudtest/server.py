"""HTTP and WebSocket server for the intranet device page."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from .adb import find_adb
from .session import BusyError, DeviceHub

ROOT = Path(__file__).resolve().parent.parent
WEB_ROOT = ROOT / "web"
JAR_PATH = ROOT / "vendor" / "scrcpy-server"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
}


def log(message):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), message), flush=True)


def _udp_lan_ip(probe):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((probe, 9))
        return sock.getsockname()[0]
    except Exception:
        return ""
    finally:
        sock.close()


def lan_ip():
    if sys.platform == "darwin":
        try:
            out = subprocess.check_output(["ipconfig", "getifaddr", "en0"], text=True, timeout=2).strip()
            if out:
                return out
        except Exception:
            pass
    for probe in ("172.20.20.1", "8.8.8.8"):
        found = _udp_lan_ip(probe)
        if found and not found.startswith("127."):
            return found
    return "127.0.0.1"


def _ws_accept(key):
    digest = hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _encode_frame(opcode, payload):
    first = 0x80 | opcode
    length = len(payload)
    if length < 126:
        header = bytes((first, length))
    elif length < 65536:
        header = bytes((first, 126)) + struct.pack(">H", length)
    else:
        header = bytes((first, 127)) + struct.pack(">Q", length)
    return header + payload


class WebSocket:
    def __init__(self, reader, writer, leftover):
        self.reader = reader
        self.writer = writer
        self.buf = bytearray(leftover)
        self.alive = True

    async def send_text(self, obj):
        if isinstance(obj, str):
            data = obj.encode("utf-8")
        else:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        await self._send(1, data)

    async def send_bytes(self, payload):
        await self._send(2, payload)

    async def _send(self, opcode, payload):
        if not self.alive:
            raise ConnectionError("连接已关闭")
        self.writer.write(_encode_frame(opcode, payload))
        await self.writer.drain()

    async def recv(self):
        while self.alive:
            opcode, payload = await self._read_frame()
            if opcode == 8:
                self.alive = False
                return None
            if opcode == 9:
                await self._send(10, payload)
                continue
            if opcode == 10:
                continue
            if opcode == 1:
                return payload.decode("utf-8", "replace")
            if opcode == 2:
                return payload
        return None

    async def _read_frame(self):
        header = await self._read_exact(2)
        opcode = header[0] & 0x0F
        masked = header[1] & 0x80
        length = header[1] & 0x7F
        if length == 126:
            length = struct.unpack(">H", await self._read_exact(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", await self._read_exact(8))[0]
        if length > 1_000_000:
            raise ValueError("消息过大")
        mask = await self._read_exact(4) if masked else b""
        payload = await self._read_exact(length) if length else b""
        if masked:
            payload = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        return opcode, payload

    async def _read_exact(self, size):
        while len(self.buf) < size:
            chunk = await self.reader.read(65536)
            if not chunk:
                raise ConnectionError("连接已关闭")
            self.buf.extend(chunk)
        data = bytes(self.buf[:size])
        del self.buf[:size]
        return data

    def close(self):
        self.alive = False
        try:
            self.writer.close()
        except Exception:
            pass


class App:
    def __init__(self, hub):
        self.hub = hub

    async def handle(self, reader, writer):
        upgraded = False
        try:
            upgraded = await self._handle(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        except Exception as exc:
            log("请求失败: %s" % exc)
            try:
                await self._send(writer, 500, {"error": "服务内部错误"}, {})
            except Exception:
                pass
        finally:
            if not upgraded:
                try:
                    writer.close()
                except Exception:
                    pass

    async def _handle(self, reader, writer):
        request = await self._read_request(reader)
        if request is None:
            return False
        method, target, headers, body, leftover = request
        path, _, query = target.partition("?")
        params = urllib.parse.parse_qs(query)
        peer = writer.get_extra_info("peername")
        peer_ip = peer[0] if peer else ""

        if method == "GET" and not path.startswith("/api") and path != "/ws":
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            if ".." in rel or rel.startswith("/"):
                await self._send(writer, 404, {"error": "没有这个地址"}, headers)
                return False
            await self._send_file(writer, rel, _content_type(rel))
            return False

        if method == "GET" and path == "/api/devices":
            try:
                devices = await self.hub.list_devices()
            except Exception as exc:
                await self._send(writer, 500, {"error": str(exc)}, headers)
                return False
            await self._send(
                writer,
                200,
                {"host": lan_ip(), "devices": devices, "local": _is_local(peer_ip)},
                headers,
            )
            return False

        if method == "GET" and path == "/api/session":
            token = _token(headers, params, body)
            session = self.hub.session_for_token(token)
            if session is None:
                await self._send(writer, 404, {"error": "没有正在使用的手机"}, headers)
                return False
            await self._send(writer, 200, session.snapshot(lan_ip()), headers)
            return False

        if method == "POST" and path.startswith("/api/devices/") and path.endswith("/use"):
            serial = urllib.parse.unquote(path[len("/api/devices/") : -len("/use")])
            token = secrets.token_urlsafe(18)
            try:
                session = await self.hub.occupy(serial, token)
            except BusyError as exc:
                await self._send(writer, 409, {"error": str(exc)}, headers)
                return False
            except Exception as exc:
                await self._send(writer, 400, {"error": str(exc)}, headers)
                return False
            payload = session.snapshot(lan_ip())
            payload["token"] = token
            await self._send(writer, 200, payload, headers)
            return False

        if method == "POST" and path == "/api/release":
            token = _token(headers, params, body)
            session = self.hub.session_for_token(token)
            if session is None:
                await self._send(writer, 200, {"ok": True}, headers)
                return False
            try:
                await self.hub.release(session.serial, token)
            except PermissionError as exc:
                await self._send(writer, 403, {"error": str(exc)}, headers)
                return False
            await self._send(writer, 200, {"ok": True}, headers)
            return False

        if method == "POST" and path == "/api/release-all":
            if not _is_local(peer_ip):
                await self._send(writer, 403, {"error": "只能在插着手机的这台电脑上结束全部占用"}, headers)
                return False
            await self.hub.release_all()
            await self._send(writer, 200, {"ok": True}, headers)
            return False

        if method == "GET" and path == "/ws":
            token = (params.get("token") or [""])[0]
            session = self.hub.session_for_token(token)
            if session is None:
                await self._send(writer, 404, {"error": "占用已经结束"}, headers)
                return False
            key = headers.get("sec-websocket-key", "")
            if not key:
                await self._send(writer, 400, {"error": "不是 WebSocket 请求"}, headers)
                return False
            accept = _ws_accept(key)
            writer.write(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    "Sec-WebSocket-Accept: %s\r\n"
                    "\r\n" % accept
                ).encode("ascii")
            )
            await writer.drain()
            ws = WebSocket(reader, writer, leftover)
            await self._run_ws(session, ws)
            return True

        await self._send(writer, 404, {"error": "没有这个地址"}, headers)
        return False

    async def _run_ws(self, session, ws):
        pump = None
        try:
            await session.attach_ws(ws)
            pump = asyncio.create_task(session.pump_ws(ws))
            while True:
                message = await ws.recv()
                if message is None:
                    break
                if not isinstance(message, str):
                    continue
                try:
                    payload = json.loads(message)
                except json.JSONDecodeError:
                    continue
                try:
                    await session.handle_input(payload)
                except Exception as exc:
                    log("控制失败: %s" % exc)
        except Exception as exc:
            log("画面连接结束: %s" % exc)
        finally:
            if session.ws is ws:
                session.ws = None
                session.arm_idle(15)
            if pump is not None:
                pump.cancel()
                try:
                    await pump
                except (asyncio.CancelledError, Exception):
                    pass
            ws.close()

    async def _read_request(self, reader):
        data = bytearray()
        while b"\r\n\r\n" not in data:
            chunk = await reader.read(4096)
            if not chunk:
                return None
            data.extend(chunk)
            if len(data) > 1024 * 1024:
                raise ValueError("请求头过大")
        head, rest = bytes(data).split(b"\r\n\r\n", 1)
        lines = head.decode("iso-8859-1", "replace").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) < 2:
            raise ValueError("请求行不合法")
        method, target = parts[0], parts[1]
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0") or 0)
        if length > 1024 * 1024:
            raise ValueError("请求体过大")
        body = rest
        while len(body) < length:
            chunk = await reader.read(length - len(body))
            if not chunk:
                break
            body += chunk
        payload = body[:length]
        leftover = body[length:]
        return method, target, headers, payload, leftover

    async def _send_file(self, writer, filename, content_type):
        path = WEB_ROOT / filename
        if not path.is_file():
            await self._send(writer, 404, {"error": "页面文件缺失"}, {})
            return
        body = path.read_bytes()
        header = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: %s\r\n"
            "Content-Length: %s\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n"
            "\r\n" % (content_type, len(body))
        )
        writer.write(header.encode("ascii") + body)
        await writer.drain()

    async def _send(self, writer, status, payload, headers):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        reason = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found", 409: "Conflict", 500: "Error"}.get(
            status, "Error"
        )
        header = (
            "HTTP/1.1 %s %s\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Content-Length: %s\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n"
            "\r\n" % (status, reason, len(body))
        )
        writer.write(header.encode("ascii") + body)
        await writer.drain()


def _token(headers, params, body):
    if headers.get("x-token"):
        return headers["x-token"]
    if params.get("token"):
        return params["token"][0]
    if body:
        try:
            data = json.loads(body.decode("utf-8"))
        except Exception:
            return ""
        if isinstance(data, dict) and data.get("token"):
            return str(data["token"])
    return ""


def _is_local(ip):
    return ip in ("127.0.0.1", "::1")


def _content_type(name):
    if name.endswith(".js"):
        return "text/javascript; charset=utf-8"
    if name.endswith(".css"):
        return "text/css; charset=utf-8"
    if name.endswith(".html"):
        return "text/html; charset=utf-8"
    if name.endswith(".wasm"):
        return "application/wasm"
    if name.endswith(".txt"):
        return "text/plain; charset=utf-8"
    return "application/octet-stream"


async def _prevent_sleep():
    """Return a caffeinate process on macOS. On Windows set the execution state."""
    if sys.platform == "win32":
        try:
            import ctypes
            es_continuous = 0x80000000
            es_system_required = 0x00000001
            es_display_required = 0x00000002
            ctypes.windll.kernel32.SetThreadExecutionState(
                es_continuous | es_system_required | es_display_required
            )
            return "win32"
        except Exception:
            log("未能阻止系统休眠，服务继续运行。")
            return None
    if sys.platform != "darwin":
        return None
    try:
        return await asyncio.create_subprocess_exec(
            "caffeinate",
            "-im",
            "-w",
            str(os.getpid()),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except FileNotFoundError:
        return None


def _allow_sleep(held):
    if held == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        except Exception:
            pass
        return
    if held and getattr(held, "returncode", None) is None:
        held.terminate()


async def serve(host, port):
    if not JAR_PATH.is_file():
        raise SystemExit("缺少投屏组件 %s" % JAR_PATH)
    adb_bin = find_adb()
    hub = DeviceHub(adb_bin, str(JAR_PATH))
    app = App(hub)
    held = await _prevent_sleep()

    server = await asyncio.start_server(app.handle, host, port)
    address = lan_ip()
    log("内网真机已启动")
    log("同事浏览器打开  http://%s:%s" % (address, port))
    if held:
        log("手机保持 USB 连接。这台电脑在服务运行期间不会自动休眠。")
    else:
        log("手机保持 USB 连接。")

    try:
        async with server:
            await server.serve_forever()
    finally:
        await hub.close()
        _allow_sleep(held)


def main(argv=None):
    parser = argparse.ArgumentParser(description="把 USB 上的 Android 手机分享给内网同事")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8756)
    args = parser.parse_args(argv)
    try:
        asyncio.run(serve(args.host, args.port))
    except KeyboardInterrupt:
        log("已停止")


if __name__ == "__main__":
    main()
