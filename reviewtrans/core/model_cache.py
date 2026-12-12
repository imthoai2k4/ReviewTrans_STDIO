"""Pinned model downloads with verified, reusable offline storage."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from functools import lru_cache
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import requests
from filelock import FileLock, Timeout

from .paths import models_dir, resource_path
from .proc import StopRequested, call_interruptibly

MODEL_REPO = "hoangthoai04/ReviewTrans-models"
MODEL_REVISION = "e40c82304d38978e32c6448a658d70ff119d9f4f"
REPO_URL = f"https://huggingface.co/{MODEL_REPO}"
ASR_MODELS = tuple(f"funasr/{name}" for name in ("paraformer-zh", "fsmn-vad", "ct-punc", "campplus"))


class ModelDownloadError(RuntimeError):
    pass


class ModelAccessError(ModelDownloadError):
    pass


class _InvalidDownload(ModelDownloadError):
    pass


def _stop(stop):
    if stop is not None and stop.is_set():
        raise StopRequested()


def _token(stop=None):
    from huggingface_hub import get_token

    try:
        return call_interruptibly(get_token, stop) or ""
    except StopRequested:
        raise
    except Exception:
        raise ModelAccessError("Không đọc được phiên Hugging Face. Vào Tài nguyên → Kho model để kết nối lại.") from None


def _require_online():
    if os.environ.get("HF_HUB_OFFLINE", "").strip().upper() in ("1", "ON", "YES", "TRUE"):
        raise ModelDownloadError("Đang ở chế độ offline nhưng chưa có đủ model. Hãy kết nối Internet để tải model một lần.")


def _url(path, revision=MODEL_REVISION):
    return f"{REPO_URL}/resolve/{revision}/{quote(path, safe='/')}"


def _headers(token):
    headers = {"User-Agent": "ReviewTrans", "Accept-Encoding": "identity"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _access_error():
    return ModelAccessError(
        f"Không có quyền tải model từ {MODEL_REPO}. Kho hiện là private. "
        "Vào Tài nguyên → Kho model, kết nối bằng token Hugging Face có quyền đọc kho này "
        "hoặc đăng nhập bằng hf auth login trên máy này. Model đã tải vẫn dùng được offline."
    )


def check_access(token=None, stop=None):
    """Check access to the pinned revision before installing a large runtime."""
    _require_online()
    value = _token(stop) if token is None else token
    response = None
    try:
        response = call_interruptibly(
            lambda: requests.get(_url("manifest.json"), headers=_headers(value),
                                 stream=True, timeout=(10, 30)), stop,
            discard=lambda result: result.close(),
        )
        if response.status_code in (401, 403, 404):
            raise _access_error()
        response.raise_for_status()
    except requests.RequestException:
        raise ModelDownloadError("Không kết nối được kho model. Kiểm tra Internet rồi thử lại.") from None
    finally:
        if response is not None:
            response.close()


def connect(token: str, stop=None):
    """Use the standard per-machine HF credential store; never save in app settings."""
    from huggingface_hub import login

    value = token.strip()
    if not value or any(char.isspace() for char in value):
        raise ModelAccessError("Hãy nhập token Hugging Face hợp lệ có quyền đọc kho model.")
    check_access(value, stop)
    try:
        call_interruptibly(lambda: login(token=value, add_to_git_credential=False), stop)
    except StopRequested:
        raise
    except Exception:
        raise ModelAccessError("Không lưu được phiên Hugging Face. Hãy thử kết nối lại hoặc dùng hf auth login.") from None


@lru_cache(maxsize=1)
def catalog():
    payload = json.loads(resource_path("reviewtrans/model_assets.json").read_text("utf-8"))
    if payload.get("schema_version") != 1:
        raise ModelDownloadError("Danh sách model không hợp lệ. Hãy cài lại ứng dụng.")
    return {model["id"]: model["files"] for model in payload["models"]}


def _sha(path, stop=None):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            _stop(stop)
            digest.update(block)
    return digest.hexdigest()


def _stamp(path, entry):
    stat = path.stat()
    return {"sha256": entry["sha256"], "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns, "ctime_ns": stat.st_ctime_ns}


class ModelCache:
    def __init__(self, root: Path | None = None, assets: dict | None = None):
        self._root = root
        self._assets = assets

    @property
    def root(self):
        return self._root if self._root is not None else models_dir()

    def _entries(self, ids):
        assets = self._assets if self._assets is not None else catalog()
        entries, family = [], None
        for name in ids:
            if name not in assets:
                raise ModelDownloadError(f"Không có model {name!r} trong phiên bản ứng dụng này.")
            current = name.split("/")[0]
            if current not in ("piper", "funasr") or family not in (None, current):
                raise ModelDownloadError("Nhóm model không hợp lệ.")
            family = current
            for entry in assets[name]:
                path = PurePosixPath(entry["path"])
                if (path.is_absolute() or ".." in path.parts or "\\" in entry["path"]
                        or len(path.parts) < 2 or path.parts[0] != family):
                    raise ModelDownloadError("Đường dẫn model không hợp lệ.")
                if not re.fullmatch(r"[a-f0-9]{64}", entry["sha256"]) or entry["size"] < 0:
                    raise ModelDownloadError("Checksum model không hợp lệ.")
                # Only inference assets are required for running offline.
                if "example" in path.parts or (path.suffix not in (".onnx", ".json", ".yaml", ".mvn", ".pt", ".bin")
                                               and path.name not in ("seg_dict", "jieba_usr_dict")):
                    continue
                entries.append(entry)
        if not entries:
            raise ModelDownloadError("Danh sách model trống.")
        return family, entries

    @staticmethod
    def _path(root, entry):
        path = root.joinpath(*PurePosixPath(entry["path"]).parts[1:])
        if not path.resolve().is_relative_to(root.resolve()):
            raise ModelDownloadError("Đường dẫn lưu model nằm ngoài thư mục dữ liệu.")
        return path

    def _state(self, family):
        try:
            data = json.loads((self.root / ".state" / f"{family}.json").read_text("utf-8"))
            return data["files"] if data["revision"] == MODEL_REVISION and isinstance(data["files"], dict) else {}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def _save(self, family, state):
        folder = self.root / ".state"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{family}.json"
        partial = target.with_suffix(".tmp")
        partial.write_text(json.dumps({"revision": MODEL_REVISION, "files": state}), "utf-8")
        partial.replace(target)

    @staticmethod
    def _valid(path, entry, state, stop=None, force=False, hash_file=True):
        try:
            if not path.is_file() or path.stat().st_size != entry["size"]:
                return False
            stamp = _stamp(path, entry)
            key = str(path.resolve())
            if not force and state.get(key) == stamp:
                return True
            if not hash_file or _sha(path, stop) != entry["sha256"]:
                return False
            state[key] = stamp
            return True
        except OSError:
            return False

    def ready(self, ids, bundled: Path | None = None):
        family, entries = self._entries(ids)
        state = self._state(family)
        for root in (self.root / family, bundled):
            if root is not None and all(self._valid(self._path(root, e), e, state, hash_file=False) for e in entries):
                return True
        return False

    def ensure(self, ids, progress=lambda *_: None, stop=None, bundled: Path | None = None, force=False):
        family, entries = self._entries(ids)
        self.root.mkdir(parents=True, exist_ok=True)
        lock_path = self.root / ".locks" / f"{family}.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock = FileLock(str(lock_path))
        announced = False
        while True:
            _stop(stop)
            try:
                lock.acquire(timeout=.1)
                break
            except Timeout:
                if not announced:
                    progress(0, "Đang chờ tác vụ tải model trên máy…")
                    announced = True
        try:
            state = self._state(family)
            root = self.root / family
            if not force and all(self._valid(self._path(root, e), e, state, hash_file=False) for e in entries):
                if family == "funasr":
                    for name in ids:
                        (root / name.split("/")[1] / ".reviewtrans-complete").write_text("1\n", "utf-8")
                progress(100, "Model offline đã sẵn sàng")
                return root
            if bundled is not None and all(self._path(bundled, e).is_file() for e in entries):
                progress(0, "Kiểm tra model đi kèm…")
                if all(self._valid(self._path(bundled, e), e, state, stop, force) for e in entries):
                    self._save(family, state)
                    progress(100, "Model offline đã sẵn sàng")
                    return bundled
            total, done = sum(e["size"] for e in entries), 0
            for entry in entries:
                _stop(stop)
                target = self._path(root, entry)
                label = PurePosixPath(entry["path"]).name
                progress(done * 100 / max(total, 1), f"Kiểm tra {label}…")
                if not self._valid(target, entry, state, stop, force):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    candidate = self._path(bundled, entry) if bundled is not None else None
                    if candidate is not None and self._valid(candidate, entry, state, stop, force):
                        partial = target.with_suffix(target.suffix + ".part")
                        with candidate.open("rb") as source, partial.open("wb") as output:
                            for block in iter(lambda: source.read(8 * 1024 * 1024), b""):
                                _stop(stop)
                                output.write(block)
                        if _sha(partial, stop) != entry["sha256"]:
                            raise ModelDownloadError(f"Sao chép {label} không toàn vẹn.")
                        _stop(stop)
                        partial.replace(target)
                    else:
                        self.download_pinned(entry, target, None, stop,
                                       lambda count, d=done, label=label: progress(
                                           (d + count) * 100 / max(total, 1),
                                           f"Tải {label}: {count / 1e6:.1f}/{entry['size'] / 1e6:.1f} MB"))
                    state[str(target.resolve())] = _stamp(target, entry)
                    self._save(family, state)
                done += entry["size"]
            self._save(family, state)
            # Preserve compatibility with portable ASR packages and tooling.
            if family == "funasr":
                for name in ids:
                    (root / name.split("/")[1] / ".reviewtrans-complete").write_text("1\n", "utf-8")
            progress(100, "Model offline đã sẵn sàng")
            return root
        finally:
            lock.release()

    @staticmethod
    def download_pinned(entry, target, token, stop, progress, *, revision=MODEL_REVISION):
        partial = target.with_suffix(target.suffix + ".part")
        for attempt in range(3):
            _stop(stop)
            offset = partial.stat().st_size if partial.is_file() else 0
            if offset >= entry["size"] and partial.is_file():
                if offset == entry["size"] and _sha(partial, stop) == entry["sha256"]:
                    _stop(stop)
                    partial.replace(target)
                    return
                partial.unlink()
                offset = 0
            if shutil.disk_usage(target.parent).free < entry["size"] - offset + 1024 * 1024:
                raise ModelDownloadError(f"Không đủ dung lượng để tải {target.name} vào {target.parent}.")
            _require_online()
            if token is None:
                token = _token(stop)
            headers = _headers(token)
            if offset:
                headers["Range"] = f"bytes={offset}-"
            response = None
            try:
                response = call_interruptibly(
                    lambda: requests.get(_url(entry["path"], revision), headers=headers,
                                         stream=True, timeout=(10, 30)), stop,
                    discard=lambda result: result.close(),
                )
                if response.status_code in (401, 403, 404):
                    raise _access_error()
                if response.status_code == 416 and offset:
                    raise _InvalidDownload("Máy chủ không chấp nhận phần tải dở.")
                response.raise_for_status()
                if response.status_code == 206:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                    if not match or int(match[1]) != offset or int(match[3]) != entry["size"]:
                        raise _InvalidDownload("Phạm vi tải model không hợp lệ.")
                else:
                    offset = 0  # Server ignored Range; restart rather than append.
                chunks, count = iter(response.iter_content(1024 * 1024)), offset
                with partial.open("ab" if offset else "wb") as output:
                    while (block := call_interruptibly(lambda: next(chunks, None), stop)) is not None:
                        _stop(stop)
                        if block:
                            output.write(block)
                            count += len(block)
                            if count > entry["size"]:
                                raise _InvalidDownload("Kích thước model không hợp lệ.")
                            progress(count)
                if count != entry["size"]:
                    raise requests.ConnectionError("Incomplete download")
                if _sha(partial, stop) != entry["sha256"]:
                    raise _InvalidDownload("Checksum model không khớp.")
                _stop(stop)
                partial.replace(target)
                return
            except _InvalidDownload:
                partial.unlink(missing_ok=True)
            except requests.RequestException:
                pass  # Retain the partial file to resume the next request.
            finally:
                if response is not None:
                    if stop is not None and stop.is_set():
                        threading.Thread(target=response.close, daemon=True).start()
                    else:
                        response.close()
            if attempt < 2:
                deadline = time.monotonic() + attempt + 1
                while time.monotonic() < deadline:
                    _stop(stop)
                    time.sleep(.05)
        raise ModelDownloadError(
            f"Chưa tải đủ hoặc không xác minh được {target.name}. Kiểm tra Internet rồi thử lại; "
            "file tải dở được giữ lại để tải tiếp."
        )


cache = ModelCache()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Tải và kiểm tra model ReviewTrans để dùng offline.")
    parser.add_argument("family", choices=("piper", "funasr"))
    parser.add_argument("--voice", default="ngochuyennew")
    args = parser.parse_args()
    ids = ASR_MODELS if args.family == "funasr" else [f"piper/{args.voice}"]
    cache.ensure(ids, lambda pct, message: print(f"{pct:.0f}% {message}", flush=True))
