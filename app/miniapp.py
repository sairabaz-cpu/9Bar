from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

PAGE = r"""<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<script src="https://telegram.org/js/telegram-web-app.js"></script>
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
section.category{padding-top:12px;scroll-margin-top:145px}h2{font-size:19px;margin:8px 0 10px}
.item{display:flex;gap:12px;align-items:center;padding:14px 0;border-bottom:1px solid #eee}
.item img{width:76px;height:76px;object-fit:cover;border-radius:8px;background:#f4f4f2}
.info{flex:1;min-width:0}.name{font-size:15px;font-weight:600;line-height:1.3}
.bottom{display:flex;justify-content:space-between;align-items:center;margin-top:10px}.price{font-weight:700;font-size:14px}
.add{height:35px;min-width:40px;border:0;border-radius:20px;background:#111;color:white;font-size:20px}
.cart-bar{position:fixed;bottom:0;left:0;right:0;padding:12px 16px calc(12px + env(safe-area-inset-bottom));background:#fff;border-top:1px solid #eee;z-index:8}
.cart-bar button,.primary{display:flex;justify-content:space-between;width:100%;max-width:688px;margin:auto;padding:16px;border:0;border-radius:9px;background:#111;color:#fff;font-weight:700}
.overlay{display:none;position:fixed;inset:0;background:rgba(0,0,0,.48);z-index:20;align-items:flex-end;justify-content:center}
.overlay.open{display:flex}.sheet{width:100%;max-width:720px;max-height:90vh;overflow:auto;background:#fff;border-radius:18px 18px 0 0;padding:20px 18px calc(22px + env(safe-area-inset-bottom));animation:rise .18s ease-out}
@keyframes rise{from{transform:translateY(24px);opacity:.7}to{transform:translateY(0);opacity:1}}
.sheet-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:14px}.sheet h2{font-size:22px;margin:0}
.close{border:0;background:#f1f1f1;border-radius:50%;width:36px;height:36px;font-size:22px;line-height:1}
.empty{padding:28px 8px;text-align:center;color:#777;font-size:14px}
.cart-line{display:flex;gap:12px;align-items:center;padding:14px 0;border-bottom:1px solid #eee}
.line-info{flex:1;min-width:0}.line-name{font-size:14px;font-weight:600;line-height:1.35}.line-price{font-size:13px;color:#666;margin-top:5px}
.controls{display:flex;align-items:center;gap:10px}.qty-btn{width:32px;height:32px;border:0;border-radius:50%;background:#f0f0f0;font-size:19px}.qty{min-width:16px;text-align:center;font-weight:700}.remove{border:0;background:transparent;color:#888;font-size:12px;padding:6px 0;margin-top:5px}
.total-row{display:flex;justify-content:space-between;align-items:center;padding:18px 0;font-size:17px;font-weight:700}
.checkout-note{padding:12px;border-radius:8px;background:#f5f5f5;color:#666;font-size:13px;line-height:1.45}
.actions{display:flex;gap:9px;margin-top:14px}.actions button{flex:1;justify-content:center}
.secondary{border:1px solid #ddd;border-radius:9px;background:#fff;color:#111;padding:14px;font-weight:700}
.form-field{display:block;margin:15px 0}.form-field span{display:block;font-size:13px;font-weight:600;margin-bottom:7px}
.form-field input{width:100%;padding:14px;border:1px solid #ddd;border-radius:9px;font-size:16px;background:#fff}
.form-help{font-size:12px;color:#777;line-height:1.45;margin:8px 0}
#checkoutError{display:none;color:#a21b1b;font-size:13px;margin:10px 0}
#checkoutSuccess{display:none;padding:13px;border-radius:9px;background:#f1f1f1;font-size:13px;line-height:1.5;margin-top:12px}
@media(min-width:600px){.overlay{align-items:center;padding:20px}.sheet{border-radius:16px;max-height:84vh}}
</style></head><body>
<header><div class="brand">9Bar</div><div class="sub">кофе и не только</div></header>
<main><div id="notice">Загружаем меню…</div><nav id="cats"></nav><div id="menu"></div></main>
<div class="cart-bar"><button id="cartBtn" type="button"><span id="cartCount">Корзина · 0</span><span id="cartSum">0 ₽</span></button></div>
<div class="overlay" id="cartOverlay" aria-hidden="true">
 <section class="sheet" role="dialog" aria-modal="true" aria-labelledby="cartTitle">
  <div class="sheet-head"><h2 id="cartTitle">Ваша корзина</h2><button class="close" id="closeCart" type="button" aria-label="Закрыть">×</button></div>
  <div id="cartView">
   <div id="cartItems"></div>
   <div class="total-row"><span>Итого</span><span id="modalTotal">0 ₽</span></div>
   <div class="checkout-note">Самовывоз из 9Bar. Оплата — при получении.</div>
   <div class="actions"><button class="primary" id="goCheckout" type="button">Оформить заказ</button></div>
  </div>
  <div id="checkoutView" hidden>
   <p class="form-help">Укажите контактные данные и желаемое время, когда заберёте заказ.</p>
   <form id="checkoutForm">
    <label class="form-field"><span>Ваше имя *</span><input id="customerName" name="name" autocomplete="name" maxlength="80" required placeholder="Как к вам обращаться"></label>
    <label class="form-field"><span>Номер телефона *</span><input id="customerPhone" name="phone" type="tel" autocomplete="tel" inputmode="tel" maxlength="30" required placeholder="+7 ___ ___-__-__"></label>
    <label class="form-field"><span>Время самовывоза *</span><input id="pickupTime" name="pickup_time" type="datetime-local" required></label>
    <div class="form-help">Выбранное время является пожеланием. После подключения отправки заказов оно будет передаваться сотрудникам кофейни.</div>
    <div id="checkoutError" role="alert"></div>
    <div class="actions"><button class="secondary" id="backToCart" type="button">Назад</button><button class="primary" type="submit">Проверить данные</button></div>
   </form>
   <div id="checkoutSuccess" role="status"></div>
  </div>
 </section>
</div>
<script>
let cart={}, products={};
let pendingRequestKey = null;
async function authenticateTelegram(){
 const tg = window.Telegram?.WebApp;

 if(!tg || !tg.initData){
  throw new Error('Откройте приложение через Telegram');
 }

 tg.ready();

 const response = await fetch('/telegram/auth',{
  method:'POST',
  headers:{'Content-Type':'application/json'},
  body:JSON.stringify({
   init_data:tg.initData
  })
 });

 const result = await response.json();

 if(!response.ok || result.authenticated !== true){
  throw new Error('Не удалось подтвердить авторизацию Telegram');
 }

 return result.user_id;
}
const money=n=>new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2}).format(Number(n)||0)+' ₽';
function moscowDateValue(value){
 const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value);
 if(!match)return NaN;

 const [,y,mo,d,h,mi] = match;
 return Date.UTC(Number(y),Number(mo)-1,Number(d),Number(h),Number(mi));
}

function moscowNowValue(){
 return Date.now() + 3 * 60 * 60 * 1000;
}

function moscowIso(value){
 return value + ':00+03:00';
}
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function cartCount(){return Object.values(cart).reduce((a,b)=>a+b,0)}
function cartSum(){return Object.entries(cart).reduce((a,[id,q])=>a+(Number(products[id]?.price)||0)*q,0)}
function updateCart(){
 document.querySelector('#cartCount').textContent='Корзина · '+cartCount();
 document.querySelector('#cartSum').textContent=money(cartSum());
 document.querySelector('#modalTotal').textContent=money(cartSum());
 document.querySelectorAll('[data-id]').forEach(b=>{const q=cart[b.dataset.id]||0;b.textContent=q||'+';});
}
function add(id){cart[id]=(cart[id]||0)+1;updateCart();}
function changeQty(id,delta){if(!products[id])return;cart[id]=(cart[id]||0)+delta;if(cart[id]<=0)delete cart[id];updateCart();renderCart();}
function removeItem(id){delete cart[id];updateCart();renderCart();}
function renderCart(){
 const host=document.querySelector('#cartItems');
 const ids=Object.keys(cart).filter(id=>cart[id]>0&&products[id]);
 if(!ids.length){host.innerHTML='<div class="empty">Корзина пока пустая.<br>Добавьте напитки из меню.</div>';document.querySelector('#goCheckout').disabled=true;return;}
 document.querySelector('#goCheckout').disabled=false;
 host.innerHTML=ids.map(id=>{const p=products[id],q=cart[id],price=Number(p.price)||0;return '<div class="cart-line"><div class="line-info"><div class="line-name">'+esc(p.name||p.fullname||'Товар')+'</div><div class="line-price">'+money(price)+' × '+q+' = <b>'+money(price*q)+'</b></div><button class="remove" type="button" data-remove="'+esc(id)+'">Удалить</button></div><div class="controls"><button class="qty-btn" type="button" data-minus="'+esc(id)+'" aria-label="Уменьшить">−</button><span class="qty">'+q+'</span><button class="qty-btn" type="button" data-plus="'+esc(id)+'" aria-label="Увеличить">+</button></div></div>';}).join('');
 host.querySelectorAll('[data-minus]').forEach(b=>b.onclick=()=>changeQty(b.dataset.minus,-1));
 host.querySelectorAll('[data-plus]').forEach(b=>b.onclick=()=>changeQty(b.dataset.plus,1));
 host.querySelectorAll('[data-remove]').forEach(b=>b.onclick=()=>removeItem(b.dataset.remove));
}
function openCart(){showCartView();renderCart();document.querySelector('#cartOverlay').classList.add('open');document.querySelector('#cartOverlay').setAttribute('aria-hidden','false');document.body.style.overflow='hidden';}
function closeCart(){document.querySelector('#cartOverlay').classList.remove('open');document.querySelector('#cartOverlay').setAttribute('aria-hidden','true');document.body.style.overflow='';}
function showCartView(){document.querySelector('#cartView').hidden=false;document.querySelector('#checkoutView').hidden=true;document.querySelector('#cartTitle').textContent='Ваша корзина';}
function showCheckoutView(){if(!cartCount())return;document.querySelector('#cartView').hidden=true;document.querySelector('#checkoutView').hidden=false;document.querySelector('#cartTitle').textContent='Оформление заказа';document.querySelector('#checkoutError').style.display='none';document.querySelector('#checkoutSuccess').style.display='none';}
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
 document.querySelector('#menu').innerHTML=visible.map(g=>'<section class="category" id="cat-'+esc(g.uuid)+'"><h2>'+esc(g.name)+'</h2>'+grouped.get(String(g.uuid)).map(p=>'<article class="item">'+(p.image_url?'<img src="'+esc(p.image_url)+'" alt="" loading="lazy">':'')+'<div class="info"><div class="name">'+esc(p.name||p.fullname||'Товар')+'</div><div class="bottom"><span class="price">'+money(p.price)+'</span><button class="add" type="button" data-id="'+esc(p.uuid)+'">+</button></div></div></article>').join('')+'</section>').join('');
 if(!visible.length){document.querySelector('#notice').textContent='Нет доступных товаров. Проверьте выбор в админ-панели.';return;}
 document.querySelector('#notice').remove();
 document.querySelectorAll('[data-go]').forEach(b=>b.onclick=()=>{document.querySelector('#cat-'+CSS.escape(b.dataset.go)).scrollIntoView({behavior:'smooth'});document.querySelectorAll('.chip').forEach(x=>x.classList.toggle('active',x===b));});
 document.querySelectorAll('[data-id]').forEach(b=>b.onclick=()=>add(b.dataset.id));
 updateCart();
}
async function load(){try{const r=await fetch('/integration/resto/menu',{
 headers:{
  'X-Telegram-Init-Data':window.Telegram.WebApp.initData
 }
});if(!r.ok)throw Error('HTTP '+r.status);const d=await r.json();render(Array.isArray(d)?d:[]);}catch(e){document.querySelector('#notice').textContent='Не удалось загрузить меню ('+e.message+'). Обновите страницу.';}}
document.querySelector('#cartBtn').onclick=openCart;
document.querySelector('#closeCart').onclick=closeCart;
document.querySelector('#goCheckout').onclick=showCheckoutView;
document.querySelector('#backToCart').onclick=showCartView;
document.querySelector('#cartOverlay').addEventListener('click',e=>{if(e.target.id==='cartOverlay')closeCart();});
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeCart();});
document.querySelector('#checkoutForm').addEventListener('submit', async e => {
 e.preventDefault();

 const form = e.currentTarget;
 const submit = form.querySelector('button[type="submit"]');
 const name = document.querySelector('#customerName').value.trim();
 const phone = document.querySelector('#customerPhone').value.trim();
 const pickup = document.querySelector('#pickupTime').value;
 const error = document.querySelector('#checkoutError');
 const success = document.querySelector('#checkoutSuccess');

 error.style.display = 'none';
 success.style.display = 'none';

 if (!name || !phone || !pickup) {
  error.textContent = 'Заполните все обязательные поля.';
  error.style.display = 'block';
  return;
 }

 if (phone.replace(/\D/g, '').length < 7) {
  error.textContent = 'Проверьте номер телефона.';
  error.style.display = 'block';
  return;
 }

 if (moscowDateValue(pickup) <= moscowNowValue()) {
  error.textContent = 'Выберите время в будущем по Москве.';
  error.style.display = 'block';
  return;
}

 if (!cartCount()) {
  error.textContent = 'Корзина пуста.';
  error.style.display = 'block';
  return;
 }

 const positions = Object.entries(cart)
  .filter(([id, q]) => q > 0 && products[id])
  .map(([id, q]) => ({
   product_uuid: id,
   quantity: q
  }));

 submit.disabled = true;
 submit.textContent = 'Проверяем…';

 try {
  const response = await fetch('/orders/preview', {
   method: 'POST',
      headers: {
    'Content-Type': 'application/json',
    'X-Telegram-Init-Data': window.Telegram.WebApp.initData
   },
   body: JSON.stringify({
    customer_name: name,
    phone: phone,
    pickup_time: moscowIso(pickup),
    positions: positions
   })
  });

  const result = await response.json();

  if (!response.ok) {
   throw new Error(result.detail || 'Ошибка сервера');
  }

  if (result.valid !== true || result.sent !== false) {
   throw new Error('Проверка заказа не подтверждена.');
  }
  if (!pendingRequestKey) {
   pendingRequestKey = crypto.randomUUID();
  }

  const sendResponse = await fetch('/orders/submit', {
   method: 'POST',
   headers: {
    'Content-Type': 'application/json',
    'X-Telegram-Init-Data': window.Telegram.WebApp.initData
   },
   body: JSON.stringify({
    customer_name: name,
    phone: phone,
    pickup_time: moscowIso(pickup),
    positions: positions,
    request_key: pendingRequestKey
   })
  });

  const sendResult = await sendResponse.json();

  if (!sendResponse.ok || sendResult.sent !== true) {
   throw new Error(sendResult.detail || sendResult.message || 'Не удалось отправить заказ');
  }

  const dateText = new Intl.DateTimeFormat('ru-RU', {
   dateStyle: 'short',
   timeStyle: 'short',
   timeZone: 'Europe/Moscow'
  }).format(new Date(result.pickup_time_moscow));

  const lines = (result.prepared_order.positions || [])
   .map(p => esc(p.product_name) + ' — ' +
    p.quantity + ' × ' + money(p.price))
   .join('; ');

  success.innerHTML =
   '<b>Проверка пройдена!</b><br>' +
   'Имя: ' + esc(name) + '<br>' +
   'Самовывоз: ' + esc(dateText) + '<br>' +
   lines + '<br>' +
   '<b>Итого по серверу: ' + money(result.total) + '</b><br><br>' +
   'Заказ успешно отправлен в «Мой Ресторан»!      Номер: ' +
esc(sendResult.external_number || sendResult.external_uuid || sendResult.order_uuid);

  success.style.display = 'block';
  pendingRequestKey = null;

 } catch (err) {
  error.textContent = 'Не удалось проверить заказ: ' + err.message;
  error.style.display = 'block';

 } finally {
  submit.disabled = false;
  submit.textContent = 'Проверить заказ';
 }
});
authenticateTelegram()
 .then(user_id => {
  window.telegramUserId = user_id;
  load();
 })
 .catch(error => {
  document.querySelector('#notice').textContent =
   error.message || 'Ошибка авторизации Telegram';
 });
</script></body></html>"""


@router.get("/app", response_class=HTMLResponse)
async def miniapp_page():
    return HTMLResponse(PAGE)
