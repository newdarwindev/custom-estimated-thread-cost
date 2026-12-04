#!/usr/bin/env python3
"""Plugin entrypoint; runs directly from a checkout without installation."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from codex_thread_cost.server import main

main()
