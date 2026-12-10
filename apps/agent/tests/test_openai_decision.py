"""OpenAI Decisions API integration through real configuration, Runtime and controlled HTTP."""

import asyncio
import json
from dataclasses import replace
from uuid import uuid4

import httpx
import pytest
from compass_agent.llm.catalog import catalog_page
from compass_agent.llm.policy import CallPolicy, OutputLimits
from compass_agent.models.errors import ModelError
from compass_agent.models.service import create_runtime
from compass_agent.schemas import DecisionInput, DecisionQuestion, ProviderPatch

from .provider_fixture import FixtureStream
from .test_models import CHAT, MANAGE, TEST, create, generate, invoke
from .test_models import system as system


def decision():
    return DecisionInput(
        state={"ticket": "请退款", "amount": 200},
        questions={
            "route": DecisionQuestion(
                type="choice",
                instructions={"question": "交给哪个团队？", "teams": ["售后", "销售"]},
                criteria={"aftercare": {"scope": ["退款"]}, "sales": None},
            ),
            "urgent": DecisionQuestion(type="noul", instructions=["是否紧急？"]),
            "severity": DecisionQuestion(type="score", criteria=["低", "高"]),
        },
    )


def wire_response():
    return {
        "model": "gpt-6-luna",
        "answers": [
            {
                "type": "choice",
                "name": "route",
                "choice": "aftercare",
                "confidence": 0.8,
                "probabilities": [
                    {"value": "aftercare", "probability": 0.9},
                    {"value": "sales", "probability": 0.1},
                ],
            },
            {"type": "predicate", "name": "urgent", "probability": 0.75},
            {
                "type": "score",
                "name": "severity",
                "score": 0.6,
                "confidence": 0.5,
                "probabilities": [
                    {"value": 0, "label": "低", "probability": 0.4},
                    {"value": 1, "label": "高", "probability": 0.6},
                ],
            },
        ],
        "usage": {
            "input_tokens": 123,
            "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
            "output_tokens": 0,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 123,
        },
    }


def configure(
    repo, catalog_id="openai-decisions/gpt-6-luna", model="gpt-6-luna", base="/v1", **options
):
    return create(
        repo,
        catalog_id=catalog_id,
        api_model=model,
        alias="OpenAI Decision " + uuid4().hex,
        base_url="https://decision.example.com" + base,
        chat_visible=False,
        **options,
    )


def upstream(repo, service, response):
    requests = []

    async def handler(request):
        requests.append(request)
        return response

    service.runtime = create_runtime(repo.secrets, lambda: httpx.MockTransport(handler))
    return requests


@pytest.mark.parametrize(
    "catalog_id",
    [
        "openai-decisions/gpt-6-luna",
        "openai/gpt-6-luna",
    ],
)
def test_openai_decisions_protocol_auth_usage_and_edit_binding(system, catalog_id):
    repo, _, service = system
    body, saved = configure(repo, catalog_id=catalog_id, base="/v1/")
    raw = wire_response()
    requests = upstream(
        repo, service, httpx.Response(200, json=raw, headers={"x-request-id": "req_openai_123"})
    )
    request = decision()
    result = asyncio.run(invoke(service, saved.provider_id, request))
    assert result.status == "completed", result
    assert len(requests) == 1
    assert requests[0].url.path == "/v1/decisions"
    assert requests[0].headers["authorization"] == "Bearer unit-key-never-return"
    sent = json.loads(requests[0].content)
    assert sent["model"] == body.api_model
    assert sent["input"] == [
        {"role": "user", "content": [{"type": "input_json", "data": request.state}]}
    ]
    assert sent["questions"] == [
        {
            "type": "choice",
            "name": "route",
            "instructions": json.dumps(request.questions["route"].instructions, ensure_ascii=False),
            "choices": [
                {
                    "value": "aftercare",
                    "description": json.dumps({"scope": ["退款"]}, ensure_ascii=False),
                },
                {"value": "sales"},
            ],
        },
        {
            "type": "predicate",
            "name": "urgent",
            "instructions": json.dumps(["是否紧急？"], ensure_ascii=False),
        },
        {
            "type": "score",
            "name": "severity",
            "instructions": "",
            "levels": [{"label": "低"}, {"label": "高"}],
        },
    ]
    assert result.raw_response == raw
    assert result.answers["route"].choice == "aftercare"
    assert result.answers["urgent"].noul == 0.75
    assert result.answers["severity"].score == 0.6
    assert result.answers["severity"].legend == {"0": "低", "1": "高"}
    assert result.response_model == "gpt-6-luna"
    assert result.upstream_request_id == "req_openai_123"
    assert result.usage.input_tokens == 123 and result.usage.output_tokens == 0
    assert saved.provider_id not in [item.id for item in repo.available().items]
    with pytest.raises(ModelError, match="chat_model_not_supported"):
        repo.begin(uuid4(), saved.provider_id, generate(), CHAT)
    repo.save(
        ProviderPatch(operation_id=uuid4(), expected_version=1, api_model="gpt-6-luna-2026"),
        MANAGE,
        saved.provider_id,
    )
    assert repo.get(saved.provider_id).binding_version == 2
    result = asyncio.run(invoke(service, saved.provider_id, request))
    assert result.status == "completed"
    assert json.loads(requests[-1].content)["model"] == "gpt-6-luna-2026"


def test_openai_decisions_string_input_and_noul_criteria(system):
    repo, _, service = system
    _, saved = configure(repo)
    raw = {
        "model": "gpt-6-luna",
        "answers": [{"type": "predicate", "name": "damaged", "probability": 0.96}],
        "usage": {"input_tokens": 42, "output_tokens": 0},
    }
    requests = upstream(repo, service, httpx.Response(200, json=raw))
    req = DecisionInput(
        state="The package arrived with a broken screen.",
        questions={
            "damaged": DecisionQuestion(
                type="noul",
                instructions="Does the customer report damage?",
                criteria={"true": "Mentions physical damage", "false": "No physical damage"},
            )
        },
    )
    result = asyncio.run(invoke(service, saved.provider_id, req))
    assert result.status == "completed", result
    sent = json.loads(requests[0].content)
    assert sent["input"] == "The package arrived with a broken screen."
    assert "Mentions physical damage" in sent["questions"][0]["instructions"]
    assert result.answers["damaged"].noul == 0.96


def test_catalog_exposes_openai_gpt_6_luna_preset():
    item = next(
        x
        for x in catalog_page("gpt-6-luna", None, 1, 100).items
        if x.id == "openai-decisions/gpt-6-luna"
    )
    assert item.vendor == "openai"
    assert item.api_model == "gpt-6-luna"
    assert item.kind == "decision"
    assert item.adapter_supported
    assert not item.chat_supported
    assert item.source == "openai_decisions"
    assert item.base_url == "https://api.openai.com/v1"


@pytest.mark.parametrize(
    "options,error",
    [
        ({"api_key": ""}, "validation_failed"),
        ({"base_url": ""}, "endpoint_not_allowed"),
        ({"base_url": "https://decision.example.com/v1/decisions"}, "endpoint_not_allowed"),
        ({"base_url": "https://unapproved.example.com/v1"}, "endpoint_not_allowed"),
        ({"connection_params": {"api_version": "ignored"}}, "validation_failed"),
        ({"chat_visible": True}, "chat_model_not_supported"),
    ],
)
def test_openai_decision_configuration_validation(system, options, error):
    repo, _, _ = system
    with pytest.raises(ModelError, match=error):
        create(
            repo,
            catalog_id="openai-decisions/gpt-6-luna",
            api_model="gpt-6-luna",
            alias="Invalid OpenAI Decision",
            base_url=options.get("base_url", "https://decision.example.com/v1"),
            **({"chat_visible": False} | {k: v for k, v in options.items() if k != "base_url"}),
        )


def test_openai_decision_rejects_single_choice_and_too_many_score_levels(system):
    repo, _, service = system
    _, saved = configure(repo)
    requests = upstream(repo, service, httpx.Response(200, json=wire_response()))
    single_choice = DecisionInput(
        state="hello",
        questions={"only": DecisionQuestion(type="choice", criteria={"a": "only one"})},
    )
    res1 = asyncio.run(invoke(service, saved.provider_id, single_choice))
    assert res1.status == "failed" and res1.error_code == "validation_failed"
    too_many_levels = DecisionInput(
        state="hello",
        questions={"s": DecisionQuestion(type="score", criteria=[f"l{i}" for i in range(11)])},
    )
    res2 = asyncio.run(invoke(service, saved.provider_id, too_many_levels))
    assert res2.status == "failed" and res2.error_code == "validation_failed"
    assert not requests


@pytest.mark.parametrize(
    "status,error",
    [
        (401, "model_authentication_failed"),
        (403, "model_authentication_failed"),
        (429, "model_rate_limited"),
        (400, "provider_protocol_error"),
        (503, "model_unavailable_upstream"),
    ],
)
def test_openai_decision_upstream_errors(system, status, error):
    repo, _, service = system
    _, saved = configure(repo)
    requests = upstream(repo, service, httpx.Response(status, text="private upstream error"))
    result = asyncio.run(invoke(service, saved.provider_id, decision()))
    assert result.status == "failed" and result.error_code == error
    assert len(requests) == 1
    assert "private upstream error" not in result.model_dump_json()


@pytest.mark.parametrize(
    "variant", ["json", "refusal", "missing", "type", "probabilities", "usage"]
)
def test_openai_decision_malformed_answers_fail_as_protocol_errors(system, variant):
    repo, _, service = system
    _, saved = configure(repo)
    value = wire_response()
    if variant == "refusal":
        value["answers"][1] = {"type": "refusal", "name": "urgent"}
    elif variant == "missing":
        value["answers"].pop()
    elif variant == "type":
        value["answers"][0]["type"] = "score"
    elif variant == "probabilities":
        value["answers"][0]["probabilities"][1]["probability"] = 0.9
    elif variant == "usage":
        value["usage"] = [123]
    response = httpx.Response(
        200, content=b"{invalid" if variant == "json" else json.dumps(value).encode()
    )
    requests = upstream(repo, service, response)
    result = asyncio.run(invoke(service, saved.provider_id, decision()))
    assert result.status == "failed" and result.error_code == "provider_protocol_error", result
    assert len(requests) == 1


@pytest.mark.parametrize("action", ["timeout", "cancel", "oversize"])
def test_openai_decision_deadline_cancellation_and_oversize(system, action):
    repo, _, service = system
    _, saved = configure(repo)
    source = FixtureStream(
        [json.dumps(wire_response()).encode()], delay=0 if action == "oversize" else 1
    )
    requests = upstream(repo, service, httpx.Response(200, stream=source))

    async def scenario():
        request = decision()
        prepared = await service.prepare(uuid4(), saved.provider_id, request, TEST)
        loop = asyncio.get_running_loop()
        started = loop.time()
        prepared = replace(
            prepared,
            policy=CallPolicy(
                started,
                started + (0.05 if action == "timeout" else 2),
                limits=OutputLimits(visible_output_bytes=16)
                if action == "oversize"
                else OutputLimits(),
            ),
        )
        task = asyncio.create_task(service.run(prepared, request))
        if action == "cancel":
            async with asyncio.timeout(1):
                while not requests:
                    await asyncio.sleep(0.001)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            return repo.call(prepared.context.call_id, TEST)
        return await task

    result = asyncio.run(scenario())
    assert len(requests) == 1 and source.closed
    if action == "cancel":
        assert result.status == "canceled"
    else:
        assert result.status == "failed"
        assert result.error_code == (
            "model_timeout" if action == "timeout" else "response_too_large"
        )
