import array
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI(title="ClipAI Studio")

BASE_DIR = Path(__file__).parent
PROJECTS_DIR = BASE_DIR / "projects"
STATIC_DIR = BASE_DIR / "static"
PROJECTS_DIR.mkdir(exist_ok=True)
STATIC_DIR.mkdir(exist_ok=True)

ALLOWED = {".mp4", ".mkv", ".mov", ".avi", ".webm"}
jobs = {}  # project_id -> {"status", "progress", "message", "video", "title"}


class YouTubeIn(BaseModel):
    url: str


def new_project():
    pid = uuid.uuid4().hex[:8]
    folder = PROJECTS_DIR / pid
    folder.mkdir(parents=True, exist_ok=True)
    return pid, folder


def download_youtube(pid: str, folder: Path, url: str):
    import yt_dlp

    def hook(d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                jobs[pid]["progress"] = int(d["downloaded_bytes"] * 100 / total)
        elif d["status"] == "finished":
            jobs[pid]["message"] = "Merging video and audio..."

    opts = {
        "format": "bv*[height<=720]+ba/b[height<=720]/b",
        "merge_output_format": "mp4",
        "outtmpl": str(folder / "original.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "progress_hooks": [hook],
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
        video = next(folder.glob("original.*"))
        jobs[pid].update(
            status="ready", progress=100, message="Ready",
            title=info.get("title", "YouTube video"),
            video=f"/projects/{pid}/{video.name}",
        )
    except Exception as e:
        jobs[pid].update(status="error", message=str(e)[:300])


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/youtube")
def add_youtube(body: YouTubeIn):
    url = body.url.strip()
    if "youtube.com" not in url and "youtu.be" not in url:
        raise HTTPException(400, "Please paste a valid YouTube link.")
    pid, folder = new_project()
    jobs[pid] = {"status": "downloading", "progress": 0, "message": "Downloading...", "title": "", "video": ""}
    threading.Thread(target=download_youtube, args=(pid, folder, url), daemon=True).start()
    return {"project_id": pid}


@app.post("/api/upload")
def upload(file: UploadFile = File(...)):
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED:
        raise HTTPException(400, f"Unsupported format. Use one of: {sorted(ALLOWED)}")
    pid, folder = new_project()
    with (folder / f"original{ext}").open("wb") as f:
        shutil.copyfileobj(file.file, f)
    jobs[pid] = {
        "status": "ready", "progress": 100, "message": "Ready",
        "title": file.filename, "video": f"/projects/{pid}/original{ext}",
    }
    return {"project_id": pid}


@app.get("/api/projects/{pid}")
def project(pid: str):
    if pid not in jobs:
        raise HTTPException(404, "Project not found")
    return jobs[pid]


LENGTHS = {15, 30, 45, 60, 90, 120}


class ClipIn(BaseModel):
    length: int
    count: int = 5
    fmt: str = "normal"  # "normal" or "shorts"


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    return float(out.stdout.strip())


def loudness_per_second(path: Path, duration: float, on_progress):
    rate = 1000
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
           "-ar", str(rate), "-f", "s16le", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    levels = []
    while True:
        data = p.stdout.read(rate * 2)  # exactly 1 second of audio
        if not data:
            break
        a = array.array("h")
        a.frombytes(data[: len(data) // 2 * 2])
        levels.append(sum(map(abs, a)) / max(len(a), 1))
        on_progress(min(len(levels) / max(duration, 1), 1))
    p.wait()
    return levels


def pick_windows(levels, length, count):
    n = len(levels)
    if n <= length:
        return [(0, max(n, 1))]
    prefix = [0]
    for v in levels:
        prefix.append(prefix[-1] + v)
    scores = sorted(((prefix[i + length] - prefix[i], i) for i in range(n - length + 1)), reverse=True)
    starts = []
    for _, i in scores:
        if all(abs(i - s) >= length for s in starts):
            starts.append(i)
        if len(starts) == count:
            break
    return [(s, length) for s in sorted(starts)]


def make_clips(pid: str, length: int, count: int, fmt: str):
    job = jobs[pid]
    try:
        src = next((PROJECTS_DIR / pid).glob("original.*"))
        duration = probe_duration(src)
        job["clip_message"] = "Listening for the best moments..."
        levels = loudness_per_second(src, duration, lambda f: job.update(clip_progress=int(f * 30)))
        wins = pick_windows(levels, length, count)
        out_dir = PROJECTS_DIR / pid / "clips"
        out_dir.mkdir(exist_ok=True)
        for k, (start, dur) in enumerate(wins, 1):
            job["clip_message"] = f"Cutting clip {k} of {len(wins)}..."
            out = out_dir / f"clip{k}_{length}s_{fmt}_{int(time.time())}.mp4"
            vf = ["-vf", "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,setsar=1"] if fmt == "shorts" else []
            cmd = ["ffmpeg", "-y", "-v", "error", "-ss", str(start), "-t", str(dur), "-i", str(src), *vf,
                   "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(out)]
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
            for line in p.stdout:
                if line.startswith("out_time_us="):
                    try:
                        t = int(line.split("=")[1]) / 1e6
                    except ValueError:
                        continue
                    frac = min(t / dur, 1)
                    job["clip_progress"] = int(30 + ((k - 1) + frac) / len(wins) * 70)
            p.wait()
            if p.returncode != 0:
                raise RuntimeError(f"FFmpeg could not cut clip {k}")
            job["clips"].append({"url": f"/projects/{pid}/clips/{out.name}", "start": start, "end": start + dur})
        job.update(clip_status="done", clip_progress=100, clip_message="Done")
    except Exception as e:
        job.update(clip_status="error", clip_message=str(e)[:300])


@app.post("/api/projects/{pid}/clips")
def create_clips(pid: str, body: ClipIn):
    job = jobs.get(pid)
    if not job or job["status"] != "ready":
        raise HTTPException(400, "Video is not ready yet.")
    if body.length not in LENGTHS:
        raise HTTPException(400, "Choose a valid clip length.")
    if not 1 <= body.count <= 10:
        raise HTTPException(400, "Number of clips must be between 1 and 10.")
    if body.fmt not in ("normal", "shorts"):
        raise HTTPException(400, "Choose a valid video size.")
    if job.get("clip_status") == "working":
        raise HTTPException(400, "Already working on clips.")
    job.update(clip_status="working", clip_progress=0, clip_message="Starting...", clips=[])
    threading.Thread(target=make_clips, args=(pid, body.length, body.count, body.fmt), daemon=True).start()
    return {"ok": True}


app.mount("/projects", StaticFiles(directory=PROJECTS_DIR), name="projects")
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="ui")