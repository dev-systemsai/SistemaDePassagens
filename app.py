import functools
from io import BytesIO
import os
import re
import secrets
import unicodedata
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

import click
from flask import Flask, abort, flash, g, redirect, render_template, request, send_file, session, url_for
from receipts import receipt_pdf, print_receipt
from movement_report import movement_pdf
from werkzeug.security import check_password_hash, generate_password_hash

from database import Engine, IntegrityError, UniqueViolation
from migration import import_sqlite
from registries import PARAMETERS, ADMIN_ONLY, MOVEMENT_STATES, NAV_GROUPS, PAYMENTS, REGISTRIES, Field, reference

app = Flask(__name__, instance_relative_config=True)
instance = Path(app.instance_path)
instance.mkdir(exist_ok=True)
secret = os.environ.get("ATAC_SECRET_KEY")
if secret is None:
    secret_file = instance / "secret.key"
    try:
        with secret_file.open("x", encoding="ascii") as handle:
            handle.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    secret = secret_file.read_text(encoding="ascii").strip()
app.config.update(
    SECRET_KEY=secret,
    SESSION_COOKIE_NAME="atac_session_v2",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("ATAC_HTTPS") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=10),
    MAX_CONTENT_LENGTH=64 * 1024,
)
SCHEMA = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8").replace("\ufeff", "")


def database_url():
    """Endereço do PostgreSQL: variável ATAC_DATABASE_URL ou arquivo instance/database.url."""
    url = os.environ.get("ATAC_DATABASE_URL")
    if not url:
        url_file = instance / "database.url"
        url = url_file.read_text(encoding="utf-8").strip() if url_file.exists() else ""
    if not url:
        raise RuntimeError("Configure o PostgreSQL em ATAC_DATABASE_URL ou no arquivo instance/database.url "
                           "(ex.: postgresql://usuario:senha@127.0.0.1:5432/atac).")
    return url


engine = Engine(database_url(), SCHEMA, max_size=int(os.environ.get("ATAC_DB_POOL", "10")))
LIMITS = {k: int(v) for k, v in re.findall(r"length\((\w+)\) <= (\d+)", SCHEMA)}
ZONE = ZoneInfo(os.environ.get("ATAC_TIMEZONE", "America/Belem"))
DEMO_PASSWORD = "Passagens2026!"
SUSPENSION_TARGETS = ("SUS_CodgMotorista", "SUS_CodgCobrador", "SUS_CodgProprietario", "SUS_CodgAutorizacao")


class ValidationError(ValueError):
    pass


def now():
    return datetime.now(ZONE)


def search_text(text):
    normalized = unicodedata.normalize("NFKD", str(text or "").casefold())
    return "".join(character for character in normalized if not unicodedata.combining(character))


def password_hash(password):
    return generate_password_hash(password, method="pbkdf2:sha256:1000000")


def db():
    if "db" not in g:
        g.db = engine.acquire()
    return g.db


@app.teardown_appcontext
def close_db(_error):
    connection = g.pop("db", None)
    if connection is not None:
        engine.release(connection)


def one(sql, args=()):
    return db().execute(sql, args).fetchone()


def all_rows(sql, args=()):
    return db().execute(sql, args).fetchall()


def insert(table, values):
    columns = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    return db().execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders}) RETURNING id",
                        tuple(values.values())).fetchone()[0]


def update(table, values, **key):
    set_sql = ", ".join(f"{name} = ?" for name in values)
    where = " AND ".join(f"{name} = ?" for name in key)
    db().execute(f"UPDATE {table} SET {set_sql} WHERE {where}", (*values.values(), *key.values()))


def audit(prefix, login, new=False):
    timestamp = now()
    result = {}
    for label in ("Inc", "Alt") if new else ("Alt",):
        result.update({
            f"{prefix}_Usuario{label}": login,
            f"{prefix}_Data{label}": timestamp.date().isoformat(),
            f"{prefix}_Hora{label}": timestamp.strftime("%H%M%S"),
        })
    return result


def next_number(tenant, kind, table, tenant_column, value_column, floor=0, scope=None):
    where = f"{tenant_column} = ?"
    args = (tenant,)
    if scope is not None:
        where += f" AND {scope[0]} = ?"
        args += (scope[1],)
    existing = one(f"SELECT COALESCE(MAX({value_column}),0) FROM {table} WHERE {where}", args)[0]
    sequence = one("SELECT ultimo FROM sequencias WHERE empresa = ? AND tipo = ?", (tenant, kind))
    value = max(existing, floor, sequence["ultimo"] if sequence else 0) + 1
    db().execute("""INSERT INTO sequencias (empresa, tipo, ultimo) VALUES (?, ?, ?)
                  ON CONFLICT(empresa, tipo) DO UPDATE SET ultimo = excluded.ultimo""", (tenant, kind, value))
    return value


def amount(value):
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def brl(value):
    number = f"{amount(value):,.2f}".translate(str.maketrans(",.", ".,"))
    return f"R$ {number}"


def brdate(value):
    if not value:
        return "—"
    try:
        return date.fromisoformat(str(value)[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return str(value)


def brtime(value):
    if not value:
        return "—"
    value = str(value)
    return value[:5] if ":" in value else f"{value[:2]}:{value[2:4]}"


app.jinja_env.filters.update(brl=brl, brdate=brdate, brtime=brtime,
                             control=lambda value: f"{int(value):010d}")


@app.before_request
def request_context():
    if request.endpoint == "static":
        return
    if request.method == "POST":
        token = request.form.get("_csrf", "")
        expected = session.get("_csrf")
        if not expected or not secrets.compare_digest(token, expected):
            abort(400, "Solicitação expirada. Recarregue a página e tente novamente.")
    g.user = None
    g.company = None
    g.companies = []
    g.is_admin = False
    g.tenant = None
    if session.get("uid"):
        g.user = one("SELECT id, login, nome, perfil FROM usuarios WHERE id = ?", (session["uid"],))
        if g.user:
            g.is_admin = g.user["perfil"] == "admin"
            if g.is_admin:
                g.companies = all_rows("SELECT * FROM csb01000 ORDER BY id")
            else:
                g.companies = all_rows("""SELECT c.* FROM csb01000 c JOIN usuario_empresa u
                                         ON u.empresa = c.id WHERE u.usuario = ?
                                         ORDER BY c.id""", (g.user["id"],))
            g.company = next((c for c in g.companies if c["id"] == session.get("tenant")),
                             g.companies[0] if g.companies else None)
            g.tenant = g.company["id"] if g.company else None
            if session.get("tenant") != g.tenant:
                session["tenant"] = g.tenant
    if (request.method == "POST" and g.user and request.endpoint not in {"switch_company", "logout"}
            and request.form.get("_empresa") != (str(g.tenant) if g.tenant is not None else "")):
        abort(400, "A empresa ativa mudou. Abra o registro novamente antes de continuar.")



@app.after_request
def response_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


def csrf():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


@app.context_processor
def layout_context():
    return dict(csrf=csrf, nav_groups=NAV_GROUPS, registries=REGISTRIES, admin_only=ADMIN_ONLY,
                payments=PAYMENTS, today=now().date().isoformat())


def login_required(handler):
    @functools.wraps(handler)
    def wrapped(*args, **kwargs):
        if not g.user:
            return redirect(url_for("login"))
        return handler(*args, **kwargs)
    return wrapped


def tenant_required(handler):
    @login_required
    @functools.wraps(handler)
    def wrapped(*args, **kwargs):
        if g.tenant is None:
            flash("Selecione ou cadastre uma empresa para continuar.", "erro")
            return redirect(url_for("registry_list", slug="empresas") if g.is_admin else url_for("dashboard"))
        return handler(*args, **kwargs)
    return wrapped


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(500)
def error_page(error):
    descriptions = {400: "Verifique a solicitação e tente novamente.", 403: "Você não tem acesso a esta operação.",
                    404: "O registro ou a página não foi encontrado.", 413: "A solicitação é maior do que o limite permitido.",
                    500: "O sistema encontrou um erro. Tente novamente em instantes."}
    message = error.description if error.code == 400 and error.description != "The browser (or proxy) sent a request that this server could not understand." else descriptions[error.code]
    return render_template("error.html", code=error.code, message=message), error.code


@app.route("/entrar", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("dashboard"))
    error = None
    if request.method == "POST":
        username = request.form.get("login", "").strip()
        row = one("SELECT * FROM usuarios WHERE lower(login) = lower(?)", (username,))
        password = request.form.get("senha", "")
        if row and len(password) <= 256 and check_password_hash(row["senha"], password):
            session.clear()
            session["uid"] = row["id"]
            session.permanent = True
            return redirect(url_for("dashboard"))
        error = "Usuário ou senha inválidos."
    demo = bool(one("SELECT 1 FROM usuarios WHERE login = 'admin'") and
                os.environ.get("ATAC_DEMO", "0") == "1")
    return render_template("login.html", error=error, demo=demo)


@app.post("/sair")
@login_required
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.post("/empresa-ativa")
@login_required
def switch_company():
    company = request.form.get("empresa", type=int)
    if company not in [row["id"] for row in g.companies]:
        abort(403)
    session["tenant"] = company
    if request.form.get("origem") == "movimentos":
        return redirect(url_for("movements"))
    return redirect(url_for("dashboard"))


def get_registry(slug):
    spec = REGISTRIES.get(slug)
    if not spec:
        abort(404)
    if slug in ADMIN_ONLY and not g.is_admin:
        abort(403)
    return spec


def registry_record(slug, spec, key):
    if not 0 < key <= 9223372036854775807:
        abort(404)
    if slug == "empresas":
        row = one(f"SELECT * FROM {spec.table} WHERE id = ?", (key,))
    else:
        row = one(f"SELECT * FROM {spec.table} WHERE {spec.tenant} = ? AND id = ?", (g.tenant, key))
    if not row:
        abort(404)
    return row


def lookup_options(field):
    if field.kind == "choice":
        return field.options
    spec = REGISTRIES[field.options]
    if field.options == "autorizacoes":
        return {r["id"]: authorization_label(r) for r in active_authorizations()}
    sql = f"SELECT id, {spec.title} FROM {spec.table} WHERE {spec.tenant} = ? ORDER BY {spec.title}"
    return {row[0]: row[1] for row in all_rows(sql, (g.tenant,))}


def authorization_label(row):
    if row["AUT_Numero"]:
        return f'{row["AUT_Numero"]} · {row["AUT_PlacaCarro"]}'
    return row["AUT_PlacaCarro"]


def read_field(field, options=None):
    value = request.form.get(field.name, "").strip()
    if not value:
        if field.required:
            raise ValidationError(f"Preencha o campo {field.label}.")
        if field.kind == "reference" or field.name == "B01_Optante":
            return None
        return 0 if field.kind in {"int", "integer32", "registration", "money", "balance", "cpf", "cnpj", "cep"} else ""
    try:
        if field.kind in {"choice", "reference"}:
            for option in options:
                if str(option) == value:
                    return option
            raise ValueError()
        if field.kind == "registration":
            digits = re.sub(r"[ ./-]", "", value)
            if not re.fullmatch(r"[0-9]{1,18}", digits):
                raise ValueError()
            return int(digits)
        if field.kind in {"int", "positive", "integer32"}:
            number = int(value)
            maximum = 2147483647 if field.kind == "integer32" else 32767
            if number < (1 if field.kind == "positive" else 0) or number > maximum:
                raise ValueError()
            return number
        if field.kind in {"cpf", "cnpj", "cep"}:
            digits = re.sub(r"[ .()/\-]", "", value)
            if not digits.isascii() or not digits.isdigit() or len(digits) != {"cpf": 11, "cnpj": 14, "cep": 8}[field.kind]:
                raise ValueError()
            return int(digits)
        if field.kind in {"money", "balance"}:
            value = value.replace(".", "").replace(",", ".") if "," in value else value
            number = Decimal(value)
            if not number.is_finite() or abs(number) > 999999999 or (number < 0 and field.kind != "balance"):
                raise ValueError()
            return float(amount(number))
        if field.kind == "date":
            return date.fromisoformat(value).isoformat()
        if field.kind == "time":
            return time.fromisoformat(value).strftime("%H%M00")
        if field.kind == "email" and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError()
        if len(value) > LIMITS.get(field.name, 200):
            raise ValueError()
        return value
    except (ValueError, InvalidOperation):
        raise ValidationError(f"Informe um valor válido para {field.label}.") from None


def parse_fields(fields, options):
    return {field.name: read_field(field, options.get(field.name)) for field in fields}


def fields_options(fields):
    return {f.name: lookup_options(f) for f in fields if f.kind in {"choice", "reference"}}


def field_values(fields, row=None):
    if request.method == "POST":
        return request.form
    result = {}
    for field in fields:
        value = row[field.name] if row is not None else field.default
        if value is None:
            value = ""
        if field.kind in {"cpf", "cnpj", "cep"}:
            sizes = {"cpf": 11, "cnpj": 14, "cep": 8}
            value = str(value).zfill(sizes[field.kind]) if value else ""
        elif field.kind == "date":
            value = str(value)[:10] or (now().date().isoformat() if field.required else "")
        elif field.kind in {"int", "integer32", "registration"} and not field.required and value == 0 and field.name != "B01_Optante":
            value = ""
        elif field.kind == "time":
            value = brtime(value) if value else now().strftime("%H:%M")
        elif field.kind in {"money", "balance"} and value != "":
            value = f"{amount(value):.2f}".replace(".", ",")
        result[field.name] = value
    return result


PAGE_SIZES = (5, 10, 15, 20, 25, 50)


def pagination(count):
    page = max(1, min(request.args.get("pagina", 1, type=int), 100000))
    size = request.args.get("quantidade", 20, type=int)
    if size not in PAGE_SIZES:
        size = 20
    page = min(page, max(1, (count + size - 1) // size))
    return page, size


def account_balances():
    rows = all_rows("""SELECT c.id, c.CON_SALDO + COALESCE(SUM(m.valor), 0) AS total
                       FROM CONTA c LEFT JOIN (
                           SELECT MCA_CODG_CONTA AS conta,
                                  CASE WHEN MCA_TIPO_MOVTO = 'E' THEN MCA_VALOR ELSE -MCA_VALOR END AS valor
                           FROM MCAIXA WHERE MCA_EMPRESA = ? AND MCA_SITUACAO = 'Ativo'
                           UNION ALL SELECT MCA_CODG_CONTA_DEST, MCA_VALOR FROM MCAIXA
                           WHERE MCA_EMPRESA = ? AND MCA_SITUACAO = 'Ativo' AND MCA_TIPO_MOVTO = 'T'
                       ) m ON m.conta = c.id
                       WHERE c.CON_EMPRESA = ? GROUP BY c.id, c.CON_SALDO""", (g.tenant,) * 3)
    return {row[0]: row[1] for row in rows}


@app.get("/cadastros/<slug>")
@login_required
def registry_list(slug):
    spec = get_registry(slug)
    search = request.args.get("q", "").strip()[:120]
    where = [] if slug == "empresas" else [f"{spec.tenant} = ?"]
    args = [] if slug == "empresas" else [g.tenant]
    if search:
        columns = [field.name for field in spec.fields
                   if field.name in spec.columns and field.kind in {"text", "date", "textarea"}]
        if spec.title not in columns:
            columns.append(spec.title)
        if slug == "parametros":
            columns.remove("A01_Conteudo")
        where.append("(" + " OR ".join(f"strpos(busca({col}), busca(?)) > 0" for col in columns) + ")")
        args.extend([search] * len(columns))
    conditions = " WHERE " + " AND ".join(where) if where else ""
    count = one(f"SELECT COUNT(*) FROM {spec.table}{conditions}", args)[0]
    page, size = pagination(count)
    order_by = "id DESC" if slug in {"caixa", "suspensoes"} else f"busca({spec.title}), id"
    rows = all_rows(f"SELECT * FROM {spec.table}{conditions} ORDER BY {order_by} LIMIT ? OFFSET ?",
                    (*args, size, (page-1)*size))
    if slug == "parametros":
        categories = lookup_options(reference("A01_Conteudo", "Categoria", "categorias"))
        rows = [dict(row) for row in rows]
        for row in rows:
            if row["A01_Identificacao"] == "P006_CAT_PADRAO":
                row["A01_Conteudo"] = categories.get(int(row["A01_Conteudo"] or 0), "Sem categoria")
    balances = account_balances() if slug == "contas" else {}
    return render_template("registry.html", spec=spec, slug=slug, active=slug, rows=rows,
                           suspension_targets=SUSPENSION_TARGETS,
                           search=search, page=page, count=count, size=size, sizes=PAGE_SIZES, balances=balances,
                           fields={f.name: f for f in spec.fields}, options=fields_options(spec.fields))


@app.route("/cadastros/<slug>/novo", methods=["GET", "POST"])
@app.route("/cadastros/<slug>/registro/<int:key>/editar", methods=["GET", "POST"])
@login_required
def registry_edit(slug, key=None):
    spec = get_registry(slug)
    if slug != "empresas" and g.tenant is None:
        abort(403)
    fields = spec.fields + spec.additional_fields
    options = fields_options(fields)
    row = registry_record(slug, spec, key) if key is not None else None
    parameter_types = {}
    if slug == "parametros":
        existing = {r[0] for r in all_rows("SELECT A01_Identificacao FROM csa01000 WHERE A01_Filial = ?", (g.tenant,))}
        parameter_types = {k: label for k, (_, label) in PARAMETERS.items() if k not in existing}
        options["categorias"] = lookup_options(reference("A01_Conteudo", "Categoria", "categorias"))
    error = None
    if request.method == "POST":
        try:
            with db():
                db().execute("BEGIN IMMEDIATE")
                if key is not None:
                    row = registry_record(slug, spec, key)
                values = parse_fields(spec.fields, options)
                for field in spec.additional_fields:
                    if field.name in request.form:
                        values[field.name] = read_field(field, options.get(field.name))
                if slug == "parametros":
                    name = row["A01_Identificacao"] if row else request.form.get("finalidade") or None
                    if not row and name and name not in parameter_types:
                        raise ValidationError("Esta configuração já existe ou é inválida.")
                    if name == "P006_CAT_PADRAO":
                        selected = request.form.get("categoria", type=int)
                        if selected and selected not in options["categorias"]:
                            raise ValidationError("Selecione uma categoria da empresa.")
                        values["A01_Conteudo"] = str(selected or 0)
                    validate_parameter(name, values["A01_Conteudo"])
                    values["A01_Identificacao"] = name
                if slug == "autorizacoes":
                    values["AUT_Numero"] = values["AUT_Numero"].upper() or None
                if slug == "caixa":
                    linked = row and one("SELECT 1 FROM caixa_passagem WHERE empresa = ? AND caixa = ?", (g.tenant, row["id"]))
                    if linked:
                        raise ValidationError("Este lançamento foi gerado por movimento de passagens.")
                    if row and (row["estorno_de"] or one("SELECT id FROM MCAIXA WHERE estorno_de = ?", (key,))):
                        raise ValidationError("Lançamentos vinculados a estorno não podem ser alterados.")
                    destination = values["MCA_CODG_CONTA_DEST"]
                    transfer = values["MCA_TIPO_MOVTO"] == "T"
                    if transfer and (not destination or destination == values["MCA_CODG_CONTA"]):
                        raise ValidationError("Selecione uma conta de destino diferente da conta de origem.")
                    if amount(values["MCA_VALOR"]) <= 0:
                        raise ValidationError("O valor do lançamento deve ser maior que zero.")
                    values["MCA_TRANSFERENCIA"] = "S" if transfer else "N"
                    values["MCA_CODG_CONTA_DEST"] = destination if transfer else None
                if slug == "suspensoes":
                    target = SUSPENSION_TARGETS[values["SUS_TipoPessoa"]-1]
                    if not values[target]:
                        raise ValidationError("Selecione o vínculo correspondente ao tipo de suspensão.")
                    for field in SUSPENSION_TARGETS:
                        if field != target:
                            values[field] = None
                    try:
                        start = date.fromisoformat(values["SUS_Data"])
                        values["SUS_DataFimSupensao"] = (start + timedelta(days=values["SUS_QtdeDias"]-1)).isoformat()
                    except OverflowError:
                        raise ValidationError("A duração ultrapassa a data máxima permitida.") from None
                    for field, name in (("SUS_CodgMotorista", "SUS_NomeMotorista"), ("SUS_CodgCobrador", "SUS_NomeCobrador")):
                        values[name] = options[field].get(values[field], "")
                prefix = spec.tenant.split("_")[0]
                if slug in {"rotas", "motoristas", "cobradores", "proprietarios", "autorizacoes", "caixa", "suspensoes"}:
                    values.update(audit(prefix, g.user["login"], new=row is None))
                if row:
                    where = {spec.tenant: row[spec.tenant], "id": row["id"]}
                    update(spec.table, values, **where)
                else:
                    if slug != "empresas":
                        values[spec.tenant] = g.tenant
                    insert(spec.table, values)
            flash("Registro salvo com sucesso.", "sucesso")
            return redirect(url_for("registry_list", slug=slug))
        except ValidationError as exc:
            error = str(exc)
        except IntegrityError as exc:
            error = "Já existe um registro com esses dados." if isinstance(exc, UniqueViolation) else "Verifique os dados e vínculos do cadastro."
    values = field_values(fields, row)
    if slug == "caixa" and not row and request.method == "GET" and request.args.get("tipo") == "T":
        values["MCA_TIPO_MOVTO"] = "T"
    return render_template("registry_form.html", spec=spec, slug=slug, active=slug, row=row,
                           account_totals={key: brl(value) for key, value in account_balances().items()} if slug == "caixa" else {},
                           parameter_types=parameter_types, values=values, options=options, error=error)


@app.post("/caixa/<int:key>/estornar")
@tenant_required
def reverse_cash(key):
    with db():
        db().execute("BEGIN IMMEDIATE")
        row = registry_record("caixa", REGISTRIES["caixa"], key)
        inverse = {"E": "S", "S": "E"}.get(row["MCA_TIPO_MOVTO"])
        if not inverse or row["MCA_SITUACAO"] != "Ativo" or row["estorno_de"]:
            flash("Selecione uma entrada ou saída ativa para estornar.", "erro")
        elif one("SELECT id FROM MCAIXA WHERE estorno_de = ?", (key,)):
            flash("Este movimento já foi estornado.", "erro")
        else:
            insert("MCAIXA", dict(MCA_EMPRESA=g.tenant, MCA_DATA_MOVTO=now().date().isoformat(),
                   MCA_CODG_CONTA=row["MCA_CODG_CONTA"], MCA_TIPO_MOVTO=inverse, MCA_VALOR=row["MCA_VALOR"],
                   MCA_DESCRICAO=f"Estorno #{key} · {row['MCA_DESCRICAO']}"[:120], MCA_SITUACAO="Ativo",
                   MCA_CATEGORIA=row["MCA_CATEGORIA"], MCA_TRANSFERENCIA="N", estorno_de=key,
                   **audit("MCA", g.user["login"], new=True)))
            flash("Estorno registrado.", "sucesso")
    return redirect(url_for("registry_list", slug="caixa"))


@app.get("/caixa/<int:key>/consulta")
@tenant_required
def cash_detail(key):
    row = registry_record("caixa", REGISTRIES["caixa"], key)
    spec = REGISTRIES["caixa"]
    return render_template("cash_detail.html", row=row, spec=spec, options=fields_options(spec.fields),
                           receipt=request.args.get("comprovante") == "1", active="caixa")


@app.post("/cadastros/<slug>/registro/<int:key>/excluir")
@login_required
def registry_delete(slug, key):
    if slug == "caixa":
        abort(403)
    spec = get_registry(slug)
    require_delete_confirmation()
    row = registry_record(slug, spec, key)
    where = {spec.tenant: row[spec.tenant], "id": row["id"]}
    conditions = " AND ".join(f"{field} = ?" for field in where)
    try:
        with db():
            db().execute(f"DELETE FROM {spec.table} WHERE {conditions}", tuple(where.values()))
        flash("Registro excluído.", "sucesso")
    except IntegrityError:
        flash("O registro possui vínculos. Remova os vínculos antes de excluir.", "erro")
    return redirect(url_for("registry_list", slug=slug))


def require_delete_confirmation():
    if request.form.get("_confirmado") != "sim":
        abort(400, "Confirme a exclusão do registro para continuar.")


def parameter(code, fallback):
    row = one("SELECT A01_Conteudo FROM csa01000 WHERE A01_Filial = ? AND A01_Identificacao = ?", (g.tenant, code))
    return row[0].strip() if row else fallback


def validate_parameter(code, value):
    integer = {"P001_NOPASSAGEM", "P003_QTDEMINVIAGEM", "P006_CAT_PADRAO"}
    money = {"P002_VLRTXCARTAO", "P004_VLRTXASSOCIACAO", "P010_VALPASSPROM",
             "P013_VLRTXPARCEIRO", "P014_DESCVLRTXASSOC"}
    flags = {"P005_IMPPASSAGEM", "P008_DECRETOELEICAO", "P011_IMPVOLTAPROM",
             "P012_ALT_TAXA_ASSOC", "P015_ALT_TAXA_ADIC"}
    try:
        if code in integer and not (str(value).isdigit() and 0 <= int(value) <= 9999999999):
            raise ValueError()
        if code in money:
            number = Decimal(str(value).replace(",", "."))
            if not number.is_finite() or not (0 <= number <= 999999999):
                raise ValueError()
        if code in flags and value.upper() not in {"S", "N"}:
            raise ValueError()
    except (ValueError, InvalidOperation):
        raise ValidationError(f"Conteúdo inválido para o parâmetro {code}.") from None


def parameter_money(code, fallback="0"):
    return amount(parameter(code, fallback).replace(",", "."))
MOVEMENT_FIELDS = (
    Field("HPA_Data", "Data da viagem", "date"),
    Field("HPA_HoraSaida", "Hora de saída", "time"),
    reference("HPA_CodgAutorizacao", "Autorização / veículo", "autorizacoes"),
    reference("HPA_CodgMotorista", "Motorista", "motoristas", False),
    reference("HPA_CodgCobrador", "Cobrador", "cobradores", False),
    Field("HPA_QtdeVagasReser", "Vagas reservadas", "int", default=0),
    Field("HPA_TaxaAssociacao", "Taxa da associação", "money", default=0),
    Field("HPA_TaxaAdicional", "Taxa adicional", "money", default=0),
    Field("HPA_Observacao", "Observação", "textarea", False),
)


def journey(control):
    row = one("""SELECT h.*, COALESCE(a.AUT_Numero, a.AUT_PlacaCarro) AS autorizacao, a.AUT_PlacaCarro, p.PRO_Nome, c.caixa
                 FROM HPASSAGEM h
                 JOIN AUTORIZACAO a ON a.AUT_Empresa = h.HPA_Empresa AND a.id = h.HPA_CodgAutorizacao
                 JOIN PROPRIETARIO p ON p.PRO_Empresa = a.AUT_Empresa AND p.id = a.AUT_CodgProprietario
                 LEFT JOIN caixa_passagem c ON c.empresa = h.HPA_Empresa AND c.movimento = h.HPA_Controle
                 WHERE h.HPA_Empresa = ? AND h.HPA_Controle = ?""", (g.tenant, control))
    if not row:
        abort(404)
    return row


def search_journeys():
    filters = {key: request.args.get(key, "").strip()[:80] for key in
               ("q", "situacao", "data_de", "data_ate", "controle_de", "controle_ate",
                "hora_de", "hora_ate", "autorizacao", "usuario")}
    where = ["HPA_Empresa = ?"]
    args = [g.tenant]
    if filters["q"]:
        where.append("""(strpos(lpad(HPA_Controle::text, 10, '0'), ?) > 0
                          OR strpos(busca(COALESCE(AUT_Numero, AUT_PlacaCarro)), busca(?)) > 0
                          OR strpos(busca(HPA_NomeMotorista), busca(?)) > 0)""")
        args.extend([filters["q"]] * 3)
    if filters["situacao"] in MOVEMENT_STATES:
        where.append("HPA_Situacao = ?")
        args.append(filters["situacao"])
    for column, key in (("COALESCE(AUT_Numero, AUT_PlacaCarro)", "autorizacao"), ("HPA_UsuarioInc", "usuario")):
        if filters[key]:
            where.append(f"strpos(busca({column}), busca(?)) > 0")
            args.append(filters[key])
    for column, label, parse in (("HPA_Data", "data", lambda value: date.fromisoformat(value).isoformat()),
                                  ("HPA_Controle", "controle", int),
                                  ("HPA_HoraSaida", "hora", lambda value: time.fromisoformat(value).strftime("%H%M00"))):
        for suffix, operator in (("de", ">="), ("ate", "<=")):
            value = filters[f"{label}_{suffix}"]
            if value:
                try:
                    parsed = parse(value)
                    if isinstance(parsed, int) and not 0 <= parsed <= 9999999999:
                        raise ValueError()
                    args.append(parsed)
                    where.append(f"{column} {operator} ?")
                except (ValueError, OverflowError):
                    flash("Um dos filtros de intervalo é inválido.", "erro")
    return " AND ".join(where), args, filters


JOURNEY_LIST = """SELECT h.*, COALESCE(a.AUT_Numero, a.AUT_PlacaCarro) AS autorizacao
                  FROM HPASSAGEM h JOIN AUTORIZACAO a
                  ON a.AUT_Empresa = h.HPA_Empresa AND a.id = h.HPA_CodgAutorizacao"""


def recent_journeys(limit=5):
    return all_rows(JOURNEY_LIST + """ WHERE HPA_Empresa = ?
                       ORDER BY HPA_Data DESC, HPA_HoraSaida DESC, HPA_Controle DESC LIMIT ?""", (g.tenant, limit))


@app.get("/")
@login_required
def dashboard():
    day = now().date()
    metrics = one("""SELECT COUNT(*) AS movements,
                        COALESCE(SUM(HPA_QtdePassVendidas),0) AS tickets,
                        COALESCE(ROUND(SUM(HPA_ValorMovimento),2),0) AS revenue
                     FROM HPASSAGEM WHERE HPA_Empresa = ? AND HPA_Data = ? AND HPA_Situacao <> 'Cancelado'""",
                  (g.tenant, day.isoformat()))
    released = one("SELECT COUNT(*) FROM HPASSAGEM WHERE HPA_Empresa = ? AND HPA_Situacao = 'Liberado'", (g.tenant,))[0]
    interval = [(day-timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]
    summary = {row[0]: row[1] for row in all_rows("""SELECT HPA_Data, SUM(HPA_QtdePassVendidas)
                    FROM HPASSAGEM WHERE HPA_Empresa = ? AND HPA_Data >= ? AND HPA_Data <= ?
                    AND HPA_Situacao <> 'Cancelado' GROUP BY HPA_Data""", (g.tenant, interval[0], interval[-1]))}
    maximum = max(1, max(summary.values(), default=0))
    chart = [(value, summary.get(value, 0), round(100 * summary.get(value, 0) / maximum)) for value in interval]
    return render_template("dashboard.html", active="dashboard", rows=recent_journeys(), metrics=metrics,
                           released=released, chart=chart)


@app.get("/movimentos")
@tenant_required
def movements():
    predicate, args, filters = search_journeys()
    count = one(f"SELECT COUNT(*) FROM ({JOURNEY_LIST} WHERE {predicate})", args)[0]
    page, size = pagination(count)
    list_sql = JOURNEY_LIST.replace('SELECT h.*', 'SELECT cp.caixa, h.*')
    rows = all_rows(f"""{list_sql}
                       LEFT JOIN caixa_passagem cp ON cp.empresa=h.HPA_Empresa AND cp.movimento=h.HPA_Controle
                       WHERE {predicate}
                       ORDER BY HPA_Data DESC, HPA_HoraSaida DESC, HPA_Controle DESC LIMIT ? OFFSET ?""",
                    (*args, size, (page-1)*size))
    stats = {row[0]: row[1] for row in all_rows("SELECT HPA_Situacao, COUNT(*) FROM HPASSAGEM WHERE HPA_Empresa = ? GROUP BY HPA_Situacao", (g.tenant,))}
    return render_template("movements.html", active="movimentos", rows=rows, states=MOVEMENT_STATES,
                           page=page, count=count, filters=filters, stats=stats, size=size, sizes=PAGE_SIZES, receivable=receivable)


def active_authorizations():
    return all_rows("SELECT * FROM AUTORIZACAO WHERE AUT_Empresa = ? ORDER BY AUT_PlacaCarro", (g.tenant,))


def verify_crew(values):
    for slug, field in (("autorizacoes", "HPA_CodgAutorizacao"), ("motoristas", "HPA_CodgMotorista"),
                        ("cobradores", "HPA_CodgCobrador")):
        if values[field] is None:
            continue
        spec = REGISTRIES[slug]
        status_column = next(f.name for f in spec.fields if f.label == "Situação")
        row = one(f"SELECT {status_column} FROM {spec.table} WHERE {spec.tenant} = ? AND id = ?",
                  (g.tenant, values[field]))
        if not row or row[0] != "Ativo":
            raise ValidationError(f"O cadastro de {spec.singular.lower()} precisa estar ativo.")
    suspended = one("""SELECT 1 FROM SUSPENSAO WHERE SUS_Empresa = ? AND SUS_Situacao = 'Ativo'
                        AND SUS_Data <= ? AND SUS_DataFimSupensao >= ?
                        AND (SUS_CodgAutorizacao = ? OR SUS_CodgMotorista = ? OR SUS_CodgCobrador = ?
                             OR SUS_CodgProprietario = (SELECT AUT_CodgProprietario FROM AUTORIZACAO
                                WHERE AUT_Empresa = ? AND id = ?))""",
                    (g.tenant, values["HPA_Data"], values["HPA_Data"], values["HPA_CodgAutorizacao"],
                     values["HPA_CodgMotorista"], values["HPA_CodgCobrador"], g.tenant, values["HPA_CodgAutorizacao"]))
    if suspended:
        raise ValidationError("Há uma suspensão vigente para a equipe ou a autorização nesta data.")


@app.route("/movimentos/novo", methods=["GET", "POST"])
@app.route("/movimentos/<int:control>/editar", methods=["GET", "POST"])
@tenant_required
def movement_edit(control=None):
    row = journey(control) if control is not None else None
    if row and row["HPA_Situacao"] not in {"Aberto", "Liberado"}:
        abort(403)
    fields = MOVEMENT_FIELDS
    options = fields_options(fields)
    authorizations = {r["id"]: r for r in active_authorizations()}
    error = None
    if request.method == "POST":
        try:
            with db():
                db().execute("BEGIN IMMEDIATE")
                row = journey(control) if control is not None else None
                if row and row["HPA_Situacao"] not in {"Aberto", "Liberado"}:
                    raise ValidationError("O movimento não pode ser alterado nesta situação.")
                values = parse_fields(fields, options)
                authorization = one("SELECT * FROM AUTORIZACAO WHERE AUT_Empresa = ? AND id = ?",
                                    (g.tenant, values["HPA_CodgAutorizacao"]))
                if not authorization:
                    raise ValidationError("Selecione uma autorização válida.")
                values["HPA_CodgMotorista"] = values["HPA_CodgMotorista"] or authorization["AUT_CodgMotorista"]
                verify_crew(values)
                seats = row["HPA_QtdeVagas"] if row and row["HPA_CodgAutorizacao"] == authorization["id"] else authorization["AUT_QtdeVagas"]
                sold = row["HPA_QtdePassVendidas"] if row else 0
                if sold and any(values[name] != row[name] for name in ("HPA_Data", "HPA_HoraSaida", "HPA_CodgAutorizacao")):
                    raise ValidationError("Data, horário e autorização ficam bloqueados após a emissão de passagens ativas.")
                if values["HPA_QtdeVagasReser"] + sold > seats:
                    raise ValidationError("As vagas do veículo não comportam as reservas e as passagens emitidas.")
                values["HPA_QtdeVagas"] = seats
                values["HPA_QtdeVagasDisp"] = seats-values["HPA_QtdeVagasReser"]
                values["HPA_NomeMotorista"] = options["HPA_CodgMotorista"][values["HPA_CodgMotorista"]]
                values["HPA_NomeCobrador"] = options["HPA_CodgCobrador"].get(values["HPA_CodgCobrador"], "")
                values.update(audit("HPA", g.user["login"], new=row is None))
                if row:
                    update("HPASSAGEM", values, HPA_Empresa=g.tenant, HPA_Controle=control)
                else:
                    control = next_number(g.tenant, "viagem", "HPASSAGEM", "HPA_Empresa", "HPA_Controle")
                    values.update(HPA_Empresa=g.tenant, HPA_Controle=control,
                                  HPA_HoraInicio=now().strftime("%H%M%S"), HPA_Situacao="Aberto")
                    insert("HPASSAGEM", values)
            flash("Movimento salvo com sucesso.", "sucesso")
            return redirect(url_for("movements"))
        except (ValidationError, IntegrityError) as exc:
            error = str(exc) if isinstance(exc, ValidationError) else "Verifique os vínculos do movimento."
    values = field_values(fields, row)
    if not row and request.method == "GET":
        values["HPA_TaxaAssociacao"] = str(parameter_money("P004_VLRTXASSOCIACAO", "20")).replace(".", ",")
        values["HPA_TaxaAdicional"] = str(parameter_money("P014_DESCVLRTXASSOC", "10")).replace(".", ",")
    return render_template("movement_form.html", row=row, fields=fields, values=values, options=options,
                           authorizations=authorizations, error=error, active="movimentos")


def recalculate(control):
    totals = one("""SELECT COUNT(*) AS quantity, COALESCE(ROUND(SUM(DPA_ValorPagar),2),0) AS total
                    FROM DPASSAGEM WHERE DPA_Empresa = ? AND DPA_Controle = ? AND DPA_Situacao = 'Emitida'""",
                 (g.tenant, control))
    update("HPASSAGEM", {"HPA_QtdePassVendidas": totals["quantity"], "HPA_ValorMovimento": totals["total"]},
           HPA_Empresa=g.tenant, HPA_Controle=control)


def receivable(row):
    return amount(row["HPA_ValorMovimento"]) - amount(row["HPA_TaxaAssociacao"]) - amount(row["HPA_TaxaAdicional"])


@app.get("/movimentos/<int:control>")
@tenant_required
def movement_view(control):
    return redirect(url_for("ticket_list", control=control))


@app.post("/movimentos/<int:control>/acao/<action>")
@tenant_required
def movement_action(control, action):
    if action not in {"liberar", "fechar", "cancelar", "excluir", "reservar", "desreservar"}:
        abort(404)
    if action == "excluir":
        require_delete_confirmation()
    back = url_for("movements")
    try:
        with db():
            db().execute("BEGIN IMMEDIATE")
            row = journey(control)
            state = row["HPA_Situacao"]
            values = audit("HPA", g.user["login"])
            if action == "liberar" and state == "Aberto":
                released = one("""SELECT HPA_Controle, HPA_Data FROM HPASSAGEM
                                  WHERE HPA_Empresa = ? AND HPA_Situacao = 'Liberado'
                                  ORDER BY HPA_Controle LIMIT 1""", (g.tenant,))
                if released:
                    flash(f"Já existe um Movimento Liberado!\nO Controle: {released[0]} do dia {brdate(released[1])}",
                          "conflito_liberacao")
                    if request.form.get("origem") == "lista":
                        back = url_for("movements", **request.args.to_dict())
                    return redirect(back)
                verify_crew(row)
                values["HPA_Situacao"] = "Liberado"
            elif action == "fechar" and state == "Liberado":
                values["HPA_Situacao"] = "Fechado"
            elif action == "cancelar" and state == "Fechado":
                if row["caixa"]:
                    raise ValidationError("O movimento já possui lançamento no caixa e não pode ser cancelado.")
                update("DPASSAGEM", {"DPA_Situacao": "Cancelada", **audit("DPA", g.user["login"])},
                       DPA_Empresa=g.tenant, DPA_Controle=control, DPA_Situacao="Emitida")
                values.update(HPA_Situacao="Cancelado", HPA_QtdeVagasReser=0, HPA_QtdeVagasDisp=row["HPA_QtdeVagas"],
                              HPA_TaxaAssociacao=0, HPA_TaxaAdicional=0)
                recalculate(control)
            elif action == "excluir" and state == "Aberto":
                db().execute("DELETE FROM HPASSAGEM WHERE HPA_Empresa = ? AND HPA_Controle = ?", (g.tenant, control))
                back = url_for("movements")
            elif action in {"reservar", "desreservar"} and state == "Liberado":
                reserved = row["HPA_QtdeVagasReser"] + (1 if action == "reservar" else -1)
                if not 0 <= reserved <= row["HPA_QtdeVagas"] - row["HPA_QtdePassVendidas"]:
                    raise ValidationError("A quantidade de reservas está fora do limite de vagas.")
                values["HPA_QtdeVagasReser"] = reserved
                values["HPA_QtdeVagasDisp"] = row["HPA_QtdeVagas"]-reserved
            else:
                raise ValidationError("A ação não está disponível na situação atual do movimento.")
            if action != "excluir":
                update("HPASSAGEM", values, HPA_Empresa=g.tenant, HPA_Controle=control)
        messages = {"liberar": "Movimento liberado para venda.", "fechar": "Movimento fechado.",
                    "cancelar": "Movimento cancelado.", "excluir": "Registro excluído.",
                    "reservar": "Vaga reservada.", "desreservar": "Reserva removida.",
                    "caixa": "Lançamento gerado no caixa."}
        flash(messages[action], "sucesso")
    except (ValidationError, IntegrityError) as exc:
        flash(str(exc) if isinstance(exc, ValidationError) else "O movimento possui registros vinculados.", "erro")
    if action in {"reservar", "desreservar"} and request.form.get("origem") == "passagens":
        back = url_for("ticket_list", control=control, rota=request.form.get("rota", type=int))
    return redirect(back)


def generate_daily_cash(start, end, account_id):
    account = one("SELECT CON_DESCRICAO FROM CONTA WHERE CON_EMPRESA = ? AND id = ? AND CON_SITUACAO = 'Ativo'",
                  (g.tenant, account_id))
    if not account:
        raise ValidationError("Selecione uma conta ativa da empresa.")
    days = all_rows("""SELECT h.HPA_Data, SUM(h.HPA_TaxaAssociacao + h.HPA_TaxaAdicional), array_agg(h.HPA_Controle)
                       FROM HPASSAGEM h WHERE h.HPA_Empresa = ? AND h.HPA_Situacao = 'Fechado'
                       AND lower(h.HPA_UsuarioInc) = lower(?) AND h.HPA_Data BETWEEN ? AND ?
                       AND NOT EXISTS (SELECT 1 FROM caixa_passagem c WHERE c.empresa = h.HPA_Empresa
                                       AND c.movimento = h.HPA_Controle)
                       GROUP BY h.HPA_Data ORDER BY h.HPA_Data""", (g.tenant, g.user["login"], start, end))
    if not days:
        return 0
    category = parameter("P006_CAT_PADRAO", "0")
    if not one("SELECT 1 FROM CATEGORIA WHERE CAT_EMPRESA = ? AND id = ? AND CAT_SITUACAO = 'Ativo'",
               (g.tenant, int(category) if str(category).isdigit() else 0)):
        raise ValidationError("Configure uma categoria padrão ativa nos parâmetros da empresa.")
    for day in days:
        cash_id = insert("MCAIXA", dict(MCA_EMPRESA=g.tenant, MCA_DATA_MOVTO=day[0],
                         MCA_CODG_CONTA=account_id, MCA_TIPO_MOVTO="E", MCA_VALOR=amount(day[1]),
                         MCA_DESCRICAO=f"Movto Gerado: {brdate(day[0])} - Conta: {account[0]}",
                         MCA_SITUACAO="Ativo", MCA_CATEGORIA=int(category), MCA_TRANSFERENCIA="N",
                         **audit("MCA", g.user["login"], new=True)))
        for control in day[2]:
            insert("caixa_passagem", dict(empresa=g.tenant, movimento=control, caixa=cash_id))
    return len(days)


@app.route("/caixa/gerar", defaults={"control": None}, methods=["GET", "POST"])
@app.route("/movimentos/<int:control>/caixa", methods=["GET", "POST"])
@tenant_required
def cash_form(control):
    movement = journey(control) if control is not None else None
    if movement and movement["HPA_Situacao"] != "Fechado":
        abort(403)
    if request.method == "POST":
        try:
            try:
                start = date.fromisoformat(request.form.get("inicio", ""))
                end = date.fromisoformat(request.form.get("fim", ""))
            except ValueError:
                raise ValidationError("Informe datas válidas.")
            if end < start:
                raise ValidationError("A data final deve ser igual ou posterior à inicial.")
            with db():
                db().execute("BEGIN IMMEDIATE")
                if control is not None and journey(control)["HPA_Situacao"] != "Fechado":
                    abort(403)
                count = generate_daily_cash(start.isoformat(), end.isoformat(), request.form.get("conta", type=int))
            if count:
                flash(f"Lançamentos gerados: {count}.", "sucesso")
                return redirect(url_for("registry_list", slug="caixa"))
            flash(f"Nenhum lançamento gerado. Não há movimentos fechados pendentes de {g.user['login']} "
                  f"entre {brdate(start)} e {brdate(end)}.", "erro")
        except ValidationError as exc:
            flash(str(exc), "erro")
    accounts = all_rows("SELECT * FROM CONTA WHERE CON_EMPRESA = ? AND CON_SITUACAO = 'Ativo' ORDER BY CON_DESCRICAO",
                        (g.tenant,))
    return render_template("cash_form.html", accounts=accounts, back=url_for("movements") if movement else url_for("registry_list", slug="caixa"), movement_date=movement["HPA_Data"] if movement else now().date().isoformat(), active="movimentos")


def ticket_rows(control):
    return all_rows("""SELECT d.*, r.ROT_Descricao FROM DPASSAGEM d JOIN ROTA r
                       ON r.ROT_Empresa = d.DPA_Empresa AND r.id = d.DPA_CodgRota
                       WHERE d.DPA_Empresa = ? AND d.DPA_Controle = ? ORDER BY d.DPA_Sequencia DESC""",
                    (g.tenant, control))


def ticket_row(control, sequence):
    row = one("""SELECT d.*, r.ROT_Descricao FROM DPASSAGEM d JOIN ROTA r
                 ON r.ROT_Empresa = d.DPA_Empresa AND r.id = d.DPA_CodgRota
                 WHERE d.DPA_Empresa = ? AND d.DPA_Controle = ? AND d.DPA_Sequencia = ?""",
              (g.tenant, control, sequence))
    if not row:
        abort(404)
    return row


def sale_routes():
    return all_rows("""SELECT id, ROT_Descricao, ROT_Valor, ROT_Promocao FROM ROTA
                       WHERE ROT_Empresa = ? AND ROT_Situacao = 'Ativo' ORDER BY id""", (g.tenant,))


def selected_route(routes):
    requested = request.args.get("rota", type=int)
    if any(route["id"] == requested for route in routes):
        return requested
    return routes[0]["id"] if routes else None


@app.get("/movimentos/<int:control>/passagens")
@tenant_required
def ticket_list(control):
    row = journey(control)
    tickets = ticket_rows(control)
    if request.args.get("consulta") == "1":
        issued = [ticket for ticket in tickets if ticket["DPA_Situacao"] == "Emitida"]
        return render_template("ticket_consult.html", active="movimentos", row=row, tickets=issued, consultation=True)
    routes = sale_routes() if row["HPA_Situacao"] == "Liberado" else []
    total_payable = sum(amount(ticket["DPA_ValorPagar"]) for ticket in tickets if ticket["DPA_Situacao"] == "Emitida")
    return render_template("tickets.html", active="movimentos", row=row, tickets=tickets, routes=routes,
                           total_payable=total_payable,
                           selected=selected_route(routes), issuance=secrets.token_urlsafe(24),
                           receipt=request.args.get("comprovante", type=int),
                           remaining=row["HPA_QtdeVagasDisp"]-row["HPA_QtdePassVendidas"],
                           card_fee=parameter_money("P002_VLRTXCARTAO", "0.50"),
                           partner_fee=parameter_money("P013_VLRTXPARCEIRO", "3"))


def price_ticket(route, payment):
    gross = amount(route["ROT_Valor"])
    fees = {2: parameter_money("P002_VLRTXCARTAO", "0.50"), 4: parameter_money("P013_VLRTXPARCEIRO", "3")}
    if payment == 3:
        gross = Decimal("0")
    fee = min(gross, fees.get(payment, Decimal("0")))
    return gross, fee


@app.route("/movimentos/<int:control>/passagens/nova", methods=["GET", "POST"])
@app.route("/movimentos/<int:control>/passagens/<int:sequence>/editar", methods=["GET", "POST"])
@tenant_required
def ticket_edit(control, sequence=None):
    row = journey(control)
    ticket = ticket_row(control, sequence) if sequence is not None else None
    if ticket is None and request.method == "GET":
        return redirect(url_for("ticket_list", control=control, rota=request.args.get("rota", type=int)))
    if row["HPA_Situacao"] != "Liberado" or (ticket and ticket["DPA_Situacao"] != "Emitida"):
        abort(403)
    payment_field = Field("DPA_FormaPagto", "Forma de pagamento", "choice", options=PAYMENTS, default=1)
    fields = (reference("DPA_CodgRota", "Rota / destino", "rotas"), payment_field,)
    routes = sale_routes()
    options = fields_options((payment_field,))
    options["DPA_CodgRota"] = {route["id"]: route["ROT_Descricao"] for route in routes}
    error = None
    if request.method == "POST":
        try:
            with db():
                db().execute("BEGIN IMMEDIATE")
                row = journey(control)
                ticket = ticket_row(control, sequence) if sequence is not None else None
                if ticket is None:
                    issuance = request.form.get("emissao", "")
                    if not re.fullmatch(r"[\w-]{32}", issuance):
                        raise ValidationError("Reabra a tela de venda para emitir a passagem.")
                    previous = one("""SELECT d.DPA_Sequencia FROM comprovantes c JOIN DPASSAGEM d ON d.id=c.passagem
                                      WHERE c.empresa=? AND c.emissao=? AND d.DPA_Controle=?""", (g.tenant, issuance, control))
                    if previous:
                        return redirect(url_for("ticket_list", control=control, comprovante=previous[0]))
                if row["HPA_Situacao"] != "Liberado" or (ticket and ticket["DPA_Situacao"] != "Emitida"):
                    raise ValidationError("A passagem não pode ser alterada na situação atual.")
                if ticket is None and row["HPA_QtdePassVendidas"] >= row["HPA_QtdeVagasDisp"]:
                    raise ValidationError("Não há vagas disponíveis para emissão.")
                values = parse_fields(fields, options)
                route = one("SELECT * FROM ROTA WHERE ROT_Empresa = ? AND id = ? AND ROT_Situacao = 'Ativo'",
                            (g.tenant, values["DPA_CodgRota"]))
                if not route:
                    raise ValidationError("Selecione uma rota ativa da empresa.")
                payment = values["DPA_FormaPagto"]
                promo = route["ROT_Promocao"] == "S"
                if ticket and ticket["DPA_CodgRota"] != route["id"] and promo != (ticket["DPA_PromocaoIdaVolta"] in ("I", "V")):
                    raise ValidationError("Para mudar entre rota simples e ida e volta, emita uma nova passagem.")
                if ticket:
                    promo = ticket["DPA_Promocao"] == "S"
                if not ticket and promo and row["HPA_QtdeVagasDisp"] - row["HPA_QtdePassVendidas"] < 2:
                    raise ValidationError("São necessárias duas vagas para emitir ida e volta.")
                unchanged = (ticket and ticket["DPA_CodgRota"] == route["id"]
                             and ticket["DPA_FormaPagto"] == payment
                             and (ticket["DPA_Promocao"] == "S") == promo)
                gross, fee = ((amount(ticket["DPA_ValorPassagem"]), amount(ticket["DPA_TxCartao"]))
                              if unchanged else price_ticket(route, payment))
                values.update(DPA_TipoPassagem=2 if payment == 3 else 1, DPA_ValorPassagem=float(gross),
                              DPA_TxCartao=float(fee), DPA_ValorPagar=float(gross-fee),
                              DPA_Promocao="S" if promo else "N",
                              DPA_PromocaoIdaVolta=ticket["DPA_PromocaoIdaVolta"] if ticket else "N",
                              **audit("DPA", g.user["login"], new=ticket is None))
                if ticket:
                    update("DPASSAGEM", values, DPA_Empresa=g.tenant, DPA_Controle=control, DPA_Sequencia=sequence)
                else:
                    receipts = []
                    for leg in (("I", "V") if promo else ("N",)):
                        values["DPA_PromocaoIdaVolta"] = leg
                        # A sequência pertence à viagem e o número do bilhete pertence à empresa.
                        sequence = next_number(g.tenant, f"bilhete:{control}", "DPASSAGEM", "DPA_Empresa", "DPA_Sequencia",
                                               scope=("DPA_Controle", control))
                        number = next_number(g.tenant, "bilhete", "DPASSAGEM", "DPA_Empresa", "DPA_NoPassagem",
                                             int(parameter("P001_NOPASSAGEM", "0")))
                        values.update(DPA_Empresa=g.tenant, DPA_Controle=control, DPA_Sequencia=sequence,
                                      DPA_NoPassagem=number, DPA_Situacao="Emitida")
                        insert("DPASSAGEM", values)
                        issued = ticket_row(control, sequence)
                        decree = parameter("P009_MENS_DECRETO", "") if parameter("P008_DECRETOELEICAO", "N").upper() == "S" else ""
                        pdf = receipt_pdf(g.company, row, issued, brl, brdate, brtime, PAYMENTS[payment], decree)
                        insert("comprovantes", dict(passagem=issued["id"], empresa=g.tenant, emissao=issuance if leg != "V" else issuance + ":V", pdf=pdf))
                        if one("SELECT 1 FROM csa01000 WHERE A01_Filial = ? AND A01_Identificacao = 'P001_NOPASSAGEM'", (g.tenant,)):
                            update("csa01000", {"A01_Conteudo": str(number)}, A01_Filial=g.tenant, A01_Identificacao="P001_NOPASSAGEM")
                        receipts.append((number, issued["id"], sequence, pdf))
                recalculate(control)
            if ticket is None:
                download = None
                for number, ticket_id, sequence, pdf in receipts:
                    try:
                        sent = print_receipt(pdf, f"Passagem {number}")
                    except Exception:
                        app.logger.exception("Falha no envio do comprovante para a impressora.")
                        sent = False
                    if sent:
                        with db():
                            stamp = now()
                            db().execute("""UPDATE DPASSAGEM SET DPA_QtdeImpressoes=DPA_QtdeImpressoes+1,
                                         DPA_UsuarioImp=?, DPA_DataImp=?, DPA_HoraImp=? WHERE id=?""",
                                         (g.user["login"], stamp.date().isoformat(), stamp.strftime("%H%M%S"), ticket_id))
                    if not sent:
                        download = sequence
                flash("Passagens de ida e volta emitidas." if promo else f"Passagem {number} emitida.", "sucesso")
                return redirect(url_for("ticket_list", control=control, rota=values["DPA_CodgRota"],
                                        comprovante=download))
            flash("Passagem atualizada.", "sucesso")
            return redirect(url_for("ticket_list", control=control, rota=values["DPA_CodgRota"]))
        except (ValidationError, IntegrityError) as exc:
            error = str(exc) if isinstance(exc, ValidationError) else "Verifique os dados da passagem."
            if sequence is None or not ticket:
                flash(error, "erro")
                return redirect(url_for("ticket_list", control=control, rota=request.form.get("DPA_CodgRota", type=int)))
    values = field_values(fields, ticket)
    return render_template("ticket_form.html", active="movimentos", row=row, ticket=ticket,
                           values=values, routes=routes, error=error)


@app.post("/movimentos/<int:control>/passagens/<int:sequence>/<action>")
@tenant_required
def ticket_action(control, sequence, action):
    if action not in {"cancelar", "excluir", "imprimir"}:
        abort(404)
    if action == "excluir":
        require_delete_confirmation()
    try:
        with db():
            db().execute("BEGIN IMMEDIATE")
            movement = journey(control)
            ticket = ticket_row(control, sequence)
            if action == "imprimir":
                if ticket["DPA_Situacao"] != "Emitida":
                    raise ValidationError("Somente passagens emitidas podem ser impressas.")
                timestamp = now()
                update("DPASSAGEM", {"DPA_QtdeImpressoes": ticket["DPA_QtdeImpressoes"] + 1,
                                     "DPA_UsuarioImp": g.user["login"], "DPA_DataImp": timestamp.date().isoformat(),
                                     "DPA_HoraImp": timestamp.strftime("%H%M%S")},
                       DPA_Empresa=g.tenant, DPA_Controle=control, DPA_Sequencia=sequence)
            else:
                if movement["HPA_Situacao"] != "Liberado":
                    raise ValidationError("Alterações de passagens exigem um movimento liberado.")
                if action == "cancelar":
                    if ticket["DPA_Situacao"] != "Emitida":
                        raise ValidationError("A passagem já está cancelada.")
                    update("DPASSAGEM", {"DPA_Situacao": "Cancelada", **audit("DPA", g.user["login"])},
                           DPA_Empresa=g.tenant, DPA_Controle=control, DPA_Sequencia=sequence)
                else:
                    db().execute("DELETE FROM DPASSAGEM WHERE DPA_Empresa = ? AND DPA_Controle = ? AND DPA_Sequencia = ?",
                                 (g.tenant, control, sequence))
                recalculate(control)
        if action == "imprimir":
            return redirect(url_for("ticket_print", control=control, sequence=sequence, imprimir=1))
        flash("Passagem cancelada." if action == "cancelar" else "Registro excluído.", "sucesso")
    except ValidationError as exc:
        flash(str(exc), "erro")
    return redirect(url_for("ticket_list", control=control))


@app.get("/movimentos/<int:control>/passagens/<int:sequence>/pdf")
@tenant_required
def receipt_download(control, sequence):
    record = one("""SELECT c.pdf, d.DPA_NoPassagem FROM comprovantes c JOIN DPASSAGEM d ON d.id=c.passagem
                    WHERE c.empresa=? AND d.DPA_Empresa=? AND d.DPA_Controle=? AND d.DPA_Sequencia=?""",
                 (g.tenant, g.tenant, control, sequence))
    if not record:
        abort(404)
    return send_file(BytesIO(record["pdf"]), mimetype="application/pdf", as_attachment=True,
                     download_name=f"Passagem-{record['DPA_NoPassagem']}.pdf")


@app.get("/movimentos/<int:control>/passagens/<int:sequence>/imprimir")
@tenant_required
def ticket_print(control, sequence):
    row = journey(control)
    ticket = ticket_row(control, sequence)
    if ticket["DPA_Situacao"] != "Emitida":
        abort(403)
    cnpj = f'{g.company["B01_CGC"]:014d}'
    formatted = f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}" if int(cnpj) else ""
    decree = parameter("P009_MENS_DECRETO", "") if parameter("P008_DECRETOELEICAO", "N").upper() == "S" else ""
    saved = one("SELECT id FROM comprovantes WHERE empresa=? AND passagem=?", (g.tenant, ticket["id"]))
    return render_template("ticket_print.html", row=row, ticket=ticket, cnpj=formatted, saved=saved,
                           decree=decree, auto_print=request.args.get("imprimir") == "1")


@app.get("/movimentos/<int:control>/imprimir")
@tenant_required
def movement_print(control):
    row = journey(control)
    if row["HPA_Situacao"] not in {"Liberado", "Fechado"}:
        abort(403)
    report = movement_pdf(g.company, row, ticket_rows(control), now(),
                          brl, brdate, brtime, PAYMENTS)
    return send_file(report, mimetype="application/pdf", as_attachment=True,
                     download_name=f"Movimento-{control:010d}.pdf")


@app.cli.command("init-db")
@click.option("--demo", is_flag=True, help="Cria empresas, usuários e registros de demonstração.")
def init_db(demo):
    """Cria as tabelas no PostgreSQL (o schema é aplicado ao abrir a conexão)."""
    db()
    if demo:
        from seed import populate
        with db():
            db().execute("BEGIN IMMEDIATE")
            populate()
    click.echo("Banco de dados inicializado.")


@app.cli.command("importar-sqlite")
@click.argument("arquivo", type=click.Path(exists=True, dir_okay=False))
@click.option("--substituir", is_flag=True, help="Apaga os dados atuais do PostgreSQL antes de importar.")
def import_sqlite_command(arquivo, substituir):
    """Importa os dados de um banco SQLite da versão anterior."""
    try:
        counts = import_sqlite(db(), SCHEMA, arquivo, replace=substituir)
    except RuntimeError as exc:
        raise click.ClickException(str(exc)) from exc
    for table, count in counts.items():
        click.echo(f"{table:<16} {count:>6}")
    click.echo(f"Importação concluída: {sum(counts.values())} registros.")


@app.cli.command("criar-usuario")
@click.argument("login")
@click.argument("nome")
@click.option("--perfil", type=click.Choice(["admin", "operador"]), default="operador")
@click.option("--empresa", multiple=True, help="Nome fantasia da empresa vinculada ao operador.")
@click.password_option()
def create_user(login, nome, perfil, empresa, password):
    """Cadastra um usuário com senha e vínculos de empresa."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,20}", login) or not nome.strip() or not 10 <= len(password) <= 256:
        raise click.ClickException("Informe login de até 20 caracteres, nome e senha de 10 a 256 caracteres.")
    if perfil == "operador" and not empresa:
        raise click.ClickException("Informe pelo menos uma empresa para o operador.")
    try:
        with db():
            insert("usuarios", dict(login=login, nome=nome.strip(), perfil=perfil, senha=password_hash(password)))
            user = one("SELECT id FROM usuarios WHERE login = ?", (login,))
            for company in set(empresa):
                matches = all_rows("SELECT id FROM csb01000 WHERE busca(B01_Nome_Fantasia) = busca(?)", (company,))
                if not matches and company.isdecimal():
                    matches = all_rows("SELECT id FROM csb01000 WHERE id = ?", (company,))
                if len(matches) != 1:
                    raise click.ClickException("Informe uma empresa cadastrada com nome fantasia único.")
                insert("usuario_empresa", dict(usuario=user[0], empresa=matches[0]["id"]))
    except IntegrityError as exc:
        raise click.ClickException("O login já existe ou uma das empresas não foi encontrada.") from exc
    click.echo("Usuário cadastrado.")


if __name__ == "__main__":
    from waitress import serve
    serve(app, host=os.environ.get("ATAC_HOST", "127.0.0.1"), port=int(os.environ.get("ATAC_PORT", "8000")))
