"""Self-check diagnostics: WAV acoustic analysis, pure-stdlib PNG encoder, and Studio One window capture."""

from __future__ import annotations

from collections.abc import Sequence
import ctypes
from ctypes import wintypes
import math
from pathlib import Path
import struct
import sys
import tempfile
import wave
import zlib

_FLOOR_DB = -144.0
_REPO_ROOT = Path(__file__).resolve().parents[2]


class SelfCheckError(Exception):
    """Raised when WAV analysis or Studio One window inspection/capture fails."""


def _default_allowed_roots() -> tuple[Path, ...]:
    return (
        _REPO_ROOT,
        Path(tempfile.gettempdir()),
        Path.home() / ".gemini" / "antigravity" / "brain",
    )


def _dbfs(linear: float) -> float:
    if linear <= 0.0:
        return _FLOOR_DB
    return max(_FLOOR_DB, round(20.0 * math.log10(linear), 2))


def _decode_pcm_chunk(raw: bytes, sampwidth: int) -> list[float]:
    """Decode signed PCM bytes (16/24/32-bit) into normalized floats in [-1.0, 1.0]."""
    if sampwidth == 2:
        count = len(raw) // 2
        if count == 0:
            return []
        scale = 1.0 / 32768.0
        return [v * scale for v in struct.unpack_from(f"<{count}h", raw)]
    if sampwidth == 3:
        usable = (len(raw) // 3) * 3
        if usable == 0:
            return []
        scale = 1.0 / 8388608.0
        mv = memoryview(raw)[:usable]
        return [
            ((b0 | (b1 << 8) | ((b2 - 256 if b2 >= 128 else b2) << 16)) * scale)
            for b0, b1, b2 in zip(mv[0::3], mv[1::3], mv[2::3])
        ]
    if sampwidth == 4:
        count = len(raw) // 4
        if count == 0:
            return []
        scale = 1.0 / 2147483648.0
        return [v * scale for v in struct.unpack_from(f"<{count}i", raw)]
    raise SelfCheckError(f"Unsupported WAV sample width: {sampwidth * 8}-bit (supported: 16, 24, 32).")


def analyze_wav(
    path: str | Path,
    *,
    silence_threshold_db: float = -60.0,
) -> dict[str, object]:
    """Compute objective acoustic metrics on a PCM WAV file using Python stdlib only."""
    wav_path = Path(path)
    if not wav_path.exists():
        raise SelfCheckError(f"WAV file not found: {path}")

    try:
        with wave.open(str(wav_path), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            rate = wf.getframerate()
            frames = wf.getnframes()
            if channels <= 0 or rate <= 0:
                raise SelfCheckError(f"Invalid WAV header: channels={channels}, rate={rate}")
            if sampwidth not in (2, 3, 4):
                raise SelfCheckError(
                    f"Unsupported WAV sample width: {sampwidth * 8}-bit (supported: 16, 24, 32)."
                )

            peak = 0.0
            sum_sq_total = 0.0
            sum_sq_ch = [0.0] * channels
            total_samples = 0
            clipping_samples = 0
            per_sec_rms: list[float] = []

            chunk_frames = max(rate, 1)
            while True:
                raw = wf.readframes(chunk_frames)
                if not raw:
                    break
                samples = _decode_pcm_chunk(raw, sampwidth)
                if not samples:
                    break

                chunk_sq = 0.0
                for idx, val in enumerate(samples):
                    abs_v = val if val >= 0.0 else -val
                    if abs_v > peak:
                        peak = abs_v
                    if abs_v >= 0.9999:
                        clipping_samples += 1
                    sq = val * val
                    chunk_sq += sq
                    sum_sq_ch[idx % channels] += sq

                sum_sq_total += chunk_sq
                total_samples += len(samples)
                per_sec_rms.append(round(_dbfs(math.sqrt(chunk_sq / len(samples))), 1))
    except wave.Error as exc:
        raise SelfCheckError(f"Failed to read WAV {path!r}: {exc}") from exc

    duration_sec = round(frames / float(rate), 3) if frames > 0 else 0.0
    if total_samples == 0:
        rms_db = _FLOOR_DB
        peak_db = _FLOOR_DB
        ch_rms_db = [_FLOOR_DB] * channels
    else:
        rms_db = _dbfs(math.sqrt(sum_sq_total / total_samples))
        peak_db = _dbfs(peak)
        frames_per_ch = total_samples / channels
        ch_rms_db = [_dbfs(math.sqrt(s / frames_per_ch)) for s in sum_sq_ch]

    active_seconds = sum(1 for db in per_sec_rms if db >= silence_threshold_db)
    return {
        "path": str(wav_path),
        "sample_rate": rate,
        "channels": channels,
        "sample_width_bits": sampwidth * 8,
        "frames": frames,
        "duration_sec": duration_sec,
        "peak_dbfs": peak_db,
        "rms_dbfs": rms_db,
        "channel_rms_dbfs": ch_rms_db,
        "clipping_samples": clipping_samples,
        "is_silent": rms_db < silence_threshold_db,
        "active_seconds": active_seconds,
        "per_second_rms_dbfs": per_sec_rms,
    }


def compare_wavs(reference_path: str | Path, candidate_path: str | Path) -> dict[str, object]:
    """Compare two WAV renders objectively (duration, RMS/peak delta, format match)."""
    ref = analyze_wav(reference_path)
    cand = analyze_wav(candidate_path)
    return {
        "reference": ref,
        "candidate": cand,
        "diff": {
            "duration_diff_sec": round(float(cand["duration_sec"]) - float(ref["duration_sec"]), 3),
            "rms_diff_db": round(float(cand["rms_dbfs"]) - float(ref["rms_dbfs"]), 2),
            "peak_diff_db": round(float(cand["peak_dbfs"]) - float(ref["peak_dbfs"]), 2),
            "sample_rate_match": cand["sample_rate"] == ref["sample_rate"],
            "channels_match": cand["channels"] == ref["channels"],
        },
    }


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag)
    crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def encode_png_rgb(width: int, height: int, rgb_bytes: bytes) -> bytes:
    """Encode packed 8-bit RGB scanlines into a PNG byte stream (pure stdlib)."""
    if width <= 0 or height <= 0:
        raise ValueError(f"PNG dimensions must be positive, got {width}x{height}.")
    expected = width * height * 3
    if len(rgb_bytes) != expected:
        raise ValueError(f"Expected {expected} RGB bytes for {width}x{height}, got {len(rgb_bytes)}.")

    row_stride = width * 3
    raw_rows = bytearray((row_stride + 1) * height)
    dst = 0
    for y in range(height):
        raw_rows[dst] = 0  # filter type 0 (None)
        src_start = y * row_stride
        raw_rows[dst + 1 : dst + 1 + row_stride] = rgb_bytes[src_start : src_start + row_stride]
        dst += row_stride + 1

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def _process_basename(pid: int) -> str | None:
    """Return executable basename for *pid* on Windows, or None if inaccessible."""
    if sys.platform != "win32" or pid <= 0:
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) and buf.value:
            return Path(buf.value).name
        return None
    finally:
        kernel32.CloseHandle(handle)


def _matches_target_window(
    title: str,
    proc_name: str | None,
    title_filter: str,
    process_name: str | None,
) -> bool:
    if title_filter.strip().lower() not in title.lower():
        return False
    if process_name:
        if proc_name is not None:
            return proc_name.lower() == process_name.lower()
        t = title.strip().lower()
        stem = Path(process_name).stem.lower()
        return t == stem or t.startswith(f"{stem} -")
    return True


def inspect_studio_one_windows(
    title_filter: str = "Studio One",
    *,
    process_name: str | None = "Studio One.exe",
) -> dict[str, object]:
    """Enumerate visible top-level windows matching *title_filter* and optional *process_name*."""
    if sys.platform != "win32":
        raise SelfCheckError("Window inspection is only supported on Windows.")
    if not isinstance(title_filter, str) or not title_filter.strip():
        raise ValueError("title_filter must be a non-empty string.")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    user32.EnumWindows.argtypes = [enum_proc_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    windows: list[dict[str, object]] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value
        if title_filter.strip().lower() not in title.lower():
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = _process_basename(int(pid.value))
        if not _matches_target_window(title, proc_name, title_filter, process_name):
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        windows.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "process": proc_name,
                "title": title,
                "minimized": bool(user32.IsIconic(hwnd)),
                "rect": {
                    "left": int(rect.left),
                    "top": int(rect.top),
                    "right": int(rect.right),
                    "bottom": int(rect.bottom),
                    "width": int(rect.right - rect.left),
                    "height": int(rect.bottom - rect.top),
                },
            }
        )
        return True

    cb = enum_proc_type(_cb)
    user32.EnumWindows(cb, 0)
    _ = cb
    return {
        "running": len(windows) > 0,
        "count": len(windows),
        "title_filter": title_filter,
        "process_name": process_name,
        "windows": windows,
    }


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


def _validate_capture_path(output_path: str | Path, allowed_roots: Sequence[Path] | None) -> Path:
    out = Path(output_path)
    if out.suffix.lower() != ".png":
        raise ValueError("capture_path must end with '.png'.")
    resolved = out.resolve()
    roots = tuple(r.resolve() for r in (allowed_roots if allowed_roots is not None else _default_allowed_roots()))
    if not any(resolved.is_relative_to(root) for root in roots):
        raise ValueError(
            f"Refusing to write screenshot outside allowed roots ({', '.join(str(r) for r in roots)}): {resolved}"
        )
    return resolved


def capture_studio_one_window(
    output_path: str | Path,
    *,
    title_filter: str = "Studio One",
    process_name: str | None = "Studio One.exe",
    allowed_roots: Sequence[Path] | None = None,
) -> dict[str, object]:
    """Capture a visible, non-minimized Studio One window to a PNG file via GDI PrintWindow."""
    if sys.platform != "win32":
        raise SelfCheckError("Window capture is only supported on Windows.")

    out = _validate_capture_path(output_path, allowed_roots)
    info = inspect_studio_one_windows(title_filter=title_filter, process_name=process_name)
    candidates = [
        w
        for w in info["windows"]  # type: ignore[index]
        if not w["minimized"] and w["rect"]["width"] > 0 and w["rect"]["height"] > 0
    ]
    if not candidates:
        raise SelfCheckError(f"No non-minimized visible window matching {title_filter!r} found.")

    win = candidates[0]
    hwnd = int(win["hwnd"])
    width = int(win["rect"]["width"])
    height = int(win["rect"]["height"])

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    user32.GetWindowDC.argtypes = [wintypes.HWND]
    user32.GetWindowDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
        ctypes.POINTER(_BITMAPINFO),
        wintypes.UINT,
    ]
    gdi32.GetDIBits.restype = ctypes.c_int

    win_dc = None
    mem_dc = None
    hbmp = None
    old_obj = None
    try:
        win_dc = user32.GetWindowDC(hwnd)
        if not win_dc:
            raise SelfCheckError("GetWindowDC failed.")
        mem_dc = gdi32.CreateCompatibleDC(win_dc)
        if not mem_dc:
            raise SelfCheckError("CreateCompatibleDC failed.")
        hbmp = gdi32.CreateCompatibleBitmap(win_dc, width, height)
        if not hbmp:
            raise SelfCheckError("CreateCompatibleBitmap failed.")
        old_obj = gdi32.SelectObject(mem_dc, hbmp)

        # PW_RENDERFULLCONTENT = 2 (Windows 8.1+); fallback to 0 if needed.
        if not user32.PrintWindow(hwnd, mem_dc, 2):
            if not user32.PrintWindow(hwnd, mem_dc, 0):
                raise SelfCheckError("PrintWindow failed for target window.")

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB

        buf_size = width * height * 4
        bgra = (ctypes.c_ubyte * buf_size)()
        lines = gdi32.GetDIBits(mem_dc, hbmp, 0, height, bgra, ctypes.byref(bmi), 0)
        if lines != height:
            raise SelfCheckError(f"GetDIBits returned {lines} lines (expected {height}).")

        raw_bgra = bytes(bgra)
        rgb = bytearray(width * height * 3)
        rgb[0::3] = raw_bgra[2::4]
        rgb[1::3] = raw_bgra[1::4]
        rgb[2::3] = raw_bgra[0::4]
        png_bytes = encode_png_rgb(width, height, bytes(rgb))
    finally:
        if mem_dc and old_obj:
            gdi32.SelectObject(mem_dc, old_obj)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        if mem_dc:
            gdi32.DeleteDC(mem_dc)
        if win_dc:
            user32.ReleaseDC(hwnd, win_dc)

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(png_bytes)
    return {
        "ok": True,
        "path": str(out),
        "title": win["title"],
        "width": width,
        "height": height,
        "bytes": len(png_bytes),
    }
