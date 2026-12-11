# 踩坑

## 2026-12-11 网页点屏幕没反应

- `adb connect` 通了只表示调试通道可用。网页上的点击走 scrcpy 控制通道。
- 点击必须是鼠标事件：指针编号 `-1`，按下和拖动带左键（`buttons = 1`），抬起时 `actionButton = 1` 且 `buttons = 0`。指针编号 `0` 且按键状态为 `0` 时，小米会丢掉这次点击，画面仍然正常。
- 改 `protocol.py` 后要重启服务，同事重新点「开始使用」。若底部「主页」有效而点画面仍无效，在手机开发者选项打开「USB 调试（安全设置）」。

## 2026-12-11 内网地址没有视频解码器

- `http://局域网IP:8756` 不是安全上下文。Chrome / Edge 里 `VideoDecoder` 是 `undefined`，页面会黑，并误提示「请用 Chrome 或 Edge」。
- 这条地址改走 `web/h264-worker.js` 里的 tinyh264。它只吃 Baseline、无 B 帧。`session.py` 的 `video_codec_options` 必须带 `profile:int=1,level:int=4096`。
- `http://127.0.0.1:8756` 仍走 WebCodecs。验收软解时要打开局域网 IP，不要打开回环地址。

## 2026-12-11 同事打不开页面

- 只写 `http://电脑IP` 会去连 80 端口，这台服务不听 80，浏览器是 connection refused。地址必须带 `:8756`。
- 服务监听 `0.0.0.0`。Mac 防火墙关掉时，同网段和经过默认网关的相邻网段都能访问，代码里没有 IP 白名单。

## 2026-12-11 第一次占用握手失败

- `adb forward` 在手机上的 scrcpy 还没 listen 时就会接受连接，套接字马上 EOF，日志是 `0 bytes read on a total of 1 expected bytes`。
- `_open_sockets` 要重试，直到读到 dummy byte、64 字节设备名和 4 字节 codec。

## 2026-12-11 MIUI 设置权限

- 这台 MI 9 上 `stay_awake` 和 `show_touches` 会抛 `SecurityException`（没有 WRITE_SECURE_SETTINGS / WRITE_SETTINGS）。画面和控制仍然可用。`stay_awake` 保持 `false`。
- 改了 `session.py` 或 `server.py` 的路由之后要重启 `python3 serve.py`。页面文件是每次从磁盘读的，进程里的选项和路由不会自己变。

## 2026-12-11 Windows 与 Mac 同一份代码

- macOS 用 `caffeinate` 防休眠。Windows 没有这个命令，服务改调 `SetThreadExecutionState`。调用失败时只打日志，页面服务继续听端口。
- Windows 上不要执行 `ipconfig getifaddr en0`。那是 macOS 的用法。内网地址用 UDP 探测本机出口。
- 部署步骤在 `docs/windows.md`。入口是仓库根目录的 `start.bat`。

## 2026-12-11 缓存目录

- 不要把 `__pycache__/`、`.pycache/` 提交到 git。把 `PYTHONPYCACHEPREFIX` 指到项目目录时，解释器会把标准库的缓存也写进来。
