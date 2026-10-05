"""Isolated admin workflow tests; run with --confcutdir=tests/admin_creator.

No Redis/Kafka services or application database are touched.
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
