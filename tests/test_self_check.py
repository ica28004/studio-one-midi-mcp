"""Tests for self-check WAV analyzer, pure-stdlib PNG encoder, and window capture guards."""

from __future__ import annotations

import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import wave
import zlib

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from s1_mcp.self_check import (  # noqa: E402
    SelfCheckError,
    _matches_target_window,
    analyze_wav,
    capture_studio_one_window,
    compare_wavs,
    encode_png_rgb,
    inspect_studio_one_windows,
)

GUITAR_WAV = ROOT_DIR / "guitar.wav"
PART1_WAV = ROOT_DIR / "part1.wav"


def _write_pcm_wav(
    path: Path,
    *,
    rate: int = 8000,
    channels: int = 1,
    sampwidth: int = 2,
    duration_sec: float = 0.5,
    amplitude: float = 0.5,
) -> None:
    frames = int(rate * duration_sec)
    raw = bytearray()
    for i in range(frames):
        val = amplitude * math.sin(2.0 * math.pi * 440.0 * i / rate)
        for _ in range(channels):
            if sampwidth == 2:
                sample = max(-32768, min(32767, int(round(val * 32767))))
                raw.extend(struct.pack("<h", sample))
            elif sampwidth == 3:
                sample = max(-8388608, min(8388607, int(round(val * 8388607))))
                raw.extend(int(sample).to_bytes(3, "little", signed=True))
            else:
                raise ValueError("test helper only writes 16/24-bit")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(rate)
        wf.writeframes(bytes(raw))


class TestSelfCheckAudio(unittest.TestCase):
    def test_analyze_16bit_24bit_silent_and_clipping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav16 = root / "tone16.wav"
            wav24 = root / "tone24.wav"
            silent = root / "silent.wav"
            clipped = root / "clipped.wav"

            _write_pcm_wav(wav16, sampwidth=2, channels=2, amplitude=0.5)
            _write_pcm_wav(wav24, sampwidth=3, channels=1, amplitude=0.5)
            _write_pcm_wav(silent, sampwidth=2, channels=1, amplitude=0.0)
            _write_pcm_wav(clipped, sampwidth=2, channels=1, amplitude=1.0)

            r16 = analyze_wav(wav16)
            self.assertEqual(r16["sample_width_bits"], 16)
            self.assertEqual(r16["channels"], 2)
            self.assertFalse(r16["is_silent"])
            self.assertAlmostEqual(r16["peak_dbfs"], -6.02, delta=0.1)
            self.assertAlmostEqual(r16["rms_dbfs"], -9.03, delta=0.2)

            r24 = analyze_wav(wav24)
            self.assertEqual(r24["sample_width_bits"], 24)
            self.assertFalse(r24["is_silent"])
            self.assertAlmostEqual(r24["peak_dbfs"], -6.02, delta=0.1)

            rs = analyze_wav(silent)
            self.assertTrue(rs["is_silent"])
            self.assertEqual(rs["active_seconds"], 0)

            rc = analyze_wav(clipped)
            self.assertGreater(rc["clipping_samples"], 0)

            cmp_res = compare_wavs(wav16, wav24)
            self.assertTrue(cmp_res["diff"]["sample_rate_match"])
            self.assertFalse(cmp_res["diff"]["channels_match"])

    def test_real_workspace_guitar_wav(self) -> None:
        if not GUITAR_WAV.exists():
            self.skipTest("guitar.wav not present")
        res = analyze_wav(GUITAR_WAV)
        self.assertFalse(res["is_silent"])
        self.assertGreater(res["duration_sec"], 1.0)
        if PART1_WAV.exists():
            cmp_res = compare_wavs(GUITAR_WAV, PART1_WAV)
            self.assertIn("rms_diff_db", cmp_res["diff"])

    def test_missing_wav_raises(self) -> None:
        with self.assertRaises(SelfCheckError):
            analyze_wav("C:/tools/studio-one-midi-mcp/nonexistent_audio_check.wav")


class TestSelfCheckPngAndWindow(unittest.TestCase):
    def test_encode_png_rgb_roundtrip(self) -> None:
        rgb = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 255, 255, 255])  # 2x2 RGB
        png = encode_png_rgb(2, 2, rgb)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(png[12:16], b"IHDR")
        w, h = struct.unpack(">II", png[16:24])
        self.assertEqual((w, h), (2, 2))
        # Find IDAT and verify compressed scanlines decompress cleanly
        idx = png.index(b"IDAT")
        idat_len = struct.unpack(">I", png[idx - 4 : idx])[0]
        raw = zlib.decompress(png[idx + 4 : idx + 4 + idat_len])
        self.assertEqual(len(raw), (2 * 3 + 1) * 2)

    def test_inspect_windows_and_capture_path_guard(self) -> None:
        if sys.platform == "win32":
            info = inspect_studio_one_windows("Studio One")
            self.assertIn("running", info)
            self.assertIsInstance(info["windows"], list)

        with self.assertRaises(ValueError):
            capture_studio_one_window("C:/Windows/Temp/outside.png", allowed_roots=[ROOT_DIR])
        with self.assertRaises(ValueError):
            capture_studio_one_window(ROOT_DIR / "not_png.jpg", allowed_roots=[ROOT_DIR])

    def test_window_process_and_title_filter(self) -> None:
        self.assertTrue(_matches_target_window("Studio One - My Song", "Studio One.exe", "Studio One", "Studio One.exe"))
        self.assertFalse(_matches_target_window("Studio One MIDI Test - my...", "Antigravity.exe", "Studio One", "Studio One.exe"))
        self.assertTrue(_matches_target_window("Studio One - My Song", None, "Studio One", "Studio One.exe"))
        self.assertFalse(_matches_target_window("Studio One MIDI Test - my...", None, "Studio One", "Studio One.exe"))


if __name__ == "__main__":
    unittest.main()
