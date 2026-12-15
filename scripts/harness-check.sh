#!/usr/bin/env bash
# 内网真机 harness。仓库根目录是 scripts/ 的上一级。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

FAILS=0
WARNS=0

for arg in "$@"; do
  case "$arg" in
    -h|--help) echo "Usage: $0"; exit 0 ;;
    *) echo "Unknown arg: $arg"; exit 2 ;;
  esac
done

pass() { printf '[PASS] %s\n' "$1"; }
fail() { printf '[FAIL] %s\n' "$1"; FAILS=$((FAILS + 1)); }
warn() { printf '[WARN] %s\n' "$1"; WARNS=$((WARNS + 1)); }
skip() { printf '[SKIP] %s\n' "$1"; }

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required"
  exit 1
fi

echo "== 内网真机 harness =="
echo "root: $ROOT"

missing=0
for f in AGENTS.md README.md docs/architecture.md docs/coding-standards.md docs/pitfalls.md docs/harness.md docs/mac.md docs/windows.md docs/harness-state.template.md start.bat; do
  if [[ ! -f "$ROOT/$f" ]]; then
    fail "missing $f"
    missing=1
  fi
done
[[ "$missing" -eq 0 ]] && pass "docs base"

missing=0
for f in \
  serve.py \
  cloudtest/__init__.py \
  cloudtest/adb.py \
  cloudtest/protocol.py \
  cloudtest/server.py \
  cloudtest/session.py \
  web/index.html \
  web/app.js \
  web/app.css \
  web/h264-worker.js \
  web/TinyH264.js \
  web/TinyH264Decoder.js \
  vendor/scrcpy-server
do
  if [[ ! -f "$ROOT/$f" ]]; then
    fail "missing $f"
    missing=1
  fi
done
[[ "$missing" -eq 0 ]] && pass "app files"

export PYTHONPYCACHEPREFIX="${TMPDIR:-/tmp}/cloudtest-pycache"
if python3 -m compileall -q serve.py cloudtest; then
  pass "python compile"
else
  fail "python compile"
fi

if python3 - <<'PY'
import struct
from cloudtest.protocol import (
    PACKET_FLAG_CONFIG,
    PACKET_FLAG_KEY_FRAME,
    SESSION_MARKER,
    VideoDemuxer,
    pack_key,
    pack_scroll,
    pack_touch,
)

touch = pack_touch(0, 1, 2, 1080, 2340)
assert len(touch) == 32, len(touch)
assert touch[2:10] == b"\xff" * 8
assert touch[-8:] == b"\x00\x00\x00\x01\x00\x00\x00\x01"
up = pack_touch(1, 1, 2, 1080, 2340)
assert up[-8:] == b"\x00\x00\x00\x01" + b"\x00\x00\x00\x00"
from cloudtest.hdc import agent_filename, agent_is_usable, parse_targets, uitest_uses_unix_socket
assert uitest_uses_unix_socket("7.0.0.1", "arm64")
assert not uitest_uses_unix_socket("5.0.0.1", "arm64")
assert agent_filename("7.0.0.1", "arm64") == "uitest_agent_v1.2.2.so"
assert agent_is_usable("UITEST_AGENT_LIBRARY@v0.0.0#1.2.2", "uitest_agent_v1.2.2.so")
assert not agent_is_usable("UITEST_AGENT_LIBRARY@v0.0.0#1.1.10", "uitest_agent_v1.2.2.so")
assert not agent_is_usable("", "uitest_agent_v1.2.2.so")
listed = parse_targets("FMR0223A28000366\tUSB\tConnected\tlocalhost\thdc\n")
assert listed[0]["platform"] == "harmony" and listed[0]["state"] == "device"
key = pack_key(3)
assert len(key) == 28, len(key)
scroll = pack_scroll(0, 0, 100, 200, 0, 1)
assert scroll[15:17] == b"\x08\x00", scroll[15:17].hex()

session = struct.pack(">III", SESSION_MARKER, 590, 1280)
config = struct.pack(">QI", PACKET_FLAG_CONFIG, 4) + b"cfg!"
keyframe = struct.pack(">QI", PACKET_FLAG_KEY_FRAME, 3) + b"key"
blob = session + config + keyframe
# Split across two feeds to catch leftover buffering.
demux = VideoDemuxer()
first = demux.feed(blob[:20])
second = demux.feed(blob[20:])
events = first + second
assert [item[0] for item in events] == ["session", "config", "key"], events
assert events[0][1:] == (590, 1280)
assert events[1][1] == b"cfg!"
assert events[2][1] == b"key"
PY
then
  pass "protocol fixtures"
else
  fail "protocol fixtures"
fi

sec_rc=0
python3 - "$ROOT" <<'PY' || sec_rc=$?
import os, re, sys
root = sys.argv[1]
skip_dirs = {".git", ".pycache", "__pycache__", ".cursor", "docs"}
secret_re = re.compile(r"keyPassword|storePassword|BEGIN PRIVATE KEY")
users_re = re.compile(r"/Users/")
suffixes = (".py", ".js", ".html", ".css")
secret_hits, user_hits = [], []
for dirpath, dirnames, filenames in os.walk(root):
    dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".pycache")]
    for name in filenames:
        if not name.endswith(suffixes):
            continue
        path = os.path.join(dirpath, name)
        rel = os.path.relpath(path, root)
        text = open(path, encoding="utf-8", errors="replace").read()
        if secret_re.search(text):
            secret_hits.append(rel)
        if users_re.search(text):
            user_hits.append(rel)
if secret_hits:
    print("SECRETS")
    print("\n".join(secret_hits))
if user_hits:
    print("USERS_PATH")
    print("\n".join(user_hits))
sys.exit(1 if secret_hits or user_hits else 0)
PY
if [[ "$sec_rc" -eq 0 ]]; then
  pass "no secrets or /Users/ in app source"
else
  fail "secrets or /Users/ in app source"
fi

if command -v node >/dev/null 2>&1; then
  node_ok=1
  for f in web/app.js web/h264-worker.js web/TinyH264Decoder.js; do
    if ! node --check "$f"; then
      node_ok=0
    fi
  done
  if [[ "$node_ok" -eq 1 ]]; then
    pass "javascript syntax"
  else
    fail "javascript syntax"
  fi
else
  skip "javascript syntax (node not installed)"
fi

if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  untracked="$(git ls-files --others --exclude-standard)"
  missed=""
  if [[ -n "$untracked" ]]; then
    while IFS= read -r f; do
      [[ -z "$f" ]] && continue
      case "$f" in
        docs/.harness-state.md) continue ;;
        __pycache__/*|.pycache/*|*.pyc) continue ;;
      esac
      case "$f" in
        *.py|*.js|*.html|*.css|*.bat|*.md|*.mdc|AGENTS.md|scripts/harness-check.sh)
          missed="${missed}${f}"$'\n'
          ;;
      esac
    done <<< "$untracked"
  fi
  if [[ -z "$missed" ]]; then
    pass "new files are git added"
  else
    fail "untracked files are not git added"
    printf '%s' "$missed" | sed 's/^/  /'
    echo "hint: git add the files above. Skip docs/.harness-state.md. Do not commit unless the user asked."
  fi
else
  skip "untracked-file check (not a git work tree)"
fi

echo "== result: $FAILS failed, $WARNS warn =="
[[ "$FAILS" -gt 0 ]] && exit 1
exit 0
