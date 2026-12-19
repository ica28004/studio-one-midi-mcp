"""Tests for MIDI port resolution, message packing, and WinMM backend."""

from pathlib import Path
import sys
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from s1_mcp.midi_backend import (  # noqa: E402
    MidiPortError,
    WinMMBackend,
    pack_short_msg,
    resolve_port_index,
)


class TestPortResolution(unittest.TestCase):
    SAMPLE_PORTS = [
        "Microsoft GS Wavetable Synth",
        "AudioBox iTwo MIDI Out",
        "S1-MCP",
        "S1-MCP 2",
    ]

    def test_exact_match_case_insensitive_beats_substring(self) -> None:
        idx, name = resolve_port_index(self.SAMPLE_PORTS, "s1-mcp")
        self.assertEqual((idx, name), (2, "S1-MCP"))

    def test_unique_substring_match(self) -> None:
        idx, name = resolve_port_index(self.SAMPLE_PORTS, "audiobox")
        self.assertEqual((idx, name), (1, "AudioBox iTwo MIDI Out"))

    def test_ambiguous_substring_raises(self) -> None:
        with self.assertRaises(MidiPortError):
            resolve_port_index(self.SAMPLE_PORTS, "MCP")

    def test_not_found_raises(self) -> None:
        with self.assertRaises(MidiPortError):
            resolve_port_index(self.SAMPLE_PORTS, "loopMIDI Port")

    def test_empty_target_raises(self) -> None:
        with self.assertRaises(MidiPortError):
            resolve_port_index(self.SAMPLE_PORTS, "   ")

    def test_unsafe_builtin_synth_blocked_by_default(self) -> None:
        with self.assertRaises(MidiPortError):
            resolve_port_index(self.SAMPLE_PORTS, "Microsoft GS Wavetable Synth")

    def test_unsafe_builtin_synth_allowed_when_opted_in(self) -> None:
        idx, name = resolve_port_index(
            self.SAMPLE_PORTS,
            "Microsoft GS Wavetable Synth",
            allow_unsafe_synth=True,
        )
        self.assertEqual((idx, name), (0, "Microsoft GS Wavetable Synth"))


class TestPackShortMsg(unittest.TestCase):
    def test_valid_boundary_messages(self) -> None:
        self.assertEqual(pack_short_msg(0x80, 0, 0), 0x00000080)
        self.assertEqual(pack_short_msg(0xEF, 127, 127), 0x007F7FEF)
        self.assertEqual(pack_short_msg(0x90, 94, 127), 0x007F5E90)

    def test_rejects_out_of_range_or_bool(self) -> None:
        for args in [
            (0x7F, 0, 0),
            (0xF0, 0, 0),
            (0x90, -1, 0),
            (0x90, 128, 0),
            (0x90, 60, 128),
            (0x90, True, 0),
        ]:
            with self.subTest(args=args):
                with self.assertRaises(ValueError):
                    pack_short_msg(*args)


class TestWinMMLiveEnumeration(unittest.TestCase):
    def test_list_ports_returns_strings(self) -> None:
        if sys.platform != "win32":
            self.skipTest("Windows only")
        with WinMMBackend() as backend:
            outputs = backend.list_output_ports()
            inputs = backend.list_input_ports()
            self.assertIsInstance(outputs, list)
            self.assertIsInstance(inputs, list)
            self.assertTrue(all(isinstance(p, str) for p in outputs))
            self.assertTrue(all(isinstance(p, str) for p in inputs))


if __name__ == "__main__":
    unittest.main()
