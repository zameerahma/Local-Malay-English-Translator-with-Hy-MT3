#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PROJECT_DIR="$PWD"
if [[ "$(uname -s)" != Linux || ! -f /etc/os-release ]]; then
  echo 'This installer is for Ubuntu 24.04. See README.md for development setup.' >&2
  exit 1
fi
if [[ "$EUID" -eq 0 ]]; then
  echo 'Run this script as your normal SSH user, without sudo. It asks for sudo when required.' >&2
  exit 1
fi
if [[ "$PROJECT_DIR" =~ [[:space:]%] ]]; then
  echo 'Clone into a path without spaces or percent signs, such as ~/translator.' >&2
  exit 1
fi
RAM_KB=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
if (( RAM_KB < 3500000 )); then
  echo 'Please resize the Droplet to at least 4 GB RAM before installing. 8 GB gives more headroom.' >&2
  echo 'The 1 GB Droplet is not supported; swap is not a substitute for enough RAM.' >&2
  exit 1
fi
FREE_KB=$(df -Pk . | awk 'NR==2 {print $4}')
if (( FREE_KB < 7000000 )); then
  echo 'Please free at least 7 GB of disk space for models, build tools, and temporary build files.' >&2
  exit 1
fi
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip git cmake build-essential libcurl4-openssl-dev ffmpeg curl ca-certificates
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
mkdir -p vendor models

# Fixed revisions: upgrading engines should be a deliberate, tested change.
LLAMA_REV=89a6a4704c2097f393ae644b0d8ede617e588639
WHISPER_REV=197887742188b0ca0368e350b6815e57a80e1375
checkout_engine() {
  local folder="$1" url="$2" revision="$3"
  if [[ ! -d "$folder/.git" ]]; then
    git init "$folder"
    git -C "$folder" remote add origin "$url"
  fi
  git -C "$folder" fetch --depth 1 origin "$revision"
  git -C "$folder" checkout --detach "$revision"
}
checkout_engine vendor/llama.cpp https://github.com/ggml-org/llama.cpp.git "$LLAMA_REV"
checkout_engine vendor/whisper.cpp https://github.com/ggml-org/whisper.cpp.git "$WHISPER_REV"
# One compilation job keeps peak RAM modest, even on a 4 GB Droplet.
cmake -S vendor/llama.cpp -B vendor/llama.cpp/build -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=OFF -DGGML_NATIVE=OFF -DLLAMA_BUILD_APP=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF
cmake --build vendor/llama.cpp/build --config Release --target llama-server -j 1
cmake -S vendor/whisper.cpp -B vendor/whisper.cpp/build -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=OFF -DGGML_NATIVE=OFF
cmake --build vendor/whisper.cpp/build --config Release --target whisper-cli -j 1

download_model() {
  local url="$1" file="$2" checksum="$3"
  if [[ -f "$file" ]] && echo "$checksum  $file" | sha256sum --check --status; then
    echo "Verified existing $file"
    return
  fi
  curl --fail --location --retry 3 --continue-at - --output "$file.part" "$url"
  echo "$checksum  $file.part" | sha256sum --check
  mv "$file.part" "$file"
}
download_model \
  'https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/resolve/02969629feae5b30a9c084179517a5de188f8862/Hy-MT3-1.8B-Q4_K_M.gguf' \
  models/Hy-MT3-1.8B-Q4_K_M.gguf bae6e591103654ff43ef0de7d1492f6e6df1f955505f6bb2cc52e86fc399a942
download_model \
  'https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin' \
  models/ggml-base.bin 60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe
echo 'Installation complete. Next: bash scripts/install-services.sh'

