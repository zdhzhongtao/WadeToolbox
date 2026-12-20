# Vault Janitor（Obsidian 笔记库管家）

面向 `C:\1A.Work\Tools.Document\PersonalNote` 的纯 Python 3.13 标准库命令行工具：提供只读全库体检、离线 HTML/JSON 报告、可回滚安全修复与收件箱归档入库（`intake`）。

- **零第三方依赖**：仅使用 Python 3.13 标准库，不联网。
- **入口**：`vault-janitor.cmd`（等价于 `python -X utf8 -m vaultjanitor %*`）及 `pyproject.toml`。

## 一、三条硬边界（代码级强制校验）

1. **`.obsidian` 严格只读**：遍历时强制排除 `.obsidian`；任何写入前经 `safety.ensure_rel_in_vault_writable()` / `ensure_in_vault_writable()` 校验解析后路径严格位于库根内且不包含 `.obsidian`（大小写不敏感），越界直接抛 `SafetyError` 终止。
2. **默认排除 `_backup`**：避免整库备份导致重复/孤儿统计失真，可用 `--include-backup` 或修改 `config.toml` 放开；`_wiz`、`_work`、`_youdao` 默认全部纳入。
3. **绝不提供永久删除**：空笔记归档（F-01）只移动至 `%LOCALAPPDATA%\VaultJanitor\quarantine\<时间戳>\` 并写入含原始相对路径与 SHA-256 的 `manifest.json`；`intake --move-to-trash` 仅在显式指定时调用 Windows 回收站。

## 二、目录与运行时落点

### 工程结构

```text
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\VaultJanitor\
├─ vault-janitor.cmd                 Windows 启动入口
├─ pyproject.toml                    零依赖包元数据
├─ src\vaultjanitor\
│  ├─ __main__.py / cli.py           命令行入口
│  ├─ config.py                      config.toml 读取与默认值
│  ├─ models.py                      核心数据结构
│  ├─ utils.py                       哈希、原子写、Obsidian URI
│  ├─ cache.py                       SQLite 索引、解析与哈希缓存
│  ├─ walker.py                      os.scandir 遍历与排除规则
│  ├─ mdparse.py                     Markdown / 保守 YAML / 剪藏 HTML 解析
│  ├─ resolver.py                    Obsidian 链接解析与歧义检测
│  ├─ scanner.py                     扫描编排与增量缓存
│  ├─ rules\                         R-01 ~ R-11 检查规则
│  ├─ report.py                      单文件离线 HTML + findings.json
│  ├─ fix\                           F-01 ~ F-06 修复计划生成器（只产计划）
│  ├─ safety.py                      硬边界校验、备份 zip、隔离、原子写、回滚
│  └─ intake.py                      F-07 收件箱归档入库与附件随迁
├─ tests\test_vaultjanitor.py        合成小库单元测试套件
└─ README.md
```

### 运行时文件（不写进笔记库）

| 路径 | 用途 |
| --- | --- |
| `%APPDATA%\VaultJanitor\config.toml` | 库路径、排除目录、白名单、标签别名映射、规则开关 |
| `%LOCALAPPDATA%\VaultJanitor\cache.db` | 文件索引、笔记/HTML 解析缓存与同体积候选 SHA-256 |
| `%LOCALAPPDATA%\VaultJanitor\reports\<时间戳>\` | `index.html`（单文件离线报告）与 `findings.json` |
| `%LOCALAPPDATA%\VaultJanitor\plans\<时间戳>.json` | `fix` 生成的待确认修复计划 |
| `%LOCALAPPDATA%\VaultJanitor\backups\<时间戳>\` | `backup.zip` 与 `manifest.json` |
| `%LOCALAPPDATA%\VaultJanitor\quarantine\<时间戳>\` | 隔离文件与 `manifest.json`（含 SHA-256） |
| `%LOCALAPPDATA%\VaultJanitor\logs\` | `operations.jsonl` 操作日志与 `intake-*.json` 入库清单 |

## 三、四步权责分离与常用命令

> `scan`、`report`、`fix` 严格只读，绝不修改笔记库；只有 `apply`（需传入计划文件）和 `intake --apply`（复制入库）才会写库。

```powershell
# 1) 可选：初始化默认配置文件
.\vault-janitor.cmd init-config

# 2) 只读全库扫描（写入 cache.db）
.\vault-janitor.cmd scan

# 3) 只读扫描并生成离线 HTML + JSON 报告（可选 --open 自动在浏览器打开）
.\vault-janitor.cmd report --open

# 基于已有 findings.json 重新渲染 HTML（不重扫）
.\vault-janitor.cmd report --from-json "C:\Users\...\findings.json"

# 4) 生成修复计划（只产计划不写库；默认动作 F-01,F-02,F-04）
.\vault-janitor.cmd fix
.\vault-janitor.cmd fix --actions F-01,F-02,F-03,F-04,F-05

# 5) 预检计划（dry-run，不写库）
.\vault-janitor.cmd apply "<plan.json>" --dry-run

# 6) 执行修复（单次 >200 文件需 --confirm-large；隔离/移动 >50 文件需 --confirm-moves）
.\vault-janitor.cmd apply "<plan.json>"

# 7) 查看备份与逐字节回滚（默认拒绝覆盖 apply 后被人工修改的文件，需 --force）
.\vault-janitor.cmd backups
.\vault-janitor.cmd restore "<backup_id 或隔离目录路径>"

# 8) 收件箱归档入库（默认仅预览，不写库、不删原件）
.\vault-janitor.cmd intake "C:\path\to\inbox"
.\vault-janitor.cmd intake "C:\path\to\inbox" --project fcp-pp --apply
```

### 收件箱 `intake` 口径与注意点

- **收件范围**：默认仅扫描收件箱**顶层**的 `.md` / `.markdown` / `Note.*.txt`；加 `--recursive` 递归扫描子目录（跳过隐藏项、`.obsidian`、`.git`、`__pycache__` 与符号链接）。
- **截图/图片**：默认只随迁被 Markdown 引用的本地图片/附件并改写正文相对引用；加 `--include-images` 可将未被引用的图片（`.png/.jpg/.jpeg/.gif/.webp/.bmp/.svg/.tif/.tiff`）作为独立图片笔记入库（笔记内容为 `![文件名](文件名)`）；已被其他笔记引用并随迁的图片不会重复生成图片笔记。引用了但未随迁的 Markdown 文档会在 warnings 中提示确认。
- **编码**：源笔记按 `utf-16`（BOM 为 `FF FE` / `FE FF` 的 UTF-16 LE/BE，写回时统一转为 UTF-8）→ `utf-8-sig` → `utf-8` → `gb18030` 探测，写入库内统一为 UTF-8（GBK / UTF-16 源 `.txt` 转 UTF-8 落库属预期行为）。
- **哈希口径**：预览模式（默认，`--dry-run`）不计算 `src_sha256`（置 `null`，大文件预览不必全量读）；`--apply` 真正复制前才补算并记入清单。
- **`--move-to-trash`**：仅在整批**全部复制/写入成功后**才把原件移入回收站（单次 PowerShell 进程批量处理，优先 `pwsh`，回退 `powershell`）；任一项失败则保留原件，不会半途删文件。
- **符号链接**：遍历时一律不跟随，跳过项单独计入 `stats.symlinks_skipped_count`（前 50 项见 `stats.symlinks_skipped`），CLI 扫描摘要与 HTML 报告页脚均有提示；`exclude_dirs` 的多段路径规则也匹配子路径。
- **异常边界**：计划 JSON 损坏/缺字段、`PermissionError` 等 `OSError`、坏 zip 统一中文提示并退出码 2；`fix --actions` 传入未知动作直接报错退出码 2；`init-config --json` 支持机器可读输出。
- **并行/占用**：原子写 `os.replace` 对 Windows 短暂占用重试 3×50ms；缓存扫描快照改为临时表 upsert + 删除存量键（单次提交）。

## 四、检查规则与修复动作

| 规则 | 内容 |
| --- | --- |
| R-01 | 断链、失效嵌入、同名歧义与库外路径 |
| R-02 | 同名冲突（笔记去扩展名、附件按完整文件名分组） |
| R-03 | 孤儿附件（结合剪藏 HTML 相对资源引用降低误报，按目录/体积汇总） |
| R-04 | 孤儿笔记（既无入链也无出链，支持白名单） |
| R-05 | 重复附件（同体积 + SHA-256）、完全副本笔记、跨源相似标题/正文聚类 |
| R-06 | 空笔记与残篇（0 字节、仅 frontmatter/空白、仅单个标题） |
| R-07 | frontmatter 规范（BOM、缺失/未闭合分隔符、重复键、日期格式、tags 字符串、复杂 YAML 标待人工） |
| R-08 | 标签规范（大小写/连字符/下划线/空格混用、单次长尾标签） |
| R-09 | 路径与命名（Windows 非法字符/保留名、末尾点或空格、超长路径、URL 编码残留） |
| R-10 | 链接写法（反斜杠、绝对路径、`file:///`、URL 编码残留、未编码空格、库外相对路径） |
| R-11 | 大文件与闲置附件排行（标注是否孤儿） |

首版默认开放修复：`F-01`（空笔记隔离，默认不含仅标题残篇）、`F-02`（唯一可判定链接写法修复）、`F-04`（简单 frontmatter 规范化与去 BOM）。`F-03` 仅在显式启用且去扩展名唯一匹配笔记时生成计划；`F-05` 仅在 `[fix.tag_aliases]` 显式配置时执行；`F-06`（重复附件隔离）为可选修复动作（默认不在 `--actions` 中），需用 `fix --actions F-06 --keep-dup <保留项相对路径>`（可重复指定，每组保留一份）启用：未指定保留项、组内指定多个保留项、哈希不一致或保留项不存在时该组转为 `manual`；其余重复副本生成 `quarantine` 隔离动作，并自动生成 `rewrite_file` 重写所有指向被隔离副本的 Markdown 相对路径/Wiki 嵌入引用到保留项，隔离前同样走备份与预检。`ALL_SUPPORTED_ACTIONS` 现已包含 `F-06`，`--actions F-06` 不再报未知动作。

## 五、测试

全部写入测试只在临时合成小库执行：

```powershell
python -m unittest discover -s tests -v
```

当前 47 项测试通过（`skipped=1`，非 Windows 回收站用例跳过）。

## 六、真实库只读实测基准（2026-12-19）

针对 `C:\1A.Work\Tools.Document\PersonalNote`（2,445 篇 md、40,640 个附件、832 个剪藏 HTML、4.42 GB，默认排除 `.obsidian` 与 `_backup`）：

- **首次冷扫描 + 报告**：`32.549s`（遍历 `1.594s` / 解析 `20.327s` / HTML `1.594s` / 两阶段哈希 `5.375s` / 缓存 `1.12s` / 链接 `1.331s` / 规则 `1.208s`），优于 `< 60s` 目标。
- **二次命中缓存扫描**：`6.299s`（笔记命中 `2445/2445`、HTML 命中 `832/832`、哈希命中 `15690`），优于 `< 15s` 目标。
- **真实库零写入核验**：`PersonalNote` 在执行前后 `Modified/Added after 22:00: 0`。
- **最新报告目录**：`C:\Users\zdhzh\AppData\Local\VaultJanitor\reports\20261219-222706-170\`

