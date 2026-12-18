from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "200"))
ALLOWED_VIDEO = {".mp4", ".mov", ".m4v", ".webm"}

app = FastAPI(title="SubEasy AI", version="0.1.0", description="Cloud subtitle studio MVP")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class EmphasisRequest(BaseModel):
    language: str = Field(default="auto", max_length=20)
    segments: list[dict[str, Any]]


class ExportRequest(BaseModel):
    filename: str = "subeasy-export.srt"
    segments: list[dict[str, Any]]


def _ffmpeg_path() -> str:
    path = shutil.which("ffmpeg")
    if not path:
        raise HTTPException(500, "ไม่พบ FFmpeg บนเซิร์ฟเวอร์ กรุณาติดตั้ง FFmpeg ก่อน")
    return path


def _srt_time(seconds: float) -> str:
    ms = max(0, round(float(seconds) * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{ms:03}"


def _segments_to_srt(segments: list[dict[str, Any]]) -> str:
    rows = []
    for index, segment in enumerate(segments, start=1):
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        start = _srt_time(float(segment.get("start", 0)))
        end = _srt_time(float(segment.get("end", 0.5)))
        rows.append(f"{index}\n{start} --> {end}\n{text}\n")
    return "\n".join(rows)


@app.get("/")
def home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "product": "SubEasy AI", "version": app.version,
            "ai_configured": bool(os.getenv("OPENAI_API_KEY")),
            "ffmpeg_available": bool(shutil.which("ffmpeg"))}


@app.post("/api/transcribe")
async def transcribe(file: UploadFile = File(...), language: str = "auto"):
    """Extract audio from an uploaded video and transcribe it in the cloud."""
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise HTTPException(503, "ยังไม่ได้ตั้งค่า OPENAI_API_KEY บนเซิร์ฟเวอร์")

    suffix = Path(file.filename or "video.mp4").suffix.lower()
    if suffix not in ALLOWED_VIDEO:
        raise HTTPException(415, "รองรับไฟล์ MP4, MOV, M4V และ WEBM")

    tmp_dir = Path(tempfile.mkdtemp(prefix="subeasy-"))
    video_path = tmp_dir / f"input{suffix}"
    audio_path = tmp_dir / "audio.mp3"
    try:
        size = 0
        with video_path.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_MB * 1024 * 1024:
                    raise HTTPException(413, f"ไฟล์ใหญ่เกิน {MAX_UPLOAD_MB} MB")
                out.write(chunk)

        command = [_ffmpeg_path(), "-y", "-i", str(video_path), "-vn", "-ac", "1",
                   "-ar", "16000", "-b:a", "64k", str(audio_path)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=600)
        if result.returncode != 0 or not audio_path.exists():
            raise HTTPException(422, "ไม่สามารถอ่านเสียงจากวิดีโอนี้ได้")
        if audio_path.stat().st_size > 24 * 1024 * 1024:
            raise HTTPException(413, "ไฟล์เสียงหลังแปลงมีขนาดเกิน 24 MB สำหรับ MVP นี้")

        from openai import OpenAI
        client = OpenAI(api_key=api_key)
        kwargs: dict[str, Any] = {
            "model": "whisper-1",
            "file": audio_path.open("rb"),
            "response_format": "verbose_json",
            "timestamp_granularities": ["segment", "word"],
        }
        if language in {"th", "en"}:
            kwargs["language"] = language
        transcription = client.audio.transcriptions.create(**kwargs)
        segments = []
        for item in (getattr(transcription, "segments", None) or []):
            segments.append({"start": float(item.start), "end": float(item.end),
                             "text": str(item.text).strip(), "words": []})
        words = getattr(transcription, "words", None) or []
        # Keep word timestamps attached to their containing sentence where possible.
        for word in words:
            word_data = {"start": float(word.start), "end": float(word.end), "text": str(word.word)}
            for segment in segments:
                if word_data["start"] >= segment["start"] - 0.05 and word_data["end"] <= segment["end"] + 0.05:
                    segment["words"].append(word_data)
                    break
        if not segments and getattr(transcription, "text", ""):
            segments = [{"start": 0, "end": 1, "text": transcription.text, "words": []}]
        return {"language": getattr(transcription, "language", language),
                "text": getattr(transcription, "text", ""), "segments": segments}
    except HTTPException:
        raise
    except subprocess.TimeoutExpired:
        raise HTTPException(408, "ใช้เวลาแปลงเสียงนานเกินไป")
    except Exception as exc:
        raise HTTPException(502, f"AI transcription error: {str(exc)[:240]}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


@app.post("/api/emphasis")
def suggest_emphasis(request: EmphasisRequest):
    """Return proposed emphasis words. The user must approve suggestions in the UI."""
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise HTTPException(503, "ยังไม่ได้ตั้งค่า OPENAI_API_KEY บนเซิร์ฟเวอร์")
    if len(request.segments) > 500:
        raise HTTPException(413, "มีข้อความมากเกินไป กรุณาแบ่งประมวลผล")
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key)
        prompt_segments = [{"id": s.get("id", i), "text": str(s.get("text", ""))}
                           for i, s in enumerate(request.segments)]
        response = client.chat.completions.create(
            model=os.getenv("OPENAI_TEXT_MODEL", "gpt-4o-mini"),
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": (
                    "You are a subtitle emphasis editor. Identify only a few meaningful keywords "
                    "per sentence that deserve visual emphasis. Use semantic importance and context; "
                    "do not assume loud words are important. Preserve exact text spans and language. "
                    "Return JSON {\"suggestions\":[{\"segment_id\":number,\"word\":string,"
                    "\"reason\":string,\"effect\":\"highlight\"|\"pop\"|\"scale\","
                    "\"confidence\":number}]}. Never rewrite the sentence. Usually 0-2 suggestions per segment."
                )},
                {"role": "user", "content": json.dumps({"language": request.language,
                                                            "segments": prompt_segments}, ensure_ascii=False)}
            ],
            temperature=0.2,
        )
        data = json.loads(response.choices[0].message.content or "{}")
        allowed_ids = {s.get("id", i) for i, s in enumerate(request.segments)}
        clean = []
        for suggestion in data.get("suggestions", []):
            if suggestion.get("segment_id") not in allowed_ids:
                continue
            if suggestion.get("effect") not in {"highlight", "pop", "scale"}:
                suggestion["effect"] = "highlight"
            suggestion["confidence"] = max(0, min(1, float(suggestion.get("confidence", 0.5))))
            clean.append(suggestion)
        return {"suggestions": clean}
    except Exception as exc:
        raise HTTPException(502, f"AI emphasis error: {str(exc)[:240]}")


@app.post("/api/export-srt")
def export_srt(request: ExportRequest):
    content = _segments_to_srt(request.segments)
    if not content.strip():
        raise HTTPException(400, "ไม่มีข้อความซับสำหรับส่งออก")
    name = Path(request.filename).name
    if not name.lower().endswith(".srt"):
        name += ".srt"
    from fastapi.responses import Response
    return Response(content=content, media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
