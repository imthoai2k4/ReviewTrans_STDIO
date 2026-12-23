"""Đo phần xử lý cục bộ của một tập 600 câu. Không kết nối API hay đọc project thật."""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reviewtrans.core.config import default_settings
from reviewtrans.core.models import Segment
from reviewtrans.core.pipeline import RunContext, translate
from reviewtrans.core.pipeline.runner import VideoPipeline
from reviewtrans.core.store import ProjectStore


class LocalTranslator:
    max_batch = 200
    uses_context = True

    def __init__(self, profile, model):
        self.profile, self.model = profile, model
        self.calls = []

    def thinking_mode(self):
        return ""

    def translate(self, lines, job):
        self.calls.append(len(lines))
        return ["Đây là câu dịch số " + line[-4:] for line in lines]


def benchmark(root: Path) -> float:
    store, project = ProjectStore.create(root, "Perf")
    doc = store.add_video(project, "episode.mp4")
    doc.width, doc.height, doc.duration = 1280, 720, 1200
    store.save_video(doc)
    segments = [Segment(i, 2*i-2, 2*i-0.2, source=f"这是用于测试的句子 {i:04d}") for i in range(1, 601)]
    ctx = RunContext(store, project, default_settings())
    elapsed = []
    for _ in range(12):
        store.save_segments(doc.id, segments)
        fake = LocalTranslator(ctx.settings.translate_profiles[0], "")
        with patch.object(translate, "create_translator", return_value=fake):
            start = perf_counter()
            VideoPipeline(ctx, doc.id).run(["translate"])
            elapsed.append((perf_counter() - start) * 1000)
        saved = store.load_segments(doc.id)
        if fake.calls != [200, 200, 200] or len(saved) != 600 or any(not s.text for s in saved):
            raise RuntimeError(f"Số lượt gửi hoặc kết quả dịch đã thay đổi. Kích thước các lượt {fake.calls}")
    return median(elapsed[1:])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-ms", type=float, help="Trung vị đo trên cùng máy, cùng môi trường")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"REVIEWTRANS_DATA_DIR": tmp}):
        result = benchmark(Path(tmp))
    print(f"600 câu · 3 lượt giả lập · Trung vị 11 lần sau khi làm nóng {result:.1f} ms")
    if args.baseline_ms is not None:
        if args.baseline_ms <= 0:
            parser.error("--baseline-ms phải lớn hơn 0")
        change = result / args.baseline_ms - 1
        print(f"Chênh lệch {change:+.1%} so với {args.baseline_ms:g} ms")
        if change > 0.05:
            print("Vượt ngưỡng 5%. Hãy đo lại trong cùng điều kiện tải máy.")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
