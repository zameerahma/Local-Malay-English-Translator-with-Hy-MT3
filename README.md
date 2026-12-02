# Bahasa — Local Malay, Malayalam & English translator

A private Python web app powered by **Hy-MT3-1.8B Q4_K_M** and **Whisper base multilingual**. Designed for Ubuntu 24.04 on a DigitalOcean Droplet, edited through VS Code Remote SSH, and accessed through an SSH tunnel.

## What you can do

- Translate in **all six directions** between Bahasa Melayu (`ms`), Malayalam (`ml`), and English (`en`). Select the source language explicitly.
- Paste text, up to **20,000 characters**. Long text is processed in small passages with progress updates and cancellation.
- Upload **TXT, Markdown, DOCX, or a text-based PDF**; review the extracted text before translating. Files are limited to 12 MB and PDFs to 50 pages. DOCX body paragraphs and table text are extracted in document order. PDF extraction order depends on its layout. Scanned pages need OCR first.
- **Record speech** in your browser, or upload audio (WAV, MP3, M4A/MP4, WebM, OGG, FLAC, AAC). Local Whisper transcribes it; review/edit the transcript and click Translate. Limit: **60 seconds / 12 MB**. This is recorded-clip translation, not simultaneous interpreting. Translated speech playback is not included.
- Copy or download a translation as **UTF-8 TXT**. Document styling and original file layout are not recreated.
- See warnings when placeholder counts or numeric details change. These checks do not guarantee accuracy.

No paid translation API, cloud speech service, account, database, or Node.js build is required. Model/dependency downloads need internet during setup. Normal translation and transcription use the server's local models.

## Hardware: resize your 1 GB Droplet first

**The 1 vCPU / 1 GB RAM Droplet is not supported.** The quantized translation model download is approximately 1.35 GB, and runtime memory is additional. The setup script stops before installing on machines with less than roughly 4 GB RAM.

- **4 GB RAM:** starting configuration for one person, small passages, and Whisper base. Confirm memory use on your actual server.
- **8 GB RAM, 2+ vCPUs:** recommended for headroom and better responsiveness. No GPU is required.
- **25 GB disk:** suitable if at least 7 GB is free before setup.
- A single CPU can work after a RAM upgrade, but both inference and compilation may be slow. Do not expect instant translation or real-time transcription.

Resize in the DigitalOcean control panel, then reconnect and check `free -h`. A RAM/CPU-only resize can preserve your current disk size where DigitalOcean offers that option. This project does not resize or bill your server automatically.

## Install from the ZIP on your server

The ZIP includes the app, README, tests, and setup scripts. The models are downloaded separately by the installer. No GitHub connection is needed.

First, on **your Mac**, open Terminal and copy the ZIP to your server. Keep the quotes around the local file path:

```bash
scp "/Users/zameer/Documents/ChatGPT/Malay to English Translator/Bahasa-Translator.zip" zameer@157.245.151.211:~/
```

Then, in your **Ubuntu SSH session**, run these commands as your normal `zameer` user. Resize the Droplet to at least 4 GB RAM before running the setup script; check with `free -h`.

```bash
free -h
sudo apt-get update
sudo apt-get install -y unzip
cd ~
unzip Bahasa-Translator.zip
cd translator
bash scripts/setup-ubuntu.sh
bash scripts/install-services.sh
```

The archive creates a `translator` folder in your home directory. If that folder already exists, move it aside or choose a different extraction location before unzipping, so you do not mix versions. Stay on Ubuntu 24.04; an OS release upgrade is not required.

The setup script installs system dependencies with sudo, creates `.venv`, builds pinned revisions of llama.cpp and whisper.cpp with one compilation job, and downloads checksum-verified model files. Expect the first installation to take a while. It can be rerun after an interruption; model downloads use `.part` files and resume. A checksum failure stops installation; remove only the named corrupt `.part` file before retrying.

The service installer creates and enables:

| Service | Purpose | Listener |
| --- | --- | --- |
| `hy-mt3.service` | Translation model, CPU, 4096-token context, one slot | `127.0.0.1:8081` |
| `bahasa.service` | FastAPI web app and on-demand speech recognition | `127.0.0.1:8000` |

They start at boot and continue after you disconnect SSH. Run a **single Uvicorn worker**: the app serializes expensive work and uses a per-process browser session token.

## Open it privately from your computer

In a terminal on **your own computer**, open a separate SSH tunnel:

```bash
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 127.0.0.1:8000:127.0.0.1:8000 zameer@157.245.151.211
```

Keep this terminal open. Visit **http://localhost:8000** in your browser. You will still enter your SSH password if you use password authentication. Do not open ports 8000 or 8081 in the DigitalOcean or Ubuntu firewall.

Alternatively, connect in VS Code with **Remote - SSH**, open `~/translator`, and forward port **8000** in the **Ports** panel with private visibility. Open the displayed localhost URL. Allow microphone access when recording; localhost is needed for the browser's microphone security rules.

If local port 8000 is already in use, forward `127.0.0.1:18000:127.0.0.1:8000` and open `http://localhost:18000` instead.

## First checks

1. Confirm the app shows **Local engine ready**.
2. Select Malay → English and try `Selamat pagi. Apa khabar?`.
3. Try English → Malayalam, then Malayalam → English. Have a fluent reader review the meaning.
4. Upload a small UTF-8 TXT file, review the extracted text, and translate it.
5. In Voice, select the language you will speak, record a short sentence, stop, review the transcript, and translate.

Whisper base is deliberately small. Malayalam recognition can be inaccurate, especially with noise, accents, and names. It may generate text from silence. Always review the transcript. For better recognition after measuring RAM/latency, download a larger **multilingual** Whisper model and set `WHISPER_MODEL` in a systemd override for `bahasa.service`. English-only `.en` models cannot handle Malay or Malayalam.

## Updates and troubleshooting

To install a newer ZIP later, copy it to the server and extract it into a **new** folder. Then run its setup and service scripts from that folder. The service installer updates systemd's checkout path. Avoid unzipping over an existing installation.

If you later move this project to GitHub, update application code on the server with:

```bash
cd ~/translator
git pull --ff-only
.venv/bin/python -m pip install -r requirements.txt
sudo systemctl restart bahasa
```

If an update changes the pinned engines or models, rerun `bash scripts/setup-ubuntu.sh` and `bash scripts/install-services.sh` during an idle period.

```bash
sudo systemctl status hy-mt3 bahasa --no-pager
sudo journalctl -u hy-mt3 -u bahasa -n 60 --no-pager
curl http://127.0.0.1:8000/api/status
free -h
df -h
```

- **Engine offline:** inspect `hy-mt3` logs. Confirm model download completion and sufficient RAM. Startup can take time.
- **Session expired:** reload the page after a web-service restart.
- **Another task is running:** a different tab is working, or a cancelled model request is still winding down. Wait and retry.
- **Speech missing:** rerun setup; check that `ffmpeg`, `whisper-cli`, and `models/ggml-base.bin` exist.
- **Scanned PDF:** OCR it separately, or paste its text. The app rejects PDFs with pages that have no extractable text to avoid silently omitting them.
- **Too slow:** use shorter passages/audio, inspect CPU use, or add CPU resources. Increasing RAM alone does not make inference fast.
- **Partial/failed translation:** the UI discards partial output, so it cannot be downloaded as a completed translation.

## Privacy and boundaries

SSH controls remote access. The web app has no public login and must remain bound to loopback. Any process or user already on the server can potentially reach loopback services, so use a trusted personal server. Host checking, a per-process request token, and same-origin restrictions protect the browser-facing endpoints; they are not a substitute for SSH authentication.

No translation history is saved by the app. Temporary audio is removed after processing, and document extraction happens in a bounded child process. Text and model context exist in memory during use; browser memory, system swap, and infrastructure backups are outside the app's deletion guarantees. App access logs are disabled by the supplied service. Downloaded translations are saved on your computer when you request them. No analytics, external fonts, or remote scripts are included.

## Development and tests

Python 3.12 is the target runtime (Ubuntu 24.04's default). To work on the interface without downloading models:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The interface and document extraction work without model downloads; translation reports that the engine is offline and voice remains unavailable until installed. There are no fake translations or hidden API fallbacks. API tests mock model responses to test orchestration and failures; they **do not establish real model accuracy or Droplet performance**. GitHub Actions runs the application tests on Ubuntu 24.04, plus Python-independent JavaScript and shell syntax checks.

Architecture: browser → FastAPI → local llama.cpp server. For voice: browser → temporary audio → ffmpeg → whisper.cpp → editable transcript → translation. All processing occurs on the Droplet after installation.

## References and attribution

- [Original article by Faysal Aziz / George the bot](https://faysalaziz.com/latest/build-local-malay-english-translator-hy-mt3/)
- [Tencent Hy-MT3 model card and language list](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF)
- [Hy-MT3 model license](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/blob/main/LICENSE.txt)
- [llama.cpp](https://github.com/ggml-org/llama.cpp)
- [whisper.cpp](https://github.com/ggml-org/whisper.cpp) and [Whisper model downloads](https://huggingface.co/ggerganov/whisper.cpp)

Models and upstream engines retain their respective licenses. They are downloaded during setup and are not committed to this repository.
