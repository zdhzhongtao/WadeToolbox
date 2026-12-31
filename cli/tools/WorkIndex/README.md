# WorkIndex（`wi`）

Python 3.13 零依赖本地全文检索 CLI（SQLite FTS5 + CJK 二元切分 + 驼峰/下划线拆词），索引 `C:\1A.Work`、`PersonalNote`（`_wiz`/`_youdao`/`_work`）、Office 文档（`.docx/.xlsx/.pptx`）与 SnapView 离线 OCR。

## 边界与数据路径
- **严格只读**：绝不在被索引目录写入文件；不跟随 symlink/Junction（计入 `skipped_symlinks`）。
- **配置**：`%APPDATA%\WorkIndex\config.toml`（可被 `WORKINDEX_CONFIG_DIR` 覆盖）。
- **数据**：`%LOCALAPPDATA%\WorkIndex\{index.db, last.json, logs\index.log}`（可被 `WORKINDEX_DATA_DIR` 覆盖）。`index.db` 含分词，仅存本机，删库可 `wi index --full` 重建。

## 模块（`src/workindex/`）
`cli.py` · `config.py` · `scanner.py` · `extract.py`（OOXML/HTML/frontmatter）· `tokenizer.py` · `index.py` · `search.py`（过期校验/跨行片段/行缓存 LRU 32）· `ask.py`（本地混合检索 + 可选 `workindex_semantic` 插件）· `ocr.py`（SnapView >= 0.0.10）· `schedule.py`（Windows `schtasks`）· `opener.py`（防路径越界）· `format.py`。

## 子命令（入口 `wi.cmd`）
| 命令 | 常用参数 / 说明 |
| --- | --- |
| `wi init` | 原子生成默认配置与数据目录 |
| `wi index [--full] [--no-ocr] [--retry-no-text] [--ocr-all]` | 全量写临时库原子切换 / 日常增量 |
| `wi search <词> [--vault] [--source wiz\|youdao\|desktop\|ocr] [--project P] [--ext e1,e2] [--path S] [--after/--before YYYY-MM-DD] [--sort recent] [--limit N] [--json] [--no-color]` | 默认多词 AND；短语用 `'"词组"'` |
| `wi ask <问题> [同 search 过滤]` | 提关键词 → AND 优先 / OR 回退 → 覆盖率重排 |
| `wi open <序号> [--reveal\|--obsidian\|--default]` | 打开上次结果（校验过期与根目录边界；文档 MdViewer / 图片 SnapView） |
| `wi ocr status\|show <n>\|export --vault\|cache --clear` | 管理 SnapView 离线 OCR 缓存与汇总 Markdown |
| `wi schedule install [--times 12:00,19:00] [--wi-cmd P] [--dry-run] [--json] \| status \| uninstall` | 注册 `WorkIndex-Incremental-HHMM` 计划任务 |
| `wi stats` / `wi failures [--limit N]` | 统计与失败清单 |

## 默认范围与过滤
- **保留 `.scratch`**；默认排除 `node_modules/.git/bin/obj/dist/.vs/.next/.venv/__pycache__/packages/.gradle/.idea`。
- **严格忽略**：`*.min.js/*.map/*.lock/*.pfx/*.pem/*.key/.env*/*.dll/*.exe/*.zip/*.7z/switch_*_model.*`。
- **上限与解码**：常规 1 MB、`.md/.markdown/.txt` 2 MB、Office 16 MB（单包 ≤500 条目、解压 ≤64 MB）；解码顺序 `utf-8-sig → utf-8 → utf-16(BOM) → gb18030`；含 NUL 字节判二进制跳过。

## 测试
```powershell
python -m unittest discover -s cli/tools/WorkIndex/tests -v
```
