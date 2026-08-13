"""Minimal .env loader.

docker-compose reads .env via `env_file`, but running `python -m app.hello`
directly does not, which makes the local and container behaviour differ in a
way that is confusing exactly when you are debugging connectivity.

Real environment variables always win, so an injected secret is never
overwritten by a stale .env left on a box. Not a full dotenv implementation:
no interpolation, no `export` handling beyond stripping the keyword.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

log = logging.getLogger(__name__)

DEFAULT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"
)


def load_dotenv(path: Optional[str] = None) -> int:
    """Populate os.environ from `path`. Returns the number of vars set."""
    path = path or os.environ.get("DOTENV_PATH") or DEFAULT_PATH
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except FileNotFoundError:
        return 0
    except OSError as exc:
        log.warning("could not read %s: %s", path, exc)
        return 0

    count = 0
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if not key or key in os.environ:
            continue
        os.environ[key] = value
        count += 1
    return count
