# -*- coding: utf-8 -*-

import socket
import ssl
import xmlrpc.client
from datetime import date, datetime
from urllib.parse import urlparse

from odoo.exceptions import UserError


def clean_base_url(url):
    """Return the Odoo base URL without a trailing slash or a pasted RPC path."""
    cleaned = (url or '').strip().rstrip('/')
    for suffix in ('/xmlrpc/2/object', '/xmlrpc/2/common', '/xmlrpc/2', '/xmlrpc', '/web/login', '/web', '/odoo'):
        if cleaned.endswith(suffix):
            cleaned = cleaned[:-len(suffix)].rstrip('/')
    return cleaned


def m2o_id(value):
    """Return the database id from an XML-RPC many2one value."""
    if isinstance(value, (list, tuple)):
        return value[0] if value else False
    if isinstance(value, int):
        return value or False
    return False


def id_list(value):
    """Return integer ids from an XML-RPC many2one, one2many or many2many value."""
    if not value or isinstance(value, bool):
        return []
    if isinstance(value, int):
        return [value]
    if not isinstance(value, (list, tuple)):
        return []
    ids = []
    for item in value:
        if isinstance(item, bool):
            continue
        if isinstance(item, int) and item:
            ids.append(item)
        elif isinstance(item, (list, tuple)) and item and isinstance(item[0], int) and item[0]:
            ids.append(item[0])
    return ids


def normalize_rpc(value):
    """Turn XML-RPC dates into strings Odoo can write on a field."""
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, tuple):
        return [normalize_rpc(item) for item in value]
    if isinstance(value, list):
        return [normalize_rpc(item) for item in value]
    if isinstance(value, dict):
        return {key: normalize_rpc(item) for key, item in value.items()}
    return value


class _TimeoutTransport(xmlrpc.client.Transport):
    def __init__(self, timeout, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timeout = timeout

    def make_connection(self, host):
        connection = super().make_connection(host)
        connection.timeout = self.timeout
        return connection


class _TimeoutSafeTransport(xmlrpc.client.SafeTransport):
    def __init__(self, timeout, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timeout = timeout

    def make_connection(self, host):
        connection = super().make_connection(host)
        connection.timeout = self.timeout
        return connection


class OdooRpcClient:
    """XML-RPC client for Odoo 8 and later (`/xmlrpc/2`)."""

    def __init__(self, url, db, username, password, timeout=300, verify_ssl=True, batch_size=100):
        self.url = clean_base_url(url)
        self.db = db
        self.username = username
        self.password = password
        self.timeout = timeout or 300
        self.verify_ssl = verify_ssl
        self.batch_size = batch_size or 100
        self.uid = False
        self._fields_cache = {}
        parsed = urlparse(self.url)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            raise UserError('The URL must start with http:// or https:// and include the server address.')
        transport = self._transport(parsed.scheme == 'https')
        self.common = xmlrpc.client.ServerProxy(
            f'{self.url}/xmlrpc/2/common',
            transport=transport,
            allow_none=True,
            use_datetime=True,
        )
        self.models = xmlrpc.client.ServerProxy(
            f'{self.url}/xmlrpc/2/object',
            transport=self._transport(parsed.scheme == 'https'),
            allow_none=True,
            use_datetime=True,
        )

    def _transport(self, https):
        if not https:
            return _TimeoutTransport(self.timeout)
        context = None if self.verify_ssl else ssl._create_unverified_context()
        return _TimeoutSafeTransport(self.timeout, context=context)

    def authenticate(self):
        if self.uid:
            return self.uid
        try:
            uid = self.common.authenticate(self.db, self.username, self.password, {})
        except xmlrpc.client.Fault as error:
            raise UserError(f'Sign-in failed on database {self.db}: {error.faultString}') from error
        except (socket.timeout, TimeoutError, OSError, xmlrpc.client.ProtocolError) as error:
            raise UserError(f'Could not reach {self.url}: {error}') from error
        if not uid:
            raise UserError(
                f'Could not sign in to database {self.db} as {self.username}. '
                'Check the database name, username and password.'
            )
        self.uid = uid
        return uid

    def server_version(self):
        try:
            info = self.common.version()
        except (socket.timeout, TimeoutError, OSError, xmlrpc.client.ProtocolError, xmlrpc.client.Fault) as error:
            raise UserError(f'Could not reach {self.url}: {error}') from error
        if isinstance(info, dict):
            return info.get('server_version') or ''
        return str(info or '')

    def execute(self, model, method, args, kwargs=None):
        self.authenticate()
        try:
            return self.models.execute_kw(
                self.db, self.uid, self.password, model, method, args, kwargs or {},
            )
        except xmlrpc.client.Fault as error:
            raise UserError(f'{model}.{method} failed on {self.db}: {error.faultString}') from error
        except (socket.timeout, TimeoutError, OSError, xmlrpc.client.ProtocolError) as error:
            raise UserError(f'Could not reach {self.url} while calling {model}.{method}: {error}') from error

    def search(self, model, domain, offset=0, limit=None):
        kwargs = {'offset': offset, 'order': 'id'}
        if limit:
            kwargs['limit'] = limit
        return self.execute(model, 'search', [domain], kwargs) or []

    def readable_fields(self, model):
        if model not in self._fields_cache:
            info = self.execute(model, 'fields_get', [], {'attributes': ['type']}) or {}
            names = [name for name, meta in info.items() if meta.get('type') != 'binary']
            self._fields_cache[model] = names
        return self._fields_cache[model]

    def read(self, model, ids):
        """Read every non-binary field. Binary fields (images, attachments) are left out."""
        pending = [item for item in ids if item]
        if not pending:
            return []
        try:
            fields_list = self.readable_fields(model)
        except UserError:
            fields_list = None
        rows = []
        step = max(self.batch_size, 1)
        for start in range(0, len(pending), step):
            chunk = pending[start:start + step]
            kwargs = {'fields': fields_list} if fields_list else {}
            part = self.execute(model, 'read', [chunk], kwargs) or []
            rows.extend(normalize_rpc(row) for row in part)
        return rows
