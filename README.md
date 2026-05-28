# Codex A2A Adapter

Docker-only A2A adapter for exposing `codex exec` as an A2A agent server.

## Build

```bash
cd "/Users/sunshikang/Desktop/A2A adapter"
docker build -t codex-a2a-adapter .
```

## Run

```bash
docker run --rm -p 8010:8010 \
  -v "$HOME/.codex:/root/.codex:ro" \
  -v "/path/to/workspace:/workspace" \
  -e CODEX_A2A_ALLOWED_ROOTS="/workspace" \
  -e CODEX_A2A_DEFAULT_CWD="/workspace" \
  codex-a2a-adapter
```

If Codex needs to refresh auth/session state, change the `~/.codex` mount from `:ro` to `:rw`.

Agent card:

```txt
http://127.0.0.1:8010/.well-known/agent-card.json
```

JSON-RPC endpoint:

```txt
POST http://127.0.0.1:8010/
A2A-Version: 1.0
```

## Task Input

Plain text is treated as the Codex prompt and runs in `CODEX_A2A_DEFAULT_CWD`.

For controlled execution, send a JSON object as the message text:

```json
{
  "prompt": "Inspect this repo and summarize the test strategy. Do not edit files.",
  "cwd": "/workspace",
  "sandbox": "read-only",
  "approval": "never",
  "timeout_seconds": 900,
  "skip_git_repo_check": true,
  "extra_args": ["--ephemeral"]
}
```

Supported fields:

- `prompt`: required for JSON input.
- `cwd`: workspace for `codex exec`; must be under `CODEX_A2A_ALLOWED_ROOTS`.
- `model`: optional Codex model override.
- `profile`: optional Codex profile.
- `sandbox`: `read-only`, `workspace-write`, or `danger-full-access`.
- `approval`: `never`, `on-request`, `untrusted`, or `on-failure`.
- `timeout_seconds`: capped by `CODEX_A2A_MAX_TIMEOUT_SECONDS`.
- `skip_git_repo_check`: passes `--skip-git-repo-check`.
- `extra_args`: limited to safe flags in `codex_runner.py`.

`danger-full-access` is blocked unless `CODEX_A2A_ALLOW_DANGER=1` is set.

## Environment

```txt
CODEX_A2A_ALLOWED_ROOTS        Path allowlist, separated by os.pathsep.
CODEX_A2A_DEFAULT_CWD          Default workspace. Defaults to /workspace in Docker.
CODEX_A2A_HOST                 Bind host. Defaults to 0.0.0.0 in Docker.
CODEX_A2A_PORT                 Bind port. Defaults to 8010.
CODEX_A2A_PUBLIC_URL           URL placed in AgentCard.
CODEX_A2A_MAX_CONCURRENCY      Concurrent codex exec jobs. Defaults to 2.
CODEX_A2A_TIMEOUT_SECONDS      Default task timeout. Defaults to 900.
CODEX_A2A_MAX_TIMEOUT_SECONDS  Max accepted timeout. Defaults to 7200.
CODEX_A2A_ALLOW_DANGER         Set to 1 to allow danger-full-access sandbox.
CODEX_A2A_ARTIFACT_MODE        compact or debug. Defaults to compact.
```

`compact` returns minimal success output. `debug` also returns command and stdout/stderr tails for troubleshooting.

## Safety

Treat A2A input as untrusted. This adapter validates workspace paths and blocks dangerous Codex flags, but Codex tasks can still modify files when `sandbox` is `workspace-write`. For parallel workers, prefer one mounted git worktree per container.
