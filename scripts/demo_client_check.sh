#!/usr/bin/env bash
#
# Validate local client-demo readiness before rehearsal.

set -euo pipefail

# lib.sh also picks up API_PORT from the repository .env when the environment lacks it
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

API_URL="${API_URL:-http://localhost:${API_PORT:-8000}}"
API_URL="${API_URL%/}"
API_KEY="${API_KEY:-}"

HEALTH_JSON="/tmp/adaptive_kg_demo_health.json"
GRAPH_JSON="/tmp/adaptive_kg_demo_graph_stats.json"
PROFILE_JSON="/tmp/adaptive_kg_demo_profile.json"
STATUS_JSON="/tmp/adaptive_kg_demo_status.json"
STATUS_PRETTY_JSON="/tmp/adaptive_kg_demo_status.pretty.json"

echo "== Client demo check =="

fail() {
    echo "ERROR: $1" >&2
    exit 1
}

pass() {
    echo "OK: $1"
}

require_command() {
    if ! command -v "$1" > /dev/null 2>&1; then
        fail "Missing required command: $1"
    fi
}

# May stay empty: expand it as ${auth_headers[@]+"${auth_headers[@]}"} (bash 3.2 + set -u).
# scripts/demo_content_check.py reads API_KEY from the environment itself.
auth_headers=()
if [ -n "$API_KEY" ]; then
    auth_headers+=(-H "X-API-Key: $API_KEY")
fi

require_command curl
require_command poetry
require_command node

# Node must satisfy frontend/package.json engines.node (npm uses engine-strict)
poetry run python scripts/stack_check.py node || fail "Node $(node --version) cannot run the frontend"
pass "Node version is demo-compatible: $(node --version)"

bash scripts/doctor.sh

echo "Checking API readiness..."
# No -f: a 503 body says why (a store is down, or the hosted model's key or model is
# missing or rejected), and the check below prints it.
curl -s --max-time 30 "$API_URL/health/ready" > "$HEALTH_JSON" \
    || fail "API readiness failed at $API_URL/health/ready"
poetry run python - "$HEALTH_JSON" <<'PY'
import json
import sys

try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
except ValueError:
    raise SystemExit("API readiness did not answer with JSON") from None
status = data.get("status")
services = data.get("services", {})
errors = [
    f"{name}: {service.get('message') or 'error'}" for name, service in services.items()
    if isinstance(service, dict) and service.get("status") == "error"
]
if status not in {"healthy", "degraded"} or errors:
    raise SystemExit(f"API readiness is not acceptable: status={status}, errors={errors}")
PY
pass "API readiness endpoint is healthy/degraded without service errors"

echo "Checking US History graph stats..."
curl -sf --max-time 30 "$API_URL/api/v1/graph/stats?subject=us_history" > "$GRAPH_JSON" \
    || fail "Graph stats endpoint failed"
poetry run python - "$GRAPH_JSON" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
concept_count = int(data.get("concept_count") or data.get("Concept_count") or 0)
relationship_count = int(data.get("relationship_count") or 0)
if concept_count <= 0:
    raise SystemExit(f"Graph has no indexed concepts: concept_count={concept_count}")
if relationship_count <= 0:
    raise SystemExit(f"Graph has no relationships: relationship_count={relationship_count}")
PY
pass "US History graph has concepts and relationships"

echo "Checking protected synthetic student profile..."
curl -sf --max-time 30 ${auth_headers[@]+"${auth_headers[@]}"} "$API_URL/api/v1/student/profile" > "$PROFILE_JSON" \
    || fail "Student profile endpoint failed. If API_KEY is configured, export API_KEY before running this check."
poetry run python - "$PROFILE_JSON" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
if data.get("student_id") != "default":
    raise SystemExit(f"Unexpected student profile: {data.get('student_id')}")
if not isinstance(data.get("mastery_levels"), dict):
    raise SystemExit("Student profile is missing mastery_levels")
PY
pass "Protected student profile is reachable"

# What the scripted answers say, not only their shape (#361): every chat question, chat
# starter and quiz topic in docs/demo/scripted_questions.yaml, with the rules listed there
echo "Checking the scripted chat questions, chat starters and quiz topics..."
poetry run python scripts/demo_content_check.py --api-url "$API_URL" \
    || fail "The scripted demo content check failed (see above; the questions and rules are in docs/demo/scripted_questions.yaml)"
pass "Scripted chat questions, chat starters and quiz topics pass the content rules"

echo "Checking demo readiness endpoint..."
curl -sf --max-time 30 "$API_URL/api/v1/demo/status" > "$STATUS_JSON" \
    || fail "Demo readiness endpoint failed"
poetry run python -m json.tool "$STATUS_JSON" > "$STATUS_PRETTY_JSON"
cat "$STATUS_PRETTY_JSON"

echo "Checking latest eval gate..."
poetry run python scripts/check_demo_eval.py

poetry run python - "$STATUS_JSON" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
if data.get("status") != "ready":
    actions = data.get("next_actions") or []
    detail = "; ".join(actions) if actions else "No next_actions returned"
    raise SystemExit(f"Demo status is not ready: {data.get('status')}. {detail}")
PY
pass "Demo readiness endpoint reports ready"

echo "Client demo check passed."
