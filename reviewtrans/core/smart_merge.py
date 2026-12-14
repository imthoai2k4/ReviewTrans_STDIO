"""Ghép nhanh, chỉ chuyển đổi những luồng không tương thích."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

from .encoding import video_args
from .hardware import SOFTWARE, EncoderConfig, family, load_cached, probe_encoder, resolve_encoder
from .models import RenderSettings
from .proc import StopRequested, _rotation, parse_progress_time, probe_data, run


def _concat_line(path: Path) -> str:
    normalized = str(path).replace("\\", "/").replace("'", "'\\''")
    return f"file '{normalized}'"


def pick_merge_encoder(render: RenderSettings, ffmpeg: Path, log, excluded: set[str] | None = None) -> EncoderConfig:
    if render.codec in ("libx264", "libx265"):
        return resolve_encoder(render.codec, None)[0]
    info = load_cached()
    skip = set() if excluded is None else set(excluded)
    while True:
        encoder, note = resolve_encoder(render.codec, info, skip)
        if note:
            log(note)
        if not encoder.hardware:
            return encoder
        executable = Path(encoder.ffmpeg) if encoder.ffmpeg else ffmpeg
        ok, message = probe_encoder(executable, encoder)
        if ok:
            log(f"Mã hoá bằng GPU: {encoder.codec} ({encoder.device})")
            return encoder
        log(f"{encoder.codec} chạy thử lỗi: {message}")
        skip.add(encoder.codec)


@dataclass(frozen=True)
class Video:
    codec: str
    width: int
    height: int
    pixels: str
    fps: Fraction
    sar: str
    rotation: int

    def describe(self) -> str:
        return f"{self.codec} {self.width}×{self.height} {float(self.fps):g} fps {self.pixels}"


@dataclass(frozen=True)
class Audio:
    codec: str
    rate: int
    channels: int
    layout: str
    profile: str


@dataclass
class Clip:
    path: Path
    duration: float
    video: Video
    audio: Audio | None
    video_base: str
    audio_base: str
    headers: str
    video_kbps: int
    audio_kbps: int
    ordered: bool
    frames: int


def inspect_clip(path: Path) -> Clip:
    data = probe_data(path, hash_headers=True)
    streams = data.get("streams", [])
    v = next((s for s in streams if s["codec_type"] == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s["codec_type"] == "audio"), {})
    duration = float(data.get("format", {}).get("duration") or (v or {}).get("duration") or 0)
    if not v or duration <= 0 or not v.get("width") or not v.get("height"):
        raise RuntimeError(f"Không đọc được hình hoặc thời lượng của {path.name}.")
    fps = v.get("r_frame_rate") or "0/0"
    if fps == "0/0":
        fps = v.get("avg_frame_rate") or "0/0"
    if fps == "0/0" or Fraction(fps) <= 0:
        raise RuntimeError(f"Không xác định được FPS của {path.name}.")
    video = Video(v["codec_name"], v["width"], v["height"], v.get("pix_fmt", ""), Fraction(fps),
                  v.get("sample_aspect_ratio") or "1:1", _rotation(v))
    audio = Audio(a["codec_name"], int(a["sample_rate"]), a["channels"], a.get("channel_layout", ""),
                  a.get("profile", "")) if a else None
    audio_kbps = round(int(a.get("bit_rate", 0)) / 1000) or (128 if a else 0)
    kbps = round(int(v.get("bit_rate", 0)) / 1000) or round(path.stat().st_size / 125 / duration - audio_kbps)
    return Clip(path, duration, video, audio, v["time_base"], a.get("time_base", ""),
                v.get("extradata_hash", ""), max(32, kbps), audio_kbps,
                streams == ([v, a] if a else [v]), int(v.get("nb_frames", 0)))


def _run_step(cmd: list[str], duration: float, start: float, end: float, progress, stop, log) -> bool:
    audio_adjustments = 0

    def on_line(line: str) -> None:
        nonlocal audio_adjustments
        if line.startswith("out_time="):
            done = parse_progress_time(line.split("=", 1)[1]) / duration
            progress(start + (end - start) * min(1, max(0, done)), "")
        elif line.startswith("[aost") and "Non-monotonic DTS" in line:
            audio_adjustments += 1
        elif line.startswith("[") or "=" not in line:
            log(line)

    cmd[1:1] = ["-y", "-hide_banner", "-nostats", "-v", "warning", "-progress", "pipe:1"]
    log("$ " + " ".join(cmd))
    ok = run(cmd, stop_event=stop, line_cb=on_line) == 0
    if audio_adjustments:
        log(f"FFmpeg đã điều chỉnh {audio_adjustments} mốc thời gian âm thanh bị chồng lấn.")
    return ok


def _convert(clip: Clip, dest: Path, video: Video, audio: Audio | None, timescale: int,
             encoder: EncoderConfig | None, render: RenderSettings, ffmpeg: Path, kbps: int) -> list[str]:
    cmd = [str(encoder.ffmpeg if encoder and encoder.ffmpeg else ffmpeg)]
    if encoder:
        cmd += encoder.pre_args
    cmd += ["-i", str(clip.path)]
    if audio and not clip.audio:
        cmd += ["-f", "lavfi", "-t", f"{clip.duration:.6f}", "-i", f"anullsrc=r={audio.rate}"]
    cmd += ["-map", "0:V:0"]
    if audio:
        cmd += ["-map", "0:a:0" if clip.audio else "1:a:0"]
    if encoder:
        w, h = video.width, video.height
        filters = [
            f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2",
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2", "setsar=1",
        ]
        if clip.video.fps != video.fps:
            filters.append(f"fps={video.fps}")
        filters.append(encoder.tail)
        # Budget based on this episode, independent of the full-film export settings.
        settings = replace(render, mode="vbr", max_bitrate=round(kbps * 1.3), two_pass=False)
        cmd += ["-vf", ",".join(filters), "-c:v", encoder.codec,
                *video_args(settings, encoder.codec, kbps), *encoder.args]
    else:
        cmd += ["-c:v", "copy"]
    if audio and clip.audio != audio:
        codec = "libmp3lame" if audio.codec == "mp3" else "aac"
        bitrate = min(192, max(32, clip.audio_kbps or 96))
        cmd += ["-c:a", codec, "-ar", str(audio.rate), "-ac", str(audio.channels), "-b:a", f"{bitrate}k"]
    elif audio:
        cmd += ["-c:a", "copy"]
    return cmd + ["-video_track_timescale", str(timescale), str(dest)]


def _compatible(clip: Clip, video: Video, audio: Audio | None, timescale: int) -> bool:
    return (clip.ordered and clip.video == video and clip.audio == audio
            and clip.video_base == f"1/{timescale}" and (not audio or clip.audio_base == f"1/{audio.rate}"))


def _inline_hevc(clips: list[Clip], work: Path, ffmpeg: Path, start: float, progress, stop, log) -> None:
    # concat automatically injects AVC headers only. For HEVC, include VPS/SPS/PPS
    # at keyframes where MP4's first configuration is insufficient, and restore
    # the original configuration on the transition back. No picture is encoded.
    first = previous = clips[0].headers
    step = (85 - start) / len(clips)
    for i, clip in enumerate(clips):
        if clip.headers != first or clip.headers != previous:
            dest = work / f"headers_{i}.mp4"
            cmd = [str(ffmpeg), "-i", str(clip.path), "-map", "0:v:0", "-map", "0:a:0?",
                   "-c", "copy", "-bsf:v", "hevc_mp4toannexb", "-tag:v", "hev1",
                   "-video_track_timescale", str(Fraction(clip.video_base).denominator), str(dest)]
            if not _run_step(cmd, clip.duration, start + i * step, start + (i + 1) * step, progress, stop, log):
                raise RuntimeError(f"Không thể đóng gói thông số HEVC cho {clip.path.name}.")
            clip.path = dest
        previous = clip.headers


def _target(clips: list[Clip]) -> tuple[Video, Audio | None, int]:
    # Ties follow playlist order. Choose audio independently to avoid encoding
    # pictures just because a soundtrack is absent or has another sample rate.
    video = Counter(c.video for c in clips).most_common(1)[0][0]
    tracks = Counter(c.audio for c in clips if c.audio)
    audio = tracks.most_common(1)[0][0] if tracks else None
    if audio and any(c.audio != audio for c in clips):
        if audio.codec not in ("aac", "mp3") or (audio.codec == "aac" and audio.profile != "LC"):
            audio = Audio("aac", 48000, 2, "stereo", "LC")
    bases = Counter(c.video_base for c in clips if c.video == video)
    timescale = Fraction(bases.most_common(1)[0][0]).denominator
    return video, audio, timescale


_FALLBACK = "Hãy bật “Mã hoá lại toàn bộ” để ghép các định dạng này."


def _prepare(clips: list[Clip], work: Path, ffmpeg: Path, render: RenderSettings, log, progress, stop) -> float:
    video, audio, timescale = _target(clips)
    changed = sum(c.video != video for c in clips)
    log(f"Chuẩn ghép: {video.describe()}. Giữ nguyên hình {len(clips)-changed}/{len(clips)} tập, "
        f"mã hoá lại hình {changed} tập.")
    encoder = None
    if changed:
        if (video.codec not in ("h264", "hevc") or video.pixels != "yuv420p" or video.rotation
                or video.sar != "1:1" or video.width % 2 or video.height % 2):
            raise RuntimeError(f"Không thể tự chuyển sang {video.describe()}. {_FALLBACK}")
        requested = render.codec
        if family(requested) != video.codec:
            requested = ("auto_hevc" if video.codec == "hevc" else "auto") if render.prefer_gpu else SOFTWARE[video.codec]
        encoder = pick_merge_encoder(replace(render, video_codec=requested), ffmpeg, log)

    same_headers = len({c.headers for c in clips}) == 1
    if video.codec not in ("h264", "hevc") and not same_headers:
        raise RuntimeError(f"Thông số giải mã {video.codec} khác nhau. {_FALLBACK}")
    # Identical MKV streams can be joined directly with their original time base.
    direct = (not changed and all(c.ordered and c.audio == audio and c.video_base == clips[0].video_base
              and c.audio_base == clips[0].audio_base for c in clips)
              and (video.codec != "hevc" or same_headers))
    jobs = [] if direct else [i for i, c in enumerate(clips) if not _compatible(c, video, audio, timescale)]
    for pos, i in enumerate(jobs):
        c = clips[i]
        encode = c.video != video
        reason = []
        if encode:
            reason.append(f"mã hoá hình {c.video.describe()} → {video.describe()} ở khoảng {c.video_kbps} kbps")
        if c.audio != audio:
            reason.append("chuyển âm thanh" if c.audio else "thêm khoảng lặng")
        log(f"[{pos+1}/{len(jobs)}] {c.path.name}: {', '.join(reason) or 'đồng bộ luồng, giữ nguyên hình'}.")
        dest = work / f"clip_{i}.mp4"
        start, end = 5 + 75 * pos / len(jobs), 5 + 75 * (pos + 1) / len(jobs)
        kbps = c.video_kbps
        retried = False
        while True:
            cmd = _convert(c, dest, video, audio, timescale, encoder if encode else None, render, ffmpeg, kbps)
            if not _run_step(cmd, c.duration, start, end, progress, stop, log):
                if encode and encoder and encoder.hardware:
                    log(f"{encoder.codec} gặp lỗi, thử lại bằng CPU.")
                    encoder = EncoderConfig(SOFTWARE[video.codec])
                    continue
                raise RuntimeError(f"Không xử lý được {c.path.name}. {_FALLBACK}")
            ratio = dest.stat().st_size / c.path.stat().st_size
            if encode and not retried and ratio > 1.1 and kbps > 32:
                kbps = max(32, round(kbps * 0.97 / ratio))
                log(f"{c.path.name} vượt 110% dung lượng gốc, thử lại từ nguồn ở {kbps} kbps.")
                retried = True
                continue
            break
        converted = inspect_clip(dest)
        if not _compatible(converted, video, audio, timescale) or abs(converted.duration - c.duration) > 0.5:
            raise RuntimeError(f"Thông số sau chuyển đổi của {c.path.name} chưa khớp. {_FALLBACK}")
        clips[i] = converted

    start = 80 if jobs else 5
    if video.codec == "hevc" and len({c.headers for c in clips}) > 1:
        log("Bổ sung thông số giải mã HEVC ở các điểm chuyển mà không nén lại hình.")
        _inline_hevc(clips, work, ffmpeg, start, progress, stop, log)
        return 85
    return start


def smart_merge(paths: list[str], staged: Path, ffmpeg: Path, render: RenderSettings, log, progress, stop) -> None:
    if not paths:
        raise RuntimeError("Chưa chọn video để ghép.")
    clips = []
    log(f"Kiểm tra thông số của {len(paths)} video…")
    for i, path in enumerate(paths):
        if stop is not None and stop.is_set():
            raise StopRequested()
        clips.append(inspect_clip(Path(path).absolute()))
        progress(5 * (i + 1) / len(paths), "")

    total_bytes = sum(c.path.stat().st_size for c in clips)
    start = _prepare(clips, staged.parent, ffmpeg, render, log, progress, stop)
    concat = staged.parent / "list.txt"
    concat.write_text("\n".join(_concat_line(c.path) for c in clips) + "\n", encoding="utf-8")
    log(f"Ghép nhanh {len(clips)} video…")
    cmd = [str(ffmpeg), "-f", "concat", "-safe", "0", "-i", str(concat), "-map", "0:v:0", "-map", "0:a:0?",
           "-c", "copy"]
    if clips[0].video.codec == "hevc" and staged.suffix.lower() == ".mp4":
        cmd += ["-tag:v", "hev1"]
    total = sum(c.duration for c in clips)
    if not _run_step(cmd + [str(staged)], total, start, 99, progress, stop, log):
        raise RuntimeError(f"Ghép video thất bại. {_FALLBACK}")
    result = inspect_clip(staged)
    if result.frames and all(c.frames for c in clips) and result.frames != sum(c.frames for c in clips):
        raise RuntimeError(f"Số khung hình sau ghép không khớp. {_FALLBACK}")
    if abs(result.duration - total) > max(0.5, total * 0.001) or bool(result.audio) != bool(clips[0].audio):
        raise RuntimeError(f"Thời lượng hoặc âm thanh sau ghép không khớp. {_FALLBACK}")
    if stop is not None and stop.is_set():
        raise StopRequested()
    size = staged.stat().st_size
    log(f"Dung lượng sau ghép: {size / 1e6:.1f} MB ({size / total_bytes:.1%} tổng dung lượng gốc).")
