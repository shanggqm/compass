"""Model-facing memory results and reauthorization of prior tool observations."""

import asyncio
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, time
from typing import Protocol
from uuid import UUID

from compass_agent.memory.client import MemoryServiceError
from compass_agent.memory.templates import USAGE_HINTS, safe_xml_text
from compass_agent.tools.contracts import json_bytes
from compass_agent.tools.errors import ActionableToolError, ActionableToolRejected
from compass_agent.tools.result_store import INLINE_TOKENS


def history_instant(day: str | None) -> str | None:
    if day is None:
        return None
    try:
        parsed = date.fromisoformat(day)
        if parsed.isoformat() != day or parsed > datetime.now(UTC).date():
            raise ValueError
    except ValueError:
        raise ActionableToolRejected(
            ActionableToolError(
                "invalid_memory_date",
                "fix_arguments",
                "历史日期无效。",
                field="as_of",
                next_action="填写不晚于今天的有效业务日期，格式为 YYYY-MM-DD，查询当前状态时省略。",
            )
        ) from None
    return datetime.combine(parsed, time.min, tzinfo=UTC).isoformat()


def _record(root, item):
    record = ET.SubElement(
        root,
        "record",
        {
            "id": str(item["id"]),
            "type": item["memory_type"],
            "scope": item["scope_level"],
            "valid_from": item["valid_from"],
            "valid_to": item["valid_to"],
            "source_type": item["source_type"],
        },
    )
    record.text = safe_xml_text(item["content"])
    return record


def render_search(items, day=None, degraded=False):
    root = ET.Element("memory_search_result", {"count": str(len(items))})
    if day:
        root.set("as_of", day)
    if degraded:
        root.set("mode", "lexical_fallback")
    types = dict.fromkeys(item["memory_type"] for item in items)
    ET.SubElement(root, "usage_hint").text = "\n".join(USAGE_HINTS[t] for t in types) or (
        "未检索到匹配的历史记忆。实时经营数据请通过业务工具核查。"
    )
    records = ET.SubElement(root, "records")
    for item in items:
        _record(records, item)
    xml = ET.tostring(root, encoding="unicode")
    if len(json_bytes({"memory_xml": xml})) <= INLINE_TOKENS:
        return xml

    # Private memory must remain inline. The generic large-result store cannot
    # recheck the originating Memory item when a model paginates an old result.
    preview = tuple((record, record.text or "") for record in records)
    cap = max(len(content) for _, content in preview)
    root.set("preview", "true")
    while cap:
        cap //= 2
        for record, content in preview:
            record.text = content[:cap] + "…" if len(content) > cap else content
        xml = ET.tostring(root, encoding="unicode")
        if len(json_bytes({"memory_xml": xml})) <= INLINE_TOKENS:
            return xml
    raise MemoryServiceError()


def render_detail(item, day=None):
    root = ET.Element("memory_detail", {"as_of": day} if day else {})
    record = _record(root, item)
    record.set("version", str(item["version"]))
    record.set("status", item["status"])
    for tag in item["entity_tags"]:
        ET.SubElement(root, "entity_tag").text = safe_xml_text(tag)
    for key in ("source_run_id", "evidence_snippet"):
        if item.get(key):
            ET.SubElement(root, key).text = safe_xml_text(item[key])
    for edge in ("previous", "next"):
        if adjacent := item.get(edge):
            node = ET.SubElement(
                root,
                edge,
                {
                    k: str(adjacent[k])
                    for k in ("id", "version", "status", "valid_to", "invalidated_at")
                },
            )
            node.text = safe_xml_text(adjacent["content"])
    ET.SubElement(root, "usage_hint").text = USAGE_HINTS[item["memory_type"]]
    return ET.tostring(root, encoding="unicode")


class RecallReader(Protocol):
    async def recall(self, identifier: UUID, as_of: str | None, /) -> dict: ...


async def revalidate_result(client: RecallReader | None, payload: dict) -> dict:
    """Resolve recorded IDs using the original window; v1 results use current visibility."""
    xml = payload.get("memory_xml")
    if xml is None and "items" in payload:
        root = ET.Element("memory_search_result")
        identifiers = [UUID(item["id"]) for item in payload["items"]]
    elif xml is not None:
        root = ET.fromstring(xml)
        if root.tag not in {"memory_detail", "memory_search_result"}:
            raise ValueError("invalid_memory_observation")
        path = "./record" if root.tag == "memory_detail" else "./records/record"
        identifiers = [UUID(record.attrib["id"]) for record in root.findall(path)]
    else:
        return payload
    if len(identifiers) > 10:
        raise ValueError("invalid_memory_observation")
    day = root.get("as_of")
    instant = history_instant(day)

    async def visible(identifier):
        if client is None:
            return None
        try:
            return await client.recall(identifier, instant)
        except MemoryServiceError as error:
            if error.status in {401, 403, 404}:
                return None
            return error

    rows = await asyncio.gather(*(visible(identifier) for identifier in identifiers))
    items = []
    for row in rows:
        if isinstance(row, MemoryServiceError):
            raise row
        if row is not None:
            items.append(row)
    if root.tag == "memory_detail" and items:
        # A frozen observation cannot acquire a new version edge on replay.
        item = dict(items[0])
        for edge in ("previous", "next"):
            old = root.find(edge)
            if old is None or old.get("id") != (item.get(edge) or {}).get("id"):
                item[edge] = None
        return {"memory_xml": render_detail(item, day)}
    return {"memory_xml": render_search(items, day, root.get("mode") == "lexical_fallback")}
