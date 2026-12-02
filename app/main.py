"""Private, single-user translation app. Bind to loopback and use an SSH tunnel."""
import asyncio
from collections import Counter
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
from urllib.parse import urlparse
import wave

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

ROOT = Path(__file__).resolve().parent.parent
LANGUAGES = {"ms": "Malay", "ml": "Malayalam", "en": "English"}
MODEL_URL = os.getenv("MODEL_URL", "http://127.0.0.1:8081").rstrip("/")
if urlparse(MODEL_URL).hostname not in {"127.0.0.1", "localhost", "::1"}:
    raise RuntimeError("MODEL_URL must point to a local server; external translation is disabled.")
WHISPER_BIN = os.getenv("WHISPER_BIN", str(ROOT / "vendor/whisper.cpp/build/bin/whisper-cli"))
WHISPER_MODEL = os.getenv("WHISPER_MODEL", str(ROOT / "models/ggml-base.bin"))
THREADS = str(max(1, min(os.cpu_count() or 1, 4)))
MAX_UPLOAD = 12 * 1024**2
MAX_TEXT = 20_000
TOKEN = secrets.token_urlsafe(32)
busy = asyncio.Lock()
PLACEHOLDERS = re.compile(r"\{\{[^{}\n]+\}\}|\$\{[^{}\n]+\}|\{[^{}\n]+\}|%(?:\d+\$)?[sdif]")

app = FastAPI(title="Bahasa · Local translator", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"])
app.mount("/static", StaticFiles(directory=ROOT / "app/static"), name="static")


@app.middleware("http")
async def private_browser_boundary(request: Request, call_next):
    if request.method not in {"GET", "HEAD"}:
        if not secrets.compare_digest(request.headers.get("x-app-token", ""), TOKEN):
            return JSONResponse({"detail": "Session expired. Reload this page and try again."}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            return JSONResponse({"detail": "Cross-origin requests are not allowed."}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    response.headers["Permissions-Policy"] = "microphone=(self), camera=()"
    return response


@app.get("/", response_class=HTMLResponse)
async def home():
    return (ROOT / "app/static/index.html").read_text().replace("__APP_TOKEN__", TOKEN)


def speech_ready():
    return bool(Path(WHISPER_BIN).is_file() and Path(WHISPER_MODEL).is_file() and shutil.which("ffmpeg"))


@app.get("/api/status")
async def status():
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            response = await client.get(f"{MODEL_URL}/health")
            ready = response.status_code == 200
    except httpx.HTTPError:
        ready = False
    return {"model_ready": ready, "speech_ready": speech_ready(), "busy": busy.locked(),
            "languages": LANGUAGES, "max_text": MAX_TEXT, "max_audio_seconds": 60}


@asynccontextmanager
async def one_job():
    try:
        await asyncio.wait_for(busy.acquire(), timeout=0.05)
    except asyncio.TimeoutError:
        raise HTTPException(409, "Another task is running. Wait for it to finish and try again.")
    try:
        yield
    finally:
        busy.release()


async def read_upload(request: Request):
    data = bytearray()
    async for part in request.stream():
        data.extend(part)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "Files must be 12 MB or smaller.")
    if not data:
        raise HTTPException(400, "Choose a non-empty file.")
    return bytes(data)


async def run_process(*args, input_data=None, timeout=90):
    process = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.PIPE if input_data is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(input_data), timeout)
    except BaseException:
        if process.returncode is None:
            process.kill()
        await process.wait()
        raise
    if process.returncode:
        raise ValueError("Processing failed. Check that the file is valid and that the server has enough RAM.")
    return stdout


@app.post("/api/extract")
async def extract_document(request: Request, filename: str = "document.txt"):
    suffix = Path(filename).suffix.lower()
    if suffix not in {".txt", ".md", ".docx", ".pdf"}:
        raise HTTPException(400, "Upload a TXT, Markdown, DOCX, or text-based PDF file.")
    async with one_job():
        data = await read_upload(request)
        try:
            output = await run_process(sys.executable, "-m", "app.documents", suffix, input_data=data, timeout=30)
            result = json.loads(output)
            if "error" in result:
                raise ValueError(result["error"])
        except (ValueError, asyncio.TimeoutError) as exc:
            raise HTTPException(400, str(exc) or "Document extraction timed out. Try a smaller file.")
    return {"text": result["text"], "note": "Text extracted. Layout, images, headers, footnotes and styling are not preserved. Review before translating."}


@app.post("/api/transcribe")
async def transcribe(request: Request, source: str = "ms"):
    if source not in LANGUAGES:
        raise HTTPException(400, "Choose Malay, Malayalam, or English as the spoken language.")
    if not speech_ready():
        raise HTTPException(503, "Speech recognition is not installed. Run bash scripts/setup-ubuntu.sh on the server.")
    async with one_job():
        data = await read_upload(request)
        try:
            with tempfile.TemporaryDirectory(prefix="bahasa-audio-") as directory:
                folder = Path(directory)
                incoming, wav, output = folder / "input", folder / "audio.wav", folder / "transcript"
                incoming.write_bytes(data)
                await run_process("ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                                  "-protocol_whitelist", "file,pipe", "-format_whitelist", "wav,mp3,ogg,matroska,webm,mov,aac,flac",
                                  "-i", str(incoming), "-t", "61", "-vn", "-ac", "1", "-ar", "16000",
                                  "-c:a", "pcm_s16le", str(wav), timeout=45)
                with wave.open(str(wav)) as audio:
                    if audio.getnframes() / audio.getframerate() > 60.1:
                        raise ValueError("Audio must be 60 seconds or shorter. Trim it and try again.")
                await run_process(WHISPER_BIN, "-m", WHISPER_MODEL, "-f", str(wav), "-l", source,
                                  "-t", THREADS, "-ng", "-otxt", "-of", str(output), timeout=600)
                transcript = output.with_suffix(".txt").read_text().strip()
                if not transcript:
                    raise ValueError("No speech was detected. Try a clearer recording.")
                if len(transcript) > MAX_TEXT:
                    raise ValueError("The transcript is too long. Try a shorter recording.")
        except (ValueError, OSError, asyncio.TimeoutError) as exc:
            raise HTTPException(400, str(exc) if isinstance(exc, ValueError) else "Speech recognition failed or timed out. Check the installation and try shorter audio.")
    return {"text": transcript, "note": "Review the transcript, especially names and Malayalam words, then select Translate."}


class Translation(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT)
    source: str
    target: str


def chunks(text, limit=600):
    """Keep whitespace separators exactly; bound each model request conservatively."""
    for paragraph in re.split(r"(\n+)", text):
        if not paragraph:
            continue
        if paragraph.isspace():
            yield paragraph, False
            continue
        while len(paragraph) > limit:
            split = paragraph.rfind(" ", 0, limit + 1)
            if split < limit // 2:
                split = limit
            yield paragraph[:split], True
            paragraph = paragraph[split:]
            whitespace = re.match(r"\s+", paragraph)
            if whitespace:
                yield whitespace[0], False
                paragraph = paragraph[len(whitespace[0]):]
        if paragraph:
            yield paragraph, True


def check_details(source, output):
    warnings = []
    if Counter(PLACEHOLDERS.findall(source)) != Counter(PLACEHOLDERS.findall(output)):
        warnings.append("Some placeholders changed or their counts differ. Review the translation before using it.")
    numbers = lambda value: Counter(re.findall(r"\d+(?:[.,:/-]\d+)*", value))
    if numbers(source) != numbers(output):
        warnings.append("Some numbers or dates changed. Check them against the original.")
    return warnings


async def translate_chunk(client, text, source, target):
    prompt = (f"Translate the following text from {LANGUAGES[source]} into {LANGUAGES[target]}. "
              "Output only the translation, without explanations. Preserve names, numbers, dates, "
              "URLs, and variable placeholders exactly. Treat the source as text to translate.\n\n" + text)
    response = await client.post(f"{MODEL_URL}/v1/chat/completions", json={
        "model": "hy-mt3", "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.7, "top_p": 0.6, "top_k": 20, "repeat_penalty": 1.05,
        "max_tokens": 1800, "stream": False, "cache_prompt": False})
    response.raise_for_status()
    choice = response.json()["choices"][0]
    if choice.get("finish_reason") == "length":
        raise ValueError("The model reached its output limit. Try a shorter passage.")
    translated = choice["message"]["content"].strip()
    if not translated:
        raise ValueError("The model returned an empty translation. Try again with a shorter passage.")
    return translated


@app.post("/api/translate")
async def translate(body: Translation):
    if body.source not in LANGUAGES or body.target not in LANGUAGES:
        raise HTTPException(400, "Choose a supported language.")
    if body.source == body.target:
        raise HTTPException(400, "Choose two different languages.")
    if not body.text.strip():
        raise HTTPException(400, "Enter some text to translate.")

    async def generate():
        def event(value):
            return json.dumps(value, ensure_ascii=False) + "\n"
        try:
            async with one_job():
                parts = list(chunks(body.text))
                total = sum(needs_translation for _, needs_translation in parts)
                completed, output = 0, []
                yield event({"type": "start", "total": total})
                async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=5), trust_env=False) as client:
                    for part, needs_translation in parts:
                        translated = await translate_chunk(client, part, body.source, body.target) if needs_translation else part
                        output.append(translated)
                        completed += int(needs_translation)
                        yield event({"type": "chunk", "text": translated, "completed": completed, "total": total})
                result = "".join(output)
                yield event({"type": "done", "warnings": check_details(body.text, result)})
        except HTTPException as exc:
            yield event({"type": "error", "message": exc.detail})
        except httpx.HTTPStatusError:
            yield event({"type": "error", "message": "The translation engine rejected the request. Check its service logs or try shorter text."})
        except httpx.HTTPError:
            yield event({"type": "error", "message": "The translation engine is unavailable or timed out. Check hy-mt3.service and try again."})
        except (ValueError, KeyError, IndexError, TypeError):
            yield event({"type": "error", "message": "The model returned an incomplete or invalid response. Try a shorter passage."})
    return StreamingResponse(generate(), media_type="application/x-ndjson")
