# Harness 门禁

AI 改完代码先被脚本拦住，而不是等人 review。

## 何时跑

编码结束后必须跑默认档。失败则修，同一问题最多 3 轮。未跑或失败不能说完成。

```bash
./scripts/harness-check.sh
```

退出码 `0` 通过。

## 这些文件在仓库里

`AGENTS.md`、`docs/`（除进度文件）、`scripts/harness-check.sh`、`.cursor/rules/` 随仓库提交，Windows 上的 Cursor 克隆后就能读到。

`docs/.harness-state.md` 只留本机。新建文件要 `git add`（只暂存）。不要 `git add -A`。不要暂存 `__pycache__/`、`.pycache/`。

## 默认档

| 项 | 失败条件 |
|----|----------|
| 文档底座 | 缺 `AGENTS.md`、`README.md`、`docs/mac.md`、`docs/windows.md` 或关键 `docs/*` |
| 程序入口 | 缺 `serve.py`、`cloudtest/*.py`、`web/` 页面、`vendor/scrcpy-server` |
| 语法 | `cloudtest` 与 `serve.py` 无法编译 |
| 协议自测 | 触摸包不是 32 字节、按键包不是 28 字节、滚动一格不是 `08 00`、拆包分不出 session/config/key |
| 密钥 / 本机路径 | `.py` `.js` `.html` `.css` 出现私钥头、`keyPassword`，或 `/Users/` |
| 未暂存业务文件 | 已是 git 仓库时，未 `git add` 的 `.py` `.js` `.html` `.css` |

## 人机卡点（脚本拦不住）

换 scrcpy 版本、改默认端口、Windows 部署、把服务暴露到公网、插着真机看画面。真机画面要在局域网 IP 上验，回环地址看不出软解是否生效。
