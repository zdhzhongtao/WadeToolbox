"""Zero-dependency multi-language structural extractors (Python AST + regex/brace state machine)."""

from __future__ import annotations

import ast
import json
import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable

from ..chat.redact import redact_chat_text
from .models import FileSummary, ManifestInfo, SymbolInfo

# ---------------------------------------------------------------------------
# Redaction & formatting helpers
# ---------------------------------------------------------------------------

_MAX_SIG_LEN = 120
_MAX_DOC_LEN = 140
_MAX_SYMBOLS_PER_FILE = 40
_MAX_IMPORTS_PER_FILE = 25
_MAX_ROUTES_PER_FILE = 20


def _clean(text: str, *, max_len: int = _MAX_SIG_LEN) -> str:
    if not text:
        return ""
    one_line = " ".join(text.split())
    safe = redact_chat_text(one_line)
    if len(safe) > max_len:
        return safe[: max_len - 1].rstrip() + "…"
    return safe


def _dedupe(items: Iterable[str], limit: int) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        s = item.strip()
        if not s or s in seen:
            continue
        seen.add(s)
        out.append(s)
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# Brace-depth & comment/string stripping state machine
# ---------------------------------------------------------------------------


def _make_strip_pattern(
    *,
    line_comment: str,
    block_comment: tuple[str, str] | None,
    hash_comment: bool,
) -> re.Pattern[str]:
    parts: list[str] = []
    if block_comment:
        b_open, b_close = block_comment
        parts.append(f"(?P<blk>{re.escape(b_open)}[\\s\\S]*?{re.escape(b_close)})")
    if hash_comment:
        parts.append(r"(?P<hlc>#[^\n]*)")
    if line_comment:
        # Avoid stripping URL schemes like http:// or https://
        lc_esc = re.escape(line_comment)
        if line_comment == "//":
            parts.append(rf"(?P<lc>(?<!:){lc_esc}[^\n]*)")
        else:
            parts.append(rf"(?P<lc>{lc_esc}[^\n]*)")
    # Strings: C# verbatim @"...", double-quoted "...", single-quoted '...', JS template `...`
    parts.append(r'(?P<vstr>@"(?:""|[^"])*")')
    parts.append(r'(?P<dstr>"(?:\\.|[^"\\\n])*")')
    parts.append(r"(?P<sstr>'(?:\\.|[^'\\\n])*')")
    parts.append(r"(?P<tstr>`(?:\\.|[^`\\])*`)")
    return re.compile("|".join(parts))


_STRIP_PATTERNS_CACHE: dict[tuple[str, tuple[str, str] | None, bool], re.Pattern[str]] = {}


def _strip_repl(m: re.Match[str]) -> str:
    grp = m.lastgroup
    text = m.group(0)
    if grp in ("blk", "tstr"):
        nl_count = text.count("\n")
        prefix = " " if grp == "blk" else "``"
        return prefix + ("\n" * nl_count) if nl_count else prefix
    if grp == "vstr":
        nl_count = text.count("\n")
        return '""' + ("\n" * nl_count)
    if grp == "dstr":
        return '""'
    if grp == "sstr":
        return "''"
    return ""


def strip_and_track_braces(
    text: str,
    *,
    line_comment: str = "//",
    block_comment: tuple[str, str] | None = ("/*", "*/"),
    hash_comment: bool = False,
) -> list[tuple[int, int, str]]:
    """Strip comments and string contents in C-speed regex pass while tracking brace depth per line.

    Returns a list of ``(line_no, brace_depth_at_line_start, cleaned_line)`` tuples.
    """
    cache_key = (line_comment, block_comment, hash_comment)
    pat = _STRIP_PATTERNS_CACHE.get(cache_key)
    if pat is None:
        pat = _make_strip_pattern(
            line_comment=line_comment,
            block_comment=block_comment,
            hash_comment=hash_comment,
        )
        _STRIP_PATTERNS_CACHE[cache_key] = pat

    stripped = pat.sub(_strip_repl, text)
    results: list[tuple[int, int, str]] = []
    depth = 0
    for line_no, raw_line in enumerate(stripped.splitlines(), 1):
        cleaned = raw_line.strip()
        if cleaned:
            results.append((line_no, depth, cleaned))
            opens = cleaned.count("{")
            closes = cleaned.count("}")
            if opens or closes:
                depth = max(0, depth + opens - closes)
    return results


# ---------------------------------------------------------------------------
# Entry-point & test-file detection
# ---------------------------------------------------------------------------

_ENTRY_BASENAMES = frozenset({
    "__main__.py",
    "cli.py",
    "main.py",
    "app.py",
    "program.cs",
    "app.xaml.cs",
    "startup.cs",
    "index.ts",
    "main.ts",
    "app.ts",
    "index.js",
    "main.js",
    "server.js",
    "server.ts",
    "main.rs",
    "lib.rs",
})


def _is_test_path(rel_posix: str) -> bool:
    low = rel_posix.lower()
    parts = low.split("/")
    base = parts[-1]
    if any(p in ("test", "tests", "__tests__", "spec", "fixtures") for p in parts[:-1]):
        return True
    if base.startswith("test_") or base.endswith(("_test.py", ".test.ts", ".spec.ts", ".test.js", ".spec.js", "tests.cs", "test.cs")):
        return True
    return False


def _is_entry_file(rel_posix: str, language: str, text: str) -> bool:
    base = rel_posix.rsplit("/", 1)[-1].lower()
    if _is_test_path(rel_posix):
        return False
    if base in _ENTRY_BASENAMES:
        return True
    if language == "shell" and rel_posix.lower().endswith((".cmd", ".bat")):
        return "/" not in rel_posix or rel_posix.count("/") <= 2
    if language == "python" and 'if __name__ == "__main__"' in text:
        return True
    if language == "python" and "if __name__ == '__main__'" in text:
        return True
    if language == "csharp" and re.search(r"\bstatic\s+(?:async\s+)?(?:Task(?:<\w+>)?|int|void)\s+Main\s*\(", text):
        return True
    if language == "rust" and re.search(r"\bfn\s+main\s*\(", text):
        return True
    return False


# ---------------------------------------------------------------------------
# Python extractor (ast)
# ---------------------------------------------------------------------------

_ROUTE_DEC_RE = re.compile(r"(?:^|\.)(?:route|get|post|put|delete|patch|options|head|command|group)$")


def _format_py_args(args: ast.arguments) -> str:
    parts: list[str] = []
    pos_all = list(args.posonlyargs) + list(args.args)
    defaults_offset = len(pos_all) - len(args.defaults)
    for idx, arg in enumerate(pos_all):
        s = arg.arg
        if arg.annotation is not None:
            try:
                s += f": {ast.unparse(arg.annotation)}"
            except Exception:
                pass
        if idx >= defaults_offset:
            s += "=…"
        parts.append(s)
    if args.vararg:
        parts.append(f"*{args.vararg.arg}")
    elif args.kwonlyargs:
        parts.append("*")
    for idx, kw in enumerate(args.kwonlyargs):
        s = kw.arg
        if kw.annotation is not None:
            try:
                s += f": {ast.unparse(kw.annotation)}"
            except Exception:
                pass
        if args.kw_defaults[idx] is not None:
            s += "=…"
        parts.append(s)
    if args.kwarg:
        parts.append(f"**{args.kwarg.arg}")
    joined = ", ".join(parts)
    if len(joined) > 84:
        joined = joined[:83].rstrip() + "…"
    return joined


def _format_py_func(node: ast.FunctionDef | ast.AsyncFunctionDef, *, parent: str = "") -> str:
    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    args_s = _format_py_args(node.args)
    ret_s = ""
    if node.returns is not None:
        try:
            r = ast.unparse(node.returns)
            if len(r) <= 32:
                ret_s = f" -> {r}"
        except Exception:
            pass
    name = f"{parent}.{node.name}" if parent else node.name
    return _clean(f"{prefix}{name}({args_s}){ret_s}")


def _extract_python(text: str, summary: FileSummary) -> None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return

    doc = ast.get_docstring(tree, clean=True)
    if doc:
        first_line = doc.splitlines()[0].strip()
        summary.docstring = _clean(first_line, max_len=_MAX_DOC_LEN)

    imports: list[str] = []
    symbols: list[SymbolInfo] = []
    routes: list[str] = []

    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = ("." * node.level) + (node.module or "")
            if mod:
                imports.append(mod)
        elif isinstance(node, ast.ClassDef):
            bases = []
            for b in node.bases[:3]:
                try:
                    bases.append(ast.unparse(b))
                except Exception:
                    pass
            base_s = f"({', '.join(bases)})" if bases else ""
            symbols.append(SymbolInfo(
                kind="class",
                name=node.name,
                signature=_clean(f"class {node.name}{base_s}"),
                line=node.lineno,
                exported=not node.name.startswith("_"),
            ))
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if item.name == "__init__" or not item.name.startswith("_"):
                        symbols.append(SymbolInfo(
                            kind="method",
                            name=item.name,
                            signature=_format_py_func(item, parent=node.name),
                            line=item.lineno,
                            parent=node.name,
                            exported=not item.name.startswith("_"),
                        ))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            exported = not node.name.startswith("_")
            if exported or node.name == "main":
                symbols.append(SymbolInfo(
                    kind="function",
                    name=node.name,
                    signature=_format_py_func(node),
                    line=node.lineno,
                    exported=exported,
                ))
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call):
                    try:
                        func_name = ast.unparse(dec.func)
                    except Exception:
                        continue
                    if _ROUTE_DEC_RE.search(func_name) and dec.args:
                        first_arg = dec.args[0]
                        if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                            routes.append(_clean(f"{func_name}({first_arg.value!r})"))

    # Capture argparse subcommand registrations (add_parser("..."))
    if "add_parser" in text:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_parser":
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    routes.append(_clean(f"cmd:{node.args[0].value}"))

    summary.imports = _dedupe(imports, _MAX_IMPORTS_PER_FILE)
    summary.symbols = symbols[:_MAX_SYMBOLS_PER_FILE]
    summary.routes = _dedupe(routes, _MAX_ROUTES_PER_FILE)


# ---------------------------------------------------------------------------
# C# extractor (regex + brace state machine)
# ---------------------------------------------------------------------------

_CS_NS_RE = re.compile(r"^\s*namespace\s+([A-Za-z_][A-Za-z0-9_.]*)\s*[;{]?")
_CS_USING_RE = re.compile(r"^\s*(?:global\s+)?using\s+(?:static\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*;")
_CS_TYPE_RE = re.compile(
    r"^\s*(?:public|internal|protected|private)?\s*(?:static|abstract|sealed|partial|readonly)?\s*"
    r"(class|interface|struct|record|enum)\s+([A-Za-z_][A-Za-z0-9_<>.,\s]*?)(?:\s*:\s*([^{;]+))?(?:\s*where\s+[^{;]+)?\s*\{?\s*$"
)
_CS_METHOD_RE = re.compile(
    r"^\s*(public|internal|protected)\s+(?:static\s+|virtual\s+|override\s+|abstract\s+|async\s+|new\s+|sealed\s+)*"
    r"([A-Za-z_][A-Za-z0-9_<>,?.\[\]\s]*?)\s+([A-Za-z_][A-Za-z0-9_]*)\s*(<[^>]+>)?\s*\(([^)]*)\)"
)
_CS_ROUTE_RE = re.compile(r'\[\s*(Route|HttpGet|HttpPost|HttpPut|HttpDelete|HttpPatch)\s*(?:\(\s*([^)]*?)\s*\))?\s*\]')
_CS_NON_METHODS = frozenset({"if", "for", "foreach", "while", "switch", "catch", "lock", "using", "return", "new", "typeof", "nameof"})


def _extract_csharp(text: str, summary: FileSummary) -> None:
    raw_lines = text.splitlines()
    tracked = strip_and_track_braces(text, line_comment="//", block_comment=("/*", "*/"))

    namespaces: list[str] = []
    imports: list[str] = []
    symbols: list[SymbolInfo] = []
    routes: list[str] = []
    type_stack: list[tuple[int, str]] = []  # (body_depth, name)
    pending_type: str | None = None
    file_scoped_ns = False

    for line_no, depth, clean_line in tracked:
        # Handle Allman-style opening brace on the line after type declaration
        if pending_type is not None:
            if clean_line.startswith("{"):
                type_stack.append((depth + 1, pending_type))
                pending_type = None
                continue
            elif clean_line.startswith(("where ", ":", ",")):
                pass
            elif "{" in clean_line:
                type_stack.append((depth + 1, pending_type))
                pending_type = None
            elif not clean_line.startswith("["):
                pending_type = None

        # Pop closed types
        while type_stack and depth < type_stack[-1][0]:
            type_stack.pop()

        raw_line = raw_lines[line_no - 1] if 0 < line_no <= len(raw_lines) else clean_line
        for rm in _CS_ROUTE_RE.finditer(raw_line):
            attr, arg = rm.group(1), (rm.group(2) or "").strip()
            routes.append(_clean(f"[{attr}({arg})]" if arg else f"[{attr}]"))

        um = _CS_USING_RE.match(clean_line)
        if um and depth == 0:
            imports.append(um.group(1))
            continue

        nm = _CS_NS_RE.match(clean_line)
        if nm and depth == 0:
            namespaces.append(nm.group(1))
            if ";" in clean_line and "{" not in clean_line:
                file_scoped_ns = True
            continue

        tm = _CS_TYPE_RE.match(clean_line)
        expected_type_depth = 0 if (file_scoped_ns or not namespaces) else 1
        if tm and (depth <= expected_type_depth or (type_stack and depth == type_stack[-1][0])):
            kind = tm.group(1)
            raw_name = tm.group(2).strip()
            short_name = raw_name.split("<", 1)[0].strip()
            if short_name:
                base_part = f" : {tm.group(3).strip()}" if tm.group(3) else ""
                sig = _clean(f"{kind} {raw_name}{base_part}")
                symbols.append(SymbolInfo(
                    kind=kind,
                    name=short_name,
                    signature=sig,
                    line=line_no,
                    parent=type_stack[-1][1] if type_stack else "",
                    exported=not clean_line.lstrip().startswith("private "),
                ))
                if "{" in clean_line and "}" not in clean_line:
                    type_stack.append((depth + 1, short_name))
                elif "{" not in clean_line and ";" not in clean_line:
                    pending_type = short_name
                continue

        if type_stack and depth == type_stack[-1][0]:
            mm = _CS_METHOD_RE.match(clean_line)
            if mm:
                ret_type = mm.group(2).strip()
                mname = mm.group(3).strip()
                generics = mm.group(4) or ""
                params = mm.group(5).strip()
                if mname not in _CS_NON_METHODS and "=>" not in ret_type and not ret_type.startswith(("class", "interface", "struct", "record", "enum")):
                    sig = _clean(f"{ret_type} {type_stack[-1][1]}.{mname}{generics}({params})")
                    symbols.append(SymbolInfo(
                        kind="method",
                        name=mname,
                        signature=sig,
                        line=line_no,
                        parent=type_stack[-1][1],
                        exported=mm.group(1) in ("public", "internal"),
                    ))

    summary.namespaces = _dedupe(namespaces, 10)
    summary.imports = _dedupe(imports, _MAX_IMPORTS_PER_FILE)
    summary.symbols = symbols[:_MAX_SYMBOLS_PER_FILE]
    summary.routes = _dedupe(routes, _MAX_ROUTES_PER_FILE)


# ---------------------------------------------------------------------------
# TypeScript / JavaScript extractor (regex + brace state machine)
# ---------------------------------------------------------------------------

_TS_IMPORT_RE = re.compile(r"""^\s*import\s+.*?\bfrom\s+["']([^"']+)["']""")
_TS_REQUIRE_RE = re.compile(r"""\brequire\(\s*["']([^"']+)["']\s*\)""")
_TS_EXPORT_DECL_RE = re.compile(
    r"^\s*(export\s+(?:default\s+)?)?(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?"
    r"(class|interface|type|enum|function)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*(<[^>]+>)?\s*(\([^)]*\))?"
)
_TS_ARROW_RE = re.compile(
    r"^\s*(export\s+)?(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*(?::\s*[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>"
)
_TS_METHOD_RE = re.compile(
    r"^\s*(?:public\s+|private\s+|protected\s+)?(?:static\s+|async\s+|readonly\s+)*([A-Za-z_$][A-Za-z0-9_$]*)\s*(<[^>]+>)?\s*\(([^)]*)\)\s*(?::\s*[^{;]+)?\{"
)
_TS_ROUTE_RE = re.compile(r"""\b(?:app|router|fastify|server)\.(get|post|put|delete|patch|use|route)\s*\(\s*["']([^"']+)["']""")
_TS_NON_METHODS = frozenset({"if", "for", "while", "switch", "catch", "function", "return", "constructor", "super"})


def _extract_ts_js(text: str, summary: FileSummary) -> None:
    raw_lines = text.splitlines()
    tracked = strip_and_track_braces(text, line_comment="//", block_comment=("/*", "*/"))

    imports: list[str] = []
    symbols: list[SymbolInfo] = []
    routes: list[str] = []
    class_stack: list[tuple[int, str]] = []
    has_exports = bool(re.search(r"^\s*export\s+", text, re.MULTILINE))

    for line_no, depth, clean_line in tracked:
        while class_stack and depth < class_stack[-1][0]:
            class_stack.pop()

        raw_line = raw_lines[line_no - 1] if 0 < line_no <= len(raw_lines) else clean_line
        if depth == 0:
            im = _TS_IMPORT_RE.match(raw_line)
            if im:
                imports.append(im.group(1))
            for rq in _TS_REQUIRE_RE.finditer(raw_line):
                imports.append(rq.group(1))

        for rm in _TS_ROUTE_RE.finditer(raw_line):
            routes.append(_clean(f"{rm.group(1).upper()} {rm.group(2)}"))

        if depth == 0:
            dm = _TS_EXPORT_DECL_RE.match(clean_line)
            if dm:
                is_exp = bool(dm.group(1))
                kind = dm.group(2)
                name = dm.group(3)
                generics = dm.group(4) or ""
                params = dm.group(5) or ""
                if is_exp or not has_exports:
                    sig = _clean(f"{kind} {name}{generics}{params}")
                    symbols.append(SymbolInfo(
                        kind=kind,
                        name=name,
                        signature=sig,
                        line=line_no,
                        exported=is_exp or not has_exports,
                    ))
                    if kind in ("class", "interface") and "{" in clean_line and "}" not in clean_line:
                        class_stack.append((depth + 1, name))
                    continue

            am = _TS_ARROW_RE.match(clean_line)
            if am and (am.group(1) or not has_exports):
                name = am.group(2)
                symbols.append(SymbolInfo(
                    kind="function",
                    name=name,
                    signature=_clean(f"const {name} = (…) =>"),
                    line=line_no,
                    exported=bool(am.group(1)) or not has_exports,
                ))
                continue

        if class_stack and depth == class_stack[-1][0]:
            mm = _TS_METHOD_RE.match(clean_line)
            if mm and mm.group(1) not in _TS_NON_METHODS:
                mname = mm.group(1)
                generics = mm.group(2) or ""
                params = mm.group(3).strip()
                symbols.append(SymbolInfo(
                    kind="method",
                    name=mname,
                    signature=_clean(f"{class_stack[-1][1]}.{mname}{generics}({params})"),
                    line=line_no,
                    parent=class_stack[-1][1],
                    exported=not mname.startswith("_"),
                ))

    summary.imports = _dedupe(imports, _MAX_IMPORTS_PER_FILE)
    summary.symbols = symbols[:_MAX_SYMBOLS_PER_FILE]
    summary.routes = _dedupe(routes, _MAX_ROUTES_PER_FILE)


# ---------------------------------------------------------------------------
# Rust extractor (regex + brace state machine)
# ---------------------------------------------------------------------------

_RS_USE_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?use\s+([^;]+);")
_RS_MOD_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;")
_RS_TYPE_RE = re.compile(
    r"^\s*(pub(?:\([^)]*\))?\s+)?(struct|enum|trait|type)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_RS_FN_RE = re.compile(
    r"^\s*(pub(?:\([^)]*\))?\s+)?(?:async\s+|unsafe\s+|const\s+)*fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*(<[^>]+>)?\s*\(([^)]*)\)(?:\s*->\s*([^{;]+))?"
)
_RS_IMPL_RE = re.compile(r"^\s*impl(?:<[^>]+>)?\s+(?:[A-Za-z0-9_:<>,\s]+\s+for\s+)?([A-Za-z_][A-Za-z0-9_]*)")
_RS_ROUTE_RE = re.compile(r"""#\[\s*(get|post|put|delete|patch)\s*\(\s*["']([^"']+)["']""")


def _extract_rust(text: str, summary: FileSummary) -> None:
    raw_lines = text.splitlines()
    tracked = strip_and_track_braces(text, line_comment="//", block_comment=("/*", "*/"))

    imports: list[str] = []
    symbols: list[SymbolInfo] = []
    routes: list[str] = []
    impl_stack: list[tuple[int, str]] = []

    for line_no, depth, clean_line in tracked:
        while impl_stack and depth < impl_stack[-1][0]:
            impl_stack.pop()

        raw_line = raw_lines[line_no - 1] if 0 < line_no <= len(raw_lines) else clean_line
        for rm in _RS_ROUTE_RE.finditer(raw_line):
            routes.append(_clean(f"{rm.group(1).upper()} {rm.group(2)}"))

        if depth == 0:
            um = _RS_USE_RE.match(clean_line)
            if um:
                imports.append(um.group(1).strip())
                continue
            mm = _RS_MOD_RE.match(clean_line)
            if mm:
                imports.append(f"mod {mm.group(1)}")
                continue
            tm = _RS_TYPE_RE.match(clean_line)
            if tm:
                is_pub = bool(tm.group(1))
                if is_pub:
                    symbols.append(SymbolInfo(
                        kind=tm.group(2),
                        name=tm.group(3),
                        signature=_clean(f"pub {tm.group(2)} {tm.group(3)}"),
                        line=line_no,
                        exported=True,
                    ))
                continue
            im = _RS_IMPL_RE.match(clean_line)
            if im and "{" in clean_line and "}" not in clean_line:
                impl_stack.append((depth + 1, im.group(1)))
                continue

        fm = _RS_FN_RE.match(clean_line)
        if fm:
            is_pub = bool(fm.group(1))
            fname = fm.group(2)
            generics = fm.group(3) or ""
            params = fm.group(4).strip()
            ret = f" -> {fm.group(5).strip()}" if fm.group(5) else ""
            if depth == 0 and (is_pub or fname == "main"):
                symbols.append(SymbolInfo(
                    kind="function",
                    name=fname,
                    signature=_clean(f"{'pub ' if is_pub else ''}fn {fname}{generics}({params}){ret}"),
                    line=line_no,
                    exported=is_pub,
                ))
            elif impl_stack and depth == impl_stack[-1][0] and is_pub:
                owner = impl_stack[-1][1]
                symbols.append(SymbolInfo(
                    kind="method",
                    name=fname,
                    signature=_clean(f"pub fn {owner}::{fname}{generics}({params}){ret}"),
                    line=line_no,
                    parent=owner,
                    exported=True,
                ))

    summary.imports = _dedupe(imports, _MAX_IMPORTS_PER_FILE)
    summary.symbols = symbols[:_MAX_SYMBOLS_PER_FILE]
    summary.routes = _dedupe(routes, _MAX_ROUTES_PER_FILE)


# ---------------------------------------------------------------------------
# PowerShell extractor (regex + brace state machine)
# ---------------------------------------------------------------------------

_PS_FUNC_RE = re.compile(r"^\s*function\s+([A-Za-z_][A-Za-z0-9_-]*)\s*(?:\(([^)]*)\))?", re.IGNORECASE)
_PS_CLASS_RE = re.compile(r"^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)
_PS_IMPORT_RE = re.compile(r"^\s*Import-Module\s+(?:-Name\s+)?([^\s;#]+)", re.IGNORECASE)
_PS_PARAM_RE = re.compile(r"^\s*param\s*\(", re.IGNORECASE)


def _extract_powershell(text: str, summary: FileSummary) -> None:
    tracked = strip_and_track_braces(text, line_comment="", block_comment=("<#", "#>"), hash_comment=True)
    imports: list[str] = []
    symbols: list[SymbolInfo] = []

    for line_no, depth, clean_line in tracked:
        if depth != 0:
            continue
        im = _PS_IMPORT_RE.match(clean_line)
        if im:
            imports.append(im.group(1).strip("'\""))
            continue
        cm = _PS_CLASS_RE.match(clean_line)
        if cm:
            symbols.append(SymbolInfo(
                kind="class",
                name=cm.group(1),
                signature=_clean(f"class {cm.group(1)}"),
                line=line_no,
                exported=True,
            ))
            continue
        fm = _PS_FUNC_RE.match(clean_line)
        if fm:
            fname = fm.group(1)
            params = (fm.group(2) or "").strip()
            symbols.append(SymbolInfo(
                kind="function",
                name=fname,
                signature=_clean(f"function {fname}({params})" if params else f"function {fname}"),
                line=line_no,
                exported=True,
            ))
            continue
        if _PS_PARAM_RE.match(clean_line) and not any(s.name == "<script param>" for s in symbols):
            symbols.append(SymbolInfo(
                kind="function",
                name="<script param>",
                signature=_clean("param(...)"),
                line=line_no,
                exported=True,
            ))

    summary.imports = _dedupe(imports, _MAX_IMPORTS_PER_FILE)
    summary.symbols = symbols[:_MAX_SYMBOLS_PER_FILE]


# ---------------------------------------------------------------------------
# SQL extractor
# ---------------------------------------------------------------------------

_SQL_CREATE_RE = re.compile(
    r"^\s*CREATE\s+(?:OR\s+(?:REPLACE|ALTER)\s+)?(?:TEMP(?:ORARY)?\s+|UNIQUE\s+|CLUSTERED\s+|NONCLUSTERED\s+)?"
    r"(TABLE|VIEW|INDEX|PROCEDURE|PROC|FUNCTION|TRIGGER)\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z0-9_.\[\]\"`]+)",
    re.IGNORECASE,
)


def _extract_sql(text: str, summary: FileSummary) -> None:
    tracked = strip_and_track_braces(text, line_comment="--", block_comment=("/*", "*/"))
    symbols: list[SymbolInfo] = []
    for line_no, _depth, clean_line in tracked:
        m = _SQL_CREATE_RE.match(clean_line)
        if not m:
            continue
        raw_kind = m.group(1).upper()
        kind = "procedure" if raw_kind == "PROC" else raw_kind.lower()
        name = m.group(2).strip()
        symbols.append(SymbolInfo(
            kind=kind,
            name=name,
            signature=_clean(f"CREATE {raw_kind} {name}"),
            line=line_no,
            exported=True,
        ))
    summary.symbols = symbols[:_MAX_SYMBOLS_PER_FILE]


# ---------------------------------------------------------------------------
# File dispatch
# ---------------------------------------------------------------------------


def extract_file_summary(
    rel_posix: str,
    language: str,
    size_bytes: int,
    text: str,
    raw_tokens: int,
) -> FileSummary:
    """Extract structural symbols, imports, routes, and docstring from one text file."""
    base_lower = rel_posix.rsplit("/", 1)[-1].lower()
    is_manifest = (
        base_lower in ("package.json", "pyproject.toml", "cargo.toml", "plugin.json", "web_manifest.json", "readme.md")
        or base_lower.endswith(".csproj")
    )
    summary = FileSummary(
        rel_path=rel_posix,
        language=language,
        size_bytes=size_bytes,
        line_count=text.count("\n") + (1 if text else 0),
        raw_tokens=raw_tokens,
        is_entry=_is_entry_file(rel_posix, language, text),
        is_manifest=is_manifest,
        is_test=_is_test_path(rel_posix),
    )

    if language == "python":
        _extract_python(text, summary)
    elif language == "csharp":
        _extract_csharp(text, summary)
    elif language in ("typescript", "javascript"):
        # Skip minified / bundled JS/TS assets while keeping file metadata & raw_tokens
        avg_line_len = size_bytes / max(summary.line_count, 1)
        is_minified = (
            base_lower.endswith((".min.js", ".min.mjs", ".min.cjs", ".bundle.js", ".bundle.mjs"))
            or (size_bytes > 50_000 and avg_line_len > 250)
        )
        if not is_minified:
            _extract_ts_js(text, summary)
    elif language == "rust":
        _extract_rust(text, summary)
    elif language == "powershell":
        _extract_powershell(text, summary)
    elif language == "sql":
        _extract_sql(text, summary)
    return summary


# ---------------------------------------------------------------------------
# Project metadata & README extractors
# ---------------------------------------------------------------------------


def _summarize_readme(text: str) -> str:
    """Extract a concise redacted summary (title + first meaningful lines) from README.md."""
    lines: list[str] = []
    in_code = False
    for raw in text.splitlines():
        s = raw.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not s:
            continue
        if s.startswith("<!--") or s.startswith("![") or s.startswith("[!["):
            continue
        if s.startswith("---"):
            continue
        lines.append(s)
        if len(lines) >= 6 or sum(len(x) for x in lines) >= 360:
            break
    return _clean(" | ".join(lines), max_len=360)


def extract_project_metadata(rel_posix: str, text: str) -> ManifestInfo | None:
    """Parse supported project manifest files into structured, redacted `ManifestInfo`."""
    base = rel_posix.rsplit("/", 1)[-1]
    base_lower = base.lower()

    if base_lower == "readme.md":
        if "/" in rel_posix:
            return None
        return ManifestInfo(
            rel_path=rel_posix,
            kind="readme",
            summary=_summarize_readme(text),
        )

    if base_lower == "package.json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        deps = sorted(set(list((data.get("dependencies") or {}).keys()) + list((data.get("devDependencies") or {}).keys())))
        scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
        cmds = [_clean(f"npm run {k}", max_len=60) for k in ("build", "test", "lint", "dev", "start") if k in scripts]
        stack = ["Node.js"]
        low_deps = {d.lower() for d in deps}
        for needle, label in (
            ("typescript", "TypeScript"),
            ("vite", "Vite"),
            ("react", "React"),
            ("vue", "Vue"),
            ("playwright", "Playwright"),
            ("vitest", "Vitest"),
            ("electron", "Electron"),
        ):
            if needle in low_deps:
                stack.append(label)
        return ManifestInfo(
            rel_path=rel_posix,
            kind="package.json",
            name=_clean(str(data.get("name") or ""), max_len=80),
            version=_clean(str(data.get("version") or ""), max_len=32),
            description=_clean(str(data.get("description") or ""), max_len=140),
            tech_stack=stack,
            commands=cmds,
            dependencies=[_clean(d, max_len=60) for d in deps[:20]],
        )

    if base_lower == "pyproject.toml":
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return None
        proj = data.get("project") if isinstance(data.get("project"), dict) else {}
        deps = proj.get("dependencies") if isinstance(proj.get("dependencies"), list) else []
        scripts = proj.get("scripts") if isinstance(proj.get("scripts"), dict) else {}
        stack = ["Python"]
        req_py = str(proj.get("requires-python") or "").strip()
        if req_py:
            stack.append(f"Python {req_py}")
        if not deps:
            stack.append("零第三方依赖")
        cmds = [_clean(f"CLI: {k}", max_len=60) for k in list(scripts.keys())[:5]]
        return ManifestInfo(
            rel_path=rel_posix,
            kind="pyproject.toml",
            name=_clean(str(proj.get("name") or ""), max_len=80),
            version=_clean(str(proj.get("version") or ""), max_len=32),
            description=_clean(str(proj.get("description") or ""), max_len=140),
            tech_stack=stack,
            commands=cmds,
            dependencies=[_clean(str(d), max_len=60) for d in deps[:15]],
        )

    if base_lower.endswith(".csproj"):
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            return None
        tfms: list[str] = []
        pkgs: list[str] = []
        use_wpf = False
        is_test = False
        for elem in root.iter():
            tag = elem.tag.split("}", 1)[-1]
            if tag in ("TargetFramework", "TargetFrameworks") and elem.text:
                tfms.extend(t.strip() for t in elem.text.split(";") if t.strip())
            elif tag == "UseWPF" and (elem.text or "").strip().lower() == "true":
                use_wpf = True
            elif tag == "IsTestProject" and (elem.text or "").strip().lower() == "true":
                is_test = True
            elif tag == "PackageReference":
                inc = elem.attrib.get("Include", "").strip()
                if inc:
                    pkgs.append(inc)
        stack = [".NET"] + _dedupe(tfms, 3)
        if use_wpf:
            stack.append("WPF")
        if is_test or any("xunit" in p.lower() or "nunit" in p.lower() or "mstest" in p.lower() for p in pkgs):
            stack.append("Tests")
        cmds = [f"dotnet test {rel_posix}" if "Tests" in stack else f"dotnet build {rel_posix}"]
        return ManifestInfo(
            rel_path=rel_posix,
            kind="csproj",
            name=_clean(base[:-7], max_len=80),
            tech_stack=stack,
            commands=cmds,
            dependencies=[_clean(p, max_len=60) for p in pkgs[:15]],
        )

    if base_lower == "cargo.toml":
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return None
        pkg = data.get("package") if isinstance(data.get("package"), dict) else {}
        deps = list((data.get("dependencies") or {}).keys()) if isinstance(data.get("dependencies"), dict) else []
        return ManifestInfo(
            rel_path=rel_posix,
            kind="Cargo.toml",
            name=_clean(str(pkg.get("name") or ""), max_len=80),
            version=_clean(str(pkg.get("version") or ""), max_len=32),
            description=_clean(str(pkg.get("description") or ""), max_len=140),
            tech_stack=["Rust", "Cargo"],
            commands=["cargo build", "cargo test"],
            dependencies=[_clean(str(d), max_len=60) for d in deps[:15]],
        )

    if base_lower == "plugin.json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        return ManifestInfo(
            rel_path=rel_posix,
            kind="plugin.json",
            name=_clean(str(data.get("name") or data.get("id") or ""), max_len=80),
            version=_clean(str(data.get("version") or ""), max_len=32),
            description=_clean(str(data.get("description") or ""), max_len=140),
            tech_stack=["Plugin"],
        )

    if base_lower == "web_manifest.json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        cmd_count = len(data.get("commands")) if isinstance(data.get("commands"), list) else 0
        return ManifestInfo(
            rel_path=rel_posix,
            kind="web_manifest.json",
            name=_clean(str(data.get("name") or data.get("id") or ""), max_len=80),
            description=_clean(str(data.get("description") or ""), max_len=140),
            tech_stack=["WadeCliHub", f"{cmd_count} 命令"],
        )

    return None
