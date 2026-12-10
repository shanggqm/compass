"""Registered tools, scoped HTTP requests and recoverable dependency failures."""

import asyncio
import json
from dataclasses import replace
from time import monotonic
from uuid import uuid4

import httpx
import pytest
from compass_agent.memory.client import MemoryServiceClient, MemoryServiceError
from compass_agent.routing.intent import bind_tool_requirements
from compass_agent.tools.assembler import AssemblyInput, assemble_step
from compass_agent.tools.batch import dispatch_batch
from compass_agent.tools.catalog import definitions, registrations
from compass_agent.tools.catalog_contracts import CatalogContext
from compass_agent.tools.contracts import ToolBatchPolicy
from compass_agent.tools.registry import ToolRegistry

from .test_agent_run import CHAT
from .test_tool_dispatcher import call, context, dispatcher


def client(transport):
    assert CHAT.scope.kind == "tenant"
    return MemoryServiceClient(
        "http://memory:8103",
        "test-token",
        CHAT.scope,
        CHAT.actor_user_id,
        transport=httpx.MockTransport(transport),
    )


def catalog(bound):
    return CatalogContext(frozenset({"memory"}), memory=bound)


def tools(bound):
    return registrations(catalog(bound), lambda _: None)


def test_memory_tools_share_discovery_registration_and_identity_gates():
    configured = client(lambda _: httpx.Response(200))
    registry = ToolRegistry(tools(configured))
    assert not definitions(catalog(None))
    assert definitions(catalog(configured)) == registry.definitions()
    entries = registry.entries
    light = AssemblyInput("platform", "business_qa", "SC-01", "query")

    def names(spec):
        return {tool.function.name for tool in assemble_step(entries, spec).definitions}

    assert names(light) == {"memory_save", "memory_forget"}
    analysis = replace(light, task="data_analysis", scene_id="SC-03")
    assert names(analysis) == set(entries)
    assert names(replace(analysis, caller_role="scheduler")) == {"memory_search", "memory_get"}
    assert names(replace(analysis, caller_role="subagent")) == {"memory_search", "memory_get"}
    from types import SimpleNamespace

    journal = SimpleNamespace(context_binding={"toolRequirements": 1})
    bind_tool_requirements(journal, registry.definitions())
    assert set(journal.routing_tools) == set(entries)
    for definition in registry.definitions():
        parameters = json.dumps(definition.function.parameters)
        assert all(k not in parameters for k in ('"$defs"', '"title"', '"null"', '"tenant_id"'))


@pytest.mark.anyio
async def test_save_and_forget_pass_only_trusted_scope_and_precise_id():
    calls = []

    def respond(request):
        calls.append(request)
        assert CHAT.scope.kind == "tenant"
        assert request.headers["X-Compass-Internal-Token"] == "test-token"
        assert request.headers["X-Compass-Tenant-Id"] == str(CHAT.scope.tenant_id)
        assert request.headers["X-Compass-Workspace-Id"] == str(CHAT.scope.workspace_id)
        assert request.headers["X-Compass-User-Id"] == str(CHAT.actor_user_id)
        if request.method == "DELETE":
            return httpx.Response(
                200, json={"deleted_count": 1, "deleted_ids": [request.url.path.split("/")[-1]]}
            )
        args = json.loads(request.content)
        assert "valid_days" not in args
        assert args["source_run_id"] == str(ctx.run_id)
        return httpx.Response(
            200,
            json={
                "saved": True,
                "memory_id": args["item_id"],
                "valid_to": "2027-02-03",
                "default_ttl_applied": True,
            },
        )

    d = dispatcher(*tools(client(respond)))
    ctx = context("memory_save", "memory_forget")
    args = {"content": "仓库搬迁", "memory_type": "business_exception", "scope_level": "user"}
    save_call = call("memory_save", args=json.dumps(args))
    (receipt,) = await dispatch_batch(d, (save_call,), ctx, ToolBatchPolicy())
    assert receipt.status == "ok"
    assert isinstance(receipt.payload, dict) and receipt.payload["default_ttl_applied"]
    saved_id = receipt.payload["memory_id"]
    (repeated,) = await dispatch_batch(d, (save_call,), ctx, ToolBatchPolicy())
    assert repeated.payload == receipt.payload
    (removed,) = await dispatch_batch(
        d,
        (call("memory_forget", args=json.dumps({"memory_id": saved_id})),),
        ctx,
        ToolBatchPolicy(),
    )
    assert removed.payload == {"deleted_count": 1, "deleted_ids": [saved_id], "restored_id": None}
    assert calls[-1].url.path == f"/internal/v1/memory/items/{saved_id}"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "stage,count,expected",
    [
        ("exact", 1, "ok"),
        ("exact", 2, "rejected"),
        ("keywords", 1, "ok"),
        ("recent", 1, "ok"),
        ("none", 0, "ok"),
    ],
)
async def test_query_forget_uses_only_one_exact_match(stage, count, expected):
    paths = []
    items = [
        {
            "id": str(uuid4()),
            "content": "仓库搬迁",
            "scope_level": "user",
            "memory_type": "business_exception",
            "valid_from": "2026-01-01",
            "valid_to": "2026-03-01",
            "entity_tags": [],
        }
        for _ in range(count)
    ]

    def respond(request):
        paths.append(request.method)
        if request.method == "POST":
            assert json.loads(request.content) == {
                "query": "搬迁",
                "limit": 2,
                "created_by_me": True,
            }
            return httpx.Response(200, json={"items": items, "match_stage": stage})
        assert request.url.path.endswith(items[0]["id"])
        return httpx.Response(200, json={"deleted_count": 1, "deleted_ids": [items[0]["id"]]})

    d = dispatcher(*tools(client(respond)))
    (result,) = await dispatch_batch(
        d,
        (call("memory_forget", args='{"query":"搬迁"}'),),
        context("memory_forget"),
        ToolBatchPolicy(),
    )
    assert result.status == expected
    assert ("DELETE" in paths) == (stage == "exact" and count == 1)
    assert isinstance(result.payload, dict)
    if count == 2:
        assert result.payload["category"] == "clarify_with_user"
    elif stage != "exact":
        assert result.payload == {"deleted_count": 0, "deleted_ids": []}


@pytest.mark.anyio
async def test_bound_client_rejects_other_user_before_transport():
    def unexpected_call(_):
        pytest.fail("owner check must precede HTTP")

    d = dispatcher(*tools(client(unexpected_call)))
    actor = CHAT.model_copy(update={"actor_user_id": uuid4()})
    (result,) = await dispatch_batch(
        d,
        (call("memory_search", args='{"query":"搬迁"}'),),
        context("memory_search", trusted=actor),
        ToolBatchPolicy(),
    )
    assert result.status == "rejected" and result.reason_code == "memory_scope_denied"


@pytest.mark.anyio
async def test_wall_clock_timeout_and_failed_write_receipt():
    async def slow(_):
        await asyncio.sleep(2.5)
        return httpx.Response(200, json={"user_preferences": [], "active_business_context": []})

    started = monotonic()
    with pytest.raises(MemoryServiceError):
        await client(slow).preload()
    assert monotonic() - started < 2.1

    def offline(_):
        raise httpx.ConnectError("offline")

    d = dispatcher(*tools(client(offline)))
    (result,) = await dispatch_batch(
        d,
        (call("memory_forget", args=json.dumps({"memory_id": str(uuid4())})),),
        context("memory_forget"),
        ToolBatchPolicy(),
    )
    assert result.status == "error" and result.reason_code == "memory_unavailable"
    assert isinstance(result.payload, dict) and result.payload["retryable"]


@pytest.mark.anyio
async def test_legacy_workspace_argument_writes_personal_memory():
    from compass_agent.tools.builtin.memory_save import save

    sent = []

    def respond(request):
        body = json.loads(request.content)
        sent.append(body)
        return httpx.Response(
            200,
            json={
                "saved": True,
                "memory_id": body["item_id"],
                "valid_to": "",
                "default_ttl_applied": False,
            },
        )

    ctx = context("memory_save")
    result = await save(
        client(respond),
        {"content": "先给行动清单", "memory_type": "user_preference", "scope_level": "workspace"},
        ctx,
    )
    assert result["scope_level"] == sent[0]["scope_level"] == "user"
    assert sent[0]["source_type"] == "explicit"


@pytest.mark.anyio
@pytest.mark.parametrize("variant", ["workflow", "subagent", "scheduler"])
async def test_only_chat_owner_can_start_memory_write(variant):
    from types import SimpleNamespace

    from compass_agent.execution_context import current_execution, execution_path
    from compass_agent.tools.errors import ActionableToolRejected

    bound = client(lambda _: pytest.fail("unauthorized write must not reach HTTP"))
    registered = next(tool for tool in tools(bound) if tool.name == "memory_save")
    ctx = context("memory_save")
    if variant == "workflow":
        ctx = replace(ctx, caller="workflow")
    path = execution_path.set("root/child" if variant == "subagent" else "root")
    journal = current_execution.set(SimpleNamespace(scheduled=variant == "scheduler"))
    try:
        with pytest.raises(ActionableToolRejected):
            registered.authorize({"scope_level": "workspace"}, ctx)
    finally:
        current_execution.reset(journal)
        execution_path.reset(path)


def test_only_the_session_owner_can_approve_a_memory_share():
    from types import SimpleNamespace

    from compass_agent.models.errors import ModelError
    from compass_agent.runtime.hitl import HumanDecisions
    from compass_agent.runtime.private_state import PrivateState
    from cryptography.fernet import Fernet

    run_id = uuid4()
    private = PrivateState(Fernet.generate_key().decode())
    hitl = HumanDecisions(SimpleNamespace(private=private))
    wait = SimpleNamespace(
        run_id=run_id,
        kind="approval",
        private_proposal=private.seal(run_id, "proposal", {"kind": "memory_share"}),
    )
    session = SimpleNamespace(owner_user_id=CHAT.actor_user_id, deleted_at=None)
    assert hitl.assert_confirmation_scope(session, wait, CHAT) == "memory_share"
    with pytest.raises(ModelError) as denied:
        hitl.assert_confirmation_scope(
            session, wait, CHAT.model_copy(update={"actor_user_id": uuid4()})
        )
    assert denied.value.status == 404
