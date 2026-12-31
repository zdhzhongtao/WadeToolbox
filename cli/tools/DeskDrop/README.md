# DeskDrop · 局域网扫码双向无损快传

纯 Python 3.13 标准库零第三方依赖 CLI 工具：电脑终端或 `WadeCliHub` 一键生成二维码，手机免装 App 扫码即可在纯离线浏览器页面里双向无损收发原图、大视频、目录 `.zip`、Android `.apk` 安装包与短文本。

## 核心能力

- **物理局域网网卡优选**：自动过滤回环（`127.*`）、APIPA（`169.254.*`）、CGNAT 与虚拟网卡（WSL / Hyper-V / Docker / vEthernet / VPN 等），默认端口 `8790` 起自动顺延。
- **内置纯 Python QR Code 编码器**：Byte 模式 + Reed-Solomon 纠错（支持 Version 1–10，EC L/M），同时输出终端 Unicode 半块码与 `WadeCliHub` 大号矢量 SVG 码。
- **双向流式三通道（64 KB chunk，内存恒定）**：
  - **PC → 手机下载**：支持单文件、多文件、目录实时流式打包 `.zip`（不生成临时大文件）、HTTP `Range` 续传与 SHA-256 校验。
  - **Android `.apk` 直装热更**：自动下发 `application/vnd.android.package-archive` MIME 与醒目直装卡片；配合 `--watch` 监听重建后，手机刷新即可拉取新版。
  - **手机 → PC 上传**：原始二进制流式上传（`X-Filename`）+ 表单兜底，先写 `.deskdrop-tmp-<uuid>` 再原子重命名落盘到 `%USERPROFILE%\Downloads\DeskDrop\<YYYY-MM-DD>\`，重名自动追加序号不覆盖。
  - **双向剪贴板**：纯内存会话级互发与一键复制，退出即彻底销毁，不落明文盘。

## 快速使用

```powershell
# 1. 分享单个文件（含双向收文件与剪贴板）
cli\tools\DeskDrop\deskdrop.cmd send C:\path\to\app-debug.apk

# 2. Android APK 热更直装：电脑重新打包后手机刷新即拉新版
cli\tools\DeskDrop\deskdrop.cmd send .\dist\app-debug.apk --watch

# 3. 发送目录（流式打包 ZIP）并仅发送、完成即退出
cli\tools\DeskDrop\deskdrop.cmd send .\delivery-folder --send-only --once

# 4. 仅接收模式（不暴露任何本地文件）
cli\tools\DeskDrop\deskdrop.cmd recv --recv-dir D:\Drop

# 5. 查看物理网卡 / 会话状态 / 停止后台会话
cli\tools\DeskDrop\deskdrop.cmd interfaces
cli\tools\DeskDrop\deskdrop.cmd status --json
cli\tools\DeskDrop\deskdrop.cmd stop
cli\tools\DeskDrop\deskdrop.cmd init
```

常用参数：`--bind <ip>`、`--port <port>`、`--recv-dir <dir>`、`--pin-len <4|6>`、`--max-file-gb <N>`、`--idle-timeout <min>`（默认 `30`，`0` 不超时）、`--once`、`--send-only`、`--watch`、`--background`、`--json`。

## 安全设计要点

1. 一次性扫码 token 换取 `HttpOnly; SameSite=Strict` 会话 Cookie 并立即 `302` 重定向抹除 URL token；手动访问需输入 4/6 位随机 PIN（同 IP 连续输错 5 次锁定 60 秒）。
2. 所有写/上传/剪贴板接口强制校验 `Host`、`Origin` 与 `Sec-Fetch-Site`。
3. 共享文件全部映射为随机不透明 `file_id`，零本地绝对路径暴露。
4. 上传文件名严格清洗（剔除 `/`、`\`、`..`、控制字符、转义 Windows 保留名 `CON`/`PRN`/`AUX`/`NUL`/`COM1-9`/`LPT1-9`），执行 `resolve().is_relative_to(recv_dir)` 硬断言。
5. 严禁自动修改系统防火墙。审计日志落 `%LOCALAPPDATA%\DeskDrop\logs\session.log`，绝不记录剪贴板正文、PIN 或 token。

## Windows 防火墙排查提示

若手机扫码后无法打开页面：
1. 确认手机与电脑连接同一 Wi-Fi / 局域网（未开启访客 AP 隔离或公司 VPN 全局劫持）；
2. 在 Windows 安全中心 → 防火墙 → 允许应用通过防火墙 中，确认当前 `python.exe` 在「专用网络」已放行入站；
3. 或临时用 `--bind <ip>` 切换到正确的物理局域网网卡 IP。

## 数据目录

- 配置：`%APPDATA%\DeskDrop\config.toml`
- 审计日志：`%LOCALAPPDATA%\DeskDrop\logs\session.log`
- 会话锁（仅含回环控制端口与密钥，不含 PIN/token）：`%LOCALAPPDATA%\DeskDrop\session.lock`
- 默认接收目录：`%USERPROFILE%\Downloads\DeskDrop\<YYYY-MM-DD>\`

## 测试

```powershell
python -m unittest discover -s cli/tools/DeskDrop/tests -v
```
