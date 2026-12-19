"""Tests for dual-port (MCU + Control Link) MCP server routing."""

import os
from pathlib import Path
import sys
import unittest
from unittest import mock

import anyio

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from s1_mcp.midi_backend import MidiBackend, MidiBackendError, resolve_port_index  # noqa: E402
from s1_mcp.server import create_server  # noqa: E402


class FakeBackend(MidiBackend):
    def __init__(self) -> None:
        self._port: str | None = None
        self.sent: list[tuple[int, int, int]] = []
        self.outputs = ["Microsoft GS Wavetable Synth", "S1-MCP", "S1-CL"]
        self.inputs = ["S1-MCP", "S1-CL"]

    @property
    def connected_port(self) -> str | None:
        return self._port

    def list_output_ports(self) -> list[str]:
        return list(self.outputs)

    def list_input_ports(self) -> list[str]:
        return list(self.inputs)

    def open_output(self, port_name: str, *, allow_unsafe_synth: bool = False) -> str:
        _, resolved = resolve_port_index(
            self.outputs, port_name, allow_unsafe_synth=allow_unsafe_synth
        )
        self._port = resolved
        return resolved

    def send_short(self, status: int, data1: int, data2: int = 0) -> None:
        if self._port is None:
            raise MidiBackendError("Not connected")
        self.sent.append((status, data1, data2))

    def close(self) -> None:
        self._port = None


def _call(server, name: str, arguments: dict | None = None) -> dict:
    res = anyio.run(server.call_tool, name, arguments or {})
    assert res.structured_content is not None
    return res.structured_content


class TestDualPortServer(unittest.TestCase):
    def setUp(self) -> None:
        self.mcu_backend = FakeBackend()
        self.cl_backend = FakeBackend()
        self.server, self.mcu_ctrl, self.cl_ctrl = create_server(
            backend=self.mcu_backend,
            cl_backend=self.cl_backend,
        )

    def test_simultaneous_mcu_and_control_link_ports(self) -> None:
        r1 = _call(self.server, "s1_connect", {"port_name": "S1-MCP", "target": "mcu"})
        self.assertTrue(r1["ok"])
        r2 = _call(self.server, "s1_connect", {"port_name": "S1-CL", "target": "control_link"})
        self.assertTrue(r2["ok"])
        self.assertEqual(
            r2["connected_ports"],
            {"mcu": "S1-MCP", "control_link": "S1-CL"},
        )

        self.assertTrue(_call(self.server, "s1_function_key", {"key": 3})["ok"])
        self.assertTrue(
            _call(
                self.server,
                "s1_trigger_control_link",
                {"cc": 20, "channel": 1, "mode": "on"},
            )["ok"]
        )

        self.assertEqual(self.mcu_backend.sent, [(0x90, 56, 127), (0x90, 56, 0)])
        self.assertEqual(self.cl_backend.sent, [(0xB0, 20, 127)])

        d1 = _call(self.server, "s1_disconnect", {"target": "control_link"})
        self.assertTrue(d1["ok"])
        self.assertEqual(self.mcu_backend.connected_port, "S1-MCP")
        self.assertIsNone(self.cl_backend.connected_port)

        d2 = _call(self.server, "s1_disconnect", {"target": "all"})
        self.assertTrue(d2["ok"])
        self.assertIsNone(self.mcu_backend.connected_port)

    def test_env_auto_connect_dual_port(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"S1_MCP_MIDI_PORT": "S1-MCP", "S1_MCP_CL_PORT": "S1-CL"},
            clear=False,
        ):
            r_play = _call(self.server, "s1_transport", {"action": "stop"})
            r_cc = _call(
                self.server,
                "s1_trigger_control_link",
                {"cc": 20, "channel": 1, "mode": "pulse"},
            )
        self.assertTrue(r_play["ok"])
        self.assertEqual(r_play["port"], "S1-MCP")
        self.assertTrue(r_cc["ok"])
        self.assertEqual(r_cc["port"], "S1-CL")
        self.assertEqual(self.mcu_backend.sent, [(0x90, 93, 127), (0x90, 93, 0)])
        self.assertEqual(self.cl_backend.sent, [(0xB0, 20, 127), (0xB0, 20, 0)])

    def test_single_port_fallback_when_cl_unset(self) -> None:
        clean_env = os.environ.copy()
        clean_env.pop("S1_MCP_CL_PORT", None)
        clean_env["S1_MCP_MIDI_PORT"] = "S1-MCP"
        with mock.patch.dict(os.environ, clean_env, clear=True):
            r_cc = _call(self.server, "s1_send_cc", {"cc": 20, "value": 127})
        self.assertTrue(r_cc["ok"])
        self.assertEqual(r_cc["port"], "S1-MCP")
        self.assertEqual(self.mcu_backend.sent, [(0xB0, 20, 127)])
        self.assertEqual(self.cl_backend.sent, [])


if __name__ == "__main__":
    unittest.main()
