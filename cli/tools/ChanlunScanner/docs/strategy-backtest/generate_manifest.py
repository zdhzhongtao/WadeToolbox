#!/usr/bin/env python3
"""生成本次“严格策略引擎 + 归档脚本 + paper schema”导入的清单。

输出：
  - source_manifest.json   机器可读逐项/聚合清单
  - IMPORT_MANIFEST.md     人读清单（导入文件逐项表 + 排除聚合 + 复现说明入口）

设计原则：
  * 只做只读扫描与哈希，不连接数据库、不联网、不修改任何源目录。
  * 导入文件以目标 Git 工作区实际待提交文件为准（git ls-files --others
    以及已修改的跟踪文件），源路径通过“同内容哈希 / 同名同大小”回溯。
  * 排除的海量缓存/数据按 (源根, 顶层目录, 排除原因) 聚合；对 >2MB 或命中
    大数据/产物扩展名的文件单独列出（notable），避免逐条罗列上万缓存文件。

用法：
  python3 generate_manifest.py
环境变量：
  MANIFEST_OUT_DIR   输出目录（默认脚本所在目录）
  源根可用 MANIFEST_SRC_BACKTEST / MANIFEST_SRC_ARCHIVE /
  MANIFEST_SRC_ART_ARCH / MANIFEST_SRC_ART_SCRIPTS 覆盖。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

# ---- 路径 -----------------------------------------------------------------

THIS_FILE = Path(__file__).resolve()
PROJECT_ROOT = THIS_FILE.parents[2]          # cli/tools/ChanlunScanner
REPO_ROOT = THIS_FILE.parents[5]             # upstream-clone

SRC_BACKTEST = Path(os.environ.get(
    "MANIFEST_SRC_BACKTEST",
    "/home/user/Doubao/chats/38457040031163906/work/backtest"))
SRC_ARCHIVE = Path(os.environ.get(
    "MANIFEST_SRC_ARCHIVE",
    "/home/user/Doubao/chats/38457040031163906/work/data-archive"))
SRC_ART_ARCH = Path(os.environ.get(
    "MANIFEST_SRC_ART_ARCH",
    "/home/user/Doubao/chats/38457040031163906/artifacts/strategy-backtest-20261231/architecture"))
SRC_ART_SCRIPTS = Path(os.environ.get(
    "MANIFEST_SRC_ART_SCRIPTS",
    "/home/user/Doubao/chats/38457040031163906/artifacts/strategy-backtest-20261231/scripts"))

SOURCE_ROOTS = {
    "backtest": SRC_BACKTEST,
    "data-archive": SRC_ARCHIVE,
    "artifacts-architecture": SRC_ART_ARCH,
    "artifacts-scripts": SRC_ART_SCRIPTS,
}

# 目标前缀 -> 优先回溯的源根（同名冲突时使用）
TARGET_ROOT_PREFER = [
    ("data_archive/scripts/", "data-archive"),
    ("docs/strategy-backtest/architecture/", "artifacts-architecture"),
    ("schema/", "artifacts-architecture"),
    ("src/chanlunascan/strategy_lab/quality/", "artifacts-scripts"),
    ("src/chanlunascan/strategy_lab/tests/", "backtest"),
    ("src/chanlunascan/strategy_lab/bt/", "backtest"),
    ("src/chanlunascan/strategy_lab/", "backtest"),
]

# 已知“复制后又被适配/修改”的目标文件：源哈希与目标哈希不同，需显式说明。
ADAPTED = {
    "src/chanlunascan/strategy_lab/bt/chanlun.py": {
        "reason": "导入时改造引擎路径解析（环境变量→目标相对路径→旧开发机路径→"
                  "已安装包），并把 import 期立即 load_engine() 改为懒加载与明确报错。",
        "source_rel": "bt/chanlun.py", "source_root": "backtest",
    },
    "schema/validate_paper_schema.py": {
        "reason": "修正默认 schema 路径为 schema/migrations/paper_trading_schema.sql。",
        "source_rel": "scripts/validate_paper_schema.py",
        "source_root": "artifacts-architecture",
    },
}

# 本轮全新编写、无原始源文件的目标文件。
AUTHORED = {
    "src/bt/__init__.py": "兼容 shim：以 __path__ 指向 strategy_lab/bt，使旧 `bt.*` 导入可用。",
    "src/chanlunascan/strategy_lab/__init__.py": "策略实验包公共出口（适配层 API）。",
    "src/chanlunascan/strategy_lab/adapter.py": "统一回测/模拟盘复用适配层（BacktestRequest/Result、"
                                                "PaperRecordBundle、Checkpoint、DailyEngine 占位）。",
    "tests/strategy_lab/__init__.py": "测试包初始化。",
    "tests/strategy_lab/test_strict_lab_adapter.py": "合成数据关键路径单测（不依赖行情库/网络）。",
    "docs/strategy-backtest/generate_manifest.py": "一次性导入清单/复现统计生成器（只读扫描，可重复运行）。",
    "docs/strategy-backtest/DATA_AND_REPRODUCTION.md": "数据获取、只读库/备份、数据量口径、Wind 额度、新浪代理口径与复现步骤。",
    "docs/strategy-backtest/large_reports_manifest.json": "artifacts 大报表（>20MB）路径/大小/SHA256 清单（由只读扫描生成）。",
}

# 本生成器自身产出的清单文件：每次运行内容随时间戳变化，不参与自哈希，
# 单独作为 generated_outputs 记录。
GENERATED_OUTPUTS = {
    "docs/strategy-backtest/IMPORT_MANIFEST.md",
    "docs/strategy-backtest/source_manifest.json",
}

# 已跟踪文件的修改（非新增）。
MODIFIED = {
    ".gitignore": "追加限定在 strategy_lab 的运行产物/大数据忽略规则，不影响已跟踪 CSV。",
    "pyproject.toml": "新增 [tool.pytest.ini_options].testpaths=[\"tests\"]，"
                      "避免收集 src 下依赖真实库的历史测试。",
}

# 排除规则（按路径片段/扩展名匹配，自上而下首次命中）。
BIG_EXTS = {".sqlite", ".pkl", ".parquet", ".csv", ".log", ".png", ".jpg",
            ".jpeg", ".zip", ".tar", ".gz", ".wal", ".shm", ".db"}
DATA_DIRS = {"db", "archive", "exports", "cache", "raw", "data", "results",
             "charts", "logs", "runs", "output", "panels", "panel", "snapshots"}
CODE_EXTS = {".py", ".sh", ".sql", ".md", ".json", ".txt", ".toml", ".mmd",
             ".yaml", ".yml", ".ini", ".cfg", ".csv"}  # csv 仅小清单可能导入，需另判大小


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git(args: list[str]) -> str:
    return subprocess.check_output(
        ["git", *args], cwd=REPO_ROOT, text=True, encoding="utf-8").strip()


def classify_excluded(rel: str, suffix: str, parts: list[str], size: int) -> str:
    low = rel.lower()
    if "__pycache__" in parts or suffix == ".pyc":
        return "排除-字节码缓存(__pycache__/.pyc)"
    if ".pytest_cache" in parts:
        return "排除-pytest缓存"
    # 数据/产物目录（取首个命中的顶层或关键目录）
    for seg in parts:
        if seg in DATA_DIRS:
            return f"排除-运行数据/产物目录({seg}/)"
    if suffix in {".sqlite", ".wal", ".shm", ".db"}:
        return "排除-SQLite数据库/ WAL/ SHM（禁止提交的大数据）"
    if suffix in {".pkl", ".parquet"}:
        return "排除-序列化大数据(.pkl/.parquet)"
    if suffix in {".png", ".jpg", ".jpeg"}:
        return "排除-图表图片产物"
    if suffix in {".zip", ".tar", ".gz"}:
        return "排除-压缩包"
    if suffix == ".log":
        return "排除-日志"
    if suffix == ".csv" and size > 2 * 1024 * 1024:
        return "排除-大CSV(>2MB)"
    if size > 2 * 1024 * 1024:
        return "排除-大文件(>2MB)"
    return "排除-其他(非源码/未纳入本轮导入)"


def main() -> None:
    out_dir = Path(os.environ.get("MANIFEST_OUT_DIR", str(THIS_FILE.parent)))
    out_dir.mkdir(parents=True, exist_ok=True)

    # 目标工程根相对路径前缀（git 输出为 cli/tools/ChanlunScanner/...）
    proj_prefix = "cli/tools/ChanlunScanner/"

    others = git(["ls-files", "--others", "--exclude-standard"]).splitlines()
    modified = git(["diff", "--name-only"]).splitlines()
    tracked_modified = [p for p in modified if p.startswith(proj_prefix)]

    # 建立源文件索引（仅小文件；S2 只索引 scripts，避免哈希 6.6GB 数据）
    index_by_hash: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    index_by_name: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    for root_name, root in SOURCE_ROOTS.items():
        if not root.exists():
            continue
        scan_dirs = [root / "scripts"] if root_name == "data-archive" else [root]
        for sd in scan_dirs:
            if not sd.exists():
                continue
            for p in sd.rglob("*"):
                if not p.is_file():
                    continue
                if p.stat().st_size > 2 * 1024 * 1024:
                    continue
                try:
                    h = sha256_file(p)
                except OSError:
                    continue
                rel = str(p.relative_to(root))
                index_by_hash[h].append((root_name, p))
                index_by_name[p.name].append((root_name, p, rel))

    imported: list[dict] = []
    generated_outputs: list[dict] = []
    for git_path in sorted(others):
        if not git_path.startswith(proj_prefix):
            continue
        rel = git_path[len(proj_prefix):]
        if rel in GENERATED_OUTPUTS:
            generated_outputs.append({
                "target_path": git_path, "target_rel": rel,
                "note": "由 generate_manifest.py 生成的清单文件（不记录自引用哈希）。",
            })
            continue
        target_abs = REPO_ROOT / git_path
        size = target_abs.stat().st_size
        tsha = sha256_file(target_abs)

        rec = {
            "target_path": git_path,
            "target_rel": rel,
            "bytes": size,
            "target_sha256": tsha,
            "type": Path(rel).suffix.lstrip(".").lower() or "no-ext",
            "status": "imported",
            "source_root": None,
            "source_path": None,
            "source_sha256": None,
            "source_match": None,
            "note": "",
        }

        if rel in AUTHORED:
            rec["status"] = "authored"
            rec["note"] = AUTHORED[rel]
        elif rel in ADAPTED:
            spec = ADAPTED[rel]
            src = SOURCE_ROOTS[spec["source_root"]] / spec["source_rel"]
            rec["source_root"] = spec["source_root"]
            rec["source_path"] = str(src)
            rec["source_sha256"] = sha256_file(src) if src.exists() else None
            rec["source_match"] = "adapted"
            rec["note"] = spec["reason"]
        else:
            # 1) 精确哈希
            hits = index_by_hash.get(tsha, [])
            if hits:
                root_name, sp = hits[0]
                rec["source_root"] = root_name
                rec["source_path"] = str(sp)
                rec["source_sha256"] = tsha
                rec["source_match"] = "sha256-identical"
            else:
                # 2) 同名 + 优先源根 + 同大小（适配/微调）
                name_hits = index_by_name.get(Path(rel).name, [])
                prefer = next((r for pre, r in TARGET_ROOT_PREFER if rel.startswith(pre)), None)
                chosen = None
                for root_name, sp, srel in name_hits:
                    if prefer and root_name != prefer:
                        continue
                    if sp.stat().st_size == size:
                        chosen = (root_name, sp, srel)
                        break
                if chosen is None and name_hits:
                    root_name, sp, srel = name_hits[0]
                    chosen = (root_name, sp, srel)
                if chosen:
                    root_name, sp, srel = chosen
                    rec["source_root"] = root_name
                    rec["source_path"] = str(sp)
                    rec["source_sha256"] = sha256_file(sp)
                    rec["source_match"] = "name/size-only"
                    rec["status"] = "imported-adapted?"
                    rec["note"] = ("内容哈希与源不完全一致，按同名/大小回溯；"
                                   "如属有意修改请在 ADAPTED 中登记。")
                else:
                    rec["status"] = "unresolved"
                    rec["note"] = "未能在源根中回溯（可能为新建或生成文件）。"
        imported.append(rec)

    # 已修改跟踪文件
    modified_records = []
    for git_path in sorted(tracked_modified):
        rel = git_path[len(proj_prefix):]
        p = REPO_ROOT / git_path
        modified_records.append({
            "target_path": git_path,
            "target_rel": rel,
            "bytes": p.stat().st_size if p.exists() else None,
            "target_sha256": sha256_file(p) if p.exists() else None,
            "status": "modified-tracked",
            "note": MODIFIED.get(rel, "已跟踪文件修改（适配/配置）。"),
        })

    # ---- 排除聚合 ------------------------------------------------------------
    excluded_agg: dict[str, dict] = {}
    notable_excluded: list[dict] = []
    imported_source_paths = {r["source_path"] for r in imported if r["source_path"]}

    def exclusion_reason(root_name: str, rel: str, suffix: str,
                         parts: tuple[str, ...], size: int, p: Path) -> str:
        # 字节码/pytest 缓存优先精确归类。
        generic = classify_excluded(rel, suffix, list(parts), size)
        if generic.startswith(("排除-字节码", "排除-pytest")):
            return generic
        # artifacts/scripts 是 work/backtest 的旧副本；仅其中独有的质量脚本被导入，
        # 其余 bt/、tests/、驱动与配置均被规范源取代，不覆盖目标。
        if root_name == "artifacts-scripts":
            return "排除-旧副本/重复（以 work/backtest 规范源或已导入文件为准）"
        # data-archive 根 README 与目标仓库版本不同，本轮保留目标版本。
        if root_name == "data-archive" and rel == "README.md":
            return "排除-文档版本不同（保留目标仓库现有 README，不覆盖）"
        # data-archive/scripts 中已在目标仓库且字节一致的脚本，无需重复导入。
        if root_name == "data-archive" and parts and parts[0] == "scripts":
            tgt = PROJECT_ROOT / "data_archive" / rel
            if tgt.exists() and sha256_file(tgt) == sha256_file(p):
                return "排除-目标已存在且内容一致（不重复导入）"
        return generic

    for root_name, root in SOURCE_ROOTS.items():
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            if str(p) in imported_source_paths:
                continue
            rel = str(p.relative_to(root))
            parts = p.relative_to(root).parts
            size = p.stat().st_size
            suffix = p.suffix.lower()
            reason = exclusion_reason(root_name, rel, suffix, parts, size, p)
            # 聚合键：源根 + 顶层目录 + 原因
            top = parts[0] if len(parts) > 1 else "(root)"
            key = f"{root_name}|{top}|{reason}"
            agg = excluded_agg.setdefault(key, {
                "source_root": root_name, "top_dir": top, "reason": reason,
                "file_count": 0, "total_bytes": 0,
            })
            agg["file_count"] += 1
            agg["total_bytes"] += size
            is_db_sidecar = p.name.endswith((".sqlite-wal", ".sqlite-shm",
                                             ".db-wal", ".db-shm"))
            if size > 2 * 1024 * 1024 or suffix in {
                    ".sqlite", ".wal", ".shm", ".pkl", ".parquet", ".zip",
                    ".tar", ".gz", ".png", ".jpg", ".jpeg"} or is_db_sidecar:
                notable_excluded.append({
                    "source_root": root_name,
                    "source_path": str(p),
                    "rel": rel,
                    "bytes": size,
                    "sha256_prefix": sha256_file(p)[:16] if size < 300 * 1024 * 1024 else None,
                    "reason": reason,
                })

    # 排序
    imported.sort(key=lambda r: r["target_path"])
    modified_records.sort(key=lambda r: r["target_path"])
    excluded_agg_list = sorted(
        excluded_agg.values(), key=lambda x: (-x["total_bytes"], x["source_root"], x["top_dir"]))
    notable_excluded.sort(key=lambda x: -x["bytes"])

    status_counts: dict[str, int] = defaultdict(int)
    for r in imported:
        status_counts[r["status"]] += 1
    for r in modified_records:
        status_counts[r["status"]] += 1

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "repo_root": str(REPO_ROOT),
        "project_root": str(PROJECT_ROOT),
        "branch": git(["rev-parse", "--abbrev-ref", "HEAD"]),
        "head_commit": git(["rev-parse", "HEAD"]),
        "baseline_commit": "514eaa6f87d4301f0231d75e5391a803841a166d",
        "source_roots": {k: str(v) for k, v in SOURCE_ROOTS.items()},
        "summary": {
            "imported_or_new_target_files": len(imported),
            "generated_manifest_outputs": len(generated_outputs),
            "modified_tracked_files": len(modified_records),
            "excluded_aggregate_groups": len(excluded_agg_list),
            "excluded_notable_files": len(notable_excluded),
            "by_status": dict(status_counts),
        },
        "imported": imported,
        "generated_outputs": generated_outputs,
        "modified_tracked": modified_records,
        "excluded_aggregates": excluded_agg_list,
        "excluded_notable": notable_excluded,
    }

    json_path = out_dir / "source_manifest.json"
    json_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- 人读 Markdown --------------------------------------------------------
    def md_table(rows: list[dict]) -> str:
        lines = [
            "| 目标路径 | 字节 | SHA256(目标,前12) | 状态 | 源路径 | 说明 |",
            "|---|---:|---|---|---|---|",
        ]
        for r in rows:
            src = r.get("source_path") or "—"
            if src != "—":
                src = src.replace("/home/user/Doubao/chats/38457040031163906/", "~/Doubao/.../")
            note = (r.get("note") or "").replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| `{r['target_rel']}` | {r['bytes']} | "
                f"`{(r['target_sha256'] or '')[:12]}` | {r['status']} | "
                f"`{src}` | {note} |")
        return "\n".join(lines)

    md = []
    md.append("# 策略回测工程导入清单（source manifest）\n")
    md.append(f"- 生成时间（UTC）：{manifest['generated_at']}")
    md.append(f"- 分支：`{manifest['branch']}`；HEAD：`{manifest['head_commit']}`")
    md.append(f"- 基线：`{manifest['baseline_commit']}`")
    md.append("- 本清单由 `generate_manifest.py` 只读扫描源目录与 Git 工作区生成；"
              "机器可读版本见同目录 `source_manifest.json`。\n")

    md.append("## 1. 导入/新增文件（逐项）\n")
    md.append(md_table(imported))
    md.append("")
    md.append("## 2. 已跟踪文件的修改\n")
    md.append(md_table([{**r, "target_rel": r["target_rel"], "bytes": r["bytes"],
                        "target_sha256": r["target_sha256"], "source_path": "（git 基线）"}
                       for r in modified_records]))
    md.append("")

    if generated_outputs:
        md.append("### 2.1 本清单生成器产物（每次运行重新生成，不记录自引用哈希）\n")
        for g in generated_outputs:
            md.append(f"- `{g['target_rel']}` — {g['note']}")
        md.append("")

    md.append("## 3. 排除项聚合（海量缓存/数据按目录与原因汇总）\n")
    md.append("| 源根 | 顶层目录 | 排除原因 | 文件数 | 合计字节 |")
    md.append("|---|---|---|---:|---:|")
    for a in excluded_agg_list:
        md.append(f"| {a['source_root']} | `{a['top_dir']}` | {a['reason']} | "
                  f"{a['file_count']} | {a['total_bytes']:,} |")
    md.append("")

    md.append("## 4. 排除的显著文件（>2MB 或数据库/序列化/图表/压缩包，逐项）\n")
    if notable_excluded:
        md.append("| 源根 | 相对路径 | 字节 | SHA256前缀 | 原因 |")
        md.append("|---|---|---:|---|---|")
        for n in notable_excluded:
            sha = n["sha256_prefix"] or "（大文件未全量哈希）"
            md.append(f"| {n['source_root']} | `{n['rel']}` | {n['bytes']:,} | "
                      f"`{sha}` | {n['reason']} |")
    else:
        md.append("（未发现超过阈值或命中禁带扩展名的文件。）")
    md.append("")

    md.append("## 5. 统计\n")
    s = manifest["summary"]
    md.append(f"- 导入/新增目标文件：**{s['imported_or_new_target_files']}**")
    md.append(f"- 清单生成器产物（不记哈希）：**{s['generated_manifest_outputs']}**")
    md.append(f"- 修改的已跟踪文件：**{s['modified_tracked_files']}**")
    md.append(f"- 排除聚合组：{s['excluded_aggregate_groups']}；"
              f"显著排除文件：{s['excluded_notable_files']}")
    md.append("- 状态分布：" + ", ".join(f"{k}={v}" for k, v in s["by_status"].items()))
    md.append("")
    md.append("数据获取、只读库备份、数据量口径与复现步骤见 "
              "[`DATA_AND_REPRODUCTION.md`](DATA_AND_REPRODUCTION.md)。")

    (out_dir / "IMPORT_MANIFEST.md").write_text("\n".join(md), encoding="utf-8")

    print(json.dumps(manifest["summary"], ensure_ascii=False, indent=2))
    print("wrote:", json_path)
    print("wrote:", out_dir / "IMPORT_MANIFEST.md")


if __name__ == "__main__":
    main()
