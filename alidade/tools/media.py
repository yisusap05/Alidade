from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

from ..config import Config
from ..processes import ConversionError, NoChanges, run_action, current_task

_PAIR = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
_H264 = ["-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
_AAC = ["-c:a", "aac", "-b:a", "160k"]


def _ffmpeg() -> str:
    from ..converters import find_ffmpeg

    path = find_ffmpeg(Config.load())
    if path is None:
        raise ConversionError("FFmpeg isn't installed. Get it from Engines.")
    return str(path)


class Info:
    def __init__(self, path: Path) -> None:
        text = run_action([_ffmpeg(), "-hide_banner", "-i", str(path)], timeout=60).stderr
        time_value = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
        self.duration = (
            int(time_value[1]) * 3600 + int(time_value[2]) * 60 + float(time_value[3]) if time_value else 0.0
        )
        self.audio = bool(re.search(r"Stream #.*Audio:", text))
        video = re.search(r"Stream #.*Video:.*?(\d{2,5})x(\d{2,5})", text)
        self.width, self.height = (int(video[1]), int(video[2])) if video else (0, 0)
        frames_list = re.search(r"([\d.]+) fps", text)
        self.fps = float(frames_list[1]) if frames_list else 25.0


def run_it(
    arguments: list[str], target: Path, duration: float = 0.0,
    timeout: float = 7200, cwd: str | None = None,
    segment: tuple[float, float] = (0.0, 1.0),
) -> Path:
    task = current_task()

    def read(line: str) -> None:
        if duration > 0 and line.startswith("out_time_us="):
            value = line.partition("=")[2]
            if value.isdigit():
                done = min(1.0, int(value) / 1e6 / duration)
                task.progress(segment[0] + (segment[1] - segment[0]) * done)

    try:
        process = run_action(
            [_ffmpeg(), "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
             "-progress", "pipe:1", *arguments, str(target)],
            timeout=timeout, on_line=read, cwd=cwd,
        )
    except subprocess.TimeoutExpired as e:
        raise ConversionError("FFmpeg took too long to convert the file.") from e
    if process.returncode != 0 or not target.exists() or target.stat().st_size == 0:
        raise ConversionError(_why(process.stderr))
    return target


def _why(said: str) -> str:
    if "No space left" in said:
        return "The disk is full."
    if re.search(r"Invalid data found|-1145393733|Error at MB|Decoding error|End of file|moov atom|incorrect codec parameters", said):
        return "The file is damaged or not valid: FFmpeg can't read it."
    if "received no packets" in said:
        return "Nothing came out: the file is damaged, or there's nothing in that part of it."
    lines = said.strip().splitlines()
    return "FFmpeg couldn't convert it: " + (re.sub(r"\[[^\]]*@ [^\]]*\] *", "", lines[-1]) if lines else "no details")


def channels(target: Path) -> list[str]:
    shapes = {".wma": "mono|stereo:sample_rates=48000|44100|32000|22050|16000|8000", ".opus": "mono|stereo|5.1"}
    shape = shapes.get(target.suffix.lower().replace("wmv", "wma"))
    return ["-af", f"aformat=channel_layouts={shape}"] if shape else []


def require_audio(info: Info) -> None:
    if not info.audio:
        raise ConversionError("The file has no sound.")


def _require_duration(info: Info) -> None:
    if info.duration <= 0:
        raise ConversionError("Couldn't read the length of the file.")


def video_height(source: Path, target: Path, elevation: int = 720, crf: int = 23) -> Path:
    info = Info(source)
    filter_text = f"scale=-2:'min({elevation},ih)',{_PAIR}"
    return run_it(["-i", str(source), "-vf", filter_text, *_H264, "-crf", str(crf), *_AAC], target, info.duration)


def video_size(source: Path, target: Path, megabytes: float = 10) -> Path:
    info = Info(source)
    _require_duration(info)
    limit = megabytes * 1_000_000
    weighs = source.stat().st_size
    if weighs <= limit and source.suffix.lower() == ".mp4":
        raise NoChanges(f"The video is already under {megabytes:g} MB: send it as it is.")
    total = min(limit * 0.94, weighs * 1.3) * 8 / info.duration / 1000
    audio = 0 if not info.audio else 96 if total > 500 else 48
    video = total - audio
    if video < 60 and weighs > limit:
        raise ConversionError(f"It's too long to fit into {megabytes:g} MB with decent quality.")
    video = max(video, 60)
    elevation = 1080 if video > 3000 else 720 if video > 1200 else 480 if video > 450 else 360
    with tempfile.TemporaryDirectory() as temporary:
        for attempt in range(3):
            filter_text = f"scale=-2:'min({elevation},ih)',{_PAIR}"
            common_ones = ["-i", str(source), "-vf", filter_text, "-c:v", "libx264", "-preset", "medium",
                       "-pix_fmt", "yuv420p", "-b:v", f"{video:.0f}k", "-passlogfile", "pass"]
            run_it([*common_ones, "-pass", "1", "-an", "-f", "matroska"], Path(temporary) / "nulo.mkv",
                   info.duration, cwd=temporary, segment=(0.0, 0.4))
            sound = ["-c:a", "aac", "-b:a", f"{audio}k"] if audio else ["-an"]
            run_it([*common_ones, "-pass", "2", *sound, "-movflags", "+faststart"], target,
                   info.duration, cwd=temporary, segment=(0.4, 1.0))
            if target.stat().st_size <= limit:
                return target
            video *= limit / target.stat().st_size * 0.95
    raise ConversionError(f"Couldn't get it under {megabytes:g} MB.")


def gif(source: Path, target: Path, width: int = 480, fps: int = 14) -> Path:
    info = Info(source)
    base = f"fps={fps},scale='min({width},iw)':-2:flags=lanczos"
    if target.suffix.lower() == ".webp":
        return run_it(["-i", str(source), "-vf", base, "-c:v", "libwebp_anim", "-quality", "75",
                       "-loop", "0", "-an"], target, info.duration)
    filter_text = f"{base},split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4"
    return run_it(["-i", str(source), "-filter_complex", filter_text, "-loop", "0"], target, info.duration)


def vertical(source: Path, target: Path) -> Path:
    info = Info(source)
    filter_text = (
        "split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "gblur=sigma=28,eq=brightness=-0.08[f];"
        "[b]scale=1080:1920:force_original_aspect_ratio=decrease[v];"
        "[f][v]overlay=(W-w)/2:(H-h)/2,setsar=1"
    )
    return run_it(["-i", str(source), "-filter_complex", filter_text, *_H264, "-crf", "21", *_AAC], target, info.duration)


def boomerang(source: Path, target: Path, seconds: float = 3) -> Path:
    filter_text = (
        f"scale=-2:'min(720,ih)',{_PAIR},split[a][b];[b]reverse[r];[a][r]concat=n=2:v=1,"
        "split[c][d];[c][d]concat=n=2:v=1"
    )
    return run_it(["-t", str(seconds), "-i", str(source), "-filter_complex", filter_text, *_H264, "-crf", "21", "-an"],
                  target, seconds * 4)


def velocity(source: Path, target: Path, factor: float = 2.0) -> Path:
    info = Info(source)
    arguments = ["-i", str(source)]
    if info.height:
        arguments += ["-vf", f"setpts=PTS/{factor},{_PAIR}", *_H264, "-crf", "21"]
    if info.audio:
        arguments += ["-af", f"atempo={factor}"]
    return run_it(arguments, target, info.duration / factor)


def mute_it(source: Path, target: Path) -> Path:
    return run_it(["-i", str(source), "-map", "0:v", "-c:v", "copy", "-an"], target, Info(source).duration)


def stabilize(source: Path, target: Path) -> Path:
    info = Info(source)
    with tempfile.TemporaryDirectory() as temporary:
        run_it(["-i", str(source), "-vf", "vidstabdetect=shakiness=6:accuracy=12:result=mov.trf", "-an",
                "-c:v", "libx264", "-preset", "ultrafast", "-f", "matroska"],
               Path(temporary) / "nulo.mkv", info.duration, cwd=temporary, segment=(0.0, 0.4))
        return run_it(["-i", str(source), "-vf",
                       f"vidstabtransform=input=mov.trf:smoothing=20,unsharp=5:5:0.6,{_PAIR}",
                       *_H264, "-crf", "20", *_AAC], target, info.duration, cwd=temporary, segment=(0.4, 1.0))


def contact_sheet(source: Path, target: Path, columns: int = 4, rows: int = 5) -> Path:
    info = Info(source)
    _require_duration(info)
    total = columns * rows
    filter_text = (f"fps={total / info.duration:.6f}:round=up,scale=400:-2,"
              f"tile={columns}x{rows}:padding=8:margin=8:color=0x16181c")
    return run_it(["-i", str(source), "-vf", filter_text, "-frames:v", "1", "-update", "1"], target, info.duration)


def pdf_script(source: Path, target: Path) -> Path:
    import pymupdf

    info = Info(source)
    _require_duration(info)
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        filter_text = "select='eq(n,0)+gt(scene,0.08)',scale='min(1600,iw)':-2,showinfo"
        process = run_action(
            [_ffmpeg(), "-nostdin", "-hide_banner", "-i", str(source), "-an", "-vf", filter_text,
             "-fps_mode", "vfr", "-frames:v", "400", "-q:v", "3", str(folder / "%05d.jpg")],
            timeout=3600,
        )
        frames_list = sorted(folder.glob("*.jpg"))
        if not frames_list:
            raise ConversionError("Couldn't read any frame of the video.")
        times = [float(t) for t in re.findall(r"pts_time:([\d.]+)", process.stderr)]
        with pymupdf.open() as pdf:
            for i, frame_box in enumerate(frames_list):
                map_view = pymupdf.Pixmap(str(frame_box))
                height = 842 * map_view.height / map_view.width
                page = pdf.new_page(width=842, height=height + 26)
                page.insert_image(pymupdf.Rect(0, 0, 842, height), filename=str(frame_box))
                if i < len(times):
                    s = int(times[i])
                    page.insert_text((12, height + 18), f"{s // 3600:02}:{s // 60 % 60:02}:{s % 60:02}", fontsize=11)
            pdf.save(str(target), garbage=3, deflate=True)
    return target


def audio(source: Path, target: Path, kbps: int = 192) -> Path:
    info = Info(source)
    require_audio(info)
    quality = ["-b:a", f"{kbps}k"]
    if target.suffix.lower() == ".ogg":
        quality = ["-q:a", "9" if kbps >= 256 else "6" if kbps >= 160 else "4" if kbps >= 96 else "0"]
    return run_it(["-i", str(source), "-vn", *quality, *channels(target)], target, info.duration)


def _audio_filter(source: Path, target: Path, filter_text: str, factor: float = 1.0) -> Path:
    info = Info(source)
    require_audio(info)
    return run_it(["-i", str(source), "-vn", "-af", filter_text], target, info.duration * factor)


def remove_silences(source: Path, target: Path) -> Path:
    return _audio_filter(
        source, target,
        "silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.15:"
        "stop_periods=-1:stop_duration=0.6:stop_threshold=-42dB:stop_silence=0.3",
    )


def normalize(source: Path, target: Path) -> Path:
    return _audio_filter(source, target, "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000")


def nightcore(source: Path, target: Path) -> Path:
    return _audio_filter(source, target, "aresample=44100,asetrate=44100*1.25,aresample=44100", 0.8)


def slowed_reverb(source: Path, target: Path) -> Path:
    return _audio_filter(
        source, target,
        "aresample=44100,asetrate=44100*0.85,aresample=44100,"
        "aecho=0.8:0.75:60|110|190:0.35|0.25|0.18,alimiter=limit=0.95", 1 / 0.85,
    )


def iphone_tone(source: Path, target: Path) -> Path:
    info = Info(source)
    require_audio(info)
    cut = min(30.0, info.duration or 30.0)
    return run_it(["-t", f"{cut}", "-i", str(source), "-vn", "-af",
                   f"afade=t=out:st={max(0.0, cut - 1.5)}:d=1.5", "-c:a", "aac", "-b:a", "192k", "-f", "ipod"],
                  target, cut)


def spectrogram(source: Path, target: Path) -> Path:
    info = Info(source)
    require_audio(info)
    return run_it(["-i", str(source), "-lavfi", "showspectrumpic=s=1600x720:legend=1:color=magma:scale=log",
                   "-frames:v", "1", "-update", "1"], target, info.duration)


def audiogram(source: Path, target: Path) -> Path:
    info = Info(source)
    require_audio(info)
    filter_text = (
        "color=c=0x12141a:s=1080x1080:r=30[f];"
        "[0:a]aformat=channel_layouts=mono,showwaves=s=960x420:mode=cline:rate=30:"
        "colors=0x7c9bff:scale=sqrt:draw=full,format=rgba,colorkey=black:0.05[o];"
        "[f][o]overlay=(W-w)/2:(H-h)/2:shortest=1,format=yuv420p[v]"
    )
    return run_it(["-i", str(source), "-filter_complex", filter_text, "-map", "[v]", "-map", "0:a",
                   *_H264, "-crf", "21", *_AAC, "-shortest"], target, info.duration)


def merge_audio(sources: list[Path], target: Path) -> Path:
    if len(sources) < 2:
        raise ConversionError("Merging needs at least 2 audio files.")
    duration = 0.0
    entries: list[str] = []
    for path in sources:
        info = Info(path)
        require_audio(info)
        duration += info.duration
        entries += ["-i", str(path)]
    n = len(sources)
    filter_text = "".join(f"[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo[a{i}];" for i in range(n))
    filter_text += "".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[s]"
    return run_it([*entries, "-filter_complex", filter_text, "-map", "[s]"], target, duration)


def trim(source: Path, target: Path, start: float, end: float, exact: bool = True) -> Path:
    info = Info(source)
    _require_duration(info)
    start, end = max(0.0, start), min(info.duration, end)
    length = end - start
    if length < 0.05:
        raise ConversionError("The part you chose is too short.")
    entry = ["-ss", f"{start:.3f}", "-i", str(source), "-t", f"{length:.3f}"]
    if not exact:
        return run_it([*entry, "-map", "0:v:0?", "-map", "0:a?", "-c", "copy", "-avoid_negative_ts", "make_zero"], target, length)
    if info.width and target.suffix.lower() == ".mp4":
        return run_it([*entry, "-vf", _PAIR, *_H264, "-crf", "18", *_AAC], target, length)
    return run_it([*entry, "-map", "0:v:0?", "-map", "0:a?"], target, length)


def strip_view(source: Path, target: Path, chunks: int = 14, height: int = 64) -> Path:
    info = Info(source)
    _require_duration(info)
    if not info.width:
        return run_it(["-i", str(source), "-filter_complex", f"[0:a]aformat=channel_layouts=mono,showwavespic=s=1200x{height}:colors=#4f7cff", "-frames:v", "1"], target)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        from PIL import Image

        frames_list = []
        for n in range(chunks):
            path = Path(temporary) / f"{n}.jpg"
            try:
                run_it(["-ss", f"{info.duration * (n + 0.5) / chunks:.3f}", "-i", str(source), "-frames:v", "1", "-vf", f"scale=-2:{height}"], path)
                with Image.open(path) as frame_box:
                    frames_list.append(frame_box.convert("RGB"))
            except ConversionError:
                current_task().verify()
        if not frames_list:
            raise ConversionError("Couldn't read the frames.")
        width = 1200 // len(frames_list)
        canvas = Image.new("RGB", (width * len(frames_list), height))
        for n, frame_box in enumerate(frames_list):
            is_extra = max(0, (frame_box.width - width) // 2)
            canvas.paste(frame_box.crop((is_extra, 0, is_extra + min(width, frame_box.width), height)), (n * width, 0))
        canvas.save(target)
    return target
