
import os
import uuid
import subprocess
import tempfile
import shutil
from pathlib import Path
from html import escape

from flask import Flask, request, send_file, after_this_request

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
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <body style="background:#101114;color:white;font-family:Arial;padding:25px">
    <h2 style="color:#ff7777">Մշակման սխալ</h2>
    <p>{escape(str(message))}</p>
    <a href="/" style="color:#35d0a0">Վերադառնալ</a>
    </body></html>
    """


@app.get("/")
def index():
    return """
    <!doctype html>
    <html lang="hy">
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Davs Redaktor</title>
    <style>
    body{margin:0;padding:25px 15px;background:#101114;color:white;font-family:Arial}
    .box{max-width:500px;margin:30px auto;padding:24px;background:#202127;border-radius:16px}
    h1{text-align:center;color:#35d0a0}
    label{display:block;margin-top:20px}
    input,select,button{box-sizing:border-box;width:100%;margin-top:9px;padding:13px;border-radius:9px;border:1px solid #444;background:#303139;color:white;font-size:16px}
    button{margin-top:25px;background:#20b889;border:0;color:#071510;font-weight:bold}
    </style>
    <div class="box">
    <h1>Davs Redaktor</h1>
    <p>Վերբեռնիր տեսանյութը և երաժշտությունը։</p>
    <form action="/process" method="POST" enctype="multipart/form-data">
    <label>Ընտրիր տեսանյութը</label>
    <input type="file" name="video" accept="video/*" required>
    <label>Երաժշտություն (ըստ ցանկության)</label>
    <input type="file" name="music" accept="audio/*">
    <label>Տեսանյութի որակը</label>
    <select name="resolution">
    <option value="1080">Full HD 1080p</option>
    <option value="720">HD 720p</option>
    <option value="480">480p</option>
    </select>
    <label>Ֆիլտր</label>
    <select name="filter">
    <option value="none">Առանց ֆիլտրի</option>
    <option value="cinematic">Cinematic</option>
    <option value="warm">Warm</option>
    <option value="cold">Cold</option>
    <option value="bw">Սև ու սպիտակ</option>
    <option value="sepia">Sepia</option>
    <option value="vivid">Vivid</option>
    </select>
    <button type="submit">Սկսել մշակումը</button>
    </form>
    </div>
    </html>
    """


@app.post("/process")
def process():
    app.logger.info("PROCESS ROUTE STARTED")

    video = request.files.get("video")
    if not video or not video.filename:
        return error_page("Ընտրիր տեսանյութ։"), 400

    job = WORK / uuid.uuid4().hex
    job.mkdir(parents=True, exist_ok=True)

    try:
        source = job / "input_video"
        output = job / "Davs_Redaktor.mp4"
        video.save(source)

        resolution = request.form.get("resolution", "1080")
        sizes = {
            "480": "854:480",
            "720": "1280:720",
            "1080": "1920:1080"
        }
        scale = sizes.get(resolution, "1920:1080")

        filter_name = request.form.get("filter", "none")
        selected_filter = FILTERS.get(filter_name, "null")

        video_filter = (
            f"scale={scale}:force_original_aspect_ratio=decrease,"
            f"pad={scale}:(ow-iw)/2:(oh-ih)/2,"
            f"{selected_filter}"
        )

        music = request.files.get("music")
        cmd = ["ffmpeg", "-y", "-i", str(source)]

        if music and music.filename:
            music_path = job / "music"
            music.save(music_path)
            cmd += ["-stream_loop", "-1", "-i", str(music_path)]
            cmd += ["-map", "0:v:0", "-map", "1:a:0", "-shortest"]
        else:
            cmd += ["-map", "0:v:0", "-map", "0:a?"]

        cmd += [
            "-vf", video_filter,
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "23",
            "-c:a", "aac",
            "-b:a", "192k",
            "-movflags", "+faststart",
            str(output)
        ]

        app.logger.info("Starting FFmpeg processing")
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=1800
        )

        if result.returncode != 0 or not output.exists():
            raise RuntimeError((result.stderr or "FFmpeg error")[-2500:])

        @after_this_request
        def cleanup(response):
            shutil.rmtree(job, ignore_errors=True)
            return response

        app.logger.info("PROCESSING SUCCESS")
        return send_file(
            output,
            as_attachment=True,
            download_name="Davs_Redaktor.mp4",
            mimetype="video/mp4"
        )

    except subprocess.TimeoutExpired:
        shutil.rmtree(job, ignore_errors=True)
        return error_page("Մշակումը շատ երկար տևեց։ Փորձիր ավելի կարճ տեսանյութ։"), 408

    except Exception as exc:
        app.logger.exception("PROCESSING FAILED")
        shutil.rmtree(job, ignore_errors=True)
        return error_page(exc), 500


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
