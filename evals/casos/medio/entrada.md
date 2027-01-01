ID feature-0102. Responsável: Bruno Lima. Funcionalidade nova no portal de clientes.

Objetivo: o cliente consegue exportar os próprios pedidos para conferir com a contabilidade, sem abrir chamado.

Regras já decididas:
- Só o perfil Administrador da Loja exporta. O perfil Vendedor não vê o botão e, se tentar pelo endereço, recebe recusa.
- A loja só exporta os pedidos dela, nunca os de outra loja.
- O período máximo é de 90 dias. Acima disso, avisar e não gerar.
- O arquivo é CSV e traz número, data, valor e nome do comprador.
- Sem pedidos no período, avisar "Nenhum pedido no período" e não gerar arquivo.
- Cada exportação fica registrada com quem exportou e quando.

O nome do comprador é dado pessoal. Uso por clientes, no portal.
Fora: agendar exportação e enviar por email.
