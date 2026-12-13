# Global Scale Bank — protótipo académico

Sistema bancário distribuído demonstrativo para a disciplina de **Sistemas Distribuídos e Paralelos**. Inclui três serviços regionais autónomos (África, América e Europa), API REST, interface Web e processamento de transferências locais e inter-regionais.

> **Âmbito:** protótipo académico, não adequado a operações bancárias reais. A documentação distingue funcionalidades demonstradas de requisitos do enunciado que ainda não estão implementados.

## Executar em Ubuntu

Requisitos: Docker Engine e Docker Compose.

Para substituir a palavra-passe de demonstração do PostgreSQL, copia `.env.example` para `.env` e define `POSTGRES_PASSWORD` antes do primeiro arranque. A alteração da variável não muda a palavra-passe de um volume PostgreSQL que já tenha sido inicializado.

Arranque simples (inicia os containers, reativa os três nós, lista os endereços IPv4 disponíveis e abre o navegador):

```bash
./iniciar_demo.sh
```

Para fazer o arranque e executar também os testes automáticos de transferência:

```bash
./iniciar_demo.sh --test
```

O script mantém os serviços ligados depois de terminar. Para os parar, usa o comando indicado no final da saída.

O endereço IP é detetado novamente em cada execução. Se mudares de Wi-Fi/rede, volta a executar o script e usa o endereço correspondente à rede atual. Para abrir a interface a partir de outro dispositivo, ambos devem conseguir comunicar na rede e o firewall do computador deve permitir a porta TCP `8080`. Não é necessário expor as portas dos nós (`8001`–`8003`) ao telefone: a interface encaminha as chamadas pelo proxy na porta `8080`. Não exponhas esta demonstração HTTP a redes públicas.

### Derrubar ou reativar um nó à escolha

Menu interativo:

```bash
./gerir_nos.sh
```

Ou seleciona diretamente ação e nó:

```bash
./gerir_nos.sh parar america
./gerir_nos.sh estado america
./gerir_nos.sh ligar america
```

Os nomes válidos são `africa`, `america` e `europe`; as ações são `parar`, `ligar` e `estado`. `parar` interrompe realmente o container do nó. Os dados ficam no volume regional. Se o destino estiver indisponível, a operação é guardada numa região ativa de failover (ou, se as restantes estiverem indisponíveis, na região de origem) e encaminhada automaticamente para o destino quando este recuperar. O estado `REROUTED` indica que o valor está protegido e aguarda entrega final; não é uma transferência concluída. Para esta simulação, usa preferencialmente o script, em vez de desligar o nó pelo dashboard, para poder parar e iniciar o processo/container real.

Também é possível iniciar os containers manualmente:

```bash
docker compose -f infrastructure/docker-compose.yml up --build -d
docker compose -f infrastructure/docker-compose.yml ps
```

Interface: http://localhost:8080

### Aceder pelo telemóvel na mesma rede Wi-Fi

O endereço LAN atual deste computador é **http://192.168.10.34:8080**. Liga o telefone à mesma rede Wi-Fi e abre esse endereço no navegador. A interface e as APIs passam pela porta `8080`; o proxy atualiza a resolução DNS dos containers para não encaminhar pedidos a endereços Docker antigos quando um nó reinicia.

No ecrã, entra como cliente Europa (`eu.client@bank.local`, `Demo@123`), abre **Transferência**, escolhe África ou América, indica um valor e envia. A API passa pelo mesmo endereço e porta `8080`, evitando exigir acesso do telefone às portas regionais. O ecrã mostra o resultado e abre **Histórico**, onde cada operação indica o destino final e, quando houve failover, a região de apoio usada. Abre **Nós** para confirmar os três estados. A monitorização está disponível ao cliente; apenas o Administrador Supremo pode derrubar/reativar nós.

Se o telefone não abrir o endereço, confirma que ambos estão na mesma Wi-Fi (não rede de convidados) e que o firewall do Ubuntu permite a porta `8080`. O endereço pode mudar quando o computador volta a ligar à rede; nesse caso consulta `hostname -I` no Ubuntu. Esta demonstração usa HTTP e deve ficar apenas numa rede local de confiança.

| Componente | Endereço local | Porta interna |
|---|---:|---:|
| API África | http://localhost:8001 | 8001 |
| API América | http://localhost:8002 | 8001 |
| API Europa | http://localhost:8003 | 8001 |
| Gateway legado Java | http://localhost:8010 | 8010 |
| Interface Web | http://localhost:8080 | 80 |

O DNS do Docker Compose resolve `africa`, `america`, `europe` e `postgres-{região}` entre containers. Cada serviço regional usa uma instância PostgreSQL 16 própria, com volume persistente separado. Os volumes SQLite antigos são mantidos apenas para importação dos dados legados.

## Contas de demonstração

Todas usam a palavra-passe `Demo@123`.

| Perfil | Email |
|---|---|
| Administrador Supremo | `admin@bank.local` |
| Cliente Europa | `eu.client@bank.local` |
| Cliente África | `af.client@bank.local` |
| Cliente América | `am.client@bank.local` |
| Administrador regional | `admin.africa@bank.local`, `admin.america@bank.local` ou `admin.europe@bank.local` |

Contas: Europa `EU-100001`, África `AF-100001`, América `AM-100001`.

## Demonstração prática

1. Abra http://localhost:8080 e entre como `admin@bank.local`.
2. Em **Nós**, observe o estado e a latência. Use **Derrubar** ou **Reativar** no cartão da região pretendida.
3. Saia e entre como cliente da Europa (`eu.client@bank.local`).
4. Em **Transferência**, envie para `AF-100001` ou `AM-100001`, escolhendo a região correspondente. Consulte o resultado em **Histórico**.
5. Para demonstrar tolerância à falha, derrube a região de destino antes de transferir. A operação fica `REROUTED` depois de o valor ser persistido numa região de failover ativa. Reative o destino; o worker entrega o crédito nessa região e atualiza o estado para `COMPLETED`.

Os botões administrativos simulam indisponibilidade lógica do nó: o serviço e o processo continuam ligados, mas o heartbeat de saúde reporta `INACTIVE` e as operações destinadas a esse nó não são aceites. Para demonstrar uma falha de processo/container real, também se pode usar `docker compose stop america` e `docker compose start america`.

### Transferência manual por API (opcional)

```bash
TOKEN=$(curl -fsS -X POST http://localhost:8003/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"eu.client@bank.local","password":"Demo@123"}' |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')

curl -s -X POST http://localhost:8003/api/transfers \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"source_account\":\"EU-100001\",\"destination_account\":\"AF-100001\",\"destination_region\":\"africa\",\"amount\":5.00,\"description\":\"Demonstração\",\"idempotency_key\":\"teste-$(date +%s)\"}"
```

### Testes automatizados incluídos

```bash
tests/integration.sh
```

O script verifica transferência local, repetição idempotente, transferência inter-regional, encaminhamento para uma região de failover e entrega após recuperação do destino. Gera uma chave nova por execução, por isso pode ser repetido sem reiniciar as bases de demonstração.

Ver logs e parar:

```bash
docker compose -f infrastructure/docker-compose.yml logs -f europe
docker compose -f infrastructure/docker-compose.yml down
```

## Arquitetura e decisões

O backend principal é Python/FastAPI, com endpoints REST/JSON. Cada serviço regional usa uma instância PostgreSQL 16 própria, com base e volume persistentes independentes. Os três PostgreSQL são fragmentos regionais autónomos (não replicados entre si); os dados da Europa ficam no PostgreSQL europeu e assim por diante. O endereço dos serviços é resolvido pelo DNS interno do Compose. Mensagens inter-regionais usam HMAC-SHA256. Transferências usam uma Saga simplificada: reserva de fundos na origem, confirmação idempotente no destino e conclusão no nó de origem. Se o destino estiver indisponível, um registo de escrow durável é criado numa região de failover ativa; após a recuperação do destino, o worker entrega o crédito e reconcilia a transferência.

O encaminhamento continua possível enquanto o nó de origem e o seu PostgreSQL estiverem operacionais: se nenhuma outra região estiver ativa, o escrow é persistido na origem. Se a origem e todas as alternativas/armazenamentos estiverem indisponíveis, não há como aceitar ou persistir uma nova transferência; não se promete disponibilidade quando nenhum nó alcançável pode gravar os dados.

O módulo legado é um serviço separado escrito em **Java**, demonstrando heterogeneidade. `GET /legacy/partner-status` responde em JSON e `POST /legacy/validate` recebe JSON e responde em XML:

```bash
curl http://localhost:8010/legacy/partner-status
curl -i -X POST http://localhost:8010/legacy/validate \
  -H 'Content-Type: application/json' \
  -d '{"reference":"ref-demo","amount_cents":500}'
```

Diagramas e fluxo de transações: [`docs/architecture.md`](docs/architecture.md). Resultados e limitações: [`REPORT.md`](REPORT.md).

## Conformidade com as expectativas do enunciado

**Demonstrável nesta versão:** containers e DNS Docker; API REST; três serviços com instâncias PostgreSQL e fragmentação regional; transferências e Saga simplificada; indisponibilidade lógica e recuperação; módulo legado Java com troca JSON/XML; JWT, controlo por papel, hash de palavras-passe e integridade HMAC.

**Ainda não implementado e não deve ser apresentado como concluído:** DFS NFS/GlusterFS/HDFS; replicação automática entre instâncias PostgreSQL; TLS/HTTPS entre serviços e base de dados. A fragmentação desta demonstração é feita por região em instâncias PostgreSQL independentes, não por uma extensão de sharding nem por cluster com failover. A rede de demonstração usa HTTP interno Docker. Ver [`REPORT.md`](REPORT.md) antes da defesa.

As chaves e palavras-passe do Compose são valores demonstrativos. Não exponha os serviços à Internet nem use dados reais.
