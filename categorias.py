"""Converte a categoria da Pluggy para as categorias da planilha de cartões.

Para mudar a categoria de um estabelecimento, acrescente uma linha em
POR_DESCRICAO. Para mudar uma categoria inteira da Pluggy, mexa em POR_PLUGGY.
"""

import re

# Exatamente os nomes da lista suspensa da planilha (ela é restrita).
CATEGORIAS = {
    "Alimentação", "Anuidade", "Assinatura", "Carro", "Casa", "Compras", "Gasolina",
    "Educação", "Eletrônicos", "Lazer", "Presentes", "Saúde", "Serviços", "Supermercado",
    "Vestuário", "Viagem", "Véi", "Estacionamento", "Outros",
}
PADRAO = "Outros"

# Vale antes da categoria da Pluggy: casos em que ela erra ou não diz o que
# interessa aqui. A descrição é comparada sem acentos e em minúsculas.
POR_DESCRICAO = [
    (r"anuidade", "Anuidade"),
    (r"clube (livelo|smiles)|smiles club", "Assinatura"),
    (r"anthropic|claude", "Assinatura"),                # a Pluggy manda como transferência
    (r"youse auto", "Carro"),                           # seguro do carro
    (r"barbearia|cashbarber", "Serviços"),              # vem como escola ou saúde
    (r"sayonara|ventura market|\bdog do\b", "Alimentação"),
    (r"televisao", "Eletrônicos"),                       # renomeada à mão
    (r"mercadolivre", "Compras"),                       # vem como telecomunicação
]

# Começo do categoryId da Pluggy -> categoria. Vale o código mais longo que
# servir: 19050001 (posto) vira Gasolina e o resto de 1905 vira Carro.
# O que não está aqui (impostos, juros, transferências, doações...) vira Outros.
POR_PLUGGY = {
    "07": "Serviços",
    "0702": "Educação",
    "0703": "Saúde",            # academia e bem-estar
    "0704": "Lazer",            # ingressos
    "08": "Compras",
    "0802": "Eletrônicos",
    "0804": "Vestuário",
    "0805": "Presentes",        # brinquedos
    "0808": "Educação",         # papelaria e uniforme
    "09": "Assinatura",
    "0901": "Lazer",            # jogos
    "10": "Supermercado",
    "11": "Alimentação",
    "12": "Viagem",
    "1203": "Assinatura",       # clube de milhas
    "1603": "Anuidade",
    "17": "Casa",
    "18": "Saúde",
    "1901": "Serviços",         # táxi e 99
    "1902": "Serviços",         # transporte público
    "1903": "Viagem",           # aluguel de carro
    "1905": "Carro",
    "19050001": "Gasolina",
    "19050002": "Estacionamento",
    "2002": "Casa",             # seguros
    "2003": "Saúde",
    "2004": "Carro",
    "21": "Lazer",
}


def categoria_por_descricao(descricao):
    """Categoria pela descrição (já sem acentos), ou None."""
    for padrao, categoria in POR_DESCRICAO:
        if re.search(padrao, descricao, re.I):
            return categoria
    return None


def converter(category_id, descricao=""):
    """Categoria da planilha para uma transação. Sem correspondência, Outros."""
    categoria = categoria_por_descricao(descricao)
    if categoria:
        return categoria
    codigo = str(category_id or "")
    for n in range(len(codigo), 1, -1):
        if codigo[:n] in POR_PLUGGY:
            return POR_PLUGGY[codigo[:n]]
    return PADRAO
