# 内网真机

把这台电脑 USB 上的 Android 手机分享给内网同事。浏览器里能看画面、点按，也可以复制 `adb connect`，用 Android Studio 调试。

只打开网页的人不用安装。插着手机、要启动服务的电脑按系统看：

- Mac：[docs/mac.md](docs/mac.md)
- Windows：[docs/windows.md](docs/windows.md)

服务启动后，终端会打印同事要打开的地址，必须带 `:8756`。停止服务也写在上面两份文档的「停止」一节。
