"""Explicit provider choice. Never silently send local evidence to a hosted model."""

import os

import httpx


def provider_name() -> str:
    return os.getenv("CHBOT_PROVIDER", "ollama").strip().lower()


def _openai_settings():
    url = os.getenv("CHBOT_OPENAI_BASE_URL", "").strip().rstrip("/")
    model = os.getenv("CHBOT_OPENAI_MODEL", "").strip()
    key = os.getenv("CHBOT_OPENAI_API_KEY", "").strip()
    if not (url and model and key):
        raise ValueError("Set CHBOT_OPENAI_BASE_URL, CHBOT_OPENAI_MODEL and CHBOT_OPENAI_API_KEY")
    return url, model, key


def build_chat_model():
    timeout = float(os.getenv("CHBOT_MODEL_TIMEOUT", "120"))
    if provider_name() == "ollama":
        from langchain_ollama import ChatOllama

        gpu = os.getenv("OLLAMA_NUM_GPU", "").strip()
        return ChatOllama(
            model=os.getenv("OLLAMA_MODEL", "qwen2.5:7b"),
            base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
            temperature=0,
            num_gpu=int(gpu) if gpu else None,
            client_kwargs={"timeout": timeout, "trust_env": False},
        )
    if provider_name() == "openai":
        from langchain_openai import ChatOpenAI

        url, model, key = _openai_settings()
        return ChatOpenAI(
            base_url=url,
            model=model,
            api_key=key,
            temperature=0,
            timeout=timeout,
            max_retries=1,
            use_responses_api=False,
        )
    raise ValueError("CHBOT_PROVIDER must be ollama or openai")


def provider_status() -> dict:
    provider = provider_name()
    try:
        if provider == "ollama":
            url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
            expected = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
            response = httpx.get(f"{url}/api/tags", timeout=2, trust_env=False)
            response.raise_for_status()
            names = [item.get("name") or item.get("model") for item in response.json()["models"]]
        elif provider == "openai":
            url, expected, key = _openai_settings()
            response = httpx.get(
                f"{url}/models", headers={"Authorization": f"Bearer {key}"}, timeout=2
            )
            response.raise_for_status()
            names = [item.get("id") for item in response.json()["data"]]
        else:
            raise ValueError("Unknown provider")
        return {"provider": provider, "expected_model": expected, "available": expected in names}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return {"provider": provider, "available": False}
