function transferExpenses() {
  // IDs das planilhas
  var origem = SpreadsheetApp.openById('1Z3IYCiewkYYDhxbTDV9iYHOm3Y93kyA1em973X5toYI');
  var destino = SpreadsheetApp.openById('1yPX8gSZN6Yh45wOEV6iARkkugIdGVCYkAqYZHhrZTGQ');

  origem.getSheets().forEach(function (aba) {
    // Lê a aba inteira de uma vez
    var dados = aba.getDataRange().getValues();

    // Monta as linhas da Thaíse na memória
    var linhas = [['Data', 'Descrição', 'Valor']];
    var total = 0;
    for (var i = 1; i < dados.length; i++) {
      var data = dados[i][1];       // coluna B
      var descricao = dados[i][2];  // coluna C
      var valor = dados[i][3];      // coluna D
      if (typeof descricao !== 'string' || descricao.indexOf('Thaíse') === -1) continue;
      linhas.push([data, descricao.replace('Thaíse', '').trim(), valor]);
      total += Number(valor) || 0;
    }

    // Grava tudo de uma vez na aba de destino
    var alvo = destino.getSheetByName(aba.getName()) || destino.insertSheet(aba.getName());
    alvo.clearContents();
    alvo.getRange(1, 1, linhas.length, 3).setValues(linhas);
    alvo.getRange('E2:E3').setValues([['Total'], [total]]);
  });

  // Marca a revisão para o n8n mandar a mensagem da Thaíse
  var controle = destino.getSheetByName('Controle') || destino.insertSheet('Controle');
  controle.getRange('A1:B1').setValues([['Última revisão', new Date()]]);
}
