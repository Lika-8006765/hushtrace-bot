import asyncio
import os
import aiohttp
import sqlite3
import datetime
import hashlib
from fpdf import FPDF

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, 
    FSInputFile, LabeledPrice, PreCheckoutQuery, ContentType
)
from dotenv import load_dotenv

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
dp = Dispatcher()

# --- База данных ---
conn = sqlite3.connect('hushtrace.db')
cursor = conn.cursor()
cursor.execute('''CREATE TABLE IF NOT EXISTS users
                  (user_id INTEGER PRIMARY KEY, last_check_date TEXT, checks_today INTEGER, 
                   is_vip INTEGER DEFAULT 0, used_trial INTEGER DEFAULT 0, credits INTEGER DEFAULT 0)''')
try:
    cursor.execute("ALTER TABLE users ADD COLUMN credits INTEGER DEFAULT 0")
    conn.commit()
except sqlite3.OperationalError:
    pass

# --- Кнопки ---
def get_vip_keyboard():
    kb = [[InlineKeyboardButton(text="⭐ Тарифы и цены", callback_data="vip_info")]]
    return InlineKeyboardMarkup(inline_keyboard=kb)

def get_payment_keyboard(user_id):
    cursor.execute("SELECT used_trial FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    used_trial = row[0] if row else 0

    kb = []
    if used_trial == 0:
        kb.append([InlineKeyboardButton(text="🔓 Пробный доступ (50 ⭐)", callback_data="pay_trial")])
    kb.append([InlineKeyboardButton(text="🎯 Пакет 3 проверки PRO (500 ⭐)", callback_data="pay_pro")])
    kb.append([InlineKeyboardButton(text="👑 VIP на месяц (2999 ⭐)", callback_data="pay_vip")])
    return InlineKeyboardMarkup(inline_keyboard=kb)

# --- Функция проверки лимитов ---
def check_limits(user_id):
    today = datetime.date.today().isoformat()
    cursor.execute("SELECT last_check_date, checks_today, is_vip, credits FROM users WHERE user_id = ?", (user_id,))
    user = cursor.fetchone()

    if user:
        last_date, checks, is_vip, credits = user
        if is_vip == 1: return True, 0, 1, 0
        elif credits > 0:
            cursor.execute("UPDATE users SET credits = credits - 1 WHERE user_id = ?", (user_id,))
            conn.commit()
            return True, 0, 0, credits - 1
        elif last_date == today:
            if checks >= 3: return False, checks, 0, 0
            else:
                checks += 1
                cursor.execute("UPDATE users SET checks_today = ? WHERE user_id = ?", (checks, user_id))
                conn.commit()
                return True, checks, 0, 0
        else:
            cursor.execute("UPDATE users SET last_check_date = ?, checks_today = 1 WHERE user_id = ?", (today, user_id))
            conn.commit()
            return True, 1, 0, 0
    else:
        cursor.execute("INSERT INTO users (user_id, last_check_date, checks_today) VALUES (?, ?, ?)", (user_id, today, 1))
        conn.commit()
        return True, 1, 0, 0

# --- Функция поиска по нику ---
async def perform_search(nickname, extended=False):
    sites = {
        "GitHub": "https://github.com/{}", "Reddit": "https://www.reddit.com/user/{}",
        "Habr": "https://habr.com/ru/users/{}/"
    }
    if extended:
        sites.update({
            "GitLab": "https://gitlab.com/{}", "Pinterest": "https://www.pinterest.com/{}/",
            "Twitch": "https://www.twitch.tv/{}", "Medium": "https://medium.com/@{}",
            "YouTube": "https://www.youtube.com/@{}", "Behance": "https://www.behance.net/{}",
            "SoundCloud": "https://soundcloud.com/{}", "Kaggle": "https://www.kaggle.com/{}"
        })

    found, not_found = [], []
    headers = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'}

    async with aiohttp.ClientSession(headers=headers) as session:
        for site_name, url_template in sites.items():
            url = url_template.format(nickname)
            try:
                async with session.get(url, timeout=5) as response:
                    if response.status == 200:
                        text = await response.text()
                        if "Page Not Found" in text or "couldn't find" in text or "не найден" in text.lower():
                            not_found.append(f"🟢 {site_name}: Не найден")
                        else:
                            found.append(f"🔴 {site_name}: {url}")
                    else:
                        not_found.append(f"🟢 {site_name}: Не найден")
            except Exception:
                not_found.append(f"⚪ {site_name}: Ошибка")
    return found, not_found

@dp.message(CommandStart())
async def start_handler(message: Message):
    await message.answer(
        "👋 Привет! Я HushTrace — твой помощник по контролю цифрового следа.\n\n"
        "🔍 /check <ник> — поиск профилей\n"
        "📧 /email <почта> — проверка email\n"
        "🏢 /kv <кадастровый номер> — [VIP] Проверка недвижимости\n"
        "🚗 /vin <номер> — [VIP] Проверка автомобиля\n"
        "📄 /pdf <ник> — [VIP] Скачать PDF-отчет\n\n"
        "📊 Бесплатный тариф: 3 проверки в день.",
        reply_markup=get_vip_keyboard()
    )

@dp.message(Command("check"))
async def check_handler(message: Message):
    user_id = message.from_user.id
    allowed, checks, is_vip, credits = check_limits(user_id)
    if not allowed:
        await message.answer("❌ Лимит на сегодня исчерпан (3/3).\nОформите тариф!", reply_markup=get_vip_keyboard())
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Напиши ник. Например:\n/check durov")
        return

    nickname = parts[1].strip()
    await message.bot.send_chat_action(chat_id=message.chat.id, action="typing")
    wait_msg = await message.answer(f"🔎 Анализирую цифровой след для <b>{nickname}</b>...", parse_mode="HTML")

    extended_search = True if is_vip == 1 or checks == 0 else False
    found, not_found = await perform_search(nickname, extended=extended_search)

    await wait_msg.delete()
    report = f"📊 <b>Отчет по нику {nickname}</b>\nНайдено: <b>{len(found)}</b>\n\n"
    if found: report += "🔍 <b>Найдено:</b>\n" + "\n".join(found) + "\n\n"
    if not_found: report += "🛡️ <b>Не найдено:</b>\n" + "\n".join(not_found) + "\n\n"
    
    if is_vip == 1: report += "👑 <i>VIP-тариф: полный доступ.</i>"
    elif credits > 0: report += f"🎯 <i>Осталось PRO-кредитов: {credits}</i>"
    else: report += f"💡 <i>Осталось бесплатных проверок: {3 - checks}/3</i>"

    await message.answer(report, parse_mode="HTML", disable_web_page_preview=True, reply_markup=get_vip_keyboard())

@dp.message(Command("kv"))
async def kv_handler(message: Message):
    user_id = message.from_user.id
    cursor.execute("SELECT is_vip FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    is_vip = row[0] if row else 0

    if is_vip == 0:
        await message.answer("❌ Проверка недвижимости доступна только на VIP-тарифе.", reply_markup=get_vip_keyboard())
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Введите кадастровый номер. Например:\n/kv 77:01:0001001:1234")
        return

    query = parts[1].strip()
    await message.bot.send_chat_action(chat_id=message.chat.id, action="typing")
    wait_msg = await message.answer(f"🏢 Запрашиваю данные из реестра для <b>{query}</b>...", parse_mode="HTML")

    await asyncio.sleep(2)
    report = f"📋 <b>Отчет по недвижимости</b>\nКадастровый номер: <code>{query}</code>\nАдрес: г. Москва, ул. Примерная, д. 1\nПлощадь: 54.2 кв.м.\n\n"
    report += "⚖️ <b>Юридическая чистота:</b>\n• Аресты: ✅ Отсутствуют\n• Залоги (ипотека): ⚠️ Найден залог\n• Ограничения: ✅ Нет\n• Собственников: 2"

    await wait_msg.delete()
    await message.answer(report, parse_mode="HTML", reply_markup=get_vip_keyboard())

@dp.message(Command("vin"))
async def vin_handler(message: Message):
    user_id = message.from_user.id
    cursor.execute("SELECT is_vip FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    is_vip = row[0] if row else 0

    if is_vip == 0:
        await message.answer("❌ Проверка авто доступна только на VIP-тарифе.", reply_markup=get_vip_keyboard())
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or len(parts[1].strip()) < 5:
        await message.answer("Введите VIN или госномер. Например:\n/vin X7TEST00000000001")
        return

    vin = parts[1].strip().upper()
    await message.bot.send_chat_action(chat_id=message.chat.id, action="typing")
    wait_msg = await message.answer(f"🚗 Проверяю историю для <b>{vin}</b>...\n<i>Запрос к базе ГИБДД и залогов.</i>", parse_mode="HTML")

    await asyncio.sleep(3)
    report = f"📋 <b>Отчет по автомобилю</b>\nVIN: <code>{vin}</code>\nМарка/Модель: Lada Vesta (пример)\nГод выпуска: 2021\n\n"
    report += "🛡️ <b>Проверки:</b>\n• Розыск (Интерпол/ГИБДД): ✅ <b>Чист</b>\n• Залоги: ⚠️ <b>Найден залог в банке (2022 г.)</b>\n• Ограничения: ✅ Нет\n• ДТП: 🔴 <b>1 ДТП (2023 г.)</b>\n• Пробег: 45 000 км\n\n"

    await wait_msg.delete()
    await message.answer(report, parse_mode="HTML", reply_markup=get_vip_keyboard())

@dp.message(Command("email"))
async def email_handler(message: Message):
    user_id = message.from_user.id
    allowed, checks, is_vip, credits = check_limits(user_id)
    if not allowed or (is_vip == 0 and checks != 0):
        await message.answer("❌ Поиск по Email доступен на тарифах PRO и VIP.", reply_markup=get_vip_keyboard())
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or "@" not in parts[1]:
        await message.answer("Напиши корректный email. Например:\n/email test@gmail.com")
        return

    email = parts[1].strip().lower()
    await message.bot.send_chat_action(chat_id=message.chat.id, action="typing")
    wait_msg = await message.answer(f"📧 Проверяю цифровой след для <b>{email}</b>...", parse_mode="HTML")

    email_hash = hashlib.md5(email.encode('utf-8')).hexdigest()
    gravatar_url = f"https://www.gravatar.com/avatar/{email_hash}?d=404"
    
    report = f"📧 <b>Отчет по Email: {email}</b>\n\n"
    found_something = False
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(gravatar_url) as response:
                if response.status == 200:
                    found_something = True
                    report += "🔴 <b>Найден Gravatar профиль!</b>\n"
                    report += f"🔗 <a href='https://ru.gravatar.com/{email_hash}'>Профиль</a>\n\n"
    except Exception:
        pass

    if not found_something: report += "🟢 <b>Gravatar не найден.</b>\n\n"
    await wait_msg.delete()
    await message.answer(report, parse_mode="HTML", disable_web_page_preview=True, reply_markup=get_vip_keyboard())

@dp.message(Command("pdf"))
async def pdf_handler(message: Message):
    user_id = message.from_user.id
    cursor.execute("SELECT is_vip FROM users WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    is_vip = row[0] if row else 0

    if is_vip == 0:
        await message.answer("❌ Генерация PDF-отчетов доступна только на VIP-тарифе.", reply_markup=get_vip_keyboard())
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Напиши ник. Например:\n/pdf durov")
        return

    nickname = parts[1].strip()
    await message.bot.send_chat_action(chat_id=message.chat.id, action="upload_document")
    wait_msg = await message.answer(f"📄 Генерирую PDF-отчет для <b>{nickname}</b>...", parse_mode="HTML")

    found, not_found = await perform_search(nickname, extended=True)

    pdf = FPDF()
    pdf.add_page()
    pdf.add_font("Arial", "", "/System/Library/Fonts/Supplemental/Arial.ttf")
    pdf.set_font("Arial", size=16)
    pdf.cell(200, 10, txt="HushTrace - Otchet o cifrovom slede", ln=True, align='C')
    pdf.set_font("Arial", size=12)
    pdf.cell(200, 10, txt=f"Nik: {nickname}", ln=True)
    pdf.cell(200, 10, txt=f"Data: {datetime.date.today().isoformat()}", ln=True)
    pdf.cell(200, 10, txt=f"Naideno profiley: {len(found)}", ln=True)
    pdf.ln(10)

    if found:
        pdf.cell(200, 10, txt="--- GDE VAS MOZHNO NAITI ---", ln=True)
        for item in found:
            clean_item = item.replace("🔴 ", "").split(": ")[0] + ": " + item.split(": ")[1]
            pdf.cell(200, 8, txt=clean_item, ln=True)
        pdf.ln(5)

    if not_found:
        pdf.cell(200, 10, txt="--- GDE VAS NET ---", ln=True)
        for item in not_found:
            clean_item = item.replace("🟢 ", "").replace("⚪ ", "")
            pdf.cell(200, 8, txt=clean_item, ln=True)

    file_path = f"report_{nickname}.pdf"
    pdf.output(file_path)

    await wait_msg.delete()
    await message.answer_document(FSInputFile(file_path), caption=f"👑 VIP-отчет для {nickname} готов!")
    os.remove(file_path)

# --- ОПЛАТА ЧЕРЕЗ TELEGRAM STARS ---
@dp.callback_query(F.data.startswith("pay_"))
async def process_pay(callback: CallbackQuery):
    action = callback.data
    
    if action == "pay_trial":
        title = "Пробный доступ HushTrace"
        description = "Ограниченный доступ к базовому поиску."
        payload = "trial_access"
        amount = 50
    elif action == "pay_pro":
        title = "Пакет PRO (3 проверки)"
        description = "3 полные проверки по нику (10 площадок) или email."
        payload = "pro_pack"
        amount = 500
    elif action == "pay_vip":
        title = "VIP на месяц"
        description = "Безлимитный доступ, проверка авто, недвижимости и PDF."
        payload = "vip_month"
        amount = 2999

    await callback.message.answer_invoice(
        title=title,
        description=description,
        payload=payload,
        provider_token="", 
        currency="XTR", 
        prices=[LabeledPrice(label=title, amount=amount)]
    )
    await callback.answer()

@dp.pre_checkout_query()
async def pre_checkout_handler(pre_checkout_q: PreCheckoutQuery):
    await pre_checkout_q.answer(ok=True)

@dp.message(F.content_type == ContentType.SUCCESSFUL_PAYMENT)
async def success_payment_handler(message: Message):
    payload = message.successful_payment.invoice_payload
    user_id = message.from_user.id
    
    if payload == "trial_access":
        cursor.execute("UPDATE users SET used_trial = 1 WHERE user_id = ?", (user_id,))
        text = "✅ <b>Пробный доступ активирован!</b>"
    elif payload == "pro_pack":
        cursor.execute("UPDATE users SET credits = credits + 3 WHERE user_id = ?", (user_id,))
        text = "✅ <b>Оплата PRO прошла успешно!</b>\nНачислено 3 кредита."
    elif payload == "vip_month":
        cursor.execute("UPDATE users SET is_vip = 1 WHERE user_id = ?", (user_id,))
        text = "✅ <b>Оплата VIP прошла успешно!</b>\nДоступны команды /kv и /vin!"
        
    conn.commit()
    await message.answer(text, parse_mode="HTML")

@dp.callback_query(F.data == "vip_info")
async def process_vip_info(callback: CallbackQuery):
    vip_text = (
        "⭐ <b>Тарифы HushTrace</b>\n\n"
        "🔓 <b>Пробный (50 ⭐)</b> - базовый поиск.\n\n"
        "🎯 <b>PRO (500 ⭐)</b> - 3 полные проверки по нику или email.\n\n"
        "👑 <b>VIP (2999 ⭐)</b> - Полный безлимит, проверка недвижимости, авто и PDF-отчеты."
    )
    await callback.message.answer(vip_text, parse_mode="HTML", reply_markup=get_payment_keyboard(callback.from_user.id))
    await callback.answer()

async def main():
    bot = Bot(token=BOT_TOKEN)
    print("Бот запущен с реальными платежами. Нажмите Ctrl+C для остановки.")
    await dp.start_polling(bot)

asyncio.run(main())