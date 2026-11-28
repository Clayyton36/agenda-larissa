"""Agenda da Larissa - etapa 2: agenda + Pix com QR Code.
Flask + SQLite. Tudo neste arquivo para ser facil de ler e mexer."""
import re
import sqlite3
from datetime import date, datetime, timedelta
from urllib.parse import quote

from flask import Flask, g, redirect, render_template, request, url_for, flash

from pix import payload_pix, qr_code_svg

NOME_NEGOCIO = "Agenda da Larissa"   # troque aqui quando ela escolher o nome
DIAS_LEMBRETE = 17                    # avisar a partir de N dias depois do ultimo atendimento
DB = "agenda.db"

# ---------- Pix (etapa 2) ----------
# CONFIRMAR estes 3 valores antes de usar de verdade:
try:
    from config_pix import PIX_CHAVE, PIX_NOME
except ImportError:
    PIX_CHAVE = "00000000000"
    PIX_NOME = "NOME DO RECEBEDOR"
PIX_CIDADE = "SAO PAULO"       # cidade, SEM ACENTO, ate 15 letras

app = Flask(__name__)
app.secret_key = "troque-esta-chave"


# ---------- banco ----------
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def fechar(_):
    c = g.pop("db", None)
    if c:
        c.close()


def init_db():
    c = sqlite3.connect(DB)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS clientes(
        id INTEGER PRIMARY KEY, nome TEXT NOT NULL, telefone TEXT, obs TEXT);
    CREATE TABLE IF NOT EXISTS servicos(
        id INTEGER PRIMARY KEY, nome TEXT NOT NULL, preco REAL NOT NULL, duracao_min INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS agendamentos(
        id INTEGER PRIMARY KEY,
        cliente_id INTEGER NOT NULL REFERENCES clientes(id),
        servico_id INTEGER NOT NULL REFERENCES servicos(id),
        inicio TEXT NOT NULL,           -- 'YYYY-MM-DD HH:MM'
        fim TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'agendado');  -- agendado | feito | cancelado
    """)
    if c.execute("SELECT COUNT(*) FROM servicos").fetchone()[0] == 0:
        c.executemany("INSERT INTO servicos(nome,preco,duracao_min) VALUES(?,?,?)",
                      [("Colocação", 130, 180), ("Manutenção", 100, 180)])
    c.commit()
    c.close()


# ---------- ajudantes ----------
def so_digitos(tel):
    d = re.sub(r"\D", "", tel or "")
    if d and not d.startswith("55") and len(d) <= 11:
        d = "55" + d
    return d


def link_whatsapp(tel, texto):
    d = so_digitos(tel)
    if not d:
        return None
    return f"https://wa.me/{d}?text={quote(texto)}"


def fmt_data(inicio):
    dt = datetime.strptime(inicio, "%Y-%m-%d %H:%M")
    dias = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
    return f"{dias[dt.weekday()]}, {dt:%d/%m} às {dt:%H:%M}"


def msg_confirmacao(nome, servico, inicio):
    primeiro = nome.split()[0]
    return (f"Oi, {primeiro}! Tudo bem? Confirmando seu horário de {servico.lower()}: "
            f"{fmt_data(inicio)}. Pode confirmar pra mim? 💕")


def msg_manutencao(nome):
    return (f"Oi, {nome.split()[0]}! Tudo bem? Seus cílios já estão chegando perto "
            f"da hora da manutenção. Quer que eu veja um horário pra você? 💕")


def tem_conflito(inicio, fim, ignorar_id=None):
    q = ("SELECT 1 FROM agendamentos WHERE status!='cancelado' AND inicio < ? AND fim > ?"
         + (" AND id != ?" if ignorar_id else ""))
    args = [fim, inicio] + ([ignorar_id] if ignorar_id else [])
    return db().execute(q, args).fetchone() is not None


app.jinja_env.globals.update(nome_negocio=NOME_NEGOCIO, fmt_data=fmt_data)
app.jinja_env.filters["brl"] = lambda v: f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def lembretes():
    """Clientes cujo ultimo atendimento passou de DIAS_LEMBRETE dias e que nao tem horario futuro."""
    agora = datetime.now().strftime("%Y-%m-%d %H:%M")
    linhas = db().execute("""
        SELECT c.id, c.nome, c.telefone, MAX(a.inicio) AS ultimo
        FROM clientes c JOIN agendamentos a ON a.cliente_id=c.id
        WHERE a.status!='cancelado' AND a.inicio <= ?
          AND NOT EXISTS (SELECT 1 FROM agendamentos f WHERE f.cliente_id=c.id
                          AND f.status='agendado' AND f.inicio > ?)
        GROUP BY c.id""", (agora, agora)).fetchall()
    out = []
    for l in linhas:
        dias = (date.today() - datetime.strptime(l["ultimo"], "%Y-%m-%d %H:%M").date()).days
        if dias >= DIAS_LEMBRETE:
            out.append({"id": l["id"], "nome": l["nome"], "dias": dias,
                        "wa": link_whatsapp(l["telefone"], msg_manutencao(l["nome"]))})
    return sorted(out, key=lambda x: -x["dias"])


# ---------- paginas ----------
@app.route("/")
def inicio():
    hoje = date.today().strftime("%Y-%m-%d")
    ags = db().execute("""
        SELECT a.*, c.nome AS cliente, c.telefone, s.nome AS servico, s.preco
        FROM agendamentos a JOIN clientes c ON c.id=a.cliente_id JOIN servicos s ON s.id=a.servico_id
        WHERE a.status='agendado' AND substr(a.inicio,1,10) >= ?
        ORDER BY a.inicio LIMIT 30""", (hoje,)).fetchall()
    itens = [dict(a, wa=link_whatsapp(a["telefone"], msg_confirmacao(a["cliente"], a["servico"], a["inicio"])),
                  dia=a["inicio"][:10] == hoje) for a in ags]
    return render_template("inicio.html", itens=itens, lembretes=lembretes())


@app.route("/agendar", methods=["GET", "POST"])
def agendar():
    d = db()
    if request.method == "POST":
        f = request.form
        serv = d.execute("SELECT * FROM servicos WHERE id=?", (f["servico_id"],)).fetchone()
        try:
            ini = datetime.strptime(f"{f['data']} {f['hora']}", "%Y-%m-%d %H:%M")
        except ValueError:
            flash("Data ou hora inválida.")
            return redirect(url_for("agendar"))
        fim = ini + timedelta(minutes=serv["duracao_min"])
        i, e = ini.strftime("%Y-%m-%d %H:%M"), fim.strftime("%Y-%m-%d %H:%M")
        if tem_conflito(i, e):
            flash("Esse horário bate com outro atendimento. Escolha outro.")
            return redirect(url_for("agendar", cliente_id=f["cliente_id"]))
        d.execute("INSERT INTO agendamentos(cliente_id,servico_id,inicio,fim) VALUES(?,?,?,?)",
                  (f["cliente_id"], f["servico_id"], i, e))
        d.commit()
        flash("Horário marcado!")
        return redirect(url_for("inicio"))
    return render_template("agendar.html",
                           clientes=d.execute("SELECT * FROM clientes ORDER BY nome").fetchall(),
                           servicos=d.execute("SELECT * FROM servicos ORDER BY id").fetchall(),
                           cliente_id=request.args.get("cliente_id", type=int),
                           hoje=date.today().strftime("%Y-%m-%d"))


@app.route("/agendamento/<int:id>/<acao>", methods=["POST"])
def mudar_status(id, acao):
    if acao in ("feito", "cancelado"):
        db().execute("UPDATE agendamentos SET status=? WHERE id=?", (acao, id))
        db().commit()
    return redirect(url_for("inicio"))


@app.route("/clientes", methods=["GET", "POST"])
def clientes():
    d = db()
    if request.method == "POST":
        nome = request.form["nome"].strip()
        if nome:
            d.execute("INSERT INTO clientes(nome,telefone,obs) VALUES(?,?,?)",
                      (nome, request.form["telefone"].strip(), request.form["obs"].strip()))
            d.commit()
            flash("Cliente cadastrada.")
        return redirect(url_for("clientes"))
    lista = d.execute("SELECT * FROM clientes ORDER BY nome").fetchall()
    return render_template("clientes.html", lista=lista)


@app.route("/servicos", methods=["GET", "POST"])
def servicos():
    d = db()
    if request.method == "POST":
        f = request.form
        if f.get("id"):
            d.execute("UPDATE servicos SET nome=?, preco=?, duracao_min=? WHERE id=?",
                      (f["nome"], float(f["preco"].replace(",", ".")), int(f["duracao_min"]), f["id"]))
        else:
            d.execute("INSERT INTO servicos(nome,preco,duracao_min) VALUES(?,?,?)",
                      (f["nome"], float(f["preco"].replace(",", ".")), int(f["duracao_min"])))
        d.commit()
        flash("Serviço salvo.")
        return redirect(url_for("servicos"))
    return render_template("servicos.html", lista=d.execute("SELECT * FROM servicos ORDER BY id").fetchall())


@app.route("/pix")
def pix():
    """QR Code Pix com o valor de cada servico, ou um valor avulso (?valor=)."""
    itens = []
    for s in db().execute("SELECT * FROM servicos ORDER BY id").fetchall():
        codigo = payload_pix(PIX_CHAVE, PIX_NOME, PIX_CIDADE, s["preco"])
        itens.append(dict(s, codigo=codigo, qr=qr_code_svg(codigo)))
    avulso = codigo_avulso = qr_avulso = None
    bruto = request.args.get("valor", "").strip().replace(",", ".")
    if bruto:
        try:
            avulso = float(bruto)
            if avulso <= 0 or avulso > 99999:
                raise ValueError
            codigo_avulso = payload_pix(PIX_CHAVE, PIX_NOME, PIX_CIDADE, avulso)
            qr_avulso = qr_code_svg(codigo_avulso)
        except ValueError:
            flash("Valor inválido. Exemplo: 130 ou 130,00.")
            return redirect(url_for("pix"))
    return render_template("pix.html", itens=itens, chave=PIX_CHAVE,
                           avulso=avulso, codigo_avulso=codigo_avulso, qr_avulso=qr_avulso)


# ---------- Caixa (etapa 3) ----------
FORMAS = ["Pix", "Cartão", "Dinheiro"]
app.jinja_env.globals.update(formas=FORMAS)


def init_caixa():
    c = sqlite3.connect(DB)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS lancamentos(
        id INTEGER PRIMARY KEY,
        tipo TEXT NOT NULL,              -- entrada | saida
        data TEXT NOT NULL,              -- 'YYYY-MM-DD'
        descricao TEXT NOT NULL,
        valor REAL NOT NULL,
        forma TEXT,                      -- Pix | Cartão | Dinheiro
        agendamento_id INTEGER UNIQUE);  -- liga a entrada ao horário (evita cobrar 2x)
    """)
    c.commit()
    c.close()


init_caixa()


def le_valor(txt):
    """'130', '130,00', '1.234,50' -> float. Levanta ValueError se invalido."""
    t = (txt or "").replace("R$", "").replace(" ", "").strip()
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    v = round(float(t), 2)
    if v <= 0 or v > 999999:
        raise ValueError
    return v


def soma(mes_ou_dia):
    """Entradas, saidas e saldo de um periodo ('YYYY-MM' ou 'YYYY-MM-DD')."""
    r = db().execute("""
        SELECT COALESCE(SUM(CASE WHEN tipo='entrada' THEN valor END),0) AS entradas,
               COALESCE(SUM(CASE WHEN tipo='saida' THEN valor END),0) AS saidas
        FROM lancamentos WHERE data LIKE ?""", (mes_ou_dia + "%",)).fetchone()
    return {"entradas": r["entradas"], "saidas": r["saidas"], "saldo": r["entradas"] - r["saidas"]}


def mes_vizinho(mes, delta):
    a, m = int(mes[:4]), int(mes[5:7])
    m += delta
    if m == 0:
        a, m = a - 1, 12
    elif m == 13:
        a, m = a + 1, 1
    return f"{a:04d}-{m:02d}"


@app.route("/caixa")
def caixa():
    hoje = date.today().strftime("%Y-%m-%d")
    mes = request.args.get("mes", hoje[:7])
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", mes):
        mes = hoje[:7]
    d = db()
    lista = d.execute("SELECT * FROM lancamentos WHERE data LIKE ? ORDER BY data DESC, id DESC",
                      (mes + "%",)).fetchall()
    por_forma = d.execute("""SELECT COALESCE(forma,'Outro') AS forma, SUM(valor) AS total
        FROM lancamentos WHERE tipo='entrada' AND data LIKE ? GROUP BY 1 ORDER BY 2 DESC""",
                          (mes + "%",)).fetchall()
    a_receber = d.execute("""
        SELECT a.id, a.inicio, c.nome AS cliente, s.nome AS servico, s.preco
        FROM agendamentos a JOIN clientes c ON c.id=a.cliente_id JOIN servicos s ON s.id=a.servico_id
        WHERE a.status='feito'
          AND NOT EXISTS (SELECT 1 FROM lancamentos l WHERE l.agendamento_id=a.id)
        ORDER BY a.inicio DESC LIMIT 20""").fetchall()
    return render_template("caixa.html", hoje=hoje, mes=mes, lista=lista, por_forma=por_forma,
                           a_receber=a_receber, dia=soma(hoje), tot_mes=soma(mes),
                           anterior=mes_vizinho(mes, -1), proximo=mes_vizinho(mes, 1),
                           eh_mes_atual=(mes == hoje[:7]))


@app.route("/caixa/novo", methods=["POST"])
def caixa_novo():
    f = request.form
    tipo = "saida" if f.get("tipo") == "saida" else "entrada"
    desc = f.get("descricao", "").strip()
    try:
        valor = le_valor(f.get("valor"))
        dia = datetime.strptime(f.get("data") or date.today().strftime("%Y-%m-%d"),
                                "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        flash("Valor ou data inválidos. Exemplo de valor: 50 ou 50,00.")
        return redirect(url_for("caixa"))
    if not desc:
        desc = "Entrada avulsa" if tipo == "entrada" else "Saída"
    forma = f.get("forma") if f.get("forma") in FORMAS else None
    db().execute("INSERT INTO lancamentos(tipo,data,descricao,valor,forma) VALUES(?,?,?,?,?)",
                 (tipo, dia, desc, valor, forma))
    db().commit()
    flash("Entrada registrada." if tipo == "entrada" else "Saída registrada.")
    return redirect(url_for("caixa", mes=dia[:7]))


@app.route("/caixa/<int:id>/apagar", methods=["POST"])
def caixa_apagar(id):
    db().execute("DELETE FROM lancamentos WHERE id=?", (id,))
    db().commit()
    flash("Lançamento apagado.")
    return redirect(request.referrer or url_for("caixa"))


@app.route("/agendamento/<int:id>/pago", methods=["POST"])
def marcar_pago(id):
    """Marca o horario como feito e registra a entrada no caixa."""
    d = db()
    a = d.execute("""SELECT a.id, c.nome AS cliente, s.nome AS servico, s.preco
        FROM agendamentos a JOIN clientes c ON c.id=a.cliente_id JOIN servicos s ON s.id=a.servico_id
        WHERE a.id=?""", (id,)).fetchone()
    forma = request.form.get("forma")
    if not a or forma not in FORMAS:
        flash("Escolha a forma de pagamento.")
        return redirect(request.referrer or url_for("inicio"))
    try:
        valor = le_valor(request.form["valor"]) if request.form.get("valor", "").strip() else a["preco"]
    except ValueError:
        flash("Valor inválido.")
        return redirect(request.referrer or url_for("inicio"))
    d.execute("UPDATE agendamentos SET status='feito' WHERE id=?", (id,))
    novo = d.execute("""INSERT OR IGNORE INTO lancamentos(tipo,data,descricao,valor,forma,agendamento_id)
        VALUES('entrada',?,?,?,?,?)""", (date.today().strftime("%Y-%m-%d"),
                                         f"{a['servico']} · {a['cliente']}", valor, forma, id))
    d.commit()
    flash(f"Recebido: {a['cliente']} ({forma})." if novo.rowcount else "Esse horário já estava pago no caixa.")
    return redirect(request.referrer or url_for("inicio"))


# ---------- Estoque (etapa 4) ----------


def init_estoque():
    c = sqlite3.connect(DB)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS insumos(
        id INTEGER PRIMARY KEY,
        nome TEXT NOT NULL,
        unidade TEXT NOT NULL DEFAULT 'un',   -- un, cx, pct, ml...
        quantidade REAL NOT NULL DEFAULT 0,
        minimo REAL NOT NULL DEFAULT 1);      -- avisa "acabando" ao chegar nesse nivel
    CREATE TABLE IF NOT EXISTS mov_estoque(
        id INTEGER PRIMARY KEY,
        insumo_id INTEGER NOT NULL REFERENCES insumos(id),
        tipo TEXT NOT NULL,              -- entrada | saida
        quantidade REAL NOT NULL,
        data TEXT NOT NULL,              -- 'YYYY-MM-DD'
        obs TEXT,
        lancamento_id INTEGER);          -- saida no caixa gerada pela compra
    """)
    if c.execute("SELECT COUNT(*) FROM insumos").fetchone()[0] == 0:
        c.executemany("INSERT INTO insumos(nome,unidade,quantidade,minimo) VALUES(?,?,0,1)",
                      [("Cola de cílios", "un"), ("Fios / volumes", "cx"),
                       ("Pinça", "un"), ("Removedor", "un")])
    c.commit()
    c.close()


init_estoque()


def fmt_qtd(q):
    """1.0 -> '1', 2.5 -> '2,5'."""
    return f"{q:g}".replace(".", ",")


app.jinja_env.filters["qtd"] = fmt_qtd


def le_qtd(txt, permite_zero=False):
    """Quantidade digitada ('2' ou '2,5') -> float. Levanta ValueError se invalido."""
    t = (txt or "").replace(" ", "").replace(",", ".").strip()
    v = float(t)
    if v < 0 or v > 9999 or (v == 0 and not permite_zero):
        raise ValueError
    return v


@app.route("/estoque")
def estoque():
    d = db()
    itens = d.execute("SELECT * FROM insumos ORDER BY nome").fetchall()
    acabando = [i for i in itens if i["quantidade"] <= i["minimo"]]
    movs = d.execute("""
        SELECT m.*, i.nome, i.unidade FROM mov_estoque m
        JOIN insumos i ON i.id=m.insumo_id
        ORDER BY m.id DESC LIMIT 15""").fetchall()
    return render_template("estoque.html", itens=itens, acabando=acabando, movs=movs)


@app.route("/estoque/novo", methods=["POST"])
def insumo_novo():
    f = request.form
    nome = f.get("nome", "").strip()
    if not nome:
        flash("Dê um nome para o insumo.")
        return redirect(url_for("estoque"))
    unidade = f.get("unidade", "").strip() or "un"
    try:
        qtd = le_qtd(f["quantidade"], permite_zero=True) if f.get("quantidade", "").strip() else 0.0
        minimo = le_qtd(f["minimo"], permite_zero=True) if f.get("minimo", "").strip() else 1.0
    except ValueError:
        flash("Quantidade ou mínimo inválidos. Exemplo: 2 ou 2,5.")
        return redirect(url_for("estoque"))
    cur = db().execute("INSERT INTO insumos(nome,unidade,quantidade,minimo) VALUES(?,?,?,?)",
                       (nome, unidade, qtd, minimo))
    if qtd > 0:
        db().execute("INSERT INTO mov_estoque(insumo_id,tipo,quantidade,data,obs) VALUES(?,?,?,?,?)",
                     (cur.lastrowid, "entrada", qtd,
                      date.today().strftime("%Y-%m-%d"), "Saldo inicial"))
    db().commit()
    flash(f"Insumo cadastrado: {nome}.")
    return redirect(url_for("estoque"))


@app.route("/estoque/<int:id>/entrada", methods=["POST"])
def estoque_entrada(id):
    """Compra (ou ajuste) de insumo. Se informar o valor, lanca a saida no caixa."""
    d = db()
    i = d.execute("SELECT * FROM insumos WHERE id=?", (id,)).fetchone()
    if not i:
        return redirect(url_for("estoque"))
    f = request.form
    try:
        qtd = le_qtd(f.get("quantidade"))
    except ValueError:
        flash("Quantidade inválida. Exemplo: 1 ou 2,5.")
        return redirect(url_for("estoque"))
    valor = None
    if f.get("valor", "").strip():
        try:
            valor = le_valor(f["valor"])
        except ValueError:
            flash("Valor da compra inválido. Exemplo: 45,90.")
            return redirect(url_for("estoque"))
    hoje = date.today().strftime("%Y-%m-%d")
    lanc_id = None
    if valor is not None:
        forma = f.get("forma") if f.get("forma") in FORMAS else None
        cur = d.execute(
            "INSERT INTO lancamentos(tipo,data,descricao,valor,forma) VALUES('saida',?,?,?,?)",
            (hoje, f"Compra: {i['nome']}", valor, forma))
        lanc_id = cur.lastrowid
    d.execute("UPDATE insumos SET quantidade = quantidade + ? WHERE id=?", (qtd, id))
    d.execute("""INSERT INTO mov_estoque(insumo_id,tipo,quantidade,data,obs,lancamento_id)
                 VALUES(?,?,?,?,?,?)""",
              (id, "entrada", qtd, hoje, "Compra" if valor is not None else None, lanc_id))
    d.commit()
    flash(f"Entrada de {fmt_qtd(qtd)} {i['unidade']} em {i['nome']}."
          + (" Compra lançada no caixa." if valor is not None else ""))
    return redirect(url_for("estoque"))


@app.route("/estoque/<int:id>/saida", methods=["POST"])
def estoque_saida(id):
    """Uso ou perda de insumo (nao mexe no caixa: o gasto ja entrou na compra)."""
    d = db()
    i = d.execute("SELECT * FROM insumos WHERE id=?", (id,)).fetchone()
    if not i:
        return redirect(url_for("estoque"))
    try:
        qtd = le_qtd(request.form.get("quantidade"))
    except ValueError:
        flash("Quantidade inválida. Exemplo: 1 ou 2,5.")
        return redirect(url_for("estoque"))
    if qtd > i["quantidade"]:
        flash(f"Só há {fmt_qtd(i['quantidade'])} {i['unidade']} de {i['nome']}.")
        return redirect(url_for("estoque"))
    d.execute("UPDATE insumos SET quantidade = quantidade - ? WHERE id=?", (qtd, id))
    d.execute("INSERT INTO mov_estoque(insumo_id,tipo,quantidade,data,obs) VALUES(?,?,?,?,?)",
              (id, "saida", qtd, date.today().strftime("%Y-%m-%d"),
               request.form.get("obs", "").strip() or None))
    d.commit()
    flash(f"Saída de {fmt_qtd(qtd)} {i['unidade']} em {i['nome']}.")
    return redirect(url_for("estoque"))


@app.route("/estoque/<int:id>/minimo", methods=["POST"])
def estoque_minimo(id):
    try:
        minimo = le_qtd(request.form.get("minimo"), permite_zero=True)
    except ValueError:
        flash("Mínimo inválido. Exemplo: 1 ou 2.")
        return redirect(url_for("estoque"))
    db().execute("UPDATE insumos SET minimo=? WHERE id=?", (minimo, id))
    db().commit()
    flash("Estoque mínimo atualizado.")
    return redirect(url_for("estoque"))


@app.route("/estoque/<int:id>/apagar", methods=["POST"])
def insumo_apagar(id):
    d = db()
    d.execute("DELETE FROM mov_estoque WHERE insumo_id=?", (id,))
    d.execute("DELETE FROM insumos WHERE id=?", (id,))
    d.commit()
    flash("Insumo apagado.")
    return redirect(url_for("estoque"))


# ---------- Senha e backup (etapa 5) ----------
import os
import sqlite3
from datetime import date, datetime, timedelta
import glob
import secrets
import shutil
import time
from flask import send_file, session
from werkzeug.security import check_password_hash, generate_password_hash

PASTA_DADOS = os.path.dirname(os.path.abspath(DB))
PASTA_BACKUP = os.path.join(PASTA_DADOS, "backups")
ARQ_CHAVE = os.path.join(PASTA_DADOS, "chave_secreta.txt")
BACKUPS_GUARDAR = 14          # quantas copias automaticas manter
TENTATIVAS_MAX = 5            # erros de senha antes de esperar
ESPERA_SEG = 60

# chave da sessao: gerada uma vez e guardada num arquivo (nao precisa mexer)
if not os.path.exists(ARQ_CHAVE):
    with open(ARQ_CHAVE, "w") as _f:
        _f.write(secrets.token_hex(32))
    try:
        os.chmod(ARQ_CHAVE, 0o600)
    except OSError:
        pass
app.secret_key = open(ARQ_CHAVE).read().strip()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    # ao colocar online com https, rode com AGENDA_HTTPS=1 para o cookie so viajar seguro
    SESSION_COOKIE_SECURE=os.environ.get("AGENDA_HTTPS") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)


def init_acesso():
    c = sqlite3.connect(DB)
    c.execute("CREATE TABLE IF NOT EXISTS acesso(id INTEGER PRIMARY KEY CHECK (id=1), senha_hash TEXT NOT NULL)")
    c.commit()
    c.close()


init_acesso()
_erros = {}   # ip -> (quantidade, ate_quando)


def senha_definida():
    r = db().execute("SELECT senha_hash FROM acesso WHERE id=1").fetchone()
    return r["senha_hash"] if r else None


def bloqueado():
    n, ate = _erros.get(request.remote_addr, (0, 0))
    if n >= TENTATIVAS_MAX and time.time() < ate:
        return int(ate - time.time()) + 1
    return 0


def registra_erro():
    n, _ = _erros.get(request.remote_addr, (0, 0))
    _erros[request.remote_addr] = (n + 1, time.time() + ESPERA_SEG)


def destino_seguro(txt):
    return txt if txt and txt.startswith("/") and not txt.startswith("//") else url_for("inicio")


def backup_agora(motivo="auto"):
    os.makedirs(PASTA_BACKUP, exist_ok=True)
    nome = f"agenda-{datetime.now().strftime('%Y-%m-%d_%H%M%S')}-{motivo}.db"
    destino = os.path.join(PASTA_BACKUP, nome)
    origem = sqlite3.connect(DB)
    copia = sqlite3.connect(destino)
    origem.backup(copia)
    copia.close()
    origem.close()
    antigos = sorted(glob.glob(os.path.join(PASTA_BACKUP, "agenda-*-auto.db")))
    for velho in antigos[:-BACKUPS_GUARDAR]:
        os.remove(velho)
    return destino


def backup_do_dia():
    hoje = datetime.now().strftime("%Y-%m-%d")
    if not glob.glob(os.path.join(PASTA_BACKUP, f"agenda-{hoje}_*-auto.db")):
        backup_agora("auto")


@app.before_request
def exige_senha():
    if request.endpoint in (None, "static", "login", "primeiro_acesso"):
        return None
    if not senha_definida():
        return redirect(url_for("primeiro_acesso"))
    if not session.get("ok"):
        return redirect(url_for("login", next=request.full_path.rstrip("?")))
    try:
        backup_do_dia()          # uma copia automatica por dia
    except Exception:
        pass
    return None


@app.after_request
def sem_cache(resp):
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


@app.route("/primeiro-acesso", methods=["GET", "POST"])
def primeiro_acesso():
    if senha_definida():
        return redirect(url_for("login"))
    if request.method == "POST":
        s1, s2 = request.form.get("senha", ""), request.form.get("senha2", "")
        if len(s1) < 6:
            flash("A senha precisa ter pelo menos 6 caracteres.")
        elif s1 != s2:
            flash("As duas senhas não são iguais.")
        else:
            db().execute("INSERT INTO acesso(id, senha_hash) VALUES(1, ?)", (generate_password_hash(s1),))
            db().commit()
            session.clear()
            session.permanent = True
            session["ok"] = True
            flash("Senha criada. Pronto, você está dentro.")
            return redirect(url_for("inicio"))
    return render_template("login.html", primeiro=True, nome_negocio=NOME_NEGOCIO)


@app.route("/login", methods=["GET", "POST"])
def login():
    if not senha_definida():
        return redirect(url_for("primeiro_acesso"))
    if session.get("ok"):
        return redirect(url_for("inicio"))
    prox = destino_seguro(request.values.get("next"))
    if request.method == "POST":
        esperar = bloqueado()
        if esperar:
            flash(f"Muitas tentativas. Espere {esperar} segundos.")
        elif check_password_hash(senha_definida(), request.form.get("senha", "")):
            _erros.pop(request.remote_addr, None)
            session.clear()
            session.permanent = True
            session["ok"] = True
            return redirect(prox)
        else:
            registra_erro()
            flash("Senha errada.")
    return render_template("login.html", primeiro=False, prox=prox, nome_negocio=NOME_NEGOCIO)


@app.route("/sair")
def sair():
    session.clear()
    return redirect(url_for("login"))


@app.route("/senha", methods=["GET", "POST"])
def trocar_senha():
    if request.method == "POST":
        atual, n1, n2 = (request.form.get(k, "") for k in ("atual", "senha", "senha2"))
        if not check_password_hash(senha_definida(), atual):
            flash("A senha atual está errada.")
        elif len(n1) < 6:
            flash("A nova senha precisa ter pelo menos 6 caracteres.")
        elif n1 != n2:
            flash("As duas senhas novas não são iguais.")
        else:
            db().execute("UPDATE acesso SET senha_hash=? WHERE id=1", (generate_password_hash(n1),))
            db().commit()
            flash("Senha trocada.")
            return redirect(url_for("inicio"))
    return render_template("senha.html")


@app.route("/backup")
def backup():
    arqs = sorted(glob.glob(os.path.join(PASTA_BACKUP, "agenda-*.db")), reverse=True)[:10]
    lista = []
    for a in arqs:
        t = datetime.fromtimestamp(os.path.getmtime(a))
        lista.append((os.path.basename(a), t.strftime("%d/%m/%Y %H:%M"), os.path.getsize(a) // 1024))
    return render_template("backup.html", lista=lista, pasta=PASTA_BACKUP)


@app.route("/backup/agora", methods=["POST"])
def backup_manual():
    backup_agora("manual")
    flash("Cópia feita na pasta backups.")
    return redirect(url_for("backup"))


@app.route("/backup/baixar")
def backup_baixar():
    caminho = backup_agora("download")
    return send_file(caminho, as_attachment=True,
                     download_name=f"agenda-larissa-{date.today().strftime('%Y-%m-%d')}.db")


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000, debug=True)
