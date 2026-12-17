"""SEC-04. Only structured inference crosses the model boundary."""
import json


CHAT_FIELDS = {
    "model", "stream", "messages", "format", "options", "keep_alive", "think",
    "temperature", "max_tokens", "max_completion_tokens", "reasoning_effort", "response_format",
}


def encode_request(payload):
    """Reject new capabilities before sending. Never interpret quoted dialogue."""
    if "messages" in payload:
        messages = payload["messages"]
        if payload.keys() - CHAT_FIELDS or len(messages) != 2:
            raise ValueError("Unexpected model request fields.")
        for message, role in zip(messages, ("system", "user")):
            if (message.keys() != {"role", "content"} or message["role"] != role
                    or not isinstance(message["content"], str)):
                raise ValueError("Unexpected model message.")
    elif payload.keys() != {"model", "input", "questions"}:
        raise ValueError("Unexpected decision request fields.")
    return json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")


def decode_response(raw):
    """Reject mixed results, including legacy function calls, before using content."""
    value = json.loads(raw)
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            for field in ("tool_calls", "function_call", "tool_call"):
                if field in item or item.get("finish_reason") == field or item.get("type") == field:
                    raise ValueError(f"Forbidden model response: {field}")
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return value
