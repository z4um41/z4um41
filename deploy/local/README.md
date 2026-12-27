# Running ZAUM Locally (Zero Cloud API Keys)

This overlay starts ZAUM using **local open-weight models via Ollama** so every turn stays on your own hardware.

## Quickstart

```bash
docker compose -f compose.yaml -f deploy/local/compose.local.yaml --profile local-models up -d --build
docker compose -f compose.yaml -f deploy/local/compose.local.yaml --profile local-models exec ollama ollama pull qwen2.5:7b
```

Open `http://localhost:8000` (Owner Console) and `http://localhost:8090` (Face).

## Minimum Hardware Guide

| Model | Minimum RAM / VRAM | Notes |
|---|---|---|
| `qwen2.5:3b` | 4 GB RAM (2 GB VRAM) | Fastest starter; runs on nearly any laptop |
| `llama3.2:3b` | 4 GB RAM (2 GB VRAM) | Lightweight conversational baseline |
| `qwen2.5:7b` | 8–16 GB RAM (6 GB VRAM) | Recommended default (`ZAUM_FACE_MODEL`) |
| `deepseek-r1:8b` | 8–16 GB RAM (6 GB VRAM) | Strong local reasoning |

To switch models locally without editing code:

```bash
ZAUM_FACE_MODEL=qwen2.5:3b docker compose -f compose.yaml -f deploy/local/compose.local.yaml --profile local-models up -d face-outside
```

If you already run Ollama natively on macOS (Apple Silicon GPU acceleration), set `OLLAMA_BASE_URL=http://host.docker.internal:11434`.
