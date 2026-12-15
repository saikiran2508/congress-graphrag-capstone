"""Signed openCypher client for the congress-graph Amazon Neptune cluster.

Author: Aditi Reddy Doma

The cluster has IAM authentication enabled, so every request is signed with
SigV4 using the caller's AWS credentials (the notebook's IAM role, or a Lambda
execution role). Run from inside the cluster's VPC: Neptune is
not reachable from the public internet.
"""
import json
import os
import time
import urllib.parse

import boto3
import requests
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

REGION = os.environ.get("AWS_REGION", "us-east-2")
NEPTUNE_HOST = os.environ.get(
    "NEPTUNE_HOST",
    "congress-graph.cluster-XXXXXXXXXXXX.us-east-2.neptune.amazonaws.com",  # placeholder: set NEPTUNE_HOST
)
ENDPOINT = f"https://{NEPTUNE_HOST}:8182/openCypher"


def run(query, params=None, timeout=120):
    """Run one openCypher query and return the JSON response."""
    body = urllib.parse.urlencode({"query": query, "parameters": json.dumps(params or {})})
    req = AWSRequest(
        method="POST",
        url=ENDPOINT,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    SigV4Auth(boto3.Session().get_credentials(), "neptune-db", REGION).add_auth(req)
    resp = requests.post(ENDPOINT, data=body, headers=dict(req.headers), timeout=timeout)
    if resp.status_code != 200:
        print(resp.status_code, resp.text[:500])
    resp.raise_for_status()
    return resp.json()


def run_retry(query, params=None, tries=5):
    """Retry transient Neptune errors (e.g. InternalFailureException on small instances)."""
    for attempt in range(tries):
        try:
            return run(query, params)
        except Exception as exc:  # noqa: BLE001 - surface any transient failure
            print(f"  retry {attempt + 1}/{tries}: {str(exc)[:80]}")
            time.sleep(3 * (attempt + 1))
    raise RuntimeError("Neptune batch failed after retries")


def status():
    """Quick health check."""
    return run("RETURN 1 AS ok")
