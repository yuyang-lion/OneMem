"""Native distribution behavior without network or a global installation."""
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"src"))
import server

spec = importlib.util.spec_from_file_location("desktop_launcher", ROOT/"deploy/desktop/launcher.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


class DesktopTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        patch = mock.patch.dict(os.environ, {"MEMORY_DATA_DIR":tmp.name}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_setup_reuses_credentials_and_rejects_different_backend(self):
        launcher.save_settings(self.home, launcher.prepare_settings("sqlite"))
        config = launcher.settings_path()
        saved = config.read_bytes()
        self.assertNotIn(b"WEKNORA", saved)
        self.assertIsNone(launcher.prepare_settings("sqlite"))
        with self.assertRaises(ValueError):
            launcher.prepare_settings("weknora")
        self.assertEqual(config.read_bytes(),saved)
        self.assertNotIn("mmcp_", (self.home/"onemem-client.json").read_text(encoding="utf-8"))

    def test_weknora_setup_does_not_open_sqlite(self):
        with mock.patch.dict(sys.modules,{"sqlite3":None}), \
                mock.patch("getpass.getpass",return_value="example-test-key"), \
                mock.patch("builtins.input",side_effect=["https://example.invalid","active","archive","history"]):
            cfg = launcher.prepare_settings("weknora")
            launcher.save_settings(self.home,cfg)
        self.assertNotIn("MEMORY_DB_PATH",cfg)
        self.assertFalse(list(self.home.glob("*.db")))
        self.assertNotIn("example-test-key",(self.home/"onemem-client.json").read_text(encoding="utf-8"))

    def test_reject_unowned_installation(self):
        with self.assertRaises(ValueError):
            launcher.install_user(ROOT,self.home)

    def test_nonblocking_job_lock_and_release(self):
        path = self.home/"job.json"
        with server._generation_lock(path) as first:
            self.assertTrue(first)
            with server._generation_lock(path, blocking=False) as second:
                self.assertFalse(second)
        with server._generation_lock(path, blocking=False) as third:
            self.assertTrue(third)

    def test_gui_and_cli_share_remote_validation(self):
        fields = dict(URL="https://example.invalid/", KEY="example-key", KB_ID="active",
                      ARCHIVE_KB_ID="archive", HISTORY_KB_ID="history")
        with mock.patch.dict(sys.modules, {"sqlite3": None}):
            self.assertEqual(launcher.prepare_settings("weknora", fields)["WEKNORA_KB_ID"], "active")
            for changes in [dict(KEY=""), dict(KB_ID=""), dict(HISTORY_KB_ID="active"),
                            dict(URL="https://user@example.invalid"), dict(KEY="a\nb")]:
                with self.assertRaises(ValueError):
                    launcher.prepare_settings("weknora", {**fields, **changes})
        self.assertNotIn("WEKNORA_API_KEY", launcher.prepare_settings("sqlite", fields))

    @mock.patch("server.load_config", return_value={"WEKNORA_KB_ID": "active"})
    @mock.patch("server.api_request")
    def test_keyword_retry_stays_in_same_kb_and_reports_degradation(self, api, config):
        api.side_effect = [(500, "failed"), (200, {"data": [{"knowledge_id": "doc"}]})]
        with mock.patch.dict(sys.modules, {"sqlite3": None}):
            result = server.tool_search({"query": "demo"})
        self.assertEqual(result["search_mode"], "keyword")
        self.assertEqual(result["results"][0]["doc_id"], "doc")
        self.assertEqual(api.call_args_list[0].args[2], api.call_args_list[1].args[2])
        self.assertTrue(api.call_args.args[3]["disable_vector_match"])
        self.assertIn("warning", result)
        for status in (401, 403, 429, 500):
            api.reset_mock()
            api.side_effect = [(status, "error"), (503, "error")]
            with self.assertRaises(RuntimeError):
                server.tool_search({"query": "demo"})
            self.assertEqual(api.call_count, 2 if status == 500 else 1)
        api.reset_mock()
        api.side_effect = [(500, "error")]
        self.assertEqual(server.WeKnoraBackend(config.return_value).search("demo", 5), [])
        self.assertEqual(api.call_count, 1)

    def test_release_requires_exact_tag_and_all_verified_packages(self):
        import hashlib
        with mock.patch.object(sys, "path", [str(ROOT/"deploy/desktop"), *sys.path]):
            import collect
        source, output = self.home/"incoming", self.home/"release"
        tag = "v" + server.VERSION
        for target in collect.build.TARGETS:
            folder = source/("OneMem-" + target)
            folder.mkdir(parents=True)
            checks = []
            for ext in {"macos":[".pkg"], "linux":[".tar.gz",".deb"], "windows":["-Setup.exe"]}[target.split("-")[0]]:
                file = folder/("OneMem-" + server.VERSION + "-" + target + ext)
                file.write_bytes(b"fixture")
                checks.append(hashlib.sha256(b"fixture").hexdigest()+"  "+file.name)
            (folder/"SHA256SUMS").write_text("\n".join(checks))
        with self.assertRaises(ValueError):
            collect.collect(source, output, "v0.0.0")
        file.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            collect.collect(source, output, tag)
        file.write_bytes(b"fixture")
        collect.collect(source, output, tag)
        self.assertEqual(len((output/"SHA256SUMS").read_text().splitlines()), 8)
        (folder/"SHA256SUMS").write_text("")
        with self.assertRaises(ValueError):
            collect.collect(source, self.home/"missing", tag)

    def test_desktop_reuses_setup_without_prompting_for_a_mode(self):
        launcher.save_settings(self.home, launcher.prepare_settings("sqlite"))
        saved = launcher.settings_path().read_bytes()
        with mock.patch("builtins.input", side_effect=AssertionError), \
                mock.patch.object(server, "main", return_value=0) as start:
            self.assertEqual(launcher.main(["--desktop"]),0)
            start.assert_called_once_with(["--env-file", str(launcher.settings_path()), "--desktop"])
        self.assertEqual(launcher.settings_path().read_bytes(),saved)

    def test_desktop_first_run_prompts_for_backend_only(self):
        with mock.patch("builtins.input", return_value="1") as prompt, \
                mock.patch.object(server, "main", return_value=0) as start:
            launcher.main(["--desktop"])
            prompt.assert_called_once()
            start.assert_called_once_with(["--env-file", str(launcher.settings_path()), "--desktop"])
        self.assertIn(b"MEMORY_BACKEND=sqlite", launcher.settings_path().read_bytes())

    def test_stage_includes_connect_package_and_excludes_private_files(self):
        spec = importlib.util.spec_from_file_location("desktop_build", ROOT/"deploy/desktop/build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        app = self.home/"app"
        app.mkdir()
        with mock.patch.object(build, "copy_runtime"):
            build.stage(app, "linux-x64", self.home/"unused-runtime")
        for relative in build.package_files("onemem_connect"):
            self.assertEqual(
                (app/"src/onemem_connect"/relative).read_bytes(),
                (ROOT/"src/onemem_connect"/relative).read_bytes(),
            )
        self.assertFalse(list((app/"src").rglob("__pycache__")))
        self.assertFalse(list((app/"src").rglob("*.db")))
        self.assertFalse(list((app/"src").rglob(".env")))
        self.assertFalse(list((app/"src").rglob("*.pem")))

    def test_desktop_package_rule_rejects_credentials_and_test_stores(self):
        spec = importlib.util.spec_from_file_location("desktop_build", ROOT/"deploy/desktop/build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        fixture = self.home/"src/onemem_connect"
        (fixture/"__pycache__").mkdir(parents=True)
        (fixture/"__init__.py").write_text("", encoding="utf-8")
        (fixture/"future.py").write_text("", encoding="utf-8")
        (fixture/"__pycache__/future.cpython-312.pyc").write_bytes(b"cache")
        with mock.patch.object(build, "ROOT", self.home):
            self.assertEqual(build.package_files("onemem_connect"), ("__init__.py", "future.py"))
            for name in ("fixture.db", ".env", "credentials.pem"):
                path = fixture/name
                path.write_bytes(b"synthetic-only")
                with self.subTest(name=name), self.assertRaises(ValueError):
                    build.package_files("onemem_connect")
                path.unlink()
