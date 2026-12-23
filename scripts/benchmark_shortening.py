"""So sánh cùng tập khi bật/tắt 2.3 với Piper, FFmpeg và phản hồi LLM giả lập."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from statistics import mean
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reviewtrans.core import piper, piper_runtime
from reviewtrans.core.config import default_settings
from reviewtrans.core.models import Segment
from reviewtrans.core.paths import find_tool
from reviewtrans.core.pipeline import RunContext, translate
from reviewtrans.core.pipeline.mix import plan_clips
from reviewtrans.core.pipeline.runner import VideoPipeline
from reviewtrans.core.proc import probe, run_checked
from reviewtrans.core.providers.translate.base import LLMTranslator
from reviewtrans.core.store import ProjectStore


TEXT = [
    "Anh nhất định phải rời khỏi nơi này ngay lập tức.", "Anh nói gì vậy?", "Tôi hiểu rồi.",
    "Thì ra là như thế.", "Đi thôi!", "Tôi về nhà trước đây.", "Ừ, được rồi.", "Hãy cẩn thận.",
    "Hẹn gặp lại.", "Tôi sẽ đợi anh ở trước cổng.", "Tôi thật sự không biết phải làm thế nào.",
    "Cô ấy về chưa?", "Mau lên nào!", "Sao lại là anh?", "Đừng lo lắng.", "Để tôi xem.",
    "Cảm ơn anh.", "Kia rồi!", "Sáng mai chúng ta gặp nhau.", "Đến lúc rồi.",
]


def measure(parent: Path, video: Path, episode: int, enabled: bool):
    store, project = ProjectStore.create(parent, f"test-{episode}-{int(enabled)}")
    project.auto_shorten = enabled
    settings = default_settings()
    settings.translate_profiles[0].options = {"request_interval": 0}
    settings.render.video_codec = "libx264"
    settings.render.hwaccel_decode = False
    ctx = RunContext(store, project, settings)
    doc = store.add_video(project, str(video), probe(video))
    doc.audio.max_speed = 1.25
    doc.tracks.subtitles = False
    store.save_video(doc)
    stamps = [0, 1.25, 2.75] + [4.5 * i for i in range(3, 21)]
    stamps[11] = 46.25 if episode % 2 else 49.5
    lines = [Segment(i, a, min(a + 2, b - .15), f"原文{i}") for i, (a, b) in enumerate(zip(stamps, stamps[1:]), 1)]
    store.save_segments(doc.id, lines)
    requests = []

    class LocalLLM(LLMTranslator):
        def _call(self, system, prompt, key):
            requests.append(self.purpose)
            if self.purpose == "context":
                data = {"summary": "Tóm tắt thử nghiệm."}
                if '"shortened"' in prompt:
                    data["shortened"] = [{"id": 1, "text": "Anh phải đi ngay."},
                                         {"id": 11, "text": "Tôi không biết làm sao."}]
                return json.dumps(data)
            return json.dumps([{"id": i, "text": s} for i, s in enumerate(TEXT, 1)])

    with patch.object(translate, "create_translator", LocalLLM), \
            patch.object(piper.worker, "synthesize", wraps=piper.worker.synthesize) as synth:
        start = perf_counter()
        VideoPipeline(ctx, doc.id).run(["translate", "context", "tts", "render"])
        elapsed = perf_counter() - start
        if requests != ["subtitle", "context"]:
            raise RuntimeError(f"Lượt gọi không khớp {requests}")
        saved = store.load_segments(doc.id)
        output = Path(store.load_video(doc.id).last_output)
        srt = output.with_suffix(".srt").read_text(encoding="utf-8")
        if any(not s.text or s.text not in srt or s.tts_error for s in saved) or abs(probe(output).duration - 90) > .1:
            raise RuntimeError("Giọng đọc, phụ đề hoặc thời lượng video không khớp.")
        clips = plan_clips(doc, saved)
        delayed = sum(c.delay > .05 for c in clips)
        print(f"{episode+1:02} · {'Bật' if enabled else 'Tắt'} · {elapsed:.3f} s · "
              f"{synth.call_count} WAV · {delayed} câu trễ", flush=True)
        return elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episodes", type=int, default=2)
    args = parser.parse_args()
    if args.episodes < 1:
        parser.error("Cần ít nhất một tập")
    runtime = ROOT / "data/piper-runtime" / piper_runtime.ARCHIVE["sha256"][:16]
    models = ROOT / "data/models/piper"
    if not piper_runtime.present(runtime) or not (models / "ngochuyennew.onnx").is_file():
        parser.error("Cần cài Piper và Ngọc Huyền New trong data trước khi đo.")
    times = {True: [], False: []}
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "REVIEWTRANS_DATA_DIR": tmp, "HF_HUB_OFFLINE": "1"}):
        root = Path(tmp)
        shutil.copytree(models, root / "models/piper")
        piper.cache.ensure([f"piper/{piper.DEFAULT_VOICE}"])
        video = root / "film.mp4"
        run_checked([str(find_tool("ffmpeg")), "-v", "error", "-f", "lavfi", "-i",
                     "color=s=320x240:r=25:d=90", "-c:v", "libx264", str(video)], "Tạo video")
        with patch.object(piper, "worker", piper.PiperWorker(runtime)):
            try:
                piper.worker.preload()
                for i in range(args.episodes):
                    for enabled in (bool(i % 2), not bool(i % 2)):
                        times[enabled].append(measure(root, video, i, enabled))
            finally:
                piper.worker.shutdown()
    off, on = mean(times[False]), mean(times[True])
    print(f"Trung bình tắt {off:.3f} s · bật {on:.3f} s · chênh lệch {on / off - 1:+.1%}")


if __name__ == "__main__":
    main()
