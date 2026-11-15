"""The a2a-comm hub: a local HTTP daemon hosting A2A endpoints.

Every registered session agent gets a real A2A surface:

    GET  /agents/<name>/.well-known/agent-card.json   Agent Card discovery
    POST /agents/<name>                               JSON-RPC 2.0:
                                                        message/send, tasks/get

Plus non-A2A convenience endpoints for the CLI:

    GET    /health              liveness + agent count
    GET    /registry            list registered agents
    POST   /registry            register an agent {name, description}
    DELETE /registry/<name>     unregister

The hub binds to 127.0.0.1 only: this is same-machine session-to-session
messaging, not a network service.
"""

import argparse
import hmac
import json
import os
import signal
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import paths, protocol, store

BIND_HOST = "127.0.0.1"
MAX_BODY_BYTES = 1_000_000
MAX_LONGPOLL_SECONDS = 30.0
LONGPOLL_CHECK_INTERVAL = 0.5


class HubHandler(BaseHTTPRequestHandler):
    server_version = "a2a-comm-hub"

    # --- plumbing -------------------------------------------------------

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> dict | None:
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0 or length > MAX_BODY_BYTES:
            return None
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None

    def _base_url(self) -> str:
        host = self.headers.get("Host")
        if host:
            return f"http://{host}"
        return f"http://{BIND_HOST}:{self.server.server_address[1]}"

    def _authorized(self) -> bool:
        """If A2A_TOKEN is set on the hub, require a matching Bearer token."""
        token = os.environ.get(paths.ENV_TOKEN, "")
        if not token:
            return True
        header = self.headers.get("Authorization", "")
        supplied = header[len("Bearer "):] if header.startswith("Bearer ") else ""
        return hmac.compare_digest(supplied, token)

    def _gate(self) -> bool:
        if self.path == "/health" or self._authorized():
            return True
        self._send_json(401, {"error": "missing or invalid bearer token"})
        return False

    # --- routing --------------------------------------------------------

    def do_GET(self):
        if not self._gate():
            return
        path, _, query = self.path.partition("?")
        if path == "/health":
            self._send_json(200, {"ok": True, "agents": len(store.list_agents())})
        elif path == "/registry":
            self._send_json(200, {"agents": store.list_agents()})
        elif path.startswith("/agents/") and path.endswith(
            "/.well-known/agent-card.json"
        ):
            name = path[len("/agents/"):-len("/.well-known/agent-card.json")].strip("/")
            self._handle_agent_card(name)
        elif path.startswith("/agents/") and path.endswith("/inbox"):
            name = path[len("/agents/"):-len("/inbox")].strip("/")
            self._handle_inbox(name, query)
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        if not self._gate():
            return
        if self.path == "/registry":
            self._handle_register()
        elif self.path.startswith("/agents/"):
            name = self.path[len("/agents/"):].strip("/")
            self._handle_jsonrpc(name)
        else:
            self._send_json(404, {"error": "not found"})

    def do_DELETE(self):
        if not self._gate():
            return
        if self.path.startswith("/registry/"):
            name = self.path[len("/registry/"):].strip("/")
            if store.unregister_agent(name):
                self._send_json(200, {"ok": True})
            else:
                self._send_json(404, {"error": f"agent '{name}' not registered"})
        else:
            self._send_json(404, {"error": "not found"})

    # --- handlers -------------------------------------------------------

    def _handle_agent_card(self, name: str) -> None:
        agent = store.get_agent(name)
        if agent is None:
            self._send_json(404, {"error": f"agent '{name}' not registered"})
            return
        card = protocol.make_agent_card(name, agent.get("description", ""), self._base_url())
        self._send_json(200, card)

    def _handle_inbox(self, name: str, query: str) -> None:
        if store.get_agent(name) is None:
            self._send_json(404, {"error": f"agent '{name}' not registered"})
            return
        params = urllib.parse.parse_qs(query)
        try:
            after = max(0, int(params.get("after", ["0"])[0]))
        except ValueError:
            after = 0
        try:
            wait = min(MAX_LONGPOLL_SECONDS, max(0.0, float(params.get("wait", ["0"])[0])))
        except ValueError:
            wait = 0.0
        deadline = time.monotonic() + wait
        while True:
            messages = store.read_inbox(name)
            if messages[after:] or time.monotonic() >= deadline:
                self._send_json(200, {"messages": messages[after:], "total": len(messages)})
                return
            time.sleep(LONGPOLL_CHECK_INTERVAL)

    def _handle_register(self) -> None:
        body = self._read_body()
        if body is None or not isinstance(body.get("name"), str):
            self._send_json(400, {"error": "body must be JSON with a 'name' string"})
            return
        name = body["name"]
        if not store.is_valid_agent_name(name):
            self._send_json(
                400,
                {"error": "name must be 1-64 chars of letters, digits, '-', '_'"},
            )
            return
        entry = store.register_agent(name, body.get("description", ""))
        self._send_json(200, {"ok": True, "agent": entry})

    def _handle_jsonrpc(self, name: str) -> None:
        payload = self._read_body()
        if payload is None:
            self._send_json(
                200,
                protocol.jsonrpc_error(
                    None, protocol.JSONRPC_PARSE_ERROR, "invalid JSON body"
                ),
            )
            return
        request_id = payload.get("id") if isinstance(payload, dict) else None
        try:
            request_id, method, params = protocol.parse_jsonrpc_request(payload)
            if store.get_agent(name) is None:
                raise protocol.ProtocolError(
                    protocol.JSONRPC_INVALID_REQUEST, f"agent '{name}' not registered"
                )
            if method == "message/send":
                result = self._do_message_send(name, params)
            elif method == "tasks/get":
                result = self._do_tasks_get(params)
            elif method in ("message/stream", "tasks/resubscribe"):
                raise protocol.ProtocolError(
                    protocol.A2A_UNSUPPORTED_OPERATION, f"{method} is not supported"
                )
            else:
                raise protocol.ProtocolError(
                    protocol.JSONRPC_METHOD_NOT_FOUND, f"unknown method '{method}'"
                )
            self._send_json(200, protocol.jsonrpc_result(request_id, result))
        except protocol.ProtocolError as err:
            self._send_json(200, protocol.jsonrpc_error(request_id, err.code, err.message))
        except Exception as err:  # never let a handler bug kill the response
            self._send_json(
                200,
                protocol.jsonrpc_error(
                    request_id, protocol.JSONRPC_INTERNAL_ERROR, f"internal error: {err}"
                ),
            )

    def _do_message_send(self, recipient: str, params: dict) -> dict:
        message = protocol.parse_send_params(params)
        text = protocol.extract_text(message)
        sender = str((message.get("metadata") or {}).get("from") or "unknown")
        task = protocol.make_task(recipient, message, f"delivered to {recipient}")
        record = {
            "id": protocol.new_id(),
            "ts": protocol.now_iso(),
            "from": sender,
            "to": recipient,
            "text": text,
            "taskId": task["id"],
            "messageId": message.get("messageId"),
        }
        store.append_inbox(recipient, record)
        store.save_task(task)
        return task

    def _do_tasks_get(self, params: dict) -> dict:
        if not isinstance(params, dict) or not isinstance(params.get("id"), str):
            raise protocol.ProtocolError(
                protocol.JSONRPC_INVALID_PARAMS, "params.id (task id) is required"
            )
        task = store.load_task(params["id"])
        if task is None:
            raise protocol.ProtocolError(protocol.A2A_TASK_NOT_FOUND, "task not found")
        return task


# --- server lifecycle ----------------------------------------------------


def create_server(port: int = 0, bind_host: str = BIND_HOST) -> ThreadingHTTPServer:
    paths.ensure_dirs()
    return ThreadingHTTPServer((bind_host, port), HubHandler)


def serve_forever(port: int, bind_host: str = BIND_HOST) -> None:
    server = create_server(port, bind_host)
    actual_port = server.server_address[1]
    store.save_hub_info(
        {
            "port": actual_port,
            "bind": bind_host,
            "pid": os.getpid(),
            "started": protocol.now_iso(),
        }
    )

    def _shutdown(signum, frame):
        store.clear_hub_info()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    try:
        server.serve_forever()
    finally:
        store.clear_hub_info()


def local_host(bind_host: str) -> str:
    """A locally reachable host for a hub bound to bind_host.

    A hub bound to a specific address (a tailnet or LAN IP) is not reachable
    on 127.0.0.1, so probing the loopback would report a running hub as down.
    Wildcard binds do answer on loopback.
    """
    if bind_host in ("0.0.0.0", "::", "*", ""):
        return "127.0.0.1"
    return bind_host


def hub_alive() -> dict | None:
    """Return hub info if a hub is up and answering, else None."""
    info = store.load_hub_info()
    if not info:
        return None
    host = local_host(info.get("bind", BIND_HOST))
    try:
        with urllib.request.urlopen(
            f"http://{host}:{info['port']}/health", timeout=2
        ) as resp:
            if resp.status == 200:
                return info
    except OSError:
        pass
    return None


def start_daemon(port: int | None = None, bind_host: str = BIND_HOST) -> dict:
    """Start the hub as a detached background process; return hub info."""
    alive = hub_alive()
    if alive:
        return alive
    paths.ensure_dirs()
    chosen_port = port if port is not None else paths.hub_port()
    with open(paths.hub_log_file(), "a") as log:
        subprocess.Popen(
            [
                sys.executable, "-m", "a2a_comm.hub",
                "--serve", "--port", str(chosen_port), "--bind", bind_host,
            ],
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            env={**os.environ, paths.ENV_HOME: str(paths.data_home())},
        )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        alive = hub_alive()
        if alive:
            return alive
        time.sleep(0.1)
    raise RuntimeError(
        f"hub did not come up on port {chosen_port}; see {paths.hub_log_file()}"
    )


def _pid_is_hub(pid: int) -> bool:
    """Check the PID still belongs to an a2a hub, not a reused PID."""
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True, text=True, timeout=5,
        )
        return "a2a_comm.hub" in result.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def stop_daemon() -> bool:
    info = store.load_hub_info()
    if not info:
        return False
    if not _pid_is_hub(info["pid"]):
        store.clear_hub_info()  # stale hub.json from a crash; PID may be reused
        return False
    try:
        os.kill(info["pid"], signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        store.clear_hub_info()
        return False
    return True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="a2a-comm-hub")
    parser.add_argument("--serve", action="store_true", help="run the hub in the foreground")
    parser.add_argument("--port", type=int, default=paths.hub_port())
    parser.add_argument("--bind", default=BIND_HOST,
                        help="bind address (default 127.0.0.1; use 0.0.0.0 or a "
                             "LAN/tailnet IP to accept remote sessions)")
    args = parser.parse_args(argv)
    if args.serve:
        serve_forever(args.port, args.bind)
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
