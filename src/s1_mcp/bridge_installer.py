"""Safe planner & installer for Studio One Layer 2 User Device and EditTasks."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import zipfile

from s1_mcp.bridge import default_mailbox_dir, file_url

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_DEVICE_SOURCE = _REPO_ROOT / "_oss_ref" / "studio-one-mcp" / "device" / "StudioOneMCP"
_DEFAULT_EDIT_TASKS_SOURCE = _REPO_ROOT / "_oss_ref" / "studio-one-mcp" / "device" / "EditTasks"


def compute_device_build(device_source: Path = _DEFAULT_DEVICE_SOURCE) -> str:
    """Compute a deterministic 12-char SHA-256 fingerprint of the device files."""
    h = hashlib.sha256()
    files = sorted(
        p.name for p in device_source.iterdir() if p.is_file() and p.name != "BridgeConfig.js"
    )
    for name in files:
        h.update(name.encode("utf-8"))
        h.update(b"\0")
        h.update((device_source / name).read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:12]


def detect_studio_one_profiles() -> list[Path]:
    """Return existing standard Windows Studio One profile directories (read-only)."""
    home = Path.home()
    app_data = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
    candidates = [
        app_data / "PreSonus" / "Studio One 6",
        app_data / "PreSonus" / "Studio One 7",
        home / "Documents" / "Studio One",
    ]
    seen: set[Path] = set()
    existing: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve() if candidate.exists() else candidate
        if candidate.exists() and resolved not in seen:
            seen.add(resolved)
            existing.append(candidate)
    return existing


def _read_bridge_config(device_dir: Path) -> dict[str, object] | None:
    cfg_path = device_dir / "BridgeConfig.js"
    try:
        text = cfg_path.read_text(encoding="utf-8")
        start = text.index("{")
        end = text.rindex("}") + 1
        parsed = json.loads(text[start:end])
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def plan_install(
    profile: Path,
    mailbox_dir: Path | None = None,
    *,
    allow_eval: bool = False,
    device_source: Path = _DEFAULT_DEVICE_SOURCE,
    edit_tasks_source: Path = _DEFAULT_EDIT_TASKS_SOURCE,
) -> dict[str, object]:
    """Describe the exact files that would be installed without modifying disk."""
    mailbox = Path(mailbox_dir) if mailbox_dir is not None else default_mailbox_dir()
    device_target = profile / "User Devices" / "studio-one-mcp"
    edit_tasks_target = profile / "Extensions" / "studio-one-mcp.edittasks"
    device_files = sorted(p.name for p in device_source.iterdir() if p.is_file())
    ext_files = sorted(p.name for p in (edit_tasks_source / "extension").iterdir() if p.is_file())
    pkg_files = sorted(p.name for p in (edit_tasks_source / "package").iterdir() if p.is_file())
    return {
        "profile": str(profile),
        "device_source": str(device_source),
        "edit_tasks_source": str(edit_tasks_source),
        "device_target": str(device_target),
        "edit_tasks_target": str(edit_tasks_target),
        "package_file": str(edit_tasks_target / "scripts" / "studio-one-mcp.package"),
        "mailbox_dir": str(mailbox),
        "mailbox_url": file_url(mailbox, trailing_slash=True),
        "allow_eval": bool(allow_eval),
        "build": compute_device_build(device_source),
        "files": {
            "device": [*device_files, "BridgeConfig.js"],
            "extension": ext_files,
            "package": [*pkg_files, "McpEditConfig.js"],
        },
    }


def check_bridge_install_status(
    profile: Path,
    *,
    device_source: Path = _DEFAULT_DEVICE_SOURCE,
    edit_tasks_source: Path = _DEFAULT_EDIT_TASKS_SOURCE,
) -> dict[str, object]:
    """Check whether User Devices and Extensions files match the repository source."""
    device_target = profile / "User Devices" / "studio-one-mcp"
    edit_target = profile / "Extensions" / "studio-one-mcp.edittasks"
    pkg_file = edit_target / "scripts" / "studio-one-mcp.package"

    if not (device_target / "StudioOneMCP.device").exists():
        return {
            "installed": False,
            "current": False,
            "stale": ["device (not installed)"],
            "config": None,
            "edit_tasks": {"installed": pkg_file.exists(), "current": False},
        }

    stale: list[str] = []
    for src in sorted(device_source.iterdir()):
        if not src.is_file():
            continue
        dst = device_target / src.name
        if not dst.exists() or dst.read_bytes() != src.read_bytes():
            stale.append(f"device:{src.name}")

    ext_stale: list[str] = []
    if not pkg_file.exists():
        ext_stale.append("edit_tasks:studio-one-mcp.package (missing)")
    else:
        for src in sorted((edit_tasks_source / "extension").iterdir()):
            if not src.is_file():
                continue
            dst = edit_target / src.name
            if not dst.exists() or dst.read_bytes() != src.read_bytes():
                ext_stale.append(f"extension:{src.name}")
        try:
            with zipfile.ZipFile(pkg_file, "r") as zf:
                names = set(zf.namelist())
                for src in sorted((edit_tasks_source / "package").iterdir()):
                    if not src.is_file():
                        continue
                    if src.name not in names or zf.read(src.name) != src.read_bytes():
                        ext_stale.append(f"package:{src.name}")
                if "McpEditConfig.js" not in names:
                    ext_stale.append("package:McpEditConfig.js")
        except (OSError, zipfile.BadZipFile):
            ext_stale.append("edit_tasks:studio-one-mcp.package (corrupt)")

    stale.extend(ext_stale)
    return {
        "installed": True,
        "current": len(stale) == 0,
        "stale": stale,
        "config": _read_bridge_config(device_target),
        "edit_tasks": {
            "installed": pkg_file.exists(),
            "current": len(ext_stale) == 0,
            "stale": ext_stale,
        },
    }


def install_bridge(
    profile: Path,
    mailbox_dir: Path | None = None,
    *,
    allow_eval: bool = False,
    dry_run: bool = False,
    device_source: Path = _DEFAULT_DEVICE_SOURCE,
    edit_tasks_source: Path = _DEFAULT_EDIT_TASKS_SOURCE,
) -> dict[str, object]:
    """Install StudioOneMCP User Device and EditTasks extension into *profile*."""
    plan = plan_install(
        profile,
        mailbox_dir,
        allow_eval=allow_eval,
        device_source=device_source,
        edit_tasks_source=edit_tasks_source,
    )
    if dry_run:
        return {"dry_run": True, **plan}

    mailbox = Path(str(plan["mailbox_dir"]))
    device_target = Path(str(plan["device_target"]))
    edit_target = Path(str(plan["edit_tasks_target"]))
    scripts_dir = edit_target / "scripts"
    pkg_file = Path(str(plan["package_file"]))

    device_target.mkdir(parents=True, exist_ok=True)
    for src in sorted(device_source.iterdir()):
        if src.is_file():
            shutil.copy2(src, device_target / src.name)

    bridge_cfg = {
        "mailbox": plan["mailbox_url"],
        "allowEval": bool(allow_eval),
        "build": plan["build"],
    }
    (device_target / "BridgeConfig.js").write_text(
        "// Generated by s1_mcp bridge_installer\n"
        f"var BridgeConfig = {json.dumps(bridge_cfg, indent=2)};\n",
        encoding="utf-8",
    )

    scripts_dir.mkdir(parents=True, exist_ok=True)
    for src in sorted((edit_tasks_source / "extension").iterdir()):
        if src.is_file():
            shutil.copy2(src, edit_target / src.name)

    edit_cfg: dict[str, object] = {"mailbox": plan["mailbox_url"]}
    if allow_eval:
        edit_cfg["allowEval"] = True

    with zipfile.ZipFile(pkg_file, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for src in sorted((edit_tasks_source / "package").iterdir()):
            if src.is_file():
                zf.write(src, arcname=src.name)
        zf.writestr(
            "McpEditConfig.js",
            "// Generated by s1_mcp bridge_installer\n"
            f"var McpEditConfig = {json.dumps(edit_cfg)};\n",
        )

    mailbox.mkdir(parents=True, exist_ok=True)
    status = check_bridge_install_status(
        profile,
        device_source=device_source,
        edit_tasks_source=edit_tasks_source,
    )
    return {
        "dry_run": False,
        **plan,
        "status": status,
    }


def uninstall_bridge(profile: Path, *, dry_run: bool = False) -> dict[str, object]:
    """Remove StudioOneMCP User Device and EditTasks extension from *profile*."""
    device_target = profile / "User Devices" / "studio-one-mcp"
    edit_target = profile / "Extensions" / "studio-one-mcp.edittasks"
    targets = [device_target, edit_target]
    if dry_run:
        return {
            "dry_run": True,
            "would_remove": [str(p) for p in targets if p.exists()],
        }
    removed: list[str] = []
    for target in targets:
        if target.exists():
            shutil.rmtree(target)
            removed.append(str(target))
    return {"dry_run": False, "removed": removed}
