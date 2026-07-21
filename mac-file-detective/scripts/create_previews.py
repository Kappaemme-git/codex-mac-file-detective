#!/usr/bin/env python3
"""Create local Quick Look thumbnails for top file candidates."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


UNSAFE_EXTENSIONS = {".app", ".command", ".dmg", ".exe", ".msi", ".pkg", ".sh", ".zsh", ".bash"}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("search", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--size", type=int, default=640)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.limit < 1 or args.size < 64:
        raise SystemExit("--limit must be positive and --size must be at least 64.")
    data = json.loads(args.search.read_text(encoding="utf-8"))
    qlmanage = shutil.which("qlmanage")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    previews: list[dict[str, Any]] = []

    for candidate in data.get("candidates", [])[:args.limit]:
        source = Path(candidate["path"])
        record: dict[str, Any] = {
            "candidate_id": candidate["id"],
            "source_path": str(source),
            "preview_path": None,
            "result": "SKIPPED",
        }
        if source.suffix.lower() in UNSAFE_EXTENSIONS or not source.is_file():
            record["reason"] = "Unsafe or missing file type was not previewed."
            previews.append(record)
            continue
        if not qlmanage:
            record["reason"] = "Quick Look command qlmanage is unavailable."
            previews.append(record)
            continue

        with tempfile.TemporaryDirectory(prefix="mac-file-detective-preview-") as temp:
            temp_path = Path(temp)
            try:
                completed = subprocess.run(
                    [qlmanage, "-t", "-s", str(args.size), "-o", str(temp_path), str(source)],
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=20,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                record["result"] = "FAILED"
                record["reason"] = type(error).__name__
                previews.append(record)
                continue
            generated = sorted(temp_path.glob("*.png"))
            if completed.returncode != 0 or not generated:
                record["result"] = "UNSUPPORTED" if completed.returncode == 0 else "FAILED"
                record["reason"] = (completed.stdout or "Quick Look produced no thumbnail.")[-500:]
                previews.append(record)
                continue
            destination = args.output_dir / f"{candidate['id']}.png"
            shutil.copyfile(generated[0], destination)
            record["preview_path"] = str(destination.resolve())
            record["result"] = "CREATED"
            previews.append(record)

    manifest = {
        "schema_version": "1.0",
        "generated_at": utc_now(),
        "search_file": str(args.search.resolve()),
        "previews": previews,
    }
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    created = sum(1 for item in previews if item["result"] == "CREATED")
    print(f"Created {created} local preview(s) from {len(previews)} candidate(s).")
    print(f"Manifest: {args.manifest.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
