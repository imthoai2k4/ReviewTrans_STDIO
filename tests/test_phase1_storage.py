from pathlib import Path

import pytest

from reviewtrans.core import backups
from reviewtrans.core.config import AppSettings, SettingsStore
from reviewtrans.core.models import Segment
from reviewtrans.core.pipeline import RunContext
from reviewtrans.core.pipeline.runner import VideoPipeline
from reviewtrans.core.store import ProjectDataError, ProjectStore
from reviewtrans.ui.state import AppState


@pytest.fixture
def movie(home, tmp_path):
    store, project = ProjectStore.create(tmp_path, "Phim")
    doc = store.add_video(project, "episode.mp4")
    store.save_segments(doc.id, [Segment(id=1, source="A", text="Chào", locked=True, tts_file="voice.wav")])
    context = store.load_context()
    context.summary = "Tập đầu"
    store.save_context(context)
    return store, project, doc


@pytest.mark.parametrize("bad", [b'[{"id":1', b'[null]', b'{}', b'\xff'])
def test_unreadable_segments_block_autosave_and_queue(movie, bad):
    store, project, doc = movie
    path = store.video_dir(doc.id) / "segments.json"
    path.write_bytes(bad)
    with pytest.raises(ProjectDataError, match="segments.json"):
        VideoPipeline(RunContext(store, project, AppSettings()), doc.id)
    with pytest.raises(ProjectDataError):
        store.save_segments(doc.id, [])
    assert path.read_bytes() == bad


def test_read_denied_does_not_reset_data(movie, monkeypatch):
    store, project, doc = movie
    path = store.video_dir(doc.id) / "segments.json"
    original = path.read_bytes()
    read = Path.read_text

    def blocked(self, **kwargs):
        if self == path:
            raise PermissionError("denied")
        return read(self, **kwargs)

    monkeypatch.setattr(Path, "read_text", blocked)
    with pytest.raises(ProjectDataError):
        store.save_segments(doc.id, [])
    assert path.read_bytes() == original


@pytest.mark.parametrize("file", ["project.json", "context.json", "video.json", "segments.json"])
def test_recover_corrupt_data(movie, file):
    store, project, doc = movie
    snapshot = backups.backup(store)
    store.save_segments(doc.id, [])
    context = store.load_context()
    context.summary = "Sai"
    store.save_context(context)
    path = (store.root if file in ("project.json", "context.json") else store.video_dir(doc.id)) / file
    path.write_bytes(b"{")
    with pytest.raises(ProjectDataError):
        backups.backup(store)
    assert backups.restore(store, snapshot) == ["episode · câu #1"]
    assert store.load_project().id == project.id
    assert store.load_video(doc.id).source_path == doc.source_path
    assert store.load_context().summary == "Tập đầu"
    seg, = store.load_segments(doc.id)
    assert (seg.source, seg.text, seg.locked) == ("A", "Chào", True)


def test_retention_and_rollback(movie, monkeypatch):
    store, project, doc = movie
    monkeypatch.setattr(backups, "MAX_COUNT", 2)
    for _ in range(3):
        snapshot = backups.backup(store)
    assert len(backups.snapshots(store)) == 2
    store.save_segments(doc.id, [])
    write = backups._replace_bytes

    def fail(path, data):
        if path.name == "context.json":
            raise PermissionError("busy")
        write(path, data)

    monkeypatch.setattr(backups, "_replace_bytes", fail)
    with pytest.raises(PermissionError):
        backups.restore(store, snapshot)
    assert store.load_segments(doc.id) == []
    snapshot.write_bytes(b"invalid")
    with pytest.raises(ProjectDataError):
        backups.restore(store, snapshot)
    assert store.load_segments(doc.id) == []


def test_invalid_project_does_not_replace_open_project(movie, tmp_path, qapp):
    store, project, doc = movie
    state = AppState(SettingsStore())
    state.create_project(tmp_path, "Khác")
    previous = state.store
    (store.root / "context.json").write_bytes(b"not JSON")
    with pytest.raises(ProjectDataError):
        state.open_project(store.root)
    assert state.store is previous


def test_automatic_snapshot_before_asr_and_manual_restore(movie, qapp, monkeypatch):
    store, project, doc = movie
    state = AppState(SettingsStore())
    state.open_project(store.root)
    monkeypatch.setattr(state.jobs, "add", lambda job: job)
    state.enqueue([doc.id], ["asr"], force_asr=True)
    snapshot, = backups.snapshots(store)
    store.save_segments(doc.id, [Segment(id=1, source="New")])
    backups.restore(store, snapshot)
    assert store.load_segments(doc.id)[0].locked
    assert len(backups.snapshots(store)) == 2


def test_size_limit_keeps_unrelated_files(movie, monkeypatch):
    store, _, _ = movie
    first = backups.backup(store)
    unrelated = first.parent / "project-notes.json.gz"
    unrelated.write_bytes(b"keep")
    monkeypatch.setattr(backups, "MAX_BYTES", first.stat().st_size + 10)
    latest = backups.backup(store)
    assert backups.snapshots(store) == [latest]
    assert unrelated.read_bytes() == b"keep"
    monkeypatch.setattr(backups, "MAX_BYTES", 1)
    with pytest.raises(OSError):
        backups.backup(store)
    assert backups.snapshots(store) == [latest]
