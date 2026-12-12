"""Tính thông số xuất dùng chung cho xem trước hàng đợi, xuất tập và ghép phim."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .hardware import encoder_vendor, quality_args, speed_args
from .models import RenderSettings

MODES = {
    "quality": "Theo chất lượng (CRF/CQ)", "source": "Theo dung lượng gốc",
    "size": "Theo dung lượng mục tiêu", "vbr": "Bitrate thay đổi (VBR)", "cbr": "Bitrate cố định (CBR)",
}
RESOLUTIONS = {"2160": (3840, 2160), "1440": (2560, 1440), "1080": (1920, 1080),
               "720": (1280, 720), "480": (854, 480)}
FPS = {"source": "Giữ nguyên", "cap30": "Tối đa 30", "24000/1001": "23.976",
       **{str(n): str(n) for n in (24, 25, 30, 50, 60)}}
# MB và kbps dùng đơn vị thập phân. Chừa khoảng 1% cho container.
PAYLOAD = 0.99


def mode_label(s: RenderSettings) -> str:
    return {"quality": f"CRF/CQ {s.crf}", "source": f"{s.source_percent}% dung lượng gốc",
            "size": f"{s.target_mb:g} MB/tập", "vbr": f"VBR {s.bitrate} kbps", "cbr": f"CBR {s.bitrate} kbps"}[s.mode]


def dimensions(s: RenderSettings, width: int, height: int) -> tuple[int, int]:
    if s.resolution == "custom":
        w, h = s.width, s.height
    elif s.resolution in RESOLUTIONS:
        w, h = RESOLUTIONS[s.resolution]
        if width < height:
            w, h = h, w
    else:
        w, h = width, height
    if s.keep_aspect:
        factor = min(w / width, h / height)
        if s.no_upscale:
            factor = min(1.0, factor)
        w, h = round(width * factor), round(height * factor)
    elif s.no_upscale:
        w, h = min(w, width), min(h, height)
    return max(2, w - w % 2), max(2, h - h % 2)


def fps_filter(s: RenderSettings, source_fps: float) -> str:
    if s.fps == "cap30":
        return "fps=30" if source_fps > 30 else ""
    return f"fps={s.fps}" if s.fps != "source" and s.fps in FPS else ""


@dataclass(frozen=True)
class Rate:
    kbps: int = 0
    target: int = 0
    estimated: int = 0
    limited: bool = False


def rate_for(s: RenderSettings, seconds: float, source_bytes: int, audio: bool = True, fraction: float = 1.0) -> Rate:
    if s.mode == "quality":
        return Rate()
    if s.mode not in MODES:
        raise ValueError("Chế độ nén không hợp lệ.")
    audio_k = int(s.audio_bitrate.rstrip("kK")) if audio else 0
    target = 0
    if s.mode in ("size", "source"):
        budget = s.target_mb * 1_000_000 if s.mode == "size" else source_bytes * s.source_percent / 100
        target = round(budget * fraction)
        if seconds <= 0 or target <= 0:
            raise ValueError("Cần thời lượng và dung lượng hợp lệ để tính bitrate video.")
        requested = round(target * 8 * PAYLOAD / seconds / 1000 - audio_k)
        floor = max(32, s.min_bitrate)
    else:
        requested, floor = s.bitrate, 32
    ceiling = s.max_bitrate if s.mode != "cbr" else 0
    if ceiling and ceiling < floor:
        raise ValueError("Bitrate tối đa thấp hơn mức tối thiểu.")
    kbps = max(floor, min(requested, ceiling or requested))
    return Rate(kbps, target, round((kbps + audio_k) * 1000 * seconds / 8 / PAYLOAD), kbps != requested)


def video_args(s: RenderSettings, codec: str, kbps: int) -> list[str]:
    if s.mode == "quality":
        return quality_args(codec, s.crf, s.preset)
    cbr = s.mode == "cbr"
    kind = encoder_vendor(codec)
    args = speed_args(codec, s.preset)
    peak = kbps if cbr else s.max_bitrate
    if kind == "nvenc":
        args += ["-rc", "cbr" if cbr else "vbr"]
        if s.two_pass and not cbr:
            args += ["-multipass", "fullres"]
    elif kind == "amf":
        args += ["-rc", "cbr" if cbr else "vbr_peak"]
        peak = peak or 2 * kbps
    elif kind == "mf":
        args += ["-rate_control", "cbr" if cbr else "pc_vbr" if peak else "u_vbr"]
    args += ["-b:v", f"{kbps}k"]
    if cbr:
        args += ["-minrate", f"{kbps}k"]
        if codec == "libx264":
            args += ["-x264-params", "nal-hrd=cbr"]
        elif codec == "libx265":
            args += ["-x265-params", "strict-cbr=1"]
    if peak:
        args += ["-maxrate", f"{peak}k", "-bufsize", f"{peak * 2}k"]
    return args


def audio_args(s: RenderSettings) -> list[str]:
    return ["-c:a", s.audio_codec, "-b:a", s.audio_bitrate, "-ac", str(s.audio_channels), "-ar", str(s.sample_rate)]


def encode_passes(command: list[str], s: RenderSettings, codec: str) -> list[list[str]]:
    """Thư mục làm việc tạm riêng cho mỗi lần xuất, kể cả file thống kê hai lượt."""
    if not s.two_pass or s.mode in ("quality", "cbr") or codec not in ("libx264", "libx265"):
        return [command]

    def flags(n: int) -> list[str]:
        if codec == "libx265":
            return ["-x265-params", f"pass={n}:stats=video.stats"]
        return ["-pass", str(n), "-passlogfile", "video.stats"]

    return [
        command[:-1] + flags(1) + ["-f", "null", "-"],
        command[:-1] + flags(2) + command[-1:],
    ]


def retry_bitrate(s: RenderSettings, rate: Rate, actual: int) -> int:
    if not (s.retry_oversize and rate.target and actual > rate.target * (1 + s.tolerance / 100)):
        return 0
    lower = max(32, s.min_bitrate, int(rate.kbps * rate.target / actual * 0.97))
    return lower if lower < rate.kbps else 0


def mux_args(path: Path) -> list[str]:
    return ["-movflags", "+faststart"] if path.suffix.lower() == ".mp4" else []
