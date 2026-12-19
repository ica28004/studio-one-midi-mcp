"""Unit tests for Mackie Control & Control Link message generation."""

from pathlib import Path
import sys
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from s1_mcp.mcu import StudioOneController  # noqa: E402
from s1_mcp.midi_backend import MidiBackend, MidiBackendError  # noqa: E402


class FakeMidiBackend(MidiBackend):
    def __init__(self) -> None:
        self._port: str | None = None
        self.sent: list[tuple[int, int, int]] = []
        self.outputs = ["S1-MCP", "Microsoft GS Wavetable Synth"]
        self.inputs = ["S1-MCP"]

    @property
    def connected_port(self) -> str | None:
        return self._port

    def list_output_ports(self) -> list[str]:
        return list(self.outputs)

    def list_input_ports(self) -> list[str]:
        return list(self.inputs)

    def open_output(self, port_name: str, *, allow_unsafe_synth: bool = False) -> str:
        self._port = port_name
        return port_name

    def send_short(self, status: int, data1: int, data2: int = 0) -> None:
        if self._port is None:
            raise MidiBackendError("Not connected")
        self.sent.append((status, data1, data2))

    def close(self) -> None:
        self._port = None


class TestStudioOneController(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = FakeMidiBackend()
        self.sleeps: list[float] = []
        self.ctrl = StudioOneController(
            self.backend, pulse_sec=0.01, sleep_fn=self.sleeps.append
        )
        self.ctrl.connect("S1-MCP")

    def test_transport_actions(self) -> None:
        expected = {
            "cycle": 86,
            "rewind": 91,
            "fast_forward": 92,
            "stop": 93,
            "play": 94,
            "record": 95,
            "save": 98,
            "redo": 101,
            "undo": 110,
        }
        for action, note in expected.items():
            self.backend.sent.clear()
            res = self.ctrl.transport(action)
            self.assertEqual(res, {"action": action, "note": note})
            self.assertEqual(self.backend.sent, [(0x90, note, 127), (0x90, note, 0)])

    def test_set_fader_boundaries_and_master(self) -> None:
        self.ctrl.set_fader(1, 0)
        self.ctrl.set_fader(1, 100)
        self.ctrl.set_fader(8, 50)
        self.ctrl.set_fader("master", 100)
        self.assertEqual(
            self.backend.sent,
            [
                (0xE0, 0, 0),
                (0xE0, 0x7F, 0x7F),
                (0xE7, 0x00, 0x40),  # round(0.5 * 16383) = 8192 = (0x40 << 7) | 0x00
                (0xE8, 0x7F, 0x7F),
            ],
        )

    def test_strip_buttons(self) -> None:
        self.ctrl.strip_button(1, "rec_arm")
        self.ctrl.strip_button(8, "solo")
        self.ctrl.strip_button(3, "mute")
        self.ctrl.strip_button(2, "select")
        self.assertEqual(
            self.backend.sent,
            [
                (0x90, 0, 127),
                (0x90, 0, 0),
                (0x90, 15, 127),
                (0x90, 15, 0),
                (0x90, 18, 127),
                (0x90, 18, 0),
                (0x90, 25, 127),
                (0x90, 25, 0),
            ],
        )

    def test_pan_mcu_sign_magnitude(self) -> None:
        res_zero = self.ctrl.pan(1, 0)
        self.assertFalse(res_zero["sent"])
        self.assertEqual(self.backend.sent, [])

        self.ctrl.pan(1, 1)
        self.ctrl.pan(2, 63)
        self.ctrl.pan(3, -1)
        self.ctrl.pan(8, -63)
        self.assertEqual(
            self.backend.sent,
            [
                (0xB0, 16, 1),
                (0xB0, 17, 63),
                (0xB0, 18, 65),
                (0xB0, 23, 127),
            ],
        )

    def test_bank_and_control_link(self) -> None:
        self.ctrl.bank("bank_left")
        self.ctrl.bank("bank_right")
        self.ctrl.function_key(1)
        self.ctrl.function_key(8)
        self.ctrl.send_cc(20, 64, channel=2)
        self.ctrl.trigger_control_link(21, channel=16)
        self.ctrl.trigger_control_link(22, channel=1, mode="on")
        self.ctrl.trigger_control_link(22, channel=1, mode="off")
        self.assertEqual(
            self.backend.sent,
            [
                (0x90, 46, 127),
                (0x90, 46, 0),
                (0x90, 47, 127),
                (0x90, 47, 0),
                (0x90, 54, 127),
                (0x90, 54, 0),
                (0x90, 61, 127),
                (0x90, 61, 0),
                (0xB1, 20, 64),
                (0xBF, 21, 127),
                (0xBF, 21, 0),
                (0xB0, 22, 127),
                (0xB0, 22, 0),
            ],
        )

    def test_invalid_inputs_raise_value_error(self) -> None:
        bad_calls = [
            lambda: self.ctrl.transport("explode"),
            lambda: self.ctrl.set_fader(0, 50),
            lambda: self.ctrl.set_fader(9, 50),
            lambda: self.ctrl.set_fader(True, 50),
            lambda: self.ctrl.set_fader(1, -0.1),
            lambda: self.ctrl.set_fader(1, 100.1),
            lambda: self.ctrl.set_fader(1, float("nan")),
            lambda: self.ctrl.strip_button(0, "mute"),
            lambda: self.ctrl.strip_button(1, "other"),
            lambda: self.ctrl.pan(1, -64),
            lambda: self.ctrl.pan(1, 64),
            lambda: self.ctrl.bank("up"),
            lambda: self.ctrl.function_key(0),
            lambda: self.ctrl.function_key(9),
            lambda: self.ctrl.function_key(True),
            lambda: self.ctrl.trigger_control_link(20, mode="hold"),
            lambda: self.ctrl.send_cc(128, 0),
            lambda: self.ctrl.send_cc(0, 128),
            lambda: self.ctrl.send_cc(0, 0, channel=17),
        ]
        for fn in bad_calls:
            with self.assertRaises(ValueError):
                fn()


if __name__ == "__main__":
    unittest.main()
