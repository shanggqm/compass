"""Wire-only projection for models that require alternating conversation roles."""

from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from html import escape

# The journal identifies the compiled observation and the exact following owner question.
_pair: ContextVar[tuple[str, str] | None] = ContextVar("provider_memory_pair", default=None)


@contextmanager
def bind_memory_pair(digest, question):
    token = _pair.set((digest, question) if digest and question else None)
    try:
        yield
    finally:
        _pair.reset(token)


def provider_messages(messages, vendor):
    pair = _pair.get()
    if not pair or vendor not in {"anthropic", "bedrock", "vertex_ai-anthropic"}:
        return messages
    digest, question = pair
    for index, (memory, user) in enumerate(zip(messages, messages[1:], strict=False)):
        if (
            memory["role"] == user["role"] == "user"
            and user.get("content") == question
            and sha256((memory.get("content") or "").encode()).hexdigest() == digest
        ):
            owner = f"<current_user_query>{escape(question)}</current_user_query>"
            merged = {
                **user,
                "content": f"{memory['content']}\n{owner}",
            }
            return [*messages[:index], merged, *messages[index + 2 :]]
    return messages
