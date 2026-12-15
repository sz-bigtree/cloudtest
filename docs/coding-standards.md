# 编码边界

- Python 3.9 标准库。不要新增 pip 依赖。
- 页面、按钮、报错、终端日志用简体中文。
- 控制消息保持 scrcpy 4.0 的大端布局。改 `protocol.py` 时用 harness 里的打包自测对着长度和滚动刻度。
- 视频帧按原 annex-B 送给软解。WebCodecs 那条路径才把配置转成 avcC。
- 软解只在 `isSecureContext` 为假或没有 `VideoDecoder` 时启用。本机 `http://127.0.0.1` 继续走 WebCodecs。
- scrcpy 视频选项保持 Baseline（`profile:int=1,level:int=4096`），否则软解解不开 High profile。
- 静态文件由 `server.py` 从 `web/` 按请求读取。新的 js/css 放进 `web/` 即可，不要再做一份只含四个路径的白名单。
- 查找 adb 的顺序：环境变量 `ADB`、`PATH`、本机 SDK、`ANDROID_HOME`。Windows 再找 `%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe`。不要在源码里写死某一个人的家目录。
- macOS 用 `caffeinate` 防休眠。Windows 用 `SetThreadExecutionState`，失败只记日志，服务继续。
- 纯血鸿蒙只写在 `cloudtest/harmony.py` 和 `cloudtest/hdc.py`。不要在安卓的 scrcpy 会话里分支鸿蒙协议。
- 回复用户用简体中文，陈述要做的事，不要用「不是 X，而是 Y」这种对照句。
