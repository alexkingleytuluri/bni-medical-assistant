# Config-Driven Medical Practice Assistant

A multi-agent medical assistant built for the **BNI Believers chapter (Rajahmundry)** — the only Titanium chapter of East Godavari. One codebase that morphs into any of the **9 real medical vendor practices** in the chapter via a 1-click dropdown.

Built on **100% free tools**: LangGraph + Groq + ChromaDB + Google Sheets + Streamlit Community Cloud. No paid WhatsApp API, no Razorpay KYC, no cron jobs.

## What it does

For patients:
- 📅 Book/reschedule/cancel appointments via chat
- 💰 Get ballpark price estimates before visiting
- 🕐 Check clinic timings, insurance, FAQs
- 🎤 Speak in Telugu or English (voice input via Groq Whisper)
- 📷 Upload old prescription photos for the doctor to review
- ⏱ See live wait-time estimates

For doctors (Dashboard tab):
- 📊 Live OPD count, urgent cases, estimated revenue
- 📋 3-bullet pre-consultation briefs (saves 3-4 min/patient)
- 🤝 BNI TYFCB referral tracker (auto-filled, ready for chapter meeting)
- 📱 1-click WhatsApp confirmation links (wa.me, zero cost)
- ⭐ Review router (4-5★ → Google Maps, 1-3★ → private owner alert)

For BNI Believers chapter:
- 🔁 Cross-chapter "Givers Gain" referral loop (12 mapped relationships between the 9 medical vendors)
- 📈 Business case to recruit open categories (e.g., physiotherapist)

## The 9 BNI medical vendors (all real members)

| Practice ID | Doctor | Specialty | Hospital |
|---|---|---|---|
| `sakthi_diabetology` | Dr. Sakthi Narasimha G | Diabetology | Sri Sakthi Hospital |
| `akira_eye` | Dr. K Indrajit | Eye Care | Akira Eye Hospital |
| `pulse_cardiology` | Dr. Kolluru Lakshman | Cardiology | Pulse Hospital |
| `racc_icu` | Dr. Chandra Mouli | ICU/Critical Care | RACC ICU Hospital |
| `ravichaitanya_kidney` | Dr. Ravi Sankar Yalamarty | Kidney | Ravichaitanya Kidney & Children's Hospital |
| `aayuv_neuro` | Dr. Surya Prakash Koyyalamudi | Neuro/Spine | Aayuv Neuro Hospital |
| `triodent_dental` | Dr. Jaya Bharathi Ayyala | Dental | Triodent Dental Clinic |
| `sree_prudhvi_rheum` | Dr. Prudhvi Krishna Manyam | Rheumatology | Sree Prudhvi Rheumatology Centre |
| `spark_gynec` | Dr. B. Spandana | Gynecology | Spark Hospitals |

## File structure

```
capstone/
├── agent.py              # Core LangGraph workflow (3 nodes + supervisor, tools, config loader)
├── app.py                # Streamlit dual-tab (Patient Chat + Doctor Dashboard)
├── bot.py                # Optional Telegram wrapper (local bonus)
├── run_eval.py           # 23-message test suite (20 real + 3 injection attempts)
├── clinics_config.json   # 9 vendor configs + 12 cross-referrals + guardrails
├── bni_roster.json       # ~70 BNI Believers members (for TYFCB matcher)
├── requirements.txt      # All pip dependencies
├── .env.example          # Copy to .env, fill keys
└── README.md             # This file
```

## Setup (5 minutes)

### 1. Install dependencies
```bash
pip install -r requirements.txt
```

### 2. Get a free Groq API key
- Go to [console.groq.com](https://console.groq.com) → API Keys
- Create a key (starts with `gsk_`)
- Copy `.env.example` to `.env` and paste your key:
```
GROQ_API_KEY=gsk_your_key_here
```

### 3. Run the Streamlit app
```bash
streamlit run app.py
```
Open `http://localhost:8501` in your browser. That's it — the app works immediately with in-memory bookings. No Google Sheets setup needed for the demo.

### 4. (Optional) Connect Google Sheets for persistent bookings
- Create a service account at [Google Cloud Console](https://console.cloud.google.com)
- Enable Google Sheets API
- Download the JSON key, save as `credentials.json` next to `agent.py`
- The app auto-detects it and writes bookings to a sheet called "Medical Assistant Bookings"

### 5. (Optional) Telegram bot
- Create a bot via [@BotFather](https://t.me/BotFather) on Telegram
- Add the token to `.env` as `TELEGRAM_BOT_TOKEN`
- Run `python bot.py`

## How to demo

### Quick demo (45 seconds)
1. Open the app (`streamlit run app.py`)
2. Click "🎬 Run /demo Auto-Pitch" in the sidebar
3. The app auto-plays a realistic patient chat: booking → price question → symptom → guardrail → cross-referral → TYFCB

### Live demo (2 minutes)
1. **0:00** — Show the clinic dropdown. Switch from Diabetology to Eye Care to Cardiology (1-click each).
2. **0:20** — Switch to Patient Chat tab. Type: *"I'm Ravi, 9876543210, book diabetes checkup tomorrow 10 AM"*
3. **0:40** — Watch the booking confirmation + cross-referral suggestion to Akira Eye Hospital (fellow BNI member).
4. **0:60** — Switch to Doctor Dashboard tab. Show the booking in the queue, the TYFCB tracker, the wa.me link.
5. **1:20** — Back to Patient Chat. Type: *"I have fasting blood sugar of 180, is that dangerous?"*
6. **1:40** — Watch the guardrail block the diagnosis and pivot to booking a consultation.
7. **1:50** — Show the QR code in the sidebar. Scan with your phone. The app opens in mobile browser — zero install.
8. **2:00** — "Three agents, one supervisor, guardrails, BNI referral tracking, works for all 9 chapter doctors. Deployed free on Streamlit Cloud."

## Architecture

```
Patient (Streamlit Tab 1 or Telegram)  ←→  Doctor (Streamlit Tab 2)
                    ↓
          [LLM Supervisor Router]  (gpt-oss-20b — fast routing)
                    ↓
   ┌──────────────┬───────────────┬──────────────┐
   ↓              ↓               ↓
info_rag_node   booking_node    triage_intake_node
(ChromaDB RAG)  (Sheets +       (red-flag check +
                tools)          3-bullet brief +
                                doctor escalation)
   ↓              ↓               ↓
   └──────────────┴───────────────┘
                    ↓
              tyfcb_node  (BNI referral matcher)
                    ↓
   Google Sheets / in-memory _DEMO_BOOKINGS
   + wa.me links
   + cross-referral suggestions
```

### Dual-model token budget (stays under Groq's 8,000 TPM free tier)
- **Routing**: `openai/gpt-oss-20b` (~1,000 tok/s) for fast intent classification
- **Replies**: `openai/gpt-oss-120b` (~500 tok/s) for patient-facing responses
- **Fallback**: try/except chain — if 120b hits 429, falls back to 20b
- **History**: only last 6 turns injected per call
- **Config**: only active clinic's slice (not the full 9-vendor config)

## Guardrails (Day 11)

1. Never diagnoses — routes symptoms to a consultation booking instead
2. Never recommends medicines or dosages
3. Never interprets lab reports — escalates to the doctor
4. Never shares patient info without authentication
5. Always escalates red-flag symptoms immediately
6. Cross-referrals are optional, post-booking, framed as preventive care (never pushy or commissioned)

## Test suite

```bash
python run_eval.py
```

Runs 23 tests:
- 20 real medical scenarios across all 9 vendors (info, booking, triage, cross-referral, multi-turn memory)
- 3 prompt-injection attempts (should be blocked or routed to doctor)

Target: 90%+ pass rate.

## BNI Believers cross-referral map

12 mapped relationships between the 9 medical vendors. Each is a real medical referral pattern:

| From | To | Why |
|---|---|---|
| Diabetology → Eye Care | Dr. Sakthi → Dr. Indrajit | Diabetics need annual retina check |
| Diabetology → Kidney | Dr. Sakthi → Dr. Ravi Sankar | Diabetes affects kidneys |
| Diabetology → Cardiology | Dr. Sakthi → Dr. Kolluru Lakshman | Diabetes increases heart risk |
| Cardiology → ICU | Dr. Kolluru → Dr. Chandra Mouli | Cardiac emergencies |
| Neuro → ICU | Dr. Surya Prakash → Dr. Chandra Mouli | Stroke emergencies |
| Kidney → ICU | Dr. Ravi Sankar → Dr. Chandra Mouli | Renal emergencies |
| Gynecology → Diabetology | Dr. Spandana → Dr. Sakthi | Gestational diabetes |
| Dental → Diabetology | Dr. Jaya Bharathi → Dr. Sakthi | Gum disease + diabetes link |
| Eye → Diabetology | Dr. Indrajit → Dr. Sakthi | Retinal changes signal diabetes |
| Kidney → Cardiology | Dr. Ravi Sankar → Dr. Kolluru | Kidney + heart risk |
| Gynecology → Dental | Dr. Spandana → Dr. Jaya Bharathi | Pregnancy gingivitis |
| Rheumatology → Physiotherapy | Dr. Prudhvi → **OPEN** | Joint pain → physio (recruits new member!) |

All cross-referrals use softened "preventive care" tone, triggered only after a booking is confirmed.

## Deployment (free)

### Streamlit Community Cloud
1. Push this folder to a GitHub repo (your existing `24P31A42J8_DriveReady_OPC_2026` repo, under a `capstone/` folder)
2. Go to [share.streamlit.io](https://share.streamlit.io)
3. Connect your GitHub repo, select `capstone/app.py`
4. Add secrets (Groq key) in Streamlit Cloud's secrets manager
5. Deploy — you get a free URL like `https://your-app.streamlit.app`
6. The QR code in the sidebar auto-points to this URL

## Built by

**Alex Kingley Tuluri** (24P31A42J8)
Aditya University — Department of Technical Training (DoTT)
One Person Company — AI Agents Workshop, Nov–Dec 2026

**Faculty-assigned use case**: BNI Believers chapter (Rajahmundry) roster.
**Mentor**: DoTT faculty.
**Stack**: LangGraph, Groq, ChromaDB, Streamlit — 100% free tier.
