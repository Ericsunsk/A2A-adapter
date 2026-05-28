from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class ConfigError(ValueError):
    """Raised when adapter configuration is invalid."""


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    return value


def _resolve_path(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _parse_roots(raw: str | None, default_cwd: Path) -> tuple[Path, ...]:
    if not raw:
        return (default_cwd,)
    roots = tuple(_resolve_path(part) for part in raw.split(os.pathsep) if part.strip())
    if not roots:
        raise ConfigError("CODEX_A2A_ALLOWED_ROOTS did not contain any usable paths")
    return roots


@dataclass(frozen=True)
class AdapterConfig:
    host: str
    port: int
    public_url: str
    default_cwd: Path
    allowed_roots: tuple[Path, ...]
    timeout_seconds: int
    max_timeout_seconds: int
    max_concurrency: int
    allow_danger: bool
    artifact_mode: str

    @classmethod
    def from_env(cls) -> "AdapterConfig":
        host = os.environ.get("CODEX_A2A_HOST", "127.0.0.1")
        port = _env_int("CODEX_A2A_PORT", 8010, minimum=1)
        default_cwd = _resolve_path(os.environ.get("CODEX_A2A_DEFAULT_CWD", os.getcwd()))
        allowed_roots = _parse_roots(os.environ.get("CODEX_A2A_ALLOWED_ROOTS"), default_cwd)
        timeout_seconds = _env_int("CODEX_A2A_TIMEOUT_SECONDS", 900, minimum=1)
        max_timeout_seconds = _env_int("CODEX_A2A_MAX_TIMEOUT_SECONDS", 7200, minimum=1)
        if timeout_seconds > max_timeout_seconds:
            raise ConfigError("CODEX_A2A_TIMEOUT_SECONDS must be <= CODEX_A2A_MAX_TIMEOUT_SECONDS")
        public_url = os.environ.get("CODEX_A2A_PUBLIC_URL", f"http://{host}:{port}")
        max_concurrency = _env_int("CODEX_A2A_MAX_CONCURRENCY", 2, minimum=1)
        allow_danger = os.environ.get("CODEX_A2A_ALLOW_DANGER") == "1"
        artifact_mode = os.environ.get("CODEX_A2A_ARTIFACT_MODE", "compact")
        if artifact_mode not in {"compact", "debug"}:
            raise ConfigError("CODEX_A2A_ARTIFACT_MODE must be 'compact' or 'debug'")
        return cls(
            host=host,
            port=port,
            public_url=public_url.rstrip("/"),
            default_cwd=default_cwd,
            allowed_roots=allowed_roots,
            timeout_seconds=timeout_seconds,
            max_timeout_seconds=max_timeout_seconds,
            max_concurrency=max_concurrency,
            allow_danger=allow_danger,
            artifact_mode=artifact_mode,
        )


def is_path_allowed(path: Path, allowed_roots: tuple[Path, ...]) -> bool:
    resolved = _resolve_path(path)
    for root in allowed_roots:
        if resolved == root or root in resolved.parents:
            return True
    return False


def resolve_workspace(cwd: str | None, config: AdapterConfig) -> Path:
    workspace = _resolve_path(cwd) if cwd else config.default_cwd
    if not is_path_allowed(workspace, config.allowed_roots):
        allowed = ", ".join(str(root) for root in config.allowed_roots)
        raise ConfigError(f"cwd is outside CODEX_A2A_ALLOWED_ROOTS: {workspace}. Allowed roots: {allowed}")
    if not workspace.exists():
        raise ConfigError(f"cwd does not exist: {workspace}")
    if not workspace.is_dir():
        raise ConfigError(f"cwd is not a directory: {workspace}")
    return workspace
