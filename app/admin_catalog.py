import hashlib
import hmac
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.resto_client import RestoClient, RestoAPIError
from app.delivery_client import DeliveryClient, DeliveryAPIError

router = APIRouter()
SESSION_COOKIE = "9bar_admin_session"
SESSION_TTL = 12 * 60 * 60


def _db_path() -> Path:
    # Set ADMIN_DB_PATH to a file on the persistent Bothost volume.
    return Path(os.getenv("ADMIN_DB_PATH", "./data/9bar_admin.sqlite3"))


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("""
        CREATE TABLE IF NOT EXISTS product_visibility (
            product_uuid TEXT PRIMARY KEY,
            visible INTEGER NOT NULL DEFAULT 0
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS category_visibility (
            category_uuid TEXT PRIMARY KEY,
            visible INTEGER NOT NULL DEFAULT 1
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS category_order (
            category_uuid TEXT PRIMARY KEY,
            position INTEGER NOT NULL
        )
    """)
    db.commit()
    return db


def _session_secret() -> bytes:
    secret = os.getenv("ADMIN_SESSION_SECRET") or settings.app_secret
    if not secret:
        raise HTTPException(
            status_code=503,
            detail="Настройте ADMIN_SESSION_SECRET в переменных окружения Bothost",
        )
    return secret.encode("utf-8")


def _make_session() -> str:
    expires = str(int(time.time()) + SESSION_TTL)
    signature = hmac.new(_session_secret(), expires.encode(), hashlib.sha256).hexdigest()
    return f"{expires}.{signature}"


def _valid_session(request: Request) -> bool:
    value = request.cookies.get(SESSION_COOKIE, "")
    try:
        expires, signature = value.split(".", 1)
        if int(expires) < int(time.time()):
            return False
        expected = hmac.new(
            _session_secret(), expires.encode(), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(signature, expected)
    except (ValueError, HTTPException):
        return False


def _require_admin(request: Request) -> None:
    if not _valid_session(request):
        raise HTTPException(status_code=401, detail="Требуется вход администратора")
def _delivery_client():
    try:
        return DeliveryClient()
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc)
        )


@router.get("/admin/api/delivery/stores")
async def delivery_stores(request: Request):
    _require_admin(request)

    try:
        return await _delivery_client().stores()
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


@router.get("/admin/api/delivery/menu")
async def delivery_menu(request: Request):
    _require_admin(request)

    if not settings.delivery_store_uuid:
        raise HTTPException(
            status_code=503,
            detail="DELIVERY_STORE_UUID не настроен"
        )

    try:
        return await _delivery_client().menu(
            settings.delivery_store_uuid
        )
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


@router.get("/admin/api/delivery/groups")
async def delivery_groups(request: Request):
    _require_admin(request)

    if not settings.delivery_store_uuid:
        raise HTTPException(
            status_code=503,
            detail="DELIVERY_STORE_UUID не настроен"
        )

    try:
        return await _delivery_client().groups(
            settings.delivery_store_uuid
        )
    except DeliveryAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )

class LoginBody(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class CatalogSettingsBody(BaseModel):
    visible_products: list[str]
    hidden_categories: list[str] = []
    category_order: list[str] = []


def _category_ids(item: dict[str, Any]) -> list[str]:
    result = []
    parent = item.get("parentUuid")
    if parent:
        result.append(str(parent))
    parents = item.get("parents") or []
    if isinstance(parents, list):
        for value in parents:
            if isinstance(value, dict):
                value = value.get("uuid") or value.get("id")
            if value:
                value = str(value)
                if value not in result:
                    result.append(value)
    return result


def _catalog_groups(raw: list[dict[str, Any]]) -> tuple[list[dict], list[dict]]:
    groups = [x for x in raw if x.get("group") is True]
    products = [
        x for x in raw
        if x.get("group") is not True
        and x.get("uuid")
        and x.get("allowToSell") is not False
        and x.get("isUnavailable") is not True
    ]
    group_ids = {str(x.get("uuid")) for x in groups}
    buckets: dict[str, list[dict]] = {gid: [] for gid in group_ids}
    for product in products:
        candidates = _category_ids(product)
        category_id = next((x for x in reversed(candidates) if x in group_ids), None)
        if category_id:
            buckets[category_id].append(product)

    categories = []
    for group in groups:
        gid = str(group.get("uuid"))
        categories.append({
            "uuid": gid,
            "name": group.get("name") or group.get("fullname") or "Категория",
            "products": [
                {
                    "uuid": str(p.get("uuid")),
                    "name": p.get("name") or p.get("fullname") or "Без названия",
                    "fullname": p.get("fullname") or p.get("name") or "",
                    "price": p.get("price"),
                    "measure_name": p.get("measure_name"),
                }
                for p in buckets.get(gid, [])
            ],
        })

    # Products without a recognized parent category remain manageable.
    assigned = {p["uuid"] for c in categories for p in c["products"]}
    uncategorized = [
        {
            "uuid": str(p.get("uuid")),
            "name": p.get("name") or p.get("fullname") or "Без названия",
            "fullname": p.get("fullname") or p.get("name") or "",
            "price": p.get("price"),
            "measure_name": p.get("measure_name"),
        }
        for p in products if str(p.get("uuid")) not in assigned
    ]
    if uncategorized:
        categories.append({
            "uuid": "__uncategorized__",
            "name": "Без категории",
            "products": uncategorized,
        })
    return categories, products


def _load_settings() -> tuple[set[str], set[str], dict[str, int]]:
    with _connect() as db:
        visible_products = {
            row["product_uuid"] for row in
            db.execute("SELECT product_uuid FROM product_visibility WHERE visible=1")
        }
        hidden_categories = {
            row["category_uuid"] for row in
            db.execute("SELECT category_uuid FROM category_visibility WHERE visible=0")
        }
        order = {
            row["category_uuid"]: row["position"] for row in
            db.execute("SELECT category_uuid, position FROM category_order")
        }
    return visible_products, hidden_categories, order


@router.get("/admin", response_class=HTMLResponse)
async def admin_page():
    return HTMLResponse(ADMIN_HTML)


@router.post("/admin/api/login")
async def admin_login(body: LoginBody, response: Response):
    configured = os.getenv("ADMIN_PASSWORD", "")
    if not configured:
        raise HTTPException(
            status_code=503,
            detail="Настройте ADMIN_PASSWORD в переменных окружения Bothost",
        )
    if not hmac.compare_digest(body.password, configured):
        raise HTTPException(status_code=401, detail="Неверный пароль")
    response.set_cookie(
        SESSION_COOKIE,
        _make_session(),
        max_age=SESSION_TTL,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/admin",
    )
    return {"ok": True}


@router.post("/admin/api/logout")
async def admin_logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/admin")
    return {"ok": True}


@router.get("/admin/api/catalog")
async def admin_catalog(request: Request):
    _require_admin(request)
    if not settings.store_uuid:
        raise HTTPException(status_code=503, detail="RESTO_STORE_UUID не настроен")
    try:
        raw = await RestoClient().menu(settings.store_uuid)
    except RestoAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    categories, _ = _catalog_groups(raw or [])
    visible_products, hidden_categories, order = _load_settings()

    for category in categories:
        category["visible"] = category["uuid"] not in hidden_categories
        category["products"] = [
            {**p, "visible": p["uuid"] in visible_products}
            for p in category["products"]
        ]
    categories.sort(key=lambda c: (order.get(c["uuid"], 10**9), c["name"].casefold()))
    return {"categories": categories}


@router.put("/admin/api/catalog")
async def save_catalog_settings(body: CatalogSettingsBody, request: Request):
    _require_admin(request)
    with _connect() as db:
        db.execute("DELETE FROM product_visibility")
        db.executemany(
            "INSERT INTO product_visibility(product_uuid, visible) VALUES (?, 1)",
            [(str(uuid),) for uuid in set(body.visible_products)],
        )
        db.execute("DELETE FROM category_visibility")
        db.executemany(
            "INSERT INTO category_visibility(category_uuid, visible) VALUES (?, 0)",
            [(str(uuid),) for uuid in set(body.hidden_categories)],
        )
        db.execute("DELETE FROM category_order")
        db.executemany(
            "INSERT INTO category_order(category_uuid, position) VALUES (?, ?)",
            [(str(uuid), i) for i, uuid in enumerate(body.category_order)],
        )
        db.commit()
    return {"ok": True}


def filter_public_catalog(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Only explicitly selected products are returned to the customer Mini App."""
    visible_products, hidden_categories, _ = _load_settings()
    if not visible_products:
        return []

    groups = {str(x.get("uuid")): x for x in raw if x.get("group") is True}
    visible_category_ids: set[str] = set()
    visible_items = []

    for item in raw:
        if item.get("group") is True:
            continue
        uuid = str(item.get("uuid") or "")
        if not uuid or uuid not in visible_products:
            continue
        if item.get("allowToSell") is False or item.get("isUnavailable") is True:
            continue
        category_path = _category_ids(item)
        if any(cid in hidden_categories for cid in category_path):
            continue
        visible_items.append(item)
        visible_category_ids.update(cid for cid in category_path if cid in groups)

    # Keep only categories that contain selected products.
    result = []
    for item in raw:
        if item.get("group") is True:
            if str(item.get("uuid")) in visible_category_ids:
                result.append(item)
        elif item in visible_items:
            result.append(item)
    return result


ADMIN_HTML = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>9Bar — управление каталогом</title>
<style>
:root{font-family:Arial,sans-serif;color:#171717;background:#f5f5f5}
*{box-sizing:border-box}body{margin:0;padding:20px}
.wrap{max-width:850px;margin:auto}.card{background:#fff;border:1px solid #ddd;border-radius:12px;padding:18px;margin:12px 0}
h1{font-size:24px;margin:4px 0 16px}h2{font-size:18px;margin:0}
input,button{font:inherit}input[type=password],input[type=search]{width:100%;padding:12px;border:1px solid #bbb;border-radius:8px;margin:8px 0}
button{border:0;border-radius:8px;padding:10px 14px;background:#171717;color:white;cursor:pointer}
button.secondary{background:#e9e9e9;color:#171717}button:disabled{opacity:.5}
.row{display:flex;align-items:center;gap:10px}.row .grow{flex:1}
.category{border:1px solid #ddd;border-radius:10px;margin:12px 0;background:white;overflow:hidden}
.cathead{padding:14px;background:#eee;display:flex;align-items:center;gap:10px}
.products{padding:4px 14px}.product{display:flex;gap:12px;align-items:center;padding:12px 0;border-bottom:1px solid #eee}
.product:last-child{border:0}.product .name{flex:1}.muted{color:#666;font-size:13px}
.actions{display:flex;gap:8px;flex-wrap:wrap}.status{margin:10px 0;color:#176b32;min-height:20px}
.hidden{display:none!important}.price{white-space:nowrap}
@media(max-width:520px){body{padding:10px}.cathead{flex-wrap:wrap}.product{align-items:flex-start}.price{font-size:13px}}
</style>
</head>
<body><div class="wrap">
<h1>9Bar — управление каталогом</h1>
<section id="login" class="card">
<h2>Вход администратора</h2>
<form id="loginForm"><input id="password" type="password" placeholder="Пароль администратора" autocomplete="current-password" required><button>Войти</button></form>
<div id="loginError" class="status"></div>
</section>
<section id="panel" class="hidden">
<div class="card row"><div class="grow"><b>Каталог</b><div class="muted">Отметь товары, которые должны отображаться покупателям.</div></div><button class="secondary" id="reload">Обновить</button><button class="secondary" id="logout">Выйти</button></div>
<div class="card"><input id="search" type="search" placeholder="Поиск по товарам и категориям"><div class="actions"><button id="save">Сохранить настройки</button></div><div id="status" class="status"></div></div>
<div id="categories"></div>
</section></div>
<script>
let catalog=[];
const $=id=>document.getElementById(id);
async function api(url,opts={}) {
 const r=await fetch(url,{credentials:'same-origin',headers:{'Content-Type':'application/json',...(opts.headers||{})},...opts});
 let data={};try{data=await r.json()}catch{}
 if(!r.ok) throw new Error(data.detail||('Ошибка HTTP '+r.status));
 return data;
}
function showPanel(on){$('login').classList.toggle('hidden',on);$('panel').classList.toggle('hidden',!on);}
async function load(){
 $('status').textContent='Загружаю каталог…';
 const data=await api('/admin/api/catalog');catalog=data.categories||[];render();$('status').textContent='';
}
function render(){
 const query=$('search').value.trim().toLowerCase();
 const host=$('categories');host.innerHTML='';
 catalog.forEach((cat,index)=>{
   const products=cat.products.filter(p=>(cat.name+' '+p.name+' '+p.fullname).toLowerCase().includes(query));
   if(query && !products.length && !cat.name.toLowerCase().includes(query)) return;
   const section=document.createElement('section');section.className='category';
   const head=document.createElement('div');head.className='cathead';
   const toggle=document.createElement('input');toggle.type='checkbox';toggle.checked=cat.visible;toggle.title='Показывать категорию';
   toggle.addEventListener('change',()=>{cat.visible=toggle.checked;render()});
   const title=document.createElement('b');title.className='grow';title.textContent=cat.name+' ('+cat.products.length+')';
   const up=document.createElement('button');up.className='secondary';up.textContent='↑';up.disabled=index===0;up.onclick=()=>move(index,-1);
   const down=document.createElement('button');down.className='secondary';down.textContent='↓';down.disabled=index===catalog.length-1;down.onclick=()=>move(index,1);
   head.append(toggle,title,up,down);section.append(head);
   const list=document.createElement('div');list.className='products';
   products.forEach(p=>{
     const row=document.createElement('label');row.className='product';
     const cb=document.createElement('input');cb.type='checkbox';cb.checked=p.visible;
     cb.addEventListener('change',()=>p.visible=cb.checked);
     const name=document.createElement('span');name.className='name';name.textContent=p.name;
     const price=document.createElement('span');price.className='price muted';price.textContent=p.price==null?'':String(p.price)+' ₽';
     row.append(cb,name,price);list.append(row);
   });
   section.append(list);host.append(section);
 });
}
function move(i,delta){const j=i+delta;if(j<0||j>=catalog.length)return;[catalog[i],catalog[j]]=[catalog[j],catalog[i]];render();}
$('loginForm').addEventListener('submit',async e=>{
 e.preventDefault();$('loginError').textContent='';
 try{await api('/admin/api/login',{method:'POST',body:JSON.stringify({password:$('password').value})});$('password').value='';showPanel(true);await load();}
 catch(err){$('loginError').textContent=err.message;}
});
$('reload').onclick=()=>load().catch(e=>$('status').textContent=e.message);
$('logout').onclick=async()=>{try{await api('/admin/api/logout',{method:'POST'});}finally{showPanel(false);}};
$('search').oninput=render;
$('save').onclick=async()=>{
 const visible_products=catalog.flatMap(c=>c.products.filter(p=>p.visible).map(p=>p.uuid));
 const hidden_categories=catalog.filter(c=>!c.visible).map(c=>c.uuid);
 const category_order=catalog.map(c=>c.uuid);
 try{await api('/admin/api/catalog',{method:'PUT',body:JSON.stringify({visible_products,hidden_categories,category_order})});$('status').textContent='Настройки сохранены.';}
 catch(e){$('status').textContent=e.message;}
};
(async()=>{try{await load();showPanel(true);}catch(e){if(e.message.includes('401'))showPanel(false);else {$('loginError').textContent=e.message;}}})();
</script></body></html>"""