"""Pack scrcpy 4.0 control messages and parse the video socket.

The byte layout matches scrcpy 4.0 (server/src control.ControlMessageReader
and device.Streamer). Video packets and the 12-byte session header share the
same socket; session headers are the ones whose first bit is set.
"""

import struct

TYPE_INJECT_KEYCODE = 0
TYPE_INJECT_TEXT = 1
TYPE_INJECT_TOUCH = 2
TYPE_INJECT_SCROLL = 3
TYPE_EXPAND_NOTIFICATION = 5
TYPE_EXPAND_SETTINGS = 6
TYPE_COLLAPSE_PANELS = 7
TYPE_SET_DISPLAY_POWER = 10

ACTION_DOWN = 0
ACTION_UP = 1
ACTION_MOVE = 2

# scrcpy treats pointer id -1 as a mouse. Xiaomi drops finger events whose button state is 0.
POINTER_ID_MOUSE = (1 << 64) - 1
BUTTON_PRIMARY = 1

# Streamer.java
PACKET_FLAG_CONFIG = 1 << 62
PACKET_FLAG_KEY_FRAME = 1 << 61
SESSION_MARKER = 0x80000000

CODEC_H264 = 0x68323634

KEY_HOME = 3
KEY_BACK = 4
KEY_VOLUME_UP = 24
KEY_VOLUME_DOWN = 25
KEY_POWER = 26
KEY_ENTER = 66
KEY_DEL = 67
KEY_APP_SWITCH = 187
KEY_DPAD_UP = 19
KEY_DPAD_DOWN = 20
KEY_DPAD_LEFT = 21
KEY_DPAD_RIGHT = 22


def pack_touch(action, x, y, width, height, pressure=1.0):
    """32-byte mouse click in the video frame. Pointer id -1 plus the primary button."""
    if action == ACTION_UP:
        pressure = 0.0
        action_button = BUTTON_PRIMARY
        buttons = 0
    elif action == ACTION_MOVE:
        action_button = 0
        buttons = BUTTON_PRIMARY
    else:
        action_button = BUTTON_PRIMARY
        buttons = BUTTON_PRIMARY
    pressure_u16 = int(max(0.0, min(1.0, float(pressure))) * 0xFFFF)
    return struct.pack(
        ">BBQiiHHHii",
        TYPE_INJECT_TOUCH,
        action & 0xFF,
        POINTER_ID_MOUSE,
        int(x),
        int(y),
        int(width) & 0xFFFF,
        int(height) & 0xFFFF,
        pressure_u16,
        action_button,
        buttons,
    )


def pack_key(keycode):
    """Key down followed by key up."""
    down = struct.pack(">BBIII", TYPE_INJECT_KEYCODE, ACTION_DOWN, int(keycode), 0, 0)
    up = struct.pack(">BBIII", TYPE_INJECT_KEYCODE, ACTION_UP, int(keycode), 0, 0)
    return down + up


def pack_text(text):
    raw = text.encode("utf-8")[:300]
    return struct.pack(">BI", TYPE_INJECT_TEXT, len(raw)) + raw


def _scroll_component(value):
    # Server multiplies the [-1, 1] fixed-point value by 16, so 1.0 unit == 2048.
    value = max(-16.0, min(16.0, float(value)))
    encoded = int(round(value / 16.0 * 32768))
    return max(-32768, min(32767, encoded))


def pack_scroll(x, y, width, height, hscroll, vscroll):
    return struct.pack(
        ">BiiHHhhI",
        TYPE_INJECT_SCROLL,
        int(x),
        int(y),
        int(width) & 0xFFFF,
        int(height) & 0xFFFF,
        _scroll_component(hscroll),
        _scroll_component(vscroll),
        0,
    )


def pack_type(message_type):
    return struct.pack(">B", message_type)


def pack_display_power(on):
    return struct.pack(">BB", TYPE_SET_DISPLAY_POWER, 1 if on else 0)


def parse_device_name(raw):
    return raw.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()


class VideoDemuxer:
    """Pull complete video events out of a byte stream.

    After the dummy byte, 64-byte device name and 4-byte codec id have been
    consumed, the remaining stream is a sequence of 12-byte session headers
    and length-prefixed frames.
    """

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf.extend(data)
        events = []
        while True:
            if len(self.buf) < 12:
                break
            first = struct.unpack_from(">I", self.buf, 0)[0]
            if first & SESSION_MARKER:
                _flags, width, height = struct.unpack_from(">III", self.buf, 0)
                del self.buf[:12]
                events.append(("session", width, height))
                continue
            _pts, size = struct.unpack_from(">QI", self.buf, 0)
            if size < 0 or size > 8_000_000:
                raise ValueError("视频帧长度异常: %s" % size)
            if len(self.buf) < 12 + size:
                break
            pts_flags = struct.unpack_from(">Q", self.buf, 0)[0]
            payload = bytes(self.buf[12 : 12 + size])
            del self.buf[: 12 + size]
            kind = "delta"
            if pts_flags & PACKET_FLAG_CONFIG:
                kind = "config"
            elif pts_flags & PACKET_FLAG_KEY_FRAME:
                kind = "key"
            events.append((kind, payload))
        return events
