"""Per-Run database registration and authorized query-result inputs."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import cast
from uuid import uuid5

from compass_agent.data_connections.transport import AuthorizedDatabaseBinding
from compass_agent.schemas import (
    RUN_STREAM_LIMITS,
    RunToolError,
    ToolCall,
    ToolCallFunction,
    ToolEmptyPayload,
    ToolFailedPayload,
    ToolFinished,
    ToolStarted,
    ToolStartedPayload,
    ToolSucceededPayload,
)
from compass_agent.semantic.evidence import result as evidence_result
from compass_agent.tools.builtin.database_query import (
    _FUNCTIONS,
    DATABASE_ACTION,
    SPEC,
    DatabaseResult,
    ListConnections,
    ReadSql,
    definition,
    fingerprint,
    query_database,
)
from compass_agent.tools.builtin.database_query.slim import (
    is_metadata,
    normalize_input,
    query_relations,
    route_binding,
)
from compass_agent.tools.catalog_contracts import CatalogContext
from compass_agent.tools.contracts import (
    AuthorizedInput,
    ExecutionReceipt,
    InProcessBinding,
    PhaseCanceled,
    RegisteredTool,
    ToolPolicy,
    ToolRejected,
    json_bytes,
)
from compass_agent.tools.contracts import (
    preview as bounded_preview,
)
from compass_agent.tools.errors import ActionableToolError
from compass_agent.tools.registry import bounded_payload, parse_arguments


async def finish_bookkeeping(operation, *, timeout_s: float = 8):
    """Drain local source-recording transactions after the physical query has settled."""
    task = asyncio.create_task(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        done, _ = await asyncio.wait({task}, timeout=timeout_s)
        if done:
            task.exception()
        else:
            task.add_done_callback(
                lambda finished: None if finished.cancelled() else finished.exception()
            )
        raise PhaseCanceled(cleanup_confirmed=bool(done)) from None


def registration(
    bindings: tuple[AuthorizedDatabaseBinding, ...],
    *,
    emit=lambda event: None,
    query=None,
    current: Callable[[], Awaitable[tuple[AuthorizedDatabaseBinding, ...]]] | None = None,
) -> RegisteredTool:
    indices: dict[object, int] = {}

    def start_event(args, context):
        index = indices.get(context.step_id, 0) + 1
        indices[context.step_id] = index
        key = {"stepId": str(context.step_id), "toolCallId": context.call_id, "toolIndex": index}
        raw = json_bytes(args)
        emit(
            ToolStarted(
                type="tool.started",
                payload=ToolStartedPayload(
                    **key,
                    toolKind="database_query",
                    params=None,
                    inputPreview=raw.decode()
                    if len(raw) <= RUN_STREAM_LIMITS["toolInputBytes"]
                    else None,
                ),
            )
        )
        return key

    def branch_context(context, index):
        call_id = f"{context.call_id}:{index}"
        # Keep already recorded checkpoint keys while accepting full-length model IDs.
        if len(call_id) > 200:
            call_id = str(uuid5(context.step_id, call_id))
        return replace(context, call_id=call_id)

    def finish_event(key, preview, row_count=0, error=None):
        if len(preview.encode()) > RUN_STREAM_LIMITS["toolResultBytes"]:
            preview = bounded_preview(preview)
        if error is not None:
            payload = ToolFailedPayload(
                **key, status="error", errorCode=error, resultPreview=preview
            )
        elif row_count:
            payload = ToolSucceededPayload(
                **key, status="ok", rowCount=row_count, resultPreview=preview
            )
        else:
            payload = ToolEmptyPayload(**key, status="empty", rowCount=0, resultPreview=preview)
        emit(ToolFinished(type="tool.finished", payload=payload))

    def authorize(args, context):
        DATABASE_ACTION.validate_python(args)
        if any(
            (binding.tenant_id, binding.workspace_id) != context.owner[:2] for binding in bindings
        ):
            raise ToolRejected("tool_scope_denied")

    async def execute(args, context, *, connection_branch: bool = False):
        from compass_agent.execution_context import current_execution

        journal = current_execution.get()
        action = DATABASE_ACTION.validate_python(args)
        if isinstance(action, ListConnections):
            visible = tuple(
                b
                for b in bindings
                if context.connection_ids is None
                or str(b.connection_id or b.workspace_id) in context.connection_ids
            )
            if getattr(journal, "search_snapshot", None):
                from compass_agent.context_runtime.source_access import record_sources

                authorized = await current() if current else ()
                visible = tuple(b for b in visible if b in authorized)
                await finish_bookkeeping(
                    asyncio.to_thread(
                        record_sources,
                        journal,
                        [
                            {
                                "kind": "metadata",
                                "connection": str(b.connection_id or b.workspace_id),
                                "tenant": str(b.tenant_id),
                                "workspace": str(b.workspace_id),
                                "revision": b.revision,
                                "role": b.role,
                                "columns": {},
                            }
                            for b in visible
                        ],
                    )
                )
            return ExecutionReceipt(
                context.call_id,
                "ok",
                "confirmed",
                {
                    "connections": [
                        {
                            "id": str(item.connection_id or item.workspace_id),
                            "name": item.name,
                            "engine": "postgresql",
                        }
                        for item in visible
                    ]
                },
            )
        allowed_bindings = tuple(
            b
            for b in bindings
            if context.connection_ids is None
            or str(b.connection_id or b.workspace_id) in context.connection_ids
        )
        if current is not None:
            authorized = await current()
            allowed_bindings = tuple(b for b in allowed_bindings if b in authorized)
        available = {
            str(item.connection_id or item.workspace_id): item for item in allowed_bindings
        }
        binding = (
            available.get(action.connection_id)
            if action.connection_id
            else (
                available.get(str(context.owner[1]))
                or (allowed_bindings[0] if len(allowed_bindings) == 1 else None)
            )
        )
        if isinstance(action, ReadSql) and not action.connection_id:
            relations = query_relations(action.sql)
            if is_metadata(relations) and len(allowed_bindings) > 1:
                # One public model call, with a private authorization and checkpoint per connection.
                key = start_event(args, context)
                receipts = await asyncio.gather(
                    *(
                        execute(
                            {**args, "connectionId": str(b.connection_id or b.workspace_id)},
                            branch_context(context, i),
                            connection_branch=True,
                        )
                        for i, b in enumerate(allowed_bindings)
                    )
                )
                success = all(receipt.status == "ok" for receipt in receipts)
                combined = {
                    "connections": [
                        {"name": b.name, "result": receipt.payload}
                        for b, receipt in zip(allowed_bindings, receipts, strict=True)
                    ]
                }
                rows = sum(
                    receipt.context_result["returnedCount"]
                    if receipt.context_result
                    else len(cast(dict, receipt.payload).get("rows", []))
                    for receipt in receipts
                )
                finish_event(
                    key,
                    json_bytes(combined).decode(),
                    rows,
                    None if success else "database_query_failed",
                )
                return ExecutionReceipt(
                    context.call_id,
                    "ok" if success else "error",
                    "confirmed",
                    combined,
                    source_deps=tuple(
                        ref for receipt in receipts for ref in receipt.source_deps or ()
                    ),
                )
            binding = await route_binding(allowed_bindings, action.sql, context.control)
        if binding is None:
            return ExecutionReceipt(
                context.call_id,
                "error",
                "confirmed",
                {
                    "status": "error",
                    "code": "connection_required" if bindings else "database_unavailable",
                },
            )

        async def revalidate():
            return current is None or binding in await current()

        t_start = asyncio.get_running_loop().time()
        if not await revalidate():
            raise ToolRejected("database_source_stale")
        t_reval = asyncio.get_running_loop().time()
        call = ToolCall(
            id=context.call_id,
            function=ToolCallFunction(
                name="database_query",
                arguments=json_bytes(args).decode(),
            ),
        )
        key = None if connection_branch else start_event(args, context)
        result = await context.control.perform(
            lambda: (
                query(call, binding, context.control)
                if query
                else (
                    query_database(call, binding, context.control, yield_boundary=False)
                    if connection_branch
                    else query_database(call, binding, context.control)
                )
            ),
            timeout_s=12,
        )
        t_sql = asyncio.get_running_loop().time()
        if not isinstance(result, DatabaseResult):
            failure = (
                result.payload()
                if isinstance(result, ActionableToolError)
                else {"status": "error", "code": result}
            )
            if result == "invalid_parameters":
                failure.update(
                    repair=(
                        "请通过 information_schema.tables / information_schema.columns "
                        "核对授权表和字段后修正单条 SELECT；"
                        "函数调用支持 supportedFunctions 中的名字，"
                        "也可直接选择原始列。"
                    ),
                    supportedFunctions=sorted(_FUNCTIONS),
                )
            if key:
                finish_event(
                    key,
                    json_bytes(failure).decode(),
                    error=cast(
                        RunToolError,
                        "database_query_failed"
                        if isinstance(result, ActionableToolError)
                        else result,
                    ),
                )
            return ExecutionReceipt(context.call_id, "error", "confirmed", failure)
        payload = json.loads(result.observation())
        from compass_agent.context_runtime.source_access import record_source

        witness = result.source_ref or {"kind": "transient"}
        if journal and (
            (getattr(journal, "context_binding", None) or {}).get("registry")
            or getattr(journal, "search_snapshot", None)
        ):
            from compass_agent.semantic.service import remember_open

            retained = await finish_bookkeeping(
                asyncio.to_thread(remember_open, journal, context, args, result, binding)
            )
            if retained:
                ref, witness = retained
                payload.update(
                    {"calculation_mode": "open_sql", "resultId": ref, "semantic_result_ref": ref}
                )
        if journal and getattr(journal, "context_binding", None):
            await finish_bookkeeping(asyncio.to_thread(record_source, journal, witness))
        t_done = asyncio.get_running_loop().time()
        total_ms = int((t_done - t_start) * 1000)
        if total_ms >= 2000:
            import logging

            logging.getLogger(__name__).info(
                "database_query.slow total_ms=%d reval_ms=%d sql_ms=%d bookkeep_ms=%d",
                total_ms,
                int((t_reval - t_start) * 1000),
                int((t_sql - t_reval) * 1000),
                int((t_done - t_sql) * 1000),
            )
        payload["sourceQueryId"] = payload["resultId"]
        context.sources[payload["resultId"]] = AuthorizedInput(
            context.run_id,
            context.owner,
            payload,
            revalidate,
            binding=(
                {
                    "query": {
                        "kind": "sql_query",
                        "sql": action.sql,
                        "connection_id": str(binding.connection_id or binding.workspace_id),
                        "revision": binding.revision,
                        "role": binding.role,
                    },
                    "witness": witness,
                    "search_snapshot": getattr(journal, "search_snapshot", None),
                }
                if isinstance(action, ReadSql)
                else None
            ),
            original=result.context_result,
        )
        from compass_agent.skills.script_sources import enabled, retain

        if enabled(journal) and isinstance(action, ReadSql):
            await finish_bookkeeping(
                asyncio.to_thread(
                    retain, journal, payload["resultId"], context.sources[payload["resultId"]]
                )
            )
        manifest = result.context_result
        if manifest is not None and journal and journal.context_results:
            payload = journal.context_results.files.receipt(manifest, metadata=payload)
        if key:
            finish_event(
                key,
                json_bytes(payload).decode()
                if manifest
                else result.observation(include_result_id=False),
                manifest["returnedCount"] if manifest else len(result.rows),
            )
        return ExecutionReceipt(
            context.call_id,
            "ok",
            "confirmed",
            payload,
            context_result=manifest,
            source_deps=(witness,),
        )

    return RegisteredTool(
        "database_query",
        SPEC.current_definition(CatalogContext(frozenset())),
        ToolPolicy(),
        InProcessBinding(execute),
        parse_arguments,
        authorize,
        bounded_payload,
        parallel_safe=True,
        evidence_adapter=evidence_result,
        fingerprint=fingerprint,
        normalize_input=normalize_input,
        legacy_definition=definition(),
        governance=SPEC.governance,
    )
