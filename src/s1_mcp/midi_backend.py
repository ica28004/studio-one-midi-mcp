"""MIDI backend abstraction and Windows WinMM implementation (zero external deps)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
import ctypes
import sys
import threading
import time

UNSAFE_PORT_NAMES = frozenset({"microsoft gs wavetable synth"})


_CALLBACK_FUNCTION = 0x00030000
_MIM_DATA = 0x3C3
_MIDIINPROC = (
    ctypes.WINFUNCTYPE(
        None,
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.c_size_t,
    )
    if sys.platform == "win32"
    else None
)


class MidiError(Exception):
    """Base error for MIDI operations."""


class MidiPortError(MidiError):
    """Raised when a MIDI port cannot be resolved or is unsafe."""


class MidiBackendError(MidiError):
    """Raised when the OS MIDI backend rejects an operation or is not open."""


def _require_midi_int(value: int, low: int, high: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer, got {type(value).__name__}")
    if not (low <= value <= high):
        raise ValueError(f"{label} must be in {low}..{high}, got {value}")
    return value


def pack_short_msg(status: int, data1: int, data2: int = 0) -> int:
    """Validate and pack a 3-byte MIDI channel message into a WinMM DWORD."""
    s = _require_midi_int(status, 0x80, 0xEF, "status")
    d1 = _require_midi_int(data1, 0, 127, "data1")
    d2 = _require_midi_int(data2, 0, 127, "data2")
    return s | (d1 << 8) | (d2 << 16)


def resolve_port_index(
    ports: Sequence[str],
    target: str,
    *,
    allow_unsafe_synth: bool = False,
) -> tuple[int, str]:
    """Resolve a MIDI port index by exact case-insensitive match, then unique substring."""
    if not isinstance(target, str) or not target.strip():
        raise MidiPortError("Port name must not be empty.")
    needle = target.strip().lower()

    resolved_idx: int | None = None
    resolved_name: str | None = None

    for idx, name in enumerate(ports):
        if name.strip().lower() == needle:
            resolved_idx = idx
            resolved_name = name
            break

    if resolved_idx is None:
        matches = [(idx, name) for idx, name in enumerate(ports) if needle in name.lower()]
        if len(matches) == 1:
            resolved_idx, resolved_name = matches[0]
        elif len(matches) > 1:
            candidates = ", ".join(repr(name) for _, name in matches)
            raise MidiPortError(f"Ambiguous MIDI port {target!r}; candidates: {candidates}")
        else:
            available = ", ".join(repr(name) for name in ports) or "(none)"
            raise MidiPortError(f"MIDI port {target!r} not found. Available: {available}")

    assert resolved_name is not None
    if not allow_unsafe_synth and resolved_name.strip().lower() in UNSAFE_PORT_NAMES:
        raise MidiPortError(
            f"Refusing to open built-in synth {resolved_name!r}; specify a virtual loopback port."
        )
    return resolved_idx, resolved_name


class MidiBackend(ABC):
    """Abstract interface for OS MIDI output backends."""

    @property
    @abstractmethod
    def connected_port(self) -> str | None:
        """Return currently opened output port name, or None."""

    @abstractmethod
    def list_output_ports(self) -> list[str]:
        """Return available MIDI output port names ordered by device index."""

    @abstractmethod
    def list_input_ports(self) -> list[str]:
        """Return available MIDI input port names ordered by device index."""

    @abstractmethod
    def open_output(self, port_name: str, *, allow_unsafe_synth: bool = False) -> str:
        """Open a MIDI output port by name and return the resolved port name."""

    @abstractmethod
    def send_short(self, status: int, data1: int, data2: int = 0) -> None:
        """Send a 3-byte MIDI short message to the currently open port."""

    @abstractmethod
    def close(self) -> None:
        """Close the currently open port (idempotent)."""

    def probe_loopback(
        self,
        port_name: str,
        *,
        status: int = 0xBF,
        data1: int = 119,
        data2: int = 0,
        timeout_sec: float = 0.5,
    ) -> dict[str, object]:
        """Optional self-check: send a short MIDI message and verify loopback arrival."""
        raise MidiBackendError("Loopback probe is not supported by this backend.")


class _MIDIOUTCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", ctypes.c_ushort),
        ("wPid", ctypes.c_ushort),
        ("vDriverVersion", ctypes.c_uint),
        ("szPname", ctypes.c_wchar * 32),
        ("wTechnology", ctypes.c_ushort),
        ("wVoices", ctypes.c_ushort),
        ("wNotes", ctypes.c_ushort),
        ("wChannelMask", ctypes.c_ushort),
        ("dwSupport", ctypes.c_uint),
    ]


class _MIDIINCAPSW(ctypes.Structure):
    _fields_ = [
        ("wMid", ctypes.c_ushort),
        ("wPid", ctypes.c_ushort),
        ("vDriverVersion", ctypes.c_uint),
        ("szPname", ctypes.c_wchar * 32),
        ("dwSupport", ctypes.c_uint),
    ]


class WinMMBackend(MidiBackend):
    """Windows multimedia API (winmm.dll) MIDI output backend."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise MidiBackendError("WinMMBackend is only supported on Windows.")
        self._winmm = ctypes.WinDLL("winmm")
        self._configure_winmm_signatures(self._winmm)
        self._lock = threading.Lock()
        self._handle: ctypes.c_void_p | None = None
        self._port_name: str | None = None

    @staticmethod
    def _configure_winmm_signatures(winmm: ctypes.WinDLL) -> None:
        winmm.midiOutGetNumDevs.argtypes = []
        winmm.midiOutGetNumDevs.restype = ctypes.c_uint

        winmm.midiInGetNumDevs.argtypes = []
        winmm.midiInGetNumDevs.restype = ctypes.c_uint

        winmm.midiOutGetDevCapsW.argtypes = [
            ctypes.c_uint,
            ctypes.POINTER(_MIDIOUTCAPSW),
            ctypes.c_uint,
        ]
        winmm.midiOutGetDevCapsW.restype = ctypes.c_uint

        winmm.midiInGetDevCapsW.argtypes = [
            ctypes.c_uint,
            ctypes.POINTER(_MIDIINCAPSW),
            ctypes.c_uint,
        ]
        winmm.midiInGetDevCapsW.restype = ctypes.c_uint

        winmm.midiOutOpen.argtypes = [
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        winmm.midiOutOpen.restype = ctypes.c_uint

        winmm.midiOutShortMsg.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        winmm.midiOutShortMsg.restype = ctypes.c_uint

        winmm.midiOutClose.argtypes = [ctypes.c_void_p]
        winmm.midiOutClose.restype = ctypes.c_uint

        winmm.midiInOpen.argtypes = [
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_uint,
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.c_uint,
        ]
        winmm.midiInOpen.restype = ctypes.c_uint

        winmm.midiInStart.argtypes = [ctypes.c_void_p]
        winmm.midiInStart.restype = ctypes.c_uint

        winmm.midiInStop.argtypes = [ctypes.c_void_p]
        winmm.midiInStop.restype = ctypes.c_uint

        winmm.midiInReset.argtypes = [ctypes.c_void_p]
        winmm.midiInReset.restype = ctypes.c_uint

        winmm.midiInClose.argtypes = [ctypes.c_void_p]
        winmm.midiInClose.restype = ctypes.c_uint

    @property
    def connected_port(self) -> str | None:
        with self._lock:
            return self._port_name

    def list_output_ports(self) -> list[str]:
        count = self._winmm.midiOutGetNumDevs()
        ports: list[str] = []
        for idx in range(count):
            caps = _MIDIOUTCAPSW()
            rc = self._winmm.midiOutGetDevCapsW(idx, ctypes.byref(caps), ctypes.sizeof(caps))
            if rc != 0:
                raise MidiBackendError(f"midiOutGetDevCapsW({idx}) failed with code {rc}")
            ports.append(caps.szPname)
        return ports

    def list_input_ports(self) -> list[str]:
        count = self._winmm.midiInGetNumDevs()
        ports: list[str] = []
        for idx in range(count):
            caps = _MIDIINCAPSW()
            rc = self._winmm.midiInGetDevCapsW(idx, ctypes.byref(caps), ctypes.sizeof(caps))
            if rc != 0:
                raise MidiBackendError(f"midiInGetDevCapsW({idx}) failed with code {rc}")
            ports.append(caps.szPname)
        return ports

    def open_output(self, port_name: str, *, allow_unsafe_synth: bool = False) -> str:
        with self._lock:
            self._close_locked()
            ports = self.list_output_ports()
            idx, resolved = resolve_port_index(
                ports, port_name, allow_unsafe_synth=allow_unsafe_synth
            )
            handle = ctypes.c_void_p()
            rc = self._winmm.midiOutOpen(ctypes.byref(handle), idx, None, None, 0)
            if rc != 0 or not handle.value:
                raise MidiBackendError(
                    f"midiOutOpen({resolved!r}, index={idx}) failed with code {rc}"
                )
            self._handle = handle
            self._port_name = resolved
            return resolved

    def send_short(self, status: int, data1: int, data2: int = 0) -> None:
        packed = pack_short_msg(status, data1, data2)
        with self._lock:
            if self._handle is None:
                raise MidiBackendError("Not connected to a MIDI output port.")
            rc = self._winmm.midiOutShortMsg(self._handle, packed)
            if rc != 0:
                raise MidiBackendError(f"midiOutShortMsg failed with code {rc}")

    def _close_locked(self) -> None:
        if self._handle is not None:
            handle = self._handle
            self._handle = None
            self._port_name = None
            rc = self._winmm.midiOutClose(handle)
            if rc != 0:
                raise MidiBackendError(f"midiOutClose failed with code {rc}")

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def probe_loopback(
        self,
        port_name: str,
        *,
        status: int = 0xBF,
        data1: int = 119,
        data2: int = 0,
        timeout_sec: float = 0.5,
    ) -> dict[str, object]:
        """Send a short MIDI message to *port_name* and verify it arrives on the matching MIDI In."""
        if isinstance(timeout_sec, bool) or not isinstance(timeout_sec, (int, float)) or timeout_sec <= 0:
            raise ValueError("timeout_sec must be a positive number.")
        packed = pack_short_msg(status, data1, data2)
        out_idx, out_name = resolve_port_index(
            self.list_output_ports(), port_name, allow_unsafe_synth=False
        )
        in_idx, in_name = resolve_port_index(
            self.list_input_ports(), port_name, allow_unsafe_synth=False
        )

        event = threading.Event()
        messages_seen = 0
        matched = False
        elapsed_ms: float | None = None
        sent_at = time.perf_counter()

        def _on_midi_in(
            _hmi: int,
            w_msg: int,
            _instance: int,
            param1: int,
            _param2: int,
        ) -> None:
            nonlocal messages_seen, matched, elapsed_ms
            if w_msg == _MIM_DATA:
                messages_seen += 1
                if (int(param1) & 0xFFFFFF) == packed and not matched:
                    matched = True
                    elapsed_ms = round((time.perf_counter() - sent_at) * 1000.0, 2)
                    event.set()

        assert _MIDIINPROC is not None
        cb = _MIDIINPROC(_on_midi_in)
        cb_addr = ctypes.cast(cb, ctypes.c_void_p).value or 0

        in_handle = ctypes.c_void_p()
        out_handle = ctypes.c_void_p()
        try:
            rc = self._winmm.midiInOpen(
                ctypes.byref(in_handle), in_idx, cb_addr, 0, _CALLBACK_FUNCTION
            )
            if rc != 0 or not in_handle.value:
                raise MidiBackendError(
                    f"midiInOpen({in_name!r}, index={in_idx}) failed with code {rc}"
                )
            rc = self._winmm.midiInStart(in_handle)
            if rc != 0:
                raise MidiBackendError(f"midiInStart({in_name!r}) failed with code {rc}")

            rc = self._winmm.midiOutOpen(ctypes.byref(out_handle), out_idx, None, None, 0)
            if rc != 0 or not out_handle.value:
                raise MidiBackendError(
                    f"midiOutOpen({out_name!r}, index={out_idx}) failed with code {rc}"
                )

            sent_at = time.perf_counter()
            rc = self._winmm.midiOutShortMsg(out_handle, packed)
            if rc != 0:
                raise MidiBackendError(f"midiOutShortMsg failed with code {rc}")

            event.wait(float(timeout_sec))
        finally:
            if in_handle.value:
                self._winmm.midiInStop(in_handle)
                self._winmm.midiInReset(in_handle)
                self._winmm.midiInClose(in_handle)
            if out_handle.value:
                self._winmm.midiOutClose(out_handle)

        # Keep callback object alive until after midiInClose completes.
        _ = cb
        return {
            "port": out_name,
            "input_port": in_name,
            "sent": [status, data1, data2],
            "received": messages_seen > 0,
            "matched": matched,
            "latency_ms": elapsed_ms,
            "messages_seen": messages_seen,
        }

    def __enter__(self) -> WinMMBackend:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
