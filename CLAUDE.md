# CLAUDE.md — Pós-venda do Bar São Paulo (barsp-posvenda)

Contexto para o Claude Code. Dono: Emerson (Bar São Paulo). Interface, mensagens e commits em **português do Brasil**.
Sistema **separado** do painel de gestão (barsp-gestao): não importar código nem usar o banco dele.

## Regras de segurança (obrigatórias)
- **Nunca** pedir, colar, imprimir ou gravar chaves, tokens, senhas ou códigos OAuth. Credenciais só nas variáveis do Railway.
- No código e nos testes, só **nomes** de variáveis, nomes e telefones fictícios.
- Telefone completo só no link do WhatsApp, no CSV interno e no botão "Ver telefone" (busca `/telefone/<id>` ao clicar,
  decidido pelo Emerson em 15/10/2026) e nas telas Não enviar (com o nome, Emerson, 17/10/2026) e Clientes (Emerson, 19/10/2026); no resto da tela use
  `lista.mascarar`.
- Nunca guardar respostas ou dados de clientes fora do banco do pós-venda.
- Antes de mudar algo grande, **confirmar o plano com o Emerson**.
- Decisões que dependem da API da Takeat: citar a página `.md` da documentação
  (ex.: `md/v1/referencia/pedidos/getTableSessionsV1.md`).

## Regras da pesquisa (instruções do projeto)
- Textos A, B e C em `lista.VERSOES`; ajustes só pequenos, mantendo o tom e a gramática.
- Fora da lista: iFood, sem celular, "não enviar", recebeu nos últimos 7 dias, telefone repetido.
- Versões equilibradas (nenhuma passa de metade da lista com 3+ clientes).
- Nunca prometer desconto, cortesia ou reembolso ao cliente; no máximo 2 emojis por mensagem.
- Nunca dizer ao cliente quantas vezes ele veio ou comprou ("terceira visita", "cliente fiel"): o número costuma estar
  errado (Emerson, 17/10/2026). O histórico vai só para a ação da equipe; a trava `_VISITAS` manda para revisão.
- Respostas: 🔴 0–5, 🟡 6–8, 🟢 9–10; elogio curto sem crítica ("ótimo", "tudo certo", 👍, ❤️) ou sugestão sem crítica = 9 estimada; neutra/ambígua ("ok", "oi", resposta automática) = 8 estimada; elogio claro com ressalva leve (sal, preço, demora, temperatura) = 9 ou 10 estimada (`respostas.eh_elogio_com_ressalva_leve`, Emerson, 13/11/2026); ressalva vai para Resumo e Ação.
- 🔴 nunca sai sozinha ("Revisar antes de enviar"). Resposta ligada só pelo telefone (DDD + 8 últimos dígitos);
  número que não está na lista fica em "Fora da lista". "PARAR" bloqueia o telefone.
  Mensagem que chegou antes de o envio do telefone ficar marcado como enviado (até 1 dia antes) é religada pelo
  telefone a cada minuto (`respostas.religar_fora_da_lista`, 07/12/2026).
- Áudio: o Claude não ouve. O id da mídia fica em `mensagens.midia_id` (o arquivo não é guardado; o painel busca na Meta
  ao tocar); áudio sem texto (`direcao="equipe"` escrito pela equipe ou `"transcrito"`) vai para "Revisar antes de enviar".
  Com `OPENAI_API_KEY`, o agendador transcreve cada áudio uma vez (`transcricao.py`, trava `transcrever:<id>`); o áudio
  vai para a OpenAI só para virar texto (decidido pelo Emerson em 15/10/2026).
- Respostas variam (Emerson, 03/11/2026): a IA recebe as respostas já mandadas nos últimos 28 dias (`respostas.respostas_recentes`)
  para não repetir abertura, agradecimento e despedida, e um jeito de abrir/fechar que muda toda semana (`ia.JEITOS_DA_SEMANA`).
  Só resposta automática do celular do cliente (`respostas.eh_resposta_automatica`: "Agradeço seu contato", "não estou
  disponível"...) = 8 estimada, sem resposta sugerida, em revisão (aguardar sem insistir; Emerson, 18/11/2026).
  O cartão mostra a conversa toda (`respostas.conversa`): a pesquisa e as nossas respostas já enviadas, e numera as
  mensagens do cliente ("2ª mensagem, depois da nossa resposta").
  Cliente que pergunta se fala com robô/IA (`respostas._PERGUNTA_ROBO`) vai para revisão: quem responde é a equipe.
- O Claude sugere nota/resumo/resposta/ação (`ia.py`); as travas (gravidade, revisão, vocabulário proibido,
  compensação, emojis, janela de 24 h) ficam no código (`respostas.py`), não no modelo.

## Aba Google (avaliações do Perfil da Empresa, Emerson, 27/10/2026)
- Respostas objetivas. Elogio: agradecer. Reclamação: pedir desculpas e a última frase pede uma nova oportunidade
  (trava `termina_com_nova_oportunidade`); nunca pedir para o cliente explicar nem chamar no privado (trava
  `_PEDE_EXPLICACAO`) (Emerson, 29/10/2026). Nunca agradecer pelas estrelas, pela nota ou pela avaliação: agradecer
  pela preferência, visita ou escolha (trava `_AGRADECE_ESTRELAS`, Emerson, 14/11/2026). As respostas não podem ser
  iguais (Emerson, 18/11/2026): a IA recebe as 30 últimas publicadas (`avaliacoes.respostas_recentes`) e um molde por
  avaliação (`avaliacoes.JEITOS`, pelo id); se sair parecida demais com uma publicada (`parecida_com`: texto ≥ 72% igual
  ou o mesmo fechamento), tenta de novo uma vez e, se continuar, vai para "Revisar antes de publicar". **Nunca** cupom, desconto, brinde,
  cortesia, reembolso ou nada grátis: trava `_COMPENSACAO` em `avaliacoes.py`, vale também na publicação manual.
- 4 e 5 estrelas sem alerta saem sozinhas (`GOOGLE_RESPOSTA_AUTOMATICA`, ligada por padrão a pedido do Emerson;
  `=0` desliga). 1 a 3 estrelas, sem estrelas, assunto grave (`_GRAVE`), pedido de dono pela IA ou qualquer trava
  ficam em "Revisar antes de publicar" e avisam por e-mail.
- Só as novas: avaliações criadas antes da primeira leitura (`rotinas` chave `google:inicio`) ficam "Antiga"; a
  sugestão pedida para uma antiga nunca sai sozinha (`so_sugerir`). Respondida direto no Google = "Já respondida".
- Leitura a cada 30 min (trava `google:leitura:<data>T<hora>:<00|30>`); resposta a cada minuto do agendador.

## Mapa do código (`posvenda/`)
| Arquivo | Papel |
|---|---|
| `lista.py` | Regras puras: comandas → clientes (prato principal; pedido só de acompanhamentos como arroz e feijão = "seu pedido", 08/12/2026; todos os itens do dia e o local: "Mesa 12" no salão por `table.table_number`, "Pedido #2163" no delivery por `session_number`; turno: abertura antes das 17h em São Paulo = Almoço, senão Janta, como no caixa diário), filtros, versões, mensagem, link `wa.me` |
| `servico.py` | Lista do dia no banco (gerar, obter, marcar enviado, não enviar, CSV); `preencher_itens` completa os itens das listas antigas |
| `db.py` | Tabelas SQLAlchemy (`envios`, `nao_enviados`, `bloqueios`, `buscas`, `mensagens`, `respostas`, `rotinas`, `contatos`); colunas novas em `_COLUNAS_NOVAS` |
| `takeat.py` | Cliente da Takeat (API key → token com escopo `table-sessions:read`; para a tela Clientes, `clube:read`) |
| `clientes.py` | Tela Clientes: todos os clientes com celular = Clube de Fidelidade do Takeat + quem deixou o celular numa comanda nos últimos 12 meses (tabela `contatos`, gravada pelo histórico; "Pedidos" = dias com comanda e "Total gasto" = soma de `visitas.valor`, contas com serviço `total_service_price`; iFood fora; 22/10/2026). Clube (`GET /v2/clube/clients`, `md/v1/referencia/clube-de-fidelidade/getClubeClientsV1PaginatedV2.md`), do que mais pediu (`visits`) para o que menos pediu, data do último pedido e prato favorito (do nosso histórico, nunca bebida ou acompanhamento; o `favorite_product` do Clube não é usado), busca por nome/telefone, seleção e botão que abre o `wa.me` com a mensagem, um cliente por vez (quem está em Não enviar não pode ser marcado); só em memória por 1 h. Cada mensagem aberta fica na tabela `mensagens_clientes` (histórico por cliente e "Mensagens enviadas pela aba Clientes"), separada das mensagens da pesquisa (`mensagens`/Respostas) |
| `whatsapp.py` | WhatsApp Cloud API (modelo, texto, situação e registro do número, download de áudio/foto) e leitura/assinatura do webhook |
| `ia.py` | Análise da resposta com o Claude (`claude-opus-5-5`, saída em JSON) |
| `respostas.py` | Mensagens recebidas, PARAR, análise, travas, envio da resposta, planilha |
| `historico.py` | Compras do cliente nos últimos 12 meses (dias com comanda, tabela `visitas`, com o prato principal do dia; `pratos_favoritos` = prato mais pedido, para a tela Clientes), lidas do Takeat em blocos de 3 dias (`historico_blocos`) pelo agendador |
| `transcricao.py` | Transcrição dos áudios (OpenAI `audio/transcriptions`, liga com `OPENAI_API_KEY`; modelo em `TRANSCRICAO_MODELO`) |
| `automacao.py` | Envio automático do dia (trava em `rotinas`), aviso de crítica por e-mail, leitura do histórico, agendador (thread) |
| `api_resumo.py` | `GET /api/resumo` (só leitura, `Authorization: Bearer PAINEL_API_TOKEN`): números do pós-venda por mês (enviadas, respostas, nota média, gravidades), sem nenhum dado de cliente, para o painel financeiro. `GET /api/reputacao` (mesmo token; aspas, espaços e quebra de linha em volta do `PAINEL_API_TOKEN` são ignorados, Dokploy 28/11/2026): o mesmo com NPS por mês, respostas em revisão e as avaliações do Google (média, estrelas, situação, últimas 60 com comentário e resposta publicada, **sem o autor**), para a área Reputação do Painel de gestão, que lê na hora e não grava (Emerson, 19/11/2026) |
| `crm.py` | `GET /api/crm` (mesmo token, em `api_resumo.py`): números dos clientes dos últimos 12 meses para o módulo CRM do Painel de gestão (Emerson, 28/11/2026), só contagens e somas, sem nome, telefone ou chave: base ativa, ativos (< 60 dias), em risco (2+ visitas, última entre 60 e 90 dias), perdidos (2+ visitas, > 90 dias), não voltaram (1 visita, > 90 dias), VIP (6+ visitas), novos no mês, ticket médio, frequência, mês a mês (novos × voltaram), pratos que mais trazem clientes e NPS por cliente (última nota) |
| `google_perfil.py` | API do Perfil da Empresa no Google: token pelo `GOOGLE_REFRESH_TOKEN` (escopo `business.manage`), local (`GOOGLE_LOCAL` ou o único da conta), `reviews.list` (v4) e `reviews.updateReply` |
| `avaliacoes.py` | Aba Google: tabela `avaliacoes_google`, leitura (novas/antigas/já respondidas), resposta com o Claude (`Respondedor`), travas, publicação e aviso por e-mail |
| `web.py` | Painel Flask: login, Envio, Respostas (por dia ou mês, com o NPS do mês: % de 9–10 − % de 0–6, notas estimadas entram), Não enviar, Google, WhatsApp (situação e registro do número com PIN, que não é gravado), CSV, webhook `/webhook/whatsapp`, `/saude` |

## Convenções
- Datas/horas: fuso `America/Sao_Paulo` (`lista.TZ`); no banco em UTC.
- A consulta do Takeat usa datas UTC e no máximo 3 dias; o dia da visita é o `start_time` em horário de São Paulo.
- Todos os testes devem passar antes de subir: `python -m pytest -q`
  (e `POSVENDA_TEST_PG=postgresql+psycopg://... python -m pytest -q tests/test_automacao.py` contra Postgres).
- `ENVIO_AUTOMATICO` e `RESPOSTA_AUTOMATICA` ficam desligados até o Emerson pedir.
