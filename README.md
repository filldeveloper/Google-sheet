# Google-sheet

Preenche a planilha de cartões (Cartões 2026, Cartões 2027...) com os gastos do cartão de crédito,
buscados no Open Finance pela [Pluggy](https://pluggy.ai) (Meu Pluggy). Roda sozinho duas vezes
por dia no GitHub Actions.

| Arquivo | Para que serve |
| --- | --- |
| `pluggy_cartoes.py` | o script principal: Pluggy → planilha de cartões |
| `categorias.py` | converte a categoria da Pluggy para as categorias da planilha |
| `test_categorias.py` | testes da categoria (`python -m unittest test_categorias`) |
| `config_cartoes.example.json` | modelo do config (planilhas por ano e cartões) |
| `.github/workflows/cartoes-diario.yml` | roda o script todo dia no GitHub Actions |
| `apps_script/transferExpenses.gs` | Apps Script que copia os gastos da Thaíse para a planilha dela |
| `read.py`, `funcoes_planilha_credito.py`, `*.ipynb`, bots do Telegram | scripts antigos (veja o fim) |

## Como os gastos são distribuídos

Cada cartão tem um bloco de colunas em cada aba de mês (ex.: Nubank em `B:D`, BB em `H:J`).

- **Regra das abas:** a aba de um mês guarda a fatura que fecha no mês anterior. Uma compra feita
  antes do fechamento de novembro vai para Dezembro; uma compra no dia do fechamento ou depois vai
  para a aba seguinte.
- **Data de fechamento:** vem da célula de fechamento da aba (`F5` para o Nubank, `F11` para o BB).
  Se ela estiver vazia, ou tiver uma data que não bate com a aba (ex.: 24/12/2024 copiada para
  Janeiro de 2027), o script usa o `dia_fechamento` do config (se o mês for mais curto, vale o
  último dia: 30 vira 28 em fevereiro) e preenche a célula com a data que a Pluggy informar para a
  fatura aberta.
- **Fatura conhecida:** quando a Pluggy informa a fatura da compra, a aba é o mês do vencimento
  dessa fatura (vale também para as parcelas). As datas de fechamento só são usadas para a fatura
  ainda aberta.
- **Parcelas:** cada parcela vai para a aba correspondente, com `k/n` na descrição, e as parcelas
  futuras já são lançadas nas abas seguintes.
- **Parcela que pulou uma fatura:** se a fatura do mês fechou sem a parcela, ela e as seguintes
  passam para o mês seguinte, e o log avisa. O script nunca apaga linhas: se a parcela já estava na
  aba da fatura fechada, apague a linha à mão.
- **Moeda estrangeira:** grava o valor em reais cobrado na fatura (`amountInAccountCurrency`), não
  o valor original.
- **Datas:** convertidas para o horário de Brasília (uma compra às 22h não "pula" para o dia
  seguinte).
- **Sem duplicar:** um gasto é reconhecido pela data da compra (dia/mês, com 1 dia de folga) e pelo
  valor (com 2 centavos de folga, porque as parcelas de uma compra podem variar). Uma parcela também é reconhecida pelo nome, número
  (`k/n`) e valor. Fora isso, a descrição não conta, então você pode renomear os
  gastos na planilha à vontade.
- **Categoria:** nas planilhas de `ANOS_COM_CATEGORIA` (hoje só 2027), grava a categoria na coluna
  logo depois do bloco do cartão (Nubank `E`, BB `K`, Itaú `S`), sempre com um nome da lista
  suspensa. O que não tem correspondência vira "Outros". Uma categoria já preenchida nunca é
  trocada, então pode corrigir à mão. As regras ficam em `categorias.py`: por descrição
  (`POR_DESCRICAO`, vale primeiro) e por categoria da Pluggy (`POR_PLUGGY`). Compras já lançadas com
  a categoria vazia também são completadas, desde que a Pluggy as traga ou a descrição tenha regra;
  as outras que você lançar à mão ficam vazias.
- **Até onde mexe:** por padrão, da fatura que acabou de fechar em diante. Com `--a-partir-de
  01/2027`, começa dessa aba (útil para não mexer em abas que você já preencheu à mão). O script
  avisa quantos gastos caíram em abas anteriores e foram ignorados.
- **Ano:** cada ano tem uma planilha própria, listada em `planilhas_por_ano`. Se faltar a planilha
  de um ano, as abas desse ano são puladas com um aviso.

## Configuração

1. No dashboard da Pluggy, crie uma Development Application e pegue o `client_id` e o
   `client_secret` (**o secret vale 180 dias**).
2. Copie `config_cartoes.example.json` para `config_cartoes.json` e cole o `item_id` de cada banco
   (aparece no dashboard da Pluggy).
3. Rode `python pluggy_cartoes.py --listar-contas` para ver os cartões de cada item. Se um item
   tiver mais de um cartão, coloque em `account_ids` só os que entram no bloco (vazio = todos os
   cartões do item).
4. Compartilhe a planilha de cada ano (como editor) com o e-mail da conta de serviço do Google.
5. Defina as variáveis de ambiente (o `.env` local já tem esse formato, e não vai para o git):

```bash
export PLUGGY_CLIENT_ID=...
export PLUGGY_CLIENT_SECRET=...
export GOOGLE_APPLICATION_CREDENTIALS=/caminho/para/conta-de-servico.json   # padrão: keys.json
export CONFIG_CARTOES=/caminho/para/config_cartoes.json                     # opcional
```

### Campos do config

| Campo | Exemplo | O que é |
| --- | --- | --- |
| `planilhas_por_ano` | `{"2027": "1I4u..."}` | ID da planilha de cada ano |
| `nome` | `"Nubank"` | nome usado nas mensagens |
| `item_id` | | conexão do banco na Pluggy |
| `account_ids` | `[]` | cartões do item que entram (vazio = todos) |
| `colunas` | `"B:D"` | bloco do cartão na aba (data, descrição, valor) |
| `celula_fechamento` | `"F5"` | célula com a data de fechamento da fatura |
| `dia_fechamento` | `29` | dia usado quando a célula está vazia |
| `sufixo_descricao` | `"Thaíse"` | opcional: texto no fim de toda descrição do cartão |

## Uso

```bash
python -m venv venv && source venv/bin/activate
pip install requests google-auth google-api-python-client
source .env

python pluggy_cartoes.py                          # modo teste: só mostra o que seria gravado
python pluggy_cartoes.py --gravar                 # grava na planilha
python pluggy_cartoes.py --a-partir-de 01/2027 --gravar
```

| Opção | O que faz |
| --- | --- |
| `--gravar` | grava na planilha (sem ela, só mostra o que faria) |
| `--a-partir-de MM/AAAA` | só mexe nas abas a partir desse mês |
| `--completar-categorias` | só preenche as categorias vazias das compras já lançadas (o que a Pluggy não conhecer vira "Outros"); não lança compras. Use com `--a-partir-de` e `--dias 365` |
| `--dias N` | quantos dias para trás buscar na Pluggy (padrão 75) |
| `--listar-contas` | lista os cartões de cada `item_id` e sai |
| `--depurar` | mostra os dados brutos de cada transação e não grava nada |

`requirements.txt` também traz as dependências dos scripts antigos (Selenium, pandas...); para o
`pluggy_cartoes.py` bastam as três acima.

## Rodar todo dia (GitHub Actions)

O workflow `.github/workflows/cartoes-diario.yml` roda
`python pluggy_cartoes.py --a-partir-de 01/2027 --gravar` duas vezes por dia, por volta das 7h17 e
das 18h17 (horário de Brasília). O GitHub às vezes atrasa ou pula uma execução agendada; a segunda
cobre essa falha, e o script não duplica gastos. O mês inicial fica em `A_PARTIR_DE`, no próprio
workflow (troque quando virar o ano).

Ele precisa de 4 Secrets, em **Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Conteúdo |
| --- | --- |
| `PLUGGY_CLIENT_ID` | o `client_id` da Pluggy |
| `PLUGGY_CLIENT_SECRET` | o `client_secret` da Pluggy (vence em 180 dias; atualize aqui quando trocar) |
| `GOOGLE_CREDENTIALS_JSON` | o conteúdo inteiro do JSON da conta de serviço (`keys.json`) |
| `CONFIG_CARTOES_JSON` | o conteúdo inteiro do seu `config_cartoes.json` |

Mudou o `config_cartoes.json` local (planilha de um ano novo, cartão novo)? Atualize também o
Secret `CONFIG_CARTOES_JSON`: o workflow não lê o arquivo do repositório.

Para testar, abra a aba **Actions**, escolha "Preencher planilha de cartões" e clique em
**Run workflow**. Com a caixa "gravar" desmarcada, ele só mostra no log o que seria gravado.
Quando uma execução falha, o GitHub manda e-mail.

## Apps Script: planilha da Thaíse

`apps_script/transferExpenses.gs` roda no Google Apps Script (não no Python). Ele lê cada aba da
planilha de cartões, pega os gastos com "Thaíse" na descrição (coluna C), copia para a aba de
mesmo nome na planilha dela (sem o nome na descrição) e escreve o total em `E3`. No fim, grava a
data em `Controle!B1` ("Última revisão"), que o fluxo do n8n usa para mandar a mensagem da fatura
pelo WhatsApp.

Para mudar o script, edite o arquivo aqui e cole no editor do Apps Script da planilha.

## Problemas comuns

- **`Defina a variável de ambiente ...`**: faltou o `source .env` (ou o Secret no GitHub).
- **Erro de autenticação na Pluggy**: o `client_secret` venceu (180 dias). Gere outro no dashboard
  e atualize o `.env` e o Secret `PLUGGY_CLIENT_SECRET`.
- **`nenhum gasto nos últimos N dias`** num cartão que foi usado: a conexão do banco na Pluggy
  provavelmente caiu. Reconecte o item no Meu Pluggy (o `item_id` pode mudar; se mudar, atualize o
  config e o Secret).
- **Gasto na aba errada**: confira a data na célula de fechamento da aba (`F5`/`F11`) e rode com
  `--depurar` para ver a data, a parcela e a fatura que a Pluggy informou.
- **Erro de permissão no Google**: a planilha do ano não foi compartilhada com a conta de serviço.

## Scripts antigos

`read.py`, `funcoes_planilha_credito.py` e os notebooks `scrap_*.ipynb` faziam scraping da Caixa e
do BB com Selenium e não funcionam mais. `bot_telegram.py`, `conversation_bot.py` e `teste.py` são
experimentos com um bot do Telegram que dependem de um `credenciais.py` (fora do git).
