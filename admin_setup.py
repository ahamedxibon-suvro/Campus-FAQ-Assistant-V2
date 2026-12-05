"""Environment-based bootstrap for Render Free; never promote an existing user."""
import os
import re
from database import connect


def initialize_admin(hash_password):
    username = os.environ.get('ADMIN_USERNAME', '').strip()
    password = os.environ.get('ADMIN_PASSWORD', '')
    reset = os.environ.get('ADMIN_PASSWORD_RESET_ID', '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_.-]{3,30}', username):
        raise RuntimeError('Set ADMIN_USERNAME to a 3–30 character username.')
    conn = connect()
    try:
        marker = conn.execute("SELECT value FROM settings WHERE key='bootstrap_admin_id'").fetchone()
        reset_marker = conn.execute("SELECT value FROM settings WHERE key='bootstrap_admin_reset_id'").fetchone()
        change = bool(reset and (not reset_marker or reset_marker[0] != reset))
        if not marker or change:
            if len(password) < 12 or password != password.strip() or len(password) > 256:
                raise RuntimeError('Set ADMIN_PASSWORD: 12–256 characters with no outer whitespace.')
            hashed = hash_password(password)
        else:
            hashed = None
        conn.execute('BEGIN IMMEDIATE')
        marker = conn.execute("SELECT value FROM settings WHERE key='bootstrap_admin_id'").fetchone()
        reset_marker = conn.execute("SELECT value FROM settings WHERE key='bootstrap_admin_reset_id'").fetchone()
        change = bool(reset and (not reset_marker or reset_marker[0] != reset))
        if marker:
            user = conn.execute('SELECT id,username,is_admin,is_blocked FROM users WHERE id=?', (int(marker[0]),)).fetchone()
            if not user or not user['is_admin'] or user['is_blocked']:
                raise RuntimeError('Bootstrap admin missing, blocked or demoted. Restore from trusted database administration.')
            # The original bootstrap account is identified by its immutable ID,
            # so a normal profile username change does not prevent redeploy.
            if change:
                if not hashed: raise RuntimeError('Admin initialization changed concurrently; redeploy.')
                conn.execute('UPDATE users SET password=?,auth_version=auth_version+1 WHERE id=?', (hashed,user['id']))
                conn.execute('DELETE FROM login_sessions WHERE user_id=?', (user['id'],))
        else:
            if conn.execute('SELECT 1 FROM users WHERE username=?', (username,)).fetchone():
                raise RuntimeError('ADMIN_USERNAME already exists; choose an unused username. Existing accounts are not promoted.')
            if not hashed: raise RuntimeError('Admin initialization changed concurrently; redeploy.')
            cur = conn.execute('INSERT INTO users(username,password,is_admin) VALUES(?,?,1)', (username,hashed))
            conn.execute("INSERT INTO settings VALUES('bootstrap_admin_id',?)", (str(cur.lastrowid),))
        if reset and (change or not marker):
            conn.execute("INSERT OR REPLACE INTO settings VALUES('bootstrap_admin_reset_id',?)", (reset,))
        conn.commit()
    finally:
        conn.close()
    print('[startup] Admin account ready; existing password retained unless explicitly reset.', flush=True)
