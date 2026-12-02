"""Global user-level AgentFlow configuration for agents, models, and roles."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import os
import re
from pathlib import Path
import tempfile
import tomllib
from typing import Any

from .config import AGENTS, ConfigError


class GlobalConfigError(ConfigError):
    """Invalid, corrupted, or unreadable global AgentFlow configuration."""


CURRENT_SCHEMA_VERSION = 1
SUBAGENT_ROLES = ("development", "research", "code_analysis", "testing", "documentation")
FORBIDDEN_SECRET_KEYS = frozenset({"api_key", "apikey", "token", "secret", "password", "passwd", "auth_token"})


def parse_role_spec(spec: str) -> dict[str, str]:
    """Parse 'agent' or 'agent:provider/model' into role selection fields."""
    text = spec.strip()
    if not text:
        raise GlobalConfigError("especificação de papel vazia")
    if ":" not in text:
        if text not in AGENTS and text != "same":
            raise GlobalConfigError(f"agente desconhecido em roles: {text!r}")
        return {"agent": text, "provider": "", "model": ""}
    agent, rest = text.split(":", 1)
    if agent not in AGENTS:
        raise GlobalConfigError(f"agente desconhecido em roles: {agent!r}")
    if "/" not in rest:
        raise GlobalConfigError(f"especificação de papel deve usar 'agent:provider/model': {spec!r}")
    provider, model = rest.split("/", 1)
    if not provider.strip() or not model.strip():
        raise GlobalConfigError(f"provider/model inválido em roles: {spec!r}")
    return {"agent": agent, "provider": provider.strip(), "model": model.strip()}


def parse_alternative_spec(spec: str) -> tuple[str, str]:
    """Parse 'provider/model' into an authorized transfer alternative pair."""
    text = spec.strip()
    if "/" not in text:
        raise GlobalConfigError(f"alternativa autorizada deve usar 'provider/model': {spec!r}")
    provider, model = text.split("/", 1)
    if not provider.strip() or not model.strip():
        raise GlobalConfigError(f"alternativa autorizada inválida: {spec!r}")
    return (provider.strip(), model.strip())


def global_config_path() -> Path:
    """Return the OS-appropriate global config.toml path."""
    override = os.environ.get("AGENTFLOW_GLOBAL_CONFIG")
    if override:
        return Path(override)
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        return base / "AgentFlow" / "config.toml"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "agentflow" / "config.toml"


@dataclass
class RoleModelConfig:
    agent: str = "codex"
    provider: str = ""
    model: str = ""

    def validate(self, *, allow_empty: bool = False) -> None:
        if allow_empty and not self.agent and not self.provider and not self.model:
            return
        if self.agent not in AGENTS:
            raise GlobalConfigError(f"agente desconhecido na configuração global: {self.agent!r}")
        if bool(self.provider) != bool(self.model):
            raise GlobalConfigError("provider e model devem ser informados juntos")


@dataclass
class GlobalConfig:
    schema_version: int = CURRENT_SCHEMA_VERSION
    orchestrator: RoleModelConfig = field(default_factory=lambda: RoleModelConfig(agent="codex"))
    worker_default: RoleModelConfig = field(default_factory=lambda: RoleModelConfig(agent="codex"))
    max_concurrent_workers: int = 2
    worker_distribution_policy: str = "round-robin"
    subagents: dict[str, RoleModelConfig] = field(default_factory=dict)
    adversarial_enabled: bool = False
    adversarial_independent: bool = True
    adversarial: RoleModelConfig = field(default_factory=lambda: RoleModelConfig(agent=""))
    fallback_policy: str = "none"
    fallback_models: list[str] = field(default_factory=list)
    execution_preferences: dict[str, Any] = field(default_factory=lambda: {"auto_discover": True})
    inference_gateway: dict[str, Any] = field(default_factory=dict)
    model_routing: dict[str, Any] = field(default_factory=dict)
    roles: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        if self.schema_version != CURRENT_SCHEMA_VERSION:
            raise GlobalConfigError(f"schema_version global não suportado: {self.schema_version}")
        self.orchestrator.validate()
        self.worker_default.validate()
        if not isinstance(self.max_concurrent_workers, int) or self.max_concurrent_workers < 1:
            raise GlobalConfigError("max_concurrent_workers deve ser >= 1")
        if self.worker_distribution_policy not in ("round-robin", "reuse-first", "isolated"):
            raise GlobalConfigError(f"política de distribuição inválida: {self.worker_distribution_policy!r}")
        for role_name, cfg in self.subagents.items():
            if role_name not in SUBAGENT_ROLES:
                raise GlobalConfigError(f"papel de subagente desconhecido: {role_name!r}")
            cfg.validate(allow_empty=True)
        if self.adversarial_enabled:
            self.adversarial.validate()
        else:
            self.adversarial.validate(allow_empty=True)
        if self.fallback_policy not in ("none", "ordered", "same-provider"):
            raise GlobalConfigError(f"política de fallback inválida: {self.fallback_policy!r}")
        gateway = self.inference_gateway
        if not isinstance(gateway, dict):
            raise GlobalConfigError("inference_gateway deve ser uma tabela")
        if gateway:
            allowed = {"enabled", "provider", "model", "endpoint", "api_key_env", "timeout_seconds", "adapter"}
            if set(gateway) - allowed:
                raise GlobalConfigError("opção desconhecida em inference_gateway")
            if type(gateway.get("enabled", True)) is not bool:
                raise GlobalConfigError("inference_gateway.enabled deve ser boolean")
            if gateway.get("enabled", True):
                if type(gateway.get("timeout_seconds", 60)) not in (int, float) or gateway.get("timeout_seconds", 60) <= 0:
                    raise GlobalConfigError("inference_gateway.timeout_seconds deve ser positivo")
                if gateway.get("provider") == "cli":
                    if gateway.get("adapter") not in {"codex", "antigravity"}:
                        raise GlobalConfigError("gateway CLI requer adapter codex ou antigravity")
                    if gateway.get("endpoint") or gateway.get("api_key_env"):
                        raise GlobalConfigError("gateway CLI não aceita endpoint nem api_key_env")
                elif gateway.get("provider") == "openai_compatible":
                    if not all(isinstance(gateway.get(key), str) and gateway[key].strip()
                               for key in ("model", "endpoint", "api_key_env")) or gateway.get("adapter"):
                        raise GlobalConfigError("gateway API requer model, endpoint e api_key_env")
                    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", gateway["api_key_env"]):
                        raise GlobalConfigError("inference_gateway.api_key_env inválido")
                    from urllib.parse import urlsplit
                    endpoint = urlsplit(gateway["endpoint"])
                    if endpoint.scheme not in {"http", "https"} or not endpoint.netloc or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment:
                        raise GlobalConfigError("inference_gateway.endpoint inválido")
                else:
                    raise GlobalConfigError("provider de inference_gateway inválido")
        routing = self.model_routing
        if not isinstance(routing, dict):
            raise GlobalConfigError("model_routing deve ser uma tabela")
        if routing:
            allowed_routing = {"enabled", "id", "max_attempts", "required_capabilities",
                               "excluded_failure_classes", "escalation_evidence_ids",
                               "max_tokens", "max_latency_seconds", "max_cost", "currency",
                               "authorization_required", "authorized_alternatives"}
            if set(routing) - allowed_routing:
                raise GlobalConfigError("opção desconhecida em model_routing")
            from .agents.routing_policy import ModelRoutingPolicy
            from .agents.contracts import ExecutionError
            try:
                ModelRoutingPolicy(
                    str(routing.get("id", "runtime-routing")), 1,
                    routing.get("enabled", False),
                    tuple(routing.get("required_capabilities", ())),
                    tuple(routing.get("excluded_failure_classes", ())),
                    tuple(routing.get("escalation_evidence_ids", ())),
                    routing.get("max_attempts", 1), routing.get("max_tokens"),
                    routing.get("max_latency_seconds"), routing.get("max_cost"),
                    routing.get("currency"), routing.get("authorization_required", True),
                    tuple(tuple(pair) for pair in routing.get("authorized_alternatives", ())))
            except (TypeError, ValueError, ExecutionError) as exc:
                raise GlobalConfigError(f"model_routing inválido: {exc}") from exc
        for name in ("skill_paths", "mcp_servers", "external_tools"):
            values = self.execution_preferences.get(name, [])
            if (not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() or "\x00" in v for v in values)
                    or len(set(values)) != len(values)):
                raise GlobalConfigError(f"fonte de capacidades inválida: {name}")
        commands = self.execution_preferences.get("mcp_commands", {})
        if (not isinstance(commands, dict)
                or any(not isinstance(name, str) or not name.strip()
                       or not isinstance(parts, list) or not parts
                       or any(not isinstance(part, str) or not part.strip() or "\x00" in part for part in parts)
                       for name, parts in commands.items())):
            raise GlobalConfigError("comandos MCP inválidos")
        roles_cfg = self.roles
        if not isinstance(roles_cfg, dict):
            raise GlobalConfigError("roles deve ser uma tabela")
        if roles_cfg:
            allowed_roles = {"orchestrator", "executor", "reviewer", "authorized_alternatives"}
            if set(roles_cfg) - allowed_roles:
                raise GlobalConfigError("opção desconhecida em roles")
            for role_key in ("orchestrator", "executor", "reviewer"):
                if role_key in roles_cfg:
                    spec = roles_cfg[role_key]
                    if not isinstance(spec, str) or not spec.strip():
                        raise GlobalConfigError(f"roles.{role_key} deve ser string não vazia")
                    parse_role_spec(spec)
            if "authorized_alternatives" in roles_cfg:
                alts = roles_cfg["authorized_alternatives"]
                if not isinstance(alts, list) or any(not isinstance(a, str) for a in alts):
                    raise GlobalConfigError("roles.authorized_alternatives deve ser lista de strings")
                for alt in alts:
                    parse_alternative_spec(alt)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "orchestrator": asdict(self.orchestrator),
            "workers": {
                "default": asdict(self.worker_default),
                "max_concurrent": self.max_concurrent_workers,
                "distribution_policy": self.worker_distribution_policy,
            },
            "subagents": {k: asdict(v) for k, v in self.subagents.items()},
            "adversarial": {
                "enabled": self.adversarial_enabled,
                "independent_from_executor": self.adversarial_independent,
                **asdict(self.adversarial),
            },
            "fallback": {
                "policy": self.fallback_policy,
                "models": list(self.fallback_models),
            },
            "preferences": dict(self.execution_preferences),
            "inference_gateway": dict(self.inference_gateway),
            "model_routing": dict(self.model_routing),
        }


def _check_no_secrets(data: Any, prefix: str = "") -> None:
    if isinstance(data, dict):
        for key, value in data.items():
            lowered = str(key).lower()
            if lowered in FORBIDDEN_SECRET_KEYS and value:
                raise GlobalConfigError(f"credenciais/segredos não podem ser armazenados na configuração global ({prefix}{key})")
            _check_no_secrets(value, f"{prefix}{key}.")


def _toml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _serialize_toml(cfg: GlobalConfig) -> str:
    lines = [f"schema_version = {cfg.schema_version}", ""]
    lines.append("[orchestrator]")
    lines.append(f"agent = {_toml_quote(cfg.orchestrator.agent)}")
    lines.append(f"provider = {_toml_quote(cfg.orchestrator.provider)}")
    lines.append(f"model = {_toml_quote(cfg.orchestrator.model)}")
    lines.append("")
    lines.append("[workers]")
    lines.append(f"max_concurrent = {cfg.max_concurrent_workers}")
    lines.append(f"distribution_policy = {_toml_quote(cfg.worker_distribution_policy)}")
    lines.append("")
    lines.append("[workers.default]")
    lines.append(f"agent = {_toml_quote(cfg.worker_default.agent)}")
    lines.append(f"provider = {_toml_quote(cfg.worker_default.provider)}")
    lines.append(f"model = {_toml_quote(cfg.worker_default.model)}")
    lines.append("")
    for role_name, sub_cfg in sorted(cfg.subagents.items()):
        lines.append(f"[subagents.{role_name}]")
        lines.append(f"agent = {_toml_quote(sub_cfg.agent)}")
        lines.append(f"provider = {_toml_quote(sub_cfg.provider)}")
        lines.append(f"model = {_toml_quote(sub_cfg.model)}")
        lines.append("")
    lines.append("[adversarial]")
    lines.append(f"enabled = {'true' if cfg.adversarial_enabled else 'false'}")
    lines.append(f"independent_from_executor = {'true' if cfg.adversarial_independent else 'false'}")
    lines.append(f"agent = {_toml_quote(cfg.adversarial.agent)}")
    lines.append(f"provider = {_toml_quote(cfg.adversarial.provider)}")
    lines.append(f"model = {_toml_quote(cfg.adversarial.model)}")
    lines.append("")
    lines.append("[fallback]")
    lines.append(f"policy = {_toml_quote(cfg.fallback_policy)}")
    models_str = ", ".join(_toml_quote(m) for m in cfg.fallback_models)
    lines.append(f"models = [{models_str}]")
    lines.append("")
    lines.append("[preferences]")
    auto_disc = cfg.execution_preferences.get("auto_discover", True)
    lines.append(f"auto_discover = {'true' if auto_disc else 'false'}")
    for name in ("skill_paths", "mcp_servers", "external_tools"):
        values = cfg.execution_preferences.get(name, [])
        lines.append(f"{name} = [{', '.join(_toml_quote(value) for value in values)}]")
    commands = cfg.execution_preferences.get("mcp_commands", {})
    if commands:
        lines.append("")
        lines.append("[preferences.mcp_commands]")
        for name, parts in sorted(commands.items()):
            lines.append(f"{_toml_quote(name)} = [{', '.join(_toml_quote(part) for part in parts)}]")
    if cfg.inference_gateway:
        lines.append("")
        lines.append("[inference_gateway]")
        for key, value in cfg.inference_gateway.items():
            if isinstance(value, bool):
                rendered = "true" if value else "false"
            elif isinstance(value, (int, float)):
                rendered = str(value)
            elif isinstance(value, str):
                rendered = _toml_quote(value)
            else:
                raise GlobalConfigError("valor inválido em inference_gateway")
            lines.append(f"{key} = {rendered}")
    if cfg.model_routing:
        lines.append("")
        lines.append("[model_routing]")
        for key, value in cfg.model_routing.items():
            if isinstance(value, bool):
                rendered = "true" if value else "false"
            elif isinstance(value, int):
                rendered = str(value)
            elif isinstance(value, str):
                rendered = _toml_quote(value)
            elif isinstance(value, (list, tuple)):
                if value and isinstance(value[0], (list, tuple)):
                    rendered = "[" + ", ".join("[" + ", ".join(_toml_quote(str(part)) for part in pair) + "]" for pair in value) + "]"
                else:
                    rendered = "[" + ", ".join(_toml_quote(str(item)) for item in value) + "]"
            elif value is None:
                continue
            else:
                raise GlobalConfigError("valor inválido em model_routing")
            lines.append(f"{key} = {rendered}")
    if cfg.roles:
        lines.extend(["", "[roles]"])
        for role_key in ("orchestrator", "executor", "reviewer"):
            if role_key in cfg.roles:
                lines.append(f"{role_key} = {_toml_quote(str(cfg.roles[role_key]))}")
        if "authorized_alternatives" in cfg.roles:
            alts = cfg.roles["authorized_alternatives"]
            rendered = "[" + ", ".join(_toml_quote(str(a)) for a in alts) + "]"
            lines.append(f"authorized_alternatives = {rendered}")
    lines.append("")
    return "\n".join(lines)


def _migrate_raw(raw: dict[str, Any]) -> dict[str, Any]:
    version = raw.get("schema_version", 0)
    if version == 0:
        # Migrate legacy/minimal v0 dict into v1 structure
        default_agent = raw.get("agent", "codex")
        return {
            "schema_version": 1,
            "orchestrator": {"agent": default_agent, "provider": "", "model": ""},
            "workers": {"default": {"agent": default_agent, "provider": "", "model": ""}, "max_concurrent": 2, "distribution_policy": "round-robin"},
        }
    return raw


def load_global_config(path: Path | None = None) -> GlobalConfig | None:
    """Load and validate global config. Returns None if file does not exist."""
    target = path or global_config_path()
    if not target.is_file():
        return None
    try:
        raw_bytes = target.read_bytes()
        raw = tomllib.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise GlobalConfigError(f"configuração global corrompida ou ilegível: {exc}") from exc
    if not isinstance(raw, dict):
        raise GlobalConfigError("configuração global deve ser uma tabela TOML")
    _check_no_secrets(raw)
    raw = _migrate_raw(raw)
    orch = raw.get("orchestrator", {})
    workers = raw.get("workers", {})
    w_def = workers.get("default", {})
    adv = raw.get("adversarial", {})
    fb = raw.get("fallback", {})
    prefs = raw.get("preferences", {})
    subagents_raw = raw.get("subagents", {})
    gateway = raw.get("inference_gateway", {})
    routing = raw.get("model_routing", {})
    roles_cfg = raw.get("roles", {})
    if not all(isinstance(x, dict) for x in (orch, workers, w_def, adv, fb, prefs, subagents_raw, gateway, routing, roles_cfg)):
        raise GlobalConfigError("estrutura inválida na configuração global")
    subagents = {
        k: RoleModelConfig(
            agent=str(v.get("agent", "")),
            provider=str(v.get("provider", "")),
            model=str(v.get("model", "")),
        )
        for k, v in subagents_raw.items()
        if isinstance(v, dict)
    }
    cfg = GlobalConfig(
        schema_version=int(raw.get("schema_version", CURRENT_SCHEMA_VERSION)),
        orchestrator=RoleModelConfig(
            agent=str(orch.get("agent", "codex")),
            provider=str(orch.get("provider", "")),
            model=str(orch.get("model", "")),
        ),
        worker_default=RoleModelConfig(
            agent=str(w_def.get("agent", "codex")),
            provider=str(w_def.get("provider", "")),
            model=str(w_def.get("model", "")),
        ),
        max_concurrent_workers=int(workers.get("max_concurrent", 2)),
        worker_distribution_policy=str(workers.get("distribution_policy", "round-robin")),
        subagents=subagents,
        adversarial_enabled=bool(adv.get("enabled", False)),
        adversarial_independent=bool(adv.get("independent_from_executor", True)),
        adversarial=RoleModelConfig(
            agent=str(adv.get("agent", "")),
            provider=str(adv.get("provider", "")),
            model=str(adv.get("model", "")),
        ),
        fallback_policy=str(fb.get("policy", "none")),
        fallback_models=[str(m) for m in fb.get("models", [])],
        execution_preferences=dict(prefs) if prefs else {"auto_discover": True},
        inference_gateway=dict(gateway),
        model_routing=dict(routing),
        roles=dict(roles_cfg),
    )
    cfg.validate()
    return cfg


def save_global_config(cfg: GlobalConfig, path: Path | None = None) -> Path:
    """Validate and atomically persist global configuration."""
    cfg.validate()
    target = path or global_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    content = _serialize_toml(cfg)
    fd, tmp_name = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def default_global_config(preferred_agent: str = "codex") -> GlobalConfig:
    """Build a default GlobalConfig using the preferred or fallback agent."""
    agent = preferred_agent if preferred_agent in AGENTS else "codex"
    return GlobalConfig(
        orchestrator=RoleModelConfig(agent=agent),
        worker_default=RoleModelConfig(agent=agent),
    )
