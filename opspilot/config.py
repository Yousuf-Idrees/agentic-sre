"""Central settings, read once from the environment (docker-compose passes .env)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = os.getenv("OPSPILOT_VERSION", "0.3.0")

PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://prometheus:9090")
LOKI_URL = os.getenv("LOKI_URL", "http://loki:3100")
TEMPO_URL = os.getenv("TEMPO_URL", "http://tempo:3200")
FLAGD_FILE = Path(os.getenv("FLAGD_FILE", ROOT / "shop/flagd/demo.flagd.json"))
DOCKER_PROXY_URL = os.getenv("DOCKER_PROXY_URL", "http://docker-proxy:2375")
MCP_URL = os.getenv("MCP_URL", "http://mcp-ops:8100/mcp")

DATA_DIR = Path(os.getenv("OPSPILOT_DATA", ROOT / "data/runtime"))
KNOWLEDGE_DIR = Path(os.getenv("KNOWLEDGE_DIR", ROOT / "knowledge"))
PROMPTS_DIR = ROOT / "opspilot/agents/prompts"

TOOL_TIMEOUT_S = float(os.getenv("TOOL_TIMEOUT_S", "6"))
TOOL_RETRIES = int(os.getenv("TOOL_RETRIES", "2"))

DATA_DIR.mkdir(parents=True, exist_ok=True)
