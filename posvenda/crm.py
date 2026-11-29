"""Números do CRM (clientes) para o Painel de gestão, sem nenhum dado pessoal (Emerson, 28/11/2026).

Base: o histórico de compras (tabela `visitas`: um dia com comanda por cliente, pela chave do telefone, com o prato
principal e o valor da conta com serviço, nos últimos 12 meses; ver `historico.py`) e a pesquisa por WhatsApp
(`respostas`, para promotores e detratores). Só contagens e somas saem daqui: nenhum nome, telefone ou chave.

Regras (as mesmas do cartão na tela do Painel):
- Base ativa: clientes com ao menos uma comanda com celular nos últimos 12 meses.
- Ativos: vieram nos últimos 60 dias. Em risco: 2 ou mais visitas e a última entre 60 e 90 dias atrás.
  Perdidos: 2 ou mais visitas e mais de 90 dias sem vir. Não voltaram: 1 visita só, há mais de 90 dias.
- VIP: 6 ou mais visitas (dias com comanda) em 12 meses.
- Novos no mês: a primeira visita do histórico caiu no mês (só vale com o histórico de 12 meses completo).
- NPS dos clientes: a última nota de cada cliente nos 12 meses (9–10 promotor, 7–8 neutro, 0–6 detrator).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.engine import Engine

from . import historico, lista
from .db import envios, respostas, visitas

DIAS = historico.DIAS
VIP_VISITAS = 6
RISCO_DE, RISCO_ATE = 60, 90
FAIXAS = (("1 visita", 1, 1), ("2 a 3", 2, 3), ("4 a 5", 4, 5), ("6 ou mais", 6, 10**9))
TOP_PRATOS = 10


def _mes(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


def resumo(engine: Engine, hoje: date) -> dict:
    desde = hoje - timedelta(days=DIAS)
    por_cliente: dict[str, list[tuple[date, float | None, str | None]]] = defaultdict(list)
    with engine.connect() as con:
        for chave, dia, valor, prato in con.execute(select(visitas.c.chave, visitas.c.dia, visitas.c.valor,
                                                           visitas.c.prato).where(visitas.c.dia >= desde)):
            por_cliente[chave].append((dia, valor, prato))
        notas: dict[str, tuple[date, int]] = {}
        q = select(envios.c.telefone, envios.c.data_visita, respostas.c.nota) \
            .select_from(respostas.join(envios, respostas.c.envio_id == envios.c.id)) \
            .where(envios.c.data_visita >= desde, respostas.c.nota.is_not(None))
        for tel, dia, nota in con.execute(q):
            k = lista.chave_telefone(tel)
            if k not in notas or dia >= notas[k][0]:
                notas[k] = (dia, int(nota))

    mes_atual = _mes(hoje)
    base = ativos = risco = perdidos = nao_voltaram = vips = recorrentes = novos_mes = 0
    visitas_total, valor_total, com_valor = 0, 0.0, 0
    faixas = Counter()
    meses: dict[str, dict] = {}
    for i in range(12):  # do mês atual para trás
        m = hoje.replace(day=1)
        for _ in range(i):
            m = (m - timedelta(days=1)).replace(day=1)
        meses[_mes(m)] = dict(mes=_mes(m), clientes=0, novos=0, voltaram=0, visitas=0, valor=0.0)
    pratos: dict[str, set[str]] = defaultdict(set)
    gasto_vip, gasto_todos = 0.0, 0.0

    for chave, vs in por_cliente.items():
        vs.sort(key=lambda v: v[0])
        n = len(vs)
        base += 1
        primeira, ultima = vs[0][0], vs[-1][0]
        sem_vir = (hoje - ultima).days
        gasto = sum(v[1] or 0 for v in vs)
        gasto_todos += gasto
        recorrentes += n >= 2
        if n >= VIP_VISITAS:
            vips += 1
            gasto_vip += gasto
        if sem_vir < RISCO_DE:
            ativos += 1
        elif n >= 2 and sem_vir <= RISCO_ATE:
            risco += 1
        elif n >= 2:
            perdidos += 1
        elif sem_vir > RISCO_ATE:
            nao_voltaram += 1
        novos_mes += _mes(primeira) == mes_atual
        for nome, de, ate in FAIXAS:
            if de <= n <= ate:
                faixas[nome] += 1
        visitas_total += n
        for dia, valor, prato in vs:
            if valor:
                valor_total += valor
                com_valor += 1
            if prato:
                pratos[prato].add(chave)
        vistos: set[str] = set()
        for dia, valor, _ in vs:
            m = meses.get(_mes(dia))
            if m is None:
                continue
            m["visitas"] += 1
            m["valor"] += valor or 0
            if _mes(dia) not in vistos:
                vistos.add(_mes(dia))
                m["clientes"] += 1
                if _mes(primeira) == _mes(dia):
                    m["novos"] += 1
                else:
                    m["voltaram"] += 1

    prom = sum(1 for _, n in notas.values() if n >= 9)
    detr = sum(1 for _, n in notas.values() if n <= 6)
    com_nota = len(notas)
    return dict(
        hoje=hoje.isoformat(), historico_completo=historico.completo(engine, hoje),
        regras=dict(dias=DIAS, vip_visitas=VIP_VISITAS, risco_de=RISCO_DE, risco_ate=RISCO_ATE),
        base=base, ativos=ativos, em_risco=risco, perdidos=perdidos, nao_voltaram=nao_voltaram, vips=vips,
        recorrentes=recorrentes, novos_mes=novos_mes, visitas=visitas_total,
        ticket_medio=round(valor_total / com_valor, 2) if com_valor else None,
        gasto_total=round(gasto_todos, 2), gasto_vips=round(gasto_vip, 2),
        frequencia=[dict(faixa=nome, clientes=faixas.get(nome, 0)) for nome, _, _ in FAIXAS],
        meses=[dict(m, valor=round(m["valor"], 2)) for m in sorted(meses.values(), key=lambda m: m["mes"])],
        pratos=[dict(prato=p, clientes=len(c)) for p, c in
                sorted(pratos.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:TOP_PRATOS]],
        nps=dict(clientes=com_nota, promotores=prom, neutros=com_nota - prom - detr, detratores=detr,
                 nps=round(100 * (prom - detr) / com_nota) if com_nota else None),
    )
