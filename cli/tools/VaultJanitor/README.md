# Vault Janitor（Obsidian 笔记库管家）

面向 `PersonalNote` 的 Python 3.13 零依赖 CLI（入口 `vault-janitor.cmd`）：只读体检、离线 HTML/JSON 报告、可回滚修复与收件箱归档入库（`intake`）。

## 三条硬边界
1. **`.obsidian` 严格只读**：遍历排除；任何写入经 `safety.ensure_rel_in_vault_writable()` 强制校验库根内且不含 `.obsidian`。
2. **默认排除 `_backup`**：可用 `--include-backup` 放开；`_wiz`、`_work`、`_youdao` 默认纳入。
3. **零永久删除**：`F-01`/`F-06` 仅隔离至 `quarantine\<时间戳>\`（附 `manifest.json` 与 SHA-256）；`intake --move-to-trash` 仅在整批全部成功后移入 Windows 回收站。

## 运行时路径（不写进笔记库）
| 路径 | 用途 |
| --- | --- |
| `%APPDATA%\VaultJanitor\config.toml` | 库路径、排除目录、白名单、标签别名、规则开关 |
| `%LOCALAPPDATA%\VaultJanitor\cache.db` | 索引、解析缓存与同体积候选 SHA-256 |
| `%LOCALAPPDATA%\VaultJanitor\{reports\, plans\, backups\, quarantine\, logs\}` | 报告、计划、`backup.zip`、隔离区、`operations.jsonl` / `intake-*.json` |

## 常用命令（`scan`/`report`/`fix` 全程只读）
```powershell
vault-janitor.cmd init-config [--json]
vault-janitor.cmd scan
vault-janitor.cmd report [--open] [--from-json <findings.json>]
vault-janitor.cmd fix [--actions F-01,F-02,F-04] [--keep-dup <rel_path>]
vault-janitor.cmd apply <plan.json> [--dry-run] [--confirm-large] [--confirm-moves]
vault-janitor.cmd backups
vault-janitor.cmd restore <backup_id|quarantine_dir> [--force]
vault-janitor.cmd intake <inbox_dir> [--recursive] [--include-images] [--project P] [--apply] [--move-to-trash]
```
- `apply` 单次 >200 文件需 `--confirm-large`、隔离/移动 >50 文件需 `--confirm-moves`；`restore` 默认拒覆盖后续被人工修改的文件。
- `intake` 默认仅预览顶层 `.md/.markdown/Note.*.txt`（`--apply` 时统一转 UTF-8 并计算 `src_sha256`）。
- 符号链接一律不跟随并计入 `stats.symlinks_skipped_count`。

## 规则与修复动作
- **检查（`R-01`~`R-11`）**：断链/歧义、同名冲突、孤儿附件、孤儿笔记、重复文件/相似笔记、空笔记/残篇、frontmatter 规范、标签规范、路径命名、链接写法、大文件/闲置附件。
- **修复**：默认开放 `F-01`（空笔记隔离）、`F-02`（唯一可判定链接修复）、`F-04`（简单 frontmatter 规范/去 BOM）；按需启用 `F-03`（唯一去扩展名匹配）、`F-05`（`[fix.tag_aliases]` 显式别名）、`F-06`（重复附件隔离，须传 `--keep-dup` 并自动改写引用）。

## 测试
```powershell
python -m unittest discover -s cli/tools/VaultJanitor/tests -v
```
