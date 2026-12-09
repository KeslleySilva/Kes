# Automação de leitura: Sistema Acessórias

Lê os dados do Acessórias pela API REST (`https://api.acessorias.com`) e grava em JSON e CSV
(o CSV usa `;` e abre direto no Excel). O script **só consulta**: não cria nem altera nada.

## 1. Token

Copie `.env.example` para `.env` e cole o token gerado no Acessórias (engrenagem → API Token):

```
ACESSORIAS_TOKEN=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
```

O `.env` está no `.gitignore` e não vai para o repositório. Também dá para usar a variável de ambiente
`ACESSORIAS_TOKEN` no lugar do arquivo.

## 2. Uso

Precisa só de Python 3.9 ou mais novo, sem pacotes extras.

| Comando | O que traz |
|---|---|
| `python3 acessorias.py empresas --detalhes` | empresas com obrigações, departamentos, contatos, IEs e regime |
| `python3 acessorias.py empresa 12.345.678/0001-90 --detalhes` | uma empresa |
| `python3 acessorias.py entregas --cnpj 12.345.678/0001-90` | entregas (prazos) da empresa no mês atual |
| `python3 acessorias.py entregas --situacao pending` | entregas de todas as empresas alteradas desde ontem (regra da API) |
| `python3 acessorias.py processos --status A` | processos em andamento (`A,C,S,D,P,W,X`) |
| `python3 acessorias.py processos --id 12345` | um processo com todos os passos |
| `python3 acessorias.py solicitacoes --status A` | solicitações novas |
| `python3 acessorias.py boletos --venc-ini 2026-12-01 --venc-fim 2026-12-31` | boletos |
| `python3 acessorias.py usuarios` / `departamentos` / `tags` / `grupos` / `matrizes` | cadastros auxiliares |
| `python3 acessorias.py tudo` | exportação completa (cerca de 4 minutos) |
| `python3 acessorias.py sync` | só o que mudou desde a última execução |

Opções globais (vêm antes do comando): `--saida PASTA` (padrão `./saida`) e `--formato json|csv|ambos`.

### Execução agendada (cron)

```
*/30 * * * * cd /caminho/Kes/acessorias && python3 acessorias.py sync >> sync.log 2>&1
```

O `sync` guarda o horário da última execução (horário de Brasília) em `.sync_estado.json`.
A primeira execução traz tudo; as seguintes trazem só o que foi alterado.

## 3. Comportamentos da API já tratados no script

- **Limite de 100 requisições por minuto:** o script pausa sozinho e, se receber HTTP 429, tenta de novo.
- **Paginação:** percorre `Pagina=1,2,...` até vir uma lista vazia.
- **CNPJ:** vai sempre só com dígitos, porque com a barra a API responde 404.
- **Erros com HTTP 200:** quando a resposta traz a chave `"Erro"`, o script trata como falha.
- **`deliveries/ListAll`:** a API exige `DtLastDH` de hoje ou ontem. Para ver todos os prazos de uma empresa, use `--cnpj`.

## 4. MCP (para usar a IA direto no chat)

O arquivo `.mcp.json` na raiz do repositório já configura o servidor MCP `https://api.acessorias.com/mcp`
para o Claude Code. Ele lê o token da variável `ACESSORIAS_TOKEN`, que precisa estar exportada no terminal:

```
export ACESSORIAS_TOKEN=seu_token
claude
```

No Claude.ai/Desktop: em Settings → Connectors, adicione um conector personalizado com essa URL e o header
`Authorization: Bearer <token>`.

Ferramentas expostas pelo MCP: `consultar_companies`, `consultar_deliveries`, `consultar_processes`,
`consultar_requests`, `consultar_users`, `consultar_departments`, `consultar_tags`,
`consultar_company_groups`, `consultar_matrices`, além de outras de cadastro (`cadastrar_*`).
As de cadastro **alteram dados** no Acessórias.

## 5. Dashboard de entregas (estilo WorkMonitor)

```
python3 dashboard.py            # busca na API (~10 min) e gera saida/dashboard.html
python3 dashboard.py --cache    # só regera o HTML com o último download
```

Abra `saida/dashboard.html` no navegador (funciona offline, inclusive no celular). O dashboard mostra:

- abas **Dia / Semana / Mês** com navegação ‹ ›. A aba Semana abre na última semana fechada;
- velocímetro com o **% de entregas realizadas**, calculado como entregues ÷ (total − dispensadas), considerando a data de prazo;
- distribuição em quatro grupos: no prazo, entregue com atraso, atrasada e pendente. Mostra também as entregas por dia;
- lista de **colaboradores agrupados por departamento**, com tendência (↑↓) em relação ao período anterior.

Como cada status do Acessórias é agrupado:

| Grupo | Status |
|---|---|
| No prazo | Ent. antecipada, Ent. PzTéc, Ent. justificada |
| Entregue c/ atraso | Ent. atrasada |
| Atrasada | Atrasada!, Atraso justificado |
| Pendente | Pendente, Prazo técnico, Pend. justificada |
| Fora do cálculo | Dispensada |

O colaborador considerado é o **responsável pelo prazo** da entrega. A pasta `saida/` contém dados reais e não vai para o git.

## 6. Documentos das entregas (guias, DARFs, demonstrativos)

```
python3 documentos.py --cnpj 53.935.288/0001-52                      # mês atual
python3 documentos.py --cnpj 53935288000152 --inicio 2026-11-01 --fim 2026-11-30
python3 documentos.py --todas --obrigacao DAS                         # todas as empresas ativas
python3 documentos.py --todas --listar                                # só lista, sem baixar
```

Os arquivos são salvos em `saida/documentos/<CNPJ> - <Razão>/<AAAA-MM>/<obrigação>/<nome original>.pdf`,
e um `indice.csv` lista todos os documentos. Ao rodar de novo, o que já foi baixado é pulado.
Os links da API expiram, por isso cada execução pede links novos. Os downloads vêm de `app.acessorias.com`.
