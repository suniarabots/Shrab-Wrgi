import asyncio
import json
import os
import time
from datetime import datetime, timedelta
from flask import Flask, request
from telegram import ChatPermissions, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
WEBHOOK_URL = os.environ.get("WEBHOOK_URL", "")  # e.g. https://your-app.onrender.com
PORT = int(os.environ.get("PORT", 5000))
MEMBERS_FILE = "members_db.json"

app = Flask(__name__)

# In-memory warnings store: {chat_id: {user_id: count}}
warnings_db: dict[str, dict[str, int]] = {}


def load_members() -> dict:
    if not os.path.exists(MEMBERS_FILE):
        return {}
    try:
        with open(MEMBERS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_members(data: dict) -> None:
    with open(MEMBERS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


members_db = load_members()


def record_member(chat_id: int, user) -> None:
    if not user or user.is_bot:
        return
    cid = str(chat_id)
    uid = str(user.id)
    members_db.setdefault(cid, {})
    members_db[cid][uid] = {
        "id": user.id,
        "username": user.username or "",
        "first_name": user.first_name or "User",
    }
    save_members(members_db)


async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    chat = update.effective_chat
    user = update.effective_user
    if not chat or not user or chat.type == "private":
        return False
    member = await context.bot.get_chat_member(chat.id, user.id)
    return member.status in ("administrator", "creator")


def mention_html(user_id: int, name: str) -> str:
    safe_name = (
        name.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f'<a href="tg://user?id={user_id}">{safe_name}</a>'


# ---------------- Commands ----------------

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Namaste! Main ek Group Management Bot hoon.\n\n"
        "Commands:\n"
        "/tagall [message] - Members ko tag karein\n"
        "/warn (reply) - Warn user (3 warns = ban)\n"
        "/mute [minutes] (reply) - Mute user\n"
        "/unmute (reply) - Unmute user\n"
        "/kick (reply) - Kick user\n"
        "/ban (reply) - Ban user\n"
        "/pin (reply) - Pin message"
    )


async def welcome_new_members(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    for member in update.message.new_chat_members:
        record_member(chat.id, member)
        await update.message.reply_html(
            f"Swagat hai {mention_html(member.id, member.first_name)}! Group rules follow karein."
        )


async def track_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat and update.effective_user:
        if update.effective_chat.type in ("group", "supergroup"):
            record_member(update.effective_chat.id, update.effective_user)


async def tagall_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type == "private":
        await update.message.reply_text("Yeh command sirf groups mein kaam karti hai.")
        return

    if not await is_admin(update, context):
        await update.message.reply_text("Sirf admins `/tagall` use kar sakte hain.")
        return

    cid = str(chat.id)
    chat_members = list(members_db.get(cid, {}).values())
    if not chat_members:
        await update.message.reply_text(
            "Abhi tak koi member record nahi hua. Jab members message karenge tab unki list banegi."
        )
        return

    custom_msg = " ".join(context.args) if context.args else "Sabhi members dhyaan dein!"
    batch_size = 5

    for i in range(0, len(chat_members), batch_size):
        batch = chat_members[i : i + batch_size]
        tags = []
        for m in batch:
            if m.get("username"):
                tags.append(f"@{m['username']}")
            else:
                tags.append(mention_html(m["id"], m.get("first_name", "User")))

        text = f"{custom_msg}\n\n" + " ".join(tags)
        try:
            await context.bot.send_message(
                chat_id=chat.id,
                text=text,
                parse_mode=ParseMode.HTML,
            )
            await asyncio.sleep(1.5)  # Flood control delay
        except TelegramError:
            pass


async def warn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return await update.message.reply_text("Sirf admins warn de sakte hain.")
    if not update.message.reply_to_message:
        return await update.message.reply_text("Jisko warn karna hai uske message ko reply karein.")

    target = update.message.reply_to_message.from_user
    cid = str(update.effective_chat.id)
    uid = str(target.id)

    warnings_db.setdefault(cid, {})
    warnings_db[cid][uid] = warnings_db[cid].get(uid, 0) + 1
    count = warnings_db[cid][uid]

    if count >= 3:
        await update.effective_chat.ban_member(target.id)
        warnings_db[cid][uid] = 0
        await update.message.reply_text(f"{target.first_name} ko 3 warnings ke baad ban kar diya gaya.")
    else:
        await update.message.reply_text(f"{target.first_name} ko warning mili ({count}/3).")


async def mute_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return await update.message.reply_text("Sirf admins mute kar sakte hain.")
    if not update.message.reply_to_message:
        return await update.message.reply_text("Jisko mute karna hai uske message ko reply karein.")

    minutes = int(context.args[0]) if context.args and context.args[0].isdigit() else 10
    target = update.message.reply_to_message.from_user
    until = datetime.utcnow() + timedelta(minutes=minutes)

    perms = ChatPermissions(can_send_messages=False)
    await update.effective_chat.restrict_member(target.id, permissions=perms, until_date=until)
    await update.message.reply_text(f"{target.first_name} ko {minutes} min ke liye mute kar diya gaya.")


async def unmute_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return await update.message.reply_text("Sirf admins unmute kar sakte hain.")
    if not update.message.reply_to_message:
        return await update.message.reply_text("Jisko unmute karna hai uske message ko reply karein.")

    target = update.message.reply_to_message.from_user
    perms = ChatPermissions(
        can_send_messages=True,
        can_send_audios=True,
        can_send_documents=True,
        can_send_photos=True,
        can_send_videos=True,
        can_invite_users=True,
    )
    await update.effective_chat.restrict_member(target.id, permissions=perms)
    await update.message.reply_text(f"{target.first_name} unmute ho gaye.")


async def kick_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return await update.message.reply_text("Sirf admins kick kar sakte hain.")
    if not update.message.reply_to_message:
        return await update.message.reply_text("Jisko kick karna hai uske message ko reply karein.")

    target = update.message.reply_to_message.from_user
    await update.effective_chat.ban_member(target.id)
    await update.effective_chat.unban_member(target.id)
    await update.message.reply_text(f"{target.first_name} ko group se kick kar diya gaya.")


async def ban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return await update.message.reply_text("Sirf admins ban kar sakte hain.")
    if not update.message.reply_to_message:
        return await update.message.reply_text("Jisko ban karna hai uske message ko reply karein.")

    target = update.message.reply_to_message.from_user
    await update.effective_chat.ban_member(target.id)
    await update.message.reply_text(f"{target.first_name} ko permanent ban kar diya gaya.")


async def pin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return await update.message.reply_text("Sirf admins pin kar sakte hain.")
    if not update.message.reply_to_message:
        return await update.message.reply_text("Jis message ko pin karna hai usko reply karein.")

    await context.bot.pin_chat_message(
        chat_id=update.effective_chat.id,
        message_id=update.message.reply_to_message.message_id,
    )
    await update.message.reply_text("Message pin ho gaya.")


# ---------------- Telegram Application Setup ----------------

ptb_app = Application.builder().token(BOT_TOKEN).build()
ptb_app.add_handler(CommandHandler("start", start_cmd))
ptb_app.add_handler(CommandHandler("tagall", tagall_cmd))
ptb_app.add_handler(CommandHandler("warn", warn_cmd))
ptb_app.add_handler(CommandHandler("mute", mute_cmd))
ptb_app.add_handler(CommandHandler("unmute", unmute_cmd))
ptb_app.add_handler(CommandHandler("kick", kick_cmd))
ptb_app.add_handler(CommandHandler("ban", ban_cmd))
ptb_app.add_handler(CommandHandler("pin", pin_cmd))
ptb_app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcome_new_members))
ptb_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, track_messages))

bg_loop = asyncio.new_event_loop()


def run_async(coro):
    return asyncio.run_coroutine_threadsafe(coro, bg_loop).result()


def init_bot():
    import threading

    def _worker():
        asyncio.set_event_loop(bg_loop)
        bg_loop.run_forever()

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    run_async(ptb_app.initialize())
    if WEBHOOK_URL:
        run_async(ptb_app.bot.set_webhook(f"{WEBHOOK_URL.rstrip('/')}/webhook"))
    run_async(ptb_app.start())


init_bot()


# ---------------- Flask Routes ----------------

@app.route("/")
def home():
    return {"status": "ok", "bot": "running", "ts": int(time.time())}


@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json(force=True, silent=True)
    if not data:
        return "no data", 400
    update = Update.de_json(data, ptb_app.bot)
    run_async(ptb_app.process_update(update))
    return "ok", 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)
