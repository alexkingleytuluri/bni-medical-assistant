"""
bot.py — Telegram Bot Interface for the Config-Driven Medical Practice Assistant.

Reuses run_agent() from agent.py. Supports 1-click clinic switching (/clinic),
English & Telugu chat, voice notes (Whisper), prescription photos (Qwen Vision),
and inline Google Maps navigation on confirmed bookings.
"""

import os
import urllib.parse
import logging
from datetime import datetime
from dotenv import load_dotenv

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

from agent import run_agent, list_practices, get_practice

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("telegram_bot")

DEFAULT_PRACTICE = "sakthi_diabetology"


def _get_user_practice(context: ContextTypes.DEFAULT_TYPE) -> str:
    return context.user_data.get("practice_id", DEFAULT_PRACTICE)


def _get_thread_id(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> str:
    if "thread_id" not in context.user_data:
        context.user_data["thread_id"] = f"tg_{user_id}_{datetime.now().strftime('%H%M%S')}"
    return context.user_data["thread_id"]


async def post_init(application: Application) -> None:
    """Register native /start, /clinic, and /reset commands in Telegram's Menu button."""
    await application.bot.set_my_commands([
        BotCommand("start", "Welcome & clinic info"),
        BotCommand("clinic", "Switch between 9 BNI doctors"),
        BotCommand("reset", "Start a fresh conversation"),
    ])


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    practice_id = _get_user_practice(context)
    practice = get_practice(practice_id)
    welcome = (
        f"🏥 *Welcome to {practice['hospital']}*\n"
        f"👨‍⚕️ {practice['doctor_name']} ({practice['specialty']})\n\n"
        f"I can help you book an appointment, check consultation fees & timings, "
        f"or summarize your symptoms/prescription for the doctor in *English or Telugu*.\n\n"
        f"• Type your message, send a voice note 🎤, or upload a prescription photo 📷\n"
        f"• Use /clinic to switch between all 9 BNI Believers doctors\n"
        f"• Use /reset to start a fresh conversation"
    )
    await update.message.reply_text(welcome, parse_mode="Markdown")


async def clinic_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    buttons = []
    for pid in list_practices():
        p = get_practice(pid)
        buttons.append([
            InlineKeyboardButton(
                text=f"{p['doctor_name']} ({p['specialty']})",
                callback_data=f"set_clinic:{pid}",
            )
        ])
    await update.message.reply_text(
        "Select a BNI Believers clinic to switch the AI assistant:",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


async def clinic_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    if data.startswith("set_clinic:"):
        pid = data.split(":", 1)[1]
        context.user_data["practice_id"] = pid
        context.user_data["thread_id"] = f"tg_{query.from_user.id}_{datetime.now().strftime('%H%M%S')}"
        practice = get_practice(pid)
        await query.edit_message_text(
            f"✅ Switched to *{practice['hospital']}*\n"
            f"👨‍⚕️ {practice['doctor_name']} • {practice['specialty']}\n"
            f"🕒 Hours: {practice.get('hours', {}).get('mon_fri', '')}\n\n"
            f"How can I help you today?",
            parse_mode="Markdown",
        )


async def reset_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    context.user_data["thread_id"] = f"tg_{user_id}_{datetime.now().strftime('%H%M%S')}"
    await update.message.reply_text("🔄 Conversation reset. How can I assist you?")


async def handle_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    if not msg:
        return

    user_id = update.effective_user.id
    practice_id = _get_user_practice(context)
    thread_id = _get_thread_id(user_id, context)

    text_input = msg.text or msg.caption or ""
    audio_bytes = None
    photo_bytes = None

    await msg.chat.send_action("typing")

    if msg.voice or msg.audio:
        tg_file = await (msg.voice or msg.audio).get_file()
        audio_bytes = bytes(await tg_file.download_as_bytearray())
        text_input = text_input or "(voice note)"

    if msg.photo:
        tg_file = await msg.photo[-1].get_file()
        photo_bytes = bytes(await tg_file.download_as_bytearray())
        text_input = text_input or "Please read this prescription/report photo."

    result = run_agent(
        practice_id=practice_id,
        message=text_input,
        thread_id=thread_id,
        audio_bytes=audio_bytes,
        photo_bytes=photo_bytes,
    )

    reply_parts = [result["reply"]]
    if result.get("cross_referral"):
        reply_parts.append(f"💡 {result['cross_referral']}")
    if result.get("tyfcb"):
        reply_parts.append(f"🤝 {result['tyfcb']}")

    reply_markup = None
    if result.get("booking_confirmed"):
        practice = get_practice(practice_id)
        maps_query = urllib.parse.quote(
            f"{practice['hospital']}, {practice.get('address', 'Rajahmundry')}"
        )
        maps_url = f"https://www.google.com/maps/search/?api=1&query={maps_query}"
        reply_markup = InlineKeyboardMarkup([
            [InlineKeyboardButton("📍 Open Clinic Location in Google Maps", url=maps_url)]
        ])

    await msg.reply_text("\n\n".join(reply_parts), reply_markup=reply_markup)


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is missing in .env")

    app = ApplicationBuilder().token(token).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("clinic", clinic_cmd))
    app.add_handler(CommandHandler("reset", reset_cmd))
    app.add_handler(CallbackQueryHandler(clinic_callback, pattern="^set_clinic:"))
    app.add_handler(MessageHandler(filters.TEXT | filters.VOICE | filters.AUDIO | filters.PHOTO, handle_input))

    log.info("Telegram bot is polling... Press Ctrl+C to stop.")
    app.run_polling()


if __name__ == "__main__":
    main()