# Alryon Análises Empresariais — BI automático com analista embutido

Você envia uma planilha (CSV, TSV, TXT, XLSX, XLS) **ou conecta um sistema por token** (ex.: IXC Provedor) e a plataforma:

1. lê o arquivo sem alterar nada (encoding, separador, cabeçalho real, linhas de título e de total detectados);
2. faz o diagnóstico de qualidade e **propõe** um plano de tratamento — nada é limpo, removido ou convertido sem a sua aprovação;
3. depois de aprovado, reconcilia (`lidas = processadas + rejeitadas`, com motivo por linha, e conservação das somas);
4. identifica o setor (vendas, retenção/churn, suporte, financeiro, logística, estoque, RH, marketing, operações) e o papel de cada coluna;
5. monta o modelo estrela, as medidas (SQL, DAX e Python equivalentes) e os painéis: Executiva, Tendência, Segmentação, Diagnóstico, Previsão e Cenários, Alertas e Ações, Operação/Detalhe, Qualidade, Modelo e Chat analítico;
6. escreve o resumo do analista (pontos, riscos, oportunidades, ações) **somente a partir de números calculados**, cada frase com evidência e nível de confiança.

Todo número tem linhagem: clique em um KPI para ver fórmula, SQL, DAX, Python, filtros e as linhas de origem (com o nº da linha no arquivo original).

## Instalar no Windows (sem conhecimento técnico)

Baixe o instalador e siga o guia **[COMO_INSTALAR.md](COMO_INSTALAR.md)**:
https://github.com/berserker-fly/Alryon-analises-empresarial/releases/latest/download/Alryon-Instalador.exe

O instalador é gerado automaticamente pelo GitHub Actions (`.github/workflows/instalador-windows.yml`) a cada atualização da `main`. Antes de publicar, ele roda os testes, empacota o programa e confere se a versão empacotada abre e responde.

## Como rodar (desenvolvedores)

```bash
pip install -r requirements.txt
```

```bash
uvicorn app.main:app --port 8000
```

Abra `http://localhost:8000`; o primeiro cadastro cria a organização e o usuário administrador.

Variáveis de ambiente:

| Variável | Padrão | Uso |
|---|---|---|
| `ALRYON_DADOS` | `./dados` | Pasta do banco (SQLite) e dos arquivos de cada organização |
| `ALRYON_TAMANHO_MAX_MB` | `4096` | Tamanho máximo de upload |
| `ALRYON_CHAVE_SEGREDOS` | gerada em `dados/.chave_segredos` | Chave Fernet que cifra os tokens das integrações |
| `ALRYON_INTEGRACAO_LIMITE` | `5000000` | Máximo de registros por extração |
| `ALRYON_PERMITIR_HTTP` | desligado | `1` permite integração por HTTP (o token trafega sem cifra — só em rede confiável) |
| `ALRYON_PERMITIR_REDE_INTERNA` | desligado | `1` permite endereços privados (ex.: IXC na rede do provedor) |
| `ALRYON_AGENDADOR` | `1` | `0` desliga as sincronizações automáticas |

## Integrações via token (IXC e APIs REST)

Menu **Integrações (API/token)** — cadastro só por administrador; editores podem testar e sincronizar.

- **IXC Provedor (IXCSoft):** endereço do IXC, ID do usuário da API e token (Basic `id:token`, cabeçalho `ixcsoft: listar`, endpoint `/webservice/v1/<tabela>`). Tabelas pré-cadastradas: `cliente`, `cliente_contrato`, `fn_areceber`, `su_oss_chamado`, `su_ticket`, `radusuarios`, `vd_contratos` (ou qualquer outra pelo nome).
- **API REST genérica:** Bearer, Basic ou cabeçalho próprio; caminho da lista no JSON (ex.: `data.items`); paginação por página ou deslocamento; campo de total opcional.
- **Filtros aplicados na origem:** campo/operador/valor e período (`de`/`até`). No IXC o 1º filtro vai em `qtype/query/oper` e os demais em `grid_param`; só o que atende aos filtros é baixado.
- **Reconciliação da extração:** total informado pela API × registros recebidos × ids repetidos entre páginas. Se não fechar, a sincronização fica marcada como **divergente**.
- Os dados extraídos são gravados como texto, exatamente como vieram, e seguem o mesmo pipeline das planilhas (leitura estrita → plano → aprovação). Ex.: o `0000-00-00` que o IXC usa como data vazia é apontado no plano, não escondido.
- **Sincronização automática** (1 h, 6 h, 12 h, diária) e opção de **reaplicar o plano já aprovado** nas próximas cargas (registrado na auditoria); sem ela, cada carga aguarda aprovação.
- **Segurança:** token cifrado em repouso (Fernet/AES), nunca devolvido ao navegador nem gravado em log ou auditoria; só HTTPS e só endereços públicos por padrão (proteção contra SSRF); sem redirecionamentos; isolamento por organização.

> O conector IXC foi testado contra um **servidor IXC simulado** que reproduz o contrato da API (autenticação, `listar`, filtros, paginação, `total`/`registros`). Ele ainda não foi validado contra uma instalação real do IXC; faça o primeiro teste com **Testar conexão**.

## API HTTP (principais)

| Método | Rota | Perfil |
|---|---|---|
| POST | `/api/auth/registrar`, `/api/auth/entrar`, `/api/auth/sair` | — |
| GET/POST | `/api/projetos` (upload em streaming) | editor para enviar |
| GET | `/api/jobs/{id}` (progresso por etapa) | todos |
| POST | `/api/projetos/{id}/aprovar` · `/papeis` · `/setor` · `/reprocessar` | editor |
| POST | `/api/projetos/{id}/painel` · `/linhas` · `/linhagem` · `/risco` · `/chat` | todos |
| POST | `/api/projetos/{id}/sql` (somente leitura, sandbox) | editor |
| POST | `/api/projetos/{id}/exportar/{csv\|xlsx\|pacote}` | todos |
| GET/POST/PUT/DELETE | `/api/integracoes`, `/api/integracoes/{id}` | admin para gravar |
| POST | `/api/integracoes/testar`, `/api/integracoes/{id}/sincronizar` | editor |
| GET/POST | `/api/usuarios`, `/api/auditoria`, DELETE `/api/organizacao` (LGPD) | admin |

## Arquitetura

```
app/ingest.py      leitura estrita CSV (pyarrow, rejeição com motivo e nº do registro) e Excel (calamine/xlrd) → bruto.parquet (tudo texto)
app/perfil.py      perfil por coluna e inferência de tipo (padrão BR/US, datas dmy/mdy, moeda, %, CPF/CNPJ, zeros à esquerda)
app/plano.py       achados de qualidade, ações propostas, aplicação do plano aprovado e reconciliação → fato.parquet + rejeitadas.parquet
app/semantica.py   setor do negócio e papel das colunas
app/medidas.py     biblioteca de medidas por setor (SQL + DAX + pandas) e inteligência de tempo DAX
app/modelo.py      modelo estrela, calendário e TMDL (experimental)
app/analise.py     séries, rankings que somam o total, Pareto/ABC, correlações, decomposição da variação, risco por segmento
app/preditivo.py   previsão ETS com backtest e intervalo de 95%, anomalias (z robusto), risco de churn (validação cruzada), RFM
app/narrativa.py   resumo do analista por regras, com evidências e confiança
app/chat.py        perguntas em linguagem natural → consultas determinísticas; SQL somente leitura
app/integracoes.py conectores IXC e REST, segredo cifrado, anti-SSRF, extração reconciliada, agendador
app/exportar.py    CSV, Excel, pacote técnico (parquet + reproduzir.py + medidas.sql/.dax + modelo + TMDL + auditoria)
static/            front-end sem build (ECharts local), paletas Violeta e Cristal, modo claro/escuro, impressão em PDF
```

Motor: DuckDB sobre Parquet (colunar, paralelo, fora da memória). Banco da aplicação: SQLite. Tarefas longas em threads com progresso por etapa.

## Testes e evidências

```bash
python -m pytest tests -q
```

37 testes, entre eles:

- **Reconciliação contra cálculo independente** (`tests/test_reconciliacao.py`): o arquivo original é lido com `csv` + `Decimal`, sem passar pelo pipeline, e comparado com KPIs, série mensal, ranking por região, filtros combinados e linhagem.
- **Pacote técnico reproduz os números:** `reproduzir.py` (pandas) e `medidas.sql` (DuckDB limpo) recalculam todas as medidas e batem com os valores do painel.
- **Ingestão:** cp1252, título antes do cabeçalho, linha de TOTAL, zeros à esquerda, R$ 1.234,56, 12,5%, datas dd/mm e mm/dd, BOM, aspas com quebra de linha, linhas com colunas a mais/a menos **rejeitadas com motivo** (nunca truncadas), Excel com várias abas.
- **API:** sem sessão → 401; outra organização → 404 em todas as rotas; perfil leitor; SQL malicioso bloqueado; auditoria.
- **Previsão:** recusa histórico curto; intervalo de 95% e backtest presentes.
- **Integrações:** filtros enviados na origem, token cifrado e ausente das respostas/auditoria, reconciliação da extração, paginação, reaplicação do plano, isolamento entre organizações, bloqueio de rede interna/HTTP.

### Teste de carga (`tools/teste_carga.py`, resultado em `docs/teste_carga.json`)

Máquina: 4 CPUs, 15,7 GB de RAM. Pipeline completo (leitura → perfil/plano → aprovação/reconciliação → painel):

| Linhas | Arquivo | Leitura+perfil+plano | Aprovação | Painel | Painel filtrado | Total | Pico de memória | Reconcilia |
|---:|---:|---:|---:|---:|---:|---:|---:|:--:|
| 1.000.000 | 80 MB | 6,4 s | 1,5 s | 1,6 s | 0,6 s | 10,1 s | 613 MB | ✔ |
| 5.000.000 | 401 MB | 20,9 s | 5,0 s | 5,4 s | 1,8 s | 33,1 s | 1,6 GB | ✔ |
| 20.000.000 | 1,6 GB | 64,0 s | 15,7 s | 14,2 s | 12,7 s | 106,6 s | 4,5 GB | ✔ |

**100 milhões de linhas não foram testados** (a memória cresce com o volume; não cabe com segurança nesta máquina). Até haver uma linha nesta tabela, esse volume não é anunciado como suportado.

## Limitações conhecidas (honestas)

- Exportação PPTX não implementada (há PDF via impressão, Excel, CSV e pacote técnico).
- O DAX e o TMDL são gerados, mas não executados aqui (não há motor do Power BI no servidor); SQL e Python são executados e conferidos.
- Banco da aplicação em SQLite e tarefas em threads: adequado para um servidor; para vários servidores, trocar por PostgreSQL + fila.
- Os arquivos de dados no disco não são cifrados (os tokens das integrações são).
- A narrativa e o chat são por regras determinísticas; não há LLM conectado.
- Conector IXC validado só contra servidor simulado (ver acima).
