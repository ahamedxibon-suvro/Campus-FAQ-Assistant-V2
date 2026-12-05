"""Private Supabase object storage; local filesystem only for local development."""
import io
import mimetypes
import os
import re
from pathlib import Path
from urllib.parse import quote, urlsplit
import requests
from config import DATA_DIR


def _settings():
    url = os.getenv('SUPABASE_URL', '').strip().rstrip('/')
    key = os.getenv('SUPABASE_STORAGE_KEY', '').strip()
    bucket = os.getenv('SUPABASE_STORAGE_BUCKET', 'campus-media').strip()
    if bool(url) != bool(key): raise RuntimeError('Set both SUPABASE_URL and SUPABASE_STORAGE_KEY.')
    if os.getenv('TURSO_DATABASE_URL') and not url:
        raise RuntimeError('Turso deployment requires private Supabase media storage.')
    if url:
        u = urlsplit(url)
        if u.scheme != 'https' or not u.hostname or not u.hostname.endswith('.supabase.co') or u.path or u.query or u.fragment or u.username or u.password:
            raise RuntimeError('Use the Supabase HTTPS project URL, not a bucket URL.')
        if not re.fullmatch(r'[A-Za-z0-9_-]+', bucket): raise RuntimeError('Invalid storage bucket name.')
        if key.startswith(('sb_publishable_', 'anon')): raise RuntimeError('Use a server-side secret or legacy service_role key.')
    return url, key, bucket


def _headers(key):
    headers = {'apikey': key}
    if not key.startswith('sb_secret_'): headers['Authorization'] = 'Bearer ' + key
    return headers


def _object(path):
    path = Path(path).resolve()
    relative = path.relative_to(DATA_DIR).as_posix()
    if not re.fullmatch(r'(?:private/\d+|message_media|lost_found)/[A-Za-z0-9_.-]+', relative) or path.name in ('.','..'):
        raise ValueError('Invalid media path')
    return relative


def _call(method, route, **kwargs):
    url, key, _ = _settings()
    try:
        headers = _headers(key)
        headers.update(kwargs.pop('headers', {}))
        response = requests.request(method, url + '/storage/v1/' + route, headers=headers,
                                    timeout=(8, 40), allow_redirects=False, **kwargs)
        return response
    except requests.RequestException:
        raise OSError('Cloud media storage connection failed') from None


def validate_storage():
    url, _, bucket = _settings()
    if not url: return
    response = _call('GET', 'bucket/' + quote(bucket, safe=''))
    if response.status_code != 200:
        raise RuntimeError(f'Cannot access Supabase bucket (HTTP {response.status_code}). Check secret and bucket name.')
    if response.json().get('public') is not False:
        raise RuntimeError('The campus-media bucket must be private.')


def write(path, raw, mime):
    relative = _object(path)
    url, _, bucket = _settings()
    if not url:
        path = Path(path); path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(raw); return
    response = _call('POST', 'object/' + quote(bucket, safe='') + '/' + quote(relative, safe='/'),
                     data=raw, headers={'Content-Type': mime, 'Cache-Control': 'max-age=0', 'x-upsert':'false'})
    if response.status_code not in (200, 201): raise OSError(f'Cloud media upload failed (HTTP {response.status_code})')


def exists(path):
    relative = _object(path)
    url, _, bucket = _settings()
    if not url: return Path(path).is_file()
    response = _call('GET', 'object/info/authenticated/' + quote(bucket, safe='') + '/' + quote(relative, safe='/'))
    if response.status_code == 200: return True
    if response.status_code == 404 or response.status_code == 400 and _missing(response): return False
    raise OSError(f'Cloud media lookup failed (HTTP {response.status_code})')


def _missing(response):
    try:
        payload = response.json()
        return str(payload.get('statusCode')) == '404' or payload.get('error') in ('not_found','NoSuchKey')
    except ValueError: return False


def remove(path):
    relative = _object(path)
    url, _, bucket = _settings()
    if not url: Path(path).unlink(missing_ok=True); return
    response = _call('DELETE', 'object/' + quote(bucket, safe=''), json={'prefixes':[relative]})
    if response.status_code not in (200, 204, 404): raise OSError('Cloud media deletion failed')


def serve(path, mime=None):
    from flask import send_file, abort
    try: relative = _object(path)
    except (ValueError, OSError): abort(404)
    url, _, bucket = _settings()
    mime = mime or mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
    if not url:
        if not Path(path).is_file(): abort(404)
        response = send_file(path, mimetype=mime, max_age=0, conditional=True)
    else:
        response = _call('GET', 'object/authenticated/' + quote(bucket, safe='') + '/' + quote(relative, safe='/'))
        if response.status_code == 404 or response.status_code == 400 and _missing(response): abort(404)
        if response.status_code != 200: abort(503)
        response = send_file(io.BytesIO(response.content), mimetype=mime, max_age=0, conditional=True, download_name=Path(path).name)
    response.headers['Cache-Control'] = 'private, no-store'
    return response
