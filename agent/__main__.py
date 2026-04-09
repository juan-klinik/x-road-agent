"""Module entry point: ``python -m agent``."""
from __future__ import annotations

import asyncio
import sys

from agent.main import main


def run() -> None:
    sys.exit(asyncio.run(main()))


if __name__ == "__main__":
    run()
