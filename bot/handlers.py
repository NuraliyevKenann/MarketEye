import asyncio
import logging
import re
from datetime import datetime
from html import escape, unescape
from pathlib import Path

import aiohttp
from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    ForceReply,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
)

from bot.texts import COMING_SOON, HELP_TEXT, START_TEXT
from bot.images import make_banner
from core.chart import make_chart
from core.config import FINNHUB_KEY
from core.finnhub import resolve_ticker
from core.analyst import get_analyst
from core.overview import get_overview
from core.sentiment import get_sentiment
from core.market import PERIODS, TickerNotFound, get_company, get_price_change

router = Router()
log = logging.getLogger(__name__)

# Запоминаем название и логотип компании, чтобы не скачивать заново при нажатии кнопок
company_cache = {}


class PriceForm(StatesGroup):
    """Состояние «бот ждёт тикер от пользователя» (FSM — машина состояний)."""
    waiting_ticker = State()


@router.message(CommandStart())
async def start(message: Message):
    # escape — защита: имя пользователя может содержать символы < >, которые сломают HTML
    name = escape(message.from_user.first_name or "друг")
    await message.answer(START_TEXT.format(name=name))


@router.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer(HELP_TEXT)


# ---------- /price ----------

async def download(session, url, params=None):
    """Скачивает файл по ссылке. Если не вышло — None."""
    try:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=20)) as resp:
            if resp.status == 200:
                return await resp.read()
    except Exception:
        log.warning("Не удалось скачать %s", url)
    return None


LOGO_DIR = Path(__file__).resolve().parent.parent / "cache" / "logos"


async def download_logo(ticker, domain):
    """Логотип компании: с диска, если уже скачан; иначе скачиваем и сохраняем."""
    path = LOGO_DIR / f"{ticker}.png"
    if path.exists():
        return path.read_bytes()
    logo = await fetch_logo(ticker, domain)
    if logo:
        LOGO_DIR.mkdir(parents=True, exist_ok=True)
        path.write_bytes(logo)
    return logo


async def fetch_logo(ticker, domain):
    """Логотип из интернета: сначала Finnhub (1000×1000, чёткий), иначе иконка сайта."""
    async with aiohttp.ClientSession() as session:
        if FINNHUB_KEY:
            try:
                async with session.get(
                    "https://finnhub.io/api/v1/stock/profile2",
                    params={"symbol": ticker, "token": FINNHUB_KEY},
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    profile = await resp.json() if resp.status == 200 else {}
                logo_url = profile.get("logo")
                if logo_url:
                    logo = await download(session, logo_url)
                    if logo:
                        return logo
            except Exception:
                log.warning("Finnhub: нет логотипа для %s", ticker)
        if domain:
            return await download(session, f"https://www.google.com/s2/favicons?domain={domain}&sz=256")
    return None


async def get_company_cached(ticker, name=None):
    """Название + логотип компании (из кэша или из интернета).

    Никогда не роняет команду: если Yahoo или Finnhub не ответили,
    вернёт хотя бы тикер вместо названия и None вместо логотипа.
    name — если название уже известно (например, из /overview), Yahoo второй раз не спрашиваем.
    """
    if ticker in company_cache:
        return company_cache[ticker]

    domain = None
    if name is None:
        try:
            # yfinance работает медленно и «замораживает» бота — запускаем в отдельном потоке
            name, domain = await asyncio.to_thread(get_company, ticker)
        except Exception:
            log.warning("Yahoo не ответил для %s — карточка будет без названия компании", ticker)
            return ticker, await download_logo(ticker, None)

    logo = await download_logo(ticker, domain)
    company_cache[ticker] = (name, logo)
    return name, logo


async def resolve(text):
    """Что ввёл пользователь -> тикер. 'msft' -> MSFT, 'microsoft' -> MSFT (поиск Finnhub)."""
    text = (text or "").strip()[:50]
    return await asyncio.to_thread(resolve_ticker, text)


def banner_file(logo, ticker):
    """Логотип -> широкий баннер для отправки в Telegram."""
    return BufferedInputFile(make_banner(logo), filename=f"{ticker}.png")


def price_text(name, ticker, period, price, change, change_pct):
    arrow = "🟢" if change >= 0 else "🔴"
    sign = "+" if change >= 0 else ""
    period_name = PERIODS[period][0]
    return (
        f"📈 <b>{escape(name)}</b> ({ticker})\n"
        f"\n"
        f"Цена: <b>${price:.2f}</b>\n"
        f"За {period_name}: {sign}{change:.2f} ({sign}{change_pct:.2f}%) {arrow}"
    )


def period_keyboard(ticker, selected):
    """Панель кнопок с периодами. Выбранный период отмечен точкой."""
    buttons = []
    for code, (label, _days) in PERIODS.items():
        text = f"• {label} •" if code == selected else label
        # callback_data — скрытые данные кнопки: что нажали и для какой акции
        buttons.append(InlineKeyboardButton(text=text, callback_data=f"price:{ticker}:{code}"))
    # Раскладываем по 3 кнопки в ряд
    rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("price"))
async def price_cmd(message: Message, command: CommandObject, state: FSMContext):
    # /price TSLA — тикер уже есть, сразу показываем цену
    if command.args:
        await send_price_card(message, await resolve(command.args))
        return

    # /price без тикера — спрашиваем и ждём ответа
    await ask_ticker(message, state, cmd="price")


@router.message(Command("overview"))
async def overview_cmd(message: Message, command: CommandObject, state: FSMContext):
    if command.args:
        await send_overview(message, await resolve(command.args))
        return
    await ask_ticker(message, state, cmd="overview")


async def ask_ticker(message: Message, state: FSMContext, cmd: str):
    """Отправляет «TICKER:» и запоминает, для какой команды ждём тикер."""
    await state.set_state(PriceForm.waiting_ticker)
    prompt = await message.answer(
        "<b>TICKER:</b>",
        reply_markup=ForceReply(input_field_placeholder="например AAPL"),
    )
    # Запоминаем id сообщения «TICKER:» (чтобы стереть) и команду
    await state.update_data(prompt_id=prompt.message_id, cmd=cmd)


@router.message(PriceForm.waiting_ticker, F.text, ~F.text.startswith("/"))
async def ticker_entered(message: Message, state: FSMContext):
    """Пользователь прислал тикер после «TICKER:»."""
    data = await state.get_data()
    await state.clear()  # больше не ждём тикер

    # Стираем сообщение «TICKER:»
    try:
        await message.bot.delete_message(message.chat.id, data["prompt_id"])
    except Exception:
        pass  # уже удалено или слишком старое — не страшно

    ticker = await resolve(message.text)
    if data.get("cmd") == "overview":
        await send_overview(message, ticker)
    elif data.get("cmd") == "analyst":
        await send_analyst(message, ticker)
    elif data.get("cmd") == "sentiment":
        await send_sentiment(message, ticker)
    else:
        await send_price_card(message, ticker)


# ---------- /sentiment ----------

@router.message(Command("sentiment"))
async def sentiment_cmd(message: Message, command: CommandObject, state: FSMContext):
    if command.args:
        await send_sentiment(message, await resolve(command.args))
        return
    await ask_ticker(message, state, cmd="sentiment")


def mood_icon(score):
    """Пороги VADER: >= 0.05 позитив, <= -0.05 негатив."""
    if score >= 0.05:
        return "🟢"
    if score <= -0.05:
        return "🔴"
    return "⚪"


def sentiment_text(ticker, name, s, max_articles=10):
    avg = s["average"]
    if avg >= 0.05:
        verdict = "Позитивное"
    elif avg <= -0.05:
        verdict = "Негативное"
    else:
        verdict = "Нейтральное"
    # Шкала -1..+1 -> 10 делений
    filled = round((avg + 1) / 2 * 10)
    bar = "[" + "█" * filled + "░" * (10 - filled) + "]"

    lines = [
        f"📰 <b>Настроение новостей — {escape(name)}</b> ({ticker})",
        "",
        f"Общее: {mood_icon(avg)} <b>{verdict}</b> ({avg:+.2f})",
        f"<code>Негатив{bar}Позитив</code>",
        f"🟢 Позитивных: {s['positive']} · ⚪ Нейтральных: {s['neutral']} · 🔴 Негативных: {s['negative']}",
        "",
        "<b>Статьи</b>",
    ]
    for item in s["mood"][:max_articles]:
        try:
            date = datetime.fromisoformat(item["pubDate"]).strftime("%d.%m")
        except (TypeError, ValueError):
            date = ""
        title = escape(item["title"])
        if item.get("url"):
            title = f'<a href="{escape(item["url"])}">{title}</a>'
        lines.append(f"{mood_icon(item['score'])} {item['score']:+.2f} {title}")
        lines.append(f"<i>{escape(item.get('provider') or '')} · {date}</i>")
    lines += [
        "",
        "<i>Оценка VADER по словам в заголовке и описании. Не учитывает контекст — только для обучения.</i>",
    ]
    return "\n".join(lines)


async def send_sentiment(message: Message, ticker: str):
    """Новости и их настроение из core/sentiment.py → карточка в Telegram."""
    loading = await message.answer("⏳ Собираю данные…")
    try:
        if len(ticker) > 12:
            raise TickerNotFound(ticker)
        s = await asyncio.to_thread(get_sentiment, ticker)
        name, logo = await get_company_cached(ticker)
        text = sentiment_text(ticker, name, s)
    except Exception:
        log.exception("Ошибка /sentiment %s", ticker)
        await loading.edit_text(
            f"❌ Нет новостей по <b>{escape(ticker)}</b>. Проверь тикер, например /sentiment AAPL"
        )
        return

    if logo:
        # Подпись к картинке до 1024 символов — если длинно, показываем меньше статей
        for n in range(10, 3, -1):
            caption = sentiment_text(ticker, name, s, max_articles=n)
            if visible_length(caption) <= 1024:
                await message.answer_photo(banner_file(logo, ticker), caption=caption)
                await loading.delete()
                return
    await loading.edit_text(text, disable_web_page_preview=True)


# ---------- /analyst ----------

@router.message(Command("analyst"))
async def analyst_cmd(message: Message, command: CommandObject, state: FSMContext):
    if command.args:
        await send_analyst(message, await resolve(command.args))
        return
    await ask_ticker(message, state, cmd="analyst")


ACTION_ICONS = {"up": "🟢", "down": "🔴"}


def positive_bar(pct, width=10):
    """22.7 -> [██░░░░░░░░]"""
    filled = round(pct / 100 * width)
    return "[" + "█" * filled + "░" * (width - filled) + "]"


def visible_length(html_text):
    """Сколько символов увидит Telegram: без HTML-тегов (лимит подписи считается так)."""
    return len(unescape(re.sub(r"<[^>]+>", "", html_text)))


def analyst_text(ticker, name, a, max_recent=10):
    lines = [f"🔬 <b>Аналитики — {escape(name)}</b> ({ticker})", ""]

    # Цены (целевые — только из Yahoo, могут отсутствовать)
    if a["target_current"]:
        lines.append(f"Цена: <b>${a['target_current']:.2f}</b>")
    if a["target_mean"]:
        lines.append(f"Средняя цель: <b>${a['target_mean']:.2f}</b> ({a['upside']:+.1f}%)")
        lines.append(f"Диапазон целей: ${a['target_low']:.2f} — ${a['target_high']:.2f}")
    else:
        lines.append(f"Целевые цены: {NO_DATA} <i>(Yahoo не отвечает)</i>")

    # Распределение
    total = a["strongBuy"] + a["buy"] + a["hold"] + a["sell"] + a["strongSell"]
    lines += [
        "",
        f"<b>📊 Распределение</b> ({total} аналитиков)",
        f"🟢 Strong Buy: {a['strongBuy']} · Buy: {a['buy']}",
        f"⚪ Hold: {a['hold']}",
        f"🔴 Sell: {a['sell']} · Strong Sell: {a['strongSell']}",
        f"<code>{positive_bar(a['positive_pct'])}</code> {a['positive_pct']:.1f}% позитивных",
    ]

    # Тренд
    labels = ["Сейчас", "1 мес. назад", "2 мес. назад", "3 мес. назад"]
    lines += ["", "<b>📈 Тренд</b> (% позитивных)"]
    for label, pct in zip(labels, a["trend"]):
        lines.append(f"{label}: {pct:.1f}%")

    # Последние изменения
    lines += ["", "<b>🔁 Последние изменения</b>"]
    if not a["recent"]:
        lines.append(f"{NO_DATA} <i>(Yahoo не отвечает)</i>")
    for item in a["recent"][:max_recent]:
        icon = ACTION_ICONS.get(item["action"], "⚪")
        if item["from"] and item["from"] != item["to"]:
            grade = f"{escape(item['from'])} → <b>{escape(item['to'])}</b>"
        else:
            grade = f"<b>{escape(item['to'])}</b>"
        lines.append(f"{icon} {escape(item['firm'])} — {grade} <i>{item['date']}</i>")
    lines.append(
        f"🟢 Повышений: {a['upgrades']} · 🔴 Понижений: {a['downgrades']} · ⚪ Прочих: {a['other']}"
    )

    # Выводы
    if a["momentum"] > 0:
        momentum_text = "мнение <b>улучшается</b>"
    elif a["momentum"] < 0:
        momentum_text = "мнение <b>ухудшается</b>"
    else:
        momentum_text = "мнение не меняется"
    lines += [
        "",
        "<b>🧭 Импульс</b>",
        f"{a['momentum']:+.1f} п.п. за 3 месяца — {momentum_text}",
    ]
    if a["dispersion"] is not None:
        agree = "аналитики сильно расходятся" if a["dispersion"] > 50 else "аналитики в целом согласны"
        lines += ["", "<b>🎯 Разброс целей</b>", f"{a['dispersion']:.0f}% от средней цели — {agree}"]
    lines += ["", "<i>Мнение аналитиков — это не гарантия. Только для обучения.</i>"]
    return "\n".join(lines)


async def send_analyst(message: Message, ticker: str):
    """Данные аналитиков из core/analyst.py → карточка в Telegram."""
    loading = await message.answer("⏳ Собираю данные…")
    try:
        if len(ticker) > 12:
            raise TickerNotFound(ticker)
        a = await asyncio.to_thread(get_analyst, ticker)
        name, logo = await get_company_cached(ticker)
        text = analyst_text(ticker, name, a)
    except Exception:
        # Нет тикера, или по нему нет покрытия аналитиков (ETF, мелкие компании)
        log.exception("Ошибка /analyst %s", ticker)
        await loading.edit_text(
            f"❌ Нет данных аналитиков по <b>{escape(ticker)}</b>.\n"
            "Проверь тикер. У ETF и совсем маленьких компаний аналитиков может не быть."
        )
        return

    if logo:
        # Подпись к картинке — максимум 1024 символа: если длинно, показываем меньше изменений
        caption = text
        for n in range(10, 2, -1):
            caption = analyst_text(ticker, name, a, max_recent=n)
            if visible_length(caption) <= 1024:
                break
        if visible_length(caption) <= 1024:
            await message.answer_photo(banner_file(logo, ticker), caption=caption)
            await loading.delete()
            return
    # Без логотипа или текст слишком длинный — просто текст
    await loading.edit_text(text)


# ---------- /overview ----------

RECOMMENDATIONS = {
    "strong_buy": "Активно покупать 🟢🟢",
    "buy": "Покупать 🟢",
    "hold": "Держать 🟡",
    "underperform": "Хуже рынка 🟠",
    "sell": "Продавать 🔴",
}


COUNTRY_CODES = {
    "United States": "US", "Canada": "CA", "United Kingdom": "GB", "Germany": "DE",
    "France": "FR", "Netherlands": "NL", "Switzerland": "CH", "Ireland": "IE",
    "Sweden": "SE", "Denmark": "DK", "Norway": "NO", "Finland": "FI", "Spain": "ES",
    "Italy": "IT", "Belgium": "BE", "Luxembourg": "LU", "Japan": "JP", "China": "CN",
    "Hong Kong": "HK", "Taiwan": "TW", "South Korea": "KR", "India": "IN",
    "Singapore": "SG", "Australia": "AU", "Israel": "IL", "Brazil": "BR",
    "Mexico": "MX", "Argentina": "AR", "Bermuda": "BM", "Cayman Islands": "KY",
    "Uruguay": "UY", "Chile": "CL", "South Africa": "ZA", "Russia": "RU",
    "Kazakhstan": "KZ", "Azerbaijan": "AZ", "Turkey": "TR", "Greece": "GR",
}


def flag(country):
    """'United States' -> 🇺🇸. Флаг собирается из двух «букв-флагов» Unicode."""
    code = COUNTRY_CODES.get(country)
    if not code:
        return "🌍"
    return "".join(chr(0x1F1E6 + ord(letter) - ord("A")) for letter in code)


def big_number(value):
    """5210368901120 -> 5.21T"""
    if value is None:
        return "—"
    for limit, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if abs(value) >= limit:
            return f"{value / limit:.2f}{suffix}"
    return f"{value:,.0f}"


NO_DATA = "<i>нет данных</i>"


def num(value, fmt="{:.2f}"):
    """Число по шаблону или «нет данных»."""
    return NO_DATA if value is None else fmt.format(value)


def overview_text(ticker, o):
    def esc(value):
        return escape(value) if value else NO_DATA

    target = num(o["target_price"], "${:.2f}")
    # Насколько целевая цена выше/ниже текущей
    if o["price"] and o["target_price"]:
        target += f" ({(o['target_price'] / o['price'] - 1) * 100:+.1f}%)"

    sections = [
        # 1. Кто это
        f"🏢 <b>{escape(o['name'])}</b> ({ticker})\n"
        f"{flag(o['country'])} {esc(o['country'])}",

        # 2. Профиль
        "<b>📋 Профиль</b>\n"
        f"Сектор: {esc(o['sector'])}\n"
        f"Отрасль: {esc(o['industry'])}\n"
        f"Сотрудники: {num(o['employees'], '{:,}')}",

        # 3. Цена
        "<b>💵 Цена</b>\n"
        f"Сейчас: <b>{num(o['price'], '${:.2f}')}</b>\n"
        f"Мин. за год: {num(o['low_52w'], '${:.2f}')}\n"
        f"Макс. за год: {num(o['high_52w'], '${:.2f}')}",

        # 4. Оценка
        "<b>📊 Оценка</b>\n"
        f"Капитализация: {NO_DATA if o['market_cap'] is None else '$' + big_number(o['market_cap'])}\n"
        f"P/E: {num(o['pe'])}\n"
        f"Прогнозный P/E: {num(o['forward_pe'])}\n"
        f"Дивиденды: {num(o['dividend_yield'], '{:.2f}%')}",

        # 5. Аналитики
        "<b>🎯 Аналитики</b>\n"
        f"Целевая цена: {target}\n"
        f"Рекомендация: {RECOMMENDATIONS.get(o['recommendation'], NO_DATA)}"
        + (f" · <b>{o['score']}/10</b>" if o["score"] is not None else "")
        + (f"\nАналитиков: {o['analysts']}" if o["analysts"] else ""),
    ]
    # Разделы отделяем пустой строкой
    return "\n\n".join(sections)


async def send_overview(message: Message, ticker: str):
    """Собирает данные о компании (core/overview.py) и отправляет карточку."""
    loading = await message.answer("⏳ Собираю данные…")
    try:
        if len(ticker) > 12:
            raise TickerNotFound(ticker)
        o = await asyncio.to_thread(get_overview, ticker)
        if not o.get("name"):  # для несуществующего тикера Yahoo не даёт название
            raise TickerNotFound(ticker)
        # Название уже есть в данных overview — второй раз Yahoo не спрашиваем
        _name, logo = await get_company_cached(ticker, name=o["name"])
    except TickerNotFound:
        await loading.edit_text(f"❌ Не нашёл тикер <b>{escape(ticker)}</b>. Пример: /overview AAPL")
        return
    except Exception:
        log.exception("Ошибка /overview %s", ticker)
        await loading.edit_text("⚠️ Не удалось получить данные. Попробуй позже.")
        return

    text = overview_text(ticker, o)
    if logo:
        await message.answer_photo(banner_file(logo, ticker), caption=text)
        await loading.delete()
    else:
        await loading.edit_text(text)


async def send_price_card(message: Message, ticker: str):
    """Собирает данные и отправляет карточку с ценой, логотипом и кнопками."""
    period = "1d"

    loading = await message.answer("⏳ Собираю данные…")
    try:
        if len(ticker) > 12:  # таких длинных тикеров не бывает
            raise TickerNotFound(ticker)
        # Сначала цена: если тикера нет, дальше не идём
        price, change, change_pct = await asyncio.to_thread(get_price_change, ticker, period)
        name, logo = await get_company_cached(ticker)
    except TickerNotFound:
        await loading.edit_text(f"❌ Не нашёл тикер <b>{escape(ticker)}</b>. Пример: /price AAPL")
        return
    except Exception:
        log.exception("Ошибка /price %s", ticker)
        await loading.edit_text("⚠️ Не удалось получить данные. Попробуй позже.")
        return

    text = price_text(name, ticker, period, price, change, change_pct)
    keyboard = period_keyboard(ticker, period)

    # Картинка карточки: график, а если он не построился — логотип
    picture = await get_chart(ticker, period, logo) or (make_banner(logo) if logo else None)
    if picture:
        await message.answer_photo(
            BufferedInputFile(picture, filename=f"{ticker}.png"),
            caption=text,
            reply_markup=keyboard,
        )
        await loading.delete()
    else:
        await loading.edit_text(text, reply_markup=keyboard)


async def get_chart(ticker, period, logo=None):
    """График из core/chart.py. Если не получилось — None (карточка всё равно придёт)."""
    try:
        return await asyncio.to_thread(make_chart, ticker, period, logo)
    except Exception:
        log.exception("Не удалось построить график %s %s", ticker, period)
        return None


@router.callback_query(F.data.startswith("price:"))
async def price_period(callback: CallbackQuery):
    """Нажатие на кнопку периода: меняем и цифры, и график."""
    _, ticker, period = callback.data.split(":")

    try:
        name, logo = await get_company_cached(ticker)
        price, change, change_pct = await asyncio.to_thread(get_price_change, ticker, period)
    except Exception:
        log.exception("Ошибка кнопки периода %s %s", ticker, period)
        # Окошко по центру экрана — пользователь поймёт, почему ничего не изменилось
        await callback.answer(
            "⚠️ Yahoo Finance сейчас не отдаёт историю цен. Попробуй через минуту.", show_alert=True
        )
        return
    await callback.answer()

    text = price_text(name, ticker, period, price, change, change_pct)
    keyboard = period_keyboard(ticker, period)

    if not callback.message.photo:
        # Карточка без картинки — меняем только текст
        await callback.message.edit_text(text, reply_markup=keyboard)
        return

    chart = await get_chart(ticker, period, logo)
    if chart:
        # Заменяем картинку на новый график вместе с подписью
        await callback.message.edit_media(
            InputMediaPhoto(
                media=BufferedInputFile(chart, filename=f"{ticker}_{period}.png"),
                caption=text,
            ),
            reply_markup=keyboard,
        )
    else:
        await callback.message.edit_caption(caption=text, reply_markup=keyboard)


# ---------- Заглушки ----------

# Команды пока отвечают «в разработке».
@router.message(Command("thesis", "watchlist"))
async def coming_soon(message: Message, command: CommandObject):
    await message.answer(COMING_SOON.format(cmd=command.command))


# Должен быть последним: ловит все остальные сообщения
@router.message()
async def fallback(message: Message):
    await message.answer("Не понял 🤔 Открой /help, чтобы увидеть команды")
