#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$PROJECT_DIR/infrastructure/docker-compose.yml"
declare -A PORTS=([africa]=8001 [america]=8002 [europe]=8003)

usage() {
    echo "Uso:"
    echo "  $0                         Menu interativo"
    echo "  $0 parar|ligar|estado africa|america|europe"
}

if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
    echo "Erro: Docker Engine e Docker Compose são necessários." >&2
    exit 1
fi
if ! docker info >/dev/null 2>&1; then
    echo "Erro: Docker não está ativo ou o utilizador não tem permissão." >&2
    exit 1
fi

action="${1:-}"
node="${2:-}"

if [[ -z "$action" ]]; then
    echo "Escolhe o nó:"
    select node in africa america europe; do
        [[ -n "${node:-}" ]] && break
        echo "Opção inválida."
    done
    echo "Escolhe a ação:"
    select action in parar ligar estado; do
        [[ -n "${action:-}" ]] && break
        echo "Opção inválida."
    done
elif [[ $# -ne 2 ]]; then
    usage >&2
    exit 2
fi

case "$action" in
    parar|ligar|estado) ;;
    *) usage >&2; exit 2 ;;
esac
case "$node" in
    africa|america|europe) ;;
    *) usage >&2; exit 2 ;;
esac

if [[ "$action" == "parar" ]]; then
    docker compose -f "$COMPOSE_FILE" stop "$node"
    echo "Nó $node parado. Os dados permanecem no volume persistente."
    echo "O dashboard deve assinalar o nó como INACTIVE."
    exit 0
fi

if [[ "$action" == "ligar" ]]; then
    docker compose -f "$COMPOSE_FILE" start "$node"
    port="${PORTS[$node]}"
    printf 'A aguardar o arranque de %s' "$node"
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
        docker compose -f "$COMPOSE_FILE" logs --tail=40 "$node" >&2
        exit 1
    fi

    service_secret="${SERVICE_SECRET:-regional-hmac-secret-change-in-production}"
    curl --silent --show-error --fail --max-time 3 \
        -X POST "http://127.0.0.1:${port}/api/admin/nodes/self/active" \
        -H "X-Service-Secret: ${service_secret}" \
        -H 'Content-Type: application/json' \
        -d '{"active":true}' >/dev/null

    printf 'A aguardar a recuperação de %s' "$node"
    for _ in $(seq 1 60); do
        if curl --silent --fail --max-time 2 "http://127.0.0.1:${port}/api/health" >/dev/null; then
            echo
            echo "Nó $node ativo. Os valores encaminhados por failover serão entregues automaticamente."
            exit 0
        fi
        printf '.'
        sleep 2
    done
    echo >&2
    echo "Erro: nó $node não ficou saudável. Últimos logs:" >&2
    docker compose -f "$COMPOSE_FILE" logs --tail=40 "$node" >&2
    exit 1
fi

echo "Estado Docker do nó $node:"
docker compose -f "$COMPOSE_FILE" ps "$node"
port="${PORTS[$node]}"
if curl --silent --fail --max-time 2 "http://127.0.0.1:${port}/api/health"; then
    echo
else
    echo "Health check indisponível: nó parado ou não saudável."
fi
