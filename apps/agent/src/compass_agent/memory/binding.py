"""Pin only complete, compatible published memory toolsets at Run acceptance."""

import json

from compass_agent.promptops.reader import PromptReader


def published_memory_version(tx, generation, paths):
    required = {
        "shared/fragments/memory-policy.md",
        "tools/memory_save.json",
        "tools/memory_search.json",
        "tools/memory_forget.json",
    }
    if not required <= paths:
        return None
    (asset,) = PromptReader.load_exact(tx, generation, ["tools/memory_search.json"])
    parameters = json.loads(asset.body)["function"]["parameters"]["properties"]
    if "memory_type" in parameters:
        return 1
    if (
        "memory_types" in parameters
        and {"tools/memory_get.json", "shared/fragments/memory-extension.md"} <= paths
    ):
        return 2
    return None
