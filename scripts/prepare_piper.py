"""Prepare the standalone x64 Windows CPU runtime for source runs and builds."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "piper_local"
PYTHON_ZIP = "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip"


def prepare():
    target = ROOT / "runtime"
    if (target / "python.exe").is_file():
        return
    if sys.platform != "win32":
        raise RuntimeError("Runtime Piper đi kèm dành cho Windows x64.")
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        stage = Path(folder) / "runtime"
        archive = Path(folder) / "python.zip"
        urllib.request.urlretrieve(PYTHON_ZIP, archive)
        with zipfile.ZipFile(archive) as package:
            package.extractall(stage)
        (stage / "python311._pth").write_text("python311.zip\n.\nLib/site-packages\n", encoding="ascii")
        subprocess.run([
            sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-compile",
            "--only-binary=:all:", "--platform", "win_amd64", "--python-version", "3.11",
            "--implementation", "cp", "--abi", "cp311", "--target", str(stage / "Lib/site-packages"),
            "-r", str(ROOT / "requirements.txt"),
        ], check=True)
        qt_bin = Path(find_spec("PyQt6").origin).parent / "Qt6/bin"
        for dll in qt_bin.glob("*140*.dll"):
            shutil.copy2(dll, stage / dll.name)
        subprocess.run([str(stage / "python.exe"), "-B", "-c", "from piper import PiperVoice"], check=True)
        stage.rename(target)


if __name__ == "__main__":
    prepare()
