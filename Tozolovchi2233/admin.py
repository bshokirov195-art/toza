# -*- coding: utf-8 -*-
import os
import io
import asyncio
import inspect
import logging
import tempfile
from functools import wraps
from typing import List, Dict, Tuple

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode, ContentType
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    Message, CallbackQuery,
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton,
    InputMediaPhoto, InputMediaVideo, InputMediaAudio, InputMediaDocument,
    FSInputFile,
)

from db import init_db, get_admin_chats, count_admin_chats

# ------------ LOGGING ------------
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")

# ------------ TOKENLAR ------------
# Admin panel bot (polling shu bilan yuradi)
BOT_TOKEN = "8311997797:AAG7X1DY5jKwzBUuL-l50xSEA8PLbLzUEmM"
# Xabarni shu bot nomidan yuboramiz (@NewTozalovchi_bot)
MAIN_BOT_TOKEN = "8438150973:AAFRWBAZNvviXVBvD-MV6HudOJNIEbiJuZc"

# Faqat mana shu IDlar paneldan foydalana oladi
ADMIN_IDS = {6374979572, 1217732736}

# Admin panel bot
bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
# Target bot (yuborish uchun)
target_bot = Bot(MAIN_BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

# ------------ Fayllar ------------
ADMIN_CHATS_FILE = "admin_chats.txt"            # chat_id lar
ADMIN_CHATS_LIST_FILE = "admin_chats_list.txt"  # @userlar

# ------------ UI ------------
MAIN_KB = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📊 Statistika")],
        [KeyboardButton(text="📜 Ruyhat")],
        [KeyboardButton(text="📣 SMS")],
    ],
    resize_keyboard=True,
    one_time_keyboard=False,
    input_field_placeholder="Kerakli bo‘limni tanlang",
)

# ------------ Dekorator ------------
def only_admin(func):
    sig = inspect.signature(func)
    allowed = set(sig.parameters.keys())
    @wraps(func)
    async def wrapper(*args, **kwargs):
        ev = args[0] if args else kwargs.get("event")
        uid = getattr(getattr(ev, "from_user", None), "id", None)
        if uid not in ADMIN_IDS:
            return
        return await func(*args, **{k: v for k, v in kwargs.items() if k in allowed})
    return wrapper

# ------------ Helperlar ------------
def load_chat_ids_from_file() -> List[int]:
    out = set()
    if os.path.exists(ADMIN_CHATS_FILE):
        with open(ADMIN_CHATS_FILE, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    out.add(int(s))
                except:
                    pass
    return sorted(out)

def load_usernames_from_file() -> List[str]:
    out = set()
    if os.path.exists(ADMIN_CHATS_LIST_FILE):
        with open(ADMIN_CHATS_LIST_FILE, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                out.add(s if s.startswith("@") else "@"+s)
    return sorted(out)

async def gather_broadcast_targets() -> List[int]:
    rows = await get_admin_chats()      # [(chat_id, title, username)]
    db_ids = {r[0] for r in rows}
    file_ids = set(load_chat_ids_from_file())
    return sorted(db_ids | file_ids)

async def can_access_chat_with_target(chat_id: int) -> bool:
    """Target bot ushbu chatda a'zo ekanini tekshiradi."""
    try:
        await target_bot.get_chat(chat_id)
        me = await target_bot.get_me()
        cm = await target_bot.get_chat_member(chat_id, me.id)
        return cm.status in ("creator", "administrator", "member")
    except Exception as e:
        logging.error("target access fail chat_id=%s: %s", chat_id, e)
        return False

async def download_to_temp(admin_bot: Bot, file_id: str) -> str:
    """Admin botdan file_id bo‘yicha faylni vaqtinchalik diskka yuklab, file path qaytaradi."""
    file = await admin_bot.get_file(file_id)
    # NamedTemporaryFile(delete=False) — so'rov yuborilgunga qadar fayl o‘chib ketmasin
    tmp = tempfile.NamedTemporaryFile(delete=False)
    tmp.close()
    await admin_bot.download_file(file.file_path, destination=tmp.name)
    return tmp.name

def cleanup_temp(paths: List[str]):
    for p in paths:
        try:
            os.unlink(p)
        except:
            pass

# ------------ FSM ------------
class Bc(StatesGroup):
    waiting_content = State()
    confirm = State()

# ------------ Albom bufferlari ------------
MEDIA_ALBUM_TIMEOUT = 1.5  # s
MEDIA_GROUP_BUFFERS: Dict[str, List[Message]] = {}   # mgid -> messages
MEDIA_GROUP_TIMERS: Dict[str, asyncio.Task] = {}     # mgid -> task
MEDIA_GROUP_CAPTIONS: Dict[str, str] = {}            # mgid -> caption
MEDIA_GROUP_OWNERS: Dict[str, int] = {}              # mgid -> admin chat_id

def build_media_group_from_files(files: List[Tuple[str, str, str|None]]):
    """
    files: [(kind, path, caption)]
      kind: photo|video|audio|document
    """
    media = []
    cap_used = False
    for kind, path, cap in files:
        caption = None
        if not cap_used and cap:
            caption = cap
            cap_used = True
        if kind == "photo":
            media.append(InputMediaPhoto(media=FSInputFile(path), caption=caption, parse_mode=ParseMode.HTML))
        elif kind == "video":
            media.append(InputMediaVideo(media=FSInputFile(path), caption=caption, parse_mode=ParseMode.HTML))
        elif kind == "audio":
            media.append(InputMediaAudio(media=FSInputFile(path), caption=caption, parse_mode=ParseMode.HTML))
        else:
            media.append(InputMediaDocument(media=FSInputFile(path), caption=caption, parse_mode=ParseMode.HTML))
    return media

async def _album_timeout_fire(state: FSMContext, mgid: str):
    owner_chat_id = MEDIA_GROUP_OWNERS.get(mgid)
    if not owner_chat_id:
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"bc_yes_album:{mgid}"),
         InlineKeyboardButton(text="❌ Bekor qilish", callback_data=f"bc_no_album:{mgid}")]
    ])
    await state.set_state(Bc.confirm)
    await bot.send_message(owner_chat_id, "🖼️ Albom qabul qilindi. Tasdiqlaysizmi?", reply_markup=kb)

def schedule_album_confirm(state: FSMContext, mgid: str):
    t = MEDIA_GROUP_TIMERS.get(mgid)
    if t and not t.done():
        t.cancel()
    MEDIA_GROUP_TIMERS[mgid] = asyncio.create_task(_album_timeout_fire(state, mgid))

# ------------ /start ------------
@dp.message(Command("start"))
@only_admin
async def start(message: Message):
    await message.reply("🛡️ <b>Admin panel</b>\nQuyidan tanlang:", reply_markup=MAIN_KB)

# ------------ Statistika ------------
@dp.message(F.text == "📊 Statistika")
@only_admin
async def menu_stats(message: Message):
    await init_db()
    n_db = await count_admin_chats()
    n_file = len(load_chat_ids_from_file())
    n_total = len(await gather_broadcast_targets())
    txt = (
        "📊 <b>Statistika</b>\n"
        f"• 🗂️ DB’da admin guruhlar: <b>{n_db}</b>\n"
        f"• 📄 admin_chats.txt: <b>{n_file}</b>\n"
        f"• 🎯 Yuborish nishonlari: <b>{n_total}</b>"
    )
    await message.reply(txt, reply_markup=MAIN_KB)

# ------------ Ruyhat ------------
@dp.message(F.text == "📜 Ruyhat")
@only_admin
async def menu_list(message: Message):
    users = load_usernames_from_file()  # @username lar
    total = len(users)

    fname = "admin_groups_list.txt"
    header = f"Bot admin bo‘lgan guruh userlari (@): {total} ta\n"
    numbered = [f"{i}. {u}" for i, u in enumerate(users, start=1)]
    with open(fname, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(numbered) + "\n")

    await message.reply_document(
        document=FSInputFile(fname),
        caption=f"📜 <b>Ruyhat tayyor</b>\n🔢 Jami: <b>{total}</b> ta\n💾 Fayl ilova qilindi.",
        reply_markup=MAIN_KB
    )

# ------------ SMS bosqichi ------------
@dp.message(F.text == "📣 SMS")
@only_admin
async def menu_sms(message: Message, state: FSMContext):
    await state.set_state(Bc.waiting_content)
    await message.reply(
        "📣 <b>Broadcast rejimi</b>\n"
        "• 1.5s ichida yuborilgan foto/video bitta albom bo‘ladi.\n"
        "• Keyin matn yuborsangiz, u caption bo‘ladi.\n"
        "• Tasdiqlang va hamma guruhlarga yuboriladi.",
        reply_markup=MAIN_KB
    )

# ------------ Kontent yig‘ish ------------
@dp.message(Bc.waiting_content)
@only_admin
async def bc_collect(message: Message, state: FSMContext):
    mgid = message.media_group_id

    # Albom rejimi
    if mgid:
        MEDIA_GROUP_BUFFERS.setdefault(mgid, []).append(message)
        MEDIA_GROUP_OWNERS.setdefault(mgid, message.chat.id)
        schedule_album_confirm(state, mgid)
        return

    # Single xabar
    if message.content_type in (
        ContentType.TEXT, ContentType.PHOTO, ContentType.VIDEO,
        ContentType.AUDIO, ContentType.DOCUMENT, ContentType.ANIMATION,
        ContentType.VOICE, ContentType.VIDEO_NOTE
    ):
        # Single xabarni state’ga minimal paket sifatida saqlaymiz
        payload = {"kind": "text", "text": None, "caption": None, "file_id": None, "ctype": message.content_type}
        if message.content_type == ContentType.TEXT:
            payload["kind"] = "text"
            payload["text"] = message.text or ""
        elif message.content_type == ContentType.PHOTO and message.photo:
            payload.update(kind="photo", file_id=message.photo[-1].file_id, caption=message.caption)
        elif message.content_type == ContentType.VIDEO and message.video:
            payload.update(kind="video", file_id=message.video.file_id, caption=message.caption)
        elif message.content_type == ContentType.DOCUMENT and message.document:
            payload.update(kind="document", file_id=message.document.file_id, caption=message.caption)
        elif message.content_type == ContentType.AUDIO and message.audio:
            payload.update(kind="audio", file_id=message.audio.file_id, caption=message.caption)
        elif message.content_type == ContentType.ANIMATION and message.animation:
            payload.update(kind="document", file_id=message.animation.file_id, caption=message.caption)
        elif message.content_type in (ContentType.VOICE, ContentType.VIDEO_NOTE):
            await message.reply("⚠️ Voice/Video note broadcast qo‘llab-quvvatlanmaydi.")
            return
        else:
            await message.reply("⚠️ Ushbu tur hozircha qo‘llab-quvvatlanmaydi.")
            return

        await state.update_data(single_payload=payload)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Tasdiqlash", callback_data="bc_yes_single"),
             InlineKeyboardButton(text="❌ Bekor qilish", callback_data="bc_no_single")]
        ])
        await state.set_state(Bc.confirm)
        await message.reply("📨 Xabar qabul qilindi. Tasdiqlaysizmi?", reply_markup=kb)

# ------------ Tasdiqlash: SINGLE ------------
@dp.callback_query(Bc.confirm, F.data.in_(("bc_yes_single", "bc_no_single")))
@only_admin
async def bc_confirm_single(call: CallbackQuery, state: FSMContext):
    if call.data == "bc_no_single":
        await state.clear()
        await call.message.edit_text("❌ Bekor qilindi.")
        return

    data = await state.get_data()
    payload = data.get("single_payload")
    if not payload:
        await call.message.edit_text("⚠️ Ma'lumot topilmadi.")
        await state.clear()
        return

    await state.clear()

    targets = await gather_broadcast_targets()
    ok = fail = 0
    failures = []
    temp_paths = []

    for chat_id in targets:
        try:
            if not await can_access_chat_with_target(chat_id):
                fail += 1
                failures.append((chat_id, "no_access_or_not_member"))
                logging.error("Cannot send: target bot not member chat_id=%s", chat_id)
                continue

            k = payload["kind"]
            if k == "text":
                await target_bot.send_message(chat_id, payload["text"])
            else:
                # Faylni admin botdan yuklab, target botga upload
                p = await download_to_temp(bot, payload["file_id"])
                temp_paths.append(p)
                if k == "photo":
                    await target_bot.send_photo(chat_id, FSInputFile(p), caption=payload["caption"], parse_mode=ParseMode.HTML)
                elif k == "video":
                    await target_bot.send_video(chat_id, FSInputFile(p), caption=payload["caption"], parse_mode=ParseMode.HTML)
                elif k == "audio":
                    await target_bot.send_audio(chat_id, FSInputFile(p), caption=payload["caption"], parse_mode=ParseMode.HTML)
                else:
                    await target_bot.send_document(chat_id, FSInputFile(p), caption=payload["caption"], parse_mode=ParseMode.HTML)

            ok += 1
            logging.info("Sent to chat_id=%s", chat_id)
        except Exception as e:
            fail += 1
            failures.append((chat_id, str(e)))
            logging.exception("Send failed chat_id=%s", chat_id)

    cleanup_temp(temp_paths)

    if failures:
        try:
            with open("broadcast_failures.log", "a", encoding="utf-8") as f:
                for cid, err in failures:
                    f.write(f"[SINGLE] chat_id={cid} error={err}\n")
        except Exception:
            pass

    await call.message.edit_text(f"✅ Yuborildi: {ok} • ❌ Xato: {fail}\nℹ️ Tafsilot: broadcast_failures.log")

# ------------ Tasdiqlash: ALBOM ------------
@dp.callback_query(Bc.confirm, F.data.startswith(("bc_yes_album:", "bc_no_album:")))
@only_admin
async def bc_confirm_album(call: CallbackQuery, state: FSMContext):
    action, mgid = call.data.split(":", 1)

    t = MEDIA_GROUP_TIMERS.get(mgid)
    if t and not t.done():
        t.cancel()

    if action == "bc_no_album":
        MEDIA_GROUP_BUFFERS.pop(mgid, None)
        MEDIA_GROUP_CAPTIONS.pop(mgid, None)
        MEDIA_GROUP_TIMERS.pop(mgid, None)
        MEDIA_GROUP_OWNERS.pop(mgid, None)
        await state.clear()
        await call.message.edit_text("❌ Bekor qilindi.")
        return

    items = MEDIA_GROUP_BUFFERS.get(mgid, [])
    if not items:
        await state.clear()
        await call.message.edit_text("⚠️ Albom topilmadi.")
        return

    caption = MEDIA_GROUP_CAPTIONS.get(mgid)
    targets = await gather_broadcast_targets()
    ok = fail = 0
    failures = []

    for chat_id in targets:
        temp_paths = []
        try:
            if not await can_access_chat_with_target(chat_id):
                fail += 1
                failures.append((chat_id, "no_access_or_not_member"))
                logging.error("Cannot send album: target bot not member chat_id=%s", chat_id)
                continue

            files: List[Tuple[str, str, str|None]] = []  # (kind, path, caption)
            cap_used = False
            for itm in items:
                cap = None
                if not cap_used and (caption or itm.caption):
                    cap = caption or itm.caption
                    cap_used = True

                if itm.content_type == ContentType.PHOTO and itm.photo:
                    p = await download_to_temp(bot, itm.photo[-1].file_id)
                    temp_paths.append(p)
                    files.append(("photo", p, cap))
                elif itm.content_type == ContentType.VIDEO and itm.video:
                    p = await download_to_temp(bot, itm.video.file_id)
                    temp_paths.append(p)
                    files.append(("video", p, cap))
                elif itm.content_type == ContentType.AUDIO and itm.audio:
                    p = await download_to_temp(bot, itm.audio.file_id)
                    temp_paths.append(p)
                    files.append(("audio", p, cap))
                elif itm.content_type in (ContentType.DOCUMENT, ContentType.ANIMATION) and (itm.document or itm.animation):
                    fid = itm.document.file_id if itm.document else itm.animation.file_id
                    p = await download_to_temp(bot, fid)
                    temp_paths.append(p)
                    files.append(("document", p, cap))
                else:
                    # qo‘llanmagan tur — tashlab ketamiz
                    pass

            if not files:
                fail += 1
                failures.append((chat_id, "empty_media_group"))
            else:
                media = build_media_group_from_files(files)
                await target_bot.send_media_group(chat_id, media=media)
                ok += 1
                logging.info("Album sent to chat_id=%s", chat_id)
        except Exception as e:
            fail += 1
            failures.append((chat_id, str(e)))
            logging.exception("Album send failed chat_id=%s", chat_id)
        finally:
            cleanup_temp(temp_paths)

    # Tozalash
    MEDIA_GROUP_BUFFERS.pop(mgid, None)
    MEDIA_GROUP_CAPTIONS.pop(mgid, None)
    MEDIA_GROUP_TIMERS.pop(mgid, None)
    MEDIA_GROUP_OWNERS.pop(mgid, None)
    await state.clear()

    if failures:
        try:
            with open("broadcast_failures.log", "a", encoding="utf-8") as f:
                for cid, err in failures:
                    f.write(f"[ALBUM] chat_id={cid} error={err}\n")
        except Exception:
            pass

    await call.message.edit_text(f"✅ Yuborildi: {ok} • ❌ Xato: {fail}\nℹ️ Tafsilot: broadcast_failures.log")

# ------------ Zaxira komandalar ------------
@dp.message(Command("stats"))
@only_admin
async def cmd_stats(message: Message):
    await menu_stats(message)

@dp.message(Command("list"))
@only_admin
async def cmd_list(message: Message):
    await menu_list(message)

@dp.message(Command("broadcast"))
@only_admin
async def cmd_broadcast(message: Message, state: FSMContext):
    await menu_sms(message, state)

# ------------ Runner ------------
async def main():
    await init_db()
    logging.info("Admin panel ishga tushdi")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await target_bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())
