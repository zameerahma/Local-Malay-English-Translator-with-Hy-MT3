import asyncio
import io
import json
from pathlib import Path
import sys
import wave
import zipfile

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from app import main
from app.documents import extract


@pytest.fixture
def client():
    # One event loop and lock per test, as in a single-worker deployment.
    main.busy = asyncio.Lock()
    with TestClient(main.app) as value:
        value.headers.update({"X-App-Token": main.TOKEN})
        yield value


def model_mock(monkeypatch, handler):
    original = httpx.AsyncClient
    def factory(**kwargs):
        return original(transport=httpx.MockTransport(handler), **kwargs)
    monkeypatch.setattr(main.httpx, "AsyncClient", factory)


def events(response):
    return [json.loads(line) for line in response.text.splitlines()]


def test_page_and_request_boundary(client):
    response = client.get("/")
    assert response.status_code == 200
    assert main.TOKEN in response.text
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    payload = {"text": "Hello", "source": "en", "target": "ms"}
    assert client.post("/api/translate", json=payload, headers={"X-App-Token": "bad"}).status_code == 403
    assert client.post("/api/translate", json=payload, headers={"Origin": "https://example.com"}).status_code == 403
    assert client.get("/", headers={"Host": "attacker.example"}).status_code == 400


@pytest.mark.parametrize("source,target", [(s, t) for s in main.LANGUAGES for t in main.LANGUAGES if s != t])
def test_language_directions_and_model_contract(client, monkeypatch, source, target):
    def handler(request):
        assert str(request.url) == "http://127.0.0.1:8081/v1/chat/completions"
        body = json.loads(request.content)
        prompt = body["messages"][0]["content"]
        assert f"from {main.LANGUAGES[source]} into {main.LANGUAGES[target]}" in prompt
        assert len(body["messages"]) == 1
        assert body["messages"][0]["role"] == "user"
        assert body["max_tokens"] == 1800
        return httpx.Response(200, json={"choices": [{"message": {"content": "Translated"}, "finish_reason": "stop"}]})
    model_mock(monkeypatch, handler)
    result = events(client.post("/api/translate", json={"text": "Hello", "source": source, "target": target}))
    assert result[-1] == {"type": "done", "warnings": []}
    assert "".join(event["text"] for event in result if event["type"] == "chunk") == "Translated"
    assert not main.busy.locked()


@pytest.mark.parametrize("text,source,target", [(" ", "ms", "en"), ("test", "en", "en"), ("test", "xx", "en")])
def test_invalid_input(client, text, source, target):
    assert client.post("/api/translate", json={"text": text, "source": source, "target": target}).status_code == 400


def test_text_limit(client):
    assert client.post("/api/translate", json={"text": "a" * 20001, "source": "ms", "target": "en"}).status_code == 422


def test_stream_preserves_paragraphs_and_progress(client, monkeypatch):
    async def translate_chunk(client, text, source, target):
        return text.upper()
    monkeypatch.setattr(main, "translate_chunk", translate_chunk)
    source = "hello\n\n" + "one two " * 200 + "\nend"
    result = events(client.post("/api/translate", json={"text": source, "source": "ms", "target": "en"}))
    assert "".join(event["text"] for event in result if event["type"] == "chunk") == source.upper()
    assert result[0]["total"] > 2
    assert result[-1]["type"] == "done"


@pytest.mark.parametrize("text", ["hello\n\nworld", "മലയാളം " * 700, "a" * 2000, "   hello", "hello\n\n", "hi\tthere"])
def test_chunking_does_not_lose_source_characters(text):
    parts = list(main.chunks(text))
    assert "".join(part for part, _ in parts) == text
    assert all(len(part) <= 600 for part, translate in parts if translate)


@pytest.mark.parametrize("kind", ["unavailable", "truncated", "empty", "invalid", "server_error"])
def test_model_failures_never_report_completion(client, monkeypatch, kind):
    def handler(request):
        if kind == "unavailable":
            raise httpx.ConnectError("offline", request=request)
        if kind == "invalid":
            return httpx.Response(200, json={})
        if kind == "server_error":
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [{"finish_reason": "length" if kind == "truncated" else "stop", "message": {"content": "partial" if kind == "truncated" else ""}}]})
    model_mock(monkeypatch, handler)
    result = events(client.post("/api/translate", json={"text": "Hello", "source": "en", "target": "ms"}))
    assert result[-1]["type"] == "error"
    assert not any(event["type"] == "done" for event in result)
    assert not main.busy.locked()


def test_placeholder_multiplicity_and_number_warnings():
    assert len(main.check_details("{name} {name} 29.90", "{name} 30")) == 2
    assert main.check_details("{{name}} ${id} %s 29.90", "29.90 %s ${id} {{name}}") == []


def test_one_job_rejects_concurrent_work_and_releases_after_cancel():
    async def exercise():
        async with main.one_job():
            with pytest.raises(HTTPException) as error:
                async with main.one_job():
                    pass
            assert error.value.status_code == 409
        async def hold():
            async with main.one_job():
                await asyncio.sleep(10)
        task = asyncio.create_task(hold())
        await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not main.busy.locked()
    main.busy = asyncio.Lock()
    asyncio.run(exercise())


def docx_bytes(xml):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


def test_docx_paragraph_table_order():
    xml = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>First</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl><w:p><w:r><w:t>Last</w:t></w:r></w:p></w:body></w:document>'
    assert extract(docx_bytes(xml), ".docx") == "First\n\nCell\n\nLast"


def test_xml_entities_are_rejected():
    xml = '<!DOCTYPE doc [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><doc>&xxe;</doc>'
    with pytest.raises(Exception):
        extract(docx_bytes(xml), ".docx")


def pdf_bytes(text=None):
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    if text:
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 10 100 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def test_pdf_text_and_scan_rejection():
    assert extract(pdf_bytes("Hello world"), ".pdf") == "Hello world"
    with pytest.raises(ValueError, match="OCR"):
        extract(pdf_bytes(), ".pdf")


def test_extract_api_runs_real_parser(client):
    response = client.post("/api/extract?filename=sample.txt", content="നമസ്കാരം".encode())
    assert response.status_code == 200
    assert response.json()["text"] == "നമസ്കാരം"
    response = client.post("/api/extract?filename=sample.pdf", content=pdf_bytes("Hello"))
    assert response.status_code == 200
    assert response.json()["text"] == "Hello"
    assert client.post("/api/extract?filename=bad.pdf", content=b"not a PDF").status_code == 400
    assert client.post("/api/extract?filename=bad.exe", content=b"x").status_code == 400


def test_upload_limits(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD", 5)
    assert client.post("/api/extract?filename=sample.txt", content=b"123456").status_code == 413
    assert client.post("/api/extract?filename=sample.txt", content=b"").status_code == 400


def test_text_encoding_and_document_length():
    assert extract(b"\xef\xbb\xbfHello", ".txt") == "Hello"
    with pytest.raises(ValueError, match="UTF-8"):
        extract(b"\xff\xfe", ".txt")
    with pytest.raises(ValueError, match="shorter"):
        extract(b"a" * 20001, ".txt")


def test_status_reports_missing_model(client, monkeypatch):
    def handler(request):
        raise httpx.ConnectError("offline", request=request)
    model_mock(monkeypatch, handler)
    monkeypatch.setattr(main, "speech_ready", lambda: False)
    assert client.get("/api/status").json()["model_ready"] is False
    assert client.post("/api/transcribe?source=ml", content=b"audio").status_code == 503


@pytest.mark.parametrize("duration", [1, 61])
def test_speech_pipeline_language_duration_and_cleanup(client, monkeypatch, duration):
    monkeypatch.setattr(main, "speech_ready", lambda: True)
    paths = []
    async def fake_process(*args, **kwargs):
        if args[0] == "ffmpeg":
            wav = Path(args[-1]); paths.append(wav.parent)
            with wave.open(str(wav), "wb") as output:
                output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
                output.writeframes(b"\x00\x00" * 16000 * duration)
        else:
            assert args[args.index("-l") + 1] == "ml"
            assert "-tr" not in args  # Transcribe in the original language, not Whisper's English mode.
            Path(args[args.index("-of") + 1] + ".txt").write_text("നമസ്കാരം")
        return b""
    monkeypatch.setattr(main, "run_process", fake_process)
    response = client.post("/api/transcribe?source=ml", content=b"fake audio")
    if duration == 1:
        assert response.status_code == 200
        assert response.json()["text"] == "നമസ്കാരം"
    else:
        assert response.status_code == 400
        assert "60 seconds" in response.json()["detail"]
    assert all(not path.exists() for path in paths)
    assert not main.busy.locked()


def test_process_timeout():
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(main.run_process(sys.executable, "-c", "import time; time.sleep(10)", timeout=.05))
