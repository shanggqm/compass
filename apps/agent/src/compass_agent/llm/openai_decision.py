"""Single-attempt OpenAI Decisions API adapter (`POST /v1/decisions`)."""

import asyncio
import json

import httpx

from compass_agent.llm.contracts import CallSession, DecisionOutput, ExecutionRequest, ModelOutput
from compass_agent.llm.errors import RuntimeFailure, error_code, recovery_for
from compass_agent.llm.systemone_decision import status_error, validate_answers
from compass_agent.llm.transport import SingleAttemptTransport
from compass_agent.schemas import DecisionInput, DecisionQuestion, ModelUsage, OutputValidation


def _to_text(value: str | dict | list | None) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _encode_input(state: str | dict | list) -> str | list[dict]:
    if isinstance(state, str):
        return state
    if isinstance(state, dict) or (
        isinstance(state, list) and all(isinstance(item, dict) for item in state)
    ):
        return [{"role": "user", "content": [{"type": "input_json", "data": state}]}]
    return json.dumps(state, ensure_ascii=False)


def _encode_question(name: str, question: DecisionQuestion) -> dict:
    instructions = _to_text(question.instructions)
    if question.type == "noul":
        if isinstance(question.criteria, dict):
            true_desc = _to_text(question.criteria.get("true"))
            false_desc = _to_text(question.criteria.get("false"))
            extra = "\n".join(
                line
                for line in (
                    f"true: {true_desc}" if true_desc else "",
                    f"false: {false_desc}" if false_desc else "",
                )
                if line
            )
            if extra:
                instructions = f"{instructions}\n{extra}" if instructions else extra
        return {"type": "predicate", "name": name, "instructions": instructions}
    if question.type == "choice":
        assert isinstance(question.criteria, dict)
        if not 2 <= len(question.criteria) <= 255:
            raise RuntimeFailure("validation_failed")
        choices = []
        for choice_value, description in question.criteria.items():
            entry: dict[str, str] = {"value": choice_value}
            desc_text = _to_text(description)
            if desc_text:
                entry["description"] = desc_text
            choices.append(entry)
        return {
            "type": "choice",
            "name": name,
            "instructions": instructions,
            "choices": choices,
        }
    assert isinstance(question.criteria, list)
    if not 2 <= len(question.criteria) <= 10:
        raise RuntimeFailure("validation_failed")
    levels = [{"label": _to_text(level)} for level in question.criteria]
    return {
        "type": "score",
        "name": name,
        "instructions": instructions,
        "levels": levels,
    }


def _normalize_answers(
    questions: dict[str, DecisionQuestion], raw_answers: object
) -> dict[str, dict]:
    if not isinstance(raw_answers, list) or len(raw_answers) != len(questions):
        raise RuntimeFailure("provider_protocol_error")
    normalized: dict[str, dict] = {}
    for item in raw_answers:
        if not isinstance(item, dict):
            raise RuntimeFailure("provider_protocol_error")
        name = item.get("name")
        if not isinstance(name, str) or name not in questions or name in normalized:
            raise RuntimeFailure("provider_protocol_error")
        question = questions[name]
        answer_type = item.get("type")
        if question.type == "noul":
            if answer_type != "predicate":
                raise RuntimeFailure("provider_protocol_error")
            normalized[name] = {"type": "noul", "noul": item.get("probability")}
        elif question.type == "choice":
            if answer_type != "choice":
                raise RuntimeFailure("provider_protocol_error")
            raw_probs = item.get("probabilities")
            if not isinstance(raw_probs, list):
                raise RuntimeFailure("provider_protocol_error")
            probs: dict[str, float] = {}
            for entry in raw_probs:
                if not isinstance(entry, dict):
                    raise RuntimeFailure("provider_protocol_error")
                val = entry.get("value")
                prob = entry.get("probability")
                if (
                    not isinstance(val, str)
                    or val in probs
                    or isinstance(prob, bool)
                    or not isinstance(prob, (int, float))
                ):
                    raise RuntimeFailure("provider_protocol_error")
                probs[val] = float(prob)
            choice = item.get("choice")
            if not isinstance(choice, str):
                raise RuntimeFailure("provider_protocol_error")
            normalized[name] = {
                "type": "choice",
                "choice": choice,
                "probabilities": probs,
                "confidence": item.get("confidence"),
            }
        else:
            if answer_type != "score":
                raise RuntimeFailure("provider_protocol_error")
            assert isinstance(question.criteria, list)
            raw_probs = item.get("probabilities")
            if not isinstance(raw_probs, list):
                raise RuntimeFailure("provider_protocol_error")
            probs = {}
            for entry in raw_probs:
                if not isinstance(entry, dict):
                    raise RuntimeFailure("provider_protocol_error")
                val = entry.get("value")
                prob = entry.get("probability")
                if (
                    type(val) is not int
                    or str(val) in probs
                    or isinstance(prob, bool)
                    or not isinstance(prob, (int, float))
                ):
                    raise RuntimeFailure("provider_protocol_error")
                probs[str(val)] = float(prob)
            normalized[name] = {
                "type": "score",
                "score": item.get("score"),
                "probabilities": probs,
                "confidence": item.get("confidence"),
                "legend": {str(i): value for i, value in enumerate(question.criteria)},
            }
    return normalized


class OpenAIDecisionAdapter:
    def __init__(self, transport_factory=None):
        self.transport_factory = transport_factory

    async def invoke(self, request: ExecutionRequest, session: CallSession) -> ModelOutput:
        try:
            return await self._invoke(request, session)
        except Exception as exc:
            raise RuntimeFailure(
                error_code(exc),
                recovery=recovery_for(
                    exc, sent=session.resources.sent, has_partial=session.resources.has_partial
                ),
            ) from None

    async def _invoke(self, invocation: ExecutionRequest, session: CallSession) -> ModelOutput:
        access, request = invocation.access, invocation.input
        if not isinstance(request, DecisionInput):
            raise RuntimeFailure("capability_not_supported")
        result, resources = session.progress, session.resources
        payload = {
            "model": access.spec.api_model,
            "input": _encode_input(request.state),
            "questions": [
                _encode_question(name, question) for name, question in request.questions.items()
            ],
        }
        transport = SingleAttemptTransport(
            resources, self.transport_factory() if self.transport_factory else None
        )
        client = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(
                max(
                    0.001, invocation.policy.deadline_monotonic - asyncio.get_running_loop().time()
                ),
                connect=invocation.policy.connect_timeout_s,
            ),
            follow_redirects=False,
        )
        resources.clients.append(client)
        async with client.stream(
            "POST",
            access.spec.api_base + "/decisions",
            headers={"Authorization": "Bearer " + access.api_key.get_secret_value()},
            json=payload,
        ) as response:
            status_error(response.status_code)
            request_id = response.headers.get("x-request-id")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > invocation.policy.limits.visible_output_bytes:
                    raise RuntimeFailure("response_too_large")
                body.extend(chunk)
            value = json.loads(body)
        if not isinstance(value, dict):
            raise RuntimeFailure("provider_protocol_error")
        result.output = DecisionOutput(raw_response=value)
        normalized = _normalize_answers(request.questions, value.get("answers"))
        result.output = DecisionOutput(
            answers=validate_answers(request.questions, normalized), raw_response=value
        )
        result.response_model = value.get("model")
        result.upstream_request_id = request_id or value.get("request_id")
        usage = value.get("usage")
        if usage is None:
            usage = {}
        if not isinstance(usage, dict):
            raise RuntimeFailure("provider_protocol_error")
        result.usage = ModelUsage(
            input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens")
        )
        result.validation = OutputValidation(status="valid", mode="decision")
        result.normal_eof = True
        result.finish_reason = "stop"
        return result.output
