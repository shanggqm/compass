"""Reauthorize memory observations before projecting them into a new model frame."""

import asyncio
import json
from hashlib import sha256
from time import monotonic
from xml.etree import ElementTree as ET

from compass_agent.memory.client import MEMORY_TIMEOUT_SECONDS, MemoryServiceError
from compass_agent.memory.recall import revalidate_result
from compass_agent.tools.contracts import json_bytes
from compass_agent.tools.errors import ActionableToolRejected

_PROJECTED = "历史已闭合工具观察："
_MEMORY_READS = {"memory_search", "memory_get"}


def observation_content(content):
    if content.startswith('<untrusted_context source="') and content.endswith(
        "\n</untrusted_context>"
    ):
        return content.partition("\n")[2].removesuffix("\n</untrusted_context>")
    return content


class MemoryObservationRefresh:
    """One frame shares an authorization deadline and one read per (item, historical time)."""

    def __init__(self, client, *, timeout=MEMORY_TIMEOUT_SECONDS):
        self.client = client
        self.deadline = monotonic() + timeout
        self.slots = asyncio.Semaphore(8)
        self.reads = {}
        self.producers = {}
        self.outcomes: set[bytes] = set()
        self.retained: set[bytes] = set()

    def fingerprint(self):
        return sha256(b"".join(sorted(self.outcomes))).hexdigest()

    def register_producer(self, signature, name):
        if self.producers.setdefault(signature, name) != name:
            self.producers[signature] = None

    def has_retained_recall(self, message):
        parsed = _observation(message)
        if parsed is None:
            return False
        call_id, _, payload = parsed
        if not isinstance(payload, dict) or not isinstance(payload.get("memory_xml"), str):
            return False
        signature = _signature(call_id, payload)
        return signature in self.retained and self.producers.get(signature) in _MEMORY_READS

    async def _fetch(self, identifier, as_of):
        if self.client is None or monotonic() >= self.deadline:
            raise MemoryServiceError()
        try:
            async with asyncio.timeout(self.deadline - monotonic()), self.slots:
                return await self.client.recall(identifier, as_of)
        except TimeoutError:
            raise MemoryServiceError() from None

    async def recall(self, identifier, as_of=None):
        key = (identifier, as_of)
        if key not in self.reads:
            self.reads[key] = asyncio.create_task(self._fetch(identifier, as_of))
        return await self.reads[key]


def _observation(message):
    content = observation_content(message.content or "")
    projection = None
    if message.role == "assistant" and content.startswith(_PROJECTED):
        try:
            projection = json.loads(content[len(_PROJECTED) :])
        except ValueError:
            return None
        if (
            not isinstance(projection, dict)
            or projection.get("role") != "tool"
            or not isinstance(projection.get("content"), str)
            or not isinstance(projection.get("tool_call_id"), str)
        ):
            return None
        call_id = projection.get("tool_call_id")
        content = observation_content(projection.get("content") or "")
    elif message.role == "tool":
        call_id = message.tool_call_id
    else:
        return None
    try:
        value = json.loads(content)
    except ValueError:
        value = None
    payload = value.get("result", value) if isinstance(value, dict) else None
    return call_id, projection, payload


def _signature(call_id, payload):
    encoded = json.dumps(
        [call_id, payload], sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    return sha256(encoded).digest()


def _memory_shape(payload):
    return isinstance(payload, dict) and (
        "memory_xml" in payload or ("items" in payload and "match_stage" in payload)
    )


async def refresh_observations(messages, refresh: MemoryObservationRefresh):
    # tool_call_id may repeat in another turn. Only a paired, structured assistant
    # declaration establishes an origin. Text projections can reuse that exact payload
    # after the optimizer validated the unprojected historical batch.
    pending = {}
    observations = []
    for message in messages:
        if message.role == "assistant" and message.tool_calls:
            pending = {call.id: call.function.name for call in message.tool_calls}
        elif message.role in {"user", "system", "assistant"}:
            pending.clear()
        parsed = _observation(message)
        if parsed is None:
            observations.append(None)
            continue
        call_id, projection, payload = parsed
        producer = pending.pop(call_id, None) if projection is None else None
        memory_shape = _memory_shape(payload)
        if memory_shape:
            signature = _signature(call_id, payload)
            if producer:
                refresh.register_producer(signature, producer)
            else:
                producer = refresh.producers.get(signature)
        if producer not in _MEMORY_READS and (producer or not memory_shape):
            observations.append(None)
        else:
            observations.append((producer, projection, payload))

    async def refresh_one(message, observed):
        if observed is None:
            return message, None
        producer, projection, payload = observed
        # Error receipts carry no private records and retain their actionable detail.
        if (
            isinstance(payload, dict)
            and not _memory_shape(payload)
            and ("error" in payload or "code" in payload or "reason_code" in payload)
        ):
            return message, None
        hit = None
        try:
            if not producer or not _memory_shape(payload):
                raise ValueError
            refreshed = await revalidate_result(refresh, payload)
            xml = refreshed["memory_xml"]
            if any((record.text or "").strip() for record in ET.fromstring(xml).iter("record")):
                hit = xml
        except MemoryServiceError:
            refreshed = {"status": "unavailable", "code": "memory_revalidation_unavailable"}
        except (ValueError, KeyError, TypeError, ET.ParseError, ActionableToolRejected):
            refreshed = {"status": "unavailable", "code": "memory_observation_unverified"}
        signature = _signature(
            message.tool_call_id or (projection or {}).get("tool_call_id"), refreshed
        )
        refresh.outcomes.add(signature)
        if hit:
            refresh.register_producer(signature, producer)
            refresh.retained.add(signature)
        if refreshed == payload:
            return message, hit
        # Verification annotations may quote the old content. Rebuild the projection.
        content = json_bytes(refreshed).decode()
        if projection is not None:
            content = _PROJECTED + json_bytes({**projection, "content": content}).decode()
        return message.model_copy(update={"content": content}), hit

    if not any(observations):
        return list(messages), []
    updated = await asyncio.gather(
        *(
            refresh_one(message, observed)
            for message, observed in zip(messages, observations, strict=True)
        )
    )
    return [message for message, _ in updated], [hit for _, hit in updated if hit]
