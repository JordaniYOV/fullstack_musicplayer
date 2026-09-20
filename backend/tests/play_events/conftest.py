"""Isolated tests for the Kafka-first play-event path.

These deliberately do not import ``tests.conftest``: that module provisions
Redis and truncates the application's normal test database.  Run this suite
with ``--confcutdir=tests/play_events``.
"""
from __future__ import annotations

import sys
from pathlib import Path


BACKEND = Path(__file__).resolve().parents[2]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
