"""Tests for Layer 2 Studio One JS bridge client and safe installer."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import zipfile

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from s1_mcp.bridge import (  # noqa: E402
    BridgeError,
    StudioOneBridgeClient,
    file_url,
    read_json_strip_bom,
)
from s1_mcp.bridge_installer import (  # noqa: E402
    check_bridge_install_status,
    compute_device_build,
    install_bridge,
    plan_install,
    uninstall_bridge,
)


class TestBridgeHelpers(unittest.TestCase):
    def test_file_url_and_bom_reader(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            url = file_url(root, trailing_slash=True)
            self.assertTrue(url.startswith("file:///"))
            self.assertTrue(url.endswith("/"))
            self.assertNotIn("\\", url)

            p = root / "bom.json"
            p.write_text('\ufeff{"ok": true, "n": 42}\n', encoding="utf-8")
            self.assertEqual(read_json_strip_bom(p), {"ok": True, "n": 42})

            bad = root / "bad.json"
            bad.write_text("{broken", encoding="utf-8")
            self.assertIsNone(read_json_strip_bom(bad))
            self.assertIsNone(read_json_strip_bom(root / "missing.json"))


class TestBridgeClient(unittest.TestCase):
    def test_status_missing_loaded_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mbox = Path(tmp) / "mailbox"
            client = StudioOneBridgeClient(mbox)
            st0 = client.status()
            self.assertFalse(st0["loaded"])

            mbox.mkdir(parents=True)
            (mbox / "status.json").write_text(
                '\ufeff{"protocol": 1, "session": "abc"}', encoding="utf-8"
            )
            st1 = client.status()
            self.assertTrue(st1["loaded"])
            self.assertEqual(st1["session"], "abc")

            (mbox / "status.json").write_text(
                '\ufeff{"protocol": 1, "session": "abc", "closed": true}', encoding="utf-8"
            )
            st2 = client.status()
            self.assertFalse(st2["loaded"])

    def test_call_with_doorbell_and_bom_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mbox = Path(tmp) / "mailbox"
            mbox.mkdir(parents=True)
            (mbox / "status.json").write_text(
                '\ufeff{"protocol": 1, "session": "test-session"}', encoding="utf-8"
            )
            nudges = 0

            def _doorbell() -> None:
                nonlocal nudges
                nudges += 1
                req = read_json_strip_bom(mbox / "request.json")
                if not req:
                    return
                op = req["op"]
                if op == "fail_op":
                    resp = {"id": req["id"], "ok": False, "error": "boom"}
                else:
                    resp = {"id": req["id"], "ok": True, "result": {"echo_op": op, "args": req["args"]}}
                # Studio One Host.IO.createTextFile writes UTF-8 BOM.
                (mbox / "response.json").write_text(
                    "\ufeff" + json.dumps(resp), encoding="utf-8"
                )

            client = StudioOneBridgeClient(mbox, nudge_fn=_doorbell, poll_interval=0.005, renudge_interval=0.02)
            res = client.call("ping", {"x": 1}, timeout_sec=1.0)
            self.assertEqual(res, {"echo_op": "ping", "args": {"x": 1}})
            self.assertGreaterEqual(nudges, 1)

            with self.assertRaises(BridgeError) as ctx:
                client.call("fail_op", timeout_sec=1.0)
            self.assertIn("boom", str(ctx.exception))

            snap = client.live_inspect(timeout_sec=1.0)
            self.assertEqual(snap["errors"], {})
            self.assertEqual(snap["snapshot"]["tracks"]["echo_op"], "tracks")
            self.assertEqual(snap["snapshot"]["channels"]["echo_op"], "channels")

    def test_call_timeout_raises_bridge_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mbox = Path(tmp) / "mailbox"
            mbox.mkdir(parents=True)
            (mbox / "status.json").write_text('{"protocol": 1}', encoding="utf-8")
            client = StudioOneBridgeClient(mbox, poll_interval=0.01, renudge_interval=0.05)
            with self.assertRaises(BridgeError):
                client.call("ping", timeout_sec=0.06)


DEVICE_DIR = Path(__file__).resolve().parents[1] / "_oss_ref" / "studio-one-mcp" / "device"


@unittest.skipUnless(DEVICE_DIR.is_dir(), "studio-one-mcp がないので飛ばす(README の「入れ方」)")
class TestBridgeInstaller(unittest.TestCase):
    def test_dry_run_install_verify_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile = root / "Studio One 6"
            profile.mkdir()
            mailbox = root / "mailbox"

            dry = install_bridge(profile, mailbox, dry_run=True)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(len(dry["build"]), 12)
            self.assertFalse((profile / "User Devices" / "studio-one-mcp").exists())

            installed = install_bridge(profile, mailbox, allow_eval=False, dry_run=False)
            self.assertFalse(installed["dry_run"])
            self.assertTrue(installed["status"]["installed"])
            self.assertTrue(installed["status"]["current"])
            self.assertEqual(installed["status"]["stale"], [])
            self.assertEqual(installed["status"]["config"]["build"], compute_device_build())

            pkg_path = profile / "Extensions" / "studio-one-mcp.edittasks" / "scripts" / "studio-one-mcp.package"
            self.assertTrue(pkg_path.exists())
            with zipfile.ZipFile(pkg_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("McpEdit.js", names)
                self.assertIn("McpEditConfig.js", names)
                cfg_js = zf.read("McpEditConfig.js").decode("utf-8")
                self.assertIn(file_url(mailbox, trailing_slash=True), cfg_js)

            st = check_bridge_install_status(profile)
            self.assertTrue(st["current"])

            plan = plan_install(profile, mailbox)
            self.assertIn("BridgeConfig.js", plan["files"]["device"])

            removed = uninstall_bridge(profile)
            self.assertEqual(len(removed["removed"]), 2)
            self.assertFalse(check_bridge_install_status(profile)["installed"])


if __name__ == "__main__":
    unittest.main()
