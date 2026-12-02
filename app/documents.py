"""Bounded text extraction, executed in an isolated, short-lived process."""
import io
import json
import sys
import zipfile

from defusedxml import ElementTree
from pypdf import PdfReader

MAX_TEXT = 20_000


def extract(data: bytes, suffix: str) -> str:
    if suffix in {".txt", ".md"}:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Please save the text file as UTF-8 and upload it again.") from exc
    elif suffix == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 40 * 1024 * 1024:
                raise ValueError("This document expands beyond the 40 MB extraction limit.")
            root = ElementTree.fromstring(archive.read("word/document.xml"))
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paragraphs = []
        for paragraph in root.iter(ns + "p"):
            parts = []
            for element in paragraph.iter():
                if element.tag == ns + "t":
                    parts.append(element.text or "")
                elif element.tag == ns + "tab":
                    parts.append("\t")
                elif element.tag == ns + "br":
                    parts.append("\n")
            paragraphs.append("".join(parts))
        text = "\n\n".join(paragraphs)
    elif suffix == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("Upload an unencrypted PDF.")
        if len(reader.pages) > 50:
            raise ValueError("PDFs are limited to 50 pages.")
        pages = []
        for page in reader.pages:
            page_text = page.extract_text() or ""
            if not page_text.strip():
                raise ValueError("A PDF page has no readable text. Scanned/image pages need OCR before upload.")
            pages.append(page_text)
            if sum(map(len, pages)) > MAX_TEXT:
                raise ValueError(f"Use a shorter document (maximum {MAX_TEXT:,} characters).")
        text = "\n\n".join(pages)
    else:
        raise ValueError("Supported documents: TXT, Markdown, DOCX, and text-based PDF.")
    text = text.replace("\x00", "").strip()
    if not text:
        raise ValueError("No readable text was found in this document.")
    if len(text) > MAX_TEXT:
        raise ValueError(f"Use a shorter document (maximum {MAX_TEXT:,} characters).")
    return text


if __name__ == "__main__":
    # Parser limits apply only in the child, never to the web server.
    if sys.platform.startswith("linux"):
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
    try:
        result = {"text": extract(sys.stdin.buffer.read(12 * 1024**2 + 1), sys.argv[1])}
    except ValueError as exc:
        result = {"error": str(exc)}
    except Exception:
        result = {"error": "Could not read this document. Check its format and try a smaller, valid file."}
    print(json.dumps(result, ensure_ascii=False))

