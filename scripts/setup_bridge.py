"""CLI for inspecting, dry-running, or installing the Studio One Layer 2 JS bridge."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from s1_mcp.bridge_installer import (  # noqa: E402
    check_bridge_install_status,
    detect_studio_one_profiles,
    install_bridge,
    uninstall_bridge,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Safe planner/installer for Studio One Layer 2 JS Bridge (User Devices + Extensions)."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Print install plan without writing files (default).")
    mode.add_argument("--status", action="store_true", help="Check current installation status.")
    mode.add_argument("--install", action="store_true", help="Install User Device and EditTasks into profile.")
    mode.add_argument("--uninstall", action="store_true", help="Remove User Device and EditTasks from profile.")
    parser.add_argument("--profile", type=Path, help="Target Studio One profile directory.")
    parser.add_argument("--mailbox", type=Path, help="Override mailbox directory.")
    parser.add_argument("--allow-eval", action="store_true", help="Enable eval op inside BridgeConfig.js.")
    args = parser.parse_args(argv)

    profiles = [args.profile] if args.profile is not None else detect_studio_one_profiles()
    if not profiles:
        print(json.dumps({"ok": False, "error": "No Studio One profile directory found. Pass --profile."}, ensure_ascii=False, indent=2))
        return 1

    target_profile = profiles[0]
    if args.status:
        payload = {
            "ok": True,
            "detected_profiles": [str(p) for p in profiles],
            "target_profile": str(target_profile),
            "status": check_bridge_install_status(target_profile),
        }
    elif args.install:
        payload = {
            "ok": True,
            "detected_profiles": [str(p) for p in profiles],
            **install_bridge(target_profile, args.mailbox, allow_eval=args.allow_eval, dry_run=False),
        }
    elif args.uninstall:
        payload = {
            "ok": True,
            "detected_profiles": [str(p) for p in profiles],
            **uninstall_bridge(target_profile, dry_run=False),
        }
    else:
        payload = {
            "ok": True,
            "detected_profiles": [str(p) for p in profiles],
            **install_bridge(target_profile, args.mailbox, allow_eval=args.allow_eval, dry_run=True),
        }

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
