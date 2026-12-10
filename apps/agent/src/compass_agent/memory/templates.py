"""Usage guidance comes from the application, never from a memory item."""

import re

from compass_agent.context_security.detector import RuleDetector
from compass_agent.context_security.redactor import redact

_INVALID_XML = re.compile(r"[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
_DETECTOR = RuleDetector()


def safe_xml_text(value: str) -> str:
    """Return clean scalar text; the XML serializer escapes it at the insertion site."""
    text, _ = redact(_INVALID_XML.sub("", value))

    def flagged(part: str) -> bool:
        return bool(_DETECTOR.detect(re.sub(r"\s+", " ", part), "observation"))

    if not flagged(text):
        return text
    sentences = re.split(r"(?<=[。！？!?\n])|(?<=\.)(?=\s)", text)
    kept = "".join(part for part in sentences if not flagged(part)).strip()
    return "" if flagged(kept) else kept


USAGE_HINTS = {
    "personal_profile": "用于了解用户背景、双方关系、称谓与长期回答风格。本轮显式要求优先。",
    "user_preference": "用作汇报默认偏好，本轮显式要求优先。",
    "action_tracking": "核对目标有效期与进度，完成情况须另行确认。",
    "business_exception": "按适用范围和有效期提出假设，以当期数据核验。",
    "decision_trace": "用于还原历史决策，核验其依据及当前适用性。",
    "analytical_heuristic": "作为候选分析路径，结论须经本轮实时取数验证。",
    "entity_alias": "用于理解业务简称，以当前发布的语义口径为准。",
    "recent_user_focus": "用于理解近期关注和指代，以本轮提问为准。",
}
