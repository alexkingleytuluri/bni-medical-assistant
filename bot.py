"""
bot.py — Optional Telegram bot wrapper for the Medical Practice Assistant.

Imports run_agent() from agent.py — no duplicated code.
Run locally: python bot.py (needs TELEGRAM_BOT_TOKEN in .env)

This is an OPTIONAL bonus channel. The primary demo interface is app.py (Streamlit).
Streamlit Community Cloud cannot run this 24/7 — run on your laptop or a free always-on host.
"""

import os
import logging
from agent import run_agent, list_practices, get_practice

try:
    from telegram import Update, ReplyKeyboardMarkup
    from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
    TELEGRAM_AVAILABLE = True
except ImportError:
    TELEGRAM_AVAILABLE = False
    print("Telegram deps not installed. Run: pip install python-telegram-bot")
    print("This is optional — use app.py (Streamlit) for the primary demo.")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("telegram_bot")

# Per-chat practice selection
user_practice = {}  # chat_id -> practice_id

PRACTICES = list_practices()

def practice_keyboard():
    """Build a reply keyboard with practice options."""
    keyboard = []
    for pid in PRACTICES:
        p = get_practice(pid)
        keyboard.append([f"{p['doctor_name']} — {p['specialty']}"])
    keyboard.append(["/demo", "/help"])
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)

# Commands

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_practice[chat_id] = PRACTICES[0]  # default to first practice
    await update.message.reply_text(
        "🏥 *Medical Practice Assistant*\n"
        "BNI Believers, Rajahmundry\n\n"
        "I can help you with:\n"
        "• 📅 Book appointments\n"
        "• 💰 Prices and estimates\n"
        "• 🕐 Clinic timings\n"
        "• 🩺 Describe symptoms for the doctor\n\n"
        "Select a clinic below, then type your message.",
        reply_markup=practice_keyboard(),
        parse_mode="Markdown",
    )

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Commands:\n"
        "/start - Reset and select clinic\n"
        "/demo - Run 45-sec auto demo\n"
        "/clinics - List all 9 BNI medical vendors\n"
        "/help - This message\n\n"
        "Or just type your question naturally."
    )

async def clinics_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = "Available BNI Believers medical vendors:\n\n"
    for pid in PRACTICES:
        p = get_practice(pid)
        msg += f"• {p['doctor_name']} — {p['specialty']}\n  {p['hospital']}\n  {p['roster_phone']}\n\n"
    await update.message.reply_text(msg)

async def demo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from agent import run_demo
    chat_id = update.effective_chat.id
    practice_id = user_practice.get(chat_id, PRACTICES[0])
    await update.message.reply_text("🎬 Running 45-sec demo...")
    output = run_demo(practice_id)
    # Split into chunks (Telegram limit ~4096 chars)
    for i in range(0, len(output), 4000):
        await update.message.reply_text(output[i:i+4000])

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    text = update.message.text

    # Check if user selected a clinic from the keyboard
    for pid in PRACTICES:
        p = get_practice(pid)
        label = f"{p['doctor_name']} — {p['specialty']}"
        if text == label:
            user_practice[chat_id] = pid
            await update.message.reply_text(
                f"✅ Switched to {p['hospital']}\n{p['doctor_name']} ({p['specialty']})\n\n"
                f"Now type your question or booking request."
            )
            return

    # Run the agent
    practice_id = user_practice.get(chat_id, PRACTICES[0])
    thread_id = f"tg_{chat_id}"

    await context.bot.send_chat_action(chat_id=chat_id, action="typing")

    result = run_agent(
        practice_id=practice_id,
        message=text,
        thread_id=thread_id,
    )

    # Send the main reply
    await update.message.reply_text(result["reply"])

    # Send cross-referral if any
    if result.get("cross_referral"):
        await update.message.reply_text(f"💡 {result['cross_referral']}")

    # Send TYFCB notification if any
    if result.get("tyfcb"):
        await update.message.reply_text(f"🤝 {result['tyfcb']}")

def main():
    if not TELEGRAM_AVAILABLE:
        return

    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        print("Set TELEGRAM_BOT_TOKEN in .env first.")
        print("Get one free from @BotFather on Telegram.")
        return

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("clinics", clinics_cmd))
    app.add_handler(CommandHandler("demo", demo_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    print("🤖 Telegram bot running. Press Ctrl+C to stop.")
    app.run_polling()

if __name__ == "__main__":
    main()
