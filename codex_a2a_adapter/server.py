from __future__ import annotations

import logging

import uvicorn
from a2a.helpers import new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types.a2a_pb2 import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from a2a.utils.constants import PROTOCOL_VERSION_CURRENT, TransportProtocol
from starlette.applications import Starlette

from .config import AdapterConfig, ConfigError
from .codex_runner import CodexRunner, RequestValidationError

logger = logging.getLogger(__name__)


class CodexA2AExecutor(AgentExecutor):
    def __init__(self, runner: CodexRunner, *, artifact_mode: str) -> None:
        self._runner = runner
        self._artifact_mode = artifact_mode

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        if context.current_task:
            task = context.current_task
        elif context.message:
            task = new_task_from_user_message(context.message)
            context.current_task = task
            await event_queue.enqueue_event(task)
        else:
            raise ValueError("A2A request did not include a user message")

        updater = TaskUpdater(
            event_queue=event_queue,
            task_id=task.id,
            context_id=task.context_id,
        )
        await updater.start_work()
        user_input = context.get_user_input()

        try:
            result = await self._runner.run_text(user_input)
        except (ConfigError, RequestValidationError) as exc:
            await updater.failed(
                message=updater.new_agent_message(
                    parts=[new_text_part(f"Invalid Codex task: {exc}")],
                ),
            )
            return
        except Exception as exc:
            logger.exception("Codex adapter failed")
            await updater.failed(
                message=updater.new_agent_message(
                    parts=[new_text_part(f"Codex adapter failed: {exc}")],
                ),
            )
            return

        artifact_text = result.as_artifact_text(debug=self._artifact_mode == "debug")
        await updater.add_artifact(
            parts=[new_text_part(artifact_text)],
            name="codex_cli_result",
        )
        if result.exit_code == 0 and not result.timed_out:
            await updater.complete()
        else:
            await updater.failed(
                message=updater.new_agent_message(
                    parts=[new_text_part(f"Codex CLI failed with exit code {result.exit_code}")],
                ),
            )

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(
            event_queue=event_queue,
            task_id=context.task_id,
            context_id=context.context_id,
        )
        await updater.cancel()


def build_agent_card(config: AdapterConfig) -> AgentCard:
    return AgentCard(
        name="Codex CLI A2A Adapter",
        description="Runs bounded Codex CLI tasks via codex exec inside allowlisted workspaces.",
        supported_interfaces=[
            AgentInterface(
                protocol_binding=TransportProtocol.JSONRPC.value,
                protocol_version=PROTOCOL_VERSION_CURRENT,
                url=config.public_url,
            ),
        ],
        version="0.1.0",
        capabilities=AgentCapabilities(streaming=True, push_notifications=False),
        default_input_modes=["text/plain", "application/json"],
        default_output_modes=["text/plain"],
        skills=[
            AgentSkill(
                id="codex_exec",
                name="Run Codex CLI",
                description="Delegate a task to Codex CLI using codex exec --json.",
                tags=["codex", "cli", "coding", "automation"],
            ),
        ],
    )


def build_app(config: AdapterConfig | None = None):
    resolved_config = config or AdapterConfig.from_env()
    runner = CodexRunner(resolved_config)
    agent_card = build_agent_card(resolved_config)
    request_handler = DefaultRequestHandler(
        agent_executor=CodexA2AExecutor(runner, artifact_mode=resolved_config.artifact_mode),
        task_store=InMemoryTaskStore(),
        agent_card=agent_card,
    )
    routes = [
        *create_agent_card_routes(agent_card),
        *create_jsonrpc_routes(request_handler, rpc_url="/"),
    ]
    return Starlette(routes=routes)


app = build_app()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    config = AdapterConfig.from_env()
    uvicorn.run(build_app(config), host=config.host, port=config.port)


if __name__ == "__main__":
    main()
