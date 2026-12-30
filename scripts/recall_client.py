"""Local-only, short-deadline client shared by hooks and explicit MCP hint calls."""

import json
import os
from pathlib import Path
import socket
import time


def socket_path():
    state = Path(
        os.environ.get("MEMORY_USE_STATE_DIR", Path.home() / ".local/state/memory-use")
    )
    return state / "recall" / "hint.sock"


def exchange(event, budget=0.012):
    """Do not start a process, open the index, or wait for indexing on a miss."""
    if os.environ.get("MEMORY_USE_RECALL_OFF"):
        return {}
    try:
        deadline = time.monotonic() + budget
        data = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode()
        if len(data) > 131072:
            return {}
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(budget)
            s.connect(str(socket_path()))
            s.sendall(data)
            s.shutdown(socket.SHUT_WR)
            buf = bytearray()
            while len(buf) < 4096:
                left = deadline - time.monotonic()
                if left <= 0:
                    return {}
                s.settimeout(left)
                part = s.recv(4096)
                if not part:
                    break
                buf.extend(part)
            return json.loads(buf) if buf and len(buf) < 4096 else {}
    except (AttributeError, OSError, ValueError, TypeError):
        return {}
