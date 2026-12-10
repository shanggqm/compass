"""Normalize a memory's validity window against the originating conversation."""

import calendar
import re
from datetime import UTC, datetime, timedelta

DATE = r"(20\d{2})\s*[-年]\s*(\d{1,2})\s*[-月]\s*(\d{1,2})日?"


def date_boundary(match):
    if match:
        try:
            return datetime(*(int(part) for part in match.groups()), tzinfo=UTC)
        except ValueError:
            pass
    return None


def validity(content: str, reference: datetime, days: int | None, mid_term: bool):
    explicit_start = date_boundary(re.search(r"(?:自|从|始于|开始于)\s*" + DATE, content))
    start = explicit_start or reference
    end_date = date_boundary(
        re.search(r"(?:截至|截止(?:到|至)?|持续到|有效期至|至|到|[~～—])\s*" + DATE, content)
        or re.search(DATE + r"\s*(?:之前|以前|前|为止|截止|到期)", content)
    )
    if end_date is not None:
        end = end_date.replace(hour=23, minute=59, second=59)
        if explicit_start and end <= start:
            raise ValueError("截止时间必须晚于生效时间")
        return min(start, end_date) if start > end else start, end, False
    year, month = reference.year, reference.month
    quarter = False
    if re.search(r"年底|年末", content):
        if explicit_year := re.search(r"(20\d{2})\s*年(?:年底|底|末)", content):
            year = int(explicit_year[1])
        elif "明年" in content:
            year += 1
        month = 12
    elif "上个月" in content or "上月" in content:
        previous = reference.replace(day=1) - timedelta(days=1)
        year, month = previous.year, previous.month
        start = explicit_start or datetime(year, month, 1, tzinfo=UTC)
    elif match := re.search(r"(?:(20\d{2})\s*年?\s*)?Q([1-4])(?!\d)", content, re.I):
        year = int(match[1] or year)
        quarter = True
        month = int(match[2]) * 3
        if not explicit_start:
            start = max(start, datetime(year, month - 2, 1, tzinfo=UTC))
    elif not any(term in content for term in ("本月底", "月底前")):
        relative = re.search(r"未来\s*(\d{1,3})\s*天|(\d{1,3})\s*天内", content)
        if relative and (duration := int(relative[1] or relative[2])) > 0:
            return start, start + timedelta(days=duration), False
        duration = days or (60 if mid_term else 0)
        return start, start + timedelta(days=duration) if duration else None, mid_term and not days
    end = datetime(year, month, calendar.monthrange(year, month)[1], 23, 59, 59, tzinfo=UTC)
    if end <= start:
        if explicit_start:
            raise ValueError("截止时间必须晚于生效时间")
        start = end.replace(
            month=month - 2 if quarter else month, day=1, hour=0, minute=0, second=0
        )
    return start, end, False


def normalize_tags(tags: list[str]) -> list[str]:
    result = []
    for tag in tags:
        value = tag.strip().lstrip("#").replace("：", ":").strip()
        if not value:
            raise ValueError("标签不能为空")
        prefix, separator, term = value.partition(":")
        normalized = f"{prefix.strip().lower()}:{term.strip()}" if separator else f"tag:{value}"
        if separator and not (prefix.strip() and term.strip()):
            raise ValueError("标签需要名称和值")
        if len(normalized) > 64:
            raise ValueError("规范化后的标签最多 64 个字符")
        if normalized not in result:
            result.append(normalized)
    return result
