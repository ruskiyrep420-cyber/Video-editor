
import os
import uuid
import json
import random
import shutil
import subprocess
import tempfile
from pathlib import Path
from html import escape

from flask import Flask, request, send_file, after_this_request, render_template

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 800 * 1024 * 1024

WORK = Path(tempfile.gettempdir()) / "davs_redaktor"
WORK.mkdir(exist_ok=True)

FILTERS = {
    "none": "null",
    "cinematic": "eq=contrast=1.12:saturation=1.15:brightness=0.02",
    "warm": "colorbalance=rs=0.08:gs=0.02:bs=-0.06",
    "cold": "colorbalance=rs=-0.04:gs=0.01:bs=0.08",
    "bw": "hue=s=0",
    "gray": "hue=s=0",
    "sepia": "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131",
    "vivid": "eq=saturation=1.45:contrast=1.08",
}


def run(cmd):
    result = subprocess.run(
        cmd, capture_output=True, text=True, timeout=1800
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or "FFmpeg error")[-2500:])
    return result


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/process")
def process():
    job = WORK / uuid.uuid4().hex
    job.mkdir(parents=True, exist_ok=True)

    try:
        video = request.files.get("video")
        if not video or not video.filename:
            raise RuntimeError("Ընտրիր տեսանյութ։")

        source = job / "input.mp4"
        joined = job / "joined.mp4"
        output = job / "Davs_Auto_Montage.mp4"
        video.save(source)

        probe = run([
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format", "-show_streams",
            str(source)
        ])

        info = json.loads(probe.stdout)
        duration = float(info["format"]["duration"])

        if duration < 2:
            raise RuntimeError("Տեսանյութը շատ կարճ է։")

        has_audio = any(
            s.get("codec_type") == "audio"
            for s in info.get("streams", [])
        )

        # Օգտագործում է կայքում ընտրված որակը
        resolution = request.form.get("resolution", "1080")

        sizes = {
            "480": "854:480",
            "720": "1280:720",
            "1080": "1920:1080"
        }

        if resolution not in sizes:
            resolution = "1080"

        scale = sizes[resolution]

        filter_name = request.form.get("filter", "none")
        selected_filter = FILTERS.get(filter_name, "null")

        # Սկիզբ՝ 3 վրկ, մեջտեղ՝ 6 վրկ, վերջ՝ 3 վրկ
        phases = [
            (0, duration * 0.25, 3),
            (duration * 0.25, duration * 0.75, 6),
            (duration * 0.75, duration, 3)
        ]

        segments = []

        for phase_start, phase_end, interval in phases:
            pos = phase_start

            while pos < phase_end - 0.001:
                end = min(pos + interval, phase_end)
                segments.append((pos, end))
                pos = end

        # Խառնում ենք հատվածները յուրաքանչյուր փուլի ներսում
        phase_groups = []
        offset = 0

        for phase_start, phase_end, interval in phases:
            count = sum(
                1 for start, end in segments
                if start >= phase_start - 0.001
                and end <= phase_end + 0.001
            )

            indexes = list(range(offset, offset + count))
            random.shuffle(indexes)
            phase_groups.extend(indexes)
            offset += count

        cut_points = [end for start, end in segments[:-1]]

        pattern = str(job / "part_%04d.mp4")

        # Բաժանում և մշակում մեկ FFmpeg գործընթացով
        cmd = [
            "ffmpeg", "-y",
            "-i", str(source),
            "-map", "0:v:0"
        ]

        if has_audio:
            cmd += ["-map", "0:a:0?"]

        cmd += [
            "-vf",
            f"scale={scale}:force_original_aspect_ratio=decrease,"
            f"pad={scale}:(ow-iw)/2:(oh-ih)/2,"
            f"{selected_filter},fps=30,format=yuv420p",
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "23",
            "-threads", "1",
            "-force_key_frames",
            ",".join(str(t) for t in cut_points),
        ]

        if has_audio:
            cmd += ["-c:a", "aac", "-b:a", "128k"]
        else:
            cmd += ["-an"]

        cmd += [
            "-f", "segment",
            "-segment_times", ",".join(str(t) for t in cut_points),
            "-segment_time_delta", "0.05",
            "-reset_timestamps", "1",
            pattern
        ]

        run(cmd)

        part_files = sorted(job.glob("part_*.mp4"))

        if len(part_files) != len(segments):
            raise RuntimeError(
                f"Հատվածների քանակը չի համընկնում։ "
                f"Սպասվում էր {len(segments)}, ստացվեց {len(part_files)}։"
            )

        concat_file = job / "concat.txt"

        with open(concat_file, "w", encoding="utf-8") as f:
            for index in phase_groups:
                part = part_files[index]
                safe_path = str(part).replace("'", "'\\''")
                f.write(f"file '{safe_path}'\n")

        run([
            "ffmpeg", "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", str(concat_file),
            "-c", "copy",
            "-movflags", "+faststart",
            str(joined)
        ])

        music = request.files.get("music")

        if music and music.filename:
            music_path = job / "music"
            music.save(music_path)

            run([
                "ffmpeg", "-y",
                "-i", str(joined),
                "-stream_loop", "-1",
                "-i", str(music_path),
                "-map", "0:v:0",
                "-map", "1:a:0",
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "128k",
                "-shortest",
                "-movflags", "+faststart",
                str(output)
            ])
        else:
            shutil.copy2(joined, output)

        @after_this_request
        def cleanup(response):
            shutil.rmtree(job, ignore_errors=True)
            return response

        return send_file(
            output,
            as_attachment=True,
            download_name="Davs_Auto_Montage.mp4",
            mimetype="video/mp4"
        )

    except subprocess.TimeoutExpired:
        shutil.rmtree(job, ignore_errors=True)
        return "Մշակումը շատ երկար տևեց։", 408

    except Exception as exc:
        app.logger.exception("PROCESSING FAILED")
        shutil.rmtree(job, ignore_errors=True)
        return (
            f"<h3>Մշակման սխալ</h3><p>{escape(str(exc))}</p>",
            500
        )


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "10000"))
    )
