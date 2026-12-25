# Rinha de Backend 2025 · Payment Router

Implementação independente para portfólio, baseada no [enunciado público](https://github.com/zanfranceschi/rinha-de-backend-2025/blob/main/INSTRUCOES.md). Não é inscrição na competição. Só simula pagamentos; não deve receber dados ou dinheiro reais.

- Python, biblioteca padrão e SQLite em modo WAL: duas instâncias HTTP podem compartilhar o mesmo arquivo de dados em um volume local.
- POST /payments valida UUID, valor positivo em centavos e preserva o instante originalmente enviado ao processador. 201 confirma inclusão; 409 indica UUID repetido com valor diferente; 503 permite repetir o mesmo UUID e valor.
- O processador default, de menor taxa, é a primeira opção. A contingência é usada numa primeira tentativa quando o default recusa expressamente (429 ou o 500 sem corpo que o [simulador oficial](https://github.com/zanfranceschi/rinha-de-backend-2025-payment-processor/blob/main/src/payment-processor/Filters.cs) devolve antes de gravar). Timeout, desconexão ou outra resposta incerta não disparam o outro processador. Repetições usam o mesmo UUID, instante e processador até confirmar. Esse comportamento depende da semântica de duplicatas do simulador e não promete exatamente uma gravação em redes/provedores arbitrários.
- GET /payments-summary aceita from e to UTC opcionais, inclusivos, e retorna os dois grupos com totalRequests e totalAmount. Só soma pagamentos confirmados no ledger; uma confirmação remota perdida entra no resumo depois de o cliente repetir o UUID. Não há reprocessamento em background.
- Não são chamados serviços administrativos nem endpoints de health; a recuperação prioriza consistência, não pontuação. Uma falha de processo pode manter a reserva por até 30 segundos.

## Executar e verificar

Com Python 3.12+ e sem instalar dependências:
    python -B -m unittest discover -v

Os testes sobem processadores falsos e dois processos reais do servidor, ligados ao mesmo SQLite em disco, usando portas efêmeras no loopback. Eles cobrem default, contingência, resumo, janela de tempo, conflito, repetição após reinício, corrida pelo mesmo UUID e reconciliação depois de perda da resposta. Não fazem pagamentos reais nem chamadas a provedores externos.

Com processadores locais já disponíveis, rode:

    python server.py --port 9999 --db ledger.sqlite3 --default http://127.0.0.1:8001 --fallback http://127.0.0.1:8002

Para executar a composição Linux/amd64 num ambiente com Docker, suba primeiro os processadores oficiais para que a rede bridge payment-processor exista. Em seguida:

    docker compose up --build

O Compose declara duas APIs, nginx na porta 9999, um volume comum e 1,5 CPU / 325 MB em limites somados. Ele constrói a imagem própria localmente, sem publicar. Ainda não foi executado neste ambiente Windows, que não tem Docker ou k6; não há resultado do benchmark oficial, p99 ou conformidade de submissão publicados.

Use somente processadores de teste autorizados. Não aponte o backend para serviços de pagamento reais.
