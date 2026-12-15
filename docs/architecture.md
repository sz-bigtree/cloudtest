# 架构

服务跑在 **USB 插着手机的那台电脑** 上。同事只打开浏览器，不用安装。

```
浏览器  --HTTP/WS :8756-->  cloudtest/server.py
                              |
                              +-- session.py 推 scrcpy-server，转发画面和控制
                              +-- 本机 adb forward，再代理成局域网 adb connect
手机 USB <-- adb -- 这台电脑
```

## 进程与文件

| 文件 | 作用 |
|------|------|
| `serve.py` | 入口，`python3 serve.py`。Windows 用根目录 `start.bat` |
| `docs/mac.md` | Mac 上从安装到启动的步骤 |
| `docs/windows.md` | Windows 上从克隆到验收的步骤 |
| `cloudtest/server.py` | `0.0.0.0:8756`。页面、`/api/devices`、占用、释放、`/ws` |
| `cloudtest/session.py` | 一台手机一次占用。scrcpy 4.0、端口、释放时 `adb usb` |
| `cloudtest/protocol.py` | 控制消息打包，视频流拆包 |
| `cloudtest/adb.py` | 找 `adb`，解析 `adb devices` |
| `cloudtest/hdc.py` | 找 `hdc`，解析鸿蒙设备 |
| `cloudtest/harmony.py` | 纯血鸿蒙的 JPEG 投屏、点按、`hdc -s` |
| `web/` | 中文页面。安全上下文用 WebCodecs，否则用 `h264-worker.js` 软解 |
| `vendor/scrcpy-server` | 推到手机的 scrcpy 4.0 服务端，与电脑系统无关 |

## 端口

| 端口 | 谁用 |
|------|------|
| 8756 | 同事浏览器 |
| 27183 起 | 页面上的 `adb connect`，按会话分配 |
| 38183 起、39183 起 | 只在本机，scrcpy 与 adb 桥 |

## 占用规则

谁先点「开始使用」谁占用，不登录、不留名。大约 15 秒没有页面连接就释放。释放后远程 adb 端口关闭，下次占用会换一次命令。

`adb devices` 里能看到的手机走安卓。只有 `hdc list targets` 里多出来的纯血鸿蒙走鸿蒙通道。两条通道互不影响。
