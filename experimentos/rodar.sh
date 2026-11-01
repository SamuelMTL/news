#!/bin/bash
# Liga o Ollama só para o teste, roda a geração e desliga tudo no fim.
cd "$(dirname "$0")/.."
export OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1
ollama serve > experimentos/ollama.log 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null; pkill -f "ollama runner" 2>/dev/null' EXIT
for i in $(seq 1 30); do curl -s localhost:11434 >/dev/null && break; sleep 1; done
.venv/bin/python -W ignore experimentos/${SCRIPT:-gerar.py} "${1:-qwen2.5:7b}" "${@:2}"
