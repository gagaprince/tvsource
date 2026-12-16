# -*- coding: utf-8 -*-
"""自制榜单公开接口与轻量运营后台。"""
import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse

import common
import rank_sources
import rank_store

SESSION_COOKIE = "tvsource_rank_session"
SESSION_TTL = 7 * 24 * 3600
LOGIN_WINDOW = 600
LOGIN_LIMIT = 8
_login_attempts = {}
_login_lock = threading.Lock()
_refresh_lock = threading.Lock()
_refresh_process = None
_store_lock = threading.Lock()
_default_store = None
_poster_cache = {}
_poster_cache_lock = threading.Lock()
POSTER_CACHE_TTL = 24 * 3600
POSTER_CACHE_MAX = 128


def get_store():
    global _default_store
    if _default_store is None:
        with _store_lock:
            if _default_store is None:
                _default_store = rank_store.RankStore()
    return _default_store


def _b64encode(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _b64decode(value):
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _secret():
    return os.environ.get("TVSOURCE_ADMIN_SESSION_SECRET", "").encode()


def create_session():
    expires = int(time.time()) + SESSION_TTL
    secret = _secret()
    if not secret:
        raise RuntimeError("后台会话密钥未配置")
    signature = hmac.new(secret, str(expires).encode(), hashlib.sha256).digest()
    return "{}.{}".format(expires, _b64encode(signature))


def valid_session(token):
    try:
        expires_text, signature_text = token.split(".", 1)
        expires = int(expires_text)
        if expires < int(time.time()):
            return False
        expected = hmac.new(_secret(), expires_text.encode(), hashlib.sha256).digest()
        return hmac.compare_digest(_b64decode(signature_text), expected)
    except (ValueError, TypeError):
        return False


def csrf_for_session(token):
    return _b64encode(hmac.new(_secret(), ("csrf:" + token).encode(), hashlib.sha256).digest())


def client_ip_hash(handler):
    forwarded = handler.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    address = forwarded or handler.client_address[0]
    return hashlib.sha256((address + str(_secret())).encode()).hexdigest()[:24]


def login_allowed(ip_hash):
    now = time.time()
    with _login_lock:
        attempts = [stamp for stamp in _login_attempts.get(ip_hash, []) if now - stamp < LOGIN_WINDOW]
        _login_attempts[ip_hash] = attempts
        return len(attempts) < LOGIN_LIMIT


def record_login_failure(ip_hash):
    with _login_lock:
        _login_attempts.setdefault(ip_hash, []).append(time.time())


def clear_login_failures(ip_hash):
    with _login_lock:
        _login_attempts.pop(ip_hash, None)


def send_json(handler, status, payload, admin=False, extra_headers=None):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Robots-Tag", "noindex,nofollow")
    if admin:
        handler.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data: http: https:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
    for key, value in (extra_headers or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(body)


def send_html(handler, status, text, extra_headers=None):
    body = text.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Robots-Tag", "noindex,nofollow")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header(
        "Content-Security-Policy",
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data: http: https:; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    )
    for key, value in (extra_headers or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    handler.wfile.write(body)


def fetch_poster(url):
    if not rank_store.is_douban_poster_url(url):
        raise ValueError("仅支持豆瓣海报地址")
    headers = {
        "User-Agent": rank_sources.DOUBAN_HEADERS["User-Agent"],
        "Referer": "https://m.douban.com/",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    status, body, _, response_headers = common.http_request(
        url, timeout=10, headers=headers, allow_redirects=False
    )
    content_type = response_headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    if status != 200 or not content_type.startswith("image/") or not body:
        raise RuntimeError("海报上游响应异常")
    return content_type, body


def cached_poster(url):
    now = time.time()
    with _poster_cache_lock:
        cached = _poster_cache.get(url)
        if cached and now - cached[0] < POSTER_CACHE_TTL:
            _poster_cache[url] = (now, cached[1], cached[2])
            return cached[1], cached[2]
        _poster_cache.pop(url, None)
    content_type, body = fetch_poster(url)
    if len(body) <= 300 * 1024:
        with _poster_cache_lock:
            _poster_cache[url] = (now, content_type, body)
            while len(_poster_cache) > POSTER_CACHE_MAX:
                oldest = min(_poster_cache, key=lambda key: _poster_cache[key][0])
                _poster_cache.pop(oldest, None)
    return content_type, body


def send_poster(handler, url):
    try:
        content_type, body = cached_poster(url)
    except ValueError as exc:
        send_json(handler, 400, {"error": str(exc)})
        return
    except Exception as exc:
        handler.log_error("poster proxy: %s", type(exc).__name__)
        send_json(handler, 502, {"error": "海报暂时不可用"})
        return
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "public, max-age=86400")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(body)


def read_json(handler):
    try:
        length = int(handler.headers.get("Content-Length", "0"))
    except ValueError:
        raise ValueError("请求长度不正确")
    if length <= 0 or length > 1024 * 1024:
        raise ValueError("请求内容为空或过大")
    try:
        payload = json.loads(handler.rfile.read(length).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ValueError("请求必须是合法 JSON")
    if not isinstance(payload, dict):
        raise ValueError("请求格式不正确")
    return payload


def session_token(handler):
    cookie_header = handler.headers.get("Cookie", "")
    for part in cookie_header.split(";"):
        name, _, value = part.strip().partition("=")
        if name == SESSION_COOKIE and valid_session(value):
            return value
    return ""


def same_origin(handler):
    origin = handler.headers.get("Origin")
    if not origin:
        return True
    host = handler.headers.get("Host", "")
    return urllib.parse.urlsplit(origin).netloc == host


def external_base(handler):
    configured = os.environ.get("TVSOURCE_EXTERNAL_BASE", "").strip().rstrip("/")
    if configured:
        return configured
    forwarded = handler.headers.get("X-Forwarded-Proto", "http").split(",")[0].strip()
    scheme = forwarded if forwarded in ("http", "https") else "http"
    return scheme + "://" + (handler.headers.get("Host") or "127.0.0.1:8931")


def _vod_to_recommendation(item):
    return {
        "title": item.get("vod_name") or item.get("title") or "",
        "year": item.get("vod_year") or item.get("year") or "",
        "poster": item.get("vod_pic") or item.get("poster") or "",
        "remarks": item.get("vod_remarks") or item.get("remarks") or "",
        "description": item.get("vod_content") or item.get("description") or "",
        "source": item.get("source") or "rank",
        "source_ref": str(item.get("vod_id") or item.get("id") or item.get("source_ref") or ""),
        "source_snapshot": item,
    }


def _refresh_running():
    global _refresh_process
    with _refresh_lock:
        if _refresh_process is not None and _refresh_process.poll() is None:
            return True
        _refresh_process = None
        return False


def start_refresh(categories):
    global _refresh_process
    if _refresh_running():
        return False
    command = [sys.executable, "-B", os.path.join(rank_store.ROOT, "scripts", "rank_updater.py")]
    for category in categories:
        command.extend(["--category", category])
    with _refresh_lock:
        if _refresh_process is not None and _refresh_process.poll() is None:
            return False
        _refresh_process = subprocess.Popen(
            command,
            cwd=rank_store.ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    return True


LOGIN_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow"><title>榜单运营登录</title><style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#101418;color:#eef2f6;font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif}form{width:min(380px,calc(100% - 40px));padding:30px;border:1px solid #2a333d;border-radius:18px;background:#171e25;box-shadow:0 24px 70px #0006}h1{margin:0 0 6px;font-size:24px}p{margin:0 0 22px;color:#9aa8b6}label{display:block;margin:16px 0 7px;font-size:14px;color:#b8c4cf}input{box-sizing:border-box;width:100%;padding:12px 13px;border:1px solid #35414d;border-radius:10px;background:#0f151b;color:#fff;font-size:16px}button{width:100%;margin-top:22px;padding:12px;border:0;border-radius:10px;background:#3b82f6;color:#fff;font-weight:700;font-size:16px;cursor:pointer}button:disabled{opacity:.6}.error{min-height:24px;margin-top:12px;color:#fb7185;font-size:14px}
</style></head><body><form id="login"><h1>自制榜单运营</h1><p>请输入管理密码</p><label for="password">管理密码</label><input id="password" type="password" autocomplete="current-password" required autofocus><button id="submit">登录</button><div class="error" id="error"></div></form><script>
document.getElementById('login').addEventListener('submit',async event=>{event.preventDefault();const button=document.getElementById('submit');const error=document.getElementById('error');button.disabled=true;error.textContent='';try{const response=await fetch('api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:document.getElementById('password').value})});const data=await response.json();if(!response.ok)throw new Error(data.error||'登录失败');location.reload()}catch(ex){error.textContent=ex.message;button.disabled=false}});
</script></body></html>"""


ADMIN_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow"><title>自制榜单运营后台</title><style>
:root{color-scheme:dark;--bg:#10151b;--panel:#182029;--line:#2b3743;--text:#edf3f8;--muted:#98a8b8;--blue:#3b82f6;--green:#22c55e;--red:#fb7185;--amber:#f59e0b}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif}header{position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:16px;padding:15px 24px;border-bottom:1px solid var(--line);background:#111820f5;backdrop-filter:blur(12px)}header h1{margin:0;font-size:19px}header .spacer{flex:1}button,input,select,textarea{font:inherit}button{padding:8px 13px;border:1px solid #3a4857;border-radius:8px;background:#222d38;color:var(--text);cursor:pointer}button:hover{border-color:#5b6d80}button.primary{border-color:#2563eb;background:#2563eb;color:white}button.danger{color:#fecdd3;border-color:#7f1d1d;background:#3b171c}button.small{padding:5px 9px;font-size:12px}button:disabled{opacity:.45;cursor:not-allowed}input,select,textarea{width:100%;padding:10px 11px;border:1px solid #35424f;border-radius:8px;background:#0e141a;color:var(--text)}textarea{min-height:86px;resize:vertical}main{max-width:1240px;margin:0 auto;padding:24px}.tabs{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:20px}.tabs button.active{border-color:#3b82f6;background:#1d3a63}.panel{padding:20px;border:1px solid var(--line);border-radius:14px;background:var(--panel)}.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:18px}.toolbar input{max-width:320px}.toolbar select{width:auto}.toolbar .spacer{flex:1}.muted{color:var(--muted)}.error{color:var(--red);white-space:pre-wrap}.notice{color:#86efac}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:12px}.card{display:grid;grid-template-columns:64px 1fr;gap:13px;padding:13px;border:1px solid var(--line);border-radius:12px;background:#131b23}.poster{width:64px;height:88px;object-fit:cover;border-radius:7px;background:#26323d}.card h3{margin:0 0 4px;font-size:15px}.meta{color:var(--muted);font-size:12px;min-height:18px}.actions{grid-column:1/-1;display:flex;gap:7px;flex-wrap:wrap;padding-top:10px;border-top:1px solid #26323d}.rank{display:inline-block;min-width:28px;color:#fbbf24;font-weight:800}.group{margin-bottom:24px}.group h2{font-size:16px;margin:0 0 12px}.status-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px}.status{padding:15px;border:1px solid var(--line);border-radius:10px;background:#121a22}.status b{display:block;margin-bottom:7px}.status .ok{color:var(--green)}.status .degraded,.status .stale,.status .missing{color:var(--amber)}dialog{width:min(620px,calc(100% - 30px));max-height:90vh;padding:0;border:1px solid #3b4a59;border-radius:16px;background:var(--panel);color:var(--text)}dialog::backdrop{background:#000a}.dialog-head{display:flex;align-items:center;padding:17px 20px;border-bottom:1px solid var(--line)}.dialog-head h2{flex:1;margin:0;font-size:18px}.dialog-body{display:grid;gap:13px;padding:20px}.field label{display:block;margin-bottom:5px;color:#bac7d3;font-size:13px}.check{display:flex;align-items:center;gap:8px}.check input{width:auto}.dialog-foot{display:flex;justify-content:flex-end;gap:10px;padding:15px 20px;border-top:1px solid var(--line)}.empty{padding:40px;text-align:center;color:var(--muted)}@media(max-width:640px){header{padding:12px 15px}main{padding:15px}.grid{grid-template-columns:1fr}.toolbar input{max-width:none}}
</style></head><body>
<header><h1>自制榜单运营</h1><span class="muted" id="generated"></span><span class="spacer"></span><button id="exportBtn">导出推荐</button><button id="logoutBtn">退出</button></header>
<main><div class="tabs"><button data-tab="personal" class="active">个人推荐</button><button data-tab="catalog">从榜单添加</button><button data-tab="search">跨站搜索</button><button data-tab="status">采集状态</button></div>
<div id="message" class="error"></div><section id="content"></section></main>
<dialog id="editDialog"><div class="dialog-head"><h2 id="dialogTitle">编辑推荐</h2><button id="closeDialog">关闭</button></div><form id="editForm"><div class="dialog-body">
<input type="hidden" id="recId"><div class="field"><label>片名（同时作为 TV 搜索词）</label><input id="title" required maxlength="120"></div>
<div style="display:grid;grid-template-columns:120px 1fr;gap:12px"><div class="field"><label>年份</label><input id="year" maxlength="16"></div><div class="field"><label>卡片备注</label><input id="remarks" maxlength="100" placeholder="例如：编辑推荐 / 全24集"></div></div>
<div class="field"><label>海报地址</label><input id="poster" type="url" placeholder="https://..."></div><div class="field"><label>简介 / 推荐理由</label><textarea id="description" maxlength="3000"></textarea></div>
<label class="check"><input id="enabled" type="checkbox" checked> 在个人推荐中显示</label><label class="check" id="topWrap"><input id="top" type="checkbox"> 添加后置顶</label>
</div><div class="dialog-foot"><button type="button" id="cancelEdit">取消</button><button class="primary" type="submit">保存并发布</button></div></form></dialog>
<script>
const CSRF=__CSRF__;const API='api/';let currentTab='personal';let recommendations=[];let categories=[];
const $=id=>document.getElementById(id);const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const poster=url=>/^(https?:\/\/|\/(?!\/))/i.test(url||'')?esc(url):'';
function message(text,ok=false){$('message').className=ok?'notice':'error';$('message').textContent=text||'';if(text)setTimeout(()=>{if($('message').textContent===text)$('message').textContent=''},6000)}
async function request(path,options={}){const opts={...options,headers:{'Content-Type':'application/json',...(options.headers||{})}};if(options.method&&options.method!=='GET')opts.headers['X-CSRF-Token']=CSRF;const response=await fetch(API+path,opts);if(response.status===401){location.reload();throw new Error('登录已过期')}const data=await response.json().catch(()=>({}));if(!response.ok)throw new Error(data.error||data.msg||'请求失败');return data}
function card(item,mode='recommend'){const id=item.id??item.vod_id;const title=item.title||item.vod_name;const year=item.year||item.vod_year||'';const remarks=item.remarks||item.vod_remarks||'';const pic=item.poster||item.vod_pic||'';let actions='';if(mode==='recommend'){actions=`<button class="small" onclick="moveRec(${item.id},-1)">上移</button><button class="small" onclick="moveRec(${item.id},1)">下移</button><button class="small" onclick="topRec(${item.id})">置顶</button><button class="small" onclick='editRec(${JSON.stringify(item).replace(/'/g,'&#39;')})'>编辑</button><button class="small" onclick="toggleRec(${item.id},${item.enabled?0:1})">${item.enabled?'停用':'启用'}</button><button class="small danger" onclick="deleteRec(${item.id})">删除</button>`}else{actions=`<button class="small primary" onclick='addFrom(${JSON.stringify({title:item.vod_name||item.title,year:item.vod_year||item.year,poster:item.vod_pic||item.poster,remarks:item.vod_remarks||item.remarks,description:item.vod_content||item.description,source:item.source||mode,source_ref:item.vod_id||item.id}).replace(/'/g,'&#39;')})'>加入推荐</button>`}
return `<article class="card"><img class="poster" src="${poster(pic)}" alt="" loading="lazy" onerror="this.style.visibility='hidden'"><div><h3>${item.rank?`<span class="rank">${item.rank}</span>`:''}${esc(title)}</h3><div class="meta">${esc([year,remarks,item.source_site_name].filter(Boolean).join(' · '))}</div><div class="meta">${item.enabled===0?'已停用':''}</div></div><div class="actions">${actions}</div></article>`}
async function loadPersonal(){const data=await request('recommendations?page_size=200');recommendations=data.list;$('content').innerHTML=`<div class="panel"><div class="toolbar"><button class="primary" onclick="openCreate()">手工新增</button><input id="recFilter" placeholder="筛选已添加片名" oninput="filterRecs()"><span class="spacer"></span><span class="muted">共 ${data.total} 条，TV 每页 30 条</span></div><div id="recGrid" class="grid"></div></div>`;filterRecs()}
function filterRecs(){const keyword=($('recFilter')?.value||'').trim().toLowerCase();const list=recommendations.filter(item=>!keyword||item.title.toLowerCase().includes(keyword));$('recGrid').innerHTML=list.length?list.map(item=>card(item)).join(''):'<div class="empty">还没有推荐内容，点击“手工新增”或从榜单添加</div>'}
async function moveRec(id,direction){const index=recommendations.findIndex(item=>item.id===id);const target=index+direction;if(index<0||target<0||target>=recommendations.length)return;const ordered=recommendations.map(item=>item.id);[ordered[index],ordered[target]]=[ordered[target],ordered[index]];try{await request('recommendations/reorder',{method:'POST',body:JSON.stringify({ordered_ids:ordered})});await loadPersonal()}catch(ex){message(ex.message)}}
async function topRec(id){const ordered=[id,...recommendations.filter(item=>item.id!==id).map(item=>item.id)];try{await request('recommendations/reorder',{method:'POST',body:JSON.stringify({ordered_ids:ordered})});await loadPersonal()}catch(ex){message(ex.message)}}
async function toggleRec(id,enabled){try{await request(`recommendations/${id}/toggle`,{method:'POST',body:JSON.stringify({enabled:!!enabled})});await loadPersonal()}catch(ex){message(ex.message)}}
async function deleteRec(id){if(!confirm('确定删除这条推荐？删除后 TV 立即不再显示。'))return;try{await request(`recommendations/${id}/delete`,{method:'POST',body:'{}'});await loadPersonal();message('已删除并发布',true)}catch(ex){message(ex.message)}}
function openCreate(item){item=item||{};$('dialogTitle').textContent=item.id?'编辑推荐':'新增推荐';$('recId').value=item.id||'';$('title').value=item.title||'';$('year').value=item.year||'';$('poster').value=item.poster||'';$('remarks').value=item.remarks||'';$('description').value=item.description||'';$('enabled').checked=item.enabled!==0;$('top').checked=false;$('topWrap').style.display=item.id?'none':'flex';$('editDialog').showModal()}
function editRec(item){openCreate(item)}
function addFrom(item){openCreate({...item,enabled:1});$('dialogTitle').textContent='加入个人推荐'}
$('editForm').addEventListener('submit',async event=>{event.preventDefault();const id=$('recId').value;const payload={title:$('title').value,year:$('year').value,poster:$('poster').value,remarks:$('remarks').value,description:$('description').value,enabled:$('enabled').checked,top:$('top').checked};try{if(id)await request(`recommendations/${id}`,{method:'POST',body:JSON.stringify(payload)});else await request('recommendations',{method:'POST',body:JSON.stringify(payload)});$('editDialog').close();message('已保存并发布',true);if(currentTab==='personal')await loadPersonal()}catch(ex){message(ex.message)}});
async function loadCatalog(){if(!categories.length){const data=await request('catalog');categories=data.class}const category=window.catalogCategory||'rank_total';$('content').innerHTML=`<div class="panel"><div class="toolbar"><select id="catSelect">${categories.map(item=>`<option value="${item.type_id}" ${item.type_id===category?'selected':''}>${esc(item.type_name)}</option>`).join('')}</select><input id="catalogFilter" placeholder="筛选当前榜单" oninput="filterCatalog()"><button class="primary" onclick="loadCatalog(true)">刷新榜单数据</button></div><div id="catalogGrid" class="grid"><div class="empty">加载中…</div></div></div>`;$('catSelect').onchange=()=>{window.catalogCategory=$('catSelect').value;loadCatalog(true)};await fetchCatalog()}
let catalogItems=[];async function fetchCatalog(){const category=$('catSelect')?.value||'rank_total';const data=await request(`catalog?category=${category}&page_size=100`);catalogItems=data.list;filterCatalog()}
function filterCatalog(){const keyword=($('catalogFilter')?.value||'').trim().toLowerCase();const list=catalogItems.filter(item=>!keyword||item.vod_name.toLowerCase().includes(keyword));$('catalogGrid').innerHTML=list.length?list.map(item=>card(item,'auto')).join(''):'<div class="empty">该分类暂无数据，可先运行采集或查看采集状态</div>'}
async function loadSearch(){$('content').innerHTML=`<div class="panel"><div class="toolbar"><input id="searchKeyword" placeholder="输入片名，搜索 CMS 与 Sopan" style="max-width:420px"><label class="check"><input id="includePan" type="checkbox" checked> 含 Sopan</label><button class="primary" id="searchBtn">搜索</button><span class="muted">用于辅助添加；玩偶哥哥在 TV 本地搜索，不经过服务器</span></div><div id="searchResults"><div class="empty">输入片名后查找可添加的资源</div></div></div>`;$('searchBtn').onclick=doSearch;$('searchKeyword').onkeydown=event=>{if(event.key==='Enter')doSearch()}}
async function doSearch(){const keyword=$('searchKeyword').value.trim();if(!keyword)return;$('searchBtn').disabled=true;$('searchResults').innerHTML='<div class="empty">正在并发搜索可搜索站点，最多约 8 秒…</div>';try{const groups=await request(`search?wd=${encodeURIComponent(keyword)}&pan=${$('includePan').checked?1:0}`);$('searchResults').innerHTML=groups.length?groups.map(group=>`<section class="group"><h2>${esc(group.name)} <span class="muted">${group.error?'暂时失败：'+esc(group.error):group.items.length+' 条'}</span></h2><div class="grid">${group.items.map(item=>card(item,'search')).join('')||'<div class="muted">无结果</div>'}</div></section>`).join(''):'<div class="empty">没有可搜索的 CMS 站点</div>'}catch(ex){$('searchResults').innerHTML=`<div class="error">${esc(ex.message)}</div>`}finally{$('searchBtn').disabled=false}}
async function loadStatus(){const data=await request('providers/status');$('generated').textContent='发布于 '+(data.generated_at||'');$('content').innerHTML=`<div class="panel"><div class="toolbar"><button class="primary" onclick="refreshProviders()">手动刷新全部自动榜单</button><span class="muted">采集失败会保留上次数据；后台刷新在后台执行，请稍后重新进入本页</span></div><div class="status-grid">${Object.entries(data.categories).map(([id,item])=>`<div class="status"><b>${esc(item.name)}</b><div class="${esc(item.freshness)}">${esc(item.freshness)} · ${item.item_count||0} 条</div><div class="meta">来源：${esc(item.source||'-')}</div><div class="meta">成功：${esc(item.last_success_at||'尚未成功')}</div>${item.last_error?`<div class="error">${esc(item.last_error)}</div>`:''}</div>`).join('')}</div></div>`}
async function refreshProviders(){try{await request('providers/refresh',{method:'POST',body:'{}'});message('采集任务已启动，约 1 分钟后刷新查看',true)}catch(ex){message(ex.message)}}
async function switchTab(tab){currentTab=tab;document.querySelectorAll('.tabs button').forEach(button=>button.classList.toggle('active',button.dataset.tab===tab));$('message').textContent='';try{if(tab==='personal')await loadPersonal();if(tab==='catalog')await loadCatalog();if(tab==='search')await loadSearch();if(tab==='status')await loadStatus()}catch(ex){message(ex.message)}}
document.querySelectorAll('.tabs button').forEach(button=>button.onclick=()=>switchTab(button.dataset.tab));$('logoutBtn').onclick=async()=>{await request('logout',{method:'POST',body:'{}'});location.reload()};$('exportBtn').onclick=()=>{location.href=API+'recommendations/export'};$('closeDialog').onclick=()=>$('editDialog').close();$('cancelEdit').onclick=()=>$('editDialog').close();
loadPersonal().catch(ex=>message(ex.message));
</script></body></html>"""


def handle_rank(handler):
    parsed = urllib.parse.urlsplit(handler.path)
    path = parsed.path.rstrip("/") or "/"
    query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
    method = handler.command
    if path == "/rank/poster" and method in ("GET", "HEAD"):
        send_poster(handler, query.get("url", [""])[0])
        return True

    store = get_store()

    if path in ("/rank/cms", "/rank/health") and method in ("GET", "HEAD"):
        if path == "/rank/health":
            send_json(handler, 200, store.health())
            return True
        try:
            page = int(query.get("pg", ["1"])[0])
        except ValueError:
            page = 1
        category = query.get("t", [""])[0]
        payload = store.cms_payload(category, page, query.get("ac", ["detail"])[0])
        send_json(handler, 200, payload)
        return True

    if path in ("/admin/rank", "/admin/rank/index.html") and method == "GET":
        token = session_token(handler)
        if not token:
            send_html(handler, 200, LOGIN_HTML)
        else:
            csrf = json.dumps(csrf_for_session(token))
            send_html(handler, 200, ADMIN_HTML.replace("__CSRF__", csrf))
        return True

    if not path.startswith("/admin/rank/api/"):
        return False

    api_path = path[len("/admin/rank/api/"):]
    ip_hash = client_ip_hash(handler)

    if api_path == "login" and method == "POST":
        if not same_origin(handler):
            send_json(handler, 403, {"error": "请求来源不正确"}, admin=True)
            return True
        if not login_allowed(ip_hash):
            send_json(handler, 429, {"error": "失败次数过多，请 10 分钟后再试"}, admin=True)
            return True
        try:
            data = read_json(handler)
            password = str(data.get("password") or "")
            encoded = os.environ.get("TVSOURCE_ADMIN_PASSWORD_HASH", "")
            if not encoded or not rank_store.verify_password(password, encoded):
                record_login_failure(ip_hash)
                send_json(handler, 401, {"error": "密码错误或后台未配置"}, admin=True)
                return True
            token = create_session()
            clear_login_failures(ip_hash)
            secure = "Secure" if handler.headers.get("X-Forwarded-Proto", "").split(",")[0] == "https" else ""
            cookie = "{}={}; Path=/; HttpOnly; SameSite=Strict; Max-Age={}; {}".format(
                SESSION_COOKIE, token, SESSION_TTL, secure
            )
            send_json(handler, 200, {"ok": True}, admin=True, extra_headers={"Set-Cookie": cookie})
        except ValueError as exc:
            send_json(handler, 400, {"error": str(exc)}, admin=True)
        return True

    token = session_token(handler)
    if not token:
        send_json(handler, 401, {"error": "请先登录"}, admin=True)
        return True
    if method == "POST":
        if not same_origin(handler):
            send_json(handler, 403, {"error": "请求来源不正确"}, admin=True)
            return True
        supplied_csrf = handler.headers.get("X-CSRF-Token", "")
        if not supplied_csrf or not hmac.compare_digest(supplied_csrf, csrf_for_session(token)):
            send_json(handler, 403, {"error": "页面已过期，请刷新后重试"}, admin=True)
            return True

    try:
        if api_path == "session" and method == "GET":
            send_json(handler, 200, {"ok": True, "csrf": csrf_for_session(token)}, admin=True)
            return True
        if api_path == "logout" and method == "POST":
            cookie = "{}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0".format(SESSION_COOKIE)
            send_json(handler, 200, {"ok": True}, admin=True, extra_headers={"Set-Cookie": cookie})
            return True
        if api_path == "recommendations" and method == "GET":
            result = store.recommendations(
                keyword=query.get("wd", [""])[0],
                enabled=query.get("enabled", ["all"])[0],
                page=query.get("page", ["1"])[0],
                page_size=query.get("page_size", ["100"])[0],
            )
            send_json(handler, 200, result, admin=True)
            return True
        if api_path == "recommendations" and method == "POST":
            result = store.add_recommendation(read_json(handler), ip_hash)
            send_json(handler, 201, result, admin=True)
            return True
        if api_path == "recommendations/export" and method == "GET":
            send_json(
                handler,
                200,
                store.export_recommendations(),
                admin=True,
                extra_headers={"Content-Disposition": 'attachment; filename="tvsource-recommendations.json"'},
            )
            return True
        if api_path == "recommendations/reorder" and method == "POST":
            data = read_json(handler)
            store.reorder_recommendations(data.get("ordered_ids") or [], ip_hash)
            send_json(handler, 200, {"ok": True}, admin=True)
            return True

        match = re.fullmatch(r"recommendations/(\d+)(?:/(delete|toggle))?", api_path)
        if match:
            recommendation_id = int(match.group(1))
            action = match.group(2)
            if action == "delete" and method == "POST":
                store.delete_recommendation(recommendation_id, ip_hash)
                send_json(handler, 200, {"ok": True}, admin=True)
                return True
            if action == "toggle" and method == "POST":
                data = read_json(handler)
                current = store.get_recommendation(recommendation_id)
                enabled = data.get("enabled", not bool(current["enabled"]))
                result = store.update_recommendation(recommendation_id, {"enabled": bool(enabled)}, ip_hash)
                send_json(handler, 200, result, admin=True)
                return True
            if not action and method == "GET":
                send_json(handler, 200, store.get_recommendation(recommendation_id), admin=True)
                return True
            if not action and method == "POST":
                result = store.update_recommendation(recommendation_id, read_json(handler), ip_hash)
                send_json(handler, 200, result, admin=True)
                return True

        if api_path == "catalog" and method == "GET":
            category = query.get("category", ["rank_total"])[0]
            if category not in rank_store.CATEGORY_IDS:
                raise ValueError("未知榜单分类")
            snapshot = store.snapshot()
            items = snapshot.get("categories", {}).get(category) or []
            categories = [item for item in snapshot.get("class") or [] if item.get("type_id") != "rank_personal"]
            keyword = query.get("wd", [""])[0].strip().casefold()
            if keyword:
                items = [item for item in items if keyword in item.get("vod_name", "").casefold()]
            page_size = min(200, max(1, int(query.get("page_size", ["100"])[0])))
            send_json(
                handler,
                200,
                {"class": categories, "total": len(items), "list": items[:page_size]},
                admin=True,
            )
            return True
        if api_path == "search" and method == "GET":
            keyword = query.get("wd", [""])[0]
            groups = rank_sources.search_cms(keyword)
            if query.get("pan", ["0"])[0] in ("1", "true", "yes"):
                try:
                    import pan_adapter

                    base = external_base(handler)
                    payload = pan_adapter.search(keyword, 1, base, "quark")
                    pan_items = [_vod_to_recommendation(item) for item in payload.get("list", [])[:8]]
                    groups.append({"key": "pan_sopan", "name": "Sopan 网盘", "items": pan_items, "error": ""})
                except Exception as exc:
                    groups.append({"key": "pan_sopan", "name": "Sopan 网盘", "items": [], "error": type(exc).__name__})
            send_json(handler, 200, groups, admin=True)
            return True
        if api_path == "providers/status" and method == "GET":
            health = store.health()
            state = store.load_state()
            for category, record in (state.get("categories") or {}).items():
                if category in health["categories"]:
                    health["categories"][category]["last_error"] = record.get("last_error", "")
                    health["categories"][category]["last_warning"] = record.get("last_warning", "")
                    health["categories"][category]["fetched_at"] = record.get("fetched_at")
            health["refreshing"] = _refresh_running()
            send_json(handler, 200, health, admin=True)
            return True
        if api_path == "providers/refresh" and method == "POST":
            data = read_json(handler) if handler.headers.get("Content-Length", "0") != "0" else {}
            categories = data.get("categories") or rank_store.AUTOMATIC_IDS
            if any(category not in rank_store.AUTOMATIC_IDS for category in categories):
                raise ValueError("包含未知榜单分类")
            if not start_refresh(categories):
                send_json(handler, 409, {"error": "已有采集任务正在运行"}, admin=True)
                return True
            send_json(handler, 202, {"ok": True}, admin=True)
            return True
        if api_path == "audit-logs" and method == "GET":
            send_json(handler, 200, store.audit_logs(), admin=True)
            return True
        send_json(handler, 404, {"error": "接口不存在"}, admin=True)
    except KeyError as exc:
        send_json(handler, 404, {"error": str(exc)}, admin=True)
    except ValueError as exc:
        send_json(handler, 400, {"error": str(exc)}, admin=True)
    except Exception as exc:
        handler.log_error("rank admin error: %s", type(exc).__name__)
        send_json(handler, 500, {"error": "操作失败，请查看服务日志"}, admin=True)
    return True
