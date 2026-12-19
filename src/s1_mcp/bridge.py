"""Layer 2: Bidirectional Studio One JS Bridge mailbox client."""

from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
import threading
import time
import uuid

DEFAULT_DOORBELL_NOTE = 119


class BridgeError(Exception):
    """Raised when the Studio One JS bridge mailbox is unavailable, errors, or times out."""


def default_mailbox_dir() -> Path:
    """Return the default mailbox folder path for the Studio One JS bridge."""
    override = os.environ.get("S1_MCP_MAILBOX_DIR", "").strip()
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return Path(local_app_data) / "studio-one-mcp" / "mailbox"
    return Path.home() / ".studio-one-mcp" / "mailbox"


def file_url(path: Path, *, trailing_slash: bool = False) -> str:
    """Format a filesystem path as an unencoded file:/// URL compatible with Studio One."""
    posix = Path(path).resolve().as_posix()
    prefix = "file://" if posix.startswith("/") else "file:///"
    url = f"{prefix}{posix}"
    if trailing_slash and not url.endswith("/"):
        url += "/"
    return url


def read_json_strip_bom(path: Path) -> dict[str, object] | None:
    """Read a JSON object from *path*, stripping any leading UTF-8 BOM."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    if text.startswith("\ufeff"):
        text = text.lstrip("\ufeff")
    stripped = text.strip()
    if not stripped:
        return None
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


class StudioOneBridgeClient:
    """File-mailbox + MIDI-doorbell client for the Studio One BridgeDevice."""

    def __init__(
        self,
        mailbox_dir: Path | None = None,
        nudge_fn: Callable[[], None] | None = None,
        *,
        poll_interval: float = 0.02,
        renudge_interval: float = 0.15,
    ) -> None:
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive.")
        if renudge_interval <= 0:
            raise ValueError("renudge_interval must be positive.")
        self._mailbox_dir = Path(mailbox_dir) if mailbox_dir is not None else default_mailbox_dir()
        self._nudge_fn = nudge_fn
        self._poll_interval = poll_interval
        self._renudge_interval = renudge_interval
        self._lock = threading.Lock()

    @property
    def mailbox_dir(self) -> Path:
        return self._mailbox_dir

    def status(self) -> dict[str, object]:
        """Inspect status.json written by the Studio One BridgeComponent."""
        status_path = self._mailbox_dir / "status.json"
        data = read_json_strip_bom(status_path)
        if data is None:
            return {
                "loaded": False,
                "mailbox_dir": str(self._mailbox_dir),
                "reason": (
                    "No status.json yet — install the MCP Bridge device and add it in "
                    "Studio One > Options > External Devices."
                ),
            }
        if data.get("closed"):
            return {
                "loaded": False,
                "mailbox_dir": str(self._mailbox_dir),
                "reason": "Studio One closed the bridge (song or application closed).",
                **data,
            }
        return {
            "loaded": True,
            "mailbox_dir": str(self._mailbox_dir),
            **data,
        }

    def call(
        self,
        op: str,
        args: dict[str, object] | None = None,
        *,
        timeout_sec: float = 5.0,
    ) -> object:
        """Send an operation to BridgeCore.js and wait for the matching response."""
        if not isinstance(op, str) or not op.strip():
            raise ValueError("op must be a non-empty string.")
        if isinstance(timeout_sec, bool) or not isinstance(timeout_sec, (int, float)) or timeout_sec <= 0:
            raise ValueError("timeout_sec must be a positive number.")
        if args is not None and not isinstance(args, dict):
            raise ValueError("args must be a dict when provided.")

        with self._lock:
            current = self.status()
            if not current.get("loaded"):
                raise BridgeError(f"Studio One bridge not loaded: {current.get('reason')}")

            self._mailbox_dir.mkdir(parents=True, exist_ok=True)
            req_id = str(uuid.uuid4())
            payload = {"id": req_id, "op": op.strip(), "args": args or {}}
            tmp_path = self._mailbox_dir / f"request.{req_id}.tmp"
            req_path = self._mailbox_dir / "request.json"
            resp_path = self._mailbox_dir / "response.json"

            tmp_path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp_path, req_path)

            deadline = time.monotonic() + float(timeout_sec)
            last_nudge = 0.0
            while time.monotonic() < deadline:
                now = time.monotonic()
                if self._nudge_fn is not None and (last_nudge == 0.0 or now - last_nudge >= self._renudge_interval):
                    self._nudge_fn()
                    last_nudge = now

                time.sleep(self._poll_interval)
                res = read_json_strip_bom(resp_path)
                if isinstance(res, dict) and res.get("id") == req_id:
                    if res.get("ok") is True:
                        return res.get("result")
                    raise BridgeError(f"Studio One bridge error: {res.get('error', 'unknown')}")

            raise BridgeError(
                f"Studio One did not answer {op!r} within {timeout_sec}s. "
                "Verify a song is open in Studio One and MCP Bridge receives MIDI from the port."
            )

    def live_inspect(self, *, timeout_sec: float = 5.0) -> dict[str, object]:
        """Collect a readback snapshot (ping, song, tracks, channels, meters)."""
        snapshot: dict[str, object] = {}
        errors: dict[str, str] = {}
        for op in ("ping", "song", "tracks", "channels", "meters"):
            try:
                snapshot[op] = self.call(op, {}, timeout_sec=timeout_sec)
            except BridgeError as exc:
                snapshot[op] = None
                errors[op] = str(exc)
        return {
            "mailbox_dir": str(self._mailbox_dir),
            "snapshot": snapshot,
            "errors": errors,
        }
