"""SQLite-compatible connections, with Turso HTTP (Hrana v2) in cloud mode.
No on-disk replica, automatic fallback, or replay of uncertain writes.
"""
import base64
import os
import sqlite3
from collections.abc import Mapping
from urllib.parse import urlsplit
import requests
from config import DB_PATH


def _https(url):
    url = url.strip()
    if url.startswith('libsql://'):
        url = 'https://' + url[len('libsql://'):]
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RuntimeError('TURSO_DATABASE_URL must be a clean libsql:// or https:// URL.')
    return url.rstrip('/')


def cloud_mode():
    return bool(os.getenv('TURSO_DATABASE_URL', '').strip())


def validate_database_config():
    url, token = os.getenv('TURSO_DATABASE_URL', '').strip(), os.getenv('TURSO_AUTH_TOKEN', '').strip()
    if bool(url) != bool(token):
        raise RuntimeError('Set both TURSO_DATABASE_URL and TURSO_AUTH_TOKEN.')
    if os.getenv('RENDER') == 'true' or os.getenv('CAMPUS_REQUIRE_CLOUD') == '1':
        if not url:
            raise RuntimeError('Cloud deployment requires Turso. Refusing ephemeral SQLite fallback.')
    if url:
        _https(url)


class Row:
    def __init__(self, names, values):
        self._names, self._values = names, tuple(values)
    def keys(self):
        return list(self._names)
    def __getitem__(self, key):
        if isinstance(key, str):
            return self._values[self._names.index(key)]
        return self._values[key]
    def __iter__(self):
        return iter(self._values)
    def __len__(self):
        return len(self._values)


def encode(value):
    if value is None: return {'type': 'null'}
    if isinstance(value, int): return {'type': 'integer', 'value': str(int(value))}
    if isinstance(value, float): return {'type': 'float', 'value': value}
    if isinstance(value, str): return {'type': 'text', 'value': value}
    if isinstance(value, bytes): return {'type': 'blob', 'base64': base64.b64encode(value).decode('ascii')}
    raise TypeError('Unsupported SQL parameter')


def decode(value):
    kind = value['type']
    if kind == 'null': return None
    if kind == 'integer': return int(value['value'])
    if kind == 'float': return float('nan') if value['value'] is None else float(value['value'])
    if kind == 'text': return value['value']
    if kind == 'blob':
        raw = value['base64']
        return base64.b64decode(raw + '=' * (-len(raw) % 4))
    raise sqlite3.DatabaseError('Unknown Turso response value type')


def statement(sql, parameters=()):
    result = {'sql': sql, 'want_rows': True}
    if isinstance(parameters, Mapping):
        result['named_args'] = [{'name': k.lstrip(':@$'), 'value': encode(v)} for k,v in parameters.items()]
    else:
        result['args'] = [encode(v) for v in parameters]
    return result


def sql_error(error):
    code = str(error.get('code') or 'SQL_ERROR')
    extended = str(error.get('extended_code') or '')
    msg = str(error.get('message') or '')
    # Do not expose SQL statements, bound values, or tokens in exceptions.
    if 'CONSTRAINT' in code or 'CONSTRAINT' in extended or 'UNIQUE constraint failed' in msg:
        return sqlite3.IntegrityError('Turso constraint violation')
    return sqlite3.OperationalError('Turso SQL error: ' + code)


class Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.lastrowid = None
        self.rowcount = -1
        self._rows = []
        self._index = 0
    def _load(self, result):
        names = [c.get('name') for c in result.get('cols', [])]
        self._rows = [Row(names, [decode(v) for v in row]) for row in result.get('rows', [])]
        self._index = 0
        value = result.get('last_insert_rowid')
        self.lastrowid = int(value) if value is not None else None
        self.rowcount = int(result.get('affected_row_count', 0))
        return self
    def execute(self, sql, parameters=()):
        return self._load(self.connection._execute(sql, parameters))
    def executemany(self, sql, seq):
        self.connection.execute_many([(sql, params) for params in seq])
        return self
    def fetchone(self):
        if self._index >= len(self._rows): return None
        value = self._rows[self._index]
        self._index += 1
        return value
    def fetchall(self):
        values = self._rows[self._index:]
        self._index = len(self._rows)
        return values
    def __iter__(self):
        return iter(self.fetchall())


class TursoConnection:
    def __init__(self, url, token):
        self.origin = _https(url)
        self.base = self.origin
        self.baton = None
        self.in_transaction = False
        self.closed = False
        self.failed = False
        self.http = requests.Session()
        self.http.headers.update({'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    def _pipeline(self, calls):
        if self.closed or self.failed:
            raise sqlite3.OperationalError('Turso connection is no longer usable')
        try:
            response = self.http.post(self.base + '/v2/pipeline', json={'baton': self.baton, 'requests': calls}, timeout=(8, 25), allow_redirects=False)
            if response.status_code != 200:
                raise sqlite3.OperationalError(f'Turso HTTP {response.status_code}; check URL, token, quota and connection.')
            data = response.json()
            self.baton = data.get('baton')
            # Turso may pin an active stream to a different HTTPS host.
            if data.get('base_url'):
                next_base = _https(data['base_url'])
                original_host = urlsplit(self.origin).hostname
                next_host = urlsplit(next_base).hostname
                if next_host != original_host and not (original_host.endswith('.turso.io') and next_host.endswith('.turso.io')):
                    raise sqlite3.OperationalError('Untrusted Turso stream host')
                self.base = next_base
            results = data['results']
            if len(results) != len(calls):
                raise sqlite3.OperationalError('Incomplete Turso response')
            if not self.baton:
                self.base = self.origin
            return results
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error) as exc:
            self.failed = True
            self.baton = None
            self.in_transaction = False
            if isinstance(exc, sqlite3.Error): raise
            raise sqlite3.OperationalError('Turso network/protocol failure; write outcome may be unknown.') from None
    def _result(self, item):
        if item['type'] == 'error':
            raise sql_error(item['error'])
        return item['response']['result']
    def _single(self, sql, params=(), keep=False):
        calls = [{'type': 'execute', 'stmt': statement(sql, params)}]
        if not keep:
            calls.append({'type': 'close'})
        return self._result(self._pipeline(calls)[0])
    def _execute(self, sql, params):
        kind = sql.lstrip().split(None, 1)[0].upper()
        if kind == 'BEGIN':
            if self.in_transaction:
                raise sqlite3.OperationalError('Transaction already open')
            result = self._single(sql, params, keep=True)
            if not self.baton:
                self.failed = True
                raise sqlite3.OperationalError('Turso did not retain the transaction')
            self.in_transaction = True
            return result
        if kind in {'COMMIT', 'ROLLBACK'}:
            if not self.in_transaction: return {}
            result = self._single(sql, params, keep=False)
            self.in_transaction = False
            return result
        # Match sqlite3's implicit transaction on DML; explicit BEGIN IMMEDIATE
        # elsewhere in the application is honored as written.
        if kind in {'INSERT','UPDATE','DELETE','REPLACE'} and not self.in_transaction:
            self._execute('BEGIN IMMEDIATE', ())
        result = self._single(sql, params, keep=self.in_transaction)
        if self.in_transaction and not self.baton:
            self.failed = True
            self.in_transaction = False
            raise sqlite3.OperationalError('Turso transaction was lost')
        return result
    def execute_many(self, statements):
        if not statements: return
        if not self.in_transaction: self.execute('BEGIN IMMEDIATE')
        # Conditional batch stops subsequent statements after a failure.
        steps = []
        for sql, params in statements:
            step = {'stmt': statement(sql, params)}
            if steps: step['condition'] = {'type': 'ok', 'step': len(steps)-1}
            steps.append(step)
        item = self._result(self._pipeline([{'type': 'batch', 'batch': {'steps': steps}}])[0])
        if not self.baton:
            self.failed = True
            self.in_transaction = False
            raise sqlite3.OperationalError('Turso transaction was lost')
        for error in item['step_errors']:
            if error: raise sql_error(error)
        if any(result is None for result in item['step_results']):
            raise sqlite3.OperationalError('Turso batch incomplete')
    def cursor(self): return Cursor(self)
    def execute(self, sql, parameters=()): return self.cursor().execute(sql, parameters)
    def commit(self):
        if self.in_transaction: self.execute('COMMIT')
    def rollback(self):
        if self.in_transaction: self.execute('ROLLBACK')
    def close(self):
        if self.closed: return
        try:
            if self.in_transaction and not self.failed: self.rollback()
            elif self.baton and not self.failed: self._pipeline([{'type': 'close'}])
        except sqlite3.Error:
            pass
        finally:
            self.closed = True
            self.http.close()


def connect():
    validate_database_config()
    if cloud_mode():
        return TursoConnection(os.environ['TURSO_DATABASE_URL'], os.environ['TURSO_AUTH_TOKEN'].strip())
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    return conn


def execute_many(conn, statements):
    if isinstance(conn, TursoConnection):
        conn.execute_many(statements)
    else:
        for sql, params in statements: conn.execute(sql, params)
