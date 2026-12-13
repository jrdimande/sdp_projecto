#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$PROJECT_DIR/infrastructure/docker-compose.yml"
RUN_TESTS=false

if [[ "${1:-}" == "--test" ]]; then
    RUN_TESTS=true
elif [[ $# -gt 0 ]]; then
    echo "Uso: $0 [--test]" >&2
    exit 2
fi

if ! command -v docker >/dev/null 2>&1; then
    echo "Erro: Docker não está instalado ou não está no PATH." >&2
    exit 1
fi
if ! command -v curl >/dev/null 2>&1; then
    echo "Erro: curl é necessário para verificar a saúde dos nós." >&2
    exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
    echo "Erro: Docker Compose (plugin 'docker compose') não está disponível." >&2
    exit 1
fi

if ! docker info >/dev/null 2>&1; then
    echo "Erro: o serviço Docker não está ativo ou o utilizador não tem permissão." >&2
    echo "Inicia o Docker e tenta novamente." >&2
    exit 1
fi

echo "A iniciar os três nós regionais, o frontend e o gateway legado..."
docker compose -f "$COMPOSE_FILE" up --build -d

SERVICE_SECRET="${SERVICE_SECRET:-regional-hmac-secret-change-in-production}"
declare -a NODES=("África:8001" "América:8002" "Europa:8003")

for item in "${NODES[@]}"; do
    node="${item%%:*}"
    port="${item##*:}"
    printf 'A aguardar o arranque do serviço %s' "$node"
    started=false
    for _ in $(seq 1 60); do
        if curl --silent --output /dev/null --max-time 2 "http://127.0.0.1:${port}/api/health"; then
            started=true
            break
        fi
        printf '.'
        sleep 2
    done
    echo
    if [[ "$started" != true ]]; then
        echo "Erro: serviço de $node não iniciou na porta $port." >&2
        docker compose -f "$COMPOSE_FILE" logs --tail=40
        exit 1
    fi
    curl --silent --show-error --max-time 3 \
        -X POST "http://127.0.0.1:${port}/api/admin/nodes/self/active" \
        -H "X-Service-Secret: ${SERVICE_SECRET}" \
        -H 'Content-Type: application/json' \
        -d '{"active":true}' >/dev/null
done

for item in "${NODES[@]}"; do
    node="${item%%:*}"
    port="${item##*:}"
    url="http://127.0.0.1:${port}/api/health"
    printf 'A aguardar pelo nó %s' "$node"
    ready=false
    for _ in $(seq 1 60); do
        if curl --silent --fail --max-time 2 "$url" >/dev/null; then
            ready=true
            break
        fi
        printf '.'
        sleep 2
    done
    echo
    if [[ "$ready" != true ]]; then
        echo "Erro: nó $node não ficou saudável. Últimos logs:" >&2
        docker compose -f "$COMPOSE_FILE" logs --tail=40
        exit 1
    fi
done

declare -a LAN_IPS=()
while IFS= read -r address; do
    [[ -n "$address" ]] && LAN_IPS+=("$address")
done < <(ip -o -4 addr show scope global 2>/dev/null | awk '$2 !~ /^(docker|br-|veth)/ {sub(/\/.*/, "", $4); print $4}')
if [[ ${#LAN_IPS[@]} -eq 0 ]]; then
    LAN_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1; i<=NF; i++) if ($i == "src") {print $(i+1); exit}}')"
    [[ -n "$LAN_IP" ]] && LAN_IPS+=("$LAN_IP")
fi
if [[ ${#LAN_IPS[@]} -eq 0 ]]; then
    LAN_IPS+=("127.0.0.1")
fi
WEB_URL="http://${LAN_IPS[0]}:8080"

echo
echo "Todos os nós estão ativos."
echo "Endereços da interface (usa o que for acessível na tua rede):"
for LAN_IP in "${LAN_IPS[@]}"; do
    echo "  http://${LAN_IP}:8080"
done
echo
echo "Acesso de demonstração:"
echo "  Administrador Supremo: admin@bank.local / Demo@123"
echo "  Cliente Europa:        eu.client@bank.local / Demo@123"
echo "  Cliente África:        af.client@bank.local / Demo@123"
echo "  Cliente América:       am.client@bank.local / Demo@123"
echo
echo "Contas: Europa EU-100001 | África AF-100001 | América AM-100001"
echo "Na interface, abre Transferência para testar e Histórico para ver o resultado."
echo "Em Nós, consulta a disponibilidade; o Administrador Supremo pode simular falhas."
echo "Para parar/ligar um container regional: ./gerir_nos.sh"
echo
echo "Para parar os serviços: docker compose -f \"$COMPOSE_FILE\" down"

if [[ "$RUN_TESTS" == true ]]; then
    echo
    echo "A executar os testes de transferência..."
    "$PROJECT_DIR/tests/integration.sh"
fi

if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$WEB_URL" >/dev/null 2>&1 || true
fi
