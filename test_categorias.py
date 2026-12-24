"""Testes da categoria. Rode com: python -m unittest test_categorias"""

import unittest
from datetime import date

import pluggy_cartoes as pc
from categorias import CATEGORIAS, POR_DESCRICAO, POR_PLUGGY, converter


class PlanilhaFalsa:
    gravar = True

    def __init__(self, linhas, categorias, cabecalho="Categoria"):
        self.linhas, self.categorias, self.cabecalho = linhas, categorias, cabecalho
        self.celulas, self.blocos = {}, {}

    def tem_ano(self, ano):
        return ano == 2027

    def ler_celula(self, *_):
        return None

    def ler_bloco(self, ano, mes, _colunas):
        return self.linhas if mes == 1 else []

    def ler_categorias(self, ano, mes, _coluna):
        return self.cabecalho, self.categorias if mes == 1 else []

    def escrever_celulas(self, ano, mes, celulas):
        self.celulas.update({(mes, k): v for k, v in celulas.items()})

    def escrever(self, ano, mes, faixa, valores):
        self.blocos[(mes, faixa)] = valores


class PluggyFalsa:
    def __init__(self, transacoes, faturas=None):
        self.t, self.f = transacoes, faturas or {}

    def contas_credito(self, _item):
        return [{"id": "c"}]

    def faturas(self, _conta):
        return self.f

    def transacoes(self, _conta, _desde):
        return self.t


CARTAO = {"nome": "X", "item_id": "i", "colunas": "H:J", "celula_fechamento": "F11",
          "dia_fechamento": 26}
COMPRAS = [
    {"date": "2026-12-01", "amount": 50.0, "description": "POSTO PONTAO", "categoryId": "19050001"},
    {"date": "2026-12-05", "amount": 97.4, "description": "RENNER 1/3", "categoryId": "08040000"},
]


def rodar(planilha, **kw):
    rodar_com(planilha, COMPRAS, **kw)


def rodar_com(planilha, compras, faturas=None, **kw):
    pc.sincronizar_cartao(PluggyFalsa(compras, faturas), planilha, CARTAO, date(2026, 10, 1),
                          date(2026, 12, 17), (2027, 1), **kw)


class TestCategorias(unittest.TestCase):
    def test_so_nomes_da_lista(self):
        self.assertLessEqual(set(POR_PLUGGY.values()) | {c for _, c in POR_DESCRICAO}, CATEGORIAS)

    def test_conversao(self):
        for codigo, descricao, esperado in [
                ("19050001", "POSTO", "Gasolina"), ("19050002", "PARK", "Estacionamento"),
                ("19050005", "BATERIAS", "Carro"), ("200400000", "SEGURO", "Carro"),
                ("10000000", "SUPER ADEGA", "Supermercado"),
                ("10000000", "Sayonara Gourmet", "Alimentação"),
                ("05000000", "ANTHROPIC", "Assinatura"), ("05000000", "PIX", "Outros"),
                ("99999999", "X", "Outros"), (None, "X", "Outros")]:
            self.assertEqual(converter(codigo, descricao), esperado)

    def test_compra_nova_e_parcelas_com_categoria(self):
        p = PlanilhaFalsa([], [])
        rodar(p)
        self.assertEqual(p.blocos[(1, "H2:K3")], [
            ["01/12/2026", "POSTO PONTAO", 50.0, "Gasolina"],
            ["05/12/2026", "RENNER 1/3", 97.4, "Vestuário"]])
        for mes, k in ((2, 2), (3, 3)):
            self.assertEqual(p.blocos[(mes, "H2:K2")],
                             [["05/12/2026", f"RENNER {k}/3", 97.4, "Vestuário"]])

    def test_banco_pulou_um_mes(self):
        def compra(k, valor, data):
            return {"date": data, "amount": valor, "description": f"CENTAURO PARC 0{k}/03",
                    "categoryId": "08070000", "creditCardMetadata": {"purchaseDate": "2026-10-22"}}
        p = PlanilhaFalsa([["23/10/2026", "CENTAURO 3/3", "R$ 126,67"]], ["Compras"])
        rodar_com(p, [compra(1, 126.67, "2026-10-22"), compra(2, 126.65, "2026-11-26")])
        self.assertEqual(p.blocos, {
            (2, "H2:K2"): [["22/10/2026", "CENTAURO 3/3", 126.65, "Compras"]]})

    def test_fatura_fechou_sem_a_parcela(self):
        compra = {"date": "2026-11-24", "amount": 69.18, "description": "SOLE PARC 01/03",
                  "categoryId": "08040000", "creditCardMetadata": {"billId": "dez"}}
        dez, jan, fev = date(2026, 12, 6), date(2027, 1, 6), date(2027, 2, 6)

        def abas(faturas):
            p = PlanilhaFalsa([], [])
            rodar_com(p, [compra], faturas)
            return {mes: linhas[0][1] for (mes, _), linhas in p.blocos.items()}
        self.assertEqual(abas({"dez": dez}), {1: "SOLE 2/3", 2: "SOLE 3/3"})
        self.assertEqual(abas({"dez": dez, "jan": jan}), {2: "SOLE 2/3", 3: "SOLE 3/3"})
        # Duas faturas sem a parcela: não fica adiando para sempre.
        self.assertEqual(abas({"dez": dez, "jan": jan, "fev": fev}), {1: "SOLE 2/3", 2: "SOLE 3/3"})

    def test_parcela_com_data_que_muda(self):
        p = PlanilhaFalsa([["26/10/2026", "ANUIDADE TIT- BR 12/12 Thaíse", "R$ 99,00"]], ["Anuidade"])
        rodar_com(p, [{"date": "2026-11-24", "amount": 99.0, "description": "ANUIDADE TIT-PARC 11/12 BR",
                       "creditCardMetadata": {"billId": "dez"}}], {"dez": date(2026, 12, 6)})
        self.assertEqual(p.blocos, {})

    def test_folga_de_valor(self):
        for valor, igual in ((126.67, True), (126.65, True), (126.63, True), (126.62, False)):
            self.assertIs(pc.ja_existe(pc.Counter({(23, 10, valor): 1}), date(2026, 10, 22), 126.65),
                          igual)

    def test_parcela_colada_no_nome(self):
        def compra(k, data):
            return {"date": data, "amount": 557.46, "description": f"SMILES FIDEL*CARBA0{k}/02",
                    "categoryId": "12010000", "creditCardMetadata": {
                        "purchaseDate": "2026-12-21T17:33:02.000Z",
                        "installmentNumber": k, "totalInstallments": 2}}
        seguro = {"date": "2026-12-13", "amount": 299.49, "description": "YOUSE AUTO*3652-03/24",
                  "categoryId": "20000000"}
        p = PlanilhaFalsa([], [])
        pc.sincronizar_cartao(
            PluggyFalsa([compra(2, "2027-01-28T03:00:00.000Z"),
                         compra(1, "2026-12-21T17:33:02.000Z"), seguro]),
            p, {**CARTAO, "dia_fechamento": 30}, date(2026, 10, 1), date(2026, 12, 24), (2027, 1))
        self.assertEqual(p.blocos, {
            (1, "H2:K3"): [["13/12/2026", "YOUSE AUTO*3652-03/24", 299.49, "Carro"],
                           ["21/12/2026", "SMILES FIDEL*CARBA 1/2", 557.46, "Viagem"]],
            (2, "H2:K2"): [["21/12/2026", "SMILES FIDEL*CARBA 2/2", 557.46, "Viagem"]]})

    def test_completa_sem_regravar_nem_trocar(self):
        p = PlanilhaFalsa([["01/12", "Posto renomeado", "R$ 50,00"],
                           ["05/12/2026", "Renner 1/3", "97,4"],
                           ["02/02", "Feito à mão", "R$ 10,00"]], ["", "Presentes"])
        rodar(p)
        self.assertEqual(p.celulas, {(1, "K2"): "Gasolina"})
        self.assertNotIn(1, [mes for mes, _ in p.blocos])

    def test_completar_usa_outros_e_nao_lanca(self):
        p = PlanilhaFalsa([["02/02", "Feito à mão", "R$ 10,00"], ["", "DEADLINE", ""]], [])
        rodar(p, completar=True)
        self.assertEqual((p.celulas, p.blocos), ({(1, "K2"): "Outros"}, {}))

    def test_coluna_que_nao_e_de_categoria(self):
        p = PlanilhaFalsa([], [], cabecalho="Total")
        rodar(p)
        self.assertEqual(p.celulas, {})
        self.assertIn((1, "H2:J3"), p.blocos)


if __name__ == "__main__":
    unittest.main()
