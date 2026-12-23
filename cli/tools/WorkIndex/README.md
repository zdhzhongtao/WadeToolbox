# WorkIndex（`wi`）

零第三方依赖的本地全文检索命令行工具，基于 Python 3.13 标准库与 SQLite FTS5，将 `C:\1A.Work` 中的文本资产、脚本、Office 文档（`.docx/.xlsx/.pptx`）、`PersonalNote` 知识库（`_wiz` / `_youdao` / `_work`）以及**通过 SnapView CLI 离线识别的截图/图片文字**统一收进本机索引，支持中英文秒搜、按目录导出 OCR 汇总 Markdown，并直达 `MdViewer` / `Obsidian` / `SnapView`。

## 安全与目录红线

- **工作目录零污染**：对 `C:\1A.Work` 全程严格只读，绝不在被索引目录写入任何文件。
- **配置路径**：`%APPDATA%\WorkIndex\config.toml`（默认 `C:\Users\zdhzh\AppData\Roaming\WorkIndex\config.toml`）
- **索引与运行数据**：`%LOCALAPPDATA%\WorkIndex\`（含 `index.db`、`index.db-wal` / `index.db-shm`、`last.json`、`logs\index.log`）
- **隐私提示**：`index.db` 包含工作文档的可检索分词，**仅保存在本机用户目录，切勿复制到网盘、邮件或共享目录**。删库后随时运行 `wi index --full` 即可重建。

> 可通过环境变量 `WORKINDEX_CONFIG_DIR` 与 `WORKINDEX_DATA_DIR` 覆盖配置/数据目录（用于隔离测试）。

## 工程结构

```text
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex\
├─ wi.cmd                        Windows 入口（自动注入 src 到 PYTHONPATH）
├─ pyproject.toml                包元数据（零第三方依赖）
├─ src\workindex\
│  ├─ __init__.py / __main__.py  包入口
│  ├─ cli.py                     参数解析与子命令分发
│  ├─ config.py                  config.toml 读写与默认规则
│  ├─ scanner.py                 只读多线程扫描、排除/忽略、大小上限、二进制探测
│  ├─ extract.py                 编码探测、Markdown frontmatter 解析、HTML 去标签、OOXML（docx/xlsx/pptx）抽取与行缓存
│  ├─ tokenizer.py               CJK 二元切分（单字单独处理）、驼峰/下划线子词拆分与 FTS5 查询构造
│  ├─ index.py                   SQLite FTS5 表结构、分批事务、增量同步、统计与失败查询
│  ├─ search.py                  AND/短语查询、bm25、过滤排序、过期检测、多词跨行片段与片段行缓存
│  ├─ ask.py                     `wi ask` 本地混合语义检索（关键词提取 + AND/OR 回退 + 覆盖率重排 + 可选插件）
│  ├─ schedule.py                `wi schedule` Windows 每日计划任务注册/卸载/状态（schtasks）
│  ├─ format.py                  终端高亮输出与 JSON 输出
│  └─ opener.py                  MdViewer / SnapView / Obsidian URI / 系统默认程序打开
│  └─ ocr.py                     SnapView CLI 离线 OCR（版本探测防弹窗、分批管道、缓存与 Markdown 汇总导出）
├─ tests\                        单元测试（分词、扫描/解码、索引/检索、打开/CLI、Office/ask/schedule 扩展）
└─ README.md
```

## 快速开始

```powershell
# 1. 生成默认配置与运行目录
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex\wi.cmd init

# 2. 首次全量建库
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex\wi.cmd index --full

# 3. 日常增量更新（新增/修改/删除同步）
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex\wi.cmd index

# 4. 查看统计与失败清单
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex\wi.cmd stats
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex\wi.cmd failures --limit 50

# 5. 注册每日定时增量索引（Windows 任务计划，默认 12:00 与 19:00）
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex\wi.cmd schedule install
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex\wi.cmd schedule status
C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex\wi.cmd schedule uninstall
```

如需在任意目录直接输入 `wi`，可将 `C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex` 加入用户 `PATH`，或执行 `pip install -e C:\1A.Work\Tool.Code\WadeToolbox\cli\tools\WorkIndex`。

## 常用查询示例

```powershell
# 两字 / 三字中文检索（默认多词 AND，自动 CJK 二元切分）
wi search 超时
wi search 关账平台 超时重试

# 精确连续短语匹配（PowerShell 下用单引号包裹双引号）
wi search '"超时重试"'

# 代码标识符 / 英文检索（大小写不敏感）
wi search Pro_IndependentDemand
wi search Dataverse --ext cs,md

# 一键聚焦个人知识库（PersonalNote + 各项目根目录 Note.*.txt）
wi search 超时 --vault
wi search 路由器 --vault --source wiz
wi search 超时 --vault --source youdao
wi search XSLT --vault --source desktop

# 多维组合过滤与排序
wi search 超时 --project Carlsberg --ext ps1,sql --path .scratch
wi search 关账 --after 2026-11-01 --before 2026-12-31 --sort recent --limit 10

# 机器可读 JSON 输出 / 关闭高亮颜色
wi search 超时 --vault --json
wi search 超时 --no-color

# 打开上次搜索结果中的第 N 条
wi open 1               # 文档用 MdViewer，图片自动用 SnapView（缺失时回退系统默认）
wi open 1 --reveal      # 在资源管理器中定位文件所在目录
wi open 1 --obsidian    # PersonalNote 库内笔记直达 obsidian://open?vault=PersonalNote&file=...
wi open 1 --default     # 使用系统默认程序打开

# 图片 OCR（需安装 SnapView >= 0.0.10 及 Windows OCR 语言包）
wi index --no-ocr                       # 本次跳过图片 OCR（保留已有 OCR 索引）
wi index --retry-no-text                # 重试此前无文字（no_text）的图片
wi index --ocr-all                      # 扫描根目录下全部位图（忽略 include_prefixes）
wi search 报错 --source ocr             # 仅检索图片 OCR 文字
wi ocr status                           # 查看 SnapView OCR 引擎版本、语言包与缓存统计
wi ocr show 1                           # 查看第 1 条图片的完整识别文本与行框坐标
wi ocr export --vault                   # 将已缓存 OCR 按目录汇总导出为 Markdown 文档（零重复 OCR）
wi ocr cache --clear                    # 清空 OCR 缓存（不影响文本索引与源图片）

# 本地混合语义检索：自然语言问题 -> 关键词提取 -> AND 优先、不足时 OR 放宽 -> 覆盖率重排
wi ask 关账平台超时怎么排查
wi ask "How does BuildQuery work?" --vault --limit 10
wi ask 锁竞争怎么处理 --json

# 计划任务（PowerShell 下查看预览与实际命令）
wi schedule install --dry-run
wi schedule install --times 12:00,19:00 --json
wi schedule status
wi schedule uninstall
```

> 过期保护：片段回读原文件生成并校验 `size` 与 `mtime_ns`。若文件在索引后发生变更或被删除，搜索结果会标记 `[过期]` 并跳过可能错位的片段，`wi open` 也会拒绝打开并提示先运行 `wi index`。`wi open` 还会校验结果绝对路径必须位于配置的索引根目录内，越界（例如 `last.json` 被篡改）会直接拒绝打开。

> 片段口径（E-5）：单词查询仍取“命中词最多”的最优单行；多词查询若关键词分布在不同行，片段会以换行拼接主行与至多 2 个补充命中行（按行号升序），`matches` 为拼接片段内的偏移，`hit_lines` 记录片段包含的行号（JSON 同样输出），终端按多行缩进展示。`total_matched` 与 `matches` 完整计数不变。

> 片段行缓存（E-9）：`SnippetLineCache` 按 `abs_path` 缓存已解码/已抽取的 `(行号, 文本)`，命中前重新 `stat` 校验 `size` 与 `mtime_ns`（文件变更即失效），LRU 上限 32 个文件、超大文件（>50,000 行）不缓存；单次 `wi search` 内共享，`wi ask` 的 AND/OR 多轮检索复用同一实例。

> `wi ask` 口径（F-11）：从问题提取中英文关键词（去停用词，最多 8 个），先 AND 检索，命中不足 `--limit` 时放宽为 OR 补足候选，再按关键词覆盖率（60% 权重）、命中关键词数、标题命中与 bm25 重排；支持与 `search` 相同的 `--vault/--source/--project/--ext/--path/--after/--before/--limit/--json/--no-color` 过滤，结果同样写入 `last.json` 供 `wi open` 打开。零第三方依赖为默认路径。

## 默认索引范围与隐私排除规则

可在 `%APPDATA%\WorkIndex\config.toml` 中按需调整：

- **扩展名白名单**：
  - 文档：`.md` `.markdown` `.txt` `.rst`
  - 脚本：`.ps1` `.psm1` `.bat` `.cmd` `.sh` `.py` `.js` `.ts` `.vbs`
  - 源码：`.cs` `.xaml` `.java` `.kt` `.sql` `.css` `.scss` `.vue`
  - 配置/数据：`.json` `.yaml` `.yml` `.toml` `.ini` `.config` `.xml` `.csv` `.tsv` `.csproj`
  - 网页/剪藏：`.html` `.htm`（自动去除 `<script>` / `<style>` / `<noscript>` 并保留原始行号）
  - Office（F-10）：`.docx` `.xlsx` `.pptx`（`[office] enabled = true` 时自动并入白名单，仅用标准库 `zipfile` + `xml.etree.ElementTree` 抽取正文/段落/表格单元格文本，不执行宏、不联网；单个 zip 条目数 ≤ 500、解压总量 ≤ 64 MB、单个部件 ≤ 16 MB，损坏/非 zip 文件记入 `failures` 而不中断索引）。默认大小上限：Office 文件 16 MB，其余 1 MB（`.md/.markdown/.txt` 2 MB）。已有 `config.toml` 无需改动即默认启用；如不希望索引 Office 文档，在 `config.toml` 写 `[office] enabled = false` 即可。
- **默认排除目录**（大小写不敏感）：`node_modules`、`.git`、`bin`、`obj`、`dist`、`.vs`、`.next`、`.venv`、`__pycache__`、`packages`、`.gradle`、`.idea`。**特意保留 `.scratch`**（用于检索一次性排障脚本与记录）。
- **默认严格忽略文件**（在扩展名白名单之前拦截，不进入 `docs`、`docs_fts` 或 `failures`）：`*.min.js`、`*.map`、`*.lock`、`*.pfx`、`*.pem`、`*.key`、`.env*`、`*.dll`、`*.exe`、`*.zip`、`*.7z`、`switch_*_model.*`。
- **大小上限**：默认单文件 1 MB；`.md` / `.markdown` / `.txt` 放宽至 2 MB；超出部分记入 `failures` 表。
- **符号链接**：文件与目录符号链接/Junction 一律不跟随，单独计入 `skipped_symlinks`（统计输出、索引日志与 JSON 摘要均单列，不再混入 `skipped_ignored`）。
- **二进制与编码探测**：非 UTF-16 BOM 且含 NUL 字节的文件直接判为二进制跳过并记入 `failures`；文本解码顺序为 `utf-8-sig → utf-8 → utf-16（仅限带 BOM）→ gb18030`，失败项记入 `failures` 而非中断。
- **Markdown `source` 识别**：优先读取 frontmatter 的 `source:` 字段；若缺省但含 `wiz_*` 字段（如 `PersonalNote\_wiz` 迁移产物），自动识别为 `source = "wiz"`。
- **分词增强（P1）**：ASCII 标识符按下划线与驼峰边界拆分子词（`Pro_IndependentDemand` → `pro` / `independent` / `demand`，`BuildQuery` → `build` / `query`，`HTTPServer` → `http` / `server`；`D365`/`PS1`/`v2` 等字母数字组合保持整体）；索引侧额外写入完整小写整词 token，查询侧只用子词，因此 `query` 能命中 `BuildQuery`、`model` 能命中 `switch_cc_model`，同时完整写法与合并小写写法（`BuildQuery`/`buildquery`）仍可检索。该规则改动后旧索引需运行一次 `wi index --full` 重建以补齐子词 token。
- **可选语义插件（F-11）**：`wi ask` 默认零依赖本地混合检索；安装任意提供顶层模块 `workindex_semantic` 的插件包后自动启用，可选实现 `expand_query(question, keywords) -> list[str]`（扩展召回词，进入 OR 回退）与 `rerank(question, candidates) -> list[float]`（对候选重排，分数需为等长有限数值列表）。插件缺失时静默走本地路径；插件抛错/返回非法时在结果 `warnings` 中文提示并回退本地排序。

## 本机实测基线（2026-12-19）

在 `C:\1A.Work`（扫描 146,624 个文件，入库 41,892 篇，原文 529.97 MB）实测：

- **首次全量 `wi index --full`**：384.54 s（优化多线程扫描器之前采集；包含 `docs_fts` optimize 与 `VACUUM`）
- **索引体积 `index.db`**：562.14 MB（与原文总量约 1.06×）
- **日常增量 `wi index`（多线程扫描优化后）**：5.33 s / 5.42 s（< 10 s 目标）
- **查询耗时**：实测单次 14 ms – 98 ms（远低于 300 ms P95 目标）
- **排除验证**：`node_modules` / `.git` / `bin` / `obj` / `.env*` / `*.key` / `*.pem` / `*.pfx` / `switch_*_model.*` 入库与失败表均为 0；`.scratch` 命中 11,540 个文件。

## 运行健壮性

- `wi init` 写默认配置为原子写（临时文件 + `os.replace`，失败清理临时文件）；`index --full` 先写临时库 `index.db.new-<pid>` 成功后原子切换。
- `failures` 表同步在单个事务内 `DELETE` + `executemany`，不会留下半更新状态。
- CLI 顶层捕获 `sqlite3.Error` / `OSError` 给中文提示（索引库损坏时提示 `wi index --full` 重建）。
- **计划任务（F-09）**：`wi schedule install [--times 12:00,19:00] [--wi-cmd <path>] [--dry-run] [--json]` 通过 `schtasks.exe /Create /SC DAILY /ST HH:MM /F` 为每个时间点注册独立任务 `WorkIndex-Incremental-HHMM`，动作是 `cmd.exe /d /c ""<wi.cmd>" index"`（即每日增量索引 `wi index`，日志见 `logs\index.log`）；`uninstall` 删除前先 `/Query` 检查，任务不存在时报告“原本不存在”而不报错；`status` 逐项显示已注册/未注册。仅支持 Windows，非 Windows 下仅 `--dry-run` 可预览命令；失败时中文报错并保留系统输出。
- **已实现（原 Plan 04 延后项）**：F-09 `wi schedule` 计划任务、F-10 OOXML 文本抽取（docx/xlsx/pptx）、F-11 `wi ask` 本地混合语义检索（可选插件）、P1 驼峰/下划线分词增强、E-5 多词跨行多行片段、E-9 片段行缓存。未实现的可选语法增强（`-词` 排除、括号分组）不在本轮范围。

## 测试

```powershell
python -m unittest discover -s tests -v
```

当前覆盖 53 项单元测试（`skipped=1`，符号链接用例在无权限环境跳过）：分词器（CJK 二元/单字/字母数字保留/驼峰与下划线子词/整词与短语构造/FTS 语法安全）、编码探测、GB18030/UTF-16 边界、HTML 去标签与行号、Markdown frontmatter、`--vault`/`--source`/日期/路径过滤、增量增删改与元数据刷新、过期保护、MdViewer/Obsidian/默认程序打开、JSON 输出与工作目录零污染、符号链接单独统计、opener 越界拒绝、`init-config` 原子写与失败清理、Office 抽取与索引检索/损坏包失败记录/`[office]` 开关、多词跨行多行片段与 `hit_lines`、片段行缓存命中与失效、`wi ask` 关键词提取/AND 与 OR 回退/覆盖率重排/插件扩展与重排/插件失败回退/CLI JSON、`wi schedule` 时间解析/dry-run/注册卸载状态/失败报错/非 Windows 保护/CLI JSON。
