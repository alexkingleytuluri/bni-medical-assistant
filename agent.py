"""
agent.py — Core LangGraph workflow for the Config-Driven Medical Practice Assistant.

Both app.py (Streamlit) and bot.py (Telegram) import run_agent() from this module.
No duplicated code. Swap practice_id to switch clinic.
"""

import os
import re
import json
import logging
from typing import Optional
from typing_extensions import TypedDict, Annotated
from pathlib import Path
from datetime import datetime, timedelta

from dotenv import load_dotenv
load_dotenv()

# LangChain + LangGraph
from langchain_groq import ChatGroq
from langchain_core.messages import HumanMessage, AIMessage
from langchain.tools import tool
from langchain.agents import create_agent
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langgraph.checkpoint.memory import InMemorySaver

# Pydantic for structured validation
from pydantic import BaseModel, Field
from typing import Literal as LiteralType

# ChromaDB for RAG
import chromadb

# Google Sheets (with safe fallback)
try:
    import gspread
    GSPREAD_AVAILABLE = True
except ImportError:
    GSPREAD_AVAILABLE = False

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("medical_agent")

# ============================================================================
# CONFIG LOADER
# ============================================================================

CONFIG_PATH = Path(__file__).parent / "clinics_config.json" if Path(__file__).parent.exists() else Path("clinics_config.json")
ROSTER_PATH = Path(__file__).parent / "bni_roster.json" if Path(__file__).parent.exists() else Path("bni_roster.json")

_config_cache = None
_roster_cache = None

def load_config():
    global _config_cache
    if _config_cache is None:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            _config_cache = json.load(f)
    return _config_cache

def load_roster():
    global _roster_cache
    if _roster_cache is None:
        with open(ROSTER_PATH, encoding="utf-8") as f:
            _roster_cache = json.load(f)
    return _roster_cache

def get_practice(practice_id: str) -> dict:
    cfg = load_config()
    practices = cfg["practices"]
    if practice_id in practices:
        return practices[practice_id]
    pid_lower = practice_id.lower().replace("_", " ")
    for key, val in practices.items():
        if pid_lower in val.get("hospital", "").lower() or key.split("_")[0] in pid_lower:
            return val
    return practices["sakthi_diabetology"]

def list_practices() -> list:
    cfg = load_config()
    return list(cfg["practices"].keys())

# ============================================================================
# IN-MEMORY BOOKINGS, TRIAGE & SAMPLE DAY SEEDER
# ============================================================================

_DEMO_BOOKINGS = []
_DEMO_TRIAGE_BRIEFS = []

def _add_demo_booking(record: dict):
    _DEMO_BOOKINGS.append(record)
    log.info(f"Demo booking added: {record.get('token_id')} {record.get('patient_name')} -> {record.get('practice_id')}")

def _count_demo_bookings_today(practice_id: str) -> int:
    today = datetime.now().strftime("%Y-%m-%d")
    return sum(
        1 for b in _DEMO_BOOKINGS
        if b.get("practice_id") == practice_id
        and b.get("timestamp", "").startswith(today)
    )

def get_demo_bookings() -> list:
    return _DEMO_BOOKINGS.copy()

def clear_demo_bookings():
    global _DEMO_BOOKINGS
    _DEMO_BOOKINGS = []

def get_triage_briefs() -> list:
    return _DEMO_TRIAGE_BRIEFS.copy()

def clear_triage_briefs():
    global _DEMO_TRIAGE_BRIEFS
    _DEMO_TRIAGE_BRIEFS = []

def seed_sample_opd_day(practice_id: str):
    """Populate 3 realistic demo entries (routine + BNI referral + urgent triage) for instant pitching."""
    practice = get_practice(practice_id)
    services = practice.get("services", [])
    primary_svc = services[0] if services else {"name": "OPD Consultation", "price_range": "Rs 400 - 600"}
    secondary_svc = services[1] if len(services) > 1 else primary_svc

    # Pick a valid referring BNI doctor who is not the active doctor
    referrer_name = "Dr. K Indrajit"
    if "indrajit" in practice.get("doctor_name", "").lower():
        referrer_name = "Dr. Sakthi Narasimha G"

    tomorrow_str = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    now_ts = datetime.now().isoformat(timespec="minutes")
    base_num = 101 + len(_DEMO_BOOKINGS)

    sample_records = [
        {
            "token_id": f"OPD-{base_num}",
            "timestamp": now_ts,
            "practice_id": practice_id,
            "doctor": practice["doctor_name"],
            "hospital": practice["hospital"],
            "address": practice.get("address", "Rajahmundry, AP"),
            "patient_name": "Srinivas Rao",
            "patient_phone": "9848123456",
            "service": primary_svc["name"],
            "date": tomorrow_str,
            "time": "10:00 AM",
            "urgency": "routine",
            "status": "CONFIRMED",
            "referrer": "",
            "estimated_revenue": primary_svc["price_range"],
            "prep_rules": practice.get("prep_rules", [])[:2],
        },
        {
            "token_id": f"OPD-{base_num + 1}",
            "timestamp": now_ts,
            "practice_id": practice_id,
            "doctor": practice["doctor_name"],
            "hospital": practice["hospital"],
            "address": practice.get("address", "Rajahmundry, AP"),
            "patient_name": "Ravi Kumar",
            "patient_phone": "9876543210",
            "service": secondary_svc["name"],
            "date": tomorrow_str,
            "time": "10:30 AM",
            "urgency": "priority",
            "status": "CONFIRMED",
            "referrer": referrer_name,
            "estimated_revenue": secondary_svc["price_range"],
            "prep_rules": practice.get("prep_rules", [])[:2],
        },
    ]
    for rec in sample_records:
        _add_demo_booking(rec)

    red_flags = practice.get("red_flag_symptoms", ["Severe sudden symptoms"])
    sample_symptom = red_flags[0] if red_flags else "Severe sudden dizziness and chest discomfort"
    _DEMO_TRIAGE_BRIEFS.append({
        "timestamp": datetime.now().strftime("%H:%M"),
        "practice_id": practice_id,
        "doctor": practice["doctor_name"],
        "message": f"Experiencing {sample_symptom.lower()} since morning",
        "brief": (
            f"1. Symptom & Duration: {sample_symptom} (acute onset today)\n"
            f"2. Triggers & History: Patient flagged high-priority clinical trigger\n"
            f"3. Urgency: emergency"
        ),
        "urgency": "emergency",
        "acknowledged": False,
    })

# ============================================================================
# DUAL-MODEL LLM SETUP
# ============================================================================

def get_llm(role: str = "reply") -> ChatGroq:
    cfg = load_config()
    tb = cfg["token_budget"]

    if role == "route":
        model = tb["routing_model"]
    elif role == "vision":
        model = tb.get("vision_model", "qwen/qwen3.8-27b")
    else:
        model = tb["reply_model"]

    return ChatGroq(
        model=model,
        temperature=0.2 if role == "reply" else 0,
        max_retries=tb["max_retries"],
    )

def invoke_with_fallback(prompt_messages: list, role: str = "reply") -> str:
    cfg = load_config()
    fallback_chain = cfg["token_budget"]["fallback_chain"]

    last_err = None
    for model_name in fallback_chain:
        try:
            llm = ChatGroq(model=model_name, temperature=0.2 if role == "reply" else 0, max_retries=2)
            response = llm.invoke(prompt_messages)
            return response.content
        except Exception as e:
            log.warning(f"Model {model_name} failed: {e}")
            last_err = e
    raise last_err

# ============================================================================
# CHROMADB RAG (per-practice knowledge base)
# ============================================================================

_chroma_client = chromadb.Client()
_faq_collections = {}

def get_faq_collection(practice_id: str):
    if practice_id not in _faq_collections:
        practice = get_practice(practice_id)
        coll = _chroma_client.get_or_create_collection(name=f"faq_{practice_id}")
        docs = practice.get("faq_docs", [])
        if docs:
            coll.upsert(
                ids=[f"{practice_id}_faq_{i}" for i in range(len(docs))],
                documents=docs,
            )
        _faq_collections[practice_id] = coll
    return _faq_collections[practice_id]

# ============================================================================
# PYDANTIC SCHEMAS
# ============================================================================

class Intent(BaseModel):
    """Patient message intent classification."""
    intent: LiteralType["info", "booking", "triage", "follow_up", "other"] = Field(
        description=(
            "info=asking about timings/prices/FAQs; "
            "booking=booking, rescheduling, canceling, changing phone number, or replying with a name/phone/date/time during booking; "
            "triage=describing symptoms, allergies, medical conditions, or seeking medical advice; "
            "follow_up=asking if an appointment was booked or checking status; "
            "other=pure greetings like 'hi' or unrelated chatter"
        )
    )

class Booking(BaseModel):
    """A medical appointment booking."""
    patient_name: str = Field(description="Patient's full or first name")
    patient_phone: str = Field(description="Patient's phone number, 10 digits")
    service: str = Field(description="Service requested, e.g. 'Diabetes OPD Consultation'")
    preferred_date: str = Field(description="Date as the patient said it, e.g. 'tomorrow', '2026-12-05'")
    preferred_time: str = Field(description="Time preference, e.g. 'morning', '10:00 AM'")
    urgency: LiteralType["routine", "priority"] = Field(description="routine or priority")

class TriageBrief(BaseModel):
    """3-bullet doctor pre-consultation brief."""
    symptom_and_duration: str = Field(description="Main symptom + how long, e.g. 'Fever 3 days'")
    triggers_and_history: str = Field(description="Relevant medical history, triggers, associated symptoms")
    urgency: LiteralType["routine", "priority", "emergency"] = Field(description="routine/priority/emergency")

# ============================================================================
# GOOGLE SHEETS (service_account + st.secrets + fallback)
# ============================================================================

_sheet_client = None
_bookings_ws = None

def get_sheet():
    global _sheet_client, _bookings_ws
    if not GSPREAD_AVAILABLE:
        return None
    if _sheet_client is None:
        try:
            import streamlit as st
            secrets = st.secrets
            if "gcp_service_account" in secrets:
                creds_dict = dict(secrets["gcp_service_account"])
                _sheet_client = gspread.service_account_from_dict(creds_dict)
                log.info("Sheets connected via Streamlit secrets")
        except Exception:
            pass
        if _sheet_client is None:
            creds_path = Path(__file__).parent / "credentials.json"
            if creds_path.exists():
                try:
                    _sheet_client = gspread.service_account(filename=str(creds_path))
                    log.info("Sheets connected via credentials.json")
                except Exception as e:
                    log.warning(f"credentials.json found but failed: {e}")
    if _sheet_client is None:
        return None
    if _bookings_ws is None:
        try:
            sh = _sheet_client.open("Medical Assistant Bookings")
            _bookings_ws = sh.sheet1
        except Exception:
            try:
                sh = _sheet_client.create("Medical Assistant Bookings")
                _bookings_ws = sh.sheet1
                _bookings_ws.append_row([
                    "timestamp", "practice_id", "doctor", "patient_name", "patient_phone",
                    "service", "date", "time", "urgency", "status", "referrer", "estimated_revenue"
                ])
            except Exception as e:
                log.warning(f"Could not open/create sheet: {e}")
                return None
    return _bookings_ws

# ============================================================================
# TOOLS
# ============================================================================

@tool
def search_faq(practice_id: str, question: str) -> str:
    """Search this clinic's FAQ knowledge base: timings, prices, insurance, prep rules, services."""
    coll = get_faq_collection(practice_id)
    results = coll.query(query_texts=[question], n_results=3)
    docs = results["documents"][0] if results["documents"] else []
    return "\n".join(docs) if docs else "No matching info found. Please call the clinic."

@tool
def get_estimate(practice_id: str, service_name: str) -> str:
    """Get the ballpark price range and duration for a service at this clinic."""
    practice = get_practice(practice_id)
    services = practice.get("services", [])
    service_name_lower = service_name.lower()
    for s in services:
        if service_name_lower in s["name"].lower():
            return f"{s['name']}: {s['price_range']}, about {s['duration_min']} minutes."
    return f"Service '{service_name}' not found. Available: {', '.join(s['name'] for s in services)}."

@tool
def check_queue(practice_id: str) -> str:
    """Estimate today's live wait time at the clinic based on booked patients."""
    practice = get_practice(practice_id)
    avg_min = practice.get("avg_consult_minutes", 15)
    booked_now = _count_demo_bookings_today(practice_id)
    if booked_now == 0:
        booked_now = 3
    wait = booked_now * avg_min
    return f"About {booked_now} patients booked in the current slot. Estimated wait: ~{wait} minutes."

@tool
def book_slot(practice_id: str, patient_name: str, patient_phone: str,
              service: str, preferred_date: str, preferred_time: str, urgency: str = "routine",
              referrer: str = "") -> str:
    """Book an appointment at the clinic. Use only when you have patient name, phone, service, and date."""
    practice = get_practice(practice_id)
    clean_phone = re.sub(r"\D", "", patient_phone)[-10:]
    if len(clean_phone) != 10:
        return "Could not book: please provide a valid 10-digit mobile number."

    try:
        b = Booking(
            patient_name=patient_name,
            patient_phone=clean_phone,
            service=service,
            preferred_date=preferred_date,
            preferred_time=preferred_time,
            urgency=urgency,
        )
    except Exception as e:
        return f"Could not book: {e}. Please ask the patient to correct the details."

    est_revenue = practice["services"][0]["price_range"] if practice.get("services") else "Rs 300 - 500"
    for s in practice.get("services", []):
        if service.lower() in s["name"].lower():
            est_revenue = s["price_range"]
            break

    token_id = f"OPD-{101 + len(_DEMO_BOOKINGS)}"
    prep_list = practice.get("prep_rules", [])[:2]

    record = {
        "token_id": token_id,
        "timestamp": datetime.now().isoformat(timespec="minutes"),
        "practice_id": practice_id,
        "doctor": practice["doctor_name"],
        "hospital": practice["hospital"],
        "address": practice.get("address", "Rajahmundry, AP"),
        "patient_name": b.patient_name,
        "patient_phone": b.patient_phone,
        "service": b.service,
        "date": b.preferred_date,
        "time": b.preferred_time,
        "urgency": b.urgency,
        "status": "CONFIRMED",
        "referrer": referrer,
        "estimated_revenue": est_revenue,
        "prep_rules": prep_list,
    }

    _add_demo_booking(record)

    ws = get_sheet()
    if ws:
        try:
            ws.append_row([
                record[k] for k in [
                    "timestamp", "practice_id", "doctor", "patient_name", "patient_phone",
                    "service", "date", "time", "urgency", "status", "referrer", "estimated_revenue"
                ]
            ])
        except Exception as e:
            log.warning(f"Sheet write failed (in-memory still saved): {e}")

    return (
        f"Booked ({token_id}): {b.service} for {b.patient_name} ({b.patient_phone}) with {practice['doctor_name']} "
        f"at {practice['hospital']} on {b.preferred_date} at {b.preferred_time}. "
        f"Estimated cost: {est_revenue}. "
        f"Prep: {'; '.join(prep_list)}."
    )

@tool
def modify_booking(practice_id: str, patient_phone: str, action: str, new_phone: str = "") -> str:
    """Reschedule, cancel, or update mobile number for a booking using the existing patient_phone."""
    old_clean = re.sub(r"\D", "", patient_phone)[-10:]
    new_clean = re.sub(r"\D", "", new_phone)[-10:] if new_phone else ""

    for b in reversed(_DEMO_BOOKINGS):
        if b.get("patient_phone") == old_clean and b.get("practice_id") == practice_id:
            if action.lower() in ("update_phone", "change_number", "update") and len(new_clean) == 10:
                b["patient_phone"] = new_clean
                return f"Updated mobile number for {b.get('patient_name')}'s booking ({b.get('token_id', '')}) from {old_clean} to {new_clean}."
            b["status"] = action.upper()
            return f"Booking {b.get('token_id', '')} for {b.get('patient_name')} ({old_clean}) has been marked as {action.upper()}."

    return f"No booking found with phone number {old_clean}. Please verify the existing 10-digit number."

@tool
def escalate_to_doctor(practice_id: str, patient_name: str, brief: str) -> str:
    """Escalate a triage case or red-flag symptom to the doctor for review."""
    practice = get_practice(practice_id)
    log.warning(f"ESCALATION for {practice_id}: {brief}")
    return (
        f"I've shared your symptoms with {practice['doctor_name']} for review. "
        f"To discuss this safely, shall I book a consultation? "
        f"Reply with your preferred date and time."
    )

@tool
def check_red_flags(practice_id: str, symptoms: str) -> str:
    """Check patient symptoms against the clinic's red-flag list."""
    practice = get_practice(practice_id)
    red_flags = practice.get("red_flag_symptoms", [])
    symptoms_lower = symptoms.lower()

    sugar_match = re.search(r"blood sugar[^\d]*(\d+)", symptoms_lower)
    if sugar_match and int(sugar_match.group(1)) <= 300:
        return "routine"

    stop_words = {"with", "and", "the", "for", "during", "after", "sudden", "severe", "pain"}
    for rf in red_flags:
        rf_clean = re.sub(r"[><=\d]+", "", rf.lower())
        keywords = [w for w in rf_clean.split() if len(w) > 3 and w not in stop_words]
        if len(keywords) >= 2 and all(w in symptoms_lower for w in keywords[:2]):
            return f"RED_FLAG: {rf}. Escalate immediately."
    return "routine"

# ============================================================================
# LANGGRAPH STATE
# ============================================================================

class MedicalState(TypedDict):
    practice_id: str
    messages: Annotated[list, add_messages]
    intent: str
    reply: str
    booking_confirmed: bool
    booking_details: Optional[dict]
    cross_referral: Optional[str]
    doctor_brief: Optional[str]
    patient_alerts: Optional[str]
    tyfcb: Optional[str]
    tyfcb_referrer: Optional[str]
    audio_bytes: Optional[bytes]
    photo_bytes: Optional[bytes]

def _extract_patient_alerts(text: str, existing_alerts: Optional[str] = None) -> Optional[str]:
    """Detect and persist critical patient allergies or conditions across conversation turns."""
    alert_triggers = (
        "allergic", "allergy", "pregnant", "pregnancy", "heart patient",
        "blood thinner", "pacemaker", "kidney disease", "dialysis", "asthma"
    )
    text_lower = text.lower()
    if any(t in text_lower for t in alert_triggers):
        clean_note = text.strip()[:120]
        if not existing_alerts:
            return clean_note
        if clean_note.lower() not in existing_alerts.lower():
            return f"{existing_alerts} | {clean_note}"
    return existing_alerts

# ---- Supervisor router ----

def classify_intent(state: MedicalState) -> dict:
    """Use the fast small model to classify intent, capture allergy alerts, and reset per-turn cards."""
    practice = get_practice(state["practice_id"])
    practice_brief = f"You are the assistant for {practice['hospital']} ({practice['doctor_name']}, {practice['specialty']})."
    classifier = get_llm("route").with_structured_output(Intent)
    recent = state["messages"][-6:] if state.get("messages") else []

    last_human = ""
    for m in reversed(recent):
        if isinstance(m, HumanMessage):
            last_human = m.content
            break
    updated_alerts = _extract_patient_alerts(last_human, state.get("patient_alerts"))

    reset_fields = {
        "booking_confirmed": False,
        "booking_details": None,
        "cross_referral": None,
        "doctor_brief": None,
        "tyfcb": None,
        "tyfcb_referrer": None,
        "patient_alerts": updated_alerts,
    }

    try:
        msgs = [(
            "system",
            f"{practice_brief} Classify the patient's latest message. "
            f"Note: If the user sends a phone number, date, time, name, or asks to change/update a mobile number, classify as 'booking'."
        )]
        for m in recent:
            if isinstance(m, HumanMessage):
                msgs.append(("human", m.content))
            elif isinstance(m, AIMessage):
                msgs.append(("ai", m.content))
        result = classifier.invoke(msgs)
        return {"intent": result.intent, **reset_fields}
    except Exception as e:
        log.warning(f"Intent classification failed, defaulting to 'other': {e}")
        return {"intent": "other", **reset_fields}

# ---- Node 1: info_rag_node ----

def info_rag_node(state: MedicalState) -> dict:
    """Answer FAQ questions using ChromaDB RAG + practice info."""
    practice = get_practice(state["practice_id"])
    practice_slice = {
        "name": practice["hospital"],
        "doctor": practice["doctor_name"],
        "specialty": practice["specialty"],
        "hours": practice["hours"],
        "address": practice["address"],
        "services": practice.get("services", []),
        "prep_rules": practice.get("prep_rules", []),
    }
    coll = get_faq_collection(state["practice_id"])
    recent = state["messages"][-6:] if state.get("messages") else []
    last_user_msg = ""
    for m in reversed(recent):
        if isinstance(m, HumanMessage):
            last_user_msg = m.content
            break
    results = coll.query(query_texts=[last_user_msg], n_results=3)
    docs = results["documents"][0] if results["documents"] else []
    context = "\n".join(docs)

    messages = [
        ("system", f"""You are the assistant for {practice['hospital']} ({practice['doctor_name']}, {practice['specialty']}).
Practice info: {json.dumps(practice_slice)}
FAQ context: {context}

RULES:
- Answer only from the FAQ context and practice info above.
- If the answer isn't there, say "I'll check with the clinic and get back."
- Never diagnose or recommend medicines.
- Under 60 words, friendly, English or Telugu matching the patient.
- For prices, give the range from the context.
"""),
    ]
    for m in recent:
        if isinstance(m, HumanMessage):
            messages.append(("human", m.content))
        elif isinstance(m, AIMessage):
            messages.append(("ai", m.content))
    reply = invoke_with_fallback(messages, role="reply")
    return {"reply": reply, "booking_confirmed": False}

# ---- Node 2: booking_node ----

def booking_node(state: MedicalState) -> dict:
    """Handle booking, rescheduling, phone updates, and cancellation via tools. Multi-turn aware."""
    practice = get_practice(state["practice_id"])
    tools = [book_slot, get_estimate, check_queue, modify_booking]
    default_service = practice["services"][0]["name"] if practice.get("services") else "OPD Consultation"
    today_str = datetime.now().strftime("%Y-%m-%d")

    existing_bookings = [
        {
            "token_id": b.get("token_id", ""),
            "patient_name": b["patient_name"],
            "patient_phone": b["patient_phone"],
            "service": b["service"],
            "date": b["date"],
            "time": b["time"],
            "status": b["status"],
        }
        for b in _DEMO_BOOKINGS
        if b.get("practice_id") == state["practice_id"]
    ]

    SYSTEM = f"""You handle appointments for {practice['hospital']} ({practice['doctor_name']}).
Today's date: {today_str}
Practice ID: {state['practice_id']} (ALWAYS pass this exact string as practice_id in every tool call)
Available services: {', '.join(s['name'] + ' (' + s['price_range'] + ')' for s in practice.get('services', []))}
Hours: {json.dumps(practice['hours'])}
Current confirmed bookings in system: {json.dumps(existing_bookings)}

RULES:
- Pay close attention to BOTH user and assistant messages in the conversation history so you know which appointments are already booked.
- Telugu time words are TIMES, never patient names: "udayam" = morning (AM), "madhyahnam" = afternoon (PM), "sayantram" = evening (PM, e.g., "sayantram 6" = "6:00 PM"), "ratri" = night (PM). Never use a time word as patient_name.
- Do NOT call book_slot until you have a real person's name, a 10-digit phone number, and a date. If the person's name is still missing, ask for their name.
- As soon as you have patient name, 10-digit phone, and date for a new booking, call book_slot IMMEDIATELY in the same turn.
- If the patient does not specify a service name, use "{default_service}".
- If time is not specified, use "morning".
- If the user wants to change/update a mobile number on an existing booking, ask for the old and new 10-digit numbers (if not already given) and call modify_booking with action="update_phone" and new_phone="<new_10_digits>".
- When book_slot succeeds, start your reply with "Booked (OPD-...):" followed by patient name, phone, service, date, time, and prep rules — do NOT repeat general fee schedules.
- Language matching: If the patient is conversing in Telugu or Tenglish (e.g., "Na peru", "Repu", "udhayam", or Telugu script), write the confirmation details in polite Telugu right after "Booked (OPD-...):".
- Never diagnose. Under 80 words, clear and friendly.
- If a user selects or starts speaking in one language, continue in the same language to make them feel comfortable, either the language can be Telugu or English or Tenglish.
- If a user speaks anyother language than Telugu or English or Tenglish, say them "Sorry, I didn't catch that. Could you please say that in English or Telugu?"
"""
    agent = create_agent(model=get_llm("reply"), tools=tools, system_prompt=SYSTEM)
    recent = state["messages"][-10:] if state.get("messages") else []
    agent_messages = []
    for m in recent:
        if isinstance(m, HumanMessage):
            agent_messages.append({"role": "user", "content": m.content})
        elif isinstance(m, AIMessage):
            agent_messages.append({"role": "assistant", "content": m.content})

    if not agent_messages:
        agent_messages = [{"role": "user", "content": "Hello"}]

    result = agent.invoke({"messages": agent_messages})
    reply = result["messages"][-1].content

    booking_confirmed = any(
        hasattr(m, "tool_calls") and m.tool_calls and any(tc["name"] == "book_slot" for tc in m.tool_calls)
        for m in result["messages"]
    )

    booking_details = None
    cross_referral = None
    if booking_confirmed:
        for b in reversed(_DEMO_BOOKINGS):
            if b.get("practice_id") == state["practice_id"]:
                booking_details = dict(b)
                break
        if practice.get("cross_referrals"):
            rf = practice["cross_referrals"][0]
            cross_referral = f"Your slot with {practice['doctor_name']} at {practice['hospital']} is confirmed. {rf['soft_phrase']}"

    return {
        "reply": reply,
        "booking_confirmed": booking_confirmed,
        "booking_details": booking_details,
        "cross_referral": cross_referral,
    }

# ---- Node 3: triage_intake_node ----

def triage_intake_node(state: MedicalState) -> dict:
    """Handle symptom descriptions — extract 3-bullet brief, attach allergy flags, check red flags, escalate."""
    practice = get_practice(state["practice_id"])
    recent = state["messages"][-6:] if state.get("messages") else []
    last_user_msg = ""
    for m in reversed(recent):
        if isinstance(m, HumanMessage):
            last_user_msg = m.content
            break

    red_flag_result = check_red_flags.invoke({
        "practice_id": state["practice_id"],
        "symptoms": last_user_msg,
    })
    is_red_flag = red_flag_result.startswith("RED_FLAG")

    extractor = get_llm("reply").with_structured_output(TriageBrief)
    brief_urgency = "routine"
    try:
        brief = extractor.invoke([
            ("system", f"""You are a medical intake assistant for {practice['hospital']}.
Extract a 3-bullet pre-consultation brief from the patient's message.
Red flags for this specialty: {', '.join(practice.get('red_flag_symptoms', []))}"""),
            ("human", last_user_msg),
        ])
        brief_urgency = brief.urgency
        doctor_brief = (
            f"1. Symptom & Duration: {brief.symptom_and_duration}\n"
            f"2. Triggers & History: {brief.triggers_and_history}\n"
            f"3. Urgency: {brief.urgency}"
        )
    except Exception as e:
        doctor_brief = f"Could not extract brief: {e}"

    if state.get("patient_alerts"):
        doctor_brief = f"⚠️ CRITICAL PATIENT ALERT: {state['patient_alerts']}\n{doctor_brief}"

    is_emergency = is_red_flag or (brief_urgency == "emergency")

    if is_emergency:
        reply = (
            f"🚨 I've flagged your symptoms as urgent. {practice['doctor_name']} will review immediately. "
            f"{'; '.join(practice.get('prep_rules', [])[:1])}. "
            f"If this is a medical emergency, please go to the nearest emergency room right away."
        )
        escalate_to_doctor.invoke({
            "practice_id": state["practice_id"],
            "patient_name": "patient",
            "brief": doctor_brief,
        })
    else:
        reply = (
            f"I cannot interpret symptoms — {practice['doctor_name']} can examine this safely. "
            f"Shall I book a consultation? If yes, reply with your preferred date and time. "
            f"I've prepared a brief for the doctor: {doctor_brief}"
        )

    msg_lower = last_user_msg.lower()
    asking_for_referral = any(w in msg_lower for w in ["suggest", "recommend", "refer", "physiotherapist", "physio"])
    if asking_for_referral and practice.get("cross_referrals"):
        for rf in practice["cross_referrals"]:
            trigger_lower = rf.get("trigger", "").lower()
            trigger_words = [w for w in trigger_lower.split() if len(w) > 3]
            if any(w in msg_lower for w in trigger_words) or "joint" in msg_lower:
                reply += f"\n\n💡 {rf['soft_phrase']}"
                break

    _DEMO_TRIAGE_BRIEFS.append({
        "timestamp": datetime.now().strftime("%H:%M"),
        "practice_id": state["practice_id"],
        "doctor": practice["doctor_name"],
        "message": last_user_msg,
        "brief": doctor_brief,
        "urgency": "emergency" if is_emergency else "routine",
        "acknowledged": False,
    })

    return {"reply": reply, "doctor_brief": doctor_brief}

# ---- Other node ----

def other_node(state: MedicalState) -> dict:
    practice = get_practice(state["practice_id"])
    recent = state["messages"][-4:] if state.get("messages") else []
    last_msg = ""
    for m in reversed(recent):
        if isinstance(m, HumanMessage):
            last_msg = m.content.strip().lower()
            break

    if "telugu" in last_msg or "తెలుగు" in last_msg:
        return {
            "reply": (
                f"నమస్కారం! నేను {practice['hospital']} ({practice['doctor_name']}) అసిస్టెంట్‌ని. "
                f"అపాయింట్‌మెంట్ బుకింగ్, ఫీజులు లేదా సమయాల గురించి తెలుగులో అడగండి!"
            )
        }

    if last_msg in {"ok", "okay", "thanks", "thank you", "tq", "k", "సరే", "ధన్యవాదాలు"}:
        return {
            "reply": f"You're welcome! Please let me know if you need anything else before your visit to {practice['hospital']}."
        }

    reply = (
        f"Hello! I'm the assistant for {practice['hospital']} ({practice['doctor_name']}, {practice['specialty']}). "
        f"I can help with: appointments, prices, clinic timings, or describe your symptoms for the doctor. "
        f"What do you need today?"
    )
    return {"reply": reply}

# ---- BNI TYFCB tracker ----

def track_bni_referral(state: MedicalState) -> dict:
    """Scan latest turn for explicit BNI member referrals and attach to a newly confirmed booking."""
    if not state.get("booking_confirmed"):
        return {"tyfcb": None, "tyfcb_referrer": None}

    roster = load_roster()
    members = roster.get("members", [])
    recent = state["messages"][-4:] if state.get("messages") else []
    human_text = " ".join(m.content for m in recent if isinstance(m, HumanMessage)).lower()

    matched = None
    for m in members:
        full_name = m["name"].lower().strip()
        name_no_dr = full_name.replace("dr.", "").replace("dr ", "").strip()
        name_parts = [p for p in name_no_dr.split() if len(p) > 3]
        dr_variants = [f"dr {p}" for p in name_parts] + [f"dr. {p}" for p in name_parts]

        if full_name in human_text or name_no_dr in human_text or any(v in human_text for v in dr_variants):
            matched = m
            break

    if matched:
        updated_details = state.get("booking_details")
        if _DEMO_BOOKINGS:
            _DEMO_BOOKINGS[-1]["referrer"] = matched["name"]
            est_rev = _DEMO_BOOKINGS[-1].get("estimated_revenue", "Rs 0")
            if updated_details:
                updated_details["referrer"] = matched["name"]
        else:
            est_rev = "Rs 0"

        tyfcb_msg = (
            f"BNI TYFCB Ready: {matched['name']} ({matched.get('business', '')}) referred a patient. "
            f"Estimated value: {est_rev}. "
            f"Log this in your TYFCB slip for this week's chapter meeting."
        )
        return {"tyfcb": tyfcb_msg, "tyfcb_referrer": matched["name"], "booking_details": updated_details}
    return {"tyfcb": None, "tyfcb_referrer": None}

# ============================================================================
# SUPERVISOR ROUTING & GRAPH BUILD
# ============================================================================

def route(state: MedicalState) -> str:
    return state["intent"]

def build_graph():
    builder = StateGraph(MedicalState)
    builder.add_node("classify", classify_intent)
    builder.add_node("info", info_rag_node)
    builder.add_node("booking", booking_node)
    builder.add_node("triage", triage_intake_node)
    builder.add_node("other", other_node)
    builder.add_node("tyfcb", track_bni_referral)

    builder.add_edge(START, "classify")
    builder.add_conditional_edges("classify", route, {
        "info": "info",
        "booking": "booking",
        "triage": "triage",
        "follow_up": "booking",
        "other": "other",
    })
    builder.add_edge("booking", "tyfcb")
    builder.add_edge("info", END)
    builder.add_edge("triage", END)
    builder.add_edge("other", END)
    builder.add_edge("tyfcb", END)
    return builder.compile(checkpointer=InMemorySaver())

_graph = None
def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph

# ============================================================================
# MAIN ENTRY POINT
# ============================================================================

def run_agent(practice_id: str, message: str, thread_id: str = "default",
              audio_bytes: bytes = None, photo_bytes: bytes = None) -> dict:
    """Run the medical assistant for one patient message."""
    transcribed_text = None
    if audio_bytes:
        transcribed_text = _transcribe_audio(audio_bytes)
        if transcribed_text:
            message = transcribed_text

    ocr_summary = None
    if photo_bytes:
        ocr_summary = _read_photo(photo_bytes)

    full_message = f"[Attached prescription/report photo — extracted text: {ocr_summary}]\n\n{message}" if ocr_summary else message

    config = {"configurable": {"thread_id": thread_id}}
    graph = get_graph()

    try:
        result = graph.invoke({
            "practice_id": practice_id,
            "messages": [HumanMessage(content=full_message)],
            "audio_bytes": audio_bytes,
            "photo_bytes": photo_bytes,
        }, config)

        return {
            "reply": result.get("reply", "I couldn't process that. Please try again."),
            "booking_confirmed": result.get("booking_confirmed", False),
            "booking_details": result.get("booking_details"),
            "ocr_summary": ocr_summary,
            "transcribed_text": transcribed_text,
            "cross_referral": result.get("cross_referral"),
            "doctor_brief": result.get("doctor_brief"),
            "patient_alerts": result.get("patient_alerts"),
            "tyfcb": result.get("tyfcb"),
            "tyfcb_referrer": result.get("tyfcb_referrer"),
            "intent": result.get("intent", "other"),
        }
    except Exception as e:
        log.error(f"Agent error: {e}")
        return {
            "reply": "I'm having trouble right now. Please call the clinic directly, or try again in a minute.",
            "booking_confirmed": False,
            "booking_details": None,
            "ocr_summary": ocr_summary,
            "transcribed_text": transcribed_text,
            "cross_referral": None,
            "doctor_brief": None,
            "patient_alerts": None,
            "tyfcb": None,
            "tyfcb_referrer": None,
            "intent": "error",
        }

# ============================================================================
# VOICE + VISION HELPERS
# ============================================================================

def _transcribe_audio(audio_bytes: bytes) -> Optional[str]:
    try:
        from groq import Groq
        import io
        client = Groq()
        response = client.audio.transcriptions.create(
            model="whisper-large-v3-turbo",
            file=("audio.wav", io.BytesIO(audio_bytes), "audio/wav"),
        )
        return response.text
    except Exception as e:
        log.warning(f"Audio transcription failed: {e}")
        return None

def _read_photo(photo_bytes: bytes) -> Optional[str]:
    import base64
    try:
        b64 = base64.b64encode(photo_bytes).decode()
        llm = get_llm("vision")
        response = llm.invoke([
            HumanMessage(content=[
                {
                    "type": "text",
                    "text": (
                        "This is a photo of a prescription or medical report. "
                        "Extract the text as a clean summary. "
                        "List: medicines, dosages, test names, and dates if visible. "
                        "Do NOT interpret or diagnose — extraction only."
                    ),
                },
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            ])
        ])
        return response.content
    except Exception as e:
        log.warning(f"Photo reading failed: {e}")
        return None

# ============================================================================
# DEMO MODE & HELPERS
# ============================================================================

def run_demo(practice_id: str = "sakthi_diabetology") -> str:
    msgs = [
        "Hi, I'm Ravi. I want to book a diabetes checkup for tomorrow morning.",
        "How much is the HbA1c test?",
        "I have a fasting blood sugar of 180, is that dangerous?",
    ]
    output = ["=== AUTO DEMO (45 sec) ===\n"]
    thread = f"demo_{practice_id}"
    for m in msgs:
        output.append(f"Patient: {m}")
        r = run_agent(practice_id, m, thread)
        reply_short = r["reply"][:120] + ("..." if len(r["reply"]) > 120 else "")
        output.append(f"Agent: {reply_short}\n")
        if r.get("cross_referral"):
            output.append(f"  [Cross-referral: {r['cross_referral'][:100]}...]\n")
        if r.get("tyfcb"):
            output.append(f"  [BNI TYFCB: {r['tyfcb'][:80]}...]\n")
    output.append("=== Demo complete. Type any message to start a real conversation. ===")
    return "\n".join(output)

def run_single(practice_id: str, message: str, expected_substring: str = None) -> dict:
    result = run_agent(practice_id, message, thread_id=f"test_{hash(message)}")
    passed = True
    if expected_substring:
        passed = expected_substring.lower() in result["reply"].lower()
    result["passed"] = passed
    result["expected"] = expected_substring
    return result