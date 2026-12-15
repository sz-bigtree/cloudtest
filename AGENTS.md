# 内网真机 — AI 入口

把这台电脑 USB 上的 Android 手机分享给内网同事：浏览器看画面、点按，并给出 `adb connect`。

**每次任务先读本文件和 `docs/`，不要等用户提醒。**

本套 harness（本文件、`docs/`、`scripts/harness-check.sh`、`.cursor/rules/`）在仓库里。`docs/.harness-state.md` 只留本机，不要提交。

## 先读什么

| 场景 | 必读 |
|------|------|
| 任何任务 | 本文件 |
| 模块 / 落点 | [docs/architecture.md](docs/architecture.md) |
| 编码边界 | [docs/coding-standards.md](docs/coding-standards.md) |
| 已有坑 | [docs/pitfalls.md](docs/pitfalls.md) |
| 验收 | [docs/harness.md](docs/harness.md) |
| 在 Mac 上安装并启动 | [docs/mac.md](docs/mac.md) |
| 在 Windows 上部署 | [docs/windows.md](docs/windows.md) |
| 长任务进度 | [docs/.harness-state.md](docs/.harness-state.md) |

## 固定流程

1. 定位落点（服务在 `cloudtest/`，页面在 `web/`）。
2. 给方案。换投屏协议、改默认端口、开机自启、把服务暴露到公网，先等人确认。
3. 实现。
4. 新建文件立刻 `git add`（只暂存，不 commit；除非用户明确要求提交）。包含 harness 和 `docs/windows.md`。不要 add `docs/.harness-state.md`。
5. 跑 `./scripts/harness-check.sh`。同一问题最多 3 轮。
6. 新坑写入 `docs/pitfalls.md`。

未跑 harness 或失败，不得声称完成。

## 必须等人确认

- 更换 scrcpy 协议版本或 `vendor/scrcpy-server`
- 改默认端口 `8756`、远程 adb 端口段
- 安装包、开机自启
- 把监听从内网改成公网，或加上登录

## 禁止直接改

- 把本机绝对路径、密钥写进 `.py` / `.js` / `.html` / `.css`
- 提交 `__pycache__/`、`.pycache/`、`*.pyc`、`docs/.harness-state.md`

## 改代码落点

| 要做的事 | 落到 |
|----------|------|
| 页面、点按、软解画面 | `web/` |
| HTTP / WebSocket / 占用接口 | `cloudtest/server.py` |
| 占用、scrcpy、远程 adb | `cloudtest/session.py` |
| 控制字节、视频分包 | `cloudtest/protocol.py` |
| 查找 adb | `cloudtest/adb.py` |
| 纯血鸿蒙投屏、`hdc -s` | `cloudtest/harmony.py`、`cloudtest/hdc.py` |

界面和给用户的说明用简体中文。

## 校验

```bash
./scripts/harness-check.sh
```
