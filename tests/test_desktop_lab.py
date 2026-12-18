"""The macOS development-only lab must stay separate from the regular console."""
from contextlib import ExitStack
import importlib.util
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from test_connect_integration import ConsoleClient
import onemem_console


spec = importlib.util.spec_from_file_location(
    "desktop_lab", Path(__file__).resolve().parents[1] / "deploy/desktop/lab/entry.py")
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)


def browser(url):
    link = urlsplit(url)
    assert link.hostname == "127.0.0.1"
    return ConsoleClient(link.port, link.fragment)


class DesktopLabTests(unittest.TestCase):
    def test_requires_injected_launcher_and_csrf_and_no_project_lock(self):
        host = SimpleNamespace(app=SimpleNamespace(local=True, bound=None), expires=123)
        mode = {"mode": "lab"}
        picker = onemem_console.Desktop("desktop.example")
        with self.assertRaises(ValueError):
            picker.select(host, mode, picker.csrf.encode())
        picker.lab = Mock()
        with self.assertRaises(PermissionError):
            picker.select(host, mode, b"wrong")
        host.app.bound = "project"
        with self.assertRaises(ValueError):
            picker.select(host, mode, picker.csrf.encode())
        picker.lab.assert_not_called()
        host.app.bound = None
        picker.select(host, mode, picker.csrf.encode())
        picker.lab.assert_called_once_with(True, 123)

    def test_both_backends_pair_only_with_their_isolated_host(self):
        for local in (True, False):
            with self.subTest(local=local), ExitStack() as stack:
                stack.enter_context(patch("server.api_request", side_effect=AssertionError))
                session = lab.Lab(stack)
                expires = time.monotonic() + 120
                links = session(local, expires)
                self.assertEqual(session(local, expires), links)
                owner, client = browser(links["owner"]), browser(links["client"])
                self.assertNotEqual(owner.port, client.port)
                self.assertEqual(owner.session().data["local"], local)
                self.assertEqual(ConsoleClient(owner.port, client.token).session().status, 401)
                self.assertEqual(owner.call("memories").status, 403)
                cfg = client.expect("client_session")
                self.assertFalse(cfg["persistent_config_supported"])
                client.csrf = cfg["csrf"]
                self.assertEqual(client.call("client_preview_config").status, 403)
                origin = cfg["lab_origin"]
                self.assertNotEqual(client.call("client_discover", {"url":"https://other.invalid"}).status, 200)
                identity = client.expect("client_discover", {"url":origin})["host"]["installation_id"]
                self.assertEqual(identity, owner.expect("connect_host")["installation_id"])
                pairing = client.expect("client_pair", dict(
                    url=origin, expected_installation_id=identity, device_label="手测设备"))
                code = dict(user_code=pairing["user_code"])
                lookup = owner.expect("connect_lookup_pairing", code)
                owner.expect("connect_decide_pairing", dict(
                    code, decision="approve", request_id=pairing["request_id"], expected_epoch=lookup["epoch"]))
                self.assertEqual(client.expect("client_poll_pairing")["active_grants"], 0)
                app = {"client": "codex"}
                request = client.expect("client_request_grant", app)
                args = dict(request_id=request["request_id"], duration_hours=1)
                preview = owner.expect("connect_preview_grant", args)
                item = next(x for x in preview["available_items"] if x["text"] == "先给结论，再列风险。")
                args["item_ids"] = [item["item_id"]]
                selected = owner.expect("connect_preview_grant", args)
                owner.expect("connect_decide_grant", dict(
                    args, decision="approve", expected_epoch=selected["epoch"],
                    manifest_version=selected["manifest_version"], preview_version=selected["preview_version"]))
                grant = client.expect("client_poll_grant", dict(request_id=request["request_id"]))
                result = client.expect("client_trial", app)
                self.assertEqual([i["text"] for i in result["items"]], [item["text"]])
                devices = owner.expect("connect_devices")["devices"]
                detail = owner.expect("connect_device", dict(device_id=devices[0]["device_id"]))
                owner.expect("connect_revoke", dict(object_type="grant", object_id=grant["grant_id"],
                             epoch=detail["epoch"], request_id="op-test-lab-revoke"))
                revoked = client.call("client_trial", app)
                self.assertEqual(revoked.status, 409)
                self.assertNotIn(item["text"], str(revoked.data))
