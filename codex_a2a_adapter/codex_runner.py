from __future__ import annotations

import asyncio
import json
import os
import shlex
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import AdapterConfig, ConfigError, resolve_workspace


class RequestValidationError(ValueError):
    """Raised when an A2A task cannot be translated to a safe Codex CLI run."""


ALLOWED_SANDBOXES = {"read-only", "workspace-write", "danger-full-access"}
ALLOWED_APPROVALS = {"never", "on-request", "untrusted", "on-failure"}
ALLOWED_EXTRA_ARGS = {
    "--ephemeral",
    "--ignore-rules",
    "--ignore-user-config",
    "--skip-git-repo-check",
    "--strict-config",
}
BLOCKED_EXTRA_ARGS = {
    "--dangerously-bypass-approvals-and-sandbox",
    "--dangerously-bypass-hook-trust",
}


@dataclass(frozen=True)
class CodexRequest:
    prompt: str
    cwd: Path
    model: str | None
    profile: str | None
    sandbox: str
    approval: str
    timeout_seconds: int
    extra_args: tuple[str, ...]


@dataclass(frozen=True)
class CodexRunResult:
    exit_code: int
    cwd: Path
    command: tuple[str, ...]
    final_message: str
    stdout_tail: str
    stderr_tail: str
    timed_out: bool = False

    def as_artifact_text(self, *, debug: bool = False) -> str:
        status = "timed out" if self.timed_out else f"exit code {self.exit_code}"
        sections = [
            f"Codex CLI finished with {status}.",
            f"Workspace: {self.cwd}",
        ]
        if debug or self.exit_code != 0 or self.timed_out:
            sections.append(f"Command: {redact_command(self.command)}")
        if self.final_message.strip():
            sections.extend(["", "Final message:", self.final_message.strip()])
        if (debug or self.exit_code != 0 or self.timed_out) and self.stderr_tail.strip():
            sections.extend(["", "stderr tail:", self.stderr_tail.strip()])
        if (debug or self.exit_code != 0 or self.timed_out) and self.stdout_tail.strip() and not self.final_message.strip():
            sections.extend(["", "stdout tail:", self.stdout_tail.strip()])
        return "\n".join(sections)


class CodexRunner:
    def __init__(self, config: AdapterConfig) -> None:
        self._config = config
        self._semaphore = asyncio.Semaphore(config.max_concurrency)

    async def run_text(self, user_text: str) -> CodexRunResult:
        request = parse_request(user_text, self._config)
        async with self._semaphore:
            return await run_codex_exec(request)


def parse_request(user_text: str, config: AdapterConfig) -> CodexRequest:
    payload = _parse_json_payload(user_text)
    if payload is None:
        raw_prompt = user_text
        payload = {}
    else:
        raw_prompt = str(payload.get("prompt") or payload.get("instructions") or payload.get("task") or "")

    prompt = raw_prompt.strip()
    if not prompt:
        raise RequestValidationError("prompt is required")

    cwd = resolve_workspace(_optional_str(payload.get("cwd")), config)
    sandbox = _optional_str(payload.get("sandbox")) or "workspace-write"
    if sandbox not in ALLOWED_SANDBOXES:
        raise RequestValidationError(f"unsupported sandbox: {sandbox}")
    if sandbox == "danger-full-access" and not config.allow_danger:
        raise RequestValidationError("danger-full-access requires CODEX_A2A_ALLOW_DANGER=1")

    approval = _optional_str(payload.get("approval")) or "never"
    if approval not in ALLOWED_APPROVALS:
        raise RequestValidationError(f"unsupported approval policy: {approval}")

    timeout_seconds = _timeout_from_payload(payload, config)
    extra_args = _extra_args_from_payload(payload)
    if payload.get("skip_git_repo_check") is True and "--skip-git-repo-check" not in extra_args:
        extra_args = (*extra_args, "--skip-git-repo-check")

    return CodexRequest(
        prompt=prompt,
        cwd=cwd,
        model=_optional_str(payload.get("model")),
        profile=_optional_str(payload.get("profile")),
        sandbox=sandbox,
        approval=approval,
        timeout_seconds=timeout_seconds,
        extra_args=extra_args,
    )


def build_codex_command(request: CodexRequest, output_file: Path) -> tuple[str, ...]:
    command = [
        "codex",
        "--ask-for-approval",
        request.approval,
        "exec",
        "--json",
        "--output-last-message",
        str(output_file),
        "--sandbox",
        request.sandbox,
        "-C",
        str(request.cwd),
    ]
    if request.model:
        command.extend(["--model", request.model])
    if request.profile:
        command.extend(["--profile", request.profile])
    command.extend(request.extra_args)
    command.append("-")
    return tuple(command)


async def run_codex_exec(request: CodexRequest) -> CodexRunResult:
    with tempfile.TemporaryDirectory(prefix="codex-a2a-") as temp_dir:
        output_file = Path(temp_dir) / "last-message.txt"
        command = build_codex_command(request, output_file)
        env = os.environ.copy()
        env.setdefault("NO_COLOR", "1")
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(request.cwd),
            env=env,
        )
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(request.prompt.encode("utf-8")),
                timeout=request.timeout_seconds,
            )
            timed_out = False
        except asyncio.TimeoutError:
            process.kill()
            stdout_bytes, stderr_bytes = await process.communicate()
            timed_out = True

        stdout = stdout_bytes.decode("utf-8", errors="replace")
        stderr = stderr_bytes.decode("utf-8", errors="replace")
        final_message = _read_text_file(output_file) or _extract_last_message(stdout)
        exit_code = process.returncode if process.returncode is not None else -1
        if timed_out and exit_code == 0:
            exit_code = 124
        return CodexRunResult(
            exit_code=exit_code,
            cwd=request.cwd,
            command=command,
            final_message=final_message,
            stdout_tail=_tail(stdout),
            stderr_tail=_tail(stderr),
            timed_out=timed_out,
        )


def redact_command(command: tuple[str, ...]) -> str:
    return shlex.join(command)


def _parse_json_payload(user_text: str) -> dict[str, Any] | None:
    stripped = user_text.strip()
    if not stripped.startswith("{"):
        return None
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise RequestValidationError(f"invalid JSON task input: {exc}") from exc
    if not isinstance(payload, dict):
        raise RequestValidationError("JSON task input must be an object")
    return payload


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise RequestValidationError(f"expected string value, got {type(value).__name__}")
    stripped = value.strip()
    return stripped or None


def _timeout_from_payload(payload: dict[str, Any], config: AdapterConfig) -> int:
    raw = payload.get("timeout_seconds")
    if raw is None:
        return config.timeout_seconds
    if not isinstance(raw, int):
        raise RequestValidationError("timeout_seconds must be an integer")
    if raw < 1:
        raise RequestValidationError("timeout_seconds must be >= 1")
    return min(raw, config.max_timeout_seconds)


def _extra_args_from_payload(payload: dict[str, Any]) -> tuple[str, ...]:
    raw = payload.get("extra_args") or []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise RequestValidationError("extra_args must be a list of strings")
    args = []
    for arg in raw:
        if arg in BLOCKED_EXTRA_ARGS:
            raise RequestValidationError(f"blocked Codex CLI flag: {arg}")
        if arg not in ALLOWED_EXTRA_ARGS:
            raise RequestValidationError(f"extra_args contains unsupported flag: {arg}")
        args.append(arg)
    return tuple(args)


def _read_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
    except OSError as exc:
        raise ConfigError(f"failed to read Codex output file: {path}") from exc


def _extract_last_message(stdout: str) -> str:
    messages: list[str] = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        text = _find_text(event)
        if text:
            messages.append(text)
    return messages[-1].strip() if messages else ""


def _find_text(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("text", "message", "content", "last_message"):
            nested = value.get(key)
            if isinstance(nested, str) and nested.strip():
                return nested
        for nested in value.values():
            found = _find_text(nested)
            if found:
                return found
    if isinstance(value, list):
        for nested in value:
            found = _find_text(nested)
            if found:
                return found
    return None


def _tail(text: str, max_chars: int = 6000) -> str:
    if len(text) <= max_chars:
        return text
    return text[-max_chars:]
