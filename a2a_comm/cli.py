"""The `a2a` CLI: what a Claude Code session calls to talk A2A.

Identity resolution (who am I?): --from flag > A2A_NAME env var >
.a2a-identity file in the current working directory.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import hub, paths, protocol, store


def _remote_url() -> str | None:
    url = os.environ.get(paths.ENV_HUB_URL, "").strip()
    return url.rstrip("/") or None


def _hub_url() -> str:
    remote = _remote_url()
    if remote:
        return remote
    info = hub.hub_alive()
    if not info:
        info = hub.start_daemon()
    host = hub.local_host(info.get("bind", hub.BIND_HOST))
    return f"http://{host}:{info['port']}"


def _http_json(
    method: str, url: str, payload: dict | None = None, timeout: float = 10
) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    token = os.environ.get(paths.ENV_TOKEN, "")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        try:
            return json.loads(err.read().decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {"error": f"HTTP {err.code}"}
    except urllib.error.URLError as err:
        raise RuntimeError(f"cannot reach hub at {url}: {err.reason}") from err


def _fetch_inbox(base: str, name: str, after: int = 0, wait: float = 0) -> dict:
    result = _http_json(
        "GET",
        f"{base}/agents/{name}/inbox?after={after}&wait={wait:g}",
        timeout=wait + 10,
    )
    if "error" in result:
        raise RuntimeError(f"inbox fetch failed: {result['error']}")
    return result


def _identity_path() -> Path:
    return Path.cwd() / paths.IDENTITY_FILENAME


def resolve_identity(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    env_name = os.environ.get(paths.ENV_NAME)
    if env_name:
        return env_name
    try:
        return _identity_path().read_text(encoding="utf-8").strip() or None
    except FileNotFoundError:
        return None


def _require_identity(explicit: str | None) -> str:
    name = resolve_identity(explicit)
    if not name:
        print(
            "error: no identity. Register first (a2a register <name>) "
            "or pass --from / set A2A_NAME.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return name


def _print_message(msg: dict) -> None:
    print(
        f"[{msg.get('ts', '?')}] {msg.get('from', '?')} -> {msg.get('to', '?')}: "
        f"{msg.get('text', '')}"
    )


# --- commands -------------------------------------------------------------


def cmd_up(args) -> int:
    existing = hub.hub_alive()
    if existing:
        actual_bind = existing.get("bind", hub.BIND_HOST)
        if args.bind != actual_bind:
            print(
                f"error: hub already running bound to {actual_bind} "
                f"(pid {existing['pid']}); run `a2a down` first to rebind",
                file=sys.stderr,
            )
            return 1
        print(
            f"hub already running on http://{actual_bind}:{existing['port']} "
            f"(pid {existing['pid']})"
        )
        return 0
    info = hub.start_daemon(args.port, args.bind)
    print(f"hub running on http://{args.bind}:{info['port']} (pid {info['pid']})")
    if args.bind != hub.BIND_HOST:
        token = os.environ.get(paths.ENV_TOKEN)
        print(
            f"accepting remote sessions; auth: "
            f"{'bearer token required' if token else 'NONE (set A2A_TOKEN before `a2a up` to require one)'}"
        )
    return 0


def cmd_down(args) -> int:
    if hub.stop_daemon():
        print("hub stopped")
    else:
        print("hub was not running")
    return 0


def cmd_status(args) -> int:
    remote = _remote_url()
    if remote:
        health = _http_json("GET", f"{remote}/health")
        if not health.get("ok"):
            print(f"hub: unreachable at {remote}")
            return 1
        names = [a["name"] for a in _list_agents_http(remote)]
        print(f"hub: up (remote) at {remote}")
        print(f"agents: {', '.join(names) or '(none)'}")
        return 0
    info = hub.hub_alive()
    if not info:
        print("hub: down")
        return 1
    agents = store.list_agents()
    print(f"hub: up on http://{hub.BIND_HOST}:{info['port']} (pid {info['pid']})")
    print(f"agents: {', '.join(a['name'] for a in agents) or '(none)'}")
    return 0


def cmd_register(args) -> int:
    base = _hub_url()
    result = _http_json(
        "POST", f"{base}/registry", {"name": args.name, "description": args.desc or ""}
    )
    if not result.get("ok"):
        print(f"error: {result.get('error', 'registration failed')}", file=sys.stderr)
        return 1
    if not args.no_identity:
        _identity_path().write_text(args.name + "\n", encoding="utf-8")
    print(f"registered '{args.name}'")
    print(f"agent card: {base}/agents/{args.name}/.well-known/agent-card.json")
    return 0


def cmd_unregister(args) -> int:
    name = _require_identity(args.name)
    base = _hub_url()
    result = _http_json("DELETE", f"{base}/registry/{name}")
    print("unregistered" if result.get("ok") else f"error: {result.get('error')}")
    return 0 if result.get("ok") else 1


def _list_agents_http(base: str) -> list:
    registry = _http_json("GET", f"{base}/registry")
    if "error" in registry:
        raise RuntimeError(f"registry fetch failed: {registry['error']}")
    return registry.get("agents", [])


def cmd_peers(args) -> int:
    base = _hub_url()
    me = resolve_identity(None)
    agents = _list_agents_http(base)
    if not agents:
        print("(no agents registered)")
        return 0
    for agent in agents:
        marker = " (you)" if agent["name"] == me else ""
        desc = f" — {agent['description']}" if agent.get("description") else ""
        print(f"{agent['name']}{marker}{desc}")
    return 0


def cmd_card(args) -> int:
    base = _hub_url()
    card = _http_json("GET", f"{base}/agents/{args.name}/.well-known/agent-card.json")
    print(json.dumps(card, indent=2, ensure_ascii=False))
    return 0 if "error" not in card else 1


def _send_one(base: str, sender: str, recipient: str, text: str) -> dict:
    message = protocol.make_message(text, sender)
    request = {
        "jsonrpc": "2.0",
        "id": protocol.new_id(),
        "method": "message/send",
        "params": {"message": message},
    }
    return _http_json("POST", f"{base}/agents/{recipient}", request)


def cmd_send(args) -> int:
    sender = _require_identity(args.sender)
    base = _hub_url()
    response = _send_one(base, sender, args.to, args.text)
    error = response.get("error")
    if error:
        print(f"error: {error.get('message', error)}", file=sys.stderr)
        return 1
    task = response.get("result", {})
    state = task.get("status", {}).get("state", "?")
    print(f"sent to {args.to} (task {task.get('id', '?')[:8]}, state: {state})")
    return 0


def cmd_broadcast(args) -> int:
    sender = _require_identity(args.sender)
    base = _hub_url()
    peers = [a["name"] for a in _list_agents_http(base) if a["name"] != sender]
    if not peers:
        print("no peers to broadcast to")
        return 0
    failures = 0
    for peer in peers:
        response = _send_one(base, sender, peer, args.text)
        if response.get("error"):
            failures += 1
            print(
                f"error sending to {peer}: {response['error'].get('message')}",
                file=sys.stderr,
            )
    print(f"broadcast to {len(peers) - failures}/{len(peers)} peers")
    return 0 if failures == 0 else 1


def cmd_inbox(args) -> int:
    name = _require_identity(args.name)
    base = _hub_url()
    after = 0 if args.all else store.get_cursor(name)
    result = _fetch_inbox(base, name, after)
    messages = result["messages"]
    if args.json:
        print(json.dumps(messages, ensure_ascii=False))
    elif not messages:
        print("(inbox empty)" if args.all else "(no unread messages)")
    else:
        for msg in messages:
            _print_message(msg)
    if messages and not args.peek:
        store.set_cursor(name, result["total"])
    return 0


def cmd_wait(args) -> int:
    name = _require_identity(args.name)
    base = _hub_url()
    deadline = time.monotonic() + args.timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        # server-side long-poll: one request covers up to 25s of waiting
        result = _fetch_inbox(
            base, name, store.get_cursor(name), wait=min(25.0, remaining)
        )
        if result["messages"]:
            for msg in result["messages"]:
                _print_message(msg)
            store.set_cursor(name, result["total"])
            return 0
    print(f"(no message within {args.timeout}s)")
    return 3


def cmd_whoami(args) -> int:
    name = resolve_identity(None)
    print(name or "(no identity set)")
    return 0 if name else 1


def cmd_prune(args) -> int:
    if _remote_url():
        print(
            "error: prune operates on local hub state; run it on the hub "
            "machine (unset A2A_HUB_URL)",
            file=sys.stderr,
        )
        return 1
    removed = store.prune_tasks(args.days)
    print(f"pruned {removed} task file(s) older than {args.days:g} day(s)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="a2a", description="A2A messaging between Claude Code sessions"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("up", help="start the hub daemon")
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--bind", default=hub.BIND_HOST,
                   help="bind address (0.0.0.0 or a LAN/tailnet IP for remote sessions)")
    p.set_defaults(func=cmd_up)

    p = sub.add_parser("down", help="stop the hub daemon")
    p.set_defaults(func=cmd_down)

    p = sub.add_parser("status", help="hub + agents status")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("register", help="register this session as an agent")
    p.add_argument("name")
    p.add_argument("--desc", default="", help="what this session is working on")
    p.add_argument(
        "--no-identity",
        action="store_true",
        help="don't write .a2a-identity in the current directory",
    )
    p.set_defaults(func=cmd_register)

    p = sub.add_parser("unregister", help="remove an agent from the registry")
    p.add_argument("name", nargs="?", default=None)
    p.set_defaults(func=cmd_unregister)

    p = sub.add_parser("peers", help="list registered agents")
    p.set_defaults(func=cmd_peers)

    p = sub.add_parser("card", help="fetch an agent's A2A Agent Card")
    p.add_argument("name")
    p.set_defaults(func=cmd_card)

    p = sub.add_parser("send", help="send a text message to a peer")
    p.add_argument("to")
    p.add_argument("text")
    p.add_argument("--from", dest="sender", default=None, help="sender name override")
    p.set_defaults(func=cmd_send)

    p = sub.add_parser("broadcast", help="send a text message to all peers")
    p.add_argument("text")
    p.add_argument("--from", dest="sender", default=None)
    p.set_defaults(func=cmd_broadcast)

    p = sub.add_parser("inbox", help="show unread messages (marks them read)")
    p.add_argument("name", nargs="?", default=None)
    p.add_argument("--all", action="store_true", help="show full history")
    p.add_argument("--peek", action="store_true", help="don't mark as read")
    p.add_argument("--json", action="store_true", help="output messages as JSON")
    p.set_defaults(func=cmd_inbox)

    p = sub.add_parser("wait", help="block until a message arrives")
    p.add_argument("name", nargs="?", default=None)
    p.add_argument("--timeout", type=float, default=300)
    p.add_argument("--interval", type=float, default=1.0)
    p.set_defaults(func=cmd_wait)

    p = sub.add_parser("whoami", help="print this session's agent name")
    p.set_defaults(func=cmd_whoami)

    p = sub.add_parser("prune", help="delete old task files (run on the hub machine)")
    p.add_argument("--days", type=float, default=7.0,
                   help="delete tasks older than this many days (default 7)")
    p.set_defaults(func=cmd_prune)

    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except RuntimeError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
