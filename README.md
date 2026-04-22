# RELAXE PDV Modular

Migracao do HTML unico para uma estrutura modular com backend Flask, banco SQLite e telas separadas por dominio.

## O que esta pronto

- Persistencia real em banco SQLite, sem depender de `localStorage`.
- Login com perfis `admin`, `manager` e `seller`.
- Cadastro de produtos com `preco`, `custo` e `estoque`.
- Lucro calculado por venda e consolidado por periodo e colecao.
- Auditoria de estoque com movimentacoes de `entry`, `exit` e `adjust`.
- Financeiro com despesas, debitos e recebimentos.
- Importacao do backup JSON do sistema legado e exportacao do backup atual.
- Importacao do ZIP NEX para atualizar catalogo e estoque por SKU.
- Catalogo e clientes iniciais carregados a partir do HTML legado quando o banco nasce vazio.

## Como rodar

```powershell
python -m pip install -r requirements.txt
python run.py
```

Abra `http://127.0.0.1:5000`.

## Usuarios iniciais

- `admin` / `admin123`
- `gerente` / `gerente123`
- `vendedor` / `vendedor123`

## Observacoes

- O arquivo legado [relaxe-pdv (4).html](</c:/Users/jadil/Downloads/PDV RLX/relaxe-pdv (4).html>) foi mantido como referencia.
- Backups `.zip` do NEX podem ser importados pela tela `Usuarios`, na area `Backup NEX`.
- No backup legado antigo nao existe custo historico por item; ao importar, o custo entra como `0` quando nao vier no arquivo. Isso afeta lucro retroativo ate voce ajustar os custos dos produtos.
- A auditoria formal de estoque passa a valer a partir da base importada ou da nova operacao feita nesta versao.
