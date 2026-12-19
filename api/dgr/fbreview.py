"""
آراء الموظفين على مستند برابط (2026-12-19) — نفس فكرة مراجعة كشف التمور.

المكتب (بمفتاح البوت): push نسخة المستند لموظف ⟵ رابط /fb/<token> يُرسل له بواتساب.
الموظف (بالرابط وحده): load ⟵ save (مسودة تلقائية) ⟵ submit «إرسال رأيي».
المكتب: list المُرسَلة ⟵ تُعرض مجمّعة في اللوحة ⟵ close يمحوها (أو reopen ليعدّل ثانية).
يُخدَم من api/apply.py (svc=fb) — باقة Vercel المجانية تقف عند 12 دالة.
"""
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

KV_REST_API_URL = os.environ.get('KV_REST_API_URL', '')
KV_REST_API_TOKEN = os.environ.get('KV_REST_API_TOKEN', '')
BOT_API_KEY = os.environ.get('SIGNATURE_BOT_API_KEY', 'bot-secret-key-2026')
BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '')
ADMIN_CHAT_ID = os.environ.get('ADMIN_CHAT_ID', '')
TTL = 60 * 86400
MAX_BODY = 400_000
TOK = r'[A-Za-z0-9_-]{20,64}'


def _kv(*cmd):
    import urllib.request
    req = urllib.request.Request(KV_REST_API_URL, data=json.dumps([str(c) for c in cmd]).encode(), method='POST')
    req.add_header("Authorization", f"Bearer {KV_REST_API_TOKEN}")
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode()).get('result')


def _now():
    return (datetime.now(timezone.utc) + timedelta(hours=3)).strftime('%Y-%m-%d %H:%M')


def _get(t):
    if not re.fullmatch(TOK, t or ''):
        return None
    raw = _kv('GET', f'fbr:{t}')
    return json.loads(raw) if raw else None


def _put(d):
    _kv('SET', f"fbr:{d['token']}", json.dumps(d, ensure_ascii=False), 'EX', TTL)


def _c(s, n):
    return re.sub(r'[ \t]+', ' ', str(s or '')).strip()[:n]


def _answers(a, d):
    """تنظيف ما يرسله المتصفح: أصوات على أقسام/بنود موجودة فقط + إضافات + مرئيات عامة."""
    doc = d.get('doc') or {}
    skeys = {s['key'] for s in doc.get('sections', [])}
    ikeys = {it['id'] for s in doc.get('sections', []) for it in (s.get('items') or [])}
    a = a if isinstance(a, dict) else {}
    out = {'s': {}, 'i': {}, 'add': {}, 'general': _c(a.get('general'), 3000)}
    for k, v in (a.get('s') or {}).items():
        if k in skeys and isinstance(v, dict):
            r = {'v': v.get('v') if v.get('v') in ('ok', 'edit', 'note') else ''}
            if _c(v.get('text'), 2000):
                r['text'] = _c(v.get('text'), 2000)
            if _c(v.get('note'), 2000):
                r['note'] = _c(v.get('note'), 2000)
            if r['v'] or r.get('text') or r.get('note'):
                out['s'][k] = r
    for k, v in (a.get('i') or {}).items():
        if k in ikeys and isinstance(v, dict):
            r = {'v': v.get('v') if v.get('v') in ('ok', 'edit', 'del') else ''}
            if _c(v.get('text'), 600):
                r['text'] = _c(v.get('text'), 600)
            if r['v'] or r.get('text'):
                out['i'][k] = r
    for k, v in (a.get('add') or {}).items():
        if k in skeys and isinstance(v, list):
            vals = [_c(x, 600) for x in v[:30] if _c(x, 600)]
            if vals:
                out['add'][k] = vals
    return out


def _notify(text):
    if not (BOT_TOKEN and ADMIN_CHAT_ID):
        return
    import urllib.request
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                                     data=json.dumps({'chat_id': ADMIN_CHAT_ID, 'text': text}).encode('utf-8'))
        req.add_header('Content-Type', 'application/json')
        urllib.request.urlopen(req, timeout=5)
    except Exception:
        pass


class handler(BaseHTTPRequestHandler):
    def _out(self, code, obj):
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Robots-Tag', 'noindex')
        self.end_headers()
        self.wfile.write(json.dumps(obj, ensure_ascii=False).encode('utf-8'))

    def _bot(self):
        h = self.headers.get('Authorization', '')
        return h.startswith('Bearer ') and secrets.compare_digest(h[7:], BOT_API_KEY)

    def _body(self):
        n = int(self.headers.get('Content-Length', 0) or 0)
        if n > MAX_BODY:
            return None
        try:
            return json.loads(self.rfile.read(n).decode('utf-8') or '{}')
        except Exception:
            return None

    def do_GET(self):
        try:
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            a = q.get('a')
            if a == 'load':
                d = _get(q.get('t'))
                if not d:
                    return self._out(404, {'ok': False, 'error': 'الرابط غير صالح أو انتهت مدته'})
                return self._out(200, {'ok': True, 'data': {
                    'name': d.get('name'), 'salute': d.get('salute', ''), 'doc': d.get('doc'), 'status': d.get('status'),
                    'answers': d.get('answers'), 'saved_at': d.get('saved_at'),
                    'submitted_at': d.get('submitted_at'), 'deadline': d.get('deadline', '')}})
            if not self._bot():
                return self._out(401, {'ok': False})
            if a == 'list':
                out = []
                for t in (_kv('LRANGE', 'fbr:q', 0, -1) or []):
                    d = _get(t)
                    if d and d.get('status') == 'submitted':
                        out.append({'token': t, 'submitted_at': d.get('submitted_at'), 'answers': d.get('answers') or {}})
                    elif not d:
                        _kv('LREM', 'fbr:q', 0, t)
                return self._out(200, {'ok': True, 'items': out})
            if a == 'status':
                d = _get(q.get('t'))
                return self._out(200, {'ok': True, 'status': d['status'] if d else 'gone',
                                       'saved_at': (d or {}).get('saved_at'), 'opened_at': (d or {}).get('opened_at')})
            return self._out(400, {'ok': False})
        except Exception as e:
            return self._out(500, {'ok': False, 'error': str(e)[:200]})

    def do_POST(self):
        try:
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            a = q.get('a')
            b = self._body()
            if b is None:
                return self._out(413, {'ok': False, 'error': 'كبير'})
            if a in ('save', 'submit'):
                d = _get(b.get('t'))
                if not d:
                    return self._out(404, {'ok': False, 'error': 'الرابط غير صالح أو انتهت مدته'})
                if d.get('status') != 'open':
                    return self._out(409, {'ok': False, 'error': 'أُرسل رأيك — لا تعديل بعد الإرسال'})
                d['answers'] = _answers(b.get('answers'), d)
                d['saved_at'] = _now()
                if a == 'submit':
                    d['status'] = 'submitted'
                    d['submitted_at'] = d['saved_at']
                    _put(d)
                    _kv('LREM', 'fbr:q', 0, d['token'])
                    _kv('RPUSH', 'fbr:q', d['token'])
                    an = d['answers']
                    _notify(f"📝 {d.get('name')} أرسل رأيه في «{(d.get('doc') or {}).get('title', 'المستند')}»: "
                            f"{len(an['s']) + len(an['i'])} تقييماً · {sum(len(v) for v in an['add'].values())} إضافة"
                            f"{' · مرئيات عامة' if an.get('general') else ''} — في اللوحة ⟵ آراء على مستند.")
                    return self._out(200, {'ok': True, 'submitted_at': d['submitted_at']})
                _put(d)
                return self._out(200, {'ok': True, 'saved_at': d['saved_at']})
            if not self._bot():
                return self._out(401, {'ok': False})
            if a == 'push':
                doc = b.get('doc') or {}
                if not doc.get('sections'):
                    return self._out(400, {'ok': False})
                old = _get(b.get('token')) if b.get('token') else None
                d = {'token': old['token'] if old else secrets.token_urlsafe(18),
                     'name': _c(b.get('name'), 80), 'salute': _c(b.get('salute'), 120), 'doc': doc, 'deadline': _c(b.get('deadline'), 40),
                     'status': 'open', 'created': (old or {}).get('created') or _now()}
                if old and old.get('status') == 'open' and old.get('answers'):
                    d['answers'] = _answers(old['answers'], d)
                _put(d)
                return self._out(200, {'ok': True, 'token': d['token']})
            if a == 'reopen':
                d = _get(b.get('t'))
                if not d:
                    return self._out(404, {'ok': False})
                d['status'] = 'open'
                _put(d)
                _kv('LREM', 'fbr:q', 0, d['token'])
                return self._out(200, {'ok': True})
            if a == 'close':
                t = b.get('t', '')
                if re.fullmatch(TOK, t):
                    _kv('DEL', f'fbr:{t}')
                    _kv('LREM', 'fbr:q', 0, t)
                return self._out(200, {'ok': True})
            return self._out(400, {'ok': False})
        except Exception as e:
            return self._out(500, {'ok': False, 'error': str(e)[:200]})
