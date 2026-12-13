#!/bin/bash
set -e
base_eu=http://localhost:8080/regional/europe
project_dir="$(cd -- "$(dirname -- "$0")/.." && pwd)"
compose_file="$project_dir/infrastructure/docker-compose.yml"
run_id="$(date +%s%N)"
restore_africa() {
    docker compose -f "$compose_file" start africa >/dev/null 2>&1 || true
}
trap restore_africa EXIT

EU=$(curl -fsS -X POST "$base_eu/api/auth/login" -H 'Content-Type: application/json' -d '{"email":"eu.client@bank.local","password":"Demo@123"}')
TOKEN=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])' <<<"$EU")
AF=$(curl -fsS -X POST http://localhost:8080/regional/africa/api/auth/login -H 'Content-Type: application/json' -d '{"email":"af.client@bank.local","password":"Demo@123"}')
AF_TOKEN=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])' <<<"$AF")

LOCAL=$(curl -fsS -X POST "$base_eu/api/transfers" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d "{\"source_account\":\"EU-100001\",\"destination_account\":\"EU-100001\",\"destination_region\":\"europe\",\"amount\":1.25,\"description\":\"Teste local\",\"idempotency_key\":\"integration-local-$run_id\"}")
LOCAL_STATE=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["state"])' <<<"$LOCAL")
test "$LOCAL_STATE" = COMPLETED
echo "LOCAL=$LOCAL_STATE"
LOCAL_RETRY=$(curl -fsS -X POST "$base_eu/api/transfers" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d "{\"source_account\":\"EU-100001\",\"destination_account\":\"EU-100001\",\"destination_region\":\"europe\",\"amount\":1.25,\"description\":\"Teste local\",\"idempotency_key\":\"integration-local-$run_id\"}")
LOCAL_ID=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])' <<<"$LOCAL")
RETRY_ID=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])' <<<"$LOCAL_RETRY")
test "$LOCAL_ID" = "$RETRY_ID"
echo "IDEMPOTENCY=OK"

INTER=$(curl -fsS -X POST "$base_eu/api/transfers" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d "{\"source_account\":\"EU-100001\",\"destination_account\":\"AF-100001\",\"destination_region\":\"africa\",\"amount\":1.25,\"description\":\"Teste inter-regional\",\"idempotency_key\":\"integration-inter-$run_id\"}")
INTER_STATE=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["state"])' <<<"$INTER")
test "$INTER_STATE" = COMPLETED
echo "INTER=$INTER_STATE"
AF_BEFORE=$(curl -fsS http://localhost:8080/regional/africa/api/accounts -H "Authorization: Bearer $AF_TOKEN" | python3 -c 'import json,sys;print(json.load(sys.stdin)[0]["balance_cents"])')

docker compose -f "$compose_file" stop africa >/dev/null
REROUTED=$(curl -fsS -X POST "$base_eu/api/transfers" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d "{\"source_account\":\"EU-100001\",\"destination_account\":\"AF-100001\",\"destination_region\":\"africa\",\"amount\":1.25,\"description\":\"Teste de failover regional\",\"idempotency_key\":\"integration-failover-$run_id\"}")
REROUTED_STATE=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["state"])' <<<"$REROUTED")
test "$REROUTED_STATE" = REROUTED
FAILOVER_REGION=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["failover_region"])' <<<"$REROUTED")
test "$FAILOVER_REGION" = america
echo "FAILOVER=$REROUTED_STATE"
echo "FAILOVER_REGION=$FAILOVER_REGION"

TRANSFER_ID=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])' <<<"$REROUTED")
HOLD=$(curl -fsS "http://localhost:8002/api/inter-region/failover/$TRANSFER_ID" -H "X-Service-Secret: ${SERVICE_SECRET:-regional-hmac-secret-change-in-production}")
HOLD_STATE=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["status"])' <<<"$HOLD")
test "$HOLD_STATE" = HELD
echo "HOLD=$HOLD_STATE"

docker compose -f "$compose_file" start africa >/dev/null
for _ in $(seq 1 20); do
    RESULT=$(curl -fsS "$base_eu/api/transfers" -H "Authorization: Bearer $TOKEN")
    RECOVERY_STATE=$(python3 -c 'import json,sys; print(next(x["state"] for x in json.load(sys.stdin) if x["idempotency_key"]==sys.argv[1]))' "integration-failover-$run_id" <<<"$RESULT")
    test "$RECOVERY_STATE" = COMPLETED && break
    sleep 1
done
test "$RECOVERY_STATE" = COMPLETED
echo "RECOVERY=$RECOVERY_STATE"
HISTORY_REGION=$(python3 -c 'import json,sys; print(next(x["failover_region"] for x in json.load(sys.stdin) if x["idempotency_key"]==sys.argv[1]))' "integration-failover-$run_id" <<<"$RESULT")
test "$HISTORY_REGION" = america
echo "HISTORY_REGION=$HISTORY_REGION"
DELIVERY=$(curl -fsS "http://localhost:8002/api/inter-region/failover/$TRANSFER_ID" -H "X-Service-Secret: ${SERVICE_SECRET:-regional-hmac-secret-change-in-production}")
DELIVERY_STATE=$(python3 -c 'import json,sys;print(json.load(sys.stdin)["status"])' <<<"$DELIVERY")
test "$DELIVERY_STATE" = DELIVERED
AF_AFTER=$(curl -fsS http://localhost:8080/regional/africa/api/accounts -H "Authorization: Bearer $AF_TOKEN" | python3 -c 'import json,sys;print(json.load(sys.stdin)[0]["balance_cents"])')
test "$((AF_AFTER - AF_BEFORE))" -eq 125
echo "NO_DUPLICATE=OK"
