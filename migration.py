"""Importação dos dados de um banco SQLite da versão anterior para o PostgreSQL."""

import re
import sqlite3
from contextlib import closing
from pathlib import Path


def table_order(schema):
    """Tabelas na ordem do schema, que já respeita as chaves estrangeiras."""
    return re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", schema)


def import_sqlite(database, schema, source, replace=False):
    """Copia todos os registros de ``source`` para o PostgreSQL em uma única transação.

    ``database`` é uma conexão da aplicação (``database.Database``). Devolve a
    quantidade de registros importados por tabela.
    """
    path = Path(source)
    if not path.is_file():
        raise RuntimeError(f"Arquivo SQLite não encontrado: {path}")
    tables = table_order(schema)
    counts = {}
    with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as sqlite:
        existing = {row[0] for row in sqlite.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        route_columns = [row[1] for row in sqlite.execute("PRAGMA table_info(ROTA)")]
        if "ROTA" in existing and "id" not in route_columns:
            raise RuntimeError("O banco SQLite está no formato antigo, sem a coluna id. "
                               "Abra-o uma vez na versão SQLite do sistema antes de importar.")
        if sqlite.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("O banco SQLite possui vínculos inválidos. Corrija-os antes de importar.")
        with database:
            database.execute("BEGIN IMMEDIATE")
            if database.execute("SELECT 1 FROM csb01000 LIMIT 1").fetchone() or \
                    database.execute("SELECT 1 FROM usuarios LIMIT 1").fetchone():
                if not replace:
                    raise RuntimeError("O PostgreSQL já possui dados. Use --substituir para apagá-los e importar.")
                database.execute(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE")
            for table in tables:
                if table not in existing:
                    counts[table] = 0
                    continue
                target = {row[0] for row in database.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() "
                    "AND table_name = ?", (table.lower(),)).fetchall()}
                cursor = sqlite.execute(f"SELECT * FROM {table}")
                columns = [column[0] for column in cursor.description if column[0].lower() in target]
                positions = [index for index, column in enumerate(cursor.description) if column[0].lower() in target]
                rows = [tuple(row[index] for index in positions) for row in cursor]
                if rows:
                    placeholders = ", ".join(["%s"] * len(columns))
                    with database.connection.cursor() as writer:
                        writer.executemany(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})", rows)
                    # Os próximos IDs automáticos continuam a partir do maior ID importado.
                    database.execute(f"""SELECT setval(pg_get_serial_sequence('{table.lower()}', 'id'),
                                         COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM {table}""")
                imported = database.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                if imported != len(rows):
                    raise RuntimeError(f"Quantidade de registros divergente em {table}.")
                counts[table] = imported
    return counts
