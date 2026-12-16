#!/usr/bin/env python3
"""Build the distributable .ankiaddon archive."""

from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = ROOT / "src"

REQUIRED = [
    "__init__.py",
    "manifest.json",
    "config.json",
    "config.md",
    "config.schema.json",
    "addon_log.py",
    "card_parser.py",
    "chat_schema.py",
    "grading_schema.py",
    "audio_client.py",
    "diff_renderer.py",
    "permissions.py",
    "reviewer_controller.py",
    "config.py",
]

WEB_FILES = ["web/recorder.js", "web/diff_panel.css"]


def build(output: Path) -> Path:
    manifest = json.loads((PACKAGE_DIR / "manifest.json").read_text(encoding="utf-8"))
    version = manifest.get("human_version") or manifest.get("version") or "0.0.0"
    output.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for relative in REQUIRED + WEB_FILES:
            path = PACKAGE_DIR / relative
            if not path.is_file():
                raise FileNotFoundError(f"Missing packaged file: {relative}")
            archive.write(path, relative)

    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output .ankiaddon path (default: dist/open_voice-<version>.ankiaddon)",
    )
    args = parser.parse_args()

    manifest = json.loads((PACKAGE_DIR / "manifest.json").read_text(encoding="utf-8"))
    version = manifest.get("human_version") or "0.0.0"
    output = args.output or (ROOT / "dist" / f"open_voice-{version}.ankiaddon")
    path = build(output)
    print(f"Built {path}")


if __name__ == "__main__":
    main()
