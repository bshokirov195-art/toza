import asyncio
import os
import random
from pyrogram import Client
from pyrogram.errors import FloodWait, SessionPasswordNeeded, PhoneCodeInvalid
from pyrogram.handlers import MessageHandler
from pyrogram.filters import chat

# Konfiguratsiya
API_ID = 25098592
API_HASH = "0da29e3c8d3d54d61f7b89d9ec9bdd61"
BOT_TOKEN = "8212570518:AAGUFEpdzlizJdNUwvNu4Ikq4IKzZywV2AY"
CHANNEL_USERNAME = "@Oltin_zarafshon"
SESSION_DIR = "sessions"
DELAY_MIN = 10  # sekund, minimal kechikish
DELAY_MAX = 30  # sekund, maksimal kechikish

# Bot va user clientlar
bot = Client("bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)
user_clients = []

async def add_session():
    """Yangi nomer qo'shish"""
    phone = input("Telefon raqamini kiriting (+998901234567): ")
    session_name = f"{SESSION_DIR}/session_{phone.replace('+', '')}"
    app = Client(session_name, api_id=API_ID, api_hash=API_HASH)
    
    try:
        await app.connect()
        sent_code = await app.send_code(phone)
        print(f"Kod yuborildi: {phone}")
        
        code = input("Tasdiqlash kodini kiriting: ")
        try:
            await app.sign_in(phone, sent_code.phone_code_hash, code)
        except SessionPasswordNeeded:
            password = input("2FA parolni kiriting: ")
            await app.check_password(password)
        
        print(f"Muvaffaqiyatli qo'shildi: {phone}")
        user_clients.append(app)
    except PhoneCodeInvalid:
        print("Noto'g'ri kod kiritildi.")
    except FloodWait as e:
        print(f"FloodWait xatosi: {e.value} sekund kuting.")
    except Exception as e:
        print(f"Xato: {e}")
    finally:
        await app.disconnect()

async def load_sessions():
    """Mavjud sessionlarni yuklash"""
    global user_clients
    user_clients = []
    if not os.path.exists(SESSION_DIR):
        os.makedirs(SESSION_DIR)
    
    for file in os.listdir(SESSION_DIR):
        if file.endswith(".session"):
            session_name = f"{SESSION_DIR}/{file[:-8]}"  # .session olib tashlash
            app = Client(session_name, api_id=API_ID, api_hash=API_HASH)
            try:
                await app.connect()
                me = await app.get_me()
                print(f"Yuklandi: {me.phone_number or me.username}")
                user_clients.append(app)
            except Exception as e:
                print(f"Session yuklashda xato {file}: {e}")
                await app.disconnect()
    print(f"Jami {len(user_clients)} ta session yuklandi.")

async def real_views(message_id: int):
    """Haqiqiy ko'rish (sekin, random kechikish bilan)"""
    for client in user_clients:
        try:
            await client.get_messages(CHANNEL_USERNAME, message_id)
            delay = random.uniform(DELAY_MIN, DELAY_MAX)
            print(f"Ko'rish qilindi, {delay:.1f}s kutish...")
            await asyncio.sleep(delay)
        except FloodWait as e:
            print(f"FloodWait: {e.value} sekund kuting.")
            await asyncio.sleep(e.value)
        except Exception as e:
            print(f"Haqiqiy ko'rishda xato: {e}")

async def bulk_views(message_id: int):
    """Nakrutka ko'rish (barchasi birdan)"""
    tasks = []
    for client in user_clients:
        try:
            tasks.append(client.get_messages(CHANNEL_USERNAME, message_id))
        except Exception as e:
            print(f"Nakrutka ko'rishda xato: {e}")
    await asyncio.gather(*tasks, return_exceptions=True)
    print("Nakrutka ko'rishlari bajarildi.")

async def handle_new_post(client: Client, message):
    """Yangi postni kuzatish"""
    if message.chat.username == CHANNEL_USERNAME.lstrip('@'):
        message_id = message.id
        print(f"Yangi post: {message_id}")
        await real_views(message_id)  # Haqiqiy ko'rish
        # Nakrutka kerak bo'lsa, quyidagini izohdan chiqaring
        # await bulk_views(message_id)

async def main():
    print("Kanal view bot ishga tushdi.")
    print("1. Nomer ulash")
    print("2. Sessionlarni yuklash va botni ishga tushirish")
    choice = input("Tanlang (1 yoki 2): ")
    
    if choice == "1":
        await add_session()
    elif choice == "2":
        await load_sessions()
        if user_clients:
            handler = MessageHandler(handle_new_post, filters=chat(CHANNEL_USERNAME))
            bot.add_handler(handler)
            await bot.start()
            print("Bot yangi postlarni kuzatmoqda...")
            await bot.idle()
        else:
            print("Hech qanday session topilmadi. Avval nomer ulang.")
    else:
        print("Noto'g'ri tanlov.")

if __name__ == "__main__":
    asyncio.run(main())