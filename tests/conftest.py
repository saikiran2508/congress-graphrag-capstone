"""Shared pytest setup.

The project scripts are plain modules (not a package), so the folders that hold them are
added to ``sys.path`` here. ``pyproject.toml`` does the same through ``pythonpath``; this file
keeps ``pytest`` working when run without it. No test needs AWS, Neptune or an API key.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for sub in ("src", "ingestion", os.path.join("backend", "sponsor_bills")):
    path = os.path.join(ROOT, sub)
    if path not in sys.path:
        sys.path.insert(0, path)

# boto3 needs a region to build clients at import time (sponsor_bills.py); no calls are made.
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-2")
