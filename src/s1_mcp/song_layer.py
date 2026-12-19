"""Layer 3: Non-destructive offline .song inspection & editing wrapper over studio-one-file."""

from __future__ import annotations

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SONGFILE_ROOT = _REPO_ROOT / "_oss_ref" / "studio-one-file"
_PATCHED = False
_NOTE_REQUIRED_NO_START = {"pitch", "length", "velocity"}


class SongLayerError(Exception):
    """Raised when Layer 3 .song inspection or safe editing fails."""


def _apply_s1_664_compat_patch() -> None:
    """Teach studio-one-file that Studio One 6.6.4 omits 'start' on beat-0 notes."""
    global _PATCHED
    if _PATCHED:
        return

    import songfile
    from songfile import editing, mcp_tools, musicx, song, xformat

    def _compat_parse_musicx(data: bytes):
        doc = xformat.parse(data)
        if not isinstance(doc, dict) or "events" not in doc:
            raise xformat.XFormatError("musicx document has no 'events' member")
        notes = []
        others = []
        for event in doc["events"]:
            if isinstance(event, dict) and _NOTE_REQUIRED_NO_START.issubset(event.keys()):
                note_id = event.get("noteId")
                if note_id is None:
                    note_id = len(notes) + 1
                notes.append(
                    musicx.Note(
                        start=float(event.get("start", 0.0)),
                        pitch=event["pitch"],
                        note_id=note_id,
                        length=event["length"],
                        velocity=event["velocity"],
                    )
                )
            else:
                others.append(event)
        controllers = []
        for env in doc.get("envelopes", []):
            if isinstance(env, dict) and "identity" in env and "events" in env:
                points = [
                    musicx.EnvelopePoint(value=e["value"], start=e.get("start"))
                    for e in env["events"]
                    if isinstance(e, dict) and "value" in e
                ]
                controllers.append(
                    musicx.ControllerEnvelope(
                        identity=env["identity"],
                        title=env.get("title", ""),
                        points=points,
                    )
                )
        return musicx.MusicPerformance(
            time_format=doc.get("timeFormat"),
            notes=notes,
            envelopes=doc.get("envelopes", []),
            controller_envelopes=controllers,
            other_events=others,
        )

    def _compat_resort_notes(doc) -> None:
        events = doc["events"]
        notes = sorted(
            (e for e in events if editing._check_note(e)),
            key=lambda e: float(e.get("start", 0.0)),
        )
        it = iter(notes)
        doc["events"] = [next(it) if editing._check_note(e) else e for e in events]

    musicx.parse_musicx = _compat_parse_musicx
    song.parse_musicx = _compat_parse_musicx
    mcp_tools.parse_musicx = _compat_parse_musicx
    songfile.parse_musicx = _compat_parse_musicx
    editing._resort_notes = _compat_resort_notes
    _PATCHED = True


def _import_songfile():
    root_str = str(_SONGFILE_ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
    try:
        from songfile import XFormatError, mcp_tools
        _apply_s1_664_compat_patch()
    except Exception as exc:  # pragma: no cover - defensive import guard
        raise SongLayerError(f"Failed to import studio-one-file from {root_str}: {exc}") from exc
    return mcp_tools, XFormatError


def _validate_copy_paths(source: str, dest: str) -> tuple[str, str]:
    if not isinstance(source, str) or not source.strip():
        raise ValueError("source must be a non-empty .song path.")
    if not isinstance(dest, str) or not dest.strip():
        raise ValueError("dest must be a non-empty .song path.")
    src_path = Path(source)
    dst_path = Path(dest)
    if not src_path.exists():
        raise SongLayerError(f"Source .song file not found: {source}")
    if src_path.resolve() == dst_path.resolve():
        raise ValueError("dest must differ from source; in-place .song modification is refused.")
    return str(src_path), str(dst_path)


def song_inspect(path: str) -> dict[str, object]:
    """Inspect tracks, performances, and mixer channels of a .song file (read-only)."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path must be a non-empty .song path.")
    if not Path(path).exists():
        raise SongLayerError(f".song file not found: {path}")
    mcp_tools, XFormatError = _import_songfile()
    try:
        info = mcp_tools.inspect_song(path)
        mixer_info = mcp_tools.get_mixer(path)
    except (OSError, KeyError, ValueError, XFormatError) as exc:
        raise SongLayerError(f"Failed to inspect .song {path!r}: {exc}") from exc
    return {
        "path": info["path"],
        "size": info["size"],
        "entries": info["entries"],
        "tracks": info["tracks"],
        "performances": info["performances"],
        "channels": mixer_info["channels"],
    }


def song_set_mixer(
    source: str,
    dest: str,
    settings: list[dict[str, object]],
    *,
    dry_run: bool = False,
) -> dict[str, object]:
    """Apply mixer gain/pan settings and write a NEW .song copy with CRC verification."""
    src, dst = _validate_copy_paths(source, dest)
    if not isinstance(settings, list) or not settings:
        raise ValueError("settings must be a non-empty list.")
    mcp_tools, XFormatError = _import_songfile()
    try:
        return mcp_tools.set_mixer(src, dst, settings, dry_run=dry_run)
    except (OSError, KeyError, ValueError, FileExistsError, XFormatError) as exc:
        raise SongLayerError(f"song_set_mixer failed: {exc}") from exc


def song_import_midi(
    source: str,
    dest: str,
    midi_path: str,
    track_map: dict[str, object],
    *,
    mode: str = "replace",
) -> dict[str, object]:
    """Import a Standard MIDI File into a NEW .song copy with CRC verification."""
    src, dst = _validate_copy_paths(source, dest)
    if not isinstance(midi_path, str) or not midi_path.strip():
        raise ValueError("midi_path must be a non-empty path.")
    if not Path(midi_path).exists():
        raise SongLayerError(f"MIDI file not found: {midi_path}")
    if not isinstance(track_map, dict) or not track_map:
        raise ValueError("track_map must be a non-empty dict.")
    if mode not in ("replace", "merge", "append"):
        raise ValueError("mode must be 'replace', 'merge', or 'append'.")
    normalized_mode = "merge" if mode == "append" else mode
    mcp_tools, XFormatError = _import_songfile()
    try:
        return mcp_tools.import_midi(src, dst, midi_path, track_map, mode=normalized_mode)
    except (OSError, KeyError, ValueError, FileExistsError, XFormatError) as exc:
        raise SongLayerError(f"song_import_midi failed: {exc}") from exc


def song_edit_notes(
    source: str,
    dest: str,
    performance: int | str,
    operations: list[dict[str, object]],
) -> dict[str, object]:
    """Apply note/controller editing operations to a NEW .song copy with CRC verification."""
    src, dst = _validate_copy_paths(source, dest)
    if isinstance(performance, bool) or not isinstance(performance, (int, str)):
        raise ValueError("performance must be an integer index or string name.")
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations must be a non-empty list.")
    mcp_tools, XFormatError = _import_songfile()
    try:
        return mcp_tools.edit_song(src, dst, performance, operations)
    except (OSError, KeyError, ValueError, FileExistsError, XFormatError) as exc:
        raise SongLayerError(f"song_edit_notes failed: {exc}") from exc
