#!/usr/bin/env python3
"""UserPromptSubmit entry point: one interpreter, done or silent within three seconds.

It used to start a second Python as a supervised worker. Under heavy load that second startup alone
could take longer than Claude Code's five-second limit. Now memory_use runs in this process:
cmd_hook keeps its output back and exits quietly when its budget runs out, and the watchdog
below also covers a slow import."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import sys
import threading
import time

PROMPT_TIMEOUT = 3.0


def main():
    # Skip the release check even when called outside the packaged hook command.
    os.environ["MEMORY_USE_NO_UPDATE_CHECK"] = "1"
    started = time.monotonic()
    # Covers the import; from then on cmd_hook's own deadline, counted from `started`, holds back its output.
    watchdog = threading.Timer(PROMPT_TIMEOUT, os._exit, (0,))
    watchdog.daemon = True
    watchdog.start()
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        with redirect_stdout(io.StringIO()):  # nothing printed while importing reaches the host
            import memory_use
        watchdog.cancel()
        memory_use.AS_PROCESS = True
        memory_use.STARTED = started
        memory_use.main(["hook", "prompt"])
    except BaseException:  # fail open: a broken hook must never block the user's message
        pass
    finally:
        watchdog.cancel()
    return 0


if __name__ == "__main__":
    sys.exit(main())
