"""Manifest validation, real CLI manifest verification, and scaffold tests."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
HUB_SRC = Path(__file__).resolve().parents[1] / "src"
if str(HUB_SRC) not in sys.path:
    sys.path.insert(0, str(HUB_SRC))

from wadehub.manifest import compute_groups_with_fallback, load_manifest_file, validate_manifest
from wadehub.scaffold import generate_or_merge_manifest


class TestRealManifests(unittest.TestCase):
    def test_all_three_cli_manifests_valid(self) -> None:
        for tool_name, expected_id in [
            ("AiCliConsole", "aicli"),
            ("VaultJanitor", "vaultjanitor"),
            ("WorkIndex", "workindex"),
        ]:
            mpath = TOOLS_DIR / tool_name / "web_manifest.json"
            self.assertTrue(mpath.is_file(), f"Missing manifest: {mpath}")
            manifest, errors = load_manifest_file(mpath)
            self.assertEqual(errors, [], f"{tool_name} errors: {errors}")
            assert manifest is not None
            self.assertEqual(manifest["id"], expected_id)

    def test_security_flags_on_real_manifests(self) -> None:
        aicli, _ = load_manifest_file(TOOLS_DIR / "AiCliConsole" / "web_manifest.json")
        assert aicli is not None
        aicli_cmds = {c["id"]: c for c in aicli["commands"]}
        for secret_cmd in ("secrets-set", "secrets-delete", "secrets-import"):
            self.assertFalse(aicli_cmds[secret_cmd]["expose"], secret_cmd)
        for ch_cmd in ("creds-health-add", "creds-health-update"):
            pmap = {p["name"]: p for p in aicli_cmds[ch_cmd]["params"]}
            self.assertTrue(pmap["command"]["hidden"])
            self.assertTrue(pmap["path"]["hidden"])

        wi, _ = load_manifest_file(TOOLS_DIR / "WorkIndex" / "web_manifest.json")
        assert wi is not None
        wi_cmds = {c["id"]: c for c in wi["commands"]}
        self.assertNotIn("open", wi_cmds)
        self.assertTrue(wi_cmds["index"]["cancelable"])
        sched_params = {p["name"]: p for p in wi_cmds["schedule-install"]["params"]}
        self.assertTrue(sched_params["wi_cmd"]["hidden"])

        vj, _ = load_manifest_file(TOOLS_DIR / "VaultJanitor" / "web_manifest.json")
        assert vj is not None
        wf_ids = {w["id"] for w in vj["workflows"]}
        self.assertIn("vault-fix", wf_ids)
        self.assertIn("vault-intake", wf_ids)

    def test_menu_false_and_hide_form_rules(self) -> None:
        doc = {
            "schema_version": 1,
            "id": "demo",
            "name": "Demo",
            "package": "demo",
            "description": "demo",
            "groups": [{"id": "g", "label": "G", "commands": ["list", "add"]}],
            "commands": [
                {
                    "id": "list",
                    "argv": ["list"],
                    "label": "List",
                    "mode": "read",
                    "hide_form": True,
                    "view": "main",
                    "view_path": "webui/views/main.js",
                },
                {
                    "id": "add",
                    "argv": ["add"],
                    "label": "Add",
                    "mode": "write",
                    "menu": False,
                    "confirm": False,
                    "previewable": False,
                },
            ],
        }
        norm, errs = validate_manifest(doc)
        self.assertEqual(errs, [])
        assert norm is not None
        groups = compute_groups_with_fallback(norm)
        self.assertEqual(groups, [{"id": "g", "label": "G", "icon": None, "commands": ["list"]}])

        bad_hide = {
            "schema_version": 1,
            "id": "demo",
            "name": "Demo",
            "package": "demo",
            "description": "demo",
            "commands": [
                {"id": "w", "argv": ["w"], "label": "W", "mode": "write", "hide_form": True, "confirm": False, "previewable": False},
            ],
        }
        res_bad, errs_bad = validate_manifest(bad_hide)
        self.assertIsNone(res_bad)
        self.assertTrue(any("hide_form" in e for e in errs_bad))

    def test_manifest_validation_rejections(self) -> None:
        # Ambiguous confirm + previewable with both preview_args and commit_args empty
        bad_ambig = {
            "schema_version": 1,
            "id": "demo",
            "name": "Demo",
            "package": "demo",
            "description": "demo",
            "commands": [
                {
                    "id": "run",
                    "argv": ["run"],
                    "label": "Run",
                    "mode": "danger",
                    "confirm": True,
                    "previewable": True,
                    "preview_args": [],
                    "commit_args": [],
                }
            ],
        }
        res, errs = validate_manifest(bad_ambig)
        self.assertIsNone(res)
        self.assertTrue(any("preview_args" in e for e in errs))

        # Exposed type=path without path_root
        bad_path = {
            "schema_version": 1,
            "id": "demo",
            "name": "Demo",
            "package": "demo",
            "description": "demo",
            "commands": [
                {
                    "id": "readfile",
                    "argv": ["read"],
                    "label": "Read",
                    "mode": "read",
                    "params": [
                        {"name": "src", "kind": "positional", "position": 0, "type": "path"}
                    ],
                }
            ],
        }
        res2, errs2 = validate_manifest(bad_path)
        self.assertIsNone(res2)
        self.assertTrue(any("path_root" in e for e in errs2))

        # Broken group/workflow/options_from references
        bad_refs = {
            "schema_version": 1,
            "id": "demo",
            "name": "Demo",
            "package": "demo",
            "description": "demo",
            "groups": [{"id": "g", "label": "G", "commands": ["missing"]}],
            "workflows": [{"id": "w", "label": "W", "steps": [{"id": "s1", "command": "missing"}]}],
            "commands": [
                {
                    "id": "ok",
                    "argv": ["ok"],
                    "label": "OK",
                    "mode": "write",
                    "params": [
                        {
                            "name": "x",
                            "kind": "option",
                            "flag": "--x",
                            "type": "enum",
                            "options_from": {"command": "missing", "value_path": "id"},
                        }
                    ],
                }
            ],
        }
        res3, errs3 = validate_manifest(bad_refs)
        self.assertIsNone(res3)
        self.assertGreaterEqual(len(errs3), 3)

        # view_path escaping webui/views/
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            bad_view = {
                "schema_version": 1,
                "id": "demo",
                "name": "Demo",
                "package": "demo",
                "description": "demo",
                "commands": [
                    {
                        "id": "v",
                        "argv": ["v"],
                        "label": "V",
                        "mode": "read",
                        "view": "myview",
                        "view_path": "../../evil.js",
                    }
                ],
            }
            res4, errs4 = validate_manifest(bad_view, tool_dir=td)
            self.assertIsNone(res4)
            self.assertTrue(any("webui/views/" in e for e in errs4))

        # auto_run only allowed on read commands that declare a view
        bad_auto = {
            "schema_version": 1,
            "id": "demo",
            "name": "Demo",
            "package": "demo",
            "description": "demo",
            "commands": [
                {"id": "w", "argv": ["w"], "label": "W", "mode": "write", "auto_run": True},
            ],
        }
        res5, errs5 = validate_manifest(bad_auto)
        self.assertIsNone(res5)
        self.assertTrue(any("auto_run" in e for e in errs5))


    def test_manifest_malformed_params_report_errors_without_crashing(self) -> None:
        base = {
            "schema_version": 1,
            "id": "demo",
            "name": "Demo",
            "package": "demo",
            "description": "demo",
            "commands": [{"id": "ok", "argv": ["ok"], "label": "OK", "mode": "read"}],
        }
        mutators = [
            lambda m: m.update(
                {"workflows": [{"id": "w", "label": "W", "steps": [{"id": "s", "command": "ok", "params": "oops"}]}]}
            ),
            lambda m: m.update({"config_view": [{"command": "ok", "params": ["ab", "cd"]}]}),
            lambda m: m.update(
                {"workflows": [{"id": "w", "label": "W", "inputs": ["not-a-dict"], "steps": [{"id": "s", "command": "ok"}]}]}
            ),
            lambda m: m["commands"][0].update({"mode": []}),
            lambda m: m["commands"][0].update({"output": {}}),
            lambda m: m["commands"][0].update(
                {"params": [{"name": "x", "kind": "option", "flag": "--x", "type": []}]}
            ),
            lambda m: m.update({"log_files": [{"id": "l", "label": "L", "path": "x", "format": []}]}),
        ]
        for mutate in mutators:
            manifest = json.loads(json.dumps(base))
            mutate(manifest)
            res, errs = validate_manifest(manifest)
            self.assertIsNone(res)
            self.assertTrue(errs)


class TestScaffold(unittest.TestCase):
    def test_scaffold_real_cli_and_incremental_merge(self) -> None:
        draft, warnings = generate_or_merge_manifest(TOOLS_DIR / "WorkIndex")
        cmds = {tuple(c["argv"]): c for c in draft["commands"]}
        self.assertIn(("search",), cmds)
        self.assertIn(("schedule", "install"), cmds)
        self.assertEqual(cmds[("search",)]["mode"], "unverified")
        sched_params = {p["name"]: p for p in cmds[("schedule", "install")]["params"]}
        self.assertTrue(sched_params["wi_cmd"]["hidden"])
        # --json must be stripped (framework managed)
        search_flags = {p.get("flag") for p in cmds[("search",)]["params"]}
        self.assertNotIn("--json", search_flags)

        # Incremental merge keeps manual annotations and warns on removed command
        existing = {
            "schema_version": 1,
            "id": "workindex",
            "name": "自定义名称",
            "package": "workindex",
            "src_dir": "src",
            "description": "自定义描述",
            "commands": [
                {
                    "id": "my-search",
                    "argv": ["search"],
                    "label": "人工命名检索",
                    "mode": "read",
                    "output": "json",
                    "params": [
                        {"name": "query", "kind": "positional", "position": 0, "type": "string"}
                    ],
                },
                {
                    "id": "legacy-gone",
                    "argv": ["legacy"],
                    "label": "已移除命令",
                    "mode": "read",
                    "params": [],
                },
            ],
        }
        merged, merge_warnings = generate_or_merge_manifest(
            TOOLS_DIR / "WorkIndex", existing_manifest=existing
        )
        m_cmds = {c["id"]: c for c in merged["commands"]}
        self.assertEqual(m_cmds["my-search"]["label"], "人工命名检索")
        self.assertEqual(m_cmds["my-search"]["mode"], "read")
        # Removed command kept with warning
        self.assertIn("legacy-gone", m_cmds)
        self.assertTrue(any("legacy-gone" in w for w in merge_warnings))
        # Newly discovered command added as unverified
        self.assertEqual(m_cmds["schedule-install"]["mode"], "unverified")


if __name__ == "__main__":
    unittest.main()
