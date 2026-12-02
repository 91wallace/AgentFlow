"""Read-only inventory over an explicitly composed adapter registry.

Installation, adapter compatibility, authentication, and model access are separate
observations. A configured model is never evidence of access to that model.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import os
import threading
import time

from .contracts import AgentAvailability, AgentCapabilities, ExecutionError
from .models import ModelDescriptor
from .registry import AdapterDescriptor, AgentRegistry


@dataclass(frozen=True)
class AgentDiscovery:
    descriptor: AdapterDescriptor
    availability: AgentAvailability
    capabilities: AgentCapabilities | None = None
    capabilities_source: str = "unknown"
    configured_provider: str = ""
    configured_model: str = ""
    models: tuple[ModelDescriptor, ...] = ()
    model_listing: str = "unsupported"
    authentication: str = "unknown"
    limitations: tuple[str, ...] = ()

    @property
    def inference_ready(self) -> bool:
        """Native CLI authentication is sufficient for its own provider path."""
        return self.availability.status == "available" and self.authentication == "authenticated"


class _ModelInventoryCache:
    """Short-lived, process-local cache for the existing adapter inventory probes."""

    def __init__(self, ttl_seconds: float = 300.0):
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._items = {}

    def _key(self, adapter_id, executable, version):
        names = ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
                 "CODEX_HOME", "GEMINI_CLI_HOME", "ANTIGRAVITY_HOME")
        profile = tuple((name, os.path.normcase(os.path.realpath(os.path.expanduser(os.environ.get(name, "")))))
                        if os.environ.get(name) else (name, "") for name in names)
        return (adapter_id, executable, version, profile)

    def get(self, adapter_id, executable, version):
        key = self._key(adapter_id, executable, version)
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires, models = item
            if expires <= time.monotonic():
                self._items.pop(key, None)
                return None
            return models

    def put(self, adapter_id, executable, version, models):
        key = self._key(adapter_id, executable, version)
        with self._lock:
            self._items[key] = (time.monotonic() + self.ttl_seconds, tuple(models))

    def invalidate(self, adapter_id=None):
        with self._lock:
            if adapter_id is None:
                self._items.clear()
            else:
                self._items = {key: value for key, value in self._items.items()
                               if key[0] != adapter_id}


_MODEL_INVENTORY_CACHE = _ModelInventoryCache()


def invalidate_discovery_cache(adapter_id: str | None = None) -> None:
    """Invalidate cached model inventories globally or for one adapter."""
    _MODEL_INVENTORY_CACHE.invalidate(adapter_id)


def discover_agents(registry: AgentRegistry, *, profiles=None) -> tuple[AgentDiscovery, ...]:
    """Inspect every registration, isolating expected probe failures per adapter.

    Optional ``discover_models`` hooks must return ModelDescriptor values backed
    by a provider-supported inventory. No inferred catalogue or model prompt is
    used. Registry construction remains at the application boundary.
    """
    reports = []
    for adapter_id in registry.ids():
        descriptor = registry.descriptor(adapter_id)
        adapter = registry.resolve(adapter_id)
        profile = (profiles or {}).get(adapter_id, {})
        limitations = []
        capabilities = None
        models = ()
        listing = "unsupported"
        try:
            hook = getattr(adapter, "discover", None)
            if hook is None:
                availability = AgentAvailability(
                    adapter_id, "unknown", descriptor.executable, None,
                    "registry", "discovery_unsupported", datetime.now(timezone.utc).isoformat())
            else:
                availability = hook()
                if not isinstance(availability, AgentAvailability) or availability.adapter_id != adapter_id:
                    raise ExecutionError("identidade da descoberta diverge do registry")
        except Exception:
            availability = AgentAvailability(
                adapter_id, "unknown", descriptor.executable, None,
                "registry", "probe_failed", datetime.now(timezone.utc).isoformat())
            capabilities = None
            limitations.append("adapter_probe_failed")
        capability_hook = getattr(adapter, "capabilities", None)
        if capability_hook and availability.status == "available":
            try:
                capabilities = capability_hook()
                if not isinstance(capabilities, AgentCapabilities):
                    raise ExecutionError("capabilities de descoberta inválidas")
            except Exception:
                capabilities = None
                limitations.append("capability_probe_failed")
        model_hook = getattr(adapter, "discover_models", None)
        if model_hook and availability.status == "available":
            cached = _MODEL_INVENTORY_CACHE.get(
                adapter_id, availability.executable or descriptor.executable,
                availability.version or "unknown")
            if cached is not None:
                models, listing = cached, "supported"
            else:
                try:
                    discovered = model_hook()
                    models = tuple(discovered or ())
                    if (any(not isinstance(model, ModelDescriptor) for model in models)
                            or any(not model.observed_at for model in models)
                            or len({(model.provider_id, model.model_id) for model in models}) != len(models)):
                        raise ExecutionError("catálogo de modelos inválido")
                    listing = "supported" if discovered is not None else "unsupported"
                    if discovered is not None:
                        _MODEL_INVENTORY_CACHE.put(
                            adapter_id, availability.executable or descriptor.executable,
                            availability.version or "unknown", models)
                except Exception:
                    models = ()
                    listing = "failed"
                    limitations.append("model_probe_failed")
        if listing == "unsupported":
            limitations.append("model_listing_unsupported")
        auth_hook = getattr(adapter, "discover_authentication", None)
        authentication = "unknown"
        if auth_hook and availability.status == "available":
            try:
                authentication = auth_hook()
                if authentication not in {"authenticated", "unauthenticated", "unknown"}:
                    raise ExecutionError("authentication observation invalid")
            except Exception:
                authentication = "unknown"
                limitations.append("authentication_probe_failed")
        if authentication == "unknown":
            limitations.append("authentication_not_confirmed")
        if profile.get("model"):
            limitations.append("configured_model_does_not_prove_access")
        reports.append(AgentDiscovery(
            descriptor, availability, capabilities,
            "adapter_declaration" if capabilities is not None else "unknown",
            profile.get("provider", ""), profile.get("model", ""), models, listing,
            authentication=authentication, limitations=tuple(limitations)))
    return tuple(reports)
