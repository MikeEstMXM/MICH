"""Copy the researcher's dataset into the data folder, unchanged, with a manifest (sha256, rows) so a later refresh can
tell what changed. The files in ``source/`` are never edited by the build."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config
from .build import sha256


def ingest(src: Path, dest: Path | None = None) -> dict:
    dest = dest or config.source_dir()
    missing = [n for n in config.SOURCE_REQUIRED if not (src / n).exists()]
    if missing:
        raise FileNotFoundError(f"{src} lacks {', '.join(missing)}")
    dest.mkdir(parents=True, exist_ok=True)
    manifest: dict = {"copied_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "from": str(src), "files": {}}
    for name in (*config.SOURCE_REQUIRED, *config.SOURCE_EXTRA):
        f = src / name
        if not f.exists():
            continue
        shutil.copy2(f, dest / name)
        entry = {"sha256": sha256(dest / name), "bytes": (dest / name).stat().st_size}
        if name.endswith(".parquet"):
            entry["rows"] = len(pd.read_parquet(dest / name))
        manifest["files"][name] = entry
    report = src.parent / (src.name.removesuffix("-data") + ".md")  # the researcher's report sits next to the data folder
    if report.exists():
        shutil.copy2(report, dest / "researcher-report.md")
        manifest["files"]["researcher-report.md"] = {"sha256": sha256(dest / "researcher-report.md"), "bytes": (dest / "researcher-report.md").stat().st_size}
    (dest / "MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
