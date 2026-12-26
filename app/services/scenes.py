"""Timed visual scenes derived from narration subtitles (no external services)."""
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Scene:
    start_frame: int
    end_frame: int
    text: str

    @property
    def frames(self):
        return self.end_frame - self.start_frame


def build_scenes(subtitle_path, audio_duration, max_clip_duration=5, fps=30):
    """Cover the whole narration in contiguous, frame-aligned subtitle-based scenes."""
    if not math.isfinite(audio_duration) or audio_duration <= 0 or max_clip_duration <= 0 or fps <= 0:
        raise ValueError("Invalid scene duration")
    if not subtitle_path:
        return []
    total = math.ceil(audio_duration * fps)
    max_frames = max(1, round(max_clip_duration * fps))
    min_frames = min(max_frames, 2 * fps)
    path = Path(subtitle_path)
    if not path.is_file():
        return []
    content = path.read_text(encoding="utf-8-sig")
    cues = []
    for block in re.split(r"\n\s*\n", content.strip()):
        match = re.search(r"(\d+):(\d+):(\d+)[,.](\d{3})\s*-->[^\n]*\n(.+)", block, re.S)
        if not match:
            continue
        h, m, s, ms, spoken = match.groups()
        frame = round((int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000) * fps)
        spoken = " ".join(spoken.split())
        if frame < total and spoken:
            cues.append((frame, spoken))
    if not cues:
        return []
    cues.sort(key=lambda cue: cue[0])
    segments = []
    start = 0
    words = []
    for frame, spoken in cues:
        if words and frame - start >= min_frames:
            segments.append((start, frame, " ".join(words)))
            start, words = frame, []
        words.append(spoken)
    if words:
        segments.append((start, total, " ".join(words)))
    result = []
    for start, end, spoken in segments:
        parts = math.ceil((end - start) / max_frames)
        for idx in range(parts):
            left = start + round((end-start)*idx/parts)
            right = start + round((end-start)*(idx+1)/parts)
            if right > left:
                result.append(Scene(left, right, spoken))
    return result


def parse_queries(response, expected):
    """Require one concrete English search-query pair for every requested scene."""
    if not isinstance(response, str):
        raise ValueError("Invalid scene query response")
    start, end = response.find("["), response.rfind("]")
    if start < 0 or end < start:
        raise ValueError("Scene queries must be a JSON array")
    data = json.loads(response[start:end+1])
    if not isinstance(data, list) or len(data) != expected:
        raise ValueError("Wrong number of scene queries")
    result = []
    for item in data:
        if not isinstance(item, list) or not 1 <= len(item) <= 2:
            raise ValueError("Each scene needs one or two search terms")
        if not all(isinstance(query, str) and 0 < len(query.strip()) <= 100 for query in item):
            raise ValueError("Invalid scene search term")
        result.append(list(dict.fromkeys(query.strip() for query in item)))
    return result

def scene_render_args(source, target, width, height, frames, fps, codec="libx264", threads=2):
    """FFmpeg filter: full blurred canvas plus uncropped, centered original video."""
    if min(width, height, frames, fps) <= 0 or width % 2 or height % 2:
        raise ValueError("Invalid scene frame settings")
    # The background is low resolution before blurring, keeping CPU cost small.
    bw, bh = max(2, width // 16 * 2), max(2, height // 16 * 2)
    radius = min(8, bw // 4, bh // 4)
    graph = (
        f"[0:v]fps={fps},setsar=1,split=2[fill][original];"
        f"[fill]scale={bw}:{bh}:force_original_aspect_ratio=increase:force_divisible_by=2,"
        f"crop={bw}:{bh},boxblur={radius}:2,scale={width}:{height},setsar=1[bg];"
        f"[original]scale={width}:{height}:force_original_aspect_ratio=decrease:"
        "force_divisible_by=2,setsar=1[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[out]"
    )
    return [
        "-hide_banner", "-loglevel", "error", "-y", "-stream_loop", "-1", "-i", str(source),
        "-filter_complex_threads", str(threads or 2), "-filter_complex", graph,
        "-map", "[out]", "-an", "-frames:v", str(frames), "-c:v", codec,
        "-threads", str(threads or 2), "-pix_fmt", "yuv420p", str(target),
    ]
