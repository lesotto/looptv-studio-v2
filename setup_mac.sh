#!/usr/bin/env bash
# Sets up LoopTV Studio on a Mac mini (Apple Silicon). Safe to re-run.
#   ./setup_mac.sh               everything      ./setup_mac.sh --voice-only   Kokoro only (also works on Linux)
#   ./setup_mac.sh --worker      render engines only, for extra Macs that take jobs from the main one
set -euo pipefail
cd "$(dirname "$0")"; E="$HOME/looptv-engines"; mkdir -p "$E"
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh; export PATH="$HOME/.local/bin:$PATH"
echo "Voice: Kokoro (needs Python 3.12; newer versions write empty files)"
[ -x "$E/kokoro/bin/python" ] || uv venv -p 3.12 "$E/kokoro"
uv pip install -q -p "$E/kokoro/bin/python" "torch<2.9" kokoro soundfile pip
[ "${1:-}" = "--voice-only" ] && exit 0
[ "$(uname -m)" = "arm64" ] || { echo "Picture and motion engines need an Apple Silicon Mac."; exit 1; }
command -v brew >/dev/null && brew install ffmpeg git || echo "Install ffmpeg first: https://brew.sh"
echo "Pictures: FLUX.2 Klein via mflux"; uv tool install --upgrade mflux
echo "Motion: LTX-2.3 via MLX (32 GB memory or more recommended)"
[ -d "$E/ltx-2-mlx" ] || git clone https://github.com/dgrauet/ltx-2-mlx "$E/ltx-2-mlx"; (cd "$E/ltx-2-mlx" && uv sync --all-extras)
echo "Studio"; [ -d .venv ] || uv venv -p 3.12 .venv; uv pip install -q -p .venv/bin/python -r server/requirements.txt
[ -f .env ] || { cp .env.example .env; sed -i '' "s/^WORKER_TOKEN=.*/WORKER_TOKEN=$(openssl rand -hex 24)/" .env; }
if [ "${1:-}" != "--worker" ]; then command -v ollama >/dev/null || brew install ollama; (ollama list >/dev/null 2>&1 || (ollama serve >/dev/null 2>&1 & sleep 3)); ollama pull "${STUDIO_LLM_MODEL:-qwen3:14b}"; fi
echo; (cd server && set -a && . ../.env && set +a && ../.venv/bin/python -m studio.doctor)
echo "Next: ./run.sh to start the studio, or ./run.sh doctor to make one test clip on each engine."
