# Arquitetura e guia de demonstração

## Diagrama da implementação atual

```mermaid
flowchart LR
  Browser[Browser] -->|HTTP :8080| Nginx[Frontend Nginx]
  Browser -->|REST/JSON| AF[API África :8001]
  Browser -->|REST/JSON| AM[API América :8002]
  Browser -->|REST/JSON| EU[API Europa :8003]
  AF <-->|HTTP REST + JSON + HMAC| AM
  AM <-->|HTTP REST + JSON + HMAC| EU
  EU <-->|HTTP REST + JSON + HMAC| AF
  AF --> DBA[(PostgreSQL 16 África)]
  AM --> DBM[(PostgreSQL 16 América)]
  EU --> DBE[(PostgreSQL 16 Europa)]
  EU -->|JSON request| LEG[Gateway legado Java :8010]
  LEG -->|XML response| EU
```

Os serviços estão em containers e resolvem os nomes regionais através do DNS Docker. São três serviços regionais independentes, mas **não** três regiões físicas e **não** um cluster replicado de SGBD. O protocolo entre nós é HTTP dentro da rede Docker, sem TLS nesta versão.

## Fluxo local

```mermaid
sequenceDiagram
  actor Cliente
  participant API as Nó regional
  participant DB as PostgreSQL regional
  Cliente->>API: POST /api/transfers (JWT)
  API->>DB: valida saldo e regista transferência
  API->>DB: reserva valor e atualiza ledger
  API->>DB: credita destino local e conclui
  API-->>Cliente: COMPLETED
```

## Fluxo inter-regional e failover regional

```mermaid
sequenceDiagram
  actor Cliente
  participant EU as API Europa
  participant EUA as PostgreSQL Europa
  participant AF as API África
  participant AFA as PostgreSQL África
  Cliente->>EU: cria transferência com JWT
  EU->>EUA: regista e reserva fundos disponíveis
  EU->>AF: REST/JSON assinado (HMAC)
  alt África disponível
    AF->>AFA: verifica ID e credita uma vez
    AF-->>EU: confirmação
    EU->>EUA: debita e marca COMPLETED
  else África indisponível
    EU->>AM: persiste o valor em escrow com ID idempotente
    AM-->>EU: confirmação de persistência; origem debita e marca REROUTED
    loop workers periódicos
      AM->>AF: verifica saúde e entrega o crédito
      EU->>AM: consulta estado da entrega
    end
    AF->>AFA: crédito idempotente
    AM->>EU: confirma entrega
    EU->>EUA: marca COMPLETED
  end
```

## Máquina de estados

`CREATED → PENDING → PROCESSING → COMPLETED`

Se o destino estiver indisponível, a origem procura outra região ativa e persiste nela um crédito de escrow idempotente. Depois da confirmação de persistência, a transferência passa a `REROUTED`; o worker da região de failover entrega o crédito quando o destino recuperar, e o worker da origem atualiza a transferência para `COMPLETED`. Se nenhuma região secundária estiver ativa, a própria região de origem pode persistir o escrow. `FAILED` é reservado para rejeições definitivas, como dados inválidos. Estados não são alterados pelo frontend; o backend valida as transições.

## Observabilidade e demonstração de falha

O endpoint `GET /api/health` reporta o estado operacional. `GET /api/monitor/nodes` mede disponibilidade e latência. A secção **Nós** da interface permite ao Administrador Supremo controlar qualquer região. Este controlo marca o nó logicamente inativo sem parar o container.

Para demonstrar também uma falha de processo:

```bash
docker compose -f infrastructure/docker-compose.yml stop america
docker compose -f infrastructure/docker-compose.yml ps
docker compose -f infrastructure/docker-compose.yml start america
```

Uma transferência originada na Europa para África durante a indisponibilidade de África deve ficar `REROUTED` e protegida em América (ou em escrow na origem se as outras regiões também estiverem indisponíveis). Após reiniciar África, aguardar os workers e verificar `COMPLETED` no histórico. O mecanismo mantém a transferência disponível enquanto a região de origem e o respetivo PostgreSQL estiverem operacionais; não é possível garantir novas escritas se a própria origem e todas as alternativas estiverem indisponíveis.

## Segurança atualmente implementada

- PBKDF2-SHA256 para palavras-passe.
- JWT com HMAC-SHA256 e expiração.
- Autorização por papel no backend.
- HMAC-SHA256 no payload inter-regional.

**Não está implementado TLS/HTTPS.** Não apresentar HTTP interno como comunicação cifrada. Segredos na configuração são apenas de demonstração.

## DFS e armazenamento de dados: estado real

Os dados são persistidos em instâncias PostgreSQL 16 regionais independentes, cada uma com volume Docker próprio. As instâncias não estão replicadas. Não existe nesta versão NFS, GlusterFS ou HDFS, nem uma pasta de auditoria distribuída e partilhada. Para cumprir integralmente o requisito de DFS, configurar um sistema de ficheiros real, montar o armazenamento partilhado nos nós e demonstrar escrita num nó e leitura noutro.

## Referência teórica OMG/OMA

OMA definiu uma arquitetura de objetos distribuídos com ORB, interfaces e serviços de objetos para ocultar detalhes de localização e implementação. Os serviços Web atuais seguem uma motivação semelhante de interoperabilidade e separação por contratos, mas REST/JSON não é CORBA e esta implementação não contém ORB.
