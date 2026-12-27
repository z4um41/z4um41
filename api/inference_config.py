"""Bring-your-own inference provider registry and live model configuration."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .custody import CustodyStore

MODEL_CONFIG_FILENAME = "model_config.json"


@dataclass(frozen=True)
class InferenceProviderSpec:
    id: str
    name: str
    description: str
    env_key: str | None
    custody_name: str | None
    example_models: tuple[str, ...]


INFERENCE_PROVIDERS: dict[str, InferenceProviderSpec] = {
    "openrouter": InferenceProviderSpec(
        id="openrouter",
        name="OpenRouter",
        description="One key for Gemini, DeepSeek, Kimi, Qwen, Claude, GPT, and more",
        env_key="OPENROUTER_API_KEY",
        custody_name="inference-openrouter-key",
        example_models=(
            "google/gemini-2.5-flash",
            "deepseek/deepseek-chat",
            "moonshotai/kimi-k2",
            "qwen/qwen-2.5-72b-instruct",
        ),
    ),
    "huggingface": InferenceProviderSpec(
        id="huggingface",
        name="HuggingFace Router",
        description="Open-weight models (Qwen, DeepSeek, Llama, Kimi) via HF Inference Router",
        env_key="HUGGINGFACE_API_KEY",
        custody_name="inference-huggingface-key",
        example_models=(
            "Qwen/Qwen2.5-72B-Instruct",
            "deepseek-ai/DeepSeek-V3",
        ),
    ),
    "anthropic": InferenceProviderSpec(
        id="anthropic",
        name="Anthropic",
        description="Direct Claude API with ephemeral prompt caching",
        env_key="ANTHROPIC_API_KEY",
        custody_name="inference-anthropic-key",
        example_models=(
            "claude-haiku-4-5-20251001",
            "claude-sonnet-4-5-20250929",
        ),
    ),
    "openai": InferenceProviderSpec(
        id="openai",
        name="OpenAI",
        description="Direct OpenAI API (GPT chat & Whisper STT)",
        env_key="OPENAI_API_KEY",
        custody_name="inference-openai-key",
        example_models=(
            "gpt-4.1-mini",
            "gpt-4o-mini",
            "gpt-4o",
        ),
    ),
    "ollama": InferenceProviderSpec(
        id="ollama",
        name="Local (Ollama)",
        description="On-host open-weight models; zero API key required",
        env_key=None,
        custody_name=None,
        example_models=(
            "qwen2.5:7b",
            "qwen2.5:3b",
            "llama3.2:3b",
            "deepseek-r1:8b",
        ),
    ),
    "vertex": InferenceProviderSpec(
        id="vertex",
        name="Google Vertex AI (Keyless)",
        description="Gemini via GCP Workload Identity / metadata server token (zero static API key)",
        env_key=None,
        custody_name=None,
        example_models=(
            "gemini-2.5-flash",
            "gemini-2.5-pro",
        ),
    ),
}

LOCAL_HARDWARE_TIERS: tuple[dict[str, str], ...] = (
    {"model": "qwen2.5:3b", "min_ram": "4 GB RAM (2 GB VRAM)", "notes": "Fastest starter; runs on nearly any laptop"},
    {"model": "llama3.2:3b", "min_ram": "4 GB RAM (2 GB VRAM)", "notes": "Lightweight conversational baseline"},
    {"model": "qwen2.5:7b", "min_ram": "8–16 GB RAM (6 GB VRAM)", "notes": "Recommended default local model"},
    {"model": "deepseek-r1:8b", "min_ram": "8–16 GB RAM (6 GB VRAM)", "notes": "Strong local reasoning"},
)


def recommend_initial_inference(
    providers: list[dict[str, Any]],
    *,
    vertex_project_set: bool = False,
    ollama_reachable: bool = False,
) -> dict[str, Any]:
    """Deterministically recommend initial provider/model from what is actually connected."""
    by_id = {p["id"]: p for p in providers}
    if vertex_project_set:
        return {
            "selected": {"provider": "vertex", "model": "gemini-2.5-flash", "reason": "Keyless GCP metadata identity detected"},
            "suggestions": [],
            "local_hardware_tiers": list(LOCAL_HARDWARE_TIERS),
        }
    if ollama_reachable:
        return {
            "selected": {"provider": "ollama", "model": "qwen2.5:7b", "reason": "Local Ollama server reachable; zero API key needed"},
            "suggestions": [],
            "local_hardware_tiers": list(LOCAL_HARDWARE_TIERS),
        }
    for pid, default_model, reason in (
        ("openrouter", "google/gemini-2.5-flash", "Connected OpenRouter unlocks Gemini, DeepSeek, Kimi, Qwen, Claude, and GPT"),
        ("huggingface", "Qwen/Qwen2.5-72B-Instruct", "Connected HuggingFace Router"),
        ("anthropic", "claude-haiku-4-5-20251001", "Connected Anthropic API"),
        ("openai", "gpt-4.1-mini", "Connected OpenAI API"),
    ):
        if by_id.get(pid, {}).get("configured"):
            return {
                "selected": {"provider": pid, "model": default_model, "reason": reason},
                "suggestions": [],
                "local_hardware_tiers": list(LOCAL_HARDWARE_TIERS),
            }
    return {
        "selected": None,
        "suggestions": [
            "Start local with Ollama (zero API keys): `ollama pull qwen2.5:7b` (8–16 GB RAM) or `qwen2.5:3b` (4 GB RAM).",
            "Or connect OpenRouter via one-click OAuth PKCE for Gemini, DeepSeek, Kimi, and Qwen with one account.",
        ],
        "local_hardware_tiers": list(LOCAL_HARDWARE_TIERS),
    }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def model_config_path(memory_dir: str | Path | None = None) -> Path:
    base = Path(str(memory_dir or os.environ.get("ZAUM_FACE_MEMORY_DIR") or "/data/face_memory"))
    return base / MODEL_CONFIG_FILENAME


def load_model_config(memory_dir: str | Path | None = None) -> dict[str, Any]:
    path = model_config_path(memory_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_model_config(
    memory_dir: str | Path | None,
    *,
    provider: str,
    model: str,
) -> dict[str, Any]:
    pid = (provider or "").strip().lower()
    if pid not in INFERENCE_PROVIDERS:
        raise ValueError(f"Unknown inference provider {pid!r}; expected one of {sorted(INFERENCE_PROVIDERS)}")
    clean_model = (model or "").strip()
    if not clean_model:
        raise ValueError("Model ID must be non-empty")
    path = model_config_path(memory_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "provider": pid,
        "model": clean_model,
        "updated_at": _utc_now(),
        "source": str(path),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return record


async def list_inference_providers(
    custody_store: CustodyStore | None = None,
    *,
    memory_dir: str | Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Return provider status without ever exposing raw API keys."""
    src_env = env if env is not None else os.environ
    active = load_model_config(memory_dir)
    active_provider = str(active.get("provider") or "").strip().lower()
    custody_names: set[str] = set()
    if custody_store is not None:
        creds = await custody_store.list_credentials(None)
        custody_names = {str(c.get("name") or "") for c in creds}

    providers: list[dict[str, Any]] = []
    for spec in INFERENCE_PROVIDERS.values():
        in_custody = bool(spec.custody_name and spec.custody_name in custody_names)
        in_env = bool(spec.env_key and (src_env.get(spec.env_key) or "").strip())
        if spec.env_key is None:
            key_source = "local"
            configured = True
        elif in_custody:
            key_source = "custody"
            configured = True
        elif in_env:
            key_source = "env"
            configured = True
        else:
            key_source = "none"
            configured = False
        is_active = active_provider == spec.id
        providers.append({
            "id": spec.id,
            "name": spec.name,
            "description": spec.description,
            "configured": configured,
            "key_source": key_source,
            "active": is_active,
            "requires_key": spec.env_key is not None,
            "example_models": list(spec.example_models),
        })
    return {
        "active": {
            "provider": active_provider or None,
            "model": active.get("model"),
            "updated_at": active.get("updated_at"),
            "source": str(model_config_path(memory_dir)),
        },
        "providers": providers,
    }
