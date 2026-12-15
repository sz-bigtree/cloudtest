# 在 Mac 上安装并启动

手机 USB 插在这台 Mac 上，由它运行服务。只打开网页看画面的人不用安装。

仓库是私有的：https://github.com/sz-bigtree/cloudtest

仓库主人需要先把这台 Mac 的使用者加为协作者，对方才能克隆。

## 1. 安装

1. 打开「终端」。
2. 没有 `git` 时执行 `xcode-select --install`，按提示装完命令行工具。
3. 执行 `python3 --version`。需要 Python 3.9 或更新版本。没有 `python3` 时，先安装 Homebrew（https://brew.sh），再执行 `brew install python`。项目没有 pip 依赖。
4. 执行 `brew install android-platform-tools`，保证新开的终端里 `adb version` 有输出。已经装了 Android Studio 时，也可以把 `~/Library/Android/sdk/platform-tools` 加进 PATH，或设置环境变量 `ADB` 为其中 `adb` 的完整路径。

## 2. 拿到代码

```bash
git clone https://github.com/sz-bigtree/cloudtest.git
cd cloudtest
```

已经克隆过就在该目录执行 `git pull`。

## 3. 接上手机

1. 手机打开开发者选项和 USB 调试。
2. USB 线插到这台 Mac。
3. 手机上点允许这台电脑调试。
4. 终端执行 `adb devices`。状态应是 `device`。若是 `unauthorized`，看手机弹窗并点允许，再执行一次。

## 4. 启动

在仓库目录执行：

```bash
python3 serve.py --port 8756
```

终端会打印同事要打开的地址，形如 `http://这台Mac的IP:8756`。地址必须带 `:8756`。这个窗口要保持开着。

换一台手机时不用重启服务。拔掉旧手机、插上新手机，在网页上先点「释放手机」，再对新手机点「开始使用」。

## 5. 防火墙

第一次有人从别的电脑打开页面时，macOS 若询问是否允许 Python 接受传入连接，选择允许。网页端口是 **8756**，远程 adb 从 **27183** 起按会话分配。

## 6. 验收

1. 在这台 Mac 的浏览器打开终端打印的局域网地址（带 `:8756`），点「开始使用」。
2. 页面上能看到手机画面，能点按。
3. 页面上的 `adb connect` 命令可以复制。同事的 Android Studio 执行它之后，设备列表出现这台手机。
4. 用完点「释放手机」。

MIUI 上日志里的 `show_touches` / `WRITE_SETTINGS` 权限错误可以忽略，画面和控制仍然可用。若底部「主页」有效而点画面没反应，在手机开发者选项打开「USB 调试（安全设置）」。

`http://127.0.0.1:8756` 走浏览器自带解码。同事用的局域网 `http://IP:8756` 走页面里的软解。两种地址都要能出画面。

每台插着手机的 Mac 各自运行一份服务。一台电脑上的服务不用关掉。

纯血鸿蒙需要本机有 DevEco Studio 的 `hdc`。手机里已经有可用投屏组件时，不必再装 DevEco Testing。还没有时，页面会提示先安装 DevEco Testing。`adb devices` 能看到的手机仍按安卓使用。鸿蒙占用后，页面上的命令是 `hdc -s 电脑IP:端口 list targets`。

## 7. 停止

在运行服务的终端里按 `Ctrl+C`。出现「已停止」后，占用的手机会放开，网页端口 8756 不再监听。

找不到那个窗口时：

```bash
lsof -nP -iTCP:8756 -sTCP:LISTEN
kill -INT 这里换成上一行的 PID
```

再执行一次 `lsof -nP -iTCP:8756 -sTCP:LISTEN`。没有输出就说明服务已经停了。
