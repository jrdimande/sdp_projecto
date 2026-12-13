# Relatório técnico — Global Scale Bank

## 1. Objetivo

Construir um protótipo académico que demonstre conceitos de sistemas distribuídos através de três nós regionais, comunicação por serviços Web, transferências financeiras resilientes e integração de um serviço legado.

## 2. Arquitetura implementada

- **API principal:** Python 3, FastAPI e REST/JSON.
- **Nós regionais:** três containers independentes para África, América e Europa.
- **Persistência regional:** uma instância PostgreSQL 16, uma base `bank` e um volume Docker por região.
- **Endereçamento:** DNS privado fornecido pelo Docker Compose.
- **Frontend:** HTML, CSS e JavaScript servido por Nginx.
- **Integração heterogénea:** gateway legado separado, implementado em Java; troca JSON/XML.
- **Comunicação regional:** HTTP interno Docker, payload JSON e assinatura HMAC-SHA256.

## Persistência e migração de dados

Cada nó de aplicação liga-se a uma instância PostgreSQL própria (`postgres-africa`, `postgres-america`, `postgres-europe`). Cada instância contém a base `bank` e persiste num volume Docker `*_pgdata`; os dados não são replicados automaticamente entre as regiões.

Na atualização do protótipo, os dados das bases SQLite que já existiam foram importados para as instâncias PostgreSQL correspondentes. A aplicação preserva os volumes SQLite antigos e só tenta importá-los quando a base PostgreSQL da região ainda está vazia. A importação não apaga os dados de origem. Testes de contagem confirmaram que utilizadores, contas, transferências e ledger existentes foram preservados; as contagens PostgreSQL podem ser superiores devido a operações criadas nos testes subsequentes.

Esta arquitetura demonstra fragmentação por região com PostgreSQL, mas **não** é replicação PostgreSQL, sharding automático nem cluster com failover. A perda da instância PostgreSQL de uma região interromperia a persistência desse nó.

## 3. Processamento de transferências

O protocolo implementado é uma **Saga simplificada**, não 2PC. A origem valida a conta e o saldo disponível, reserva o valor e regista a operação. O destino processa a mensagem de forma idempotente e regista o crédito no seu ledger. Após confirmação do destino, a origem conclui a operação. Se o destino estiver indisponível, a origem seleciona uma região ativa de failover e persiste nela um crédito de escrow idempotente. Após confirmar que o escrow foi guardado, a origem debita o valor e marca a operação `REROUTED`. Um worker na região de failover entrega o crédito ao destino quando este recuperar; o worker da origem confirma então `COMPLETED`. Se nenhuma região secundária estiver ativa, a origem mantém o escrow localmente.

Estados possíveis: `CREATED`, `PENDING`, `PROCESSING`, `REROUTED`, `COMPLETED`, `FAILED` e `REVERSED`. `REROUTED` significa que o valor está debitado na origem e protegido no escrow, mas aguarda entrega ao destino; não significa que a entrega final terminou. O backend controla as transições. A reserva reduz o saldo disponível antes de haver confirmação do escrow ou do destino.

Esta continuidade pressupõe que a região de origem e o respetivo PostgreSQL continuam operacionais. Uma indisponibilidade simultânea da origem e de todas as regiões de failover impede novas escritas; nenhuma solução distribuída pode garantir transferências sem uma região e armazenamento alcançáveis.

## 4. Segurança implementada

- Palavras-passe com PBKDF2-SHA256, salt aleatório e 120 000 iterações.
- JWT assinado com HMAC-SHA256 e expiração.
- Verificação de papel e região em endpoints do backend.
- Assinatura HMAC-SHA256 para autenticar e proteger a integridade de mensagens inter-regionais.
- Consultas PostgreSQL parametrizadas.

## 5. Interoperabilidade

O serviço principal Python comunica com um gateway independente escrito em Java. O gateway disponibiliza `GET /legacy/partner-status` em JSON e `POST /legacy/validate`, que recebe JSON e devolve XML. Isto demonstra interoperabilidade entre linguagens e formatos. O gateway é demonstrativo e não participa no movimento financeiro.

## 6. Testes realizados

Executado com Docker Compose:

- PostgreSQL 16.16 iniciado para as três regiões; utilizadores, contas, transferências e ledger SQLite migrados para PostgreSQL sem registos antigos em falta.
- Inicialização dos containers regionais e frontend.
- Login e autenticação.
- Transferência local concluída.
- Transferência Europa–África concluída com ambos os serviços disponíveis.
- Paragem real do container de destino: transferência encaminhada para escrow em América e marcada `REROUTED`.
- Reativação do destino: worker da região de failover entregou o crédito idempotentemente e a origem atualizou a operação para `COMPLETED`.
- A conta de destino recebeu exatamente o valor uma vez; o worker da origem confirmou o estado `DELIVERED` no escrow.
- Quando África e América ficaram paradas, o escrow foi guardado na própria origem Europa e entregue depois de África recuperar.
- O worker da origem usa a outbox para repetir a confirmação do escrow; o worker de failover repete entregas ao destino sem duplicar o crédito.
- Reinício do serviço Europa: a transferência concluída continuou disponível no PostgreSQL.
- Repetição da mesma chave idempotente devolveu a operação existente, sem novo processamento.
- Verificação do gateway legado Java e das respostas JSON/XML.

Script reproduzível: `tests/integration.sh`. A última execução reportou `LOCAL=COMPLETED`, `IDEMPOTENCY=OK`, `INTER=COMPLETED`, `FAILOVER=REROUTED`, `HOLD=HELD`, `RECOVERY=COMPLETED` e `NO_DUPLICATE=OK`. Um teste adicional parou simultaneamente África e América e confirmou o escrow na origem (`SOURCE_ESCROW=HELD`) e a conclusão após recuperação (`FINAL=COMPLETED`). As verificações não representam testes de carga, segurança de produção ou recuperação após falha abrupta em qualquer ponto da escrita PostgreSQL.

## 7. Comparação teórica

Uma arquitetura centralizada simplificaria a coordenação, mas concentraria latência, carga e risco de indisponibilidade num único serviço e local. A separação regional permite autonomia de operação local e reduz a dependência de um serviço central, à custa de comunicação remota, consistência eventual e reconciliação.

O DNS Docker oferece resolução de nomes para a rede local de containers; não equivale a DNS público nem a regiões geográficas fisicamente separadas. A arquitetura OMA/OMG separava clientes e implementações por meio de ORB e serviços de objetos. REST/JSON aplica uma ideia relacionada de interoperabilidade por contrato e protocolo, mas não usa CORBA nem ORB.

## 8. Lacunas face ao enunciado

| Expectativa do docente | Estado nesta versão | O que falta para demonstrar conformidade integral |
|---|---|---|
| Nós Linux, rede, portas e DNS | Parcialmente demonstrado com containers Docker | Evidências de conectividade/IP e DNS capturadas durante a defesa |
| DFS NFS, GlusterFS ou HDFS | Não implementado | Configurar DFS real, partilhar logs/relatórios e demonstrar leitura/escrita concorrente |
| Base de dados distribuída (ex.: PostgreSQL cluster) | PostgreSQL 16 independente por região, com fragmentação regional; sem replicação | Configurar replicação/sharding/failover PostgreSQL e testar indisponibilidade/reconciliação |
| Transação distribuída com Saga ou 2PC | Saga simplificada implementada | Testes de concorrência e injeção de falhas em cada etapa; validar compensações e reconciliação |
| Serviço principal e API REST | Implementado em Python/FastAPI | TLS ainda não configurado |
| Serviço legado em linguagem diferente | Implementado em Java, com JSON de entrada e XML de saída | Integrar a chamada no fluxo demonstrativo da interface/transferência |
| JWT validado independentemente | JWT implementado com segredo HMAC partilhado | Gerir segredos de forma segura e documentar rotação; não é validação por chave pública |
| Integridade de mensagens | HMAC-SHA256 implementado | Gestão/rotação do segredo e evidências de rejeição de payload adulterado |
| TLS/HTTPS | Não implementado | Certificados e HTTPS entre frontend, APIs, gateway e armazenamento |
| Evidências para relatório/defesa | Testes por script e logs disponíveis | Guardar capturas de ecrã e logs reais durante a demonstração |

## 9. Limitações e uso seguro

Este é um protótipo académico, não um sistema bancário de produção. HTTP interno não cifra tráfego; os segredos e credenciais são valores de demonstração. As instâncias PostgreSQL são independentes, sem replicação ou failover automático. O teste de failover da aplicação para o container de destino, mas não cobre falha abrupta em cada ponto da escrita PostgreSQL. Não usar dados financeiros reais.
