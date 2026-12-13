"""Opt-in PostgreSQL persistence for synthetic development data only.

Uses the existing financial Store contract. No automatic migration of SQLite data.
"""
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
import re
import sqlite3

from .store import Store

LOCK_KEY = 724190318
SCHEMA_VERSION = 1


class Row(dict):
    """Keep both named and positional access used by the existing domain layer."""
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


def row_factory(cursor):
    names = [column.name for column in cursor.description] if cursor.description else []
    def make(values):
        result = []
        for value in values:
            # PostgreSQL SUM(bigint) returns NUMERIC; financial totals must stay exact.
            if isinstance(value, Decimal):
                if value != value.to_integral_value():
                    raise ValueError("Unexpected noninteger database value")
                value = int(value)
            result.append(value)
        return Row(zip(names, result))
    return make


def translate(query):
    """Compatibility for the fixed, internal Store statements (not arbitrary SQL)."""
    query = query.replace("strftime('%Y-%m-%dT%H:%M:%fZ','now')",
        """to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')""")
    if query.startswith('INSERT OR IGNORE INTO '):
        query = query.replace('INSERT OR IGNORE INTO ', 'INSERT INTO ', 1)
        query = query.rstrip().rstrip(';') + ' ON CONFLICT DO NOTHING'
    return query.replace('?', '%s')


class Connection:
    def __init__(self, raw, driver):
        self.raw = raw
        self.driver = driver

    def execute(self, query, args=()):
        try:
            if query == 'BEGIN IMMEDIATE':
                self.raw.execute('BEGIN ISOLATION LEVEL READ COMMITTED')
                # All existing application writers take the same transaction lock.
                return self.raw.execute('SELECT pg_advisory_xact_lock(%s)', (LOCK_KEY,))
            if query == 'BEGIN':
                return self.raw.execute('BEGIN ISOLATION LEVEL REPEATABLE READ')
            return self.raw.execute(translate(query), args if args else None)
        except self.driver.IntegrityError as exc:
            # Preserve the existing API's sanitized error contract.
            raise sqlite3.IntegrityError('POSTGRES_CONSTRAINT_CONFLICT') from exc
        except (self.driver.OperationalError, self.driver.errors.LockNotAvailable) as exc:
            raise sqlite3.OperationalError('POSTGRES_UNAVAILABLE') from exc

    def executemany(self, query, args):
        try:
            cursor = self.raw.cursor()
            cursor.executemany(translate(query), args)
            return cursor
        except self.driver.IntegrityError as exc:
            raise sqlite3.IntegrityError('POSTGRES_CONSTRAINT_CONFLICT') from exc

    def commit(self):
        try:
            self.raw.execute('COMMIT')
        except self.driver.IntegrityError as exc:
            raise sqlite3.IntegrityError('POSTGRES_CONSTRAINT_CONFLICT') from exc

    def rollback(self):
        self.raw.execute('ROLLBACK')


class PostgresStore(Store):
    def __init__(self, dsn, schema='paysplit'):
        if not dsn or not re.fullmatch(r'[a-z][a-z0-9_]{0,47}', schema):
            raise ValueError('Database URL and valid dedicated schema required')
        self._dsn = dsn
        self.schema = schema

    @contextmanager
    def _raw(self):
        import psycopg
        from psycopg import ClientCursor, sql
        try:
            raw = psycopg.connect(self._dsn, autocommit=True,
                cursor_factory=ClientCursor, row_factory=row_factory, connect_timeout=10)
        except psycopg.OperationalError as exc:
            raise sqlite3.OperationalError('POSTGRES_UNAVAILABLE') from exc
        try:
            raw.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.schema)))
            raw.execute("SET lock_timeout = '15s'")
            raw.execute("SET statement_timeout = '30s'")
            yield raw, psycopg
        finally:
            raw.close()

    @contextmanager
    def connect(self):
        with self._raw() as (raw, driver):
            yield Connection(raw, driver)

    def migrate(self):
        """Install version 1 atomically; never overwrite existing financial data."""
        from psycopg import sql
        with self._raw() as (raw, _):
            with raw.transaction():
                raw.execute('SELECT pg_advisory_xact_lock(%s)', (LOCK_KEY,))
                raw.execute(sql.SQL('CREATE SCHEMA IF NOT EXISTS {}').format(sql.Identifier(self.schema)))
                found = raw.execute('SELECT to_regclass(%s)', (self.schema+'.schema_version',)).fetchone()[0]
                if found:
                    version = raw.execute('SELECT version FROM schema_version').fetchone()[0]
                    if version != SCHEMA_VERSION:
                        raise RuntimeError('Unsupported database schema version')
                    return
                raw.execute(Path(__file__).with_name('schema_postgres.sql').read_text(encoding='utf-8'))

    def health(self):
        with self.connect() as c:
            return c.execute('SELECT version FROM schema_version').fetchone()[0]


def main():
    import argparse
    import os
    parser = argparse.ArgumentParser(description='PaySplit PostgreSQL sandbox setup')
    parser.add_argument('action', choices=('migrate', 'check'))
    parser.add_argument('--schema', default='paysplit')
    args = parser.parse_args()
    dsn = os.environ.get('DATABASE_URL')
    if not dsn:
        parser.error('Set DATABASE_URL privately in the environment')
    store = PostgresStore(dsn, args.schema)
    try:
        if args.action == 'migrate':
            store.migrate()
        print(f'PostgreSQL schema version: {store.health()}')
    except Exception:
        parser.exit(1, 'PostgreSQL setup/check failed; inspect configuration privately.\n')


if __name__ == '__main__':
    main()
