from datetime import date, timedelta

from sqlalchemy import insert

from posvenda import crm
from posvenda.db import criar_engine, envios, respostas, visitas
from posvenda.respostas import RESPONDIDO

from .test_api_resumo import AGORA, TOKEN, _app

HOJE = date(2026, 10, 14)


def _visitas(con, chave, dias_atras, valor=100.0, prato="Picanha"):
    for d in dias_atras:
        con.execute(insert(visitas).values(chave=chave, dia=HOJE - timedelta(days=d), valor=valor, prato=prato))


def _base():
    eng = criar_engine("sqlite://")
    with eng.begin() as con:
        _visitas(con, "1190000001", [1, 20, 40, 80, 120, 200])  # VIP ativo, 6 visitas
        _visitas(con, "1190000002", [70, 100])  # em risco
        _visitas(con, "1190000003", [150, 300], prato="Feijoada")  # perdido
        _visitas(con, "1190000004", [200], prato=None)  # não voltou
        _visitas(con, "1190000005", [2])  # novo (1ª visita no mês)
        _visitas(con, "1190000006", [400])  # fora dos 12 meses
        for tel, nota in (("5511990000001", 10), ("5511990000002", 5), ("5511990000005", 8)):
            eid = con.execute(insert(envios).values(data_visita=HOJE - timedelta(days=5), telefone=tel,
                                                    nome_completo="Cliente Ficticio", nome="Cliente", origem="salao",
                                                    versao="A", mensagem="Oi", criado_em=AGORA)).inserted_primary_key[0]
            con.execute(insert(respostas).values(envio_id=eid, nota=nota, gravidade="x", status=RESPONDIDO,
                                                 ultima_mensagem_em=AGORA))
    return eng


def test_resumo_dos_clientes():
    r = crm.resumo(_base(), HOJE)
    assert (r["base"], r["ativos"], r["em_risco"], r["perdidos"], r["nao_voltaram"]) == (5, 2, 1, 1, 1)
    assert (r["vips"], r["recorrentes"], r["novos_mes"], r["visitas"]) == (1, 3, 1, 12)
    assert r["ticket_medio"] == 100.0 and r["gasto_vips"] == 600.0
    assert [f["clientes"] for f in r["frequencia"]] == [2, 2, 0, 1]
    assert r["pratos"][0] == {"prato": "Picanha", "clientes": 3}
    assert r["nps"] == {"clientes": 3, "promotores": 1, "neutros": 1, "detratores": 1, "nps": 0}
    out = r["meses"][-1]
    assert out["mes"] == "2026-10" and out["clientes"] == 2 and out["novos"] == 1 and out["voltaram"] == 1
    assert len(r["meses"]) == 12


def test_api_crm_sem_dados_pessoais(monkeypatch):
    monkeypatch.setenv("PAINEL_API_TOKEN", TOKEN)
    c = _app(_base())
    assert c.get("/api/crm").status_code == 401
    r = c.get("/api/crm", headers={"Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200 and r.json["base"] == 5
    texto = r.get_data(as_text=True)
    assert "Ficticio" not in texto and "1190000001" not in texto and "99000000" not in texto
    monkeypatch.delenv("PAINEL_API_TOKEN")
    assert c.get("/api/crm").status_code == 404
