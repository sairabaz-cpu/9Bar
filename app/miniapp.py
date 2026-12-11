from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

PAGE = r"""<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#111"><title>9Bar — меню</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#111;background:#fff;font-family:Arial,sans-serif}
header{padding:24px 18px 17px;border-bottom:1px solid #eee;background:#fff;position:sticky;top:0;z-index:5}
.brand{font-size:30px;font-weight:800;letter-spacing:-1.8px}.sub{font-size:11px;color:#777;letter-spacing:2px;text-transform:uppercase;margin-top:4px}
main{max-width:720px;margin:auto;padding:0 16px 100px}
#notice{padding:20px 2px;color:#777;font-size:14px}
nav{display:flex;gap:8px;overflow:auto;padding:13px 0;background:#fff;position:sticky;top:82px;z-index:4}
.chip{white-space:nowrap;border:1px solid #e8e8e8;border-radius:22px;background:#fff;padding:9px 14px;font-size:13px}
.chip.active{background:#111;color:#fff;border-color:#111}
section{padding-top:12px;scroll-margin-top:145px}h2{font-size:19px;margin:8px 0 10px}
.item{display:flex;gap:12px;align-items:center;padding:14px 0;border-bottom:1px solid #eee}
.item img{width:76px;height:76px;object-fit:cover;border-radius:8px;background:#f4f4f2}
.info{flex:1;min-width:0}.name{font-size:15px;font-weight:600;line-height:1.3}
.bottom{display:flex;justify-content:space-between;align-items:center;margin-top:10px}.price{font-weight:700;font-size:14px}
.add{height:35px;min-width:40px;border:0;border-radius:20px;background:#111;color:white;font-size:20px}
.cart{position:fixed;bottom:0;left:0;right:0;padding:12px 16px calc(12px + env(safe-area-inset-bottom));background:#fff;border-top:1px solid #eee}
.cart button{display:flex;justify-content:space-between;width:100%;max-width:688px;margin:auto;padding:16px;border:0;border-radius:9px;background:#111;color:#fff;font-weight:700}
</style></head><body>
<header><div class="brand">9Bar</div><div class="sub">кофе и не только</div></header>
<main><div id="notice">Загружаем меню…</div><nav id="cats"></nav><div id="menu"></div></main>
<div class="cart"><button id="cartBtn"><span id="cartCount">Корзина · 0</span><span id="cartSum">0 ₽</span></button></div>
<script>
let cart={}, products={};
const money=n=>new Intl.NumberFormat('ru-RU',{maximumFractionDigits:0}).format(Number(n)||0)+' ₽';
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function updateCart(){
 const count=Object.values(cart).reduce((a,b)=>a+b,0);
 const sum=Object.entries(cart).reduce((a,[id,q])=>a+(Number(products[id]?.price)||0)*q,0);
 document.querySelector('#cartCount').textContent='Корзина · '+count;
 document.querySelector('#cartSum').textContent=money(sum);
}
function add(id){cart[id]=(cart[id]||0)+1;updateCart();const b=document.querySelector('[data-id="'+CSS.escape(id)+'"]');if(b)b.textContent=cart[id];}
function render(data){
 const groups=data.filter(x=>x.group===true), goods=data.filter(x=>x.group!==true);
 products=Object.fromEntries(goods.map(p=>[String(p.uuid),p]));
 const grouped=new Map(groups.map(g=>[String(g.uuid),[]]));
 goods.forEach(p=>{
   const parent=String(p.parentUuid||'');
   if(grouped.has(parent))grouped.get(parent).push(p);
   else if(Array.isArray(p.parents)){
     const found=p.parents.map(x=>typeof x==='string'?x:String(x.uuid||'')).reverse().find(id=>grouped.has(id));
     if(found)grouped.get(found).push(p);
   }
 });
 const visible=groups.filter(g=>grouped.get(String(g.uuid))?.length);
 document.querySelector('#cats').innerHTML=visible.map((g,i)=>'<button class="chip '+(!i?'active':'')+'" data-go="'+esc(g.uuid)+'">'+esc(g.name)+'</button>').join('');
 document.querySelector('#menu').innerHTML=visible.map(g=>'<section id="cat-'+esc(g.uuid)+'"><h2>'+esc(g.name)+'</h2>'+
 grouped.get(String(g.uuid)).map(p=>'<article class="item">'+(p.image_url?'<img src="'+esc(p.image_url)+'" alt="" loading="lazy">':'')+
 '<div class="info"><div class="name">'+esc(p.name||p.fullname||'Товар')+'</div><div class="bottom"><span class="price">'+money(p.price)+'</span><button class="add" data-id="'+esc(p.uuid)+'">+</button></div></div></article>').join('')+'</section>').join('');
 if(!visible.length){document.querySelector('#notice').textContent='Нет доступных товаров. Проверьте выбор в админ-панели.';return;}
 document.querySelector('#notice').remove();
 document.querySelectorAll('[data-go]').forEach(b=>b.onclick=()=>{document.querySelector('#cat-'+CSS.escape(b.dataset.go)).scrollIntoView({behavior:'smooth'});document.querySelectorAll('.chip').forEach(x=>x.classList.toggle('active',x===b));});
 document.querySelectorAll('[data-id]').forEach(b=>b.onclick=()=>add(b.dataset.id));
}
async function load(){
 try{const r=await fetch('/integration/resto/menu');if(!r.ok)throw Error('HTTP '+r.status);const d=await r.json();render(Array.isArray(d)?d:[]);}
 catch(e){document.querySelector('#notice').textContent='Не удалось загрузить меню ('+e.message+'). Обновите страницу.';}
}
document.querySelector('#cartBtn').onclick=()=>alert(Object.values(cart).some(Boolean)?'Корзина работает. Оформление заказа подключим следующим этапом.':'Добавьте товары в корзину.');
load();
</script></body></html>"""

@router.get("/app", response_class=HTMLResponse)
async def miniapp_page():
    return HTMLResponse(PAGE)
