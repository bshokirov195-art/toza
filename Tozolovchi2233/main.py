# -*- coding: utf-8 -*-
import os, re, asyncio, logging
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatType, ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import CommandStart
from aiogram.types import (
    Message, ChatPermissions,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ChatMemberUpdated
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")

# ================== TOKEN ==================
BOT_TOKEN = "8438150973:AAFRWBAZNvviXVBvD-MV6HudOJNIEbiJuZc"

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

# ============== FAYLLAR ==============
ADMIN_CHATS_FILE = "admin_chats.txt"            # chat_id lar
ADMIN_CHATS_LIST_FILE = "admin_chats_list.txt"  # @public username lar
WELCOMED_FILE = "welcomed_chats.txt"            # bir martalik “tayyorman” yuborilgan chatlar

def _append_unique(path: str, line: str):
    line = line.strip()
    if not line:
        return
    data = set()
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            data = {x.strip() for x in f if x.strip()}
    if line not in data:
        data.add(line)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(sorted(data)))

def _exists_in_file(path: str, line: str) -> bool:
    if not os.path.exists(path):
        return False
    with open(path, "r", encoding="utf-8") as f:
        return line.strip() in {x.strip() for x in f if x.strip()}

async def _write_admin_files(chat_id: int, username: str | None):
    _append_unique(ADMIN_CHATS_FILE, str(chat_id))
    if username:
        tag = username if username.startswith("@") else "@" + username
        _append_unique(ADMIN_CHATS_LIST_FILE, tag)

# ============= PRIVATE UI =============
def add_to_group_url(username: str) -> str:
    return f"https://t.me/{username}?startgroup=true"

WELCOME_BODY = (
    "👮‍♂️ <b>Guruh yordamchisi</b>\n"
    "• 🔗 Havola va <code>@username</code> reklamalarini tozalayman\n"
    "• 🚫 Spam xabarlarni o‘chiraman\n"
    "• 🧹 Kirdi-chiqdi servis xabarlarini o‘chiraman\n"
    "• 🤐 Qoida buzganlarni 30 daqiqaga yozolmaydigan qilaman\n\n"
    "To‘liq ishlashi uchun meni guruhingizga qo‘shib, <b>Admin</b> qiling."
)

@dp.message(CommandStart(), F.chat.type == ChatType.PRIVATE)
async def start_private(m: Message):
    me = await bot.get_me()
    name = m.from_user.full_name or "foydalanuvchi"
    mention = f'<a href="tg://user?id={m.from_user.id}">{name}</a>'
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="➕ Guruhga qo‘shish", url=add_to_group_url(me.username))
    ]])
    await m.reply(f"Salom, {mention}!\n\n{WELCOME_BODY}", reply_markup=kb, disable_web_page_preview=True)

@dp.message(F.chat.type == ChatType.PRIVATE, F.text)
async def any_private(m: Message):
    await start_private(m)

# ======= ADMINLIKNI SEZISH: bir marta tanishtirish =======
GROUP_WELCOME = (
    "✅ <b>Admin berildi — ishga tayyorman</b>\n"
    "Quyidagilarni avtomatik bajaraman:\n"
    "• 🔗 Havola va <code>@username</code> bo‘lgan reklamalarni o‘chiraman\n"
    "• 🧹 Kirib-chiqqan servis xabarlarini o‘chiraman\n"
    "• ⛔ Reklama tashlaganlarni 30 daqiqaga yozolmaydigan qilaman\n\n"
    "ℹ️ Tizim jim ishlaydi. Qo‘shimcha sozlash talab qilinmaydi."
)

@dp.my_chat_member()
async def on_my_status(upd: ChatMemberUpdated):
    chat = upd.chat
    st = upd.new_chat_member.status
    logging.info("MY_STATUS chat=%s status=%s", chat.id, st)
    if st in ("administrator", "creator"):
        username = getattr(chat, "username", None)
        await _write_admin_files(chat.id, username)
        key = str(chat.id)
        if not _exists_in_file(WELCOMED_FILE, key):
            _append_unique(WELCOMED_FILE, key)
            try:
                await bot.send_message(chat.id, GROUP_WELCOME, disable_web_page_preview=True)
            except Exception as e:
                logging.warning("welcome send fail: %s", e)

# ============== REKLAMA DETEKTORI ==============
URL_REGEX = re.compile(
    r"(?i)\b("
    r"https?://\S+|"                # http/https
    r"www\.\S+|"                    # www.
    r"(?:t\.me|telegram\.me)/\S+|"  # t.me/...
    r"(?:t\.me/joinchat|\+)[A-Za-z0-9_\-]+|"  # invite
    r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}"      # oddiy domen
    r")\b"
)
MENTION_REGEX = re.compile(r"@\w{3,}")

AD_ENTITY_TYPES = {"url", "text_link", "mention"}

def starts_with_at(text: str) -> bool:
    t = (text or "").lstrip()
    return t.startswith("@") and len(t) >= 2

def has_advert(msg: Message) -> bool:
    text = (msg.text or msg.caption or "")

    # 1) Matn @ bilan boshlansa
    if starts_with_at(text):
        return True

    # 2) Entity’lar orqali: url, text_link, mention
    for ent in (msg.entities or []):
        if ent.type in AD_ENTITY_TYPES:
            return True
    for ent in (msg.caption_entities or []):
        if ent.type in AD_ENTITY_TYPES:
            return True

    # 3) Regex orqali: http(s), www, domen, t.me
    if URL_REGEX.search(text):
        return True

    # 4) Ehtiyot chorasi: qolgan @username lar
    if MENTION_REGEX.search(text):
        return True

    return False

def in_group(msg: Message) -> bool:
    return msg.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)

# ============== SERVISLARNI O‘CHIRISH ==============
@dp.message(F.new_chat_members)
async def del_join(m: Message):
    if in_group(m):
        try: await m.delete()
        except Exception: pass

@dp.message(F.left_chat_member)
async def del_left(m: Message):
    if in_group(m):
        try: await m.delete()
        except Exception: pass

@dp.message(F.group_chat_created | F.supergroup_chat_created | F.pinned_message | F.video_chat_scheduled)
async def del_service(m: Message):
    if in_group(m):
        try: await m.delete()
        except Exception: pass

# ============== REKLAMANI O‘CHIRISH + CHEKLASH ==============
@dp.message()
async def catch_ads(m: Message):
    if not in_group(m):
        return
    if not m.from_user or m.from_user.is_bot:
        return

    if has_advert(m):
        # 1) xabarni o‘chir
        try: await m.delete()
        except Exception: pass

        # 2) 30 daqiqaga cheklash
        until = datetime.now(timezone.utc) + timedelta(minutes=30)
        perms = ChatPermissions(
            can_send_messages=False,
            can_send_audios=False,
            can_send_documents=False,
            can_send_photos=False,
            can_send_videos=False,
            can_send_video_notes=False,
            can_send_voice_notes=False,
            can_send_polls=False,
            can_send_other_messages=False,
            can_add_web_page_previews=False
        )
        try:
            await bot.restrict_chat_member(m.chat.id, m.from_user.id, permissions=perms, until_date=until)
        except Exception: pass

        # 3) ogohlantirish
        name = m.from_user.full_name
        mention = f'<a href="tg://user?id={m.from_user.id}">{name}</a>'
        warn = (
            "🚫 <b>Reklama taqiqlangan</b>\n"
            f"{mention}, havola yoki <code>@</code> yubormang.\n"
            "⏳ Yozish cheklovi: <b>30 daqiqa</b>."
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="👤 Ishonchli odam qo‘shish", url="https://t.me/Muhammad_iskandarov")
        ]])
        try:
            await bot.send_message(m.chat.id, warn, reply_markup=kb, disable_web_page_preview=True)
        except Exception: pass

# ================= RUN =================
async def main():
    # Faqat kerakli update turlari
    allowed = dp.resolve_used_update_types()  # odatda: ['message','my_chat_member']
    logging.info("Allowed updates: %s", allowed)
    await dp.start_polling(bot, allowed_updates=allowed)

if __name__ == "__main__":
    asyncio.run(main())
