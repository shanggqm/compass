"""Bind registered tools to per-Run policy, progress and model observations."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

from compass_agent.harness.autonomy import AutonomyBudget, AutonomyLimits, AutonomyStopped
from compass_agent.harness.contracts import ToolResult
from compass_agent.runtime.subagent import SubAgent
from compass_agent.runtime.workflow_tools import WorkflowTools
from compass_agent.schemas import (
    TOOL_CATALOG_LIMIT,
    ExecutionEnvironment,
    ExecutionOrigin,
    ExecutionSkill,
    RunArtifact,
    RunExtensionPayload,
    RunWaiting,
    StreamExtension,
    ToolDefinition,
    WorkflowAssetView,
)
from compass_agent.tools.batch import dispatch_batch
from compass_agent.tools.builtin.create_workflow import NAME as CREATE_WORKFLOW
from compass_agent.tools.builtin.sub_agent import NAME as SUB_AGENT
from compass_agent.tools.builtin.todo_write import execute as execute_todo
from compass_agent.tools.builtin.todo_write.plan import ExecutionPlan, TodoDefinition
from compass_agent.tools.catalog import registrations
from compass_agent.tools.catalog_contracts import CatalogContext
from compass_agent.tools.contracts import (
    McpBinding,
    PhaseCanceled,
    PreparedToolCall,
    ResourceUnconfirmed,
    SandboxBinding,
    ToolExecutionContext,
    ToolExecutionEvent,
    ToolRejected,
    json_bytes,
)
from compass_agent.tools.loader import RunTools
from compass_agent.tools.registry import has_catalog_room
from compass_agent.workflows.assets import DYNAMIC_CONTRACT
from compass_agent.workflows.catalog import PREFIX, is_asset_tool, registration

if TYPE_CHECKING:
    from compass_agent.runtime.turn import RuntimeTurn


class RunToolBindings:
    def __init__(
        self,
        executor: RuntimeTurn,
        state,
        route,
        trusted,
        control,
        controlled,
        emit,
        loader,
        discovered,
        supported=True,
        *,
        entries=(),
        workflow=False,
        catalog=None,
    ):
        self.entries = tuple(entries)
        self.assets_by_tool: dict[str, WorkflowAssetView] = {}
        self.workflow = workflow
        self.catalog = catalog
        self.subagent = SubAgent(self)
        self.workflow_tools = (
            WorkflowTools(self, executor.workflow_assets, executor.workflow_drafts)
            if workflow
            else None
        )
        self.executor, self.state, self.route = executor, state, route
        self.trusted, self.control, self.controlled, self.emit = trusted, control, controlled, emit
        self.loader, self.discovered, self.supported = loader, discovered, supported
        self.runtime: RunTools | None = None
        self.budget = controlled.budget if controlled else AutonomyBudget((), AutonomyLimits())
        from compass_agent.context_runtime.search_control import SearchDispatch, SearchProgress
        from compass_agent.execution_context import current_execution

        journal = current_execution.get()
        pin = (getattr(journal, "context_binding", None) or {}).get("search")
        self.search = SearchProgress(pin) if pin else None
        self.search_dispatch = (
            SearchDispatch(journal, pin, self.budget, self.restore_plan) if pin else None
        )
        if self.search and journal:
            journal.search_progress = self.search
            if controlled:
                controlled.search_progress = self.search
        self.artifacts: list[RunArtifact] = []
        self.todo_plan = controlled.plan if controlled else ExecutionPlan[TodoDefinition]()

    async def with_workflows(self, declarations, snapshot):
        from compass_agent.execution_context import current_execution
        from compass_agent.schemas import TOOL_REGISTRY_POOL_LIMIT

        journal = current_execution.get()
        modern = (getattr(journal, "context_binding", None) or {}).get("answerProtocol", 1) >= 3
        capacity = TOOL_REGISTRY_POOL_LIMIT if modern else TOOL_CATALOG_LIMIT
        assert self.workflow_tools is not None
        if snapshot is None:
            if len(declarations) >= capacity:
                return
            assert self.workflow_tools.assets is not None
            assets = await asyncio.to_thread(
                self.workflow_tools.assets.active_tools,
                self.trusted,
                limit=capacity - len(declarations),
            )
            candidates = [(asset, None) for asset in assets]
        else:
            candidates = []
            for name, (stored, metadata) in snapshot.items():
                if not is_asset_tool(name):
                    continue
                definition = ToolDefinition.model_validate(stored)
                function = definition.function
                label = metadata["workflowName"]
                asset = WorkflowAssetView(
                    assetId=UUID(hex=name.removeprefix(PREFIX)),
                    name=label,
                    status="active",
                    definitionVersion=1,
                    entryContract=DYNAMIC_CONTRACT,
                    metadataRevision=1,
                    parameters=function.parameters,
                )
                candidates.append((asset, definition))
        for asset, definition in candidates:
            entry = registration(asset, self.workflow_tools.reuse, declaration=definition)
            if entry.definition is None or (
                not modern and not has_catalog_room([*declarations, entry.definition])
            ):
                continue
            self.entries += (entry,)
            declarations.append(entry.definition)
            self.assets_by_tool[entry.name] = asset

    def freeze(self):
        if self.runtime is not None:
            return
        context = self.catalog or CatalogContext(
            self.executor.definition.builtin_tools,
            sandbox=self.loader.sandbox is not None,
            workflow=self.workflow,
        )
        entries = [
            *self.entries,
            *registrations(replace(context, workflow=self.workflow), self._handler),
        ]
        from compass_agent.execution_context import current_execution

        journal = current_execution.get()
        snapshot = journal.catalog_declarations() if journal else None
        if snapshot is not None:
            entries = [
                replace(
                    e,
                    definition=ToolDefinition.model_validate(snapshot[e.name][0]),
                    normalize_input=None,
                )
                if e.name in snapshot
                and (journal.context_binding or {}).get("answerProtocol", 1) < 3
                and e.legacy_definition is not None
                else e
                for e in entries
                if e.name in snapshot
            ]
        self.runtime = self.loader.assemble(
            entries if self.supported else (), self.discovered if self.supported else None
        )

        assert self.runtime is not None
        from compass_agent.execution_context import current_execution

        if journal := current_execution.get():
            journal.tool_entries = self.runtime.registry.entries
            journal.entry_plan_active = bool(self.todo_plan.items)
            journal.freeze_catalog(
                self.runtime.registry,
                asset_names={name: asset.name for name, asset in self.assets_by_tool.items()},
            )
        self.emit(
            StreamExtension(
                type="stream.extension",
                payload=RunExtensionPayload(
                    name="compass.tool.catalog",
                    version=1,
                    required=False,
                    data={
                        "catalogId": self.runtime.registry.catalog_id,
                        "loadedMcpTools": len(self.discovered.entries) if self.discovered else 0,
                        "skippedMcpConnections": self.discovered.summary.skipped
                        if self.discovered
                        else 0,
                    },
                ),
            )
        )

    def definitions(self):
        self.freeze()
        assert self.runtime is not None
        return self.runtime.registry.definitions()

    def restore_plan(self, prepared, context, receipt):
        from compass_agent.models.errors import ModelError
        from compass_agent.tools.builtin.todo_write.plan import TODO_ACTION

        parent = next(step for step in self.state.steps if step.id == context.step_id)
        if "todos" in prepared.args:
            from compass_agent.tools.builtin.todo_write.slim import apply_slim

            apply_slim(self.todo_plan, prepared.args, parent.index)
        else:
            self.todo_plan.apply(TODO_ACTION.validate_python(prepared.args), parent.index)
        if {"status": "ok", **self.todo_plan.snapshot()} != receipt.payload:
            raise ModelError("execution_replay_mismatch", 409)

    def _handler(self, name):
        if self.workflow_tools:
            if name == SUB_AGENT:
                return self.workflow_tools.subagent
            if name == CREATE_WORKFLOW:
                return self.workflow_tools.create

        async def invoke(args, context):
            if name != "todo_write":
                from compass_agent.tools.contracts import ToolRejected

                raise ToolRejected("unknown_tool")
            parent = next(step for step in self.state.steps if step.id == context.step_id)
            receipt = await execute_todo(self.todo_plan, args, context, parent.index)
            from compass_agent.runtime.session import RuntimeSession

            progress = self.controlled or RuntimeSession((), AutonomyLimits())
            progress.plan = self.todo_plan
            payload = receipt.payload if isinstance(receipt.payload, dict) else {}
            self.emit(
                progress.action_event(
                    str(parent.id),
                    next(
                        i
                        for i, call in enumerate(parent.tool_calls, 1)
                        if call.id == context.call_id
                    ),
                    args.get("op", "replace"),
                    payload.get("code", "ok"),
                    args.get("todoId"),
                )
            )
            return receipt

        return invoke

    def publish_execution(self, value: ToolExecutionEvent):
        assert self.runtime is not None
        record = {
            "runId": str(value.run_id),
            "stepId": str(value.step_id),
            "toolCallId": value.tool_call_id,
            "toolName": value.tool_name,
            "catalogId": self.runtime.registry.catalog_id,
            "environment": value.environment,
            "effect": value.effect,
            "approval": value.approval,
            "status": value.status,
            "cleanup": value.cleanup,
            "elapsedMs": value.elapsed_ms,
            "reasonCode": value.reason_code,
            "environmentId": value.environment_id,
        }
        if value.operation is not None:
            record["operation"] = value.operation
        logging.getLogger(__name__).info(
            "tool.execution.finished", extra={"tool_execution": record}
        )
        self.emit(
            StreamExtension(
                type="stream.extension",
                payload=RunExtensionPayload(
                    name="compass.tool.execution", version=1, required=False, data=record
                ),
            )
        )

    async def dispatch(self, step, definitions):
        self.freeze()
        assert self.runtime is not None
        runtime = self.runtime
        trace = self.state.trace
        visible = frozenset(tool.function.name for tool in definitions)
        from compass_agent.execution_context import current_execution

        journal = current_execution.get()
        if getattr(journal, "context_binding", None):
            from compass_agent.context_runtime.source_access import require_run_sources

            grants = await journal.capabilities() if journal.capabilities else {}
            if not grants.get("analysis") or not grants.get("model"):
                raise ToolRejected("permission_denied")
            if journal.context_binding.get("answerProtocol", 1) >= 3 and not grants.get(
                "semantic_maintainer"
            ):
                visible = frozenset(
                    n
                    for n in visible
                    if not runtime.registry.entries[n].governance.requires_semantic_maintainer
                )
            if not grants.get("plugins"):
                visible = frozenset(n for n in visible if not n.startswith(("mcp_", "workflow_")))
            await asyncio.to_thread(
                require_run_sources,
                journal.store,
                journal.run_id,
                self.trusted,
                epoch=journal.epoch,
                journal=journal,
            )
        if self.controlled and step.index >= self.controlled.budget.limits.steps:
            raise AutonomyStopped("max_steps")

        def started(prepared: PreparedToolCall):
            if not trace or not (identifier := trace.calls.get((str(step.id), prepared.call_id))):
                return
            binding = prepared.tool.binding
            fields: dict[str, object] = {}
            if prepared.tool.name == "goal" and isinstance(prepared.args, dict):
                fields["title"] = {
                    "propose": "确认长任务目标",
                    "record": "记录目标进度",
                    "complete": "核对目标完成条件",
                    "block": "记录目标阻碍",
                }.get(prepared.args.get("op", ""), "更新目标")
            if (
                not self.search
                and not prepared.tool.completion
                and prepared.tool.public_projection == "normal"
            ):
                fields["detail"] = trace.tool_detail(
                    identifier, input_json=json_bytes(prepared.args).decode()
                )
            if isinstance(binding, McpBinding):
                from compass_agent.tools.tool_search_engine import extract_tool_display_meta

                _, server_name, _, _ = extract_tool_display_meta(prepared.tool)
                fields["origin"] = ExecutionOrigin(
                    kind="mcp",
                    toolName=binding.remote_name,
                    serverId=str(binding.connection_id),
                    serverName=server_name,
                )
                fields["title"] = binding.remote_name[:160]
            elif prepared.tool.name == "tool_search" and isinstance(prepared.args, dict):
                raw_q = str(prepared.args.get("query", "")).strip()[:48]
                mode_label = "精确选择" if raw_q.lower().startswith("select:") else "关键词检索"
                fields["title"] = (
                    f"检索按需工具（{mode_label}：{raw_q}）" if raw_q else "检索按需工具"
                )
            elif prepared.tool.name == "load_skill" and isinstance(prepared.args, dict):
                raw_skill = str(prepared.args.get("skill_id", "")).strip()[:80] or "builtin:skill"
                raw_path = str(prepared.args.get("path") or "").strip()[:80]
                fields["kind"] = "skill"
                fields["skill"] = ExecutionSkill(name=raw_skill, version="1", stage="load")
                fields["title"] = (
                    f"读取技能参考：{raw_path.rsplit('/', 1)[-1]}"
                    if raw_path
                    else f"加载技能：{raw_skill}"
                )
            elif isinstance(binding, SandboxBinding):
                fields["executor"] = ExecutionEnvironment(kind="sandbox", runtime="Python")
            if self.workflow_tools and (
                prepared.tool.name in {SUB_AGENT, CREATE_WORKFLOW}
                or prepared.tool.name in self.assets_by_tool
            ):
                self.workflow_tools.start(prepared, identifier, **fields)
            else:
                trace.begin_call(str(step.id), prepared.call_id, **fields)

        def event(value: ToolExecutionEvent):
            if value.status in {"ok", "empty"} and (
                value.environment == "mcp" or value.tool_name in self.assets_by_tool
            ):
                from compass_agent.context_runtime.source_access import record_source
                from compass_agent.execution_context import current_execution

                journal = current_execution.get()
                if getattr(journal, "context_binding", None):
                    record_source(journal, {"kind": "transient"})
            self.publish_execution(value)
            if trace and (identifier := trace.calls.get((str(step.id), value.tool_call_id))):
                entry = runtime.registry.entries.get(value.tool_name)
                binding = entry.binding if entry else None
                fields = {}
                if isinstance(binding, McpBinding):
                    from compass_agent.tools.tool_search_engine import extract_tool_display_meta

                    remote_short, server_name, _, _ = (
                        extract_tool_display_meta(entry)
                        if entry
                        else (binding.remote_name, "MCP", "", "")
                    )
                    fields["origin"] = ExecutionOrigin(
                        kind="mcp",
                        toolName=remote_short,
                        serverId=str(binding.connection_id),
                        serverName=server_name,
                    )
                    fields["title"] = remote_short[:160]
                if value.mcp_app and value.status == "ok":
                    fields["mcpApp"] = value.mcp_app
                if value.environment == "sandbox":
                    fields["executor"] = ExecutionEnvironment(
                        kind="sandbox", runtime="Python", environmentId=value.environment_id
                    )
                    fields["title"] = "执行 Python 分析"
                output = value.output_json
                summary_text = "执行环境清理未确认" if value.cleanup == "unconfirmed" else None
                if value.tool_name == "tool_search" and output:
                    import json

                    try:
                        parsed_out = json.loads(output)
                        matches = parsed_out.get("matches", [])
                        ms = parsed_out.get("elapsedMs", value.elapsed_ms)
                        kind_lbl = (
                            "精确选择" if parsed_out.get("matchKind") == "exact_select" else "BM25"
                        )
                        if matches:
                            labels = [
                                f"{m.get('serverName', 'MCP')}/{m.get('remoteName', '')}"
                                for m in matches[:3]
                                if isinstance(m, dict)
                            ]
                            more = f" 等 {len(matches)} 个" if len(matches) > 3 else ""
                            summary_text = f"{kind_lbl} 命中 {'、'.join(labels)}{more}（{ms} ms）"
                        else:
                            summary_text = f"{kind_lbl} 未命中延迟工具（{ms} ms）"
                        # Desensitize public detail output: omit internal mcp_<hex>_<hash>
                        safe_out = {
                            "status": parsed_out.get("status"),
                            "query": parsed_out.get("query"),
                            "matchKind": parsed_out.get("matchKind"),
                            "elapsedMs": ms,
                            "matches": [
                                {
                                    "serverName": m.get("serverName"),
                                    "remoteName": m.get("remoteName"),
                                    "summary": m.get("summary"),
                                    "status": m.get("status"),
                                }
                                for m in matches
                                if isinstance(m, dict)
                            ],
                        }
                        output = json_bytes(safe_out).decode()
                    except Exception:
                        pass
                elif value.tool_name == "load_skill" and output:
                    import json

                    try:
                        parsed_out = json.loads(output)
                        st = str(parsed_out.get("status") or "")
                        sub_path = str(parsed_out.get("path") or "").strip()
                        lvl = "L3" if sub_path else "L2"
                        sid = str(
                            parsed_out.get("skillId")
                            or parsed_out.get("skill_id")
                            or "builtin:skill"
                        )[:120]
                        stitle = str(parsed_out.get("title") or sid)[:120]
                        gen = str(parsed_out.get("generation") or 1)[:40]
                        already = st in {"already_active", "already_loaded_in_run"}
                        unlocked = parsed_out.get("unlockedTools") or []
                        fields["kind"] = "skill"
                        fields["skill"] = ExecutionSkill(name=sid, version=gen, stage="load")
                        if lvl == "L3":
                            fields["title"] = f"读取技能参考：{sub_path.rsplit('/', 1)[-1]}"
                            summary_text = (
                                f"复用已加载参考 {sub_path}"
                                if already
                                else f"读取子参考 {sub_path}"
                            )
                        else:
                            fields["title"] = f"加载技能：{stitle}"
                            summary_text = (
                                "复用本轮已加载技能手册"
                                if already
                                else f"加载 SOP 主指令并启用 {len(unlocked)} 个推荐工具"
                            )
                        safe_skill_out = {
                            "status": st,
                            "level": lvl,
                            "skillId": sid,
                            "title": stitle,
                            "generation": gen,
                            "path": sub_path or None,
                            "alreadyLoaded": already,
                            "unlockedTools": unlocked,
                        }
                        output = json_bytes(safe_skill_out).decode()
                    except Exception:
                        pass
                if output is None and value.reason_code:
                    output = json_bytes(
                        {"status": value.status, "code": value.reason_code}
                    ).decode()
                if value.tool_name == "memory_save" and value.status == "ok" and output:
                    import json

                    saved = json.loads(output)
                    if (
                        isinstance(saved, dict)
                        and saved.get("saved")
                        and saved.get("operation") in {"ADD", "UPDATE", "SUPERSEDE", "NOOP"}
                    ):
                        fields["memoryWrite"] = {
                            k: saved.get(k)
                            for k in (
                                "memory_id",
                                "operation",
                                "version",
                                "superseded_id",
                                "summary",
                                "valid_to",
                            )
                        }
                if not self.search and not (
                    entry and (entry.completion or entry.public_projection == "status_only")
                ):
                    fields["detail"] = trace.tool_detail(identifier, output_json=output)
                status = {
                    "ok": "completed",
                    "empty": "empty",
                    "waiting": "waiting",
                    "unknown": "incomplete",
                    "canceled": "canceled",
                }.get(value.status, "failed")
                trace.finish(
                    identifier,
                    status=status,
                    summary=summary_text,
                    **fields,
                )

        async def sandbox_access(run_ids):
            from compass_agent.context_runtime.source_access import record_sources, sandbox_sources
            from compass_agent.models.errors import ModelError
            from compass_agent.tools.contracts import ToolRejected

            try:
                refs = await asyncio.to_thread(
                    sandbox_sources, journal.store, self.trusted, run_ids, epoch=journal.epoch
                )
            except ModelError as error:
                raise ToolRejected(error.code) from error
            await asyncio.to_thread(record_sources, journal, refs)

        context = ToolExecutionContext(
            self.trusted,
            self.control.id,
            step.id,
            self.control,
            self.budget,
            visible,
            sources=runtime.sources,
            sandbox_access=sandbox_access,
            emit=event,
            on_start=started,
            search_dispatch=self.search_dispatch.invoke if self.search_dispatch else None,
            observation=getattr(self.executor.models, "root_observation", None),
        )
        policy = runtime.policy
        # Tools that declare ordered state changes run serially.
        if any(
            not runtime.registry.entries[name].parallel_safe
            for name in visible
            if name in {call.function.name for call in step.tool_calls}
        ):
            policy = replace(policy, mode="serial")
        results = await self.control.perform(
            lambda: dispatch_batch(runtime.dispatcher, step.tool_calls, context, policy)
        )
        observations = {}
        if (getattr(journal, "context_binding", None) or {}).get("answerProtocol") in {2, 3}:
            from compass_agent.context_runtime.evidence import after_tool_batch

            admitted = await asyncio.to_thread(
                after_tool_batch, journal, step, results, runtime.registry, self.trusted
            )
            observations = {item["callId"]: item for item in admitted}
        if journal:
            for call, result in zip(step.tool_calls, results, strict=True):
                if result.status != "ok" or not isinstance(result.payload, dict):
                    continue
                if call.function.name == "memory_save" and result.payload.get("saved"):
                    journal.memory_saved = True
                if (
                    call.function.name == "goal"
                    and result.payload.get("goal", {}).get("status") == "completed"
                ):
                    journal.memory_goal_complete = True
                if call.function.name in {"database_query", "query_metric"}:
                    record = result.payload
                    if (
                        record.get("kind") != "metadata"
                        and (record.get("rows") or record.get("returnedRows"))
                        and observations.get(call.id, {}).get("evidence")
                    ):
                        journal.memory_has_query = True
        self.last_results = results
        if self.search and all(
            r.cleanup != "unconfirmed" and r.status not in {"waiting", "canceled", "timeout"}
            for r in results
        ):
            from compass_agent.context_runtime.search_verification import verify_batch

            observations = await asyncio.to_thread(
                verify_batch, journal, step, results, self.trusted
            )
            self.search.record(step, results, observations, self.budget)
        waiting = None
        for result in results:
            payload = (
                result.payload
                if result.payload is not None
                else {"status": result.status, "code": result.reason_code}
            )
            self.artifacts.extend(
                RunArtifact(
                    id=ref.id,
                    name=ref.name,
                    mediaType=ref.media_type,  # type: ignore[arg-type]
                    byteSize=ref.byte_size,
                    stepId=str(ref.step_id),
                    toolCallId=ref.tool_call_id,
                    sha256=ref.sha256,
                    title=ref.title,
                    artifactRole=ref.artifact_role,
                    skillId=ref.skill_id,
                    skillTitle=ref.skill_title,
                )
                for ref in result.artifacts
            )
            if result.artifacts or result.artifact_status != "none":
                payload = {
                    "result": payload,
                    "artifactStatus": result.artifact_status,
                    "artifacts": [
                        {
                            "id": ref.id,
                            "name": ref.name,
                            "mediaType": ref.media_type,
                            "byteSize": ref.byte_size,
                        }
                        for ref in result.artifacts
                    ],
                }
            observation = json_bytes(payload).decode()
            if result.call_id in observations and (
                observations[result.call_id]["evidence"]
                or observations[result.call_id].get("feedback")
            ):
                from compass_agent.context_runtime.evidence import model_observation

                observation = json_bytes(
                    model_observation(payload, observations[result.call_id])
                ).decode()
            self.state.record_tool_result(
                step,
                ToolResult(
                    result.call_id,
                    "ok" if result.status in {"ok", "empty"} else "error",
                    observation,
                ),
            )
            if result.cleanup == "unconfirmed":
                raise ResourceUnconfirmed()
            if result.status in {"canceled", "timeout"}:
                if result.status == "timeout":
                    raise AutonomyStopped("execution_timeout")
                raise PhaseCanceled(cleanup_confirmed=True)
            if result.proposal is not None:
                waiting = RunWaiting(
                    status="waiting",
                    runId=str(self.control.id),
                    waitId=str(uuid5(self.control.id, str(step.id) + result.call_id)),
                    nodeKey="tool_approval",
                    continuation="execute_tool",
                    proposal=result.proposal,
                )
        if journal and getattr(journal, "context_results", None) and waiting is None:
            from compass_agent.context_runtime.history import record_batch
            from compass_agent.execution_context import execution_path

            restored = await record_batch(
                journal, step, self.state.messages[-len(results) - 1 :], execution_path.get()
            )
            if restored is not None:
                self.state.messages[-len(results) - 1 :] = restored
        return waiting
