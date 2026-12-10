from __future__ import annotations

import hashlib
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from reviewtrans.core import model_cache as models
from reviewtrans.core.proc import StopRequested


class Response:
    def __init__(self, content=b"", status=200, headers=None, chunks=None):
        self.content, self.status_code = content, status
        self.headers, self.chunks = headers or {}, chunks
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("test failure")

    def iter_content(self, _size):
        return iter(self.chunks if self.chunks is not None else [self.content])

    def close(self):
        self.closed = True


@pytest.fixture
def cache(tmp_path, monkeypatch):
    content = {"piper/test.onnx": b"test model weights", "piper/test.onnx.json": b'{"sample_rate":22050}'}
    assets = {"piper/test": [{"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                             for path, data in content.items()]}
    instance = models.ModelCache(tmp_path / "models", assets)
    calls = []

    def get(url, **kwargs):
        path = url.split(f"/{models.MODEL_REVISION}/")[1]
        calls.append((path, kwargs))
        return Response(content[path])

    monkeypatch.setattr(models.requests, "get", get)
    monkeypatch.setattr(models, "_token", lambda *_: "test-read-token")
    return instance, content, calls


def test_download_is_pinned_and_reopened_cache_works_without_network_or_auth(cache, monkeypatch):
    instance, content, calls = cache
    root = instance.ensure(["piper/test"])
    assert len(calls) == 2
    assert calls[0][1]["headers"]["Authorization"] == "Bearer test-read-token"
    for path, data in content.items():
        assert (instance.root / path).read_bytes() == data
    assert instance.ready(["piper/test"])
    monkeypatch.setattr(models.requests, "get", lambda *_a, **_k: pytest.fail("Offline cache must not use the network"))
    monkeypatch.setattr(models, "_token", lambda *_: pytest.fail("Offline cache must not refresh authentication"))
    monkeypatch.setattr(models, "_sha", lambda *_: pytest.fail("Unchanged verified files should not be hashed again"))
    reopened = models.ModelCache(instance.root, instance._assets)
    assert reopened.ensure(["piper/test"]) == root


def test_repairs_only_modified_file_and_keeps_valid_config(cache):
    instance, content, calls = cache
    root = instance.ensure(["piper/test"])
    config = root / "test.onnx.json"
    config_stamp = config.stat().st_mtime_ns
    (root / "test.onnx").write_bytes(b"x" * len(content["piper/test.onnx"]))
    assert not instance.ready(["piper/test"])
    calls.clear()
    instance.ensure(["piper/test"])
    assert [call[0] for call in calls] == ["piper/test.onnx"]
    assert config.stat().st_mtime_ns == config_stamp
    assert (root / "test.onnx").read_bytes() == content["piper/test.onnx"]


@pytest.mark.parametrize("server_resumes", [True, False])
def test_resumes_partial_and_restarts_when_range_is_ignored(cache, monkeypatch, server_resumes):
    instance, content, _ = cache
    root = instance.root / "piper"
    root.mkdir(parents=True)
    partial = root / "test.onnx.part"
    data = content["piper/test.onnx"]
    partial.write_bytes(data[:5])
    requests_seen = []

    def get(url, **kwargs):
        path = url.split(f"/{models.MODEL_REVISION}/")[1]
        if path.endswith(".onnx"):
            requests_seen.append(kwargs["headers"].get("Range"))
            if server_resumes:
                return Response(data[5:], 206, {"Content-Range": f"bytes 5-{len(data)-1}/{len(data)}"})
        return Response(content[path])

    monkeypatch.setattr(models.requests, "get", get)
    instance.ensure(["piper/test"])
    assert requests_seen == ["bytes=5-"]
    assert (root / "test.onnx").read_bytes() == data
    assert not partial.exists()


def test_cancelled_download_keeps_partial_without_publishing_incomplete_model(cache, monkeypatch):
    instance, content, _ = cache
    stop = threading.Event()
    data = content["piper/test.onnx"]

    def chunks():
        yield data[:5]
        stop.set()
        yield data[5:]

    monkeypatch.setattr(models.requests, "get", lambda *_a, **_kw: Response(chunks=chunks()))
    with pytest.raises(StopRequested):
        instance.ensure(["piper/test"], stop=stop)
    assert not (instance.root / "piper/test.onnx").exists()
    assert (instance.root / "piper/test.onnx.part").read_bytes() == data[:5]
    assert not instance.ready(["piper/test"])


def test_full_valid_partial_is_promoted_without_auth(cache, monkeypatch):
    instance, content, _ = cache
    root = instance.root / "piper"
    root.mkdir(parents=True)
    for path, data in content.items():
        (root / (Path(path).name + ".part")).write_bytes(data)
    monkeypatch.setattr(models, "_token", lambda *_: pytest.fail("No authentication needed for complete partials"))
    monkeypatch.setattr(models.requests, "get", lambda *_a, **_kw: pytest.fail("No network needed"))
    instance.ensure(["piper/test"])
    assert instance.ready(["piper/test"])


def test_checksum_mismatch_does_not_replace_previous_model(cache, monkeypatch):
    instance, content, _ = cache
    root = instance.root / "piper"
    root.mkdir(parents=True)
    target = root / "test.onnx"
    old = b"x" * len(content["piper/test.onnx"])
    target.write_bytes(old)
    calls = 0

    def get(url, **kwargs):
        nonlocal calls
        calls += 1
        path = url.split(f"/{models.MODEL_REVISION}/")[1]
        if path.endswith(".onnx"):
            assert target.read_bytes() == old
        if calls == 1:
            return Response(b"z" * len(old))
        return Response(content[path])

    monkeypatch.setattr(models.requests, "get", get)
    instance.ensure(["piper/test"])
    assert calls == 3  # A retry for the corrupt model, then its config.
    assert target.read_bytes() == content["piper/test.onnx"]


def test_private_access_failure_is_actionable_and_does_not_echo_token(cache, monkeypatch):
    instance, _, _ = cache
    get = Mock(return_value=Response(status=401))
    monkeypatch.setattr(models.requests, "get", get)
    with pytest.raises(models.ModelAccessError, match="Tài nguyên") as error:
        instance.ensure(["piper/test"])
    assert "test-read-token" not in str(error.value)
    assert get.call_count == 1
    assert not instance.ready(["piper/test"])


def test_valid_bundled_assets_work_offline_without_copying_large_files(cache, monkeypatch, tmp_path):
    instance, content, _ = cache
    bundle = tmp_path / "installed/piper_local/voices"
    bundle.mkdir(parents=True)
    for path, data in content.items():
        (bundle / Path(path).name).write_bytes(data)
    monkeypatch.setattr(models, "_token", lambda *_: pytest.fail("Bundled models must work offline"))
    assert instance.ensure(["piper/test"], bundled=bundle) == bundle
    assert instance.ready(["piper/test"], bundled=bundle)
    assert not (instance.root / "piper/test.onnx").exists()


def test_verified_managed_cache_is_preferred_over_invalid_old_bundle(cache, monkeypatch, tmp_path):
    instance, content, _ = cache
    root = instance.ensure(["piper/test"])
    bundle = tmp_path / "old-voices"
    bundle.mkdir()
    for path, data in content.items():
        (bundle / Path(path).name).write_bytes(b"x" * len(data))
    monkeypatch.setattr(models, "_sha", lambda *_: pytest.fail("A verified cache should be reused immediately"))
    assert instance.ensure(["piper/test"], bundled=bundle) == root


def test_concurrent_requests_download_each_asset_once(cache, monkeypatch):
    instance, content, _ = cache
    entered, release = threading.Event(), threading.Event()
    requests_seen = []

    def get(url, **kwargs):
        path = url.split(f"/{models.MODEL_REVISION}/")[1]
        requests_seen.append(path)
        if path.endswith(".onnx"):
            entered.set()
            assert release.wait(3)
        return Response(content[path])

    monkeypatch.setattr(models.requests, "get", get)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(instance.ensure, ["piper/test"])
        assert entered.wait(2)
        second = pool.submit(instance.ensure, ["piper/test"])
        release.set()
        assert first.result(timeout=5) == second.result(timeout=5)
    assert sorted(requests_seen) == sorted(content)


def test_corrupt_state_is_rebuilt_from_local_files_offline(cache, monkeypatch):
    instance, content, _ = cache
    instance.ensure(["piper/test"])
    (instance.root / ".state/piper.json").write_text("broken", "utf-8")
    monkeypatch.setattr(models, "_token", lambda *_: pytest.fail("Local hashes are enough"))
    instance.ensure(["piper/test"])
    assert instance.ready(["piper/test"])


def test_moved_portable_cache_works_offline_on_another_path(cache, monkeypatch, tmp_path):
    instance, _, _ = cache
    instance.ensure(["piper/test"])
    relocated = tmp_path / "another-drive/data/models"
    shutil.copytree(instance.root, relocated)
    monkeypatch.setattr(models, "_token", lambda *_: pytest.fail("Moved model files must work offline"))
    monkeypatch.setattr(models.requests, "get", lambda *_a, **_kw: pytest.fail("No download after moving portable"))
    moved = models.ModelCache(relocated, instance._assets)
    assert moved.ensure(["piper/test"]) == relocated / "piper"
    assert moved.ready(["piper/test"])


def test_rejects_catalog_path_traversal(tmp_path):
    entry = {"path": "piper/../../outside.onnx", "size": 1, "sha256": "a" * 64}
    instance = models.ModelCache(tmp_path / "models", {"piper/test": [entry]})
    with pytest.raises(models.ModelDownloadError, match="Đường dẫn"):
        instance.ensure(["piper/test"])
    assert not (tmp_path / "outside.onnx").exists()


def test_explicit_offline_mode_never_attempts_auth_for_missing_assets(cache, monkeypatch):
    instance, _, _ = cache
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(models, "_token", lambda *_: pytest.fail("No auth in offline mode"))
    with pytest.raises(models.ModelDownloadError, match="offline"):
        instance.ensure(["piper/test"])


def test_asr_completion_markers_follow_verified_downloads(tmp_path, monkeypatch):
    content = {"funasr/campplus/campplus_cn_common.bin": b"campplus"}
    assets = {"funasr/campplus": [{"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                                 for path, data in content.items()]}
    instance = models.ModelCache(tmp_path / "models", assets)
    monkeypatch.setattr(models, "_token", lambda *_: "")
    monkeypatch.setattr(models.requests, "get", lambda *_a, **_kw: Response(b"campplus"))
    root = instance.ensure(["funasr/campplus"])
    assert (root / "campplus/.reviewtrans-complete").read_text("utf-8") == "1\n"
    assert instance.ready(["funasr/campplus"])
