"""Tests for Layer 3 safe offline .song wrapper over studio-one-file."""

from __future__ import annotations

from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from s1_mcp.song_layer import (  # noqa: E402
    SongLayerError,
    song_edit_notes,
    song_import_midi,
    song_inspect,
    song_set_mixer,
)

DRUMS_MID = ROOT_DIR / "tests" / "fixtures" / "drums.mid"

_SONG_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Song xmlns:x="urn:presonus:x">
  <TempoMap x:id="tempoMap">
    <TempoMapSegment curveType="0" start="0" end="1.8e+200" tempo="0.5"/>
  </TempoMap>
  <TimeSignatureMap x:id="timeSignatureMap">
    <TimeSignatureMapSegment start="0" numerator="4" denominator="4" type="0"/>
  </TimeSignatureMap>
  <MediaTrack mediaType="Music" trackNumber="1" trackID="{A}" timeFormat="2" name="Drums">
    <List x:id="Events">
      <MusicPart length="64.0" name="Drums"/>
    </List>
  </MediaTrack>
  <MediaTrack mediaType="Audio" trackNumber="2" trackID="{B}" timeFormat="2" mute="0" name="Guitar">
  </MediaTrack>
</Song>
"""

_AUDIOMIXER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<AudioMixer>
  <AudioSynthChannel gain="1" pan="0.5" name="Channel01" label="Drums" mute="0"/>
  <AudioTrackChannel gain="0.5" pan="0.25" name="Channel02" label="Guitar" mute="0"/>
</AudioMixer>
"""


def _member(key: str, value_bytes: bytes) -> bytes:
    return b"i" + bytes([len(key)]) + key.encode() + value_bytes


def _vint(v: int) -> bytes:
    if -128 <= v <= 127:
        return b"i" + struct.pack(">b", v)
    if 0 <= v <= 255:
        return b"U" + struct.pack(">B", v)
    return b"I" + struct.pack(">h", v)


def _vdouble(v: float) -> bytes:
    return b"D" + struct.pack(">d", v)


def _note(start: float, pitch: int, note_id: int, length: float, velocity: float) -> bytes:
    return (
        b"{"
        + _member("start", _vdouble(start))
        + _member("pitch", _vint(pitch))
        + _member("noteId", _vint(note_id))
        + _member("length", _vdouble(length))
        + _member("velocity", _vdouble(velocity))
        + b"}"
    )


def _note_no_start(pitch: int, note_id: int, length: float, velocity: float) -> bytes:
    """Build a Studio One 6.6.4 beat-0 note dict that omits the 'start' key."""
    return (
        b"{"
        + _member("pitch", _vint(pitch))
        + _member("noteId", _vint(note_id))
        + _member("length", _vdouble(length))
        + _member("velocity", _vdouble(velocity))
        + b"}"
    )


def _make_synthetic_song(path: Path, *, include_startless_beat0: bool = False) -> None:
    events = (
        _note_no_start(36, 1, 0.25, 0.9) + _note(1.0, 38, 2, 0.25, 0.85)
        if include_startless_beat0
        else _note(0.0, 36, 1, 0.25, 0.9)
    )
    musicx = (
        b"{"
        + _member("timeFormat", _vint(2))
        + _member("events", b"[" + events + b"]")
        + _member("envelopes", b"[]")
        + b"}"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Song/song.xml", _SONG_XML)
        zf.writestr("Devices/audiomixer.xml", _AUDIOMIXER_XML)
        zf.writestr("Performances/Drums/Drums(0).musicx", musicx)


SONGFILE_DIR = ROOT_DIR / "_oss_ref" / "studio-one-file"


@unittest.skipUnless(SONGFILE_DIR.is_dir(), "studio-one-file がないので飛ばす(README の「入れ方」)")
class TestSongLayer(unittest.TestCase):
    def test_inspect_and_non_destructive_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "base.song"
            _make_synthetic_song(src)
            src_bytes_before = src.read_bytes()

            info = song_inspect(str(src))
            self.assertEqual(len(info["tracks"]), 2)
            self.assertEqual(len(info["performances"]), 1)
            self.assertEqual(info["performances"][0]["notes"], 1)
            self.assertEqual(len(info["channels"]), 2)

            # Reject in-place overwrite
            with self.assertRaises(ValueError):
                song_set_mixer(str(src), str(src), [{"label": "Guitar", "gain_db": -6.0}])

            # Dry-run mixer edit
            mixed_path = root / "mixed.song"
            dry = song_set_mixer(
                str(src),
                str(mixed_path),
                [{"label": "Guitar", "gain_db": -6.0, "pan": 0.75}],
                dry_run=True,
            )
            self.assertEqual(dry["planned_entries"], ["Devices/audiomixer.xml"])
            self.assertFalse(mixed_path.exists())

            # Real mixer edit to NEW copy + CRC verification
            res_mix = song_set_mixer(
                str(src),
                str(mixed_path),
                [{"label": "Guitar", "gain_db": -6.0, "pan": 0.75}],
                dry_run=False,
            )
            self.assertTrue(mixed_path.exists())
            self.assertTrue(res_mix["verified"]["only_intended_changed"])
            self.assertEqual(src.read_bytes(), src_bytes_before)

            # Refuse overwriting existing dest
            with self.assertRaises(SongLayerError):
                song_set_mixer(str(src), str(mixed_path), [{"label": "Guitar", "gain_db": -3.0}])

            # Edit notes on NEW copy
            edited_path = root / "edited_notes.song"
            res_notes = song_edit_notes(
                str(src),
                str(edited_path),
                0,
                [{"op": "add_note", "start": 1.0, "pitch": 38, "length": 0.25, "velocity": 0.85}],
            )
            self.assertEqual(res_notes["notes_before"], 1)
            self.assertEqual(res_notes["notes_after"], 2)
            self.assertTrue(res_notes["verified"]["only_intended_changed"])

            # Import real workspace drums.mid into NEW copy
            imported_path = root / "imported_drums.song"
            res_imp = song_import_midi(
                str(src),
                str(imported_path),
                str(DRUMS_MID),
                {"0": 0},
                mode="replace",
            )
            self.assertTrue(res_imp["verified"]["only_intended_changed"])
            imp_info = song_inspect(str(imported_path))
            self.assertGreater(imp_info["performances"][0]["notes"], 1)

    def test_664_startless_beat0_notes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "s1_664.song"
            _make_synthetic_song(src, include_startless_beat0=True)

            info = song_inspect(str(src))
            self.assertEqual(info["performances"][0]["notes"], 2)

            edited = root / "s1_664_edited.song"
            res_edit = song_edit_notes(
                str(src),
                str(edited),
                0,
                [{"op": "add_note", "start": 2.0, "pitch": 42, "length": 0.25, "velocity": 0.8}],
            )
            self.assertEqual(res_edit["notes_before"], 2)
            self.assertEqual(res_edit["notes_after"], 3)
            self.assertTrue(res_edit["verified"]["only_intended_changed"])

            imported = root / "s1_664_imported.song"
            res_imp = song_import_midi(
                str(src),
                str(imported),
                str(DRUMS_MID),
                {"0": 0},
                mode="replace",
            )
            self.assertTrue(res_imp["verified"]["only_intended_changed"])
            imp_info = song_inspect(str(imported))
            self.assertEqual(imp_info["performances"][0]["notes"], res_imp["imported"][0]["notes"])


if __name__ == "__main__":
    unittest.main()
