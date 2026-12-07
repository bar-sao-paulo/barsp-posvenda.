"""Modo 2 (Relatório) automático: respostas que chegam pelo WhatsApp viram a planilha do dia.

Regras (instruções do projeto Pós-venda):
- Cada resposta é ligada ao cliente pelo telefone; número que não está na lista fica em "Fora da lista".
- Gravidade: 🔴 Crítico = nota 0 a 5 | 🟡 Atenção = 6 a 8 | 🟢 Positivo = 9 e 10.
- Resposta curta só de elogio ("ótimo", "tudo certo", 👍, ❤️), sem crítica: nota estimada 9 (🟢).
  Sugestão sem crítica nem pedido: nota estimada 9 (decidido pelo Emerson em 14/10/2026).
- Elogio claro com uma ressalva leve (sal, preço, demora, temperatura), sem nota: nota estimada pelo menos 9 (🟢),
  com a ressalva no Resumo e na Ação (decidido pelo Emerson em 13/11/2026).
- Resposta neutra ou ambígua ("ok", "oi", resposta automática): nota estimada 8 (🟡).
- 🔴 nunca é respondida de forma automática: sai como "Revisar antes de enviar".
- Nunca prometer compensação, nem usar o vocabulário proibido; no máximo 2 emojis.
- Ordem da planilha: menor nota primeiro; no empate, nota real antes da estimada e, depois, quem tem mais compras no bar nos últimos 12 meses.
"""
from __future__ import annotations

import csv
import io
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import and_, insert, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from . import historico, lista
from .db import envios, mensagens, respostas
from .ia import Analise, IAErro, jeito_da_semana

log = logging.getLogger(__name__)

AGUARDANDO = "Aguardando análise"
REVISAR = "Revisar antes de enviar"
PODE_ENVIAR = "Pode enviar"
RESPONDIDO = "Respondido"
IGNORADO = "Ignorado"

CRITICO, ATENCAO, POSITIVO = "🔴 Crítico", "🟡 Atenção", "🟢 Positivo"

JANELA_RESPOSTA = timedelta(hours=24)   # regra do WhatsApp para texto livre
DIAS_PARA_LIGAR = 7                     # resposta liga ao envio feito nos últimos 7 dias
ESPERA_PADRAO = timedelta(minutes=10)   # espera o cliente terminar de escrever antes de analisar

PALAVRAS_PARAR = {"parar", "pare", "sair", "stop", "cancelar", "descadastrar", "nao quero receber"}
CONFIRMACAO_PARAR = "Pronto, você não vai mais receber nossas pesquisas. Obrigada pelo aviso!"

_PROIBIDAS = ("prezado cliente", "lamentamos o transtorno", "infelizmente", "conforme", "informamos que")
_COMPENSACAO = re.compile(r"\b(desconto|cortesia|brinde|reembols\w*|estorn\w*|gr[aá]tis|de gra[cç]a|"
                          r"devolu[cç][aã]o|devolver (o|seu) dinheiro|voucher|cupom)\b", re.IGNORECASE)
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF]")
_AMBIGUAS = {"ok", "okay", "blz", "beleza", "de boa", "td bem", "tudo bem", "show", "top", "certo", "ta", "sim"}

# Elogio curto: o que sobra depois de tirar cumprimentos precisa ser uma destas expressões (ou só emoji positivo).
_POSITIVAS = {"otimo", "otima", "tudo certo", "tudo bem", "tudo otimo", "tudo perfeito", "tudo bom", "perfeito",
              "perfeita", "excelente", "bom", "boa", "show", "top", "maravilha", "maravilhoso", "maravilhosa",
              "adorei", "amei", "gostei", "gostamos", "amamos", "adoramos", "joia", "beleza", "blz", "de boa",
              "massa", "sensacional", "nota mil", "tudo top", "tudo show", "tudo maravilhoso", "delicia", "uma delicia"}
_CUMPRIMENTOS = re.compile(r"\b(oi+|ola|opa|bom dia|boa tarde|boa noite|thais|obrigad[oa]s?|valeu|e ai|"
                           r"tava|estava|estavam|esta|ta|foi|foram|muito|mt|mto|sim|tambem|tb|e|o|a|os|as|de novo)\b")
_EMOJI_POSITIVO = set("👍👌👏🙌🙏❤💖💗💕💓💞💘💝💛💚💙💜🧡🤍😍🥰😘😊😁😀😃😄🙂☺🤩😋🔥💯⭐🌟✨✅🍺🍻🥂")


def eh_positiva_curta(textos: list[str]) -> bool:
    """Só elogio curto, sem crítica ("ótimo", "tava td bem", "boa tarde Thais, tudo certo", 👍, ❤️)."""
    junto = " ".join(textos)
    emojis = [c for c in junto if _EMOJI.match(c) and not 0x1F3FB <= ord(c) <= 0x1F3FF]
    if any(c not in _EMOJI_POSITIVO for c in emojis):
        return False  # emoji triste, bravo etc.
    texto = re.sub(r"[^\w\s]", " ", lista.sem_acento(_EMOJI.sub(" ", junto)).lower())
    texto = re.sub(r"\btd\b", "tudo", texto)
    texto = " ".join(_CUMPRIMENTOS.sub(" ", texto).split())
    return texto in _POSITIVAS or (not texto and bool(emojis))


# Elogio claro com ressalva leve (Emerson, 13/11/2026): "eu gostei muito, só achei um acima do sal" é 9 ou 10.
_ELOGIO_CLARO = re.compile(r"\b(gostei|gostamos|amei|amamos|adorei|adoramos|curti|curtimos|aprovado|aprovei|"
                           r"(muito|mt|mto|super|bem) (bom|boa|gostoso|gostosa)|(tudo|tava|estava|foi) "
                           r"(otimo|otima|perfeito|perfeita|excelente|maravilhoso|delicioso|deliciosa|top|show)|"
                           r"delicios[oa]|uma delicia|excelente|maravilhos[oa]|sensacional)\b")
_RESSALVA_LEVE = re.compile(r"\b(sal|salgad[oa]s?|preco|car[oa]s?|caro demais|demor\w*|frio|fria|morno|morna|"
                            r"gelad[oa]|quente|temperatura|porcao|pouc[oa]|doce demais|apimentad[oa]|"
                            r"pimenta|tempero|barulho|fila)\b")
_CRITICA_FORTE = re.compile(r"\b(nao gostei|nao gostamos|ruim|pessim[oa]|horrivel|nojo|nojent[oa]|cru|crua|"
                            r"estragad[oa]|azed[oa]|podre|cabelo|inseto|barata|passei mal|passamos mal|intoxica\w*|"
                            r"vomit\w*|diarreia|nunca mais|decepcion\w*|grosseir[oa]|grosso|mal educad[oa]|"
                            r"errad[oa]|faltou|faltando|veio sem|nao veio|reembolso|dinheiro de volta|cancel\w*|"
                            r"reclama\w*|absurdo|queimad[oa])\b")


def eh_elogio_com_ressalva_leve(textos: list[str]) -> bool:
    """O cliente diz claramente que gostou e só faz uma ressalva leve (sal, preço, demora, temperatura etc.)."""
    junto = " ".join(textos)
    emojis = [c for c in junto if _EMOJI.match(c) and not 0x1F3FB <= ord(c) <= 0x1F3FF]
    if any(c not in _EMOJI_POSITIVO for c in emojis):
        return False
    texto = " ".join(re.sub(r"[^\w\s]", " ", lista.sem_acento(_EMOJI.sub(" ", junto)).lower()).split())
    return (bool(_ELOGIO_CLARO.search(texto)) and bool(_RESSALVA_LEVE.search(texto))
            and not _CRITICA_FORTE.search(texto))


Classificar = Callable[[dict[str, Any], list[str], str], Analise]


def agora_utc() -> datetime:
    return datetime.now(timezone.utc)


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


chave_telefone = lista.chave_telefone


def gravidade(nota: int | None) -> str:
    if nota is None:
        return ""
    return CRITICO if nota <= 5 else ATENCAO if nota <= 8 else POSITIVO


def eh_ambigua(textos: list[str]) -> bool:
    junto = " ".join(textos).strip()
    sem_emoji = _EMOJI.sub("", junto)
    limpo = re.sub(r"[^\w\s]", "", lista.sem_acento(sem_emoji)).strip()
    return not limpo or limpo in _AMBIGUAS


def eh_pedido_para_parar(texto: str) -> bool:
    limpo = re.sub(r"[^\w\s]", "", lista.sem_acento(texto or "")).strip()
    return limpo in PALAVRAS_PARAR


# Número de visitas/compras na resposta ao cliente (decidido pelo Emerson em 17/10/2026: o número costuma estar
# errado). Comparado sem acento e em minúsculas.
_ORDINAIS = r"(primeira|segunda|terceira|quarta|quinta|sexta|setima|oitava|nona|decima|\d+\s*[aºª]?)"
_CONTAGEM = r"(\d+|duas|dois|tres|quatro|cinco|seis|sete|oito|nove|dez|varias|muitas)"
_VISITAS = re.compile(
    rf"\b{_ORDINAIS}\s+(visita|vez|compra|pedido)\b"
    rf"|\b{_CONTAGEM}\s+(visitas|vezes|compras|pedidos)\b"
    r"|\bcliente\s+(fiel|frequente|assiduo|de casa)\b|\bja\s+e\s+de\s+casa\b|\bsempre\s+vem\b"
)


# Cliente perguntando se fala com robô/IA: quem responde é a equipe, nunca a IA (Emerson, 03/11/2026).
_PERGUNTA_ROBO = re.compile(
    r"\b(robo|robozinho|bot|chatbot|chat ?gpt)\b|inteligencia artificial|\b(e|eh)\s+(uma\s+)?ia\b"
    r"|\b(e|eh)\s+automatic[oa]\b|\b(pessoa|humano|humana)\s+(de verdade|real)\b|\b(e|eh)\s+(uma\s+)?maquina\b")


# Resposta automática do celular do cliente (WhatsApp Business: saudação ou "ausente"). Não é avaliação da visita:
# a equipe aguarda, sem resposta sugerida (Emerson, 18/11/2026). Comparado sem acento e em minúsculas.
_AUTOMATICA = re.compile(
    r"agradeco (o |a |pelo |pela )?(seu |sua )?(contato|mensagem)|obrigad[oa] (pelo|por entrar em) contato"
    r"|nao (estou|estamos) disponive(l|is)|(responderei|retornarei|responderemos|retornaremos|respondo|retorno)"
    r" (assim que|o mais rapido|em breve|logo)|mensagem automatica|resposta automatica|fora do (nosso )?horario"
    r"|no momento nao (posso|podemos|consigo)|como (posso|podemos) (te )?ajudar|em que (posso|podemos) ajudar")


def eh_resposta_automatica(textos: list[str]) -> bool:
    """Todas as mensagens do cliente são respostas automáticas do celular dele (nenhuma fala da visita)."""
    textos = [t for t in textos if (t or "").strip()]
    return bool(textos) and all(_AUTOMATICA.search(lista.sem_acento(t).lower()) for t in textos)


MOTIVO_AUTOMATICA = "só resposta automática do celular do cliente: aguarde, não precisa responder"


def perguntou_se_e_robo(textos: list[str]) -> bool:
    return any(_PERGUNTA_ROBO.search(lista.sem_acento(t or "")) for t in textos)


def respostas_recentes(engine: Engine, agora: datetime | None = None, dias: int = 28, limite: int = 25) -> list[str]:
    """Respostas que já mandamos aos clientes (mais novas primeiro), para a IA não repetir o molde."""
    desde = (agora or agora_utc()) - timedelta(days=dias)
    with engine.connect() as con:
        return [r.texto for r in con.execute(
            select(mensagens.c.texto).where(and_(mensagens.c.direcao == "saida", mensagens.c.criado_em >= desde))
            .order_by(mensagens.c.criado_em.desc()).limit(limite)) if r.texto]


def problemas_na_resposta(texto: str) -> list[str]:
    """Motivos para a resposta sugerida não sair sozinha."""
    motivos = []
    baixo = lista.sem_acento(texto or "")
    if not baixo.strip():
        motivos.append("resposta vazia")
    if any(lista.sem_acento(p) in baixo for p in _PROIBIDAS):
        motivos.append("usa vocabulário proibido")
    if _COMPENSACAO.search(texto or ""):
        motivos.append("fala em compensação")
    if len(_EMOJI.findall(texto or "")) > 2:
        motivos.append("mais de 2 emojis")
    if _VISITAS.search(baixo):
        motivos.append("fala quantas vezes o cliente veio")
    return motivos


# --------------------------------------------------------------------------- mensagens recebidas
def envio_do_telefone(engine: Engine, telefone: str, quando: datetime) -> dict[str, Any] | None:
    """Envio mais recente para esse telefone nos últimos 7 dias (ligação só pelo telefone)."""
    chave = chave_telefone(telefone)
    with engine.connect() as con:
        rows = con.execute(select(envios).where(and_(
            envios.c.enviado_em.is_not(None),
            envios.c.enviado_em >= quando - timedelta(days=DIAS_PARA_LIGAR),
        )).order_by(envios.c.enviado_em.desc()))
        for r in rows:
            if chave_telefone(r.telefone) == chave:
                return dict(r._mapping)
    return None


@dataclass
class Resultado:
    acao: str  # "duplicada", "fora_da_lista", "parar", "resposta"
    envio_id: int | None = None


def registrar_recebida(engine: Engine, telefone: str, texto: str, wa_id: str, quando: datetime,
                       enviar_texto: Callable[[str, str], str] | None = None,
                       bloquear: Callable[[str], Any] | None = None, midia_id: str = "",
                       midia_tipo: str = "") -> Resultado:
    envio = envio_do_telefone(engine, telefone, quando)
    envio_id = envio["id"] if envio else None
    try:
        with engine.begin() as con:
            con.execute(insert(mensagens).values(telefone=telefone, envio_id=envio_id, direcao="entrada",
                                                 texto=texto, wa_id=wa_id or None, criado_em=quando,
                                                 midia_id=midia_id or None, midia_tipo=midia_tipo or None))
    except IntegrityError:
        return Resultado("duplicada", envio_id)  # o WhatsApp pode reenviar o mesmo evento

    if eh_pedido_para_parar(texto):
        if bloquear:
            bloquear(envio["telefone"] if envio else telefone)
        if enviar_texto:
            try:
                wa = enviar_texto(telefone, CONFIRMACAO_PARAR)
                _gravar_saida(engine, telefone, envio_id, CONFIRMACAO_PARAR, wa)
            except Exception:
                log.exception("Falha ao confirmar o PARAR")
        if envio:
            _salvar_resposta(engine, envio_id, quando, status=IGNORADO, resumo="Pediu para não receber mais a pesquisa",
                             motivo="Cliente respondeu PARAR")
        return Resultado("parar", envio_id)

    if not envio:
        return Resultado("fora_da_lista")
    _salvar_resposta(engine, envio_id, quando, status=AGUARDANDO)
    return Resultado("resposta", envio_id)


MARCADO_DEPOIS = timedelta(days=1)  # envio marcado como enviado até 1 dia depois da resposta do cliente


def religar_fora_da_lista(engine: Engine, agora: datetime | None = None) -> int:
    """Liga ao cliente as mensagens que caíram em "Fora da lista" porque chegaram antes de o envio daquele
    telefone estar marcado como enviado (ex.: a pesquisa saiu e o "✓ enviado" só foi gravado depois).
    Ligação só pelo telefone (DDD + 8 últimos dígitos), como em `registrar_recebida`; quem não está em nenhuma
    lista continua fora. Roda a cada minuto no agendador e ao marcar um envio. Devolve quantas foram ligadas."""
    agora = agora or agora_utc()
    with engine.connect() as con:
        soltas = [dict(r._mapping) for r in con.execute(select(mensagens).where(and_(
            mensagens.c.envio_id.is_(None), mensagens.c.direcao == "entrada",
            mensagens.c.criado_em >= agora - timedelta(days=DIAS_PARA_LIGAR))).order_by(mensagens.c.criado_em))]
        if not soltas:
            return 0
        enviados = [dict(r._mapping) for r in con.execute(select(envios.c.id, envios.c.telefone, envios.c.enviado_em)
                    .where(and_(envios.c.enviado_em.is_not(None),
                                envios.c.enviado_em >= agora - timedelta(days=2 * DIAS_PARA_LIGAR))))]
    por_chave: dict[str, list[dict[str, Any]]] = {}
    for e in enviados:
        por_chave.setdefault(chave_telefone(e["telefone"]), []).append(e)
    ligadas = 0
    for m in soltas:
        quando = _utc(m["criado_em"])
        candidatos = [e for e in por_chave.get(chave_telefone(m["telefone"]), [])
                      if quando - timedelta(days=DIAS_PARA_LIGAR) <= _utc(e["enviado_em"]) <= quando + MARCADO_DEPOIS]
        if not candidatos:
            continue
        antes = [e for e in candidatos if _utc(e["enviado_em"]) <= quando]
        envio = (max(antes, key=lambda e: _utc(e["enviado_em"])) if antes
                 else min(candidatos, key=lambda e: _utc(e["enviado_em"])))
        with engine.begin() as con:
            con.execute(update(mensagens).where(mensagens.c.id == m["id"]).values(envio_id=envio["id"]))
        if eh_pedido_para_parar(m["texto"]):  # o bloqueio já foi feito quando a mensagem chegou
            _salvar_resposta(engine, envio["id"], quando, status=IGNORADO,
                             resumo="Pediu para não receber mais a pesquisa", motivo="Cliente respondeu PARAR")
        else:
            _salvar_resposta(engine, envio["id"], quando, status=AGUARDANDO)
        ligadas += 1
    if ligadas:
        log.info("%s mensagem(ns) de Fora da lista ligada(s) ao envio do mesmo telefone.", ligadas)
    return ligadas


def _salvar_resposta(engine: Engine, envio_id: int, quando: datetime, *, status: str, resumo: str = "",
                     motivo: str = "") -> None:
    with engine.begin() as con:
        atual = con.execute(select(respostas).where(respostas.c.envio_id == envio_id)).first()
        if atual is None:
            con.execute(insert(respostas).values(envio_id=envio_id, status=status, resumo=resumo,
                                                 motivo_revisao=motivo, ultima_mensagem_em=quando))
        elif atual.status != IGNORADO or status == IGNORADO:
            con.execute(update(respostas).where(respostas.c.id == atual.id).values(
                status=status, ultima_mensagem_em=quando,
                **({"resumo": resumo, "motivo_revisao": motivo} if resumo or motivo else {})))


def _gravar_saida(engine: Engine, telefone: str, envio_id: int | None, texto: str, wa_id: str,
                  quando: datetime | None = None) -> None:
    with engine.begin() as con:
        con.execute(insert(mensagens).values(telefone=telefone, envio_id=envio_id, direcao="saida", texto=texto,
                                             wa_id=wa_id or None, criado_em=quando or agora_utc()))


def atualizar_situacao(engine: Engine, wa_id: str, status: str, erro: str = "") -> None:
    """Situação do envio da pesquisa (sent/delivered/read/failed) vinda do webhook."""
    if not wa_id:
        return
    valores: dict[str, Any] = {"wa_status": status[:20]}
    if status == "failed":
        valores["erro"] = (erro or "O WhatsApp não entregou a mensagem.")[:300]
    with engine.begin() as con:
        con.execute(update(envios).where(envios.c.wa_message_id == wa_id).values(**valores))


# --------------------------------------------------------------------------- análise e resposta
def historico_cliente(engine: Engine, envio: dict[str, Any]) -> tuple[str, int]:
    """Compras do cliente no bar nos 12 meses até a visita (histórico de comandas do Takeat)."""
    return historico.compras(engine, [(envio["telefone"], envio["data_visita"])])[0]


PREFIXO_AUDIO = "O cliente disse no áudio (escrito pela equipe): "
PREFIXO_TRANSCRITO = "O cliente disse no áudio (transcrição automática): "
ANOTACOES = ("equipe", "transcrito")  # texto de um áudio: escrito por alguém da equipe ou pela transcrição


def falas_do_cliente(engine: Engine, envio_id: int) -> list[dict[str, Any]]:
    """Mensagens do cliente e o que a equipe escreveu ao ouvir um áudio, em ordem."""
    with engine.connect() as con:
        return [dict(r._mapping) for r in con.execute(
            select(mensagens.c.id, mensagens.c.texto, mensagens.c.direcao, mensagens.c.midia_id, mensagens.c.midia_tipo)
            .where(and_(mensagens.c.envio_id == envio_id, mensagens.c.direcao.in_(("entrada", *ANOTACOES))))
            .order_by(mensagens.c.criado_em, mensagens.c.id))]


def conversa(engine: Engine, envio: dict[str, Any]) -> list[dict[str, Any]]:
    """Tudo o que já foi trocado com o cliente nesse envio, em ordem: a pesquisa que mandamos, as mensagens dele e
    as nossas respostas. Cada mensagem do cliente leva `numero` (1ª, 2ª...) e `depois_da_nossa` quando chegou
    depois de uma resposta nossa (Emerson, 18/11/2026)."""
    itens: list[dict[str, Any]] = []
    if envio.get("enviado_em"):
        itens.append({"direcao": "pesquisa", "texto": envio.get("mensagem") or "", "criado_em": envio["enviado_em"],
                      "id": 0, "midia_id": None, "midia_tipo": None})
    with engine.connect() as con:
        itens += [dict(r._mapping) for r in con.execute(
            select(mensagens.c.id, mensagens.c.texto, mensagens.c.direcao, mensagens.c.midia_id, mensagens.c.midia_tipo,
                   mensagens.c.criado_em)
            .where(mensagens.c.envio_id == envio["id"]).order_by(mensagens.c.criado_em, mensagens.c.id))]
    n, nossa = 0, False
    for i in itens:
        i["criado_em"] = _utc(i["criado_em"])
        if i["direcao"] == "saida":
            nossa = True
        elif i["direcao"] == "entrada":
            n += 1
            i["numero"], i["depois_da_nossa"] = n, nossa
    return itens


def audios_para_transcrever(engine: Engine, desde: datetime) -> list[dict[str, Any]]:
    """Áudios de clientes da lista (com resposta) que chegaram depois de `desde`, do mais antigo ao mais novo."""
    with engine.connect() as con:
        return [dict(r._mapping) for r in con.execute(
            select(mensagens.c.id, mensagens.c.midia_id, respostas.c.id.label("resposta_id"))
            .join(respostas, respostas.c.envio_id == mensagens.c.envio_id)
            .where(and_(mensagens.c.direcao == "entrada", mensagens.c.midia_tipo == "audio",
                        mensagens.c.midia_id.is_not(None), mensagens.c.criado_em >= desde))
            .order_by(mensagens.c.criado_em, mensagens.c.id))]


def midia_da_mensagem(engine: Engine, mensagem_id: int) -> str | None:
    with engine.connect() as con:
        return con.execute(select(mensagens.c.midia_id).where(and_(
            mensagens.c.id == mensagem_id, mensagens.c.direcao == "entrada"))).scalar()


def textos_do_cliente(engine: Engine, envio_id: int) -> list[str]:
    prefixo = {"equipe": PREFIXO_AUDIO, "transcrito": PREFIXO_TRANSCRITO}
    return [prefixo.get(f["direcao"], "") + f["texto"] for f in falas_do_cliente(engine, envio_id)]


def audio_sem_texto(falas: list[dict[str, Any]]) -> bool:
    """Áudio que ninguém ouviu ainda: a IA não entende áudio, então a nota não pode sair sozinha."""
    audios = sum(1 for f in falas if f["direcao"] == "entrada" and (f.get("midia_tipo") == "audio"
                                                                    or f["texto"].startswith("[áudio]")))
    escritos = sum(1 for f in falas if f["direcao"] in ANOTACOES)
    return audios > escritos


def escrever_audio(engine: Engine, resposta_id: int, texto: str, agora: datetime | None = None,
                   direcao: str = "equipe") -> None:
    """Grava o que o cliente disse no áudio (ouvido pela equipe ou transcrito) e manda a resposta para nova
    análise. Não mexe no prazo de 24 h, que conta da última mensagem do próprio cliente."""
    texto = " ".join((texto or "").split())
    if not texto:
        raise RespostaErro("Escreva o que o cliente disse no áudio.")
    with engine.begin() as con:
        r = con.execute(select(respostas.c.envio_id, respostas.c.status, envios.c.telefone)
                        .join(envios, envios.c.id == respostas.c.envio_id).where(respostas.c.id == resposta_id)).first()
        if r is None:
            raise RespostaErro("Resposta não encontrada.")
        con.execute(insert(mensagens).values(telefone=r.telefone, envio_id=r.envio_id, direcao=direcao,
                                             texto=texto[:2000], criado_em=agora or agora_utc()))
        if r.status in (REVISAR, PODE_ENVIAR):
            con.execute(update(respostas).where(respostas.c.id == resposta_id).values(status=AGUARDANDO))


def analisar(engine: Engine, resposta_id: int, classificar: Classificar) -> dict[str, Any]:
    with engine.connect() as con:
        r = con.execute(select(respostas).where(respostas.c.id == resposta_id)).first()
        envio = dict(con.execute(select(envios).where(envios.c.id == r.envio_id)).first()._mapping)
    falas = falas_do_cliente(engine, envio["id"])
    textos = textos_do_cliente(engine, envio["id"])
    historico, _ = historico_cliente(engine, envio)
    motivos: list[str] = []
    if audio_sem_texto(falas):
        motivos.append("cliente mandou áudio: ouça e escreva o que ele disse")
    if r.respondida_em is not None:
        motivos.append("cliente escreveu de novo depois da nossa resposta")
    if perguntou_se_e_robo(textos):
        motivos.append("cliente perguntou se fala com robô: responda você")
    agora = agora_utc()
    try:
        a = classificar({**envio, "respostas_recentes": respostas_recentes(engine, agora),
                         "jeito_da_semana": jeito_da_semana(agora.astimezone(lista.TZ).date())}, textos, historico)
    except IAErro as exc:
        valores = dict(status=REVISAR, motivo_revisao=f"{FALHA_DA_IA}: {exc}"[:300], historico=historico,
                       classificada_em=agora_utc())
    else:
        nota = a.nota
        automatica = eh_resposta_automatica(textos)
        if automatica:
            nota, a.nota_estimada = 8, True
        elif a.nota_estimada:
            if eh_positiva_curta(textos):
                nota = 9
            elif nota is not None and nota < 9 and eh_elogio_com_ressalva_leve(textos):
                nota = 9
            elif eh_ambigua(textos):
                nota = 8
        g = gravidade(nota)
        resumo = a.resumo.replace(";", ",")
        acao = a.acao_sugerida.replace(";", ",")
        if a.ressalva:
            if a.ressalva.lower() not in resumo.lower():
                resumo = f"{resumo} (ressalva: {a.ressalva})"
            if a.ressalva.lower() not in acao.lower():
                acao = f"{acao} Ressalva do cliente: {a.ressalva}."
        resposta = a.resposta_sugerida.replace(";", ",")
        if automatica:  # nada para responder: a ação é aguardar sem insistir
            resposta = ""
            motivos.append(MOTIVO_AUTOMATICA)
        else:
            motivos += problemas_na_resposta(a.resposta_sugerida)
        if a.pediu_compensacao:
            motivos.append("cliente pediu compensação")
        if g == CRITICO:
            motivos.insert(0, "crítica 🔴")
        valores = dict(nota=nota, nota_estimada=a.nota_estimada, gravidade=g, resumo=resumo[:300], historico=historico,
                       resposta_sugerida=resposta, acao_sugerida=acao,
                       status=REVISAR if motivos else PODE_ENVIAR, motivo_revisao=", ".join(motivos)[:300],
                       classificada_em=agora_utc())
    with engine.begin() as con:
        con.execute(update(respostas).where(respostas.c.id == resposta_id).values(**valores))
    return {**valores, "id": resposta_id, "envio": envio}


def dentro_da_janela(engine: Engine, envio_id: int, agora: datetime) -> bool:
    with engine.connect() as con:
        ultima = con.execute(select(mensagens.c.criado_em).where(and_(
            mensagens.c.envio_id == envio_id, mensagens.c.direcao == "entrada")).order_by(
            mensagens.c.criado_em.desc())).scalar()
    return ultima is not None and agora - _utc(ultima) < JANELA_RESPOSTA


class RespostaErro(RuntimeError):
    pass


def enviar_resposta(engine: Engine, resposta_id: int, texto: str, enviar_texto: Callable[[str, str], str],
                    agora: datetime | None = None) -> None:
    agora = agora or agora_utc()
    texto = (texto or "").strip()
    if not texto:
        raise RespostaErro("A resposta está vazia.")
    with engine.connect() as con:
        r = con.execute(select(respostas, envios.c.telefone).join(envios, envios.c.id == respostas.c.envio_id)
                        .where(respostas.c.id == resposta_id)).first()
    if r is None:
        raise RespostaErro("Resposta não encontrada.")
    if not dentro_da_janela(engine, r.envio_id, agora):
        raise RespostaErro("Já passaram 24 horas desde a última mensagem do cliente. O WhatsApp só deixa "
                           "mandar texto livre dentro desse prazo.")
    wa = enviar_texto(r.telefone, texto)
    _gravar_saida(engine, r.telefone, r.envio_id, texto, wa, agora)
    with engine.begin() as con:
        con.execute(update(respostas).where(respostas.c.id == resposta_id).values(
            status=RESPONDIDO, respondida_em=agora, resposta_sugerida=texto))


def reavaliar_estimadas(engine: Engine) -> int:
    """Devolve para análise as 🟡 com nota 8 estimada ainda não respondidas (regra nova da nota 9).
    Rodada uma única vez pelo agendador (trava em `rotinas`)."""
    with engine.begin() as con:
        return con.execute(update(respostas).where(and_(
            respostas.c.nota == 8, respostas.c.nota_estimada.is_(True), respostas.c.respondida_em.is_(None),
            respostas.c.status.in_([PODE_ENVIAR, REVISAR]))).values(status=AGUARDANDO)).rowcount


def revisar_audios_antigos(engine: Engine) -> int:
    """Respostas analisadas antes da trava do áudio (15/10/2026) que estão "Pode enviar" com áudio sem texto:
    passam para "Revisar antes de enviar". Rodada uma única vez pelo agendador (trava em `rotinas`)."""
    with engine.connect() as con:
        rows = con.execute(select(respostas.c.id, respostas.c.envio_id, respostas.c.motivo_revisao)
                           .where(respostas.c.status == PODE_ENVIAR)).all()
    n = 0
    for r in rows:
        if not audio_sem_texto(falas_do_cliente(engine, r.envio_id)):
            continue
        motivo = ", ".join(x for x in ("cliente mandou áudio: ouça e escreva o que ele disse", r.motivo_revisao) if x)
        with engine.begin() as con:
            n += con.execute(update(respostas).where(and_(respostas.c.id == r.id, respostas.c.status == PODE_ENVIAR))
                             .values(status=REVISAR, motivo_revisao=motivo[:300])).rowcount
    return n


def revisar_respostas_com_visitas(engine: Engine) -> int:
    """Sugestões prontas ("Pode enviar") feitas antes da regra de 17/10/2026 que citam quantas vezes o cliente veio:
    vão para "Revisar antes de enviar". Rodada uma única vez pelo agendador (trava em `rotinas`)."""
    with engine.connect() as con:
        rows = con.execute(select(respostas.c.id, respostas.c.resposta_sugerida, respostas.c.motivo_revisao)
                           .where(respostas.c.status == PODE_ENVIAR)).all()
    n = 0
    for r in rows:
        if not _VISITAS.search(lista.sem_acento(r.resposta_sugerida or "")):
            continue
        motivo = ", ".join(x for x in ("fala quantas vezes o cliente veio", r.motivo_revisao) if x)
        with engine.begin() as con:
            n += con.execute(update(respostas).where(and_(respostas.c.id == r.id, respostas.c.status == PODE_ENVIAR))
                             .values(status=REVISAR, motivo_revisao=motivo[:300])).rowcount
    return n


ENVIANDO = "Enviando"


@dataclass
class ResultadoLote:
    enviadas: int = 0
    erros: list[str] | None = None


def positivas_para_enviar(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """🟢 já analisadas, sem motivo de revisão e ainda não respondidas."""
    return [r for r in rows if r["gravidade"] == POSITIVO and r["status"] == PODE_ENVIAR]


def enviar_positivas(engine: Engine, dia: date, enviar_texto: Callable[[str, str], str],
                     agora: datetime | None = None, ate: date | None = None) -> ResultadoLote:
    """Manda de uma vez a resposta sugerida para todas as 🟢 do dia que podem sair (botão "Enviar todas as 🟢").
    Cada resposta é "reservada" antes do envio, para um segundo clique não mandar a mesma mensagem duas vezes."""
    agora = agora or agora_utc()
    res = ResultadoLote(erros=[])
    for r in positivas_para_enviar(listar(engine, dia, ate or dia)):
        with engine.begin() as con:
            reservou = con.execute(update(respostas).where(and_(
                respostas.c.id == r["id"], respostas.c.status == PODE_ENVIAR)).values(status=ENVIANDO)).rowcount
        if not reservou:
            continue
        try:
            enviar_resposta(engine, r["id"], r["resposta_sugerida"] or "", enviar_texto, agora)
            res.enviadas += 1
        except Exception as exc:  # 24 h vencidas, WhatsApp recusou etc.: volta para revisão
            nome = r.get("nome") or r.get("nome_completo") or "cliente"
            res.erros.append(f"{nome}: {exc}")
            with engine.begin() as con:
                con.execute(update(respostas).where(respostas.c.id == r["id"]).values(
                    status=REVISAR, motivo_revisao=f"envio em lote falhou: {exc}"[:300]))
    return res


def ignorar(engine: Engine, resposta_id: int) -> None:
    with engine.begin() as con:
        con.execute(update(respostas).where(respostas.c.id == resposta_id).values(status=IGNORADO))


FALHA_DA_IA = "A IA não conseguiu analisar"


def reanalisar_falhas_da_ia(engine: Engine, agora: datetime, intervalo: timedelta = timedelta(minutes=15),
                            dias: int = 3) -> int:
    """Resposta que ficou em revisão só porque a IA falhou volta para a fila a cada `intervalo` (até `dias`)."""
    with engine.begin() as con:
        return con.execute(update(respostas).where(and_(
            respostas.c.status == REVISAR, respostas.c.motivo_revisao.like(FALHA_DA_IA + "%"),
            respostas.c.classificada_em <= agora - intervalo,
            respostas.c.ultima_mensagem_em >= agora - timedelta(days=dias))).values(status=AGUARDANDO)).rowcount


def processar_pendentes(engine: Engine, classificar: Classificar | None, *, agora: datetime | None = None,
                        enviar_texto: Callable[[str, str], str] | None = None, resposta_automatica: bool = False,
                        alertar: Callable[[dict[str, Any]], None] | None = None,
                        espera: timedelta = ESPERA_PADRAO) -> int:
    """Analisa as respostas paradas há `espera` (o cliente terminou de escrever). Responde sozinho só 🟢/🟡
    sem nenhum motivo de revisão, e só com resposta_automatica ligada. Devolve quantas analisou."""
    if classificar is None:
        return 0
    agora = agora or agora_utc()
    reanalisar_falhas_da_ia(engine, agora)
    with engine.connect() as con:
        ids = [r.id for r in con.execute(select(respostas.c.id, respostas.c.ultima_mensagem_em).where(
            respostas.c.status == AGUARDANDO)) if _utc(r.ultima_mensagem_em) <= agora - espera]
    for rid in ids:
        res = analisar(engine, rid, classificar)
        if res["status"] == REVISAR and res.get("gravidade") == CRITICO and alertar:
            try:
                alertar(res)
                with engine.begin() as con:
                    con.execute(update(respostas).where(respostas.c.id == rid).values(alerta_em=agora))
            except Exception:
                log.exception("Falha ao avisar a crítica")
        if res["status"] == PODE_ENVIAR and resposta_automatica and enviar_texto:
            try:
                enviar_resposta(engine, rid, res["resposta_sugerida"], enviar_texto, agora)
            except Exception as exc:
                log.warning("Resposta automática não saiu: %s", exc)
                with engine.begin() as con:
                    con.execute(update(respostas).where(respostas.c.id == rid).values(
                        status=REVISAR, motivo_revisao=f"envio automático falhou: {exc}"[:300]))
    return len(ids)


# --------------------------------------------------------------------------- planilha
COLUNAS = ["Data", "Cliente", "Telefone", "Origem", "Prato/pedido", "Itens consumidos", "Versão", "Nota",
           "Nota estimada", "Gravidade", "Resumo", "Histórico", "Resposta sugerida", "Ação sugerida", "Status"]


def listar(engine: Engine, de: date, ate: date, hoje: date | None = None) -> list[dict[str, Any]]:
    """Respostas das visitas entre `de` e `ate`, da mais crítica para a menos crítica."""
    with engine.connect() as con:
        rows = [dict(r._mapping) for r in con.execute(
            select(respostas, envios.c.data_visita, envios.c.nome_completo, envios.c.nome, envios.c.telefone,
                   envios.c.origem, envios.c.prato, envios.c.versao, envios.c.itens, envios.c.local, envios.c.turno,
                   envios.c.mensagem, envios.c.enviado_em)
            .join(envios, envios.c.id == respostas.c.envio_id)
            .where(and_(envios.c.data_visita >= de, envios.c.data_visita <= ate)))]
    for r, (txt, n) in zip(rows, historico.compras(engine, [(r["telefone"], r["data_visita"]) for r in rows],
                                                    hoje)):
        r["historico"], r["visitas"] = txt, n
    for r in rows:
        r["falas"] = falas_do_cliente(engine, r["envio_id"])
        r["textos"] = [f["texto"] for f in r["falas"]]
        r["conversa"] = conversa(engine, {"id": r["envio_id"], "mensagem": r["mensagem"], "enviado_em": r["enviado_em"]})
        r["mensagens_do_cliente"] = sum(1 for c in r["conversa"] if c["direcao"] == "entrada")
        r["audio_pendente"] = audio_sem_texto(r["falas"])
    rows.sort(key=lambda r: (r["nota"] if r["nota"] is not None else -1, bool(r["nota_estimada"]), -r["visitas"]))
    return rows


def fora_da_lista(engine: Engine, de: datetime, ate: datetime) -> list[dict[str, Any]]:
    with engine.connect() as con:
        return [dict(r._mapping) for r in con.execute(select(mensagens).where(and_(
            mensagens.c.envio_id.is_(None), mensagens.c.direcao == "entrada",
            mensagens.c.criado_em >= de, mensagens.c.criado_em < ate)).order_by(mensagens.c.criado_em))]


def contagem(rows: list[dict[str, Any]]) -> str:
    c = {CRITICO: 0, ATENCAO: 0, POSITIVO: 0}
    for r in rows:
        if r["gravidade"] in c:
            c[r["gravidade"]] += 1
    return f"🔴 {c[CRITICO]} críticos | 🟡 {c[ATENCAO]} atenção | 🟢 {c[POSITIVO]} positivos"


MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
         "novembro", "dezembro"]


def nome_do_mes(ano: int, mes: int) -> str:
    return f"{MESES[mes - 1]}/{ano}"


def meses_com_respostas(engine: Engine) -> list[tuple[int, int]]:
    """Meses (pelo dia da visita) que têm alguma resposta, do mais recente para o mais antigo."""
    with engine.connect() as con:
        dias = con.execute(select(envios.c.data_visita).distinct()
                           .select_from(respostas.join(envios, respostas.c.envio_id == envios.c.id))).scalars()
        return sorted({(d.year, d.month) for d in dias}, reverse=True)


def nps(engine: Engine, de: date, ate: date) -> dict[str, Any] | None:
    """NPS das notas das visitas entre `de` e `ate`: % de promotores (9–10) − % de detratores (0–6).
    Notas estimadas pela IA entram na conta; quantas são estimadas vai junto. None se não há nota."""
    with engine.connect() as con:
        notas = con.execute(select(respostas.c.nota, respostas.c.nota_estimada)
                            .select_from(respostas.join(envios, respostas.c.envio_id == envios.c.id))
                            .where(and_(envios.c.data_visita >= de, envios.c.data_visita <= ate,
                                        respostas.c.nota.is_not(None)))).all()
    if not notas:
        return None
    total = len(notas)
    promotores = sum(1 for n, _ in notas if n >= 9)
    detratores = sum(1 for n, _ in notas if n <= 6)
    valor = round(100 * (promotores - detratores) / total)
    faixa = ("Excelência" if valor >= 75 else "Qualidade" if valor >= 50 else
             "Aperfeiçoamento" if valor >= 0 else "Crítica")
    return dict(valor=valor, faixa=faixa, total=total, promotores=promotores, detratores=detratores,
                neutros=total - promotores - detratores, estimadas=sum(1 for _, e in notas if e))


def _campo(v: Any) -> str:
    return str(v if v is not None else "").replace(";", ",").replace("\n", " ").strip()


def planilha_csv(rows: list[dict[str, Any]]) -> str:
    saida = io.StringIO()
    w = csv.writer(saida, delimiter=";", lineterminator="\n", quoting=csv.QUOTE_NONE, escapechar="\\")
    w.writerow(COLUNAS)
    for r in rows:
        w.writerow([_campo(x) for x in (
            f"{r['data_visita']:%d/%m/%Y}", r["nome_completo"] or r["nome"] or "", r["telefone"], r["origem"],
            r["prato"] or "seu pedido", r.get("itens") or "", r["versao"] or "—", r["nota"] if r["nota"] is not None else "",
            ("sim" if r["nota_estimada"] else "não") if r["nota"] is not None else "", r["gravidade"] or "",
            r["resumo"], r["historico"] or "sem histórico", r["resposta_sugerida"], r["acao_sugerida"], r["status"],
        )])
    return saida.getvalue()
