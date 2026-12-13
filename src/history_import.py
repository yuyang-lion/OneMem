"""Normalize exported conversation messages without dropping alternate branches."""

from __future__ import annotations

import datetime
import json


def _identifier(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _message_date(value) -> str:
    try:
        if isinstance(value, (int, float)) and type(value) is not bool:
            return datetime.datetime.fromtimestamp(value, datetime.timezone.utc).date().isoformat()
        if isinstance(value, str):
            return datetime.date.fromisoformat(value[:10]).isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return "1970-01-01"


def normalize_history(payload: object, *, max_bytes: int | None = None) -> list[tuple[str, str, str]]:
    if isinstance(payload, dict):
        payload = payload.get("conversations")
    if not isinstance(payload, list):
        raise ValueError("Expected a ChatGPT conversations.json export or a conversations array.")
    seen_conversations = set()
    records = []
    for conversation in payload:
        if not isinstance(conversation, dict):
            raise ValueError("Every conversation must be an object.")
        conversation_id = conversation.get("conversation_id") or conversation.get("id")
        if not _identifier(conversation_id) or conversation_id in seen_conversations:
            raise ValueError("Every conversation needs a distinct ID.")
        seen_conversations.add(conversation_id)
        title = conversation.get("title") or "Conversation"
        if not isinstance(title, str):
            raise ValueError("Conversation title must be text.")
        summary_title = " ".join(title.split())[:64] or "Conversation"
        if "mapping" in conversation:
            mapping = conversation["mapping"]
            if not isinstance(mapping, dict) or any(
                not _identifier(node_id) or not isinstance(node, dict) or "message" not in node
                for node_id, node in mapping.items()
            ):
                raise ValueError("Invalid conversation mapping.")
            nodes = [(node_id, node.get("parent"), node["message"]) for node_id, node in mapping.items()]
        else:
            messages = conversation.get("messages")
            if not isinstance(messages, list) or any(not isinstance(message, dict) for message in messages):
                raise ValueError("Every conversation needs a messages array or a ChatGPT mapping.")
            nodes = [(message.get("id"), message.get("parent_id"), message) for message in messages]
        seen_nodes = set()
        for node_id, parent_id, message in nodes:
            if not _identifier(node_id) or node_id in seen_nodes or (parent_id is not None and not _identifier(parent_id)):
                raise ValueError("Every message node needs a distinct ID and a valid optional parent ID.")
            seen_nodes.add(node_id)
            if message is None:
                continue
            if not isinstance(message, dict) or "content" not in message:
                raise ValueError("Every message must include its content.")
            original = {"conversation_id": conversation_id, "title": title, "node_id": node_id,
                        "parent_id": parent_id, "message": message}
            serialized = json.dumps(original, ensure_ascii=False, sort_keys=True, indent=2)
            if max_bytes is not None:
                # A long conversation title is repeated in every normalized message.
                max_bytes -= len(serialized.encode("utf-8"))
                if max_bytes < 0:
                    raise OverflowError("Normalized history exceeds the configured preview budget.")
            records.append((summary_title, _message_date(message.get("create_time")), serialized))
    return records
