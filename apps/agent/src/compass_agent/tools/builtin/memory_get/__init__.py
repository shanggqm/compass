"""Read a scoped memory and its visible version neighbors."""

from uuid import UUID

from pydantic import Field

from compass_agent.memory.recall import history_instant, render_detail
from compass_agent.memory.tool import Arguments, memory_tool
from compass_agent.tools.catalog_contracts import ToolSpec
from compass_agent.tools.errors import ActionableToolError, ActionableToolRejected


class Get(Arguments):
    memory_id: str = Field(max_length=36, description="已有上下文或检索结果中的记忆 UUID。")
    as_of: str | None = Field(
        None, description="核查历史时填写当时的业务日期 YYYY-MM-DD，省略时取当前时间。"
    )


async def get(client, args, execution):
    execution.require_running()
    try:
        identifier = UUID(args["memory_id"])
    except ValueError:
        raise ActionableToolRejected(
            ActionableToolError(
                "invalid_memory_id",
                "fix_arguments",
                "记忆 ID 格式无效。",
                field="memory_id",
                next_action="使用上下文或检索结果中的记忆 UUID。",
            )
        ) from None
    date = args.get("as_of")
    item = await client.recall(identifier, history_instant(date))
    return {"memory_xml": render_detail(item, date)}


SPEC: ToolSpec = memory_tool("memory_get", Get, get, writes=False)
