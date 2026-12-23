from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path

from PyQt6 import QtCore

from ..core.backups import backup
from ..core.config import SettingsStore
from ..core.models import BatchSettings, Project, ProjectContext, clone
from ..core.store import ProjectDataError, ProjectStore
from .jobs import FunctionThread, Job, JobQueue


class AppState(QtCore.QObject):
    """Trạng thái dùng chung giữa các trang."""

    projectOpened = QtCore.pyqtSignal()
    projectChanged = QtCore.pyqtSignal()  # thông tin project / danh sách video đổi
    contextChanged = QtCore.pyqtSignal()
    settingsChanged = QtCore.pyqtSignal()
    videoChanged = QtCore.pyqtSignal(str)  # video_id của project đang mở được job cập nhật
    openVideoRequested = QtCore.pyqtSignal(str)
    focusIssueRequested = QtCore.pyqtSignal(str, str, object)
    navigateRequested = QtCore.pyqtSignal(str)
    flushRequested = QtCore.pyqtSignal()  # yêu cầu editor lưu ngay trước khi chạy job
    videosAboutToBeRemoved = QtCore.pyqtSignal(object)  # đóng Editor trước khi xoá dữ liệu
    storageError = QtCore.pyqtSignal(str)

    def __init__(self, settings_store: SettingsStore) -> None:
        super().__init__()
        self.settings_store = settings_store
        self.store: ProjectStore | None = None
        self.project: Project | None = None
        self.save_failed = False
        self._last_error = ""
        self.deleting: set[Path] = set()
        self.jobs = JobQueue(settings_store, self)
        self._video_tasks: dict[tuple[str, str], set[FunctionThread]] = {}
        self._video_releases: dict[tuple[Path, str], Future] = {}
        self.jobs.videoChanged.connect(self._on_job_video_changed)
        self.jobs.contextChanged.connect(self._on_job_context_changed)

    @property
    def settings(self):
        return self.settings_store.settings

    def save_settings(self) -> None:
        self.settings_store.save()
        self.settingsChanged.emit()

    # ------------------------------------------------------------ project

    def report_error(self, exc: Exception) -> None:
        self.save_failed = True
        if str(exc) != self._last_error:
            self._last_error = str(exc)
            self.storageError.emit(str(exc))

    def flush(self) -> bool:
        self.save_failed = False
        self.flushRequested.emit()
        return not self.save_failed

    def open_project(self, path: str | Path, *, restored: bool = False) -> None:
        store = ProjectStore.open(path)
        if self.store and not restored and not self.flush():
            raise ProjectDataError("Chưa lưu được các thay đổi ở project hiện tại.")
        project = store.load_project()
        store.load_context()
        self.store = store
        self.project = project
        self.save_failed = False
        self._last_error = ""
        self.settings.add_recent(str(store.root))
        self.settings_store.save()
        self.projectOpened.emit()

    def create_project(self, parent: Path, name: str, apply_default_instructions: bool | None = None) -> None:
        store, project = ProjectStore.create(parent, name)
        settings = self.settings
        project.source_language = settings.default_source_language
        project.target_language = settings.default_target_language
        # để trống = luôn theo provider mặc định trong trang Providers
        project.translate_profile = ""
        project.tts_profile = ""
        use_default = settings.auto_fill_instructions if apply_default_instructions is None else apply_default_instructions
        if use_default and settings.default_instructions.strip():
            project.instructions = settings.default_instructions.strip()
        store.save_project(project)
        self.open_project(store.root)

    def close_project(self) -> None:
        self.store = None
        self.project = None
        self.projectOpened.emit()

    def save_project(self) -> None:
        if self.store and self.project:
            try:
                self.store.save_project(self.project)
            except OSError as exc:
                self.report_error(exc)
                return
            self.projectChanged.emit()

    def reload_project(self) -> None:
        if self.store:
            self.project = self.store.load_project()
            self.projectChanged.emit()

    def load_context(self) -> ProjectContext:
        try:
            return self.store.load_context() if self.store else ProjectContext()
        except OSError as exc:
            self.report_error(exc)
            return ProjectContext()

    def backup_project(self) -> bool:
        if not self.store or not self.flush():
            return False
        try:
            backup(self.store)
        except (OSError, ValueError) as exc:
            self.report_error(exc)
            return False
        return True

    def save_context(self, context: ProjectContext) -> None:
        if self.store:
            self.store.save_context(context)
            self.contextChanged.emit()

    # ------------------------------------------------------------ jobs

    def enqueue(
        self, video_ids: list[str], steps: list[str], only_missing: bool = True,
        force_context: bool = False, batch_settings: BatchSettings | None = None,
        *, force_asr: bool = False, skip_existing_asr: bool = False,
    ) -> list[Job]:
        if not (self.store and self.project):
            return []
        if not self.flush():
            return []
        self.save_project()
        if self.save_failed:
            return []
        if (force_asr or (not only_missing and {"translate", "tts"} & set(steps))
                or (batch_settings and batch_settings.enabled) or force_context):
            if not self.backup_project():
                return []
        names = {v.id: v.name for v in self.project.videos}
        order = [v.id for v in self.project.videos]
        added = []
        for video_id in sorted(video_ids, key=lambda vid: order.index(vid) if vid in order else 0):
            video_steps = list(steps)
            if skip_existing_asr and "asr" in video_steps:
                try:
                    if self.store.load_segments(video_id):
                        video_steps.remove("asr")
                except OSError as exc:
                    self.report_error(exc)
                    continue
                if not video_steps:
                    continue
            job = Job(
                project_root=str(self.store.root),
                project_name=self.project.name,
                video_id=video_id,
                video_name=names.get(video_id, video_id),
                steps=video_steps,
                only_missing=only_missing,
                force_asr=force_asr,
                force_context=force_context,
                batch_settings=clone(batch_settings),
            )
            added.append(self.jobs.add(job))
        return added

    def is_video_locked(self, video_id: str) -> bool:
        return bool(self.store) and self.jobs.is_locked(str(self.store.root), video_id)

    def project_busy(self, root: Path) -> bool:
        return (root in self.deleting or any(Path(path) == root for path, _ in self.jobs.locked_videos())
                or any(Path(path) == root for path, _ in self._video_tasks))

    def track_video_task(self, store: ProjectStore, video_id: str, task: FunctionThread) -> FunctionThread:
        key = (str(store.root), video_id)
        tasks = self._video_tasks.setdefault(key, set())
        tasks.add(task)

        def forget() -> None:
            tasks.discard(task)
            if not tasks and self._video_tasks.get(key) is tasks:
                self._video_tasks.pop(key, None)

        task.finished.connect(forget)
        if task.isFinished():
            forget()
        return task

    def stop_video_tasks(self, store: ProjectStore, video_ids: list[str]) -> list[FunctionThread]:
        tasks = [
            task for video_id in video_ids
            for task in self._video_tasks.get((str(store.root), video_id), ())
            if not task.isFinished()
        ]
        for task in tasks:
            task.stop_event.set()
        return tasks

    def defer_video_cleanup(self, store: ProjectStore, video_id: str, release: Future) -> None:
        self._video_releases[store.root, video_id] = release

    def take_video_releases(self, store: ProjectStore, video_ids: list[str]) -> dict[str, Future]:
        releases = {}
        for video_id in video_ids:
            release = self._video_releases.pop((store.root, video_id), None)
            if release is not None:
                releases[video_id] = release
        return releases

    def _on_job_video_changed(self, project_root: str, video_id: str) -> None:
        if self.store and Path(project_root) == self.store.root:
            self.videoChanged.emit(video_id)

    def _on_job_context_changed(self, project_root: str) -> None:
        if self.store and Path(project_root) == self.store.root:
            self.contextChanged.emit()
