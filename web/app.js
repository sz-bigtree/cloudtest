const TOKEN_KEY = "cloudtest.token";

const listView = document.querySelector("#list-view");
const sessionView = document.querySelector("#session-view");
const cards = document.querySelector("#cards");
const empty = document.querySelector("#empty");
const listError = document.querySelector("#list-error");
const hostLine = document.querySelector("#host-line");
const releaseAll = document.querySelector("#release-all");
const canvas = document.querySelector("#screen");
const stage = document.querySelector("#stage");
const stageStatus = document.querySelector("#stage-status");
const sessionTitle = document.querySelector("#session-title");
const adbCmd = document.querySelector("#adb-cmd");
const connectHint = document.querySelector("#connect-hint");
const adbWarn = document.querySelector("#adb-warn");
const sessionError = document.querySelector("#session-error");
const ctx = canvas.getContext("2d", { alpha: false });
let yuvImage = null;
let software = null;
let mirror = "android";

let pollTimer = 0;
let socket = null;
let socketGen = 0;
let videoW = 0;
let videoH = 0;
let pressing = false;
let decoder = null;
let avcConfig = null;
let configured = false;
let timestamp = 0;
let lanHost = "";

document.querySelector("#refresh").addEventListener("click", loadDevices);
releaseAll.addEventListener("click", async () => {
  await fetch("/api/release-all", { method: "POST" });
  sessionStorage.removeItem(TOKEN_KEY);
  leaveSession();
  loadDevices();
});
document.querySelector("#copy-adb").addEventListener("click", copyAdb);
document.querySelector("#release").addEventListener("click", release);
document.querySelector("#text-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = document.querySelector("#text-input");
  const text = input.value;
  if (!text) return;
  send({ type: "text", text });
  input.value = "";
});
document.querySelector("#keybar").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.key) send({ type: "key", code: Number(button.dataset.key) });
  if (button.dataset.panel) send({ type: "panel", name: button.dataset.panel });
});

canvas.addEventListener("pointerdown", (event) => {
  canvas.setPointerCapture(event.pointerId);
  pressing = true;
  send(touch(0, event));
});
canvas.addEventListener("pointermove", (event) => {
  if (!pressing) return;
  send(touch(2, event));
});
canvas.addEventListener("pointerup", (event) => {
  pressing = false;
  send(touch(1, event));
});
canvas.addEventListener("pointercancel", (event) => {
  pressing = false;
  send(touch(1, event));
});
canvas.addEventListener("wheel", (event) => {
  event.preventDefault();
  if (!videoW) return;
  const point = pointOf(event);
  const scale = event.deltaMode === 0 ? 100 : 1;
  const clamp = (value) => Math.max(-6, Math.min(6, value));
  send({
    type: "scroll",
    x: point.x,
    y: point.y,
    w: videoW,
    h: videoH,
    hx: clamp(-event.deltaX / scale),
    v: clamp(-event.deltaY / scale),
  });
}, { passive: false });

window.addEventListener("keydown", (event) => {
  if (sessionView.hidden) return;
  const tag = document.activeElement && document.activeElement.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA") return;
  if (event.metaKey || event.ctrlKey || event.altKey || event.isComposing) return;
  const map = {
    Escape: 4,
    Backspace: 67,
    Enter: 66,
    ArrowUp: 19,
    ArrowDown: 20,
    ArrowLeft: 21,
    ArrowRight: 22,
  };
  if (map[event.key]) {
    event.preventDefault();
    send({ type: "key", code: map[event.key] });
    return;
  }
  if (event.key.length === 1) {
    event.preventDefault();
    send({ type: "text", text: event.key });
  }
});

function token() {
  return sessionStorage.getItem(TOKEN_KEY) || "";
}

async function api(path, options) {
  const headers = Object.assign({ "X-Token": token() }, (options && options.headers) || {});
  const response = await fetch(path, Object.assign({}, options, { headers }));
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.error || "请求失败");
    error.status = response.status;
    throw error;
  }
  return data;
}

function showList() {
  listView.hidden = false;
  sessionView.hidden = true;
  if (!pollTimer) pollTimer = window.setInterval(loadDevices, 2000);
}

function showSession() {
  listView.hidden = true;
  sessionView.hidden = false;
  if (pollTimer) {
    window.clearInterval(pollTimer);
    pollTimer = 0;
  }
}

async function loadDevices() {
  try {
    const data = await api("/api/devices");
    lanHost = data.host || lanHost;
    showAddress(data.host);
    releaseAll.hidden = !data.local;
    listError.hidden = true;
    renderCards(data.devices || []);
  } catch (error) {
    listError.hidden = false;
    listError.textContent = error.message;
  }
}

function renderCards(devices) {
  cards.replaceChildren();
  const visible = devices.filter((device) => device.state === "device" || device.state === "unauthorized");
  empty.hidden = visible.length > 0;
  empty.textContent = "还没有手机。用数据线接到这台电脑，打开开发者选项里的 USB 调试，并在手机上点允许。";
  visible.forEach((device) => {
    const card = document.createElement("article");
    card.className = "card";
    const pill = document.createElement("span");
    pill.className = "pill";
    if (device.state !== "device") {
      pill.className += " wait";
      pill.textContent = "等待授权";
    } else if (device.busy) {
      pill.className += " busy";
      pill.textContent = device.starting ? "正在连接" : "使用中";
    } else {
      pill.textContent = "空闲";
    }
    const title = document.createElement("h3");
    title.textContent = device.model || device.serial;
    const meta = document.createElement("p");
    meta.className = "meta";
    const system = device.platform === "harmony"
      ? "鸿蒙"
      : (device.android ? "Android " + device.android : "");
    meta.textContent = [system, device.size || ""].filter(Boolean).join(" · ");
    const serial = document.createElement("p");
    serial.className = "serial";
    serial.textContent = device.serial;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "开始使用";
    button.disabled = device.state !== "device" || device.busy;
    button.addEventListener("click", () => occupy(device, button));
    card.append(pill, title, meta, serial, button);
    cards.append(card);
  });
}

async function occupy(device, button) {
  button.disabled = true;
  button.textContent = "正在连接…";
  listError.hidden = true;
  try {
    const data = await api("/api/devices/" + encodeURIComponent(device.serial) + "/use", { method: "POST" });
    sessionStorage.setItem(TOKEN_KEY, data.token);
    enterSession(data);
  } catch (error) {
    listError.hidden = false;
    listError.textContent = error.message;
    button.disabled = false;
    button.textContent = "开始使用";
  }
}

function showAddress(host) {
  const port = location.port ? ":" + location.port : "";
  hostLine.textContent = "同事打开  http://" + (host || lanHost || location.hostname) + port;
}

function adbText(data) {
  if (!data.adbPort) return data.adb || "";
  const here = location.hostname;
  const host = here === "localhost" || here === "127.0.0.1" ? lanHost : here;
  if (!host) return data.adb || "";
  if (data.platform === "harmony") return "hdc -s " + host + ":" + data.adbPort + " list targets";
  return "adb connect " + host + ":" + data.adbPort;
}

function enterSession(data) {
  showSession();
  sessionTitle.textContent = data.name || data.model || "手机";
  mirror = data.platform === "harmony" ? "harmony" : "android";
  const command = adbText(data);
  adbCmd.textContent = command || (mirror === "harmony" ? "远程 hdc 还没准备好" : "远程 adb 还没准备好");
  if (mirror === "harmony") {
    connectHint.textContent = "同事在自己的电脑上执行上面的命令，能列出这台手机即可。DevEco Studio 使用这个 hdc 地址。服务不会执行会重启手机的 tmode。";
  } else {
    connectHint.textContent = "第一次连的时候，手机上会弹出 USB 调试授权。在左侧画面里点「允许」，并勾选「始终允许」。之后 Android Studio 的设备列表里会出现这台手机。";
  }
  adbWarn.hidden = !data.adbError;
  adbWarn.textContent = data.adbError || "";
  sessionError.hidden = true;
  stageStatus.hidden = false;
  stageStatus.textContent = "正在打开画面…";
  resetDecoder();
  openSocket();
}

function leaveSession() {
  if (socket) {
    socket.onclose = null;
    socket.close();
    socket = null;
  }
  resetDecoder();
  showList();
}

async function release() {
  try {
    await api("/api/release", { method: "POST" });
  } catch (error) {
    sessionError.hidden = false;
    sessionError.textContent = error.message;
  }
  sessionStorage.removeItem(TOKEN_KEY);
  leaveSession();
  loadDevices();
}

function openSocket() {
  const gen = ++socketGen;
  if (socket) {
    socket.onclose = null;
    socket.close();
  }
  const protocol = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(protocol + "://" + location.host + "/ws?token=" + encodeURIComponent(token()));
  socket.binaryType = "arraybuffer";
  socket.onmessage = (event) => {
    if (typeof event.data === "string") {
      const message = JSON.parse(event.data);
      if (message.type === "screen") {
        videoW = message.width;
        videoH = message.height;
        mirror = message.platform === "harmony" ? "harmony" : "android";
        stage.style.aspectRatio = message.width + " / " + message.height;
        if (message.name) sessionTitle.textContent = message.name;
      }
      return;
    }
    const bytes = new Uint8Array(event.data);
    if (mirror === "harmony" || (bytes.length > 2 && bytes[0] === 0xff && bytes[1] === 0xd8)) {
      drawJpeg(bytes);
      return;
    }
    onVideo(bytes);
  };
  socket.onclose = async () => {
    if (gen !== socketGen || sessionView.hidden) return;
    stageStatus.hidden = false;
    stageStatus.textContent = "画面断开了，正在确认占用…";
    try {
      await api("/api/session");
      if (gen === socketGen) openSocket();
    } catch (error) {
      sessionStorage.removeItem(TOKEN_KEY);
      leaveSession();
      loadDevices();
    }
  };
  socket.onerror = () => {
    stageStatus.hidden = false;
    stageStatus.textContent = "画面连接失败";
  };
}

function send(message) {
  if (!socket || socket.readyState !== WebSocket.OPEN) return;
  socket.send(JSON.stringify(message));
}

function pointOf(event) {
  const rect = canvas.getBoundingClientRect();
  const x = ((event.clientX - rect.left) / rect.width) * videoW;
  const y = ((event.clientY - rect.top) / rect.height) * videoH;
  return {
    x: Math.max(0, Math.min(videoW - 1, Math.round(x))),
    y: Math.max(0, Math.min(videoH - 1, Math.round(y))),
  };
}

function touch(action, event) {
  const point = pointOf(event);
  return { type: "touch", action, x: point.x, y: point.y, w: videoW, h: videoH };
}

async function copyAdb() {
  const text = adbCmd.textContent || "";
  try {
    await navigator.clipboard.writeText(text);
  } catch (error) {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  const button = document.querySelector("#copy-adb");
  button.textContent = "已复制";
  window.setTimeout(() => {
    button.textContent = "复制";
  }, 1200);
}

function wantsSoftwareDecoder() {
  return !window.isSecureContext || typeof VideoDecoder === "undefined";
}

function resetDecoder() {
  if (decoder) {
    try { decoder.close(); } catch (error) { /* already closed */ }
  }
  if (software) {
    software.close();
    software = null;
  }
  decoder = null;
  configured = false;
  avcConfig = null;
  timestamp = 0;
}

function ensureSoftware() {
  if (software) return software;
  const worker = new Worker("/h264-worker.js", { type: "module" });
  const queue = [];
  let ready = false;
  worker.onmessage = (event) => {
    const message = event.data;
    if (message.type === "ready") {
      ready = true;
      queue.splice(0).forEach((frame) => worker.postMessage(frame, [frame]));
      return;
    }
    if (message.type === "pic") {
      drawYuv(new Uint8Array(message.data), message.width, message.height);
      stageStatus.hidden = true;
      return;
    }
    if (message.type === "error") {
      stageStatus.hidden = false;
      stageStatus.textContent = "画面解码失败。请释放后重新点「开始使用」。";
    }
  };
  worker.onerror = () => {
    stageStatus.hidden = false;
    stageStatus.textContent = "画面解码器没有启动。请刷新页面。";
  };
  software = {
    feed(bytes) {
      const copy = bytes.slice().buffer;
      if (!ready) {
        queue.push(copy);
        return;
      }
      worker.postMessage(copy, [copy]);
    },
    close() {
      worker.terminate();
    },
  };
  return software;
}

function drawYuv(yuv, width, height) {
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
    yuvImage = null;
  }
  if (!yuvImage) yuvImage = ctx.createImageData(width, height);
  const dst = yuvImage.data;
  const ySize = width * height;
  const uStart = ySize;
  const vStart = ySize + (ySize >> 2);
  const uvWidth = width >> 1;
  let offset = 0;
  for (let row = 0; row < height; row += 1) {
    const yRow = row * width;
    const uvRow = (row >> 1) * uvWidth;
    for (let col = 0; col < width; col += 1) {
      const y = yuv[yRow + col];
      const u = yuv[uStart + uvRow + (col >> 1)] - 128;
      const v = yuv[vStart + uvRow + (col >> 1)] - 128;
      dst[offset++] = clampByte(y + (359 * v >> 8));
      dst[offset++] = clampByte(y - (88 * u >> 8) - (183 * v >> 8));
      dst[offset++] = clampByte(y + (454 * u >> 8));
      dst[offset++] = 255;
    }
  }
  ctx.putImageData(yuvImage, 0, 0);
}

let jpegTicket = 0;

function drawJpeg(bytes) {
  const ticket = ++jpegTicket;
  const blob = new Blob([bytes], { type: "image/jpeg" });
  createImageBitmap(blob).then((bitmap) => {
    if (ticket !== jpegTicket) {
      bitmap.close();
      return;
    }
    if (!videoW || !videoH) {
      videoW = bitmap.width;
      videoH = bitmap.height;
    }
    if (canvas.width !== videoW || canvas.height !== videoH) {
      canvas.width = videoW;
      canvas.height = videoH;
    }
    ctx.drawImage(bitmap, 0, 0, videoW, videoH);
    bitmap.close();
    stageStatus.hidden = true;
  }).catch(() => {
    stageStatus.hidden = false;
    stageStatus.textContent = "画面没有画出来。请释放后重新点「开始使用」。";
  });
}

function clampByte(value) {
  if (value < 0) return 0;
  if (value > 255) return 255;
  return value;
}

function ensureDecoder() {
  if (decoder && decoder.state !== "closed") return decoder;
  if (typeof VideoDecoder === "undefined") return null;
  decoder = new VideoDecoder({
    output(frame) {
      if (canvas.width !== frame.displayWidth || canvas.height !== frame.displayHeight) {
        canvas.width = frame.displayWidth;
        canvas.height = frame.displayHeight;
      }
      ctx.drawImage(frame, 0, 0);
      frame.close();
      stageStatus.hidden = true;
    },
    error(error) {
      configured = false;
      stageStatus.hidden = false;
      stageStatus.textContent = "画面解码失败：" + error.message;
    },
  });
  return decoder;
}

function onVideo(packet) {
  if (!packet.length) return;
  const kind = packet[0];
  const data = packet.subarray(1);
  if (wantsSoftwareDecoder()) {
    ensureSoftware().feed(data);
    return;
  }
  if (kind === 1) {
    configure(data);
    return;
  }
  if (!configured) {
    if (kind === 2 && avcConfig) configure(avcConfig);
    if (!configured) return;
  }
  const chunkType = kind === 2 ? "key" : "delta";
  const sample = toSample(data, chunkType === "key");
  if (!sample || !sample.length) return;
  timestamp += 33000;
  try {
    ensureDecoder().decode(new EncodedVideoChunk({
      type: chunkType,
      timestamp,
      data: sample,
    }));
  } catch (error) {
    configured = false;
    stageStatus.hidden = false;
    stageStatus.textContent = "画面解码失败：" + error.message;
  }
}

function configure(data) {
  const description = isAnnexB(data) ? avccFromAnnexB(data) : { description: data, codec: codecFromAvcC(data) };
  if (!description || !description.codec) return;
  avcConfig = data;
  const target = ensureDecoder();
  if (!target) return;
  try {
    if (target.state === "configured") target.reset();
    target.configure({
      codec: description.codec,
      description: description.description,
      optimizeForLatency: true,
      hardwareAcceleration: "prefer-hardware",
    });
    configured = true;
  } catch (error) {
    configured = false;
    stageStatus.hidden = false;
    stageStatus.textContent = "无法配置解码器：" + error.message;
  }
}

function isAnnexB(data) {
  return data.length >= 4 && data[0] === 0 && data[1] === 0 && (data[2] === 1 || data[3] === 1);
}

function splitNals(data) {
  const starts = [];
  for (let i = 0; i + 3 < data.length; i += 1) {
    if (data[i] !== 0 || data[i + 1] !== 0) continue;
    if (data[i + 2] === 1) {
      starts.push({ at: i, nal: i + 3 });
      i += 2;
    } else if (i + 3 < data.length && data[i + 2] === 0 && data[i + 3] === 1) {
      starts.push({ at: i, nal: i + 4 });
      i += 3;
    }
  }
  return starts
    .map((item, index) => data.subarray(item.nal, index + 1 < starts.length ? starts[index + 1].at : data.length))
    .filter((nal) => nal.length);
}

function avccFromAnnexB(data) {
  const nals = splitNals(data);
  const sps = nals.find((nal) => (nal[0] & 0x1f) === 7);
  const pps = nals.find((nal) => (nal[0] & 0x1f) === 8);
  if (!sps || !pps) return null;
  const description = new Uint8Array(11 + sps.length + pps.length);
  description[0] = 1;
  description[1] = sps[1];
  description[2] = sps[2];
  description[3] = sps[3];
  description[4] = 0xff;
  description[5] = 0xe1;
  description[6] = sps.length >> 8;
  description[7] = sps.length & 0xff;
  description.set(sps, 8);
  let offset = 8 + sps.length;
  description[offset++] = 1;
  description[offset++] = pps.length >> 8;
  description[offset++] = pps.length & 0xff;
  description.set(pps, offset);
  const codec = "avc1." + hex(sps[1]) + hex(sps[2]) + hex(sps[3]);
  return { codec, description };
}

function codecFromAvcC(data) {
  if (data.length < 4) return "";
  return "avc1." + hex(data[1]) + hex(data[2]) + hex(data[3]);
}

function hex(value) {
  return value.toString(16).padStart(2, "0").toUpperCase();
}

function toSample(data, key) {
  if (!isAnnexB(data)) return data;
  const nals = splitNals(data).filter((nal) => {
    const type = nal[0] & 0x1f;
    if (!key && (type === 7 || type === 8)) return false;
    return type !== 6 && type !== 9;
  });
  let size = 0;
  nals.forEach((nal) => {
    size += 4 + nal.length;
  });
  const out = new Uint8Array(size);
  let offset = 0;
  nals.forEach((nal) => {
    out[offset++] = (nal.length >>> 24) & 0xff;
    out[offset++] = (nal.length >>> 16) & 0xff;
    out[offset++] = (nal.length >>> 8) & 0xff;
    out[offset++] = nal.length & 0xff;
    out.set(nal, offset);
    offset += nal.length;
  });
  return out;
}

async function boot() {
  const saved = token();
  if (saved) {
    try {
      const data = await api("/api/devices");
      lanHost = data.host || "";
      showAddress(data.host);
      const session = await api("/api/session");
      enterSession(session);
      return;
    } catch (error) {
      sessionStorage.removeItem(TOKEN_KEY);
    }
  }
  showList();
  loadDevices();
}

boot();
