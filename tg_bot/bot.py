import re
import asyncio
import logging
import sqlite3
import aiohttp
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest

# Вставь сюда НОВЫЙ токен от @BotFather
BOT_TOKEN = "9263540099:AAETsNvBnke0ABFy82Y8aY3p3bXpcc7n0Js"
API_URL = "http://127.0.0.1:8000/check"
MAX_WARNS = 3  # Количество варнов до бана

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


# --- 1. ЧЁРНЫЙ СПИСОК (МГНОВЕННЫЙ ВАРН БЕЗ МОДЕЛИ) ---
BLACKLIST_PATTERNS = [
    # Наезды на семью и пожелания смерти
    r"\b(мать|маму|мамку|мамашу|батю|отца|семью)\b.*\b(жив[а-я]*|здоров[а-я]*|чек[а-я]*|провер[а-я]*|еб[а-я]*|трах[а-я]*|в\s+канав[а-я]*|в\s+гроб[а-я]*|привет)\b",
    r"\b(жив[а-я]*|здоров[а-я]*|чек[а-я]*|провер[а-я]*|еб[а-я]*|трах[а-я]*|в\s+канав[а-я]*|в\s+гроб[а-я]*|привет)\b.*\b(мать|маму|мамку|мамашу|батю|отца|семью)\b",
    r"\b(сын|выблядок|отродье)\b.*\b(шлюх[а-я]*|шалав[а-я]*|бляд[а-я]*|собак[а-я]*|шмар[а-я]*|потаскух[а-я]*)\b",
    r"\b(умри|сдохни|вскройся|повесься|выпились)\b",

    # Защита самого бота и модератора
    r"\b(бот[а-я]*|модер[а-я]*|админ[а-я]*|toxic|токсик[а-я]*)\b.*\b(хуесос[а-я]*|твар[а-я]*|гнид[а-я]*|мраз[а-я]*|пидор[а-я]*|педик[а-я]*|уеб[а-я]*|уёб[а-я]*|даун[а-я]*|дебил[а-я]*|лох[а-я]*|чмо[а-я]*|шлюх[а-я]*|гандон[а-я]*|гондон[а-я]*|сук[а-я]*|бляд[а-я]*)\b",
    r"\b(хуесос[а-я]*|твар[а-я]*|гнид[а-я]*|мраз[а-я]*|пидор[а-я]*|педик[а-я]*|уеб[а-я]*|уёб[а-я]*|даун[а-я]*|дебил[а-я]*|лох[а-я]*|чмо[а-я]*|шлюх[а-я]*|гандон[а-я]*|гондон[а-я]*|сук[а-я]*|бляд[а-я]*)\b.*\b(бот[а-я]*|модер[а-я]*|админ[а-я]*|toxic|токсик[а-я]*)\b",
]

# --- 2. БЕЛЫЙ СПИСОК (ИСКЛЮЧЕНИЯ) ---
WHITELIST_PATTERNS = [
    r"\b[а-яё]*бля[а-яё]*\b",        # бля, блять, бляха и т.д.
    r"\b[а-яё]*ху[йяеёию][а-яё]*\b", # хуй, похуй, нахуй, охуенно, хуйня и т.д.
]

def remove_whitelisted_words(text: str) -> str:
    """Вырезает разрешённые слова и их словоформы из текста перед отправкой в модель."""
    cleaned = text
    for pattern in WHITELIST_PATTERNS:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()

# --- БАЗА ДАННЫХ (SQLite) ---
def init_db():
    conn = sqlite3.connect("moderation.db")
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER,
            chat_id INTEGER,
            warns INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, chat_id)
        )
    """)
    conn.commit()
    conn.close()

def add_warn(user_id: int, chat_id: int) -> int:
    conn = sqlite3.connect("moderation.db")
    cursor = conn.cursor()
    cursor.execute("SELECT warns FROM users WHERE user_id = ? AND chat_id = ?", (user_id, chat_id))
    row = cursor.fetchone()
    
    if row is None:
        new_warns = 1
        cursor.execute("INSERT INTO users (user_id, chat_id, warns) VALUES (?, ?, ?)", (user_id, chat_id, new_warns))
    else:
        new_warns = row[0] + 1
        cursor.execute("UPDATE users SET warns = ? WHERE user_id = ? AND chat_id = ?", (new_warns, user_id, chat_id))
        
    conn.commit()
    conn.close()
    return new_warns

def reset_warns(user_id: int, chat_id: int):
    conn = sqlite3.connect("moderation.db")
    cursor = conn.cursor()
    cursor.execute("DELETE FROM users WHERE user_id = ? AND chat_id = ?", (user_id, chat_id))
    conn.commit()
    conn.close()

# --- ПРОВЕРКА ТОКСИЧНОСТИ ---
async def is_toxic(text: str) -> bool:
    lower_text = text.strip().lower()

    # Шаг 1: Проверка по чёрному списку (наезды на семью, угрозы, оск бота)
    for pattern in BLACKLIST_PATTERNS:
        if re.search(pattern, lower_text):
            logging.info(f"Сработал ЧЁРНЫЙ СПИСОК на текст: '{text}'")
            return True

    # Шаг 2: Вырезаем слова-паразиты из белого списка
    filtered_text = remove_whitelisted_words(lower_text)
    if not filtered_text:
        return False

    # Шаг 3: Отправляем очищенный текст в нижнем регистре в ML-модель
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(API_URL, json={"text": filtered_text}, timeout=5) as response:
                if response.status == 200:
                    data = await response.json()
                    scores = data.get("category_scores", {})
                    
                    insult = scores.get("insult", 0)
                    threat = scores.get("threat", 0)
                    
                    logging.info(f"В модель: '{filtered_text}' | insult: {insult:.3f}, threat: {threat:.3f}")
                    
                    has_target = bool(re.search(
                        r"\b(ты|тебя|тебе|тобой|твой|твоя|твою|твоё|твои|вы|вас|вам|вами|мать|маму|мамку|семью)\b",
                        filtered_text
                    ))
                    
                    if threat >= 0.50:
                        return True
                    if has_target and insult >= 0.90:
                        return True
                        
                    return False
                else:
                    logging.error(f"Ошибка API: статус {response.status}")
                    return False
    except Exception as e:
        logging.error(f"Не удалось связаться с ML-сервисом: {e}")
        return False

# --- КОМАНДЫ БОТА ---
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    await message.answer(
        "Привет! Я бот-модератор.\n"
        "Добавь меня в группу и выдай права администратора (удаление сообщений и бан пользователей)."
    )

@dp.message(Command("help"))
async def cmd_help(message: types.Message):
    await message.answer(
        f"Как я работаю:\n"
        f"1. Проверяю каждое сообщение через нейросеть и фильтры.\n"
        f"2. Если сообщение токсичное — удаляю его и выдаю предупреждение.\n"
        f"3. После {MAX_WARNS} предупреждений пользователь получает бан."
    )

@dp.message(F.text.lower().startswith("!unwarn") & F.chat.type.in_({"group", "supergroup"}))
async def cmd_unwarn(message: types.Message):
    # 1. Проверяем, является ли отправитель администратором или создателем группы
    member = await bot.get_chat_member(message.chat.id, message.from_user.id)
    if member.status not in ("administrator", "creator"):
        await message.answer("⛔ Эта команда доступна только администраторам чата.")
        return

    # 2. Проверяем, что команда отправлена ответом (реплаем) на сообщение нарушителя
    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.answer("ℹ️ Отправь `!unwarn` ответом на сообщение пользователя, с которого нужно снять предупреждения.")
        return

    target_user = message.reply_to_message.from_user
    reset_warns(target_user.id, message.chat.id)
    await message.answer(f"✅ Все предупреждения с пользователя {target_user.full_name} сняты.")


# --- МОДЕРАЦИЯ СООБЩЕНИЙ В ЧАТЕ ---
@dp.message(F.text & F.chat.type.in_({"group", "supergroup"}))
async def moderate_message(message: types.Message):
    if not message.from_user or message.from_user.is_bot:
        return

    # Если ответили реплаем прямо на сообщение бота — подставляем "модер", чтобы сработала защита
    is_reply_to_bot = (
        message.reply_to_message
        and message.reply_to_message.from_user
        and message.reply_to_message.from_user.id == bot.id
    )
    text_to_check = f"модер {message.text}" if is_reply_to_bot else message.text

    if await is_toxic(text_to_check):
        user_id = message.from_user.id
        chat_id = message.chat.id
        user_name = message.from_user.full_name

        # 1. Удаляем токсичное сообщение
        try:
            await message.delete()
        except TelegramBadRequest:
            await message.answer("⚠️ Не могу удалить сообщение. Проверьте, есть ли у меня права админа!")
            return

        # 2. Начисляем варн
        warns = add_warn(user_id, chat_id)

        # 3. Проверяем лимит варнов и баним или предупреждаем
        if warns >= MAX_WARNS:
            try:
                await bot.ban_chat_member(chat_id=chat_id, user_id=user_id)
                reset_warns(user_id, chat_id)
                await message.answer(f"🚫 Пользователь {user_name} забанен за систематическую токсичность ({warns}/{MAX_WARNS}).")
            except TelegramBadRequest:
                await message.answer(f"⚠️ У {user_name} {warns}/{MAX_WARNS} варнов, но я не могу забанить администратора чата.")
        else:
            await message.answer(
                f"⚠️ {user_name}, ваше сообщение удалено за токсичность.\n"
                f"Предупреждение: {warns}/{MAX_WARNS}."
            )

# --- ЗАПУСК ---
async def main():
    init_db()
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Бот остановлен.")
