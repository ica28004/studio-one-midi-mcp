"""End-to-end stdio JSON-RPC 2.0 smoke test for run_s1_mcp.py."""

import json
import os
from pathlib import Path
import subprocess
import sys
import math
import struct
import tempfile
import wave
import unittest

ROOT_DIR = Path(__file__).resolve().parents[1]
ENTRY_SCRIPT = ROOT_DIR / "run_s1_mcp.py"


class TestServerStdioE2E(unittest.TestCase):
    def test_stdio_initialize_list_and_call_tools(self) -> None:
        # 1秒のテスト音をその場で作る
        wav_dir = tempfile.TemporaryDirectory()
        self.addCleanup(wav_dir.cleanup)
        wav_path = Path(wav_dir.name) / "tone.wav"
        with wave.open(str(wav_path), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i * 0.35))) for i in range(8000)))
        if sys.platform != "win32":
            self.skipTest("WinMM backend is Windows only")

        requests = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "s1-mcp-test", "version": "0.1.0"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "s1_list_midi_ports", "arguments": {}},
            },
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "s1_transport", "arguments": {"action": "play"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "s1_bridge_status", "arguments": {}},
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "s1_analyze_wav",
                    "arguments": {"path": str(wav_path)},
                },
            },
        ]
        env = os.environ.copy()
        env.pop("S1_MCP_MIDI_PORT", None)
        env.pop("S1_MCP_CL_PORT", None)

        proc = subprocess.Popen(
            [sys.executable, str(ENTRY_SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
        )
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

        responses: dict[int, dict] = {}
        try:
            for req in requests:
                proc.stdin.write(json.dumps(req) + "\n")
                proc.stdin.flush()
                if "id" in req:
                    line = proc.stdout.readline()
                    self.assertTrue(line, msg="Server closed stdout before replying")
                    obj = json.loads(line)
                    responses[obj["id"]] = obj
        finally:
            proc.stdin.close()

        rc = proc.wait(timeout=10)
        stderr_out = proc.stderr.read()
        proc.stdout.close()
        proc.stderr.close()
        self.assertEqual(rc, 0, msg=f"stderr={stderr_out}")
        self.assertEqual(stderr_out.strip(), "", msg=f"unexpected stderr={stderr_out}")

        init_res = responses[1]["result"]
        self.assertEqual(init_res["serverInfo"]["name"], "studio-one-midi")

        tool_names = {tool["name"] for tool in responses[2]["result"]["tools"]}
        expected_tools = {
            "s1_list_midi_ports",
            "s1_connect",
            "s1_disconnect",
            "s1_transport",
            "s1_set_fader",
            "s1_strip_button",
            "s1_pan",
            "s1_bank",
            "s1_function_key",
            "s1_send_cc",
            "s1_trigger_control_link",
            "s1_bridge_status",
            "s1_bridge_call",
            "s1_live_inspect",
            "s1_song_inspect",
            "s1_song_set_mixer",
            "s1_song_import_midi",
            "s1_song_edit_notes",
            "s1_self_check_midi",
            "s1_analyze_wav",
            "s1_inspect_window",
        }
        self.assertEqual(len(expected_tools), 21)
        self.assertEqual(tool_names, expected_tools)

        list_payload = responses[3]["result"]["structuredContent"]
        self.assertTrue(list_payload["ok"])
        self.assertIsNone(list_payload["connected_port"])
        self.assertEqual(list_payload["connected_ports"], {"mcu": None, "control_link": None})
        self.assertIsInstance(list_payload["outputs"], list)

        play_payload = responses[4]["result"]["structuredContent"]
        self.assertFalse(play_payload["ok"])
        self.assertIn("Not connected", play_payload["error"])

        bridge_payload = responses[5]["result"]["structuredContent"]
        self.assertTrue(bridge_payload["ok"])
        self.assertIn("loaded", bridge_payload)

        wav_payload = responses[6]["result"]["structuredContent"]
        self.assertTrue(wav_payload["ok"])
        self.assertFalse(wav_payload["is_silent"])
        self.assertGreater(wav_payload["duration_sec"], 0.0)


if __name__ == "__main__":
    unittest.main()
