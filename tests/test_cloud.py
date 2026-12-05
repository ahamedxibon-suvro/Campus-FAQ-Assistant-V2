"""Offline tests using a SQLite-backed Hrana protocol double and mocked storage.
These are not live cloud tests; they deliberately never use real credentials.
Run from the repository root: python -m unittest discover -s tests -v
"""
import ast
import csv
import hashlib
import os
import re
import secrets
import sqlite3
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import database
import admin_setup
import media_storage
from api import tools

ROOT = Path(__file__).resolve().parents[1]

class Reply:
    def __init__(self, value=None, status=200, content=b''):
        self.value, self.status_code, self.content = value, status, content
    def json(self): return self.value

class HranaDouble:
    def __init__(self, path):
        self.path, self.streams = path, {}
        self.fail_next = False
    def session(self):
        return SimpleNamespace(headers={}, post=self.post, close=lambda: None)
    def post(self, url, json, **kwargs):
        assert url.endswith('/v2/pipeline')
        if self.fail_next:
            self.fail_next = False
            return Reply(status=503)
        baton = json['baton']
        conn = self.streams.pop(baton) if baton else sqlite3.connect(self.path, isolation_level=None)
        def execute(stmt):
            args = {p['name']: database.decode(p['value']) for p in stmt['named_args']} if 'named_args' in stmt else tuple(database.decode(v) for v in stmt.get('args', []))
            try:
                cur = conn.execute(stmt['sql'], args)
                names = [dict(name=c[0]) for c in cur.description or []]
                rows = [[database.encode(v) for v in row] for row in cur.fetchall()]
                return {'cols':names,'rows':rows,'affected_row_count':max(0,cur.rowcount),'last_insert_rowid':str(cur.lastrowid) if stmt['sql'].lstrip().upper().startswith(('INSERT','REPLACE')) and cur.lastrowid is not None else None}, None
            except sqlite3.Error as exc:
                return None, {'code':getattr(exc, 'sqlite_errorname', 'SQL_ERROR'), 'message':str(exc)}
        results = []
        closed = False
        for call in json['requests']:
            kind = call['type']
            if kind == 'close':
                conn.close(); closed = True
                results.append({'type':'ok','response':{'type':'close'}})
            elif kind == 'execute':
                result,error = execute(call['stmt'])
                results.append({'type':'error','error':error} if error else {'type':'ok','response':{'type':'execute','result':result}})
            elif kind == 'batch':
                rr, ee = [], []
                for step in call['batch']['steps']:
                    cond = step.get('condition')
                    result,error = (None,None) if cond and rr[cond['step']] is None else execute(step['stmt'])
                    rr.append(result); ee.append(error)
                results.append({'type':'ok','response':{'type':'batch','result':{'step_results':rr,'step_errors':ee}}})
            else: raise AssertionError(kind)
        baton = None
        if not closed:
            if conn.in_transaction:
                baton = uuid.uuid4().hex; self.streams[baton] = conn
            else: conn.close()
        return Reply({'baton':baton,'base_url':None,'results':results})
    def close(self):
        for conn in self.streams.values(): conn.close()
        self.streams.clear()

class Session(dict):
    permanent = False


def functions(names, context):
    """Use actual app function bodies without importing unavailable web dependencies."""
    tree = ast.parse((ROOT/'app.py').read_text(encoding='utf-8'))
    selected = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            node.decorator_list = []
            selected.append(node)
    exec(compile(ast.Module(body=selected,type_ignores=[]), str(ROOT/'app.py'), 'exec'), context)
    return context

class CloudTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.server = HranaDouble(self.path/'remote.db')
        self.addCleanup(self.server.close)
        self.env = patch.dict(os.environ, {'TURSO_DATABASE_URL':'libsql://test.turso.io','TURSO_AUTH_TOKEN':'offline-test-token','ADMIN_USERNAME':'campusadmin','ADMIN_PASSWORD':'OfflineTestPassword1','ADMIN_PASSWORD_RESET_ID':'','RENDER':'false','CAMPUS_REQUIRE_CLOUD':'1','SUPABASE_URL':'https://example.supabase.co','SUPABASE_STORAGE_KEY':'sb_secret_offline_test','SUPABASE_STORAGE_BUCKET':'campus-media'}, clear=True)
        self.env.start(); self.addCleanup(self.env.stop)
        for target, val in [('database.requests.Session',self.server.session),('database.DB_PATH', self.path/'local.db'),('media_storage.DATA_DIR', self.path)]:
            p = patch(target, val); p.start(); self.addCleanup(p.stop)
        self.ctx = functions({'_column_exists','_add_column_if_missing','migrate_db','init_db','allow_request','check_request','login','register','logout','change_password','admin_required','login_required'},dict(__file__=str(ROOT/'app.py'),get_db=database.connect,execute_many=database.execute_many,cloud_mode=database.cloud_mode,DB_PATH=database.DB_PATH,sqlite3=sqlite3,Path=Path,csv=csv,hashlib=hashlib,re=re,time=time,secrets=secrets,session=Session(),app=SimpleNamespace(secret_key='offline-secret-key'),jsonify=lambda *a,**kw: a[0] if a else kw,generate_password_hash=lambda p:'test-hash:'+hashlib.sha256(p.encode()).hexdigest(),check_password_hash=lambda h,p:h=='test-hash:'+hashlib.sha256(p.encode()).hexdigest(),redirect=lambda url:url,url_for=lambda endpoint:endpoint))
        self.ctx['init_db']()
    def query(self, sql, params=(), write=False):
        conn = database.connect()
        try:
            cur = conn.execute(sql,params)
            result = cur.fetchall()
            if write: conn.commit()
            return result
        finally: conn.close()
    def request(self, endpoint, data=None, method='POST'):
        self.ctx['request'] = SimpleNamespace(endpoint=endpoint,method=method,headers={'X-Campus-Request':'1'},remote_addr='127.0.0.1',get_json=lambda **kw:data or {})
        return self.ctx['check_request']()
    def call(self, endpoint, data=None):
        check = self.request(endpoint,data)
        return check if check is not None else self.ctx[endpoint]()
    def admin(self):
        admin_setup.initialize_admin(self.ctx['generate_password_hash'])
    def test_seed_restart_and_faq(self):
        expected = 0
        for name in ['campus_data.csv','expanded_faq.csv']:
            with (ROOT/'data'/name).open(encoding='utf-8') as f:
                expected += len(list(csv.DictReader(f)))
        self.assertEqual(self.query('SELECT COUNT(*) FROM faqs')[0][0],expected)
        self.ctx['init_db']()
        self.assertEqual(self.query('SELECT COUNT(*) FROM faqs')[0][0],expected)
        self.assertEqual(self.query('SELECT COUNT(*) FROM calendar_events')[0][0],9)
        tools.bust_faq_cache()
        self.assertEqual(len(tools._get_all_faqs()),expected)
        self.assertFalse((self.path/'local.db').exists())
    def test_admin_idempotence_reset_and_no_promotion(self):
        self.admin(); row=self.query('SELECT id,password,is_admin FROM users')[0]
        os.environ['ADMIN_PASSWORD']='DifferentPassword12'
        self.admin(); self.assertEqual(self.query('SELECT password FROM users')[0][0],row['password'])
        os.environ['ADMIN_PASSWORD_RESET_ID']='reset-1'
        self.admin(); changed=self.query('SELECT password,auth_version FROM users')[0]
        self.assertNotEqual(changed[0],row['password']); self.assertEqual(changed[1],1)
        self.admin(); self.assertEqual(self.query('SELECT auth_version FROM users')[0][0],1)
        self.query('DELETE FROM settings WHERE key LIKE ?',('bootstrap_admin%',),write=True)
        self.query('INSERT INTO users(username,password) VALUES(?,?)',('student','hash'),write=True)
        os.environ['ADMIN_USERNAME']='student'
        with self.assertRaises(RuntimeError): self.admin()
        self.assertEqual(self.query('SELECT is_admin FROM users WHERE username=?',('student',))[0][0],0)
    def test_browser_sessions_logout_and_password(self):
        self.admin()
        self.assertEqual(self.call('register',{'username':'student','password':'StudentPass1'})['status'],'success')
        self.assertEqual(self.call('login',{'username':'campusadmin','password':'OfflineTestPassword1'})['status'],'success')
        admin_cookie=self.ctx['session']; self.assertTrue(admin_cookie['is_admin'])
        self.ctx['session']=Session()
        self.assertEqual(self.call('login',{'username':'student','password':'StudentPass1'})['status'],'success')
        student_cookie=self.ctx['session']; self.assertFalse(student_cookie['is_admin'])
        self.assertNotEqual(admin_cookie['login_token'],student_cookie['login_token'])
        self.ctx['init_db'](); self.request('profile',method='GET'); self.assertEqual(student_cookie['username'],'student')
        self.ctx['session']=Session(); self.call('login',{'username':'student','password':'StudentPass1'})
        second_cookie=self.ctx['session']; self.call('change_password',{'old_password':'StudentPass1','new_password':'StudentPass2'})
        self.request('profile',method='GET'); self.assertEqual(second_cookie['username'],'student')
        self.ctx['session']=student_cookie; self.request('profile',method='GET'); self.assertNotIn('user_id',student_cookie)
        self.ctx['session']=second_cookie; saved=Session(second_cookie); self.call('logout'); self.assertNotIn('user_id',second_cookie)
        self.ctx['session']=saved; self.request('profile',method='GET'); self.assertNotIn('user_id',saved)
        self.ctx['session']=admin_cookie; self.request('admin',method='GET'); self.assertTrue(admin_cookie['is_admin'])
    def test_transactions_and_row_ids(self):
        conn=database.connect()
        try:
            cur=conn.execute('INSERT INTO users(username,password) VALUES(?,?)',('test','hash'))
            uid=cur.lastrowid; conn.commit()
            self.assertEqual(dict(conn.execute('SELECT id,username FROM users WHERE id=:uid',{'uid':uid}).fetchone()),{'id':uid,'username':'test'})
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('UPDATE users SET student_id=? WHERE id=?',('S01',uid))
            with self.assertRaises(sqlite3.IntegrityError): conn.execute('INSERT INTO users(username,password) VALUES(?,?)',('test','hash'))
            conn.rollback()
            self.assertEqual(conn.execute('SELECT student_id FROM users WHERE id=?',(uid,)).fetchone()[0],'')
            with self.assertRaises(sqlite3.IntegrityError): database.execute_many(conn,[('INSERT INTO users(username,password) VALUES(?,?)',('new','hash')),('INSERT INTO users(username,password) VALUES(?,?)',('test','hash'))])
            conn.rollback()
            self.assertIsNone(conn.execute('SELECT id FROM users WHERE username=?',('new',)).fetchone())
        finally: conn.close()
    def test_cloud_failure_does_not_fallback(self):
        self.server.fail_next=True
        conn=database.connect()
        try:
            with self.assertRaises(sqlite3.OperationalError): conn.execute('SELECT 1')
            with self.assertRaises(sqlite3.OperationalError): conn.execute('SELECT 1')
        finally: conn.close()
        self.assertFalse((self.path/'local.db').exists())
        os.environ.pop('TURSO_AUTH_TOKEN')
        with self.assertRaises(RuntimeError): database.connect()
    def test_local_sqlite_mode(self):
        for key in ('TURSO_DATABASE_URL','TURSO_AUTH_TOKEN','CAMPUS_REQUIRE_CLOUD','SUPABASE_URL','SUPABASE_STORAGE_KEY'): os.environ.pop(key)
        self.ctx['init_db']()
        self.assertTrue((self.path/'local.db').exists())
        self.assertEqual(self.query('PRAGMA integrity_check')[0][0],'ok')
        dest=self.path/'private/1/test.jpg'; media_storage.write(dest,b'local-image','image/jpeg')
        self.assertTrue(media_storage.exists(dest)); self.assertEqual(dest.read_bytes(),b'local-image')
    def test_private_media_cloud(self):
        objects={}
        def call(method,url,headers,**kwargs):
            self.assertEqual(headers['apikey'],'sb_secret_offline_test')
            self.assertNotIn('Authorization',headers)
            route=url.split('/storage/v1/')[1]
            if route=='bucket/campus-media':return Reply({'public':False})
            if route.startswith('object/info/authenticated/campus-media/'):
                return Reply({},200 if route.split('campus-media/')[1] in objects else 404)
            if method=='POST': objects[route.split('campus-media/')[1]]=kwargs['data']; return Reply({},201)
            if method=='DELETE':
                for key in kwargs['json']['prefixes']:objects.pop(key,None)
                return Reply({},200)
            raise AssertionError(route)
        with patch('media_storage.requests.request',side_effect=call):
            media_storage.validate_storage()
            for path,mime in [('private/1/test.jpg','image/jpeg'),('lost_found/1-test.jpg','image/jpeg'),('message_media/voice.webm','audio/webm')]:
                dest=self.path/path
                media_storage.write(dest,b'test payload',mime)
                self.assertTrue(media_storage.exists(dest)); self.assertFalse(dest.exists()); self.assertEqual(objects[path],b'test payload')
                media_storage.remove(dest); self.assertFalse(media_storage.exists(dest))
        with patch('media_storage.requests.request',return_value=Reply({'public':True})):
            with self.assertRaises(RuntimeError): media_storage.validate_storage()
    def test_content_records_survive_restart(self):
        self.admin()
        uid=self.query('SELECT id FROM users')[0][0]
        self.query('INSERT INTO notices(title,date,description) VALUES(?,?,?)',('Notice','2026-12-05','Full details'),write=True)
        self.query('INSERT INTO sessions(user_id,title) VALUES(?,?)',(uid,'History'),write=True)
        sid=self.query('SELECT id FROM sessions')[0][0]
        self.query('INSERT INTO messages(session_id,role,content) VALUES(?,?,?)',(sid,'user','Hello'),write=True)
        self.query('INSERT INTO lost_found(user_id,title,status,date) VALUES(?,?,?,?)',(uid,'Bag','Lost','2026-12-05'),write=True)
        self.query('INSERT INTO user_messages(sender_id,receiver_id,content,media_type,media_file) VALUES(?,?,?,?,?)',(uid,uid,'Voice message','voice','test.webm'),write=True)
        self.ctx['init_db']()
        self.assertEqual(self.query('SELECT description FROM notices')[0][0],'Full details')
        self.assertEqual(self.query('SELECT content FROM messages')[0][0],'Hello')
        self.assertEqual(self.query('SELECT title FROM lost_found')[0][0],'Bag')
        self.assertEqual(self.query('SELECT media_file FROM user_messages')[0][0],'test.webm')

if __name__=='__main__': unittest.main()
