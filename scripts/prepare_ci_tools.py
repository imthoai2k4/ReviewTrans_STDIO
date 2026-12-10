"""Prepare CI tools, using Gyan's GitHub mirror if its main host is unavailable."""
from __future__ import annotations

import shutil
import tempfile
import zipfile
from pathlib import Path

import requests

from build import ROOT, TOOLS, fetch_tools, log
from reviewtrans.core.pipeline import resources


def prepare() -> None:
    try:
        fetch_tools()
        return
    except requests.RequestException:
        # A libmpv failure needs its own diagnosis; only replace a missing FFmpeg.
        if all((TOOLS / name).is_file() for name in ("ffmpeg.exe", "ffprobe.exe")):
            raise

    log("Máy chủ FFmpeg chính không khả dụng; tải từ kho GitHub của Gyan.")
    name, url = resources._github_asset(
        "GyanD/codexffmpeg", lambda name: name.endswith("-essentials_build.zip"),
    )
    with tempfile.TemporaryDirectory(prefix="ci_ffmpeg_", dir=ROOT / "build") as folder:
        archive = resources.download_file(url, Path(folder) / name)
        with zipfile.ZipFile(archive) as package:
            for binary in ("ffmpeg.exe", "ffprobe.exe"):
                matches = [entry for entry in package.infolist()
                           if not entry.is_dir() and Path(entry.filename).name == binary]
                if len(matches) != 1:
                    raise RuntimeError(f"Gói FFmpeg dự phòng không có đúng một {binary}.")
                with package.open(matches[0]) as source, (TOOLS / binary).open("wb") as target:
                    shutil.copyfileobj(source, target)
    fetch_tools()


if __name__ == "__main__":
    prepare()
