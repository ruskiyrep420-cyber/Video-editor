import os, uuid, subprocess, tempfile, shutil
from pathlib import Path
from flask import Flask, render_template, request, send_file, flash, redirect, url_for

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret")
app.config["MAX_CONTENT_LENGTH"] = 800 * 1024 * 1024
WORK = Path(tempfile.gettempdir()) / "davs_redaktor"
WORK.mkdir(exist_ok=True)

FILTERS = {
    "none": "null",
    "cinematic": "eq=contrast=1.12:saturation=1.15:brightness=0.02",
    "warm": "colorbalance=rs=0.08:gs=0.02:bs=-0.06",
    "cold": "colorbalance=rs=-0.04:gs=0.01:bs=0.08",
    "bw": "hue=s=0",
    "sepia": "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131",
    "vivid": "eq=saturation=1.45:contrast=1.08",
}

@app.get("/")
def index():
    return render_template("index.html", filters=FILTERS)

@app.post("/process")
def process():
    video = request.files.get("video")
    if not video or not video.filename:
        flash("Ընտրիր MP4 տեսանյութ։")
        return redirect(url_for("index"))

    job = WORK / uuid.uuid4().hex
    job.mkdir(parents=True, exist_ok=True)
    try:
        source = job / "input_video"
        video.save(source)
        output = job / "Davs_Redaktor.mp4"

        resolution = request.form.get("resolution", "1080")
        sizes = {"720": "1280:720", "1080": "1920:1080", "1440": "2560:1440"}
        scale = sizes.get(resolution, "1920:1080")
        filter_name = request.form.get("filter", "none")
        vf = FILTERS.get(filter_name, "null")
        vf = f"scale={scale}:force_original_aspect_ratio=decrease,pad={scale}:(ow-iw)/2:(oh-ih)/2,{vf}"

        music = request.files.get("music")
        cmd = ["ffmpeg", "-y", "-i", str(source)]
        if music and music.filename:
            music_path = job / "music"
            music.save(music_path)
            cmd += ["-stream_loop", "-1", "-i", str(music_path)]
            cmd += ["-map", "0:v:0", "-map", "1:a:0", "-shortest"]
        else:
            cmd += ["-map", "0:v:0", "-map", "0:a?"]
        cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "21", "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", str(output)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if result.returncode != 0 or not output.exists():
            raise RuntimeError((result.stderr or "FFmpeg processing failed")[-2500:])
        return send_file(output, as_attachment=True, download_name="Davs_Redaktor.mp4")
    except subprocess.TimeoutExpired:
        flash("Տեսանյութի մշակումը շատ երկար տևեց։ Փորձիր ավելի կարճ կամ փոքր MP4։")
        return redirect(url_for("index"))
    except Exception as exc:
        app.logger.exception("Processing failed")
        flash("Մշակման սխալ․ " + str(exc)[:500])
        return redirect(url_for("index"))
    finally:
        # Keep the output until the response has been sent by Flask; cleanup is deferred.
        pass

@app.get("/health")
def health():
    return {"status": "ok"}

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
