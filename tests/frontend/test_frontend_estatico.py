import re
from html.parser import HTMLParser
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
PUBLIC = RAIZ / "src" / "frontend" / "public"
PAGINAS = ["index", "dashboard", "lote", "formulario", "upload", "extracao", "audit-log"]


class Coletor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def carregar(nome):
    c = Coletor()
    c.feed((PUBLIC / f"{nome}.html").read_text(encoding="utf-8"))
    return c.tags


def test_paginas_existem_e_referenciam_arquivos_reais():
    for nome in PAGINAS:
        tags = carregar(nome)
        assert any(t == "html" and a.get("lang") == "pt-BR" for t, a in tags), nome
        for tag, attrs in tags:
            alvo = attrs.get("src") if tag == "script" else attrs.get("href") if tag == "link" else None
            if alvo:
                assert (PUBLIC / alvo).is_file(), f"{nome}.html referencia arquivo inexistente: {alvo}"


def test_login_tem_email_e_senha():
    ids = {a.get("id") for _, a in carregar("index")}
    assert {"email", "senha", "form-login"} <= ids
    assert "perfil" not in ids


def test_login_usa_backend_e_envia_token():
    login = (PUBLIC / "js" / "login.js").read_text(encoding="utf-8")
    api = (PUBLIC / "js" / "api.js").read_text(encoding="utf-8")
    assert "/auth/login" in api and "Authorization" in api
    assert "localStorage" not in login and "entrar(nome, perfil)" not in login


def test_formularios_exigem_base_legal_rn01():
    for nome in ("formulario", "upload"):
        base = [a for t, a in carregar(nome) if a.get("id") == "base_legal"]
        assert base and "required" in base[0], f"{nome}: base_legal deve ser obrigatoria (RN01)"
    for js in ("formulario.js", "upload.js"):
        assert "RN01" in (PUBLIC / "js" / js).read_text(encoding="utf-8")


def test_rbac_paginas_do_analista_bloqueiam_desenvolvedor():
    for js in ("formulario.js", "upload.js"):
        texto = (PUBLIC / "js" / js).read_text(encoding="utf-8")
        assert "exigirPerfil([PERFIS.ANALISTA])" in texto, js
    menu = (PUBLIC / "js" / "ui.js").read_text(encoding="utf-8")
    for chave in ("formulario", "upload"):
        linha = next(l for l in menu.splitlines() if f'chave: "{chave}"' in l)
        assert "DESENVOLVEDOR" not in linha, f"menu {chave} nao pode aparecer ao desenvolvedor"


def test_audit_log_somente_leitura():
    js = (PUBLIC / "js" / "audit.js").read_text(encoding="utf-8")
    api = (PUBLIC / "js" / "api.js").read_text(encoding="utf-8")
    assert "DELETE" not in js and "PUT" not in js and "PATCH" not in js
    assert "/logs/audit" in api
    assert not re.search(r'method:\s*"(DELETE|PUT|PATCH)"', api)


def test_sem_innerhtml_nem_scripts_externos():
    for arq in list((PUBLIC / "js").glob("*.js")):
        assert "innerHTML" not in arq.read_text(encoding="utf-8"), f"{arq.name} usa innerHTML"
    for nome in PAGINAS:
        for tag, attrs in carregar(nome):
            if tag == "script":
                assert not attrs.get("src", "").startswith(("http:", "https:", "//")), nome
            assert "onclick" not in attrs


def test_nginx_principal_roteia_app_sem_quebrar_raiz():
    conf = (RAIZ / "infra" / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    assert "location /app/" in conf and "proxy_pass http://frontend:80/" in conf
    assert "location / {" in conf and "gateway_cluster" in conf


def test_compose_define_servico_frontend():
    compose = (RAIZ / "compose.yml").read_text(encoding="utf-8")
    assert "frontend:" in compose and "./src/frontend" in compose
    assert (RAIZ / "src" / "frontend" / "Dockerfile").is_file()


def test_csv_modelo_de_colunas_coerente_com_api():
    schemas = (RAIZ / "src" / "api" / "schemas.py").read_text(encoding="utf-8")
    csv_js = (PUBLIC / "js" / "csv.js").read_text(encoding="utf-8")
    for col in ("origem", "temporalidade", "crm_responsavel", "tipo_dado", "categoria", "base_legal", "criptografado", "atores_com_acesso"):
        assert col in schemas and col in csv_js, col


def test_registro_audit_log_exige_motivo_e_e_do_desenvolvedor():
    ids = {a.get("id"): a for _, a in carregar("audit-log") if a.get("id")}
    assert "required" in ids["motivo"], "motivo deve ser obrigatorio (RF005)"
    assert "readonly" in ids["responsavel"]
    js = (PUBLIC / "js" / "audit.js").read_text(encoding="utf-8")
    assert "exigirPerfil([PERFIS.DESENVOLVEDOR])" in js and "RF005" in js, "tela so do desenvolvedor (RN06)"
    menu = (PUBLIC / "js" / "ui.js").read_text(encoding="utf-8")
    linha = next(l for l in menu.splitlines() if 'chave: "audit"' in l)
    assert "ANALISTA" not in linha, "menu Audit Log nao pode aparecer ao analista"
    api = (PUBLIC / "js" / "api.js").read_text(encoding="utf-8")
    assert re.search(r'request\("/logs/audit",\s*\{\s*method:\s*"POST"', api)
    assert "/logs/system" in api


def test_filtros_avancados_presentes_no_dashboard_e_lote():
    for pagina in ("dashboard", "lote"):
        tags = carregar(pagina)
        ids = {a.get("id") for _, a in tags if a.get("id")}
        assert {"filtro-risco", "btn-limpar-filtros"} <= ids, pagina
        opcoes = {a.get("value") for t, a in tags if t == "option"}
        assert {"0", "1", "2", "3"} <= opcoes, f"{pagina}: faltam niveis de risco numericos (0 a 3)"

    ids_lote = {a.get("id") for _, a in carregar("lote") if a.get("id")}
    assert {"filtro-categoria", "contadores-risco"} <= ids_lote, "lote.html deve ter filtro de categoria e contadores"


def test_filtros_em_tempo_real_sem_reload_e_contadores():
    for js_nome in ("dashboard.js", "lote.js"):
        texto = (PUBLIC / "js" / js_nome).read_text(encoding="utf-8")
        assert 'addEventListener("change"' in texto, f"{js_nome} deve filtrar em tempo real no evento change"
        assert "aplicarFiltros" in texto and "Number(" in texto, js_nome
        assert "location.reload" not in texto, f"{js_nome} nao pode recarregar a pagina ao filtrar (CQ06)"

    lote_js = (PUBLIC / "js" / "lote.js").read_text(encoding="utf-8")
    assert "renderContadoresRisco" in lote_js and "matriz?.detalhes" in lote_js
    
    
def test_dashboard_busca_o_risco_de_todos_os_lotes_sem_refazer_consultas():
    js = (PUBLIC / "js" / "dashboard.js").read_text(encoding="utf-8")
    assert "slice(0, 10)" not in js
    assert "LIMITE_LOTES = 500" in js and "listarLotes(LIMITE_LOTES)" in js
    assert "matrizesPorLote.has(l.id)" in js


def test_extracao_exige_base_legal_e_e_do_analista():
    base = [a for t, a in carregar("extracao") if a.get("id") == "base_legal"]
    assert base and "required" in base[0], "extracao: base_legal deve ser obrigatoria (RN01)"
    js = (PUBLIC / "js" / "extracao.js").read_text(encoding="utf-8")
    assert "RN01" in js and "exigirPerfil([PERFIS.ANALISTA])" in js
    api = (PUBLIC / "js" / "api.js").read_text(encoding="utf-8")
    assert "/extracao/banco-sintetico" in api
    menu = (PUBLIC / "js" / "ui.js").read_text(encoding="utf-8")
    linha = next(l for l in menu.splitlines() if 'chave: "extracao"' in l)
    assert "DESENVOLVEDOR" not in linha, "menu extracao nao pode aparecer ao desenvolvedor"


def test_extracao_nao_pede_credenciais_do_banco():
    ids = {a.get("id") for _, a in carregar("extracao")}
    assert not ids & {"db_url", "senha", "password", "host"}
    assert "db_url" not in (PUBLIC / "js" / "extracao.js").read_text(encoding="utf-8")


def test_erro_cq03_mostra_mensagem_na_tela():
    api = (PUBLIC / "js" / "api.js").read_text(encoding="utf-8")
    assert "detail.mensagem" in api


def test_atualizacao_automatica_a_cada_2s_sem_f5():
    """fix-2: dashboard, lote e Audit Log se atualizam sozinhos (dados assíncronos)."""
    polling = (PUBLIC / "js" / "polling.js").read_text(encoding="utf-8")
    assert "INTERVALO_ATUALIZACAO_MS = 2000" in polling
    # Próxima consulta só depois da anterior terminar: setTimeout encadeado, sem setInterval.
    assert "setTimeout(ciclo" in polling and "setInterval" not in polling
    # Só redesenha quando os dados mudam.
    assert "criarDetectorDeMudanca" in polling

    for js_nome in ("dashboard.js", "lote.js", "audit.js"):
        texto = (PUBLIC / "js" / js_nome).read_text(encoding="utf-8")
        assert 'from "./polling.js"' in texto, f"{js_nome} deve usar o polling"
        assert "iniciarAtualizacaoAutomatica(" in texto and "mudou(" in texto, js_nome
        assert "location.reload" not in texto, f"{js_nome} nao pode recarregar a pagina"


def test_atualizacao_automatica_preserva_filtro_de_categoria():
    lote_js = (PUBLIC / "js" / "lote.js").read_text(encoding="utf-8")
    assert "const selecionada = selCat.value" in lote_js


def test_cadastro_upload_e_extracao_abrem_o_lote_como_recem_criado():
    for js_nome in ("formulario.js", "upload.js", "extracao.js"):
        texto = (PUBLIC / "js" / js_nome).read_text(encoding="utf-8")
        assert "lote.html?id=${encodeURIComponent(lote.id)}&novo=1" in texto, js_nome


def test_extracao_vai_direto_para_a_tela_do_lote():
    js = (PUBLIC / "js" / "extracao.js").read_text(encoding="utf-8")
    assert "window.location.href" in js
    assert "Abrir lote" not in js


def test_tela_do_lote_mostra_processamento_em_vez_de_erro():
    lote_js = (PUBLIC / "js" / "lote.js").read_text(encoding="utf-8")
    assert 'get("novo") === "1"' in lote_js
    assert "LIMITE_ESPERA_MS = 15000" in lote_js
    assert "Lote em processamento..." in lote_js
    assert "Calculando matriz de risco..." in lote_js
    assert "O processamento está demorando, tente novamente em instantes" in lote_js
    # A mudança de mensagem após o limite precisa redesenhar a tela (detector de mudança).
    assert "demorando: demorando()" in lote_js


def test_tela_do_lote_mantem_erros_reais_e_lote_inexistente():
    lote_js = (PUBLIC / "js" / "lote.js").read_text(encoding="utf-8")
    assert 'e.status === 404 || e.status === 422 ? "Lote não encontrado." : e.message' in lote_js
    assert 'mostrarAlerta(alerta, "erro"' in lote_js


def test_login_campos_com_mesma_largura():
    css = (PUBLIC / "css" / "styles.css").read_text(encoding="utf-8")
    assert "input[type=email]" in css


def test_login_sem_estilo_inline():
    html = (PUBLIC / "index.html").read_text(encoding="utf-8")
    assert "style=" not in html
