"""HMAC approval tokens shared by the agent (minting) and mcp-ops (verifying)."""
import hashlib
import hmac
import json


def sign(tool: str, args: dict, approval_id: str, key: str) -> str:
    msg = f"{tool}|{json.dumps(args, sort_keys=True)}|{approval_id}".encode()
    return hmac.new(key.encode(), msg, hashlib.sha256).hexdigest()
