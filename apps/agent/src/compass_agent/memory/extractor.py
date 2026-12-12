"""Extract at most one durable preference and one verified, dated finding per Run."""

import asyncio
import json
import logging
import re
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError

from compass_agent.context_runtime.source_access import require_run_sources
from compass_agent.llm.policy import LogicalPolicy
from compass_agent.memory.client import MemoryServiceClient
from compass_agent.memory.grounding import grounded_trace, paired_excerpt, query_samples
from compass_agent.memory.ops import emit, judge_write, observe
from compass_agent.schemas import ChatMessage, GenerateInput

logger = logging.getLogger(__name__)
FALLBACK = {"user_preference", "entity_alias"}
PROMPT = "support/memory/extract-run.md"
BOLD = re.compile(r"\*\*(?=\S)([^\n]+?)(?<=\S)\*\*")


class Candidate(BaseModel):
    memory_type: str
    content: str = Field(min_length=1, max_length=500)
    entity_tags: list[str] = Field(default_factory=list, max_length=8)
    evidence_refs: list[str] = Field(default_factory=list, max_length=12)
    evidence_snippet: str = Field(min_length=1, max_length=300)
    confidence: float = Field(ge=0, le=1)


def allowed_types(mode, delivery, *, saved, queries):
    if mode != "answer" or delivery not in {
        "data_analysis",
        "business_report",
        "dashboard",
        "existing",
    }:
        return set()
    allowed = set() if saved else FALLBACK.copy()
    if delivery == "business_report":
        allowed.discard("entity_alias")
    if queries and delivery in {"data_analysis", "business_report"}:
        allowed.add("decision_trace")
    return allowed


def candidates(raw, allowed, question, answer, settings, samples=()):
    parsed = []
    for value in raw if isinstance(raw, list) else []:
        try:
            item = Candidate.model_validate(value)
        except ValidationError:
            continue
        if (
            item.memory_type not in allowed
            or item.confidence < settings.compass_memory_extract_min_confidence
        ):
            continue
        trace = item.memory_type == "decision_trace"
        quote = item.evidence_snippet.strip()
        if quote not in (answer if trace else question):
            # The Chat displays emphasized words without the source Markdown delimiters.
            if not trace or quote not in BOLD.sub(r"\1", answer):
                continue
        if trace:
            if not re.search(r"20\d\d[-年./](?:0?[1-9]|1[012])", item.content):
                continue
            if not grounded_trace(item, samples):
                verified = paired_excerpt(item, samples)
                if not verified:
                    continue
                tags = [tag for tag in item.entity_tags if tag.split(":")[-1] in verified]
                item = item.model_copy(update={"content": verified, "entity_tags": tags})
        if not item.evidence_snippet.strip():
            continue
        parsed.append(item)
    buckets = {}
    for item in sorted(parsed, key=lambda entry: entry.confidence, reverse=True):
        buckets.setdefault(item.memory_type == "decision_trace", item)
    return list(buckets.values())[: settings.compass_memory_extract_max_items]


async def extract(runtime, models, journal, trusted, answer):
    settings = runtime.settings
    client = MemoryServiceClient.from_settings(settings, trusted, journal.store.engine)
    if client is None:
        return
    route = journal.memory_route
    allowed = allowed_types(
        route[0], route[1], saved=journal.memory_saved, queries=journal.memory_has_query
    )
    if not (await client.settings())["auto_extract_enabled"]:
        return
    await runtime.access.check(trusted)
    await asyncio.to_thread(
        require_run_sources, journal.store, journal.run_id, trusted, epoch=journal.epoch
    )
    await observe(client, models, settings, trusted, journal, answer)
    if not allowed or getattr(journal, "observe_only", False):
        return
    prompt = await asyncio.to_thread(journal.prompt, PROMPT)
    samples = query_samples(journal)
    material = {
        "allowed_types": sorted(allowed),
        "reference_time": journal.accepted_at.isoformat(),
        "question": journal.user_question[:8000],
        "verified_answer": answer[:16000],
        "query_samples": samples,
    }
    request = GenerateInput(
        messages=[
            ChatMessage(role="system", content=prompt),
            ChatMessage(role="user", content=json.dumps(material, ensure_ascii=False)),
        ],
        max_tokens=1400,
        output_format="json",
    )
    provider, _ = await asyncio.to_thread(
        models.repository.routing_provider,
        "flash",
        settings.compass_routing_flash_provider_id,
    )
    prepared = await models.prepare(
        uuid4(),
        provider,
        request,
        trusted,
        deadline=asyncio.get_running_loop().time() + 45,
    )
    response = await models.run(prepared, request, logical_policy=LogicalPolicy(max_attempts=1))
    if response.status != "completed":
        raise ValueError("extraction_incomplete")
    result = json.loads(response.text)
    raw = result.get("items", []) if isinstance(result, dict) else result
    if isinstance(raw, list):
        trusted_candidates = []
        for entry in raw:
            if isinstance(entry, dict) and (
                entry.get("source_type") in ("external_doc", "web_search", "untrusted_tool")
                or any(
                    str(ref).split(":")[0] in ("external_doc", "web_search", "untrusted_tool")
                    for ref in (entry.get("evidence_refs") or [])
                )
            ):
                await emit(
                    client,
                    journal.run_id,
                    "extract",
                    "write_gate",
                    "rejected",
                    reason_code="poison_blocked",
                )
            else:
                trusted_candidates.append(entry)
        raw = trusted_candidates
    ready = candidates(
        raw,
        allowed,
        journal.user_question,
        answer,
        settings,
        samples,
    )
    await runtime.access.check(trusted)
    await asyncio.to_thread(
        require_run_sources, journal.store, journal.run_id, trusted, epoch=journal.epoch
    )
    await emit(
        client, journal.run_id, "extract", "extract_candidates", "ok" if ready else "skipped"
    )
    for item in ready:
        extra, allowed = await judge_write(client, models, settings, trusted, journal.run_id, item)
        if not allowed:
            continue
        await client.write_candidate(
            item.model_dump(exclude={"evidence_refs"})
            | extra
            | {
                "scope_level": "user",
                "source_run_id": str(journal.run_id),
                "source_type": "implicit_goal" if journal.memory_goal_complete else "implicit_run",
                "reference_time": journal.accepted_at.isoformat(),
            }
        )
    logger.info("memory_extraction_completed run_id=%s candidates=%s", journal.run_id, len(ready))
