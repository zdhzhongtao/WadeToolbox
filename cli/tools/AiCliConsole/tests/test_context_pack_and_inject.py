"""Comprehensive unit tests for Phase 3 ContextPack (`aicli pack`)."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aicli.cli import main as cli_main
from aicli.pack import (
    PACK_MARKER_END,
    PACK_MARKER_START,
    PackError,
    build_context_pack,
    build_pack_view,
    collect_git_hotspots,
    compile_context_pack,
    estimate_tokens,
    get_repo_stats,
    inject_context_pack,
    is_sensitive_filename,
    list_pack_backups,
    merge_context_pack_bytes,
    restore_pack_backup,
    scan_repository,
)
from aicli.pack import scanner as pack_scanner
from aicli.paths import get_paths


def _write(path: Path, content: str, *, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding=encoding)


class TestContextPackAndInject(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_env = {
            k: os.environ.get(k)
            for k in ("AICLI_HOME", "AICLI_APPDATA_DIR", "AICLI_LOCALAPPDATA_DIR")
        }
        os.environ["AICLI_HOME"] = str(self.root / "home")
        os.environ["AICLI_APPDATA_DIR"] = str(self.root / "appdata")
        os.environ["AICLI_LOCALAPPDATA_DIR"] = str(self.root / "localappdata")
        self.paths = get_paths()

        self.repo = self.root / "SampleRepo"
        self.repo.mkdir(parents=True, exist_ok=True)
        self._populate_sample_repo(self.repo)

    def tearDown(self) -> None:
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            code = cli_main(argv)
        return code, out_buf.getvalue(), err_buf.getvalue()

    def _populate_sample_repo(self, repo: Path) -> None:
        _write(repo / "README.md", "# SampleRepo\n\n多语言示例仓库，用于验证 ContextPack 提取与压缩。\n")
        _write(repo / "package.json", json.dumps({
            "name": "sample-web",
            "version": "1.2.3",
            "description": "Web frontend demo",
            "dependencies": {"vite": "^5.0.0", "typescript": "^5.5.0"},
            "scripts": {"build": "vite build", "test": "vitest"},
        }))
        _write(repo / "pyproject.toml", (
            '[project]\nname = "sample-py"\nversion = "0.2.0"\n'
            'description = "Python sample"\nrequires-python = ">=3.13"\n'
            'dependencies = []\n[project.scripts]\nsample = "sample.cli:main"\n'
        ))
        _write(repo / "src" / "Sample.csproj", (
            '<Project Sdk="Microsoft.NET.Sdk">\n'
            '  <PropertyGroup><TargetFramework>net10.0-windows</TargetFramework><UseWPF>true</UseWPF></PropertyGroup>\n'
            '  <ItemGroup><PackageReference Include="CommunityToolkit.Mvvm" Version="8.2.0" /></ItemGroup>\n'
            '</Project>\n'
        ))
        _write(repo / "rust_mod" / "Cargo.toml", (
            '[package]\nname = "sample-rs"\nversion = "0.1.0"\n'
            'description = "Rust helper"\n[dependencies]\nserde = "1.0"\n'
        ))
        _write(repo / "plugin.json", json.dumps({
            "id": "demo-plugin",
            "name": "DemoPlugin",
            "version": "1.0.0",
            "description": "PPT plugin demo",
        }))
        _write(repo / "web_manifest.json", json.dumps({
            "id": "demo-hub",
            "name": "DemoHub",
            "description": "WadeCliHub demo",
            "commands": [{"id": "ping"}],
        }))

        # Python with AST symbols, UUID, and secret to verify chat.redact
        _write(repo / "src" / "app.py", (
            '"""Core app service for billing and auth.\nMore details."""\n'
            "import json\n"
            "from pathlib import Path\n\n"
            "CORRELATION_ID = '550e8400-e29b-41d4-a716-446655440000'\n"
            "FAKE_KEY = 'sk-canarysecretvalue1234567890abcd'\n\n"
            "class AuthService:\n"
            "    def __init__(self, issuer: str) -> None:\n"
            "        self.issuer = issuer\n"
            "    def verify_token(self, token: str) -> bool:\n"
            "        return bool(token)\n"
            "    def _internal(self) -> None:\n"
            "        pass\n\n"
            "@app.get('/api/health')\n"
            "def health_check(verbose: bool = False) -> dict:\n"
            "    return {'id': '550e8400-e29b-41d4-a716-446655440000', 'ok': True}\n\n"
            "def main() -> int:\n"
            "    return 0\n\n"
            "if __name__ == '__main__':\n"
            "    raise SystemExit(main())\n"
        ))
        # Redacted secret in docstring / signature literal
        _write(repo / "src" / "leaky_doc.py", (
            '"""Auth gateway api_key=sk-docsecret9876543210abcdef uuid=550e8400-e29b-41d4-a716-446655440000"""\n'
            "def connect(token: str = 'Bearer verysecrettoken123456') -> str:\n"
            "    return token\n"
        ))
        # C#
        _write(repo / "src" / "OrderController.cs", (
            "using System;\n"
            "namespace Sample.Api;\n\n"
            '[Route("api/orders")]\n'
            "public class OrderController : BaseController\n"
            "{\n"
            '    [HttpGet("{id}")]\n'
            "    public OrderDto GetOrder(Guid id)\n"
            "    {\n"
            "        if (id == Guid.Empty) { return null; }\n"
            "        return new OrderDto();\n"
            "    }\n"
            "    private void Helper() { }\n"
            "}\n"
        ))
        # TypeScript
        _write(repo / "web" / "router.ts", (
            'import { Router } from "express";\n'
            "export interface UserPayload {\n"
            "  id: string;\n"
            "}\n"
            "export class UserService {\n"
            "  async fetchUser(id: string): Promise<UserPayload> {\n"
            "    return { id };\n"
            "  }\n"
            "}\n"
            'export function registerRoutes(app: any) {\n'
            '  app.get("/api/users", () => {});\n'
            "}\n"
            "export const computeHash = (input: string) => input;\n"
        ))
        # JavaScript (no exports - browser style)
        _write(repo / "web" / "panel.js", (
            "function renderPanel(state) {\n"
            "  return state;\n"
            "}\n"
            "const bindEvents = () => {};\n"
        ))
        # Rust
        _write(repo / "rust_mod" / "src" / "lib.rs", (
            "use std::collections::HashMap;\n"
            "pub struct Engine {\n"
            "    pub name: String,\n"
            "}\n"
            "pub enum Mode { Fast, Safe }\n"
            "impl Engine {\n"
            "    pub fn run(&self, task: &str) -> bool { true }\n"
            "    fn private_helper(&self) {}\n"
            "}\n"
            '#[get("/status")]\n'
            "pub async fn get_status() -> &'static str { \"ok\" }\n"
        ))
        # PowerShell
        _write(repo / "scripts" / "Deploy-App.ps1", (
            "<# Block comment\nfunction Should-Ignore { }\n#>\n"
            "Import-Module Az.Accounts\n"
            "function Invoke-Deploy {\n"
            "    param([string]$Env)\n"
            "    # inner comment\n"
            "    function Nested-Helper { }\n"
            "}\n"
            "class DeployConfig {}\n"
        ))
        # SQL
        _write(repo / "sql" / "schema.sql", (
            "-- schema comment\n"
            "CREATE TABLE dbo.Orders (\n"
            "    OrderId UNIQUEIDENTIFIER PRIMARY KEY\n"
            ");\n"
            "CREATE OR REPLACE VIEW dbo.v_ActiveOrders AS SELECT * FROM dbo.Orders;\n"
            "CREATE PROCEDURE dbo.usp_SyncOrders AS BEGIN SELECT 1; END;\n"
        ))

    def test_static_import_and_secret_redline(self) -> None:
        pack_dir = ROOT / "src" / "aicli" / "pack"
        forbidden_files = ("secrets.dat", "keys.json", "creds.json")
        for py_file in pack_dir.rglob("*.py"):
            source = py_file.read_text(encoding="utf-8")
            for bad in forbidden_files:
                self.assertNotIn(bad, source, f"Forbidden filename '{bad}' in {py_file}")
            self.assertNotIn("redact_text", source, f"Must use chat.redact, not format.redact_text in {py_file}")
            tree = ast.parse(source, filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        parts = set(alias.name.split("."))
                        self.assertFalse(parts & {"secrets", "keys", "creds", "usage"})
                elif isinstance(node, ast.ImportFrom):
                    mod_parts = set((node.module or "").split("."))
                    names = {a.name for a in node.names}
                    self.assertFalse(mod_parts & {"secrets", "keys", "creds", "usage"})
                    self.assertFalse(names & {"secrets", "keys", "creds", "SecretStore", "UsageStore", "redact_text"})

    def test_blacklist_ignored_dirs_and_oversized_never_read(self) -> None:
        secret_files = [
            ".env",
            ".env.local",
            "cert.pfx",
            "private.pem",
            "server.key",
            "id_ed25519",
            "id_ed25519.pub",
            "secrets.json",
            "credentials.xml",
            "vault.dat",
        ]
        for fname in secret_files:
            self.assertTrue(is_sensitive_filename(fname), f"Should blacklist {fname}")
            _write(self.repo / fname, f"CANARY_SECRET_{fname}_999999999999")

        for ignored in (".git", "node_modules", "bin", "obj", "target", "dist", ".venv", "__pycache__", "packages", ".vs"):
            _write(self.repo / ignored / "junk.py", "def should_never_appear(): pass\n")

        # Oversized > 1 MB file
        big_file = self.repo / "data" / "huge.txt"
        big_file.parent.mkdir(parents=True, exist_ok=True)
        big_file.write_bytes(b"X" * (1_048_576 + 2048))

        read_paths: list[str] = []
        orig_read = pack_scanner._read_text_safe

        def spy_read(fp: str) -> tuple[bool, str]:
            read_paths.append(fp.replace("\\", "/"))
            return orig_read(fp)

        with mock.patch.object(pack_scanner, "_read_text_safe", side_effect=spy_read):
            scan = scan_repository(self.repo)

        self.assertEqual(scan.skipped_sensitive, len(secret_files))
        self.assertEqual(len(scan.oversized_files), 1)
        self.assertEqual(scan.oversized_files[0]["path"], "data/huge.txt")
        self.assertGreaterEqual(scan.skipped_ignored_dirs, 10)

        for rp in read_paths:
            base = rp.rsplit("/", 1)[-1]
            self.assertNotIn(base, secret_files, f"Blacklisted file was read: {rp}")
            self.assertNotIn("huge.txt", base, "Oversized file should never be read")
            for ignored in (".git", "node_modules", "bin", "obj", "target", "dist", ".venv", "__pycache__", "packages", ".vs"):
                self.assertNotIn(f"/{ignored}/", rp, f"Ignored dir file was read: {rp}")

        compiled = compile_context_pack(self.repo, budget=16000)
        self.assertNotIn("CANARY_SECRET_", compiled.markdown)
        self.assertNotIn("should_never_appear", compiled.markdown)
        self.assertIn("data/huge.txt", compiled.markdown)

    def test_symlink_is_skipped(self) -> None:
        outside = self.root / "outside_secret.py"
        _write(outside, "def outside_func(): pass\n")
        fake_link = self.repo / "linked_file.py"
        _write(fake_link, "def linked_should_skip(): pass\n")

        orig_fn = pack_scanner.is_symlink_or_junction

        def mock_is_link(path: str, entry: os.DirEntry[str] | None = None) -> bool:
            if path.endswith("linked_file.py"):
                return True
            return orig_fn(path, entry)

        with mock.patch.object(pack_scanner, "is_symlink_or_junction", side_effect=mock_is_link):
            scan = scan_repository(self.repo)

        self.assertEqual(scan.skipped_symlinks, 1)
        self.assertFalse(any(f.rel_path == "linked_file.py" for f in scan.files))

    def test_multilanguage_extraction_and_redaction(self) -> None:
        scan = scan_repository(self.repo)
        by_path = {f.rel_path: f for f in scan.files}

        # Python AST
        py = by_path["src/app.py"]
        self.assertTrue(py.is_entry)
        self.assertIn("Core app service", py.docstring)
        py_sigs = " | ".join(s.signature for s in py.symbols)
        self.assertIn("class AuthService", py_sigs)
        self.assertIn("AuthService.verify_token", py_sigs)
        self.assertNotIn("_internal", py_sigs)
        self.assertTrue(any("/api/health" in r for r in py.routes))

        # Redaction preserves UUID and masks secrets
        leaky = by_path["src/leaky_doc.py"]
        self.assertIn("550e8400-e29b-41d4-a716-446655440000", leaky.docstring)
        self.assertNotIn("sk-docsecret9876543210abcdef", leaky.docstring)

        # C#
        cs = by_path["src/OrderController.cs"]
        self.assertEqual(cs.namespaces, ["Sample.Api"])
        cs_names = {s.name for s in cs.symbols}
        self.assertIn("OrderController", cs_names)
        self.assertIn("GetOrder", cs_names)
        self.assertNotIn("Helper", cs_names)
        self.assertTrue(any("api/orders" in r for r in cs.routes))

        # TS
        ts = by_path["web/router.ts"]
        ts_names = {s.name for s in ts.symbols}
        self.assertTrue({"UserPayload", "UserService", "fetchUser", "registerRoutes", "computeHash"} <= ts_names)
        self.assertTrue(any("/api/users" in r for r in ts.routes))

        # JS
        js = by_path["web/panel.js"]
        js_names = {s.name for s in js.symbols}
        self.assertTrue({"renderPanel", "bindEvents"} <= js_names)

        # Rust
        rs = by_path["rust_mod/src/lib.rs"]
        rs_names = {s.name for s in rs.symbols}
        self.assertTrue({"Engine", "Mode", "run", "get_status"} <= rs_names)
        self.assertNotIn("private_helper", rs_names)
        self.assertTrue(any("/status" in r for r in rs.routes))

        # PowerShell (comment & nested func excluded)
        ps = by_path["scripts/Deploy-App.ps1"]
        ps_names = {s.name for s in ps.symbols}
        self.assertTrue({"Invoke-Deploy", "DeployConfig"} <= ps_names)
        self.assertNotIn("Should-Ignore", ps_names)
        self.assertNotIn("Nested-Helper", ps_names)

        # SQL
        sql = by_path["sql/schema.sql"]
        sql_names = {s.name for s in sql.symbols}
        self.assertTrue({"dbo.Orders", "dbo.v_ActiveOrders", "dbo.usp_SyncOrders"} <= sql_names)

        # Manifests & README
        manifest_kinds = {m.kind for m in scan.manifests}
        self.assertTrue(
            {"package.json", "pyproject.toml", "csproj", "Cargo.toml", "plugin.json", "web_manifest.json"}
            <= manifest_kinds
        )
        self.assertIn("SampleRepo", scan.readme_summary)

    def test_git_hotspot_args_and_graceful_degradation(self) -> None:
        fake_proc = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout='src/app.py\nsrc/app.py\n.env\nweb/router.ts\n"docs/\\344\\275\\277\\347\\224\\250\\350\\257\\264\\346\\230\\216.md"\n',
            stderr="",
        )
        with mock.patch("aicli.pack.git_hotspot.subprocess.run", return_value=fake_proc) as m_run:
            res = collect_git_hotspots(self.repo)
            self.assertTrue(res.available)
            self.assertEqual(res.counts, {"src/app.py": 2, "web/router.ts": 1, "docs/使用说明.md": 1})
            call_args, call_kwargs = m_run.call_args
            self.assertEqual(
                call_args[0],
                ["git", "-C", str(self.repo), "log", "--since=90.days", "--name-only", "--pretty=format:"],
            )
            self.assertFalse(call_kwargs["shell"])
            self.assertEqual(call_kwargs["timeout"], 10)
            if os.name == "nt":
                self.assertEqual(call_kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))

        # FileNotFoundError
        with mock.patch("aicli.pack.git_hotspot.subprocess.run", side_effect=FileNotFoundError):
            r_nf = collect_git_hotspots(self.repo)
            self.assertFalse(r_nf.available)
            self.assertEqual(r_nf.reason, "git_not_found")

        # Timeout
        with mock.patch(
            "aicli.pack.git_hotspot.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="git", timeout=10),
        ):
            r_to = collect_git_hotspots(self.repo)
            self.assertFalse(r_to.available)
            self.assertEqual(r_to.reason, "git_timeout")

        # Non-git repo
        not_repo = subprocess.CompletedProcess(args=[], returncode=128, stdout="", stderr="fatal: not a git repository")
        with mock.patch("aicli.pack.git_hotspot.subprocess.run", return_value=not_repo):
            r_ng = collect_git_hotspots(self.repo)
            self.assertFalse(r_ng.available)
            self.assertEqual(r_ng.reason, "not_a_git_repo")

    def test_token_estimation_budget_hard_cap_and_task_weighting(self) -> None:
        # CJK ≈ 1.5, ASCII ≈ 0.28
        self.assertEqual(estimate_tokens("你好世界"), 6)  # 4 * 1.5
        self.assertEqual(estimate_tokens("a" * 100), 28)  # 100 * 0.28

        # Tight and large budgets all strictly satisfy estimate_tokens(markdown) <= budget
        for budget in (500, 1200, 8000, 16000, 32000):
            res = compile_context_pack(self.repo, budget=budget)
            self.assertLessEqual(
                res.estimated_tokens,
                budget,
                f"Exceeded budget {budget}: got {res.estimated_tokens}",
            )
            self.assertEqual(res.estimated_tokens, estimate_tokens(res.markdown))

        with self.assertRaises(PackError):
            compile_context_pack(self.repo, budget=100)

        # --task promotes matching file
        focused = compile_context_pack(self.repo, budget=8000, task="OrderController Orders SQL")
        self.assertIn("任务命中", focused.markdown)
        self.assertLess(focused.markdown.find("OrderController.cs"), focused.markdown.find("panel.js"))

    def test_inject_preserves_outside_bytes_backup_and_rollback(self) -> None:
        # Test with UTF-8 BOM + CRLF + Chinese text
        orig_text = "\ufeff# 用户手写规则\r\n- 严禁改动此段。\r\n\r\n<!-- keep-me -->\r\n"
        claude_md = self.repo / "CLAUDE.md"
        orig_bytes = orig_text.encode("utf-8")
        claude_md.write_bytes(orig_bytes)

        # Dry-run must NOT touch file or create backup
        dry = inject_context_pack(self.paths, self.repo, targets=["claude"], budget=8000, dry_run=True)
        self.assertTrue(dry["ok"])
        self.assertFalse(dry["applied"])
        self.assertEqual(claude_md.read_bytes(), orig_bytes)
        self.assertEqual(list_pack_backups(self.paths, self.repo, target="claude"), [])
        self.assertIn("diff", dry)
        self.assertIn(PACK_MARKER_START, dry["diff"])

        # Commit inject (append mode)
        inj = inject_context_pack(self.paths, self.repo, targets=["claude"], budget=8000, yes=True)
        self.assertTrue(inj["ok"])
        self.assertTrue(inj["applied"])
        after_bytes = claude_md.read_bytes()
        self.assertTrue(after_bytes.startswith(orig_bytes), "Append must keep original bytes intact")
        self.assertIn(PACK_MARKER_START.encode("utf-8"), after_bytes)
        self.assertIn(PACK_MARKER_END.encode("utf-8"), after_bytes)

        # Backup stored under %LOCALAPPDATA%\AiCliConsole\backups\pack\
        backups = list_pack_backups(self.paths, self.repo, target="claude")
        self.assertEqual(len(backups), 1)
        self.assertTrue(str(backups[0].file_path).startswith(str(self.paths.pack_backups_dir)))
        self.assertEqual(backups[0].file_path.read_bytes(), orig_bytes)

        # Update existing managed block with surrounding handwritten bytes
        tail_bytes = "\r\n## 底部手写附录\r\n- 绝不丢失。\r\n".encode("utf-8")
        pre_update_bytes = after_bytes + tail_bytes
        claude_md.write_bytes(pre_update_bytes)
        inj2 = inject_context_pack(self.paths, self.repo, targets=["claude"], budget=8000, task="AuthService", yes=True)
        self.assertTrue(inj2["ok"])
        updated_bytes = claude_md.read_bytes()
        s_idx = updated_bytes.find(PACK_MARKER_START.encode("utf-8"))
        e_idx = updated_bytes.find(PACK_MARKER_END.encode("utf-8")) + len(PACK_MARKER_END.encode("utf-8"))
        old_s = pre_update_bytes.find(PACK_MARKER_START.encode("utf-8"))
        old_e = pre_update_bytes.find(PACK_MARKER_END.encode("utf-8")) + len(PACK_MARKER_END.encode("utf-8"))
        self.assertEqual(updated_bytes[:s_idx], pre_update_bytes[:old_s])
        self.assertEqual(updated_bytes[e_idx:], pre_update_bytes[old_e:])

        # Rollback to initial backup restores byte-exact original content
        rst = restore_pack_backup(self.paths, self.repo, "claude", backups[0].backup_id, yes=True)
        self.assertTrue(rst["ok"])
        self.assertEqual(claude_md.read_bytes(), orig_bytes)

        # Malformed markers must refuse modification
        with self.assertRaises(PackError):
            merge_context_pack_bytes(f"hi\n{PACK_MARKER_START}\nonly start".encode("utf-8"), f"{PACK_MARKER_START}\nx\n{PACK_MARKER_END}", claude_md)
        with self.assertRaises(PackError):
            merge_context_pack_bytes(f"{PACK_MARKER_END}\n{PACK_MARKER_START}".encode("utf-8"), f"{PACK_MARKER_START}\nx\n{PACK_MARKER_END}", claude_md)
        with self.assertRaises(PackError):
            merge_context_pack_bytes(f"{PACK_MARKER_START}\n{PACK_MARKER_START}\n{PACK_MARKER_END}\n{PACK_MARKER_END}".encode("utf-8"), f"{PACK_MARKER_START}\nx\n{PACK_MARKER_END}", claude_md)

    def test_cli_pack_commands_and_view(self) -> None:
        code, out, err = self._run_cli(["pack", "stats", str(self.repo), "--json"])
        self.assertEqual(code, 0, err)
        stats = json.loads(out)
        self.assertTrue(stats["ok"])
        self.assertGreater(stats["file_count"], 5)

        code, out, err = self._run_cli(["pack", "build", str(self.repo), "--budget", "8000", "--json"])
        self.assertEqual(code, 0, err)
        built = json.loads(out)
        self.assertTrue(built["ok"])
        self.assertLessEqual(built["estimated_tokens"], 8000)
        report_file = Path(built["report_path"])
        self.assertTrue(report_file.is_file())
        self.assertTrue(report_file.name.startswith("pack-"))
        self.assertTrue(str(report_file).startswith(str(self.paths.reports_dir)))

        code, out, err = self._run_cli(["pack", "view", "--repo", str(self.repo), "--budget", "8000", "--json"])
        self.assertEqual(code, 0, err)
        view = json.loads(out)
        self.assertTrue(view["has_repo"])
        self.assertGreaterEqual(len(view["recent_reports"]), 1)

        # Inject dry-run via CLI on missing files -> returns missing without creating
        code, out, err = self._run_cli(["pack", "inject", str(self.repo), "--targets", "claude,codex", "--dry-run", "--json"])
        self.assertEqual(code, 0, err)
        inj_prev = json.loads(out)
        self.assertTrue(inj_prev["ok"])
        self.assertFalse((self.repo / "CLAUDE.md").exists())
        self.assertFalse((self.repo / "AGENTS.md").exists())

    def test_pack_webui_hygiene_and_manifest_validation(self) -> None:
        pack_js = ROOT / "webui" / "views" / "pack.js"
        self.assertTrue(pack_js.is_file())
        text = pack_js.read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", text)
        self.assertNotIn("outerHTML", text)
        self.assertNotIn("document.write", text)
        self.assertIsNone(re.search(r"https?://", text))
        self.assertIn("ResizeObserver", text)
        self.assertIn('"theme"', text)
        for cmd_id in ("pack-build", "pack-inject", "pack-restore"):
            self.assertIn(cmd_id, text)

        wadehub_src = ROOT.parents[1] / "src"
        if wadehub_src.is_dir():
            sys.path.insert(0, str(wadehub_src))
            from wadehub.manifest import load_manifest_file

            manifest, errs = load_manifest_file(ROOT / "web_manifest.json")
            self.assertIsNotNone(manifest, f"Manifest errors: {errs}")
            self.assertEqual(errs, [])
            cmd_ids = {c["id"] for c in manifest["commands"]}
            self.assertIn("pack-restore", cmd_ids)
            pack_restore = next(c for c in manifest["commands"] if c["id"] == "pack-restore")
            self.assertFalse(pack_restore.get("menu", True))


if __name__ == "__main__":
    unittest.main()
