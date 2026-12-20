"""核心数据结构定义（文件项、解析结果、发现项、计划项）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class FileEntry:
    rel_path: str  # 相对库根路径，统一使用 '/' 分隔，保留原始大小写
    abs_path: str  # 完整绝对路径
    name: str  # 文件名（含扩展名）
    stem: str  # 去扩展名
    ext: str  # 小写扩展名（含 '.'，无扩展名则 ''）
    size: int
    mtime_ns: int
    kind: str  # "note" | "html" | "attachment"
    top_zone: str  # 顶层分区，如 "_wiz" | "_youdao" | "_work" | "(root)"

    @property
    def rel_key(self) -> str:
        return self.rel_path.lower()

    @property
    def name_key(self) -> str:
        return self.name.lower()

    @property
    def stem_key(self) -> str:
        return self.stem.lower()


@dataclass(slots=True)
class LinkRef:
    kind: str  # "wiki" | "wiki_embed" | "md_link" | "md_image" | "md_ref" | "html_ref"
    raw_target: str  # 原始链接目标（不含外层括号/别名，保留锚点与编码）
    target_path: str  # 去掉 #heading / #^block 锚点后的目标路径部分
    anchor: str  # 锚点部分（不含 '#'）
    alias: str  # 别名或 alt/text
    line: int  # 1-based 行号
    col: int  # 1-based 列号
    raw_match: str  # 原始匹配全文，用于精确替换
    start: int  # 原文字符起始偏移（含 CRLF 视读取文本而定）
    end: int  # 原文字符结束偏移
    ref_label: str = ""  # 引用式链接标签名（仅 md_ref 时可能有值）


@dataclass(slots=True)
class FrontmatterInfo:
    status: str  # "none" | "simple" | "complex" | "unclosed" | "invalid"
    raw: str  # 原始 frontmatter 内容（不含分隔行）
    start_offset: int  # 0 或跳过 BOM 后的起始位置
    end_offset: int  # 结束位置（含结尾分隔符及其换行）
    keys: list[str] = field(default_factory=list)
    duplicate_keys: list[str] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)  # 简单标量或字符串列表
    tags: list[str] = field(default_factory=list)
    tags_is_string: bool = False
    has_missing_open: bool = False
    date_issues: list[dict[str, str]] = field(default_factory=list)
    line_count: int = 0
    complex_reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ParsedNote:
    rel_path: str
    encoding: str
    has_bom: bool
    size: int
    mtime_ns: int
    newline: str  # "\r\n" | "\n" | "\r"
    frontmatter: FrontmatterInfo
    links: list[LinkRef] = field(default_factory=list)
    inline_tags: list[tuple[str, int]] = field(default_factory=list)  # (tag, line)
    body_text: str = ""
    norm_body_hash: str = ""
    body_char_count: int = 0
    is_empty_file: bool = False
    is_empty_body: bool = False
    is_heading_only: bool = False
    title: str = ""
    body_tokens: list[str] = field(default_factory=list)  # 用于跨源相似度的精简词集
    read_error: str = ""


@dataclass(slots=True)
class ResolvedLink:
    source_path: str
    link: LinkRef
    status: str  # "ok" | "broken" | "ambiguous" | "external" | "self_anchor" | "outside_vault"
    resolved_path: str | None = None
    candidates: list[str] = field(default_factory=list)
    reason: str = ""


@dataclass(slots=True)
class Finding:
    rule_id: str  # "R-01" .. "R-11"
    severity: str  # "error" | "warn" | "info"
    code: str  # 子类型代码
    path: str  # 关联文件相对路径（组级可放代表路径）
    message: str
    line: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    manual: bool = False  # True 表示必须待人工确认/处理

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RuleResult:
    rule_id: str
    title: str
    description: str
    findings: list[Finding] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "title": self.title,
            "description": self.description,
            "count": len(self.findings),
            "summary": self.summary,
            "findings": [f.to_dict() for f in self.findings],
        }


@dataclass(slots=True)
class PlanAction:
    action_id: str  # 计划内唯一 ID
    fix_id: str  # "F-01" .. "F-05"
    op: str  # "quarantine" | "rewrite_file"
    path: str  # 相对库根路径
    expected_size: int
    expected_mtime_ns: int
    expected_sha256: str
    summary: str
    before_preview: str = ""
    after_preview: str = ""
    edits: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""
    risk: str = "low"  # "low" | "medium"
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
