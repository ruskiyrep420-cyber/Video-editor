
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
        raise RuntimeError((result.stderr or "FFmpeg error")[-2000:])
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

        if duration < 1:
            raise RuntimeError("Տեսանյութը չափազանց կարճ է։")

        has_audio = any(
            s.get("codec_type") == "audio"
            for s in info.get("streams", [])
        )

        resolution = request.form.get("resolution", "480")
        sizes = {
            "480": "854:480",
            "720": "1280:720",
            "1080": "1920:1080"
        }
        scale = sizes.get(resolution, "854:480")

        filter_name = request.form.get("filter", "none")
        selected_filter = FILTERS.get(filter_name, "null")

        # Երեք փուլ՝ 25% / 50% / 25%
        sections = [
            (0, duration * 0.25, 3),
            (duration * 0.25, duration * 0.75, 6),
            (duration * 0.75, duration, 3),
        ]

        clips = []
        for section_start, section_end, interval in sections:
            pos = section_start
            while pos < section_end:
                length = min(interval, section_end - pos)
                clips.append((pos, length))
                pos += length

        # Խառնում ենք հատվածների հերթականությունը
        random.shuffle(clips)

        concat_file = job / "clips.txt"
        clip_files = []

        for i, (start, length) in enumerate(clips):
            clip = job / f"clip_{i:04d}.mp4"

            cmd = [
                "ffmpeg", "-y",
                "-ss", str(start),
                "-i", str(source),
                "-t", str(length),
                "-map", "0:v:0",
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
                "-crf", "25",
                "-threads", "1",
            ]

            if has_audio:
                cmd += ["-c:a", "aac", "-b:a", "128k"]
            else:
                cmd += ["-an"]

            cmd += ["-avoid_negative_ts", "make_zero", str(clip)]

            run(cmd)
            clip_files.append(clip)

        with open(concat_file, "w", encoding="utf-8") as f:
            for clip in clip_files:
                safe_path = str(clip).replace("'", "'\\''")
                f.write(f"file '{safe_path}'\n")

        joined = job / "joined.mp4"

        run([
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0",
            "-i", str(concat_file),
            "-c", "copy",
            str(joined)
        ])

        music = request.files.get("music")

        if music and music.filename:
            music_path = job / "music"
            music.save(music_path)

            cmd = [
                "ffmpeg", "-y",
                "-i", str(joined),
                "-stream_loop", "-1",
                "-i", str(music_path),
                "-map", "0:v:0",
                "-map", "1:a:0",
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "160k",
                "-shortest",
                "-movflags", "+faststart",
                str(output)
            ]
            run(cmd)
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
