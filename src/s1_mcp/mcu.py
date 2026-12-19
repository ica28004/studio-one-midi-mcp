"""Mackie Control Universal (MCU) & Control Link MIDI command builder for Studio One."""

from __future__ import annotations

from collections.abc import Callable
import math
import threading
import time

from s1_mcp.midi_backend import MidiBackend

TRANSPORT_NOTES: dict[str, int] = {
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

STRIP_BUTTON_BASES: dict[str, int] = {
    "rec_arm": 0,
    "solo": 8,
    "mute": 16,
    "select": 24,
}

BANK_NOTES: dict[str, int] = {
    "bank_left": 46,
    "bank_right": 47,
    "channel_left": 48,
    "channel_right": 49,
}

FUNCTION_KEY_BASE = 54
VPOT_CC_BASE = 16
CONTROL_LINK_MODES = ("pulse", "on", "off")


def _require_int_range(value: int, low: int, high: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer, got {type(value).__name__}")
    if not (low <= value <= high):
        raise ValueError(f"{label} must be in {low}..{high}, got {value}")
    return value


class StudioOneController:
    """High-level MCU & Control Link MIDI controller over a MidiBackend."""

    def __init__(
        self,
        backend: MidiBackend,
        *,
        pulse_sec: float = 0.02,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if pulse_sec < 0:
            raise ValueError("pulse_sec must be non-negative.")
        self._backend = backend
        self._pulse_sec = pulse_sec
        self._sleep = sleep_fn
        self._lock = threading.Lock()

    @property
    def connected_port(self) -> str | None:
        return self._backend.connected_port

    def list_ports(self) -> dict[str, list[str]]:
        return {
            "outputs": self._backend.list_output_ports(),
            "inputs": self._backend.list_input_ports(),
        }

    def connect(self, port_name: str, *, allow_unsafe_synth: bool = False) -> str:
        with self._lock:
            return self._backend.open_output(port_name, allow_unsafe_synth=allow_unsafe_synth)

    def disconnect(self) -> None:
        with self._lock:
            self._backend.close()

    def close(self) -> None:
        self.disconnect()

    def _pulse_note(self, note: int, channel: int = 0) -> None:
        status = 0x90 | channel
        with self._lock:
            self._backend.send_short(status, note, 127)
            if self._pulse_sec > 0:
                self._sleep(self._pulse_sec)
            self._backend.send_short(status, note, 0)

    def transport(self, action: str) -> dict[str, object]:
        key = action.strip().lower() if isinstance(action, str) else ""
        if key not in TRANSPORT_NOTES:
            valid = ", ".join(sorted(TRANSPORT_NOTES))
            raise ValueError(f"Unknown transport action {action!r}. Valid: {valid}")
        note = TRANSPORT_NOTES[key]
        self._pulse_note(note)
        return {"action": key, "note": note}

    def set_fader(self, strip: int | str, level: float) -> dict[str, object]:
        if isinstance(strip, str):
            if strip.strip().lower() != "master":
                raise ValueError(f"strip must be 1..8 or 'master', got {strip!r}")
            midi_ch = 8
            strip_label: int | str = "master"
        else:
            strip_num = _require_int_range(strip, 1, 8, "strip")
            midi_ch = strip_num - 1
            strip_label = strip_num

        if isinstance(level, bool) or not isinstance(level, (int, float)):
            raise ValueError(f"level must be a number in 0..100, got {type(level).__name__}")
        level_f = float(level)
        if not math.isfinite(level_f) or not (0.0 <= level_f <= 100.0):
            raise ValueError(f"level must be a finite number in 0..100, got {level}")

        raw = round((level_f / 100.0) * 16383)
        lsb = raw & 0x7F
        msb = (raw >> 7) & 0x7F
        with self._lock:
            self._backend.send_short(0xE0 | midi_ch, lsb, msb)
        return {
            "strip": strip_label,
            "channel": midi_ch + 1,
            "level": level_f,
            "pitch_bend": raw,
        }

    def strip_button(self, strip: int, action: str) -> dict[str, object]:
        strip_num = _require_int_range(strip, 1, 8, "strip")
        key = action.strip().lower() if isinstance(action, str) else ""
        if key not in STRIP_BUTTON_BASES:
            valid = ", ".join(sorted(STRIP_BUTTON_BASES))
            raise ValueError(f"Unknown strip button action {action!r}. Valid: {valid}")
        note = STRIP_BUTTON_BASES[key] + (strip_num - 1)
        self._pulse_note(note)
        return {"strip": strip_num, "action": key, "note": note}

    def pan(self, strip: int, delta: int) -> dict[str, object]:
        strip_num = _require_int_range(strip, 1, 8, "strip")
        step = _require_int_range(delta, -63, 63, "delta")
        cc = VPOT_CC_BASE + (strip_num - 1)
        if step == 0:
            return {"strip": strip_num, "delta": 0, "cc": cc, "value": None, "sent": False}
        # MCU V-Pot relative encoding: CW = 1..63, CCW = 64 + abs(delta) (65..127)
        value = step if step > 0 else 64 + abs(step)
        with self._lock:
            self._backend.send_short(0xB0, cc, value)
        return {"strip": strip_num, "delta": step, "cc": cc, "value": value, "sent": True}

    def bank(self, direction: str) -> dict[str, object]:
        key = direction.strip().lower() if isinstance(direction, str) else ""
        if key not in BANK_NOTES:
            valid = ", ".join(sorted(BANK_NOTES))
            raise ValueError(f"Unknown bank direction {direction!r}. Valid: {valid}")
        note = BANK_NOTES[key]
        self._pulse_note(note)
        return {"direction": key, "note": note}

    def function_key(self, key: int) -> dict[str, object]:
        key_num = _require_int_range(key, 1, 8, "key")
        note = FUNCTION_KEY_BASE + (key_num - 1)
        self._pulse_note(note)
        return {"key": f"F{key_num}", "note": note}

    def send_cc(self, cc: int, value: int, channel: int = 1) -> dict[str, object]:
        cc_num = _require_int_range(cc, 0, 127, "cc")
        val_num = _require_int_range(value, 0, 127, "value")
        ch_num = _require_int_range(channel, 1, 16, "channel")
        with self._lock:
            self._backend.send_short(0xB0 | (ch_num - 1), cc_num, val_num)
        return {"channel": ch_num, "cc": cc_num, "value": val_num}

    def trigger_control_link(
        self, cc: int, channel: int = 1, mode: str = "pulse"
    ) -> dict[str, object]:
        cc_num = _require_int_range(cc, 0, 127, "cc")
        ch_num = _require_int_range(channel, 1, 16, "channel")
        mode_key = mode.strip().lower() if isinstance(mode, str) else ""
        if mode_key not in CONTROL_LINK_MODES:
            valid = ", ".join(CONTROL_LINK_MODES)
            raise ValueError(f"Unknown Control Link mode {mode!r}. Valid: {valid}")

        status = 0xB0 | (ch_num - 1)
        with self._lock:
            if mode_key == "pulse":
                self._backend.send_short(status, cc_num, 127)
                if self._pulse_sec > 0:
                    self._sleep(self._pulse_sec)
                self._backend.send_short(status, cc_num, 0)
            elif mode_key == "on":
                self._backend.send_short(status, cc_num, 127)
            else:
                self._backend.send_short(status, cc_num, 0)
        return {"channel": ch_num, "cc": cc_num, "mode": mode_key, "triggered": True}
