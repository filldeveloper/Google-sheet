"""Preenche a planilha de cartões com as transações vindas da Pluggy (Open Finance).

Substitui o scraping com Selenium. Cada cartão tem um bloco de colunas na aba do
mês e cada aba guarda os gastos da fatura que FECHA no mês anterior. Exemplo:
compras entre o fechamento de outubro e o fechamento de novembro vão para a aba
Dezembro.

Uso:
    python pluggy_cartoes.py --listar-contas   # mostra os cartões de cada item
    python pluggy_cartoes.py                   # só mostra o que seria gravado
    python pluggy_cartoes.py --gravar          # grava na planilha
    python pluggy_cartoes.py --completar-categorias --a-partir-de 01/2027 --dias 365
                                               # só preenche categorias vazias

Variáveis de ambiente:
    PLUGGY_CLIENT_ID, PLUGGY_CLIENT_SECRET     credenciais da aplicação Pluggy
    GOOGLE_APPLICATION_CREDENTIALS             caminho do JSON da conta de serviço
    CONFIG_CARTOES (opcional)                  caminho do config (padrão config_cartoes.json)
"""

import argparse
import calendar
import html
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

import requests

from categorias import PADRAO, categoria_por_descricao, converter

API = "https://api.pluggy.ai"
BRT = timezone(timedelta(hours=-3))

MESES = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho",
         "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]

# Planilhas em que a categoria é gravada na coluna logo depois do bloco do cartão
# (Nubank E, BB K, Itaú S). Antes de incluir um ano, crie nele as colunas e a lista.
ANOS_COM_CATEGORIA = {2027}


# --------------------------------------------------------------------------
# Pluggy
# --------------------------------------------------------------------------

# Erros temporários da Pluggy (502, 503...) costumam passar sozinhos: tenta de novo
# depois destas esperas, em segundos, antes de desistir.
ESPERAS = [5, 15, 30, 60]
REPETIR_STATUS = {429, 500, 502, 503, 504}


def requisitar(metodo, url, **kwargs):
    for tentativa, espera in enumerate([*ESPERAS, None], 1):
        try:
            r = metodo(url, **kwargs)
            if r.status_code not in REPETIR_STATUS or espera is None:
                r.raise_for_status()
                return r
            motivo = f"HTTP {r.status_code}"
        except (requests.ConnectionError, requests.Timeout) as e:
            if espera is None:
                raise
            motivo = type(e).__name__
        print(f"Pluggy: {motivo} em {url.split('?')[0]}; tentando de novo em {espera}s "
              f"(tentativa {tentativa} de {len(ESPERAS) + 1})", file=sys.stderr)
        time.sleep(espera)


class Pluggy:
    def __init__(self, client_id, client_secret):
        r = requisitar(requests.post, f"{API}/auth",
                       json={"clientId": client_id, "clientSecret": client_secret},
                       timeout=30)
        self.s = requests.Session()
        self.s.headers["X-API-KEY"] = r.json()["apiKey"]

    def get(self, path, **params):
        return requisitar(self.s.get, f"{API}{path}", params=params, timeout=60).json()

    def contas_credito(self, item_id):
        return self.get("/accounts", itemId=item_id, type="CREDIT")["results"]

    def faturas(self, account_id):
        """{bill_id: data de vencimento} das faturas da conta."""
        try:
            dados = self.get("/bills", accountId=account_id, pageSize=500)
        except requests.HTTPError as e:
            # Banco sem faturas na API (4xx): segue sem elas. Erro do servidor que
            # persistiu mesmo depois das novas tentativas: para, para não gravar
            # parcelas na aba errada.
            if e.response is not None and e.response.status_code >= 500:
                raise
            return {}
        return {b["id"]: data_local(b["dueDate"])
                for b in dados.get("results", []) if b.get("dueDate")}

    def transacoes(self, account_id, desde):
        """Todas as transações da conta a partir de `desde` (cursor da v2)."""
        dados = self.get("/v2/transactions", accountId=account_id,
                         dateFrom=desde.isoformat())
        resultados = list(dados["results"])
        while dados.get("next"):
            dados = requisitar(self.s.get, f"{API}/v2/transactions{dados['next']}",
                               timeout=60).json()
            resultados += dados["results"]
        return resultados


# --------------------------------------------------------------------------
# Regras de fatura
# --------------------------------------------------------------------------

def proximo_mes(ano, mes, n=1):
    total = ano * 12 + (mes - 1) + n
    return total // 12, total % 12 + 1


def data_local(iso):
    """Data (sem hora) de um campo da Pluggy, no horário de Brasília.

    A Pluggy manda as datas em UTC. Quando vem só o dia (00:00 UTC), usa o
    dia como veio: converter jogaria a compra para o dia anterior. Quando vem
    com a hora da compra, converte para Brasília: uma compra às 22h do dia 3
    chega como 01h UTC do dia 4 e precisa voltar para o dia 3.
    """
    texto = str(iso)
    dia = date.fromisoformat(texto[:10])
    if len(texto) <= 10:
        return dia
    try:
        momento = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        return dia
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=timezone.utc)
    utc = momento.astimezone(timezone.utc)
    if (utc.hour, utc.minute, utc.second, utc.microsecond) == (0, 0, 0, 0):
        return dia
    return utc.astimezone(BRT).date()


def parse_data_planilha(texto, ano_padrao):
    """'28/10', '3/10' ou '28/10/2026' -> date. None se não reconhecer."""
    m = re.match(r"^\s*(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\s*$", str(texto or ""))
    if not m:
        return None
    dia, mes, ano = int(m[1]), int(m[2]), m[3]
    ano = int(ano) if ano else ano_padrao
    if ano < 100:
        ano += 2000
    try:
        return date(ano, mes, dia)
    except ValueError:
        return None


def parse_valor(texto):
    """'R$ 1.234,56' -> 1234.56. Aceita número também."""
    if isinstance(texto, (int, float)):
        return round(float(texto), 2)
    t = str(texto or "").replace("R$", "").replace(" ", "").replace("\xa0", "")
    if not t:
        return None
    t = t.replace(".", "").replace(",", ".")
    try:
        return round(float(t), 2)
    except ValueError:
        return None


class Fechamentos:
    """Sabe a data de fechamento de cada aba (ano, mês) para um cartão.

    A aba (ano, mês) guarda a fatura que fecha no mês anterior. A data vem da
    célula de fechamento da aba quando preenchida. Senão, usa o dia de
    fechamento do config no mês anterior.
    """

    def __init__(self, planilha, cartao):
        self.planilha = planilha
        self.cartao = cartao
        self.cache = {}

    def da_aba(self, ano, mes):
        chave = (ano, mes)
        if chave not in self.cache:
            texto = self.planilha.ler_celula(ano, mes, self.cartao["celula_fechamento"])
            data = parse_data_planilha(texto, ano) if texto else None
            if data is not None and not self._plausivel(data, ano, mes):
                # Data velha copiada de outro ano (ex.: 24/12/2024 na aba
                # Janeiro de 2027). Ignora e usa o dia padrão.
                print(f"[{self.cartao['nome']}] {MESES[mes - 1]} {ano}: fechamento "
                      f"{texto} na planilha não bate com a aba, usando o dia "
                      f"{self.cartao['dia_fechamento']}.")
                data = None
            if data is None:
                a, m = proximo_mes(ano, mes, -1)
                # Dia 30 em fevereiro vira o último dia do mês.
                dia = min(self.cartao["dia_fechamento"], calendar.monthrange(a, m)[1])
                data = date(a, m, dia)
            self.cache[chave] = data
        return self.cache[chave]

    @staticmethod
    def _plausivel(data, ano, mes):
        """O fechamento da aba (ano, mes) tem que cair no mês anterior (ou na 1ª semana do mês)."""
        anterior = proximo_mes(ano, mes, -1)
        return ((data.year, data.month) == anterior
                or ((data.year, data.month) == (ano, mes) and data.day <= 7))

    def aba_da_compra(self, d):
        """Primeira aba cujo fechamento é depois da data da compra.

        Uma compra feita no dia do fechamento já vai para a fatura seguinte,
        igual ao script antigo.
        """
        # A fatura que fecha no mês da compra fica na aba do mês seguinte.
        ano, mes = proximo_mes(d.year, d.month, 1)
        for _ in range(3):
            if d < self.da_aba(ano, mes):
                return ano, mes
            ano, mes = proximo_mes(ano, mes, 1)
        return ano, mes


# --------------------------------------------------------------------------
# Google Sheets
# --------------------------------------------------------------------------

# O Google limita a 60 leituras por minuto. A biblioteca espera cada vez mais entre
# as tentativas (até 2, 4, 8... segundos), o bastante para o minuto virar.
TENTATIVAS_SHEETS = 8


class Planilha:
    def __init__(self, planilhas_por_ano, credenciais, gravar):
        self.ids = {int(k): v for k, v in planilhas_por_ano.items()}
        self.gravar = gravar
        self._api = None
        self._credenciais = credenciais
        self.cache_celulas = {}

    @property
    def api(self):
        if self._api is None:
            from google.oauth2 import service_account
            from googleapiclient.discovery import build
            creds = service_account.Credentials.from_service_account_file(
                self._credenciais,
                scopes=["https://www.googleapis.com/auth/spreadsheets"])
            self._api = build("sheets", "v4", credentials=creds).spreadsheets()
        return self._api

    def tem_ano(self, ano):
        return ano in self.ids

    def _get(self, ano, faixa):
        return self.api.values().get(spreadsheetId=self.ids[ano],
                                     range=faixa).execute(num_retries=TENTATIVAS_SHEETS).get("values", [])

    def ler_celula(self, ano, mes, celula):
        if not self.tem_ano(ano):
            return None
        chave = (ano, mes, celula)
        if chave not in self.cache_celulas:
            v = self._get(ano, f"{MESES[mes - 1]}!{celula}")
            self.cache_celulas[chave] = v[0][0] if v and v[0] else None
        return self.cache_celulas[chave]

    def ler_bloco(self, ano, mes, colunas):
        ini, fim = colunas.split(":")
        linhas = self._get(ano, f"{MESES[mes - 1]}!{ini}2:{fim}500")
        return [(l + ["", "", ""])[:3] for l in linhas]

    def ler_categorias(self, ano, mes, coluna):
        """(cabeçalho, categorias a partir da linha 2) da coluna de categoria."""
        valores = [l[0] if l else "" for l in
                   self._get(ano, f"{MESES[mes - 1]}!{coluna}1:{coluna}500")]
        return (valores[0] if valores else ""), valores[1:]

    def escrever_celulas(self, ano, mes, celulas):
        """Grava valores em células soltas: {"E5": "Saúde", ...}. Não mexe no formato."""
        if not self.gravar or not celulas:
            return
        self.api.values().batchUpdate(spreadsheetId=self.ids[ano], body={
            "valueInputOption": "RAW",
            "data": [{"range": f"{MESES[mes - 1]}!{celula}", "values": [[valor]]}
                     for celula, valor in celulas.items()]}).execute(num_retries=TENTATIVAS_SHEETS)

    def escrever(self, ano, mes, faixa, valores):
        if not self.gravar:
            return
        self.api.values().update(
            spreadsheetId=self.ids[ano], range=f"{MESES[mes - 1]}!{faixa}",
            valueInputOption="USER_ENTERED",
            body={"values": valores}).execute(num_retries=TENTATIVAS_SHEETS)


# --------------------------------------------------------------------------
# Montagem das linhas
# --------------------------------------------------------------------------

def normalizar(texto):
    t = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip()


PARC_RE = re.compile(r"\s*\bPARC(?:ELA)?\.?\s*(\d{1,2})\s*/\s*(\d{1,2})\b", re.I)
FIM_RE = re.compile(r"\s+(\d{1,2})\s*/\s*(\d{1,2})\s*$")


def limpar_descricao(texto):
    """Tira o 'PARC 09/10' do meio da descrição e devolve (descricao, k, n)."""
    t = normalizar(html.unescape(texto))
    k = n = None
    m = PARC_RE.search(t) or FIM_RE.search(t)
    if m:
        k, n = int(m[1]), int(m[2])
        t = (t[:m.start()] + t[m.end():]).strip()
    return re.sub(r"\s+", " ", t), k, n


def valor_em_reais(t):
    """Valor da transação na moeda da conta (reais).

    Em compras em moeda estrangeira, `amount` vem na moeda original (ex.: 5,00 USD)
    e `amountInAccountCurrency` traz o valor já convertido e cobrado na fatura.
    """
    convertido = t.get("amountInAccountCurrency")
    if convertido is not None:
        return round(float(convertido), 2)
    return round(float(t["amount"]), 2)


def linhas_da_transacao(t, fechamentos, faturas):
    """Gera (aba, data_compra, descricao, valor, categoria, serie) da compra e das parcelas futuras.

    A aba vem da fatura em que o banco lançou a compra (mês do vencimento).
    Sem fatura (fatura ainda aberta), usa a data da transação e o fechamento.
    """
    valor = valor_em_reais(t)
    if valor <= 0:
        return []  # pagamento de fatura, estorno ou crédito

    meta = t.get("creditCardMetadata") or {}
    data_tx = data_local(t["date"])
    data_compra = data_local(meta.get("purchaseDate") or t["date"])
    descricao, k, n = limpar_descricao(t.get("description") or t.get("descriptionRaw") or "Compra")
    if not n:
        k = int(meta.get("installmentNumber") or 1)
        n = int(meta.get("totalInstallments") or 1)
        if n > 1:
            # O Itaú cola a parcela no nome ("CARBA01/02"). Só tira se bater com a
            # parcela informada: em "YOUSE AUTO*3652-03/24" o número é do seguro.
            descricao = re.sub(rf"\s*0?{k}/0?{n}$", "", descricao) or descricao

    categoria = converter(t.get("categoryId"), descricao)

    vencimento = faturas.get(meta.get("billId"))
    if vencimento:
        aba = (vencimento.year, vencimento.month)
    else:
        aba = fechamentos.aba_da_compra(data_tx if n > 1 else data_compra)

    if n <= 1:
        return [(aba, data_compra, descricao, valor, categoria, None)]
    # A mesma compra parcelada aparece uma vez por fatura, às vezes com data
    # diferente e com 1 centavo de diferença entre parcelas. O que identifica a
    # série é a descrição, o número de parcelas, o valor aproximado e a aba em
    # que cairia a 1ª parcela.
    serie = (descricao.lower(), n, round(valor), proximo_mes(*aba, -(k - 1)))
    # Esta parcela e as próximas, uma aba depois da outra.
    return [(proximo_mes(*aba, j - k), data_compra, f"{descricao} {j}/{n}", valor, categoria,
             (serie, j))
            for j in range(k, n + 1)]


def juntar_series(parcelas):
    """Junta as séries que são a mesma compra, separadas porque o banco pulou um mês.

    Ex.: compra no dia do fechamento, com a parcela 1 na fatura de novembro e a 2 na
    de janeiro. Pela parcela 1, a 3 cairia em janeiro; pela 2, em fevereiro. Vale o
    que já está em fatura (i == 0) e, para o resto, a projeção da última lançada.
    """
    series = defaultdict(dict)
    for (raiz, j), dado in parcelas.items():
        series[raiz][j] = dado

    def reais(serie):
        return {j for j, (_dados, i) in serie.items() if i == 0}

    def data(serie):
        return min(dados[1] for dados, _i in serie.values())

    juntas = {}
    for raiz in sorted(series):
        nova = series[raiz]
        anterior = (*raiz[:3], proximo_mes(*raiz[3], -1))
        antiga = juntas.get(anterior)
        if (antiga and abs((data(nova) - data(antiga)).days) <= 1
                and max(reais(antiga)) < min(reais(nova))):
            juntas[anterior] = {**antiga, **nova}
        else:
            juntas[raiz] = nova
    return {(raiz, j): dado for raiz, serie in juntas.items() for j, dado in serie.items()}


def adiar_parcelas(parcelas, fechadas):
    """Passa para o mês seguinte as parcelas que o banco deixou de fora de uma fatura já fechada.

    `fechadas` é {raiz da série: aba da última fatura fechada}. Só adia quando faltou
    uma fatura: se faltarem mais, a compra pode ter sido cancelada ou antecipada.
    Devolve (parcelas, avisos).
    """
    ultima = {}
    for (raiz, j), (dados, i) in parcelas.items():
        if i == 0 and j > ultima.get(raiz, (0,))[0]:
            ultima[raiz] = (j, dados[0])
    novas, avisos = {}, []
    for (raiz, j), (dados, i) in parcelas.items():
        ult, aba_ult = ultima[raiz]
        if j > ult and proximo_mes(*aba_ult) == fechadas.get(raiz):
            if j == ult + 1:
                avisos.append((dados[0], dados[2]))
            dados = (proximo_mes(*dados[0]), *dados[1:])
        novas[raiz, j] = (dados, i)
    return novas, avisos


def vizinhos(d, v):
    """Datas (até 1 dia) e valores (até 2 centavos) que contam como o mesmo gasto."""
    for dd in (d, d - timedelta(days=1), d + timedelta(days=1)):
        for centavos in (0, -1, 1, -2, 2):
            yield dd.day, dd.month, round(v + centavos / 100, 2)


def nome_da_parcela(texto):
    """(descrição, k, n) de uma parcela, para comparar. None se não for parcela."""
    # O sufixo do cartão ("Thaíse") vem depois do número da parcela.
    m = re.match(r"(.+?)\s+(\d{1,2})/(\d{1,2})(?:\s+\D*)?$", normalizar(texto))
    return (m[1].lower(), int(m[2]), int(m[3])) if m else None


def ja_existe(ja_tem, d, v):
    """Procura um gasto igual na planilha: mesmo valor (até 2 centavos) e data com até 1 dia de diferença.

    A descrição fica de fora de propósito: você costuma renomear os gastos na
    planilha, e isso não pode gerar duplicata.
    """
    for chave in vizinhos(d, v):
        if ja_tem[chave] > 0:
            ja_tem[chave] -= 1
            return True
    return False


def coluna_categoria(cartao):
    """A coluna logo depois do bloco do cartão: B:D -> E."""
    return chr(ord(cartao["colunas"].split(":")[1]) + 1)


def categorias_que_faltam(existentes, categorias, conhecidas, ano, completar):
    """{índice da linha: categoria} das compras já lançadas com a categoria vazia.

    `conhecidas` é {(dia, mês, valor): [(descrição, categoria), ...]} das compras
    da Pluggy. Uma compra que a Pluggy não trouxe fica vazia, para você preencher,
    a não ser que a descrição já diga a categoria ou que `completar` seja True
    (aí vira Outros).
    """
    faltam = {}
    for i, (d_txt, desc_txt, v_txt) in enumerate(existentes):
        if i < len(categorias) and str(categorias[i]).strip():
            continue  # nunca troca uma categoria já preenchida
        d, v = parse_data_planilha(d_txt, ano), parse_valor(v_txt)
        if d is None or v is None:
            continue
        desc = limpar_descricao(desc_txt)[0]
        categoria = categoria_por_descricao(desc)
        if not categoria:
            iguais = next((conhecidas[c] for c in vizinhos(d, v) if c in conhecidas), [])
            # Duas compras do mesmo dia e valor: prefere a de mesma descrição.
            categoria = next((c for nome, c in iguais if desc.lower().startswith(nome.lower())),
                             iguais[0][1] if iguais else None)
        if categoria or completar:
            faltam[i] = categoria or PADRAO
    return faltam


def preencher_categorias(planilha, cartao, ano, mes, existentes, conhecidas, completar=False):
    """Completa as categorias vazias da aba. Devolve False se a coluna não for de categoria."""
    coluna = coluna_categoria(cartao)
    aba = f"[{cartao['nome']}] {MESES[mes - 1]} {ano}"
    cabecalho, categorias = planilha.ler_categorias(ano, mes, coluna)
    if cabecalho.strip() not in ("", "Categoria"):
        print(f"{aba}: a coluna {coluna} é '{cabecalho}', não 'Categoria'; categoria não gravada.")
        return False
    celulas = {} if cabecalho.strip() else {f"{coluna}1": "Categoria"}
    faltam = categorias_que_faltam(existentes, categorias, conhecidas, ano, completar)
    celulas.update({f"{coluna}{i + 2}": cat for i, cat in faltam.items()})
    if faltam:
        print(f"{aba}: {len(faltam)} categoria(s) preenchida(s)"
              f"{'' if planilha.gravar else ' (teste, nada gravado)'}")
        for i, cat in faltam.items():
            print(f"    {coluna}{i + 2:<4} {existentes[i][1]:<55}  {cat}")
    planilha.escrever_celulas(ano, mes, celulas)
    return True


def sincronizar_cartao(pluggy, planilha, cartao, desde, hoje, a_partir_de=None, depurar=False,
                       completar=False):
    fech = Fechamentos(planilha, cartao)
    contas = pluggy.contas_credito(cartao["item_id"])
    escolhidas = cartao.get("account_ids") or cartao.get("account_id") or []
    if isinstance(escolhidas, str):
        escolhidas = [escolhidas]
    if escolhidas:
        contas = [c for c in contas if c["id"] in escolhidas]
    if not contas:
        print(f"[{cartao['nome']}] nenhuma conta de cartão encontrada no item.")
        return

    por_aba = defaultdict(list)
    # Uma série de parcelas pode vir várias vezes (uma por fatura). Para
    # cada parcela, vale a que veio da fatura real, não a projetada.
    parcelas = {}
    fechadas = {}
    for conta in contas:
        faturas = pluggy.faturas(conta["id"])
        ultima_fechada = max(((v.year, v.month) for v in faturas.values()), default=None)
        sem_fatura = 0
        transacoes = pluggy.transacoes(conta["id"], desde)
        if depurar:
            print(f"[{cartao['nome']}] conta {conta.get('name')} final {conta.get('number')}:")
            for t in sorted(transacoes, key=lambda t: t["date"]):
                meta = t.get("creditCardMetadata") or {}
                print(f"    date={t['date']} purchaseDate={meta.get('purchaseDate')}"
                      f" -> dia usado {data_local(meta.get('purchaseDate') or t['date']):%d/%m}"
                      f" parcela={meta.get('installmentNumber')}/{meta.get('totalInstallments')}"
                      f" status={t.get('status')} bill={'sim' if meta.get('billId') else 'nao'}"
                      f" valor={t['amount']} {t.get('currencyCode') or ''}"
                      f" em_reais={t.get('amountInAccountCurrency')}"
                      f" categoria={t.get('category')} | {t.get('description')}")
        for t in transacoes:
            if float(t["amount"]) > 0 and (t.get("creditCardMetadata") or {}).get("billId") not in faturas:
                sem_fatura += 1
            for i, (aba, d, desc, v, cat, serie) in enumerate(linhas_da_transacao(t, fech, faturas)):
                if serie is None:
                    por_aba[aba].append((d, desc, v, cat))
                    continue
                fechadas[serie[0]] = ultima_fechada
                if serie not in parcelas or (i == 0 and parcelas[serie][1] != 0):
                    parcelas[serie] = ((aba, d, desc, v, cat), i)

    parcelas, avisos = adiar_parcelas(juntar_series(parcelas), fechadas)
    for (ano, mes), desc in avisos:
        print(f"[{cartao['nome']}] {MESES[mes - 1]} {ano}: a fatura fechou sem {desc}; a parcela "
              f"passa para o mês seguinte. Se ela já estava nesta aba, apague a linha.")
    # Todas as parcelas de uma série com a mesma data (a mais antiga vista).
    primeira = {}
    for (raiz, _j), ((_aba, d, *_), _i) in parcelas.items():
        primeira[raiz] = min(d, primeira.get(raiz, d))
    for (raiz, _j), ((aba, _d, desc, v, cat), _i) in parcelas.items():
        por_aba[aba].append((primeira[raiz], desc, v, cat))
    if depurar:
        return
    if not por_aba:
        print(f"[{cartao['nome']}] nenhum gasto nos últimos {(hoje - desde).days} dias.")

    if a_partir_de is None:
        aba_atual = fech.aba_da_compra(hoje)
        a_partir_de = proximo_mes(*aba_atual, -1)

    conhecidas = defaultdict(list)
    for compras in por_aba.values():
        for d, desc, v, cat in compras:
            conhecidas[(d.day, d.month, v)].append((limpar_descricao(desc)[0], cat))
    col_cat = coluna_categoria(cartao)
    if completar:
        for ano in sorted(ANOS_COM_CATEGORIA):
            for mes in range(1, 13):
                if planilha.tem_ano(ano) and (ano, mes) >= a_partir_de:
                    existentes = planilha.ler_bloco(ano, mes, cartao["colunas"])
                    preencher_categorias(planilha, cartao, ano, mes, existentes, conhecidas, True)
        return

    for (ano, mes) in sorted(por_aba):
        nome_aba = f"{MESES[mes - 1]} {ano}"
        if (ano, mes) < a_partir_de:
            print(f"[{cartao['nome']}] {MESES[mes - 1]} {ano}: {len(por_aba[(ano, mes)])} "
                  f"gasto(s) ignorado(s), aba anterior a {a_partir_de[1]:02d}/{a_partir_de[0]}.")
            continue
        if not planilha.tem_ano(ano):
            print(f"[{cartao['nome']}] {nome_aba}: sem planilha para {ano} no config, pulando.")
            continue

        existentes = planilha.ler_bloco(ano, mes, cartao["colunas"])
        ja_tem = Counter()
        parcelas_na_aba = set()
        for d_txt, desc_txt, v_txt in existentes:
            d = parse_data_planilha(d_txt, ano)
            v = parse_valor(v_txt)
            if d and v is not None:
                ja_tem[(d.day, d.month, v)] += 1
                parcelas_na_aba.add((nome_da_parcela(desc_txt), v))

        com_categoria = (ano in ANOS_COM_CATEGORIA and
                         preencher_categorias(planilha, cartao, ano, mes, existentes, conhecidas))

        sufixo = cartao.get("sufixo_descricao", "").strip()
        novas = []
        for d, desc, v, cat in sorted(por_aba[(ano, mes)]):
            # A data de algumas parcelas muda todo mês (a anuidade, por exemplo): o
            # mesmo nome, número de parcela e valor também contam como já lançada.
            nome = nome_da_parcela(desc)
            if nome and any((nome, vv) in parcelas_na_aba for _d, _m, vv in vizinhos(d, v)):
                ja_existe(ja_tem, d, v)
                continue
            if not ja_existe(ja_tem, d, v):
                novas.append([d.strftime("%d/%m/%Y"), f"{desc} {sufixo}" if sufixo else desc, v]
                             + ([cat] if com_categoria else []))

        if not novas:
            print(f"[{cartao['nome']}] {nome_aba}: nada novo.")
            continue

        # Primeira linha vazia depois do último gasto do bloco.
        ultima = max((i for i, l in enumerate(existentes) if any(c for c in l)),
                     default=-1)
        linha = ultima + 3  # +2 pelo cabeçalho na linha 1, +1 para a próxima
        ini, fim = cartao["colunas"].split(":")
        print(f"[{cartao['nome']}] {nome_aba}: {len(novas)} gasto(s) novo(s)"
              f"{'' if planilha.gravar else ' (teste, nada gravado)'}")
        for n in novas:
            print(f"    {n[0]}  {n[1]:<45}  R$ {n[2]:>10.2f}  {' '.join(n[3:])}")
        if com_categoria:
            fim = col_cat
        planilha.escrever(ano, mes, f"{ini}{linha}:{fim}{linha + len(novas) - 1}", novas)

    # Data de fechamento da fatura aberta, se a célula estiver vazia.
    for conta in contas:
        fecha = (conta.get("creditData") or {}).get("balanceCloseDate")
        if not fecha:
            continue
        d = data_local(fecha)
        ano, mes = proximo_mes(d.year, d.month, 1)
        if planilha.tem_ano(ano) and not planilha.ler_celula(ano, mes, cartao["celula_fechamento"]):
            print(f"[{cartao['nome']}] {MESES[mes - 1]} {ano}: fechamento {d:%d/%m/%Y}")
            planilha.escrever(ano, mes, cartao["celula_fechamento"], [[d.strftime("%d/%m/%Y")]])


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gravar", action="store_true",
                    help="grava na planilha (sem isso, só mostra o que faria)")
    ap.add_argument("--listar-contas", action="store_true",
                    help="lista os cartões de cada item_id do config e sai")
    ap.add_argument("--a-partir-de", metavar="MM/AAAA",
                    help="só mexe nas abas a partir deste mês (ex.: 01/2027). "
                         "Padrão: a fatura que acabou de fechar e as seguintes")
    ap.add_argument("--depurar", action="store_true",
                    help="mostra os dados brutos de cada transação e não grava nada")
    ap.add_argument("--completar-categorias", action="store_true",
                    help="só preenche as categorias vazias das compras já lançadas (o que a "
                         "Pluggy não conhecer vira Outros); não lança compras")
    ap.add_argument("--dias", type=int, default=75,
                    help="quantos dias para trás buscar (padrão 75)")
    args = ap.parse_args()

    with open(os.environ.get("CONFIG_CARTOES", "config_cartoes.json"), encoding="utf-8") as f:
        config = json.load(f)

    try:
        pluggy = Pluggy(os.environ["PLUGGY_CLIENT_ID"], os.environ["PLUGGY_CLIENT_SECRET"])
    except KeyError as e:
        sys.exit(f"Defina a variável de ambiente {e.args[0]}.")

    if args.listar_contas:
        for cartao in config["cartoes"]:
            print(f"{cartao['nome']} (item {cartao['item_id']}):")
            for c in pluggy.contas_credito(cartao["item_id"]):
                cd = c.get("creditData") or {}
                print(f"  account_id={c['id']}  {c.get('name')}  final {c.get('number')}"
                      f"  fecha {cd.get('balanceCloseDate')}  vence {cd.get('balanceDueDate')}")
        return

    planilha = Planilha(config["planilhas_por_ano"],
                        os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "keys.json"),
                        gravar=args.gravar)
    hoje = datetime.now(BRT).date()
    desde = hoje - timedelta(days=args.dias)
    a_partir_de = None
    if args.a_partir_de:
        m, a = args.a_partir_de.split("/")
        a_partir_de = (int(a), int(m))
    for cartao in config["cartoes"]:
        sincronizar_cartao(pluggy, planilha, cartao, desde, hoje, a_partir_de, args.depurar,
                           args.completar_categorias)


if __name__ == "__main__":
    main()
