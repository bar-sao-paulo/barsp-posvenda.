import re
from datetime import date, datetime, timezone

import pytest

from posvenda import servico
from posvenda.db import criar_engine
from posvenda.web import criar_app
from tests.dados import sessoes_de_02_10

HOJE = date(2026, 10, 3)


class TakeatFalso:
    def __init__(self, sessoes):
        self.sessoes = sessoes
        self.chamadas = []

    def __call__(self, inicio, fim):
        self.chamadas.append((inicio, fim))
        return self.sessoes


@pytest.fixture
def ambiente():
    engine = criar_engine("sqlite://")
    takeat = TakeatFalso(sessoes_de_02_10())
    app = criar_app(engine=engine, buscar_sessoes=takeat, usuario="thais", senha="senha-ficticia", hoje=lambda: HOJE)
    app.config["TESTING"] = True
    return app, engine, takeat


def _csrf(cliente):
    with cliente.session_transaction() as s:
        return s["csrf"]


def _logar(cliente):
    cliente.get("/entrar")
    r = cliente.post("/entrar", data={"usuario": "thais", "senha": "senha-ficticia", "csrf": _csrf(cliente)})
    assert r.status_code == 302


def test_precisa_de_login(ambiente):
    app, _, _ = ambiente
    r = app.test_client().get("/envio")
    assert r.status_code == 302 and "/entrar" in r.headers["Location"]


def test_senha_errada(ambiente):
    app, _, _ = ambiente
    c = app.test_client()
    c.get("/entrar")
    r = c.post("/entrar", data={"usuario": "thais", "senha": "errada", "csrf": _csrf(c)})
    assert "incorretos" in r.get_data(as_text=True)


def test_post_sem_csrf_e_recusado(ambiente):
    app, _, _ = ambiente
    c = app.test_client()
    _logar(c)
    assert c.post("/envio/buscar", data={"data": "2026-10-02"}).status_code == 400


def test_lista_de_ontem_busca_sozinha_no_takeat(ambiente):
    app, _, takeat = ambiente
    c = app.test_client()
    _logar(c)
    html = c.get("/envio").get_data(as_text=True)
    assert len(takeat.chamadas) == 1
    inicio, fim = takeat.chamadas[0]
    assert (fim - inicio).days <= 3
    assert "5 mensagens prontas" in html and "| 3 não enviados" in html
    assert "Oi, João! Aqui é a Thais" in html and "a picanha cheff ontem" in html  # a versão C não tem "?" depois
    assert "Pedido do iFood" in html
    assert "🛒 1ª compra em 12 meses" in html  # histórico de compras (ainda carregando os 12 meses)
    assert "90000-0023" not in html.replace("5511900000023", "")  # telefone só no link, não à mostra
    # segunda visita não busca de novo
    c.get("/envio")
    assert len(takeat.chamadas) == 1


def test_marcar_enviado_e_regra_dos_7_dias(ambiente):
    app, engine, takeat = ambiente
    c = app.test_client()
    _logar(c)
    c.get("/envio?data=2026-10-02")
    dados = servico.obter_lista(engine, date(2026, 10, 2))
    joao = next(e for e in dados.envios if e["nome"] == "João")
    r = c.post(f"/envio/{joao['id']}/enviado", data={"csrf": _csrf(c), "mensagem": "Oi, João! Texto ajustado."})
    assert r.get_json() == {"ok": True}

    # buscar de novo o mesmo dia mantém o enviado e a versão
    versoes = {e["telefone"]: e["versao"] for e in dados.envios}
    c.post("/envio/buscar", data={"csrf": _csrf(c), "data": "2026-10-02"})
    depois = servico.obter_lista(engine, date(2026, 10, 2))
    assert {e["telefone"]: e["versao"] for e in depois.envios} == versoes
    j2 = next(e for e in depois.envios if e["nome"] == "João")
    assert j2["enviado_em"] is not None and j2["mensagem"] == "Oi, João! Texto ajustado."

    # dia seguinte: João já recebeu nos últimos 7 dias
    takeat.sessoes = [{**s, "start_time": s["start_time"].replace("2026-10-02", "2026-10-03").replace("2026-10-03T02:50", "2026-10-04T02:50")}
                      for s in sessoes_de_02_10()]
    servico.gerar_lista(engine, date(2026, 10, 3), takeat, hoje=date(2026, 10, 4))
    d3 = servico.obter_lista(engine, date(2026, 10, 3))
    assert "5511900000023" not in [e["telefone"] for e in d3.envios]
    assert any(n["motivo"] == "Recebeu a pesquisa nos últimos 7 dias" for n in d3.nao_enviados)


def test_csv_lista_do_envio(ambiente):
    app, _, _ = ambiente
    c = app.test_client()
    _logar(c)
    c.get("/envio")
    r = c.get("/envio/lista.csv?data=2026-10-02")
    linhas = r.get_data(as_text=True).strip().split("\n")
    assert linhas[0] == "Cliente;Telefone;Origem;Prato/pedido;Versão"
    assert any(re.fullmatch(r"JOÃO PEDRO SILVA;5511900000023;Salão;Picanha Cheff;[ABC]", l) for l in linhas)
    assert len(linhas) == 6


def test_nao_enviar(ambiente):
    app, engine, _ = ambiente
    c = app.test_client()
    _logar(c)
    r = c.post("/nao-enviar", data={"csrf": _csrf(c), "telefone": "(11) 90000-0025", "motivo": "pediu"}, follow_redirects=True)
    assert "não recebe mais" in r.get_data(as_text=True)
    r = c.post("/nao-enviar", data={"csrf": _csrf(c), "telefone": "123"}, follow_redirects=True)
    assert "Telefone inválido" in r.get_data(as_text=True)
    servico.gerar_lista(engine, date(2026, 10, 2), lambda a, b: sessoes_de_02_10(), hoje=HOJE)
    nomes = [e["nome"] for e in servico.obter_lista(engine, date(2026, 10, 2)).envios]
    assert "Camila" not in nomes
    c.post("/nao-enviar", data={"csrf": _csrf(c), "remover": "5511900000025"})
    assert servico.listar_bloqueios(engine) == []


def test_saude_sem_login(ambiente):
    app, _, _ = ambiente
    assert app.test_client().get("/saude").get_data(as_text=True) == "ok"


def test_ver_telefone_so_quando_clica(ambiente):
    app, engine, _ = ambiente
    c = app.test_client()
    _logar(c)
    html = c.get("/envio").get_data(as_text=True)
    assert "Ver telefone" in html and "(11) 90000-0023" not in html
    e = next(x for x in servico.obter_lista(engine, date(2026, 10, 2)).envios
             if x["telefone"] == "5511900000023")
    r = c.get(f"/telefone/{e['id']}")
    assert r.get_json() == {"telefone": "5511900000023", "formatado": "(11) 90000-0023"}
    assert "no-store" in r.headers["Cache-Control"]
    assert c.get("/telefone/99999").status_code == 404
    assert app.test_client().get(f"/telefone/{e['id']}").status_code == 302  # sem login


def test_nao_enviar_mostra_nome_e_telefone_completo(ambiente):
    app, engine, _ = ambiente
    servico.gerar_lista(engine, date(2026, 10, 2), lambda a, b: sessoes_de_02_10(), hoje=HOJE)
    servico.bloquear(engine, "5511900000025", "pediu")
    servico.bloquear(engine, "(11) 90000-0099", "")
    c = app.test_client()
    _logar(c)
    html = c.get("/nao-enviar").get_data(as_text=True)
    assert "Camila" in html and "(11) 90000-0025" in html and "(11) 90000-0099" in html


def test_cartao_de_resposta_mostra_a_pesquisa_e_a_segunda_mensagem(ambiente):
    from posvenda import respostas
    app, engine, _ = ambiente
    dia = date(2026, 10, 2)
    servico.gerar_lista(engine, dia, lambda i, f: sessoes_de_02_10(), hoje=HOJE)
    e = servico.obter_lista(engine, dia).envios[0]
    servico.marcar_enviado(engine, e["id"])
    quando = datetime.now(timezone.utc)
    respostas.registrar_recebida(engine, e["telefone"], "Agradeço seu contato. Como posso ajudar?", "wamid.w1", quando)
    respostas.registrar_recebida(engine, e["telefone"], "Não estou disponível no momento.", "wamid.w2", quando)
    c = app.test_client()
    _logar(c)
    html = c.get(f"/respostas?data={dia.isoformat()}").get_data(as_text=True)
    assert "Nós · pesquisa enviada em" in html
    assert "Cliente · 2ª mensagem" in html
    assert e["telefone"] not in html


def test_ja_enviei_marca_e_religa_a_resposta_que_chegou_antes(ambiente):
    """07/12/2026: a resposta chegou e o cartão não estava marcado; "Já enviei" marca e a resposta sai de Fora da lista."""
    from datetime import datetime, timezone
    from posvenda import respostas
    app, engine, takeat = ambiente
    c = app.test_client()
    _logar(c)
    pagina = c.get("/envio?data=2026-10-02").get_data(as_text=True)
    assert "Já enviei" in pagina and "Não consegui marcar como enviado" in pagina
    joao = next(e for e in servico.obter_lista(engine, date(2026, 10, 2)).envios if e["nome"] == "João")
    respostas.registrar_recebida(engine, joao["telefone"], "10, muito boa", "wamid.antes", datetime.now(timezone.utc))
    assert c.post(f"/envio/{joao['id']}/enviado", data={"csrf": "errado"}).status_code == 400  # sessão caída
    assert c.post(f"/envio/{joao['id']}/enviado", data={"csrf": _csrf(c)}).get_json() == {"ok": True}
    assert respostas.fora_da_lista(engine, datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2027, 1, 1, tzinfo=timezone.utc)) == []
