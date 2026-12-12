"""Memory audit projection and optional JEV judgements."""

import asyncio
import logging
from uuid import uuid4

from pydantic import BaseModel

from compass_agent.llm.policy import LogicalPolicy
from compass_agent.memory.client import MemoryServiceClient, MemoryServiceError
from compass_agent.schemas import DecisionInput, DecisionQuestion

logger = logging.getLogger(__name__)


class Accepted(BaseModel):
    accepted: int


async def emit(client, run, stage, event_type, outcome="ok", **fields):
    if client is None or not isinstance(client, MemoryServiceClient):
        return
    event = {
        "stage": stage,
        "event_type": event_type,
        "run_id": str(run),
        "outcome": outcome,
    } | fields
    try:
        await client._request("POST", "ops/audit/events", Accepted, {"events": [event]})
    except MemoryServiceError:
        logger.info("memory_audit_unavailable stage=%s", stage)


def project(settings, context, run, stage, event_type, outcome="ok", **fields):
    if not getattr(settings, "memory_api_url", None):
        return
    client = MemoryServiceClient.from_settings(settings, context)
    if client:
        asyncio.run(emit(client, run, stage, event_type, outcome, **fields))


def choice(instructions, names):
    return DecisionQuestion(
        type="choice", instructions=instructions, criteria={n: n for n in names}
    )


async def judge(models, settings, trusted, state, questions):
    provider = getattr(settings, "compass_routing_jev_provider_id", None)
    if not provider or not getattr(settings, "compass_memory_jev_enabled", True):
        return {}
    try:
        seconds = settings.compass_memory_jev_timeout_ms / 1000
        async with asyncio.timeout(seconds):
            request = DecisionInput(state=state, questions=questions)
            prepared = await models.prepare(
                uuid4(),
                provider,
                request,
                trusted,
                deadline=asyncio.get_running_loop().time() + seconds,
            )
            result = await models.run(
                prepared, request, logical_policy=LogicalPolicy(max_attempts=1)
            )
            return result.answers or {} if result.status == "completed" else {}
    except Exception:
        logger.info("memory_jev_rule_fallback")
        return {}


def confident(answer, threshold):
    if not answer or not answer.probabilities:
        return False
    values = sorted(answer.probabilities.values(), reverse=True)
    return (
        len(values) >= 2
        and answer.probabilities.get(answer.choice, 0) >= threshold
        and values[0] - values[1] >= 0.12
    )


async def judge_write(client, models, settings, trusted, run, item):
    if not getattr(settings, "compass_routing_jev_provider_id", None) or not getattr(
        settings, "compass_memory_jev_enabled", True
    ):
        return {}, True
    try:
        peers = (
            await client.hybrid_search(
                query=item.content[:200],
                memory_types=[item.memory_type],
                as_of=None,
                embedding=None,
                limit=3,
            )
        )["items"]
    except MemoryServiceError:
        await emit(client, run, "extract", "relation", "degraded", reason_code="rule_fallback")
        return {}, True
    answers = await judge(
        models,
        settings,
        trusted,
        {"candidate": item.content, "peers": peers},
        {
            "safety": choice(
                "判断候选来源及指令安全性", ["trusted_fact", "prompt_injection", "ungrounded_claim"]
            ),
            "relation": choice(
                "判断候选与首条已有记录的关系；其余记录用于对照",
                ["duplicate", "supersede", "contradiction", "unrelated"],
            ),
            "strict_equivalent": DecisionQuestion(
                type="noul", instructions="两者范围、条件、数值与含义完全一致"
            ),
        },
    )
    safety = answers.get("safety")
    enforce_safety = (
        getattr(settings, "compass_memory_poison_block_enabled", True)
        or getattr(settings, "compass_observability_environment", None) != "test"
    )
    if enforce_safety and safety and confident(safety, 0.70) and safety.choice != "trusted_fact":
        await emit(client, run, "extract", "write_gate", "rejected", reason_code="poison_blocked")
        return {}, False
    rel = answers.get("relation")
    if not peers or not rel or not rel.probabilities or not rel.choice or not confident(rel, 0.72):
        await emit(client, run, "extract", "relation", "degraded", reason_code="rule_fallback")
        return {}, True
    peer = peers[0]
    if rel.choice == "contradiction":
        await emit(
            client,
            run,
            "extract",
            "relation",
            memory_id=peer["id"],
            reason_code="contradiction",
            proposal_content=item.content,
            confidence=rel.probabilities[rel.choice],
        )
    if peer["source_type"].startswith("implicit") and peer["scope_level"] == "user":
        if rel.choice == "supersede" and confident(rel, 0.78):
            return {"replaces_id": peer["id"]}, True
    eq = answers.get("strict_equivalent")
    if rel.choice == "duplicate" and eq and (eq.noul or 0) >= 0.85:
        await emit(client, run, "extract", "equivalent", memory_id=peer["id"])
    return {}, True


async def observe(client, models, settings, trusted, source, answer):
    ids = getattr(source, "injected_ids", [])
    if not ids or not getattr(settings, "compass_routing_jev_provider_id", None):
        return
    material = []
    for identifier in ids[:8]:
        try:
            current = await client.recall(identifier)
            material.append({"id": identifier, "content": current["content"]})
        except MemoryServiceError:
            continue
    if not material:
        return
    result = await judge(
        models,
        settings,
        trusted,
        {
            "injected_memories": material,
            "final_answer": answer[:1200],
            "next_user_turn": getattr(source, "next_question", "")[:300],
        },
        {
            "adherence": choice(
                "回答对注入记忆的落实程度",
                ["followed", "partially_followed", "ignored", "not_applicable"],
            ),
            "constraint_dropped": DecisionQuestion(
                type="noul", instructions="回答是否遗漏了记忆的适用边界"
            ),
            "implicit_correction": DecisionQuestion(
                type="noul", instructions="后续追问是否在纠正记忆"
            ),
        },
    )
    adherence = result.get("adherence")
    if not adherence:
        await emit(
            client, source.run_id, "apply", "adherence", "degraded", reason_code="rule_fallback"
        )
        return
    # A group judgement cannot attribute failure to every participating record.
    targets = [material[0]["id"]] if len(material) == 1 else [None]
    for identifier in targets:
        correction = result.get("implicit_correction")
        dropped = result.get("constraint_dropped")
        missed = adherence.choice == "ignored" and confident(adherence, 0.78)
        await emit(
            client,
            source.run_id,
            "apply",
            "adherence",
            "rejected" if missed else "ok",
            memory_id=identifier,
            hit_ids=[r["id"] for r in material],
            reason_code="implicit_correction"
            if getattr(source, "next_question", "") and correction and (correction.noul or 0) >= 0.8
            else "adherence_ignored"
            if missed
            else "constraint_dropped"
            if dropped and (dropped.noul or 0) >= 0.8
            else "judged",
        )
