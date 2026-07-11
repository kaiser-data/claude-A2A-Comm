"""A2A protocol objects and JSON-RPC 2.0 helpers.

Implements the subset of the A2A specification (v0.3.x) needed for
inter-session text messaging: Agent Cards, Messages, Tasks, and the
JSON-RPC envelope for message/send and tasks/get.
"""

import uuid
from datetime import datetime, timezone

PROTOCOL_VERSION = "0.3.0"

JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602
JSONRPC_INTERNAL_ERROR = -32603
A2A_TASK_NOT_FOUND = -32001
A2A_UNSUPPORTED_OPERATION = -32004


class ProtocolError(Exception):
    """A JSON-RPC/A2A level error that maps to an error response."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())


def make_agent_card(name: str, description: str, base_url: str) -> dict:
    """Build an A2A Agent Card for a registered session agent."""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "name": name,
        "description": description or f"Claude Code session agent '{name}'",
        "url": f"{base_url}/agents/{name}",
        "preferredTransport": "JSONRPC",
        "version": "1.0.0",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": False,
        },
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [
            {
                "id": "session-messaging",
                "name": "Session messaging",
                "description": (
                    "Receives plain-text messages from other Claude Code "
                    "sessions and stores them in this session's inbox."
                ),
                "tags": ["chat", "claude-code", "inter-session"],
                "examples": ["Ping another Claude Code session with a status update."],
            }
        ],
    }


def make_message(text: str, sender: str, role: str = "user") -> dict:
    """Build an A2A Message object carrying one text part."""
    return {
        "kind": "message",
        "role": role,
        "parts": [{"kind": "text", "text": text}],
        "messageId": new_id(),
        "metadata": {"from": sender},
    }


def make_task(recipient: str, incoming_message: dict, delivered_text: str) -> dict:
    """Build a completed A2A Task acknowledging delivery of a message."""
    return {
        "kind": "task",
        "id": new_id(),
        "contextId": new_id(),
        "status": {"state": "completed", "timestamp": now_iso()},
        "history": [incoming_message],
        "artifacts": [
            {
                "artifactId": new_id(),
                "name": "delivery-receipt",
                "parts": [{"kind": "text", "text": delivered_text}],
            }
        ],
        "metadata": {"recipient": recipient},
    }


def extract_text(message: dict) -> str:
    """Concatenate all text parts of an A2A Message."""
    parts = message.get("parts", [])
    texts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("kind") == "text"]
    return "\n".join(t for t in texts if t)


def parse_send_params(params: dict) -> dict:
    """Validate message/send params and return the Message object."""
    if not isinstance(params, dict):
        raise ProtocolError(JSONRPC_INVALID_PARAMS, "params must be an object")
    message = params.get("message")
    if not isinstance(message, dict):
        raise ProtocolError(JSONRPC_INVALID_PARAMS, "params.message is required")
    if not extract_text(message):
        raise ProtocolError(JSONRPC_INVALID_PARAMS, "message must contain a non-empty text part")
    return message


def parse_jsonrpc_request(payload: dict) -> tuple:
    """Validate a JSON-RPC 2.0 request; return (id, method, params)."""
    if not isinstance(payload, dict):
        raise ProtocolError(JSONRPC_INVALID_REQUEST, "request must be a JSON object")
    if payload.get("jsonrpc") != "2.0":
        raise ProtocolError(JSONRPC_INVALID_REQUEST, "jsonrpc must be '2.0'")
    method = payload.get("method")
    if not isinstance(method, str) or not method:
        raise ProtocolError(JSONRPC_INVALID_REQUEST, "method is required")
    return payload.get("id"), method, payload.get("params", {})


def jsonrpc_result(request_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def jsonrpc_error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
