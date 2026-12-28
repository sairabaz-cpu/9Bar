# 9Bar Online

FastAPI-бэкенд для кофейни 9Bar: **Telegram Mini App** с меню доставки, корзиной и оформлением заказа, **админ-панель** диагностики и журнала заказов, идемпотентная отправка в **Delivery API** (Evotor).

Сейчас проект работает **только с Delivery API (доставка)**. Устаревшая интеграция «Мой Ресторан» (Resto, самовывоз) отключена флагом `RESTO_ENABLED=false`: её эндпоинты возвращают `503`, а Mini App и админ-панель не показывают самовывоз и каталог Resto. Код Resto сохранён на будущее.

- Mini App: `GET /app`
- Админ-панель: `GET /admin` (вкладки «Доставка», «Заказы»)
- Swagger: `GET /docs`
- Интеграция с Delivery API: меню доставки, preview/submit заказа, чтение заказа, отмена администратором, диагностика в админ-панели

## Структура

| Файл | Назначение |
|---|---|
| `app/main.py` | Основное приложение: Telegram-авторизация, меню доставки, preview/submit заказа доставки, чтение заказа, лимиты запросов |
| `app/miniapp.py` | Встроенное Telegram Mini App (HTML/CSS/JS): меню доставки, корзина, оформление |
| `app/admin_catalog.py` | Админка: вход, диагностика Delivery API, заказы доставки, журнал и сверка попыток, HTML-интерфейс |
| `app/order_store.py` | SQLite-журнал попыток заказов (идемпотентность, владелец, статусы, тип заказа) |
| `app/telegram_auth.py` | Проверка подписи `initData` от Telegram |
| `app/delivery_client.py` | HTTP-клиент Delivery API |
| `app/delivery_service.py` | Нормализация меню доставки, проверка цен и сборка заказа доставки |
| `app/resto_client.py` | Устаревший HTTP-клиент Resto (отключён по умолчанию) |
| `app/rate_limit.py` | Ограничитель частоты запросов (скользящее окно, in-memory) |
| `app/config.py` | Настройки из переменных окружения и локального `.env` |
| `tests/` | Автотесты на pytest |

## Переменные окружения

Скопируйте `.env.example` в `.env` для локального запуска или задайте значения в Bothost. Реальные секреты не коммитьте.

| Переменная | Назначение |
|---|---|
| `DELIVERY_BASE_URL` | Базовый URL Delivery API (по умолчанию `https://delivery.evotor.tech/api/3rdparty`) |
| `DELIVERY_API_TOKEN` | Токен Delivery API |
| `DELIVERY_STORE_UUID` | UUID точки доставки |
| `DELIVERY_ENABLED` | `true/1/yes/on` включает оформление доставки в Mini App и отправку заказов в Delivery API. По умолчанию `false` |
| `DELIVERY_PAYMENT_METHOD` | Способ оплаты по умолчанию для заказов доставки: `cash`, `card` или `online`. По умолчанию `cash` |
| `DELIVERY_FIXED_ADDRESS` | Необязательный фиксированный адрес доставки. Если задан, поле адреса в Mini App заполняется им и блокируется для редактирования, а `preview`/`submit` используют только этот адрес |
| `RESTO_ENABLED` | `true/1/yes/on` включает устаревшие эндпоинты Resto (самовывоз). По умолчанию `false` |
| `BOT_TOKEN` | Токен Telegram-бота для проверки `initData` |
| `ADMIN_PASSWORD` | Пароль входа в админ-панель |
| `ADMIN_SESSION_SECRET` | Секрет подписи cookie админки. Если не задан, используется `APP_SECRET` |
| `APP_SECRET` | Устаревший резервный секрет для cookie админки |
| `ADMIN_DB_PATH` | Путь к SQLite-файлу журнала заказов. По умолчанию `./data/9bar_admin.sqlite3` |
| `RESTO_BASE_URL`, `RESTO_API_TOKEN`, `RESTO_STORE_UUID`, `ORDERS_ENABLED` | Устаревшие настройки Resto. Используются только при `RESTO_ENABLED=true` |

> **Важно для Bothost:** `ADMIN_DB_PATH` должен указывать на файл на постоянном диске (volume). Без этого при перезапуске пропадёт журнал идемпотентности заказов.

## Запуск локально

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Для локального запуска создайте `.env` на основе `.env.example` (он загружается автоматически). Для продакшена используйте HTTPS: cookie админки имеет флаг `Secure`. Для приёма заказов доставки задайте `DELIVERY_ENABLED=true`, `DELIVERY_API_TOKEN` и `DELIVERY_STORE_UUID`.

## Тесты

```bash
pip install -r requirements-dev.txt
pytest
```

## Эндпоинты

### Публичные
- `GET /` — проверка приложения.
- `GET /health` — проверка сервера.
- `GET /app` — Telegram Mini App (только доставка).
- `GET /admin` — страница входа в админ-панель.

### Telegram Mini App
Заголовок `X-Telegram-Init-Data` с подписанными данными Telegram (кроме `/telegram/auth`).

- `POST /telegram/auth` — тело `{ "init_data": "..." }`, возвращает `user_id`.
- `GET /integration/delivery/config` — доступна ли доставка и фиксированный адрес (`{"enabled": true/false, "fixed_address": "..."}`).
- `GET /integration/delivery/menu` — меню точки доставки в формате публичного меню (требует `DELIVERY_ENABLED=true`).
- `POST /delivery/preview` — проверка заказа доставки и расчёт стоимости товаров. Заказ **не отправляется**.
- `POST /delivery/submit` — проверка и отправка заказа доставки в Delivery API (требует `DELIVERY_ENABLED=true`).
- `GET /orders/{order_uuid}` — чтение отправленного заказа доставки из Delivery API. Доступно только владельцу заказа; `order_uuid` проверяется как UUID.

Устаревшие эндпоинты самовывоза (`GET /integration/resto/menu`, `POST /orders/preview`, `POST /orders/submit`) при `RESTO_ENABLED=false` возвращают `503`. `GET /orders/{order_uuid}` для старых попыток самовывоза также возвращает `503`.

### Админ-панель
Требуется cookie `9bar_admin_session` (вход через `/admin/api/login`).

- `POST /admin/api/login` — `{ "password": "..." }`.
- `POST /admin/api/logout`.
- `GET /admin/api/delivery/stores` — точки Delivery API.
- `GET /admin/api/delivery/menu` — меню точки доставки (диагностика).
- `GET /admin/api/delivery/groups` — группы точки доставки (диагностика).
- `GET /admin/api/delivery/catalog` — меню и группы доставки для редактора видимости: категории с флагами `visible` у групп и товаров.
- `PUT /admin/api/delivery/catalog` — сохранить настройки показа: `{ "hidden_groups": [...], "hidden_products": [...], "group_order": [...] }`.
- `GET /admin/api/delivery/orders?client_uuid=` — список заказов доставки из Delivery API.
- `GET /admin/api/delivery/orders/{order_uuid}` — заказ доставки из Delivery API.
- `PATCH /admin/api/delivery/orders/{order_uuid}/cancel` — отменить заказ в Delivery API.
- `GET /admin/api/orders?status=&order_type=&limit=` — журнал попыток заказов (`sending`, `sent`, `failed`, `unknown`); `order_type` — `resto` или `delivery`. В интерфейсе админки показываются только заказы доставки.
- `POST /admin/api/orders/{order_uuid}/reconcile` — сверить заказ доставки со статусом `sending`/`unknown`/`failed` с Delivery API и перевести его в `sent`, если он там найден.

Устаревшие Resto-эндпоинты админки (`GET /admin/api/resto/stores`, `GET /admin/api/catalog`, `PUT /admin/api/catalog`) при `RESTO_ENABLED=false` возвращают `503`; сверка старых попыток самовывоза тоже отключена. Код и таблицы настроек каталога сохранены на случай возврата к самовывозу.

## Заказы доставки и идемпотентность

1. Mini App проверяет `GET /integration/delivery/config`. Если доставка недоступна, показывается сообщение «Доставка временно недоступна».
2. `GET /integration/delivery/menu` запрашивает меню и группы точки доставки и отдаёт их в формате публичного меню. Доступность определяется полями Delivery API (`allowToSell`, `isUnavailable`), а также настройками видимости из админки (скрытые группы/товары и порядок групп).
3. `POST /delivery/preview` и `POST /delivery/submit` заново запрашивают меню и группы Delivery API, применяют настройки видимости, проверяют имя, телефон, адрес, способ оплаты (`cash`, `card`, `online`), необязательное время доставки, доступность и цены товаров. Сумма товаров считается через `Decimal`. Цены браузера не принимаются.
4. Повторяющиеся позиции агрегируются; не более 50 единиц одного товара.
5. Заказ отправляется в `POST /order` в виде `{"order": ..., "client": ...}`. `order.delivery_at` передаётся в Unix-секундах (GMT) или `null` — «как можно скорее». Поле `order.uuid` при создании не передаётся: Delivery API воспринимает его наличие как обновление существующего заказа и отвечает `404`, если такого заказа ещё нет. UUID заказа назначает Delivery API, приложение сохраняет его как `external_uuid`.
   - Перед отправкой приложение ищет клиента по телефону через `GET /client?phone=...`. Если клиент уже есть, в `client` передаются его `uuid`, телефон, имя и полный список адресов, причём нужный адрес ставится первым (если адреса нет в списке — добавляется новым), а в `order` — `client_uuid` и `address_uuid` для совпавшего адреса. Это не даёт Delivery API упасть с `Duplicate entry ... account_phone` при повторном заказе на тот же номер. Если гонка всё же вызвала такую ошибку, приложение находит созданного клиента и повторяет отправку один раз.
6. Внутренний `order_uuid` вычисляется из `request_key` как `uuid5("9bar-delivery:<request_key>")` и используется в журнале и как идентификатор позиций; его маркер `[9bar:<order_uuid>]` добавляется в комментарий заказа для последующей сверки. Повторный запрос с тем же ключом, тем же пользователем и тем же составом не создаёт новый заказ. Если ключ использован другим пользователем, для другого состава или для другого типа заказа, возвращается `409`.
7. При неоднозначной ошибке отправки (сеть, таймаут, 5xx, 408/429) попытка получает статус `unknown` и автоматически не повторяется. При однозначном отказе Delivery API (4xx) попытка получает статус `failed`, а клиент может повторить оформление с новым ключом. Администратор сверяет `unknown`/`failed` через `GET /order/{uuid}` (если UUID известен) или через `GET /order` с поиском по маркеру в комментарии.
8. Успешный ответ `POST /delivery/submit` содержит `delivery_status` — статус заказа в Delivery API (`new`, `confirmed`, `preparing`, `prepared`, `delivering`, `delivered`, `canceled`) и `api_total` — сумму, рассчитанную Delivery API. Актуальное состояние заказа возвращает `GET /orders/{order_uuid}` (в Delivery API запрашивается по `external_uuid`).
9. Отмена заказа доставки доступна администратору через `PATCH /admin/api/delivery/orders/{order_uuid}/cancel`.

## Ограничения частоты запросов

Лимиты хранятся в памяти процесса и сбрасываются при перезапуске. При нескольких воркерах или нескольких инстансах нужен общий limiter (например, Redis).

| Действие | Лимит |
|---|---|
| Неудачные попытки входа в админку | 5 за 15 минут на IP |
| `POST /telegram/auth` | 30 запросов в минуту на IP |
| Проверка `X-Telegram-Init-Data` | 120 запросов в минуту на IP |
| `GET /integration/delivery/config`, `GET /integration/delivery/menu` | 60 запросов в минуту на пользователя Telegram |
| `POST /delivery/preview` | 20 запросов в минуту на пользователя |
| `POST /delivery/submit` | 10 запросов в минуту на пользователя |
| `GET /orders/{order_uuid}` | 60 запросов в минуту на пользователя |

При работе за обратным прокси настройте доверенные заголовки (`--proxy-headers` / `--forwarded-allow-ips`), чтобы `request.client.host` отражал реальный IP клиента.

## Delivery API

Контракт: OpenAPI 3.0 (`swagger.json` приложения «Доставка»), сервер `https://delivery.evotor.tech/api/3rdparty`, заголовок `Authorization` с ключом без `Bearer`. Лимит провайдера — 3000 запросов за 60 минут.

Реализовано:

- `DeliveryClient`: точки, меню, группы, клиенты, заказы, создание/обновление заказа, отмена.
- Mini App: только доставка — меню Delivery API, корзина, адрес, необязательное время доставки, комментарий, способ оплаты, preview и submit. Переключателя «Самовывоз / Доставка» нет.
- Админка: вкладка «Доставка» (редактор меню в приложении: видимость групп и товаров, порядок групп; диагностика точек и заказов доставки) и вкладка «Заказы» (журнал и сверка зависших заказов доставки). Настройки видимости хранятся в SQLite (`delivery_hidden_groups`, `delivery_hidden_products`, `delivery_group_order`) и не затрагивают устаревшие настройки Resto.

Ограничения контракта, которые нужно проверить на тестовом контуре:

- В swagger нет методов расчёта стоимости доставки, зон, слотов и webhook-уведомлений. Сумма в preview/submit — только стоимость товаров; итоговую сумму заказа (с доставкой, если она есть) формирует Delivery API и возвращает в `order.total` (`api_total` в ответе submit).
- Схема `OrderDetails.positions` описана как один объект `OrderPosition`, хотя поле названо множественным числом и «заменяется полностью». Мы отправляем массив позиций.
- Для позиции заполняются обязательные по схеме поля: `uuid`, `productUuid`, `name`, `price`, `priceWithDiscountPosition`, `quantity`, `measureName`, `measurePrecision`, `measure` (код ФФД 796 для «шт», 166 для «кг», 163 для «г», 112 для «л», 111 для «мл»), `productType`, `taxNumber` (из поля `tax` товара), `settlementMethod: {"class": "FULL_PAYMENT"}`. Корректность этих значений нужно подтвердить реальным тестовым заказом.
- `POST /order` в схеме требует и `order`, и `client`; мы передаём `client` с телефоном, именем и адресом, чтобы API создал/обновил клиента и подставил `address_uuid`. `order.uuid` при создании не передаётся, несмотря на описание в swagger: на практике API ищет существующий заказ по этому полю и возвращает `404`, если его ещё нет.
- Клиентского endpoint отмены заказа пока нет: отмена доступна только администратору.
- Видимость товаров доставки определяется меню Delivery API; настройки скрытия каталога Resto в админке больше не используются.

## Устаревшая интеграция «Мой Ресторан» (Resto)

Отключена по умолчанию (`RESTO_ENABLED=false`). Эндпоинты и клиент сохранены в коде для возможного возврата к самовывозу, но Mini App и админ-панель работают только с доставкой. При включении `RESTO_ENABLED=true` становятся доступны API-эндпоинты Resto, однако пользовательский интерфейс остаётся delivery-only.

## Что ещё нужно для продакшена

- Постоянный диск для SQLite, резервное копирование файла БД и контроль доступа к нему.
- Внешний limiter запросов при нескольких воркерах/инстансах.
- HTTPS и корректная настройка обратного прокси.
- Проверка реального сценария заказа и оплаты на кассе, фискализация.
- Подтверждение тестового заказа доставки на реальной точке: поля позиций, создание клиента и адреса, итоговая сумма, статусы и отмена.
