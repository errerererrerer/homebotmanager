"""Discover models from local Ollama and OpenAI-compatible servers."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import cast
from urllib.parse import urlsplit, urlunsplit

from .model_speed import _read_json


@dataclass(frozen=True)
class DetectedModel:
    """One model found at a local model-server address."""

    id: str
    program: str
    name: str
    url: str
    loaded: bool | None
    context_length: int | None


def _context_length(value: object) -> int | None:
    """Return a nonnegative integer context length, excluding booleans."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _clean_url(value: str, server_port: int) -> str | None:
    """Validate one loopback HTTP base address and remove its final slash."""
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except (AttributeError, ValueError):
        return None
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        return None
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        return None
    if (
        parsed.path not in ("", "/")
        or (port is not None and not 1 <= port <= 65535)
        or (port if port is not None else 80) == server_port
    ):
        return None
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))


def _candidates(model_url: str, server_port: int) -> tuple[str, ...]:
    """Return unique valid addresses in their specified probe order."""
    candidates: list[str] = []
    seen: set[str] = set()
    for value in (model_url, "http://127.0.0.1:8090", "http://127.0.0.1:11434"):
        cleaned = _clean_url(value, server_port)
        if cleaned is not None and cleaned not in seen:
            seen.add(cleaned)
            candidates.append(cleaned)
    return tuple(candidates)


def _ollama_models(url: str, opener: Callable[..., object] | None) -> tuple[DetectedModel, ...]:
    """Read Ollama disk models and their optional loaded-state details."""
    tags_data = _read_json(url, "/api/tags", opener)
    ps_data = _read_json(url, "/api/ps", opener)
    if not isinstance(tags_data, dict) or not isinstance(tags_data.get("models"), list):
        return ()
    tags = cast(list[object], tags_data["models"])
    ps_valid = isinstance(ps_data, dict) and isinstance(ps_data.get("models"), list)
    running: dict[str, int | None] = {}
    if ps_valid and isinstance(ps_data, dict):
        ps_models = cast(list[object], ps_data["models"])
        for item in ps_models:
            if not isinstance(item, dict):
                ps_valid = False
                break
            name = item.get("name")
            if not isinstance(name, str) or not name.strip():
                ps_valid = False
                break
            running[name] = _context_length(item.get("context_length"))

    models: list[DetectedModel] = []
    for item in tags:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        capabilities = item.get("capabilities")
        if isinstance(capabilities, list) and "completion" not in capabilities:
            continue
        loaded: bool | None = None
        context_length = None
        if ps_valid:
            loaded = name in running
            if loaded:
                context_length = running[name]
        models.append(DetectedModel(f"ollama/{name}", "Ollama", name, url, loaded, context_length))
    return tuple(models)


def _v1_models(url: str, opener: Callable[..., object] | None) -> tuple[DetectedModel, ...]:
    """Read Basalt and llama-server entries from an OpenAI-compatible response."""
    response = _read_json(url, "/v1/models", opener)
    if not isinstance(response, dict) or not isinstance(response.get("data"), list):
        return ()
    models: list[DetectedModel] = []
    for item in cast(list[object], response["data"]):
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            continue
        short_name = PurePosixPath(raw_id).name if raw_id.startswith("/") else raw_id
        if not short_name:
            continue
        if item.get("owned_by") == "basalt":
            program = "Basalt"
            prefix = "basalt"
            status = item.get("status")
            loaded = isinstance(status, dict) and status.get("value") == "loaded"
            context_length = _context_length(item.get("context_length"))
        else:
            program = "llama-server"
            prefix = "llama-server"
            loaded = True
            meta = item.get("meta")
            context_length = _context_length(meta.get("n_ctx")) if isinstance(meta, dict) else None
        models.append(DetectedModel(f"{prefix}/{short_name}", program, raw_id, url, loaded, context_length))
    return tuple(models)


def _probe(url: str, opener: Callable[..., object] | None) -> tuple[DetectedModel, ...]:
    """Probe one address, recognizing Ollama before using compatible APIs."""
    version_data = _read_json(url, "/api/version", opener)
    version = version_data.get("version") if isinstance(version_data, dict) else None
    if isinstance(version, str) and version.strip():
        return _ollama_models(url, opener)
    return _v1_models(url, opener)


def discover_models(
    model_url: str,
    server_port: int,
    opener: Callable[..., object] | None = None,
) -> tuple[DetectedModel, ...]:
    """Scan all allowed addresses in parallel without retaining a cache."""
    candidates = _candidates(model_url, server_port)
    if not candidates:
        return ()
    with ThreadPoolExecutor(max_workers=len(candidates)) as executor:
        futures = [executor.submit(_probe, url, opener) for url in candidates]
        results = [future.result() for future in futures]

    detected: list[DetectedModel] = []
    seen_ids: set[str] = set()
    for models in results:
        for model in models:
            if model.id not in seen_ids:
                seen_ids.add(model.id)
                detected.append(model)
    return tuple(detected)
