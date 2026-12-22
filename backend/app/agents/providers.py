"""Provider discovery: which assistants exist, and whether each one works right now."""

import threading
import time

from app.agents.base import AgentError, AgentProvider, Availability, ProviderId
from app.agents.codex import CodexProvider
from app.agents.config import AssistantConfig
from app.agents.ollama import OllamaProvider

# Checking Codex runs the CLI a few times, so results are reused briefly.
AVAILABILITY_TTL_SECONDS = 30.0

_providers: dict[ProviderId, AgentProvider] = {
    "codex": CodexProvider(),
    "ollama": OllamaProvider(),
}
_cache: dict[tuple[ProviderId, str], tuple[float, Availability]] = {}
_lock = threading.Lock()


def all_providers() -> list[AgentProvider]:
    return list(_providers.values())


def get_provider(provider_id: str) -> AgentProvider:
    provider: AgentProvider | None = None
    for candidate in _providers.values():
        if candidate.id == provider_id:
            provider = candidate
    if provider is None:
        raise AgentError("invalid_request", f"Unknown assistant provider {provider_id!r}")
    return provider


def set_provider(provider: AgentProvider) -> AgentProvider:
    """Replace a provider (tests). Returns the one it replaced."""
    with _lock:
        previous = _providers[provider.id]
        _providers[provider.id] = provider
        _cache.clear()
    return previous


def availability(
    provider: AgentProvider, config: AssistantConfig, *, refresh: bool = False
) -> Availability:
    # The relevant config section is part of the key, so a settings change rechecks.
    key = (provider.id, getattr(config, provider.id).model_dump_json())
    now = time.monotonic()
    with _lock:
        cached = _cache.get(key)
    if cached and not refresh and now - cached[0] < AVAILABILITY_TTL_SECONDS:
        return cached[1]
    result = provider.check_availability(config)
    with _lock:
        _cache[key] = (now, result)
    return result


def clear_cache() -> None:
    with _lock:
        _cache.clear()
