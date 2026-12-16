"""Minimal newline-delimited MCP transport for explicitly invoked note tools."""
import contextlib
import io
import json
import sys


def tool(name, description, fields, read_only):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "additionalProperties": False,
                            "properties": {key: {"type": "string"} for key in fields}, "required": fields},
            "annotations": {"readOnlyHint": read_only, "openWorldHint": name == "memory_sync",
                            "destructiveHint": name == "memory_sync", "idempotentHint": read_only}}


TOOLS = [
    tool("memory_recall", "Find matching private notes locally.", ["query"], True),
    tool("memory_hint", "Short local advisory only. An empty result has no recommendation.", ["query"], True),
    tool("memory_read", "Read a repository-relative Markdown note.", ["path"], True),
    tool("memory_note", "Create a new note and commit locally. Autosync may later push it.", ["title", "body"], False),
    tool("memory_sync", "Sync the configured notes repository, including eligible settled edits.", [], False),
]


def call(mu, params):
    name, args = params.get("name"), params.get("arguments", {})
    spec = next((item for item in TOOLS if item["name"] == name), None)
    if (not spec or not isinstance(args, dict) or set(args) != set(spec["inputSchema"]["required"])
            or not all(isinstance(value, str) for value in args.values())):
        raise ValueError("invalid tool or arguments")
    if name == "memory_hint":
        import os
        from recall_client import exchange
        if not 0 < len(args["query"]) <= 1024:
            raise ValueError("invalid query")
        return exchange(dict(hook_event_name="hint", session_id=mu._hint_session,
                             prompt=args["query"], cwd=os.getcwd()))
    if name == "memory_recall":
        return mu.recall_notes(**args)
    if name == "memory_read":
        return mu.read_note(**args)
    if name == "memory_note":
        return mu.note_local(**args)
    ok, _ = mu.autosync_once(mu.need_repo())
    if not ok:
        raise ValueError("sync failed")
    return {"synced": True}


def serve(mu):
    import uuid
    mu._hint_session = uuid.uuid4().hex
    for raw in sys.stdin.buffer:
        response = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(raw)
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                raise ValueError()
            if "id" not in request:
                continue
            response["id"] = request["id"]
            method = request.get("method")
            params = request.get("params", {})
            if not isinstance(params, dict):
                raise ValueError()
            if method == "initialize":
                requested = params.get("protocolVersion")
                response["result"] = {
                    "protocolVersion": requested if requested in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25") else "2025-06-18",
                    "capabilities": {"tools": {}}, "serverInfo": {"name": "memory-use", "version": mu.VERSION}}
            elif method == "ping":
                response["result"] = {}
            elif method == "tools/list":
                response["result"] = {"tools": TOOLS}
            elif method == "tools/call":
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        value = call(mu, params)
                    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                    response["result"] = {"content": [{"type": "text", "text": text}]}
                except (Exception, SystemExit):
                    # Do not copy notes, process output or secrets into protocol errors.
                    response["result"] = {"isError": True, "content": [{"type": "text", "text":
                        "Operation failed. Check arguments and repository state before retrying."}]}
            else:
                response["error"] = {"code": -32601, "message": "Method not found"}
        except ValueError:
            response["error"] = {"code": -32600, "message": "Invalid request"}
        print(json.dumps(response), flush=True)
    return 0
