# MdViewer CLI — AI Agent Skill 指南

> 面向终端用户与 AI Agent（Claude Code / Antigravity / Codex 等）：通过 `MdViewer.Cli.exe` 以标准 JSON 协议离线读取书库索引、文档大纲、跨书库待办、批注书签，并执行 Office/HTML/CSV → Markdown 转换与 HTML/DOCX 导出。

## 可执行文件位置

默认安装路径：`%LOCALAPPDATA%\Programs\MdViewer\MdViewer.Cli.exe`

未指定 `--root` 时，自动读取 `%APPDATA%\MdViewer\settings.json` 中的 `FolderRoots`（零配置开箱即用）。

## 退出码约定

- `0`：执行成功且有结果
- `1`：参数非法、文件缺失或执行出错（错误信息写到 `stderr`）
- `2`：查询合法但无命中结果（如 `search` / `tasks` / `notes` 结果为空）

## 常用命令与 JSON Schema

### 1. 书库检索 `search`

```powershell
MdViewer.Cli.exe search "架构 索引" [--root "C:\Vault"] [--tag backend] [--limit 50] --json
```

返回示例：
```json
{
  "query": "架构 索引",
  "tag": "backend",
  "count": 1,
  "results": [
    {
      "path": "C:\\Vault\\arch.md",
      "relativePath": "arch.md",
      "title": "系统架构",
      "score": 450,
      "snippet": "…统一增量索引设计…",
      "tags": ["backend"]
    }
  ]
}
```

### 2. 文档大纲与统计 `outline`

```powershell
MdViewer.Cli.exe outline "C:\Vault\arch.md" --json
```

返回字段：`path`、`frontMatter`（`title` / `tags` / `values`）、`stats`（`words` / `cjkChars` / `latinWords` / `lines` / `minutes`）、`headings`（`level` / `id` / `text`）。

### 3. 跨书库待办 `tasks`

```powershell
MdViewer.Cli.exe tasks [--root "C:\Vault"] [--status open|done|all] --json
```

返回字段：`status`、`count`、`tasks[]`（`path` / `relativePath` / `line` / `taskIndex` / `done` / `text`）。

### 4. 书签与批注 `notes`

```powershell
MdViewer.Cli.exe notes ["C:\Vault\arch.md"] --json
```

返回字段：`file`、`bookmarkCount`、`annotationCount`、`bookmarks[]`、`annotations[]`。

### 5. 万能文档转 Markdown `convert`

支持 `.docx` / `.xlsx` / `.pptx` / `.html` / `.htm` / `.csv` / `.tsv` / `.json` / `.xml`（纯离线内置），以及 `.pdf`（检测到本机 `markitdown` 时自动调用）。

```powershell
MdViewer.Cli.exe convert "C:\Docs\report.docx" --json
MdViewer.Cli.exe convert "C:\Docs\data.xlsx" -o "C:\Docs\data.md" --json
```

### 6. 离线导出 `export`

```powershell
MdViewer.Cli.exe export "C:\Vault\arch.md" --format html -o "C:\Out\arch.html"
MdViewer.Cli.exe export "C:\Vault\arch.md" --format docx -o "C:\Out\arch.docx"
```
