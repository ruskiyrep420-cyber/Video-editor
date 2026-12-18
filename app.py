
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


def error_page(message):
    return f"""
    <!doctype html>
    <html lang="hy">
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <body style="background:#101114;color:white;font-family:Arial;padding:25px">
    <h2>Մշակման սխալ</h2>
    <p>{escape(str(message))}</p>
    <a href="/" style="color:#35d0a0">Վերադառնալ</a>
    </body>
    </html>
    """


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
            return error_page("Ընտրիր տեսանյութ։"), 400

        source = job / "input_video"
        output = job / "Davs_Redaktor.mp4"
        video.save(source)

        probe = subprocess.run(
            [
                "ffprobe", "-v", "quiet",
                "-print_format", "json",
                "-show_format", "-show_streams",
                str(source)
            ],
            capture_output=True, text=True, check=True
        )

        info = json.loads(probe.stdout)
        duration = float(info["format"]["duration"])
        has_audio = any(
            s.get("codec_type") == "audio"
            for s in info.get("streams", [])
        )

        if duration < 1:
            raise RuntimeError("Տեսանյութը չափազանց կարճ է։")

        # Ավտոմատ կադրերի ընտրություն և հերթականության փոփոխություն
        count = min(6, max(1, int(duration / 3)))
        clip_length = min(3.5, duration / count)

        clips = []
        for i in range(count):
            max_start = max(0, duration - clip_length)
            start = random.uniform(0, max_start) if max_start > 0 else 0
            clips.append((start, clip_length))

        random.shuffle(clips)

        resolution = request.form.get("resolution", "480")
        sizes = {
            "480": "854:480",
            "720": "1280:720",
            "1080": "1920:1080"
        }
        scale = sizes.get(resolution, "854:480")

        filter_name = request.form.get("filter", "none")
        selected_filter = FILTERS.get(filter_name, "null")

        filters = []
        for i, (start, length) in enumerate(clips):
            filters.append(
                f"[0:v]trim=start={start}:duration={length},"
                f"setpts=PTS-STARTPTS,"
                f"scale={scale}:force_original_aspect_ratio=decrease,"
                f"pad={scale}:(ow-iw)/2:(oh-ih)/2,"
                f"{selected_filter},fps=30,format=yuv420p[v{i}]"
            )

            if has_audio:
                filters.append(
                    f"[0:a]atrim=start={start}:duration={length},"
                    f"asetpts=PTS-STARTPTS[a{i}]"
                )

        if has_audio:
            inputs = "".join(
                f"[v{i}][a{i}]" for i in range(count)
            )
            filters.append(
                f"{inputs}concat=n={count}:v=1:a=1[vout][aout]"
            )
        else:
            inputs = "".join(f"[v{i}]" for i in range(count))
            filters.append(
                f"{inputs}concat=n={count}:v=1:a=0[vout]"
            )

        cmd = ["ffmpeg", "-y", "-i", str(source)]

        music = request.files.get("music")
        use_music = music and music.filename

        if use_music:
            music_path = job / "music"
            music.save(music_path)
            cmd += ["-stream_loop", "-1", "-i", str(music_path)]

        cmd += [
            "-filter_complex", ";".join(filters),
            "-map", "[vout]"
        ]

        if use_music:
            cmd += ["-map", "1:a:0", "-shortest"]
        elif has_audio:
            cmd += ["-map", "[aout]"]
        else:
            cmd += ["-an"]

        cmd += [
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "23",
            "-threads", "1",
            "-c:a", "aac",
            "-b:a", "160k",
            "-movflags", "+faststart",
            str(output)
        ]

        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=1800
        )

        if result.returncode != 0 or not output.exists():
            raise RuntimeError((result.stderr or "FFmpeg error")[-2000:])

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
        return error_page("Մշակումը շատ երկար տևեց։"), 408

    except Exception as exc:
        app.logger.exception("PROCESSING FAILED")
        shutil.rmtree(job, ignore_errors=True)
        return error_page(exc), 500


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "10000"))
    )
