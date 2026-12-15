# 在 Windows 上部署

给另一台 Windows 上的 Cursor 用。手机 USB 插在这台 Windows 上，由它运行服务。同事只打开浏览器。

仓库是私有的：https://github.com/sz-bigtree/cloudtest

先读根目录 `AGENTS.md`。部署按下面的顺序做，做完在局域网地址上看到手机画面再停。

## 1. 安装

1. 安装 Git，并登录能拉取 `sz-bigtree/cloudtest` 的 GitHub 账号。
2. 安装 Python 3.9 或更新版本。安装程序里勾选 **Add python.exe to PATH**。项目没有 pip 依赖。
3. 安装 Android platform-tools，保证新开的终端里 `adb version` 有输出。Android Studio 自带的一般在 `%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe`。也可以把该目录加进 PATH，或设置环境变量 `ADB` 为 `adb.exe` 的完整路径。

## 2. 拿到代码

```bat
git clone https://github.com/sz-bigtree/cloudtest.git
cd cloudtest
```

已经克隆过就 `git pull`。

## 3. 接上手机

1. 手机打开开发者选项和 USB 调试。
2. USB 线插到这台 Windows。
3. 手机上点允许这台电脑调试。
4. 终端执行 `adb devices`。状态应是 `device`。若是 `unauthorized`，看手机弹窗并点允许，再执行一次。

## 4. 启动

在仓库根目录双击 `start.bat`，或在终端执行：

```bat
py -3 serve.py --port 8756
```

没有 `py` 启动器时用 `python serve.py --port 8756`。

终端会打印同事要打开的地址，形如 `http://这台电脑的IP:8756`。地址必须带 `:8756`。

## 5. 防火墙

第一次启动时，Windows 若询问是否允许 Python 接受传入连接，选择允许。需要放行的是当前这个 Python 程序：网页端口 **8756**，远程 adb 从 **27183** 起按会话分配。

没有弹窗、同事又打不开时，先问使用这台电脑的人，得到同意后再用管理员终端为该 `python.exe` 添加入站允许规则。不要改别的防火墙规则。

## 6. 验收

1. 在这台 Windows 的浏览器打开终端打印的局域网地址（带 `:8756`），点「开始使用」。
2. 页面上能看到手机画面，能点按。
3. 页面上的 `adb connect` 命令可以复制。同事的 Android Studio 执行它之后，设备列表出现这台手机。纯血鸿蒙需要本机有 DevEco Studio 的 `hdc`，页面上的命令是 `hdc -s 电脑IP:端口 list targets`。手机里已经有可用投屏组件时，不必再装 DevEco Testing。还没有时，页面会提示先安装 DevEco Testing。
4. 用完点「释放手机」。`adb devices` 里这台手机回到 USB 序列号，远程端口关闭。

MIUI 上日志里的 `show_touches` / `WRITE_SETTINGS` 权限错误可以忽略，画面和控制仍然可用。

`http://127.0.0.1:8756` 走浏览器自带解码。同事用的局域网 `http://IP:8756` 走页面里的软解。两种地址都要能出画面。

## 7. 停止

在运行 `start.bat` 或 `python` 的窗口里按 `Ctrl+C`。出现「已停止」后，占用的手机会放开。`start.bat` 接着会停在「请按任意键继续」，按一下键关闭窗口。

找不到那个窗口时，在终端执行：

```bat
netstat -ano | findstr :8756
taskkill /PID 这里换成上一行最后一列的数字
```

先不要加 `/F`，这样服务能放开手机。进程还在时，再执行 `taskkill /F /PID 数字`。
