# DeskDrop（局域网扫码双向无损快传）

Python 3.13 零依赖 CLI：生成纯离线 QR Code，手机免装 App 扫码双向流式收发文件、目录 `.zip`、Android `.apk`（含 `--watch` 热更直装）与内存剪贴板。

## 核心特性
- **网卡优选**：过滤回环、`169.254.*`、CGNAT 与 WSL/Hyper-V/Docker/vEthernet/VPN 虚拟网卡；默认端口 `8790` 起顺延。
- **内置纯 Python QR**：Byte + Reed-Solomon（V1–V10，EC L/M），输出终端半块码与 SVG。
- **64 KB 恒定内存流式通道**：PC→手机支持 Range 续传 / 目录实时 ZIP / APK MIME；手机→PC 写 `.deskdrop-tmp-<uuid>` 原子重命名（重名不覆盖）；剪贴板仅驻留内存，退出即销毁。

## 常用命令（入口 `deskdrop.cmd`）
```powershell
cli\tools\DeskDrop\deskdrop.cmd send <file_or_dir> [--watch] [--send-only] [--once]
cli\tools\DeskDrop\deskdrop.cmd recv [--recv-dir <dir>]
cli\tools\DeskDrop\deskdrop.cmd interfaces | status --json | stop | init
```
常用参数：`--bind <ip>`、`--port <port>`、`--recv-dir <dir>`、`--pin-len <4|6>`、`--max-file-gb <N>`、`--idle-timeout <min>`（默认 `30`，`0` 不超时）、`--once`、`--send-only`、`--watch`、`--background`、`--json`。

## 安全与排查
- 一次性扫码 token 换 `HttpOnly; SameSite=Strict` Cookie 后立即 `302` 抹除；手输 4/6 位 PIN 连续错 5 次锁 60s。
- 写/上传/剪贴板校验 `Host`/`Origin`/`Sec-Fetch-Site`；文件全用不透明 `file_id`；上传文件名清洗并转义 Windows 保留名，断言 `resolve().is_relative_to(recv_dir)`。
- 禁自动改防火墙；日志不记剪贴板正文/PIN/token。扫码打不开时确认同 Wi-Fi（无 AP 隔离）且专用网络已放行 `python.exe` 入站，或用 `--bind <ip>` 指定网卡。

## 数据路径
- `%APPDATA%\DeskDrop\config.toml`
- `%LOCALAPPDATA%\DeskDrop\{logs\session.log, session.lock}`
- 默认接收：`%USERPROFILE%\Downloads\DeskDrop\<YYYY-MM-DD>\`

## 测试
```powershell
python -m unittest discover -s cli/tools/DeskDrop/tests -v
```
