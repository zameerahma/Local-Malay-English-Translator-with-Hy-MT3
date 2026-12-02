#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PROJECT_DIR="$PWD"
SERVICE_USER=$(id -un)
if [[ "$EUID" -eq 0 ]]; then
  echo 'Run as your normal SSH user, without sudo.' >&2
  exit 1
fi
if [[ "$PROJECT_DIR" =~ [[:space:]%] ]]; then
  echo 'Use a checkout path without spaces or percent signs.' >&2
  exit 1
fi
for required in .venv/bin/python vendor/llama.cpp/build/bin/llama-server vendor/whisper.cpp/build/bin/whisper-cli models/Hy-MT3-1.8B-Q4_K_M.gguf models/ggml-base.bin; do
  if [[ ! -f "$required" ]]; then echo "Missing $required. Run bash scripts/setup-ubuntu.sh first." >&2; exit 1; fi
done
sudo -v
sudo tee /etc/systemd/system/hy-mt3.service >/dev/null <<EOF
[Unit]
Description=Hy-MT3 private translation engine
After=network.target
StartLimitIntervalSec=300
StartLimitBurst=3

[Service]
User=$SERVICE_USER
WorkingDirectory=$PROJECT_DIR
ExecStart=/bin/bash $PROJECT_DIR/scripts/run-model.sh
Restart=on-failure
RestartSec=10
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
UMask=0077
Environment=PYTHONDONTWRITEBYTECODE=1

[Install]
WantedBy=multi-user.target
EOF
sudo tee /etc/systemd/system/bahasa.service >/dev/null <<EOF
[Unit]
Description=Bahasa private translation web app
After=network.target hy-mt3.service
Wants=hy-mt3.service

[Service]
User=$SERVICE_USER
WorkingDirectory=$PROJECT_DIR
ExecStart=$PROJECT_DIR/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
UMask=0077
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=MODEL_URL=http://127.0.0.1:8081

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable hy-mt3.service bahasa.service
sudo systemctl restart hy-mt3.service bahasa.service
echo 'Waiting for the model to load (up to two minutes)…'
for attempt in $(seq 1 60); do
  if curl --silent --fail http://127.0.0.1:8081/health >/dev/null && curl --silent --fail http://127.0.0.1:8000/api/status >/dev/null; then
    echo 'Both services are ready. Open an SSH tunnel from your computer, then visit http://localhost:8000.'
    exit 0
  fi
  sleep 2
done
echo 'Startup has not completed. Check: sudo journalctl -u hy-mt3 -u bahasa -n 60 --no-pager' >&2
exit 1

