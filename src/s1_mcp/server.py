"""Stdio MCP server exposing Studio One 6.6.4 Artist MIDI controls."""

from __future__ import annotations

import os
from typing import Literal

from mcp.server import MCPServer

from s1_mcp import __version__
from s1_mcp.bridge import DEFAULT_DOORBELL_NOTE, BridgeError, StudioOneBridgeClient
from s1_mcp.mcu import StudioOneController
from s1_mcp.midi_backend import MidiBackend, MidiError, WinMMBackend
from s1_mcp.self_check import (
    SelfCheckError,
    analyze_wav,
    capture_studio_one_window,
    compare_wavs,
    inspect_studio_one_windows,
)
from s1_mcp.song_layer import (
    SongLayerError,
    song_edit_notes,
    song_import_midi,
    song_inspect,
    song_set_mixer,
)

TransportAction = Literal[
    "play",
    "stop",
    "record",
    "cycle",
    "rewind",
    "fast_forward",
    "save",
    "undo",
    "redo",
]
StripButtonAction = Literal["mute", "solo", "rec_arm", "select"]
BankDirection = Literal["bank_left", "bank_right", "channel_left", "channel_right"]
PortTarget = Literal["mcu", "control_link"]
DisconnectTarget = Literal["all", "mcu", "control_link"]
ControlLinkMode = Literal["pulse", "on", "off"]


def create_server(
    backend: MidiBackend | None = None,
    *,
    cl_backend: MidiBackend | None = None,
    bridge_client: StudioOneBridgeClient | None = None,
    default_port_env: str = "S1_MCP_MIDI_PORT",
    default_cl_port_env: str = "S1_MCP_CL_PORT",
) -> tuple[MCPServer, StudioOneController, StudioOneController]:
    """Create and configure the stdio-only MCP server with 3-layer & self-check tools."""
    mcu_backend = backend if backend is not None else WinMMBackend()
    cl_midi_backend = cl_backend if cl_backend is not None else WinMMBackend()
    mcu_controller = StudioOneController(mcu_backend)
    cl_controller = StudioOneController(cl_midi_backend)

    server = MCPServer(
        name="studio-one-midi",
        title="Studio One 6.6.4 Artist Unified Bridge",
        description=(
            "3-layer Windows MCP bridge for Studio One: Layer 1 WinMM MIDI (MCU & Control Link), "
            "Layer 2 JS Bridge mailbox, Layer 3 safe .song editing, and 4-way self-check."
        ),
        version=__version__,
        log_level="WARNING",
    )

    def _ensure_mcu_connected() -> None:
        if mcu_controller.connected_port is not None:
            return
        env_port = os.environ.get(default_port_env, "").strip()
        if env_port:
            mcu_controller.connect(env_port)

    def _resolve_cl_controller() -> StudioOneController:
        if cl_controller.connected_port is not None:
            return cl_controller
        env_cl_port = os.environ.get(default_cl_port_env, "").strip()
        if env_cl_port:
            cl_controller.connect(env_cl_port)
            return cl_controller
        _ensure_mcu_connected()
        return mcu_controller

    live_bridge = (
        bridge_client
        if bridge_client is not None
        else StudioOneBridgeClient(
            nudge_fn=lambda: _resolve_cl_controller()._pulse_note(DEFAULT_DOORBELL_NOTE)
        )
    )

    @server.tool(
        name="s1_list_midi_ports",
        description="List available Windows MIDI output/input ports and current connection state.",
    )
    def s1_list_midi_ports() -> dict[str, object]:
        try:
            ports = mcu_controller.list_ports()
            return {
                "ok": True,
                "connected_port": mcu_controller.connected_port,
                "connected_ports": {
                    "mcu": mcu_controller.connected_port,
                    "control_link": cl_controller.connected_port,
                },
                "outputs": ports["outputs"],
                "inputs": ports["inputs"],
            }
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_connect",
        description=(
            "Connect a MIDI output port for 'mcu' (e.g. 'S1-MCP') or 'control_link' (e.g. 'S1-CL')."
        ),
    )
    def s1_connect(
        port_name: str,
        target: PortTarget = "mcu",
        allow_unsafe_synth: bool = False,
    ) -> dict[str, object]:
        try:
            ctrl = mcu_controller if target == "mcu" else cl_controller
            resolved = ctrl.connect(port_name, allow_unsafe_synth=allow_unsafe_synth)
            return {
                "ok": True,
                "target": target,
                "connected_port": resolved,
                "connected_ports": {
                    "mcu": mcu_controller.connected_port,
                    "control_link": cl_controller.connected_port,
                },
            }
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_disconnect",
        description="Close active MIDI output port connection(s): 'all', 'mcu', or 'control_link'.",
    )
    def s1_disconnect(target: DisconnectTarget = "all") -> dict[str, object]:
        try:
            disconnected: dict[str, str | None] = {}
            if target in ("all", "mcu"):
                disconnected["mcu"] = mcu_controller.connected_port
                mcu_controller.disconnect()
            if target in ("all", "control_link"):
                disconnected["control_link"] = cl_controller.connected_port
                cl_controller.disconnect()
            return {
                "ok": True,
                "target": target,
                "disconnected_port": disconnected.get("mcu"),
                "disconnected_ports": disconnected,
            }
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_transport",
        description=(
            "Trigger a Studio One Mackie Control transport or edit command: "
            "play, stop, record, cycle, rewind, fast_forward, save, undo, redo."
        ),
    )
    def s1_transport(action: TransportAction) -> dict[str, object]:
        try:
            _ensure_mcu_connected()
            result = mcu_controller.transport(action)
            return {"ok": True, "port": mcu_controller.connected_port, **result}
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_set_fader",
        description="Set MCU channel fader level (0..100%) for strip 1..8 or 'master'.",
    )
    def s1_set_fader(strip: int | Literal["master"], level: float) -> dict[str, object]:
        try:
            _ensure_mcu_connected()
            result = mcu_controller.set_fader(strip, level)
            return {"ok": True, "port": mcu_controller.connected_port, **result}
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_strip_button",
        description="Toggle MCU channel strip button (mute, solo, rec_arm, select) for strip 1..8.",
    )
    def s1_strip_button(strip: int, action: StripButtonAction) -> dict[str, object]:
        try:
            _ensure_mcu_connected()
            result = mcu_controller.strip_button(strip, action)
            return {"ok": True, "port": mcu_controller.connected_port, **result}
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_pan",
        description="Send relative MCU V-Pot pan delta (-63..+63) for strip 1..8.",
    )
    def s1_pan(strip: int, delta: int) -> dict[str, object]:
        try:
            _ensure_mcu_connected()
            result = mcu_controller.pan(strip, delta)
            return {"ok": True, "port": mcu_controller.connected_port, **result}
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_bank",
        description="Shift MCU channel bank or single channel (bank_left, bank_right, channel_left, channel_right).",
    )
    def s1_bank(direction: BankDirection) -> dict[str, object]:
        try:
            _ensure_mcu_connected()
            result = mcu_controller.bank(direction)
            return {"ok": True, "port": mcu_controller.connected_port, **result}
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_function_key",
        description="Press MCU function key F1..F8 (key 1..8, Notes 54..61) mapped in Studio One Control.",
    )
    def s1_function_key(key: int) -> dict[str, object]:
        try:
            _ensure_mcu_connected()
            result = mcu_controller.function_key(key)
            return {"ok": True, "port": mcu_controller.connected_port, **result}
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_send_cc",
        description="Send a MIDI Control Change message (cc 0..127, value 0..127, channel 1..16) for Control Link.",
    )
    def s1_send_cc(cc: int, value: int, channel: int = 1) -> dict[str, object]:
        try:
            ctrl = _resolve_cl_controller()
            result = ctrl.send_cc(cc, value, channel=channel)
            return {"ok": True, "port": ctrl.connected_port, **result}
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_trigger_control_link",
        description=(
            "Trigger a Studio One Control Link command/macro via CC. "
            "Use mode='pulse' (127->0) for Button (Press/Release), or mode='on'/'off' for Button (On/Off)."
        ),
    )
    def s1_trigger_control_link(
        cc: int,
        channel: int = 1,
        mode: ControlLinkMode = "pulse",
    ) -> dict[str, object]:
        try:
            ctrl = _resolve_cl_controller()
            result = ctrl.trigger_control_link(cc, channel=channel, mode=mode)
            return {"ok": True, "port": ctrl.connected_port, **result}
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    # ---- Layer 2: Bidirectional JS Bridge ------------------------------------

    @server.tool(
        name="s1_bridge_status",
        description="Check Layer 2 Studio One JS Bridge mailbox status (status.json).",
    )
    def s1_bridge_status() -> dict[str, object]:
        try:
            return {"ok": True, **live_bridge.status()}
        except (BridgeError, ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_bridge_call",
        description="Invoke a Layer 2 Studio One JS Bridge operation (e.g. ping, song, channels, tracks).",
    )
    def s1_bridge_call(
        op: str,
        args: dict[str, object] | None = None,
        timeout_sec: float = 5.0,
    ) -> dict[str, object]:
        try:
            result = live_bridge.call(op, args, timeout_sec=timeout_sec)
            return {"ok": True, "op": op, "result": result}
        except (BridgeError, MidiError, ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_live_inspect",
        description="Read live Studio One state (ping, song, tracks, channels, meters) via Layer 2 Bridge.",
    )
    def s1_live_inspect(timeout_sec: float = 5.0) -> dict[str, object]:
        try:
            data = live_bridge.live_inspect(timeout_sec=timeout_sec)
            return {"ok": True, **data}
        except (BridgeError, MidiError, ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}

    # ---- Layer 3: Safe Offline .song Editing ---------------------------------

    @server.tool(
        name="s1_song_inspect",
        description="Inspect tracks, performances, and mixer channels of a .song file (read-only).",
    )
    def s1_song_inspect(path: str) -> dict[str, object]:
        try:
            return {"ok": True, **song_inspect(path)}
        except (SongLayerError, ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_song_set_mixer",
        description="Apply mixer gain/pan edits and write a NEW .song copy with CRC32 verification.",
    )
    def s1_song_set_mixer(
        source: str,
        dest: str,
        settings: list[dict[str, object]],
        dry_run: bool = False,
    ) -> dict[str, object]:
        try:
            result = song_set_mixer(source, dest, settings, dry_run=dry_run)
            return {"ok": True, **result}
        except (SongLayerError, ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_song_import_midi",
        description="Import a Standard MIDI File into a NEW .song copy with CRC32 verification.",
    )
    def s1_song_import_midi(
        source: str,
        dest: str,
        midi_path: str,
        track_map: dict[str, object],
        mode: Literal["replace", "merge", "append"] = "replace",
    ) -> dict[str, object]:
        try:
            result = song_import_midi(source, dest, midi_path, track_map, mode=mode)
            return {"ok": True, **result}
        except (SongLayerError, ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_song_edit_notes",
        description="Apply note/controller edit operations to a performance and write a NEW .song copy.",
    )
    def s1_song_edit_notes(
        source: str,
        dest: str,
        performance: int | str,
        operations: list[dict[str, object]],
    ) -> dict[str, object]:
        try:
            result = song_edit_notes(source, dest, performance, operations)
            return {"ok": True, **result}
        except (SongLayerError, ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}

    # ---- Self-Check Diagnostics ----------------------------------------------

    @server.tool(
        name="s1_self_check_midi",
        description="Verify MIDI loopback delivery on a virtual port (e.g. 'S1-CL' or 'S1-MCP') via WinMM.",
    )
    def s1_self_check_midi(port_name: str = "S1-CL", timeout_sec: float = 0.5) -> dict[str, object]:
        try:
            result = mcu_backend.probe_loopback(port_name, timeout_sec=timeout_sec)
            return {"ok": True, **result}
        except (MidiError, ValueError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_analyze_wav",
        description="Analyze WAV audio metrics (RMS/peak dBFS, clipping, silence) and optionally compare to a reference WAV.",
    )
    def s1_analyze_wav(path: str, reference_path: str | None = None) -> dict[str, object]:
        try:
            if reference_path is not None:
                return {"ok": True, **compare_wavs(reference_path, path)}
            return {"ok": True, **analyze_wav(path)}
        except (SelfCheckError, ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}

    @server.tool(
        name="s1_inspect_window",
        description="Inspect visible Studio One windows and optionally capture a PNG screenshot to capture_path.",
    )
    def s1_inspect_window(capture_path: str | None = None) -> dict[str, object]:
        try:
            info = inspect_studio_one_windows()
            if capture_path is not None:
                cap = capture_studio_one_window(capture_path)
                return {"ok": True, **info, "capture": cap}
            return {"ok": True, **info}
        except (SelfCheckError, ValueError, OSError) as exc:
            return {"ok": False, "error": str(exc)}

    return server, mcu_controller, cl_controller


def main() -> None:
    """Run the Studio One MIDI MCP server over stdio."""
    server, mcu_controller, cl_controller = create_server()
    try:
        server.run(transport="stdio")
    finally:
        cl_controller.close()
        mcu_controller.close()
