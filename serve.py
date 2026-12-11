#!/usr/bin/env python3
"""把这台电脑 USB 上的 Android 手机分享给内网同事。

运行：python3 serve.py
同事浏览器打开终端里打印的地址。页面上可以看画面、点按，也可以复制 adb connect 命令，
用 Android Studio 直接调试。
"""

from cloudtest.server import main

if __name__ == "__main__":
    main()
