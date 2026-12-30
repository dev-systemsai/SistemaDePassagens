"""Acesso ao PostgreSQL com a mesma interface usada pela aplicação.

A aplicação escreve SQL com parâmetros ``?`` e lê colunas pelo nome original
(por exemplo ``row["HPA_Situacao"]``). Esta camada traduz os parâmetros para o
psycopg, devolve linhas com os nomes das colunas como estão no schema e
controla as transações com ``with db():``.
"""

import re
import threading
from decimal import Decimal

import psycopg
from psycopg.adapt import Loader
from psycopg_pool import ConnectionPool

IntegrityError = psycopg.IntegrityError
UniqueViolation = psycopg.errors.UniqueViolation

# Serializa as gravações que dependem de contadores (número da passagem, vagas),
# como fazia o BEGIN IMMEDIATE do SQLite. A trava é liberada no fim da transação.
WRITE_LOCK = "SELECT pg_advisory_xact_lock(4207001)"


def canonical_names(schema):
    """Mapeia o nome em minúsculas (como o PostgreSQL devolve) para o nome original."""
    names = re.findall(r"^\s+([A-Za-z]\w*)\s+(?:BIGINT|TEXT|NUMERIC|BYTEA)\b", schema, re.M)
    return {name.lower(): name for name in names}


class Row(dict):
    """Linha acessível por nome (``row["Coluna"]``) ou posição (``row[0]``)."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def row_factory(names):
    def factory(cursor):
        columns = [names.get(column.name, column.name) for column in cursor.description or ()]

        def make(values):
            return Row(zip(columns, values))
        return make
    return factory


class NumericLoader(Loader):
    """Devolve NUMERIC como int (valor inteiro) ou float, como o SQLite fazia."""

    def load(self, data):
        value = Decimal(bytes(data).decode())
        return int(value) if value == value.to_integral_value() else float(value)


_LITERAL = re.compile(r"('(?:[^']|'')*')")


def translate(sql):
    """Troca ``?`` por ``%s`` fora de literais e escapa ``%`` para o psycopg."""
    parts = _LITERAL.split(sql.replace("%", "%%"))
    return "".join(part if index % 2 else part.replace("?", "%s") for index, part in enumerate(parts))


class Database:
    def __init__(self, connection, names):
        self.connection = connection
        self.names = names
        self._transactions = []

    def execute(self, sql, args=()):
        if sql.strip().upper() == "BEGIN IMMEDIATE":
            sql, args = WRITE_LOCK, ()
        cursor = self.connection.cursor(row_factory=row_factory(self.names))
        # Sem parâmetros o psycopg não interpreta "%", então o SQL segue sem alteração.
        cursor.execute(translate(sql) if args else sql, tuple(args) if args else None)
        return cursor

    def executescript(self, script):
        self.connection.execute(script)

    def __enter__(self):
        transaction = self.connection.transaction()
        transaction.__enter__()
        self._transactions.append(transaction)
        return self

    def __exit__(self, exc_type, exc, traceback):
        return self._transactions.pop().__exit__(exc_type, exc, traceback)


class Engine:
    """Pool de conexões criado sob demanda, uma vez por processo."""

    def __init__(self, url, schema, min_size=1, max_size=10):
        self.url = url
        self.schema = schema
        self.names = canonical_names(schema)
        self.sizes = (min_size, max_size)
        self._pool = None
        self._lock = threading.Lock()

    def _configure(self, connection):
        connection.autocommit = True
        connection.adapters.register_loader("numeric", NumericLoader)

    def pool(self):
        if self._pool is None:
            with self._lock:
                if self._pool is None:
                    pool = ConnectionPool(self.url, min_size=self.sizes[0], max_size=self.sizes[1],
                                          configure=self._configure, open=True, timeout=15,
                                          kwargs={"application_name": "sistema-passagens"})
                    with pool.connection() as connection:
                        connection.execute(self.schema)
                    self._pool = pool
        return self._pool

    def acquire(self):
        return Database(self.pool().getconn(), self.names)

    def release(self, database):
        self.pool().putconn(database.connection)

    def close(self):
        if self._pool is not None:
            self._pool.close()
            self._pool = None
