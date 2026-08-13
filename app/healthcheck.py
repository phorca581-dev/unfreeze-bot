"""Container HEALTHCHECK: is the polling loop still alive?

There is no HTTP port to probe, so liveness is the age of the heartbeat file
that the bot refreshes from inside the event loop. Writer and reader both live
here, and neither pulls in telegram or sqlalchemy — the health probe must not
be able to fail for a reason unrelated to health.

Exit 0 = healthy, 1 = unhealthy.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time


def touch_heartbeat(path: str) -> None:
    """Atomically refresh the heartbeat file, so a probe never reads a partial
    write or a file that briefly does not exist."""
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".hb-")
    try:
        os.write(fd, b"ok\n")
        os.close(fd)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main() -> int:
    path = os.environ.get("HEARTBEAT_PATH", "/tmp/unfreeze-bot.heartbeat")
    try:
        max_age = int(os.environ.get("HEARTBEAT_MAX_AGE", "90"))
    except ValueError:
        max_age = 90

    try:
        age = time.time() - os.stat(path).st_mtime
    except FileNotFoundError:
        print("unhealthy: no heartbeat at {}".format(path))
        return 1
    except OSError as exc:
        print("unhealthy: cannot stat {}: {}".format(path, exc))
        return 1

    if age > max_age:
        print("unhealthy: heartbeat is {:.0f}s old (max {}s)".format(age, max_age))
        return 1

    print("healthy: heartbeat {:.0f}s old".format(age))
    return 0


if __name__ == "__main__":
    sys.exit(main())
