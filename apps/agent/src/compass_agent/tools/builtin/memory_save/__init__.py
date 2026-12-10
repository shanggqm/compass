"""Persist a single explicitly requested memory."""

from typing import Literal
from uuid import uuid5

from pydantic import Field

from compass_agent.execution_context import current_execution
from compass_agent.memory.client import MemoryType
from compass_agent.memory.tool import Arguments, memory_tool
from compass_agent.tools.catalog_contracts import ToolSpec


class Save(Arguments):
    content: str = Field(
        min_length=1,
        max_length=500,
        description="精炼的一条偏好、例外或经验，保留用户给出的时间范围，至多 500 字。",
    )
    memory_type: MemoryType = Field(description="记忆类型，分开保存偏好与有期限的业务背景。")
    scope_level: Literal["user", "workspace"] = Field(
        json_schema_extra={"enum": ["user"]},
        description="选择 user，记忆保存在当前用户的个人列表。",
    )
    valid_days: int | None = Field(
        None,
        ge=0,
        le=3650,
        description="有效天数。中期记忆省略时取 60 天，长期记忆省略时持续有效。",
    )
    entity_tags: list[str] | None = Field(
        None,
        max_length=8,
        description=(
            "关联主题或实体，使用 prefix:value 格式，至多八个。"
            "偏好使用 topic:具体偏好事项；修订时沿用。"
        ),
    )
    replaces_id: str | None = Field(
        None, max_length=36, description="明确替代一条已有记忆时，填写从个人记忆读取的原记录 UUID。"
    )


async def save(client, args, execution):
    journal = current_execution.get()
    reference = getattr(journal, "accepted_at", None)
    item_id = uuid5(execution.run_id, f"memory:{execution.step_id}:{execution.call_id}")
    payload = args | {"scope_level": "user", "source_type": "explicit"}
    if reference:
        payload["reference_time"] = reference.isoformat()
    result = await client.save(payload, run_id=execution.run_id, item_id=item_id)
    return result | {"scope_level": "user", "summary": args["content"][:160]}


SPEC: ToolSpec = memory_tool("memory_save", Save, save, writes=True)
