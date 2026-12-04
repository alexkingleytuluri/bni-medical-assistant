"""
app.py — Streamlit 3-Tab Application for the Config-Driven Medical Practice Assistant.

Tab 1: Patient Mobile Assistant (Welcome cards, Service Menu, Instant Quick-Action Pills, Mic + Photo, Booking Lookup)
Tab 2: Doctor Command Center (Live Triage Inbox, Interactive OPD Queue, Patient-Specific WhatsApp & Google Review Links)
Tab 3: BNI Referral Network (Chapter Peer Directory with Real Member Numbers, Copyable TYFCB Slip Generator)
"""

import os
import re
import csv
import urllib.parse
import streamlit as st
from datetime import datetime
import qrcode
from io import BytesIO, StringIO

from agent import (
    run_agent, run_demo, get_demo_bookings, clear_demo_bookings,
    get_triage_briefs, clear_triage_briefs, modify_booking,
    list_practices, get_practice, load_roster
)

# ============================================================================
# HELPER: FORMAT INDIAN PHONE NUMBERS FOR WHATSAPP (wa.me)
# ============================================================================

def format_wa_phone(raw_phone: str, fallback: str = "919000000000") -> str:
    """Normalize a phone string into E.164 digits without '+' (e.g., 918885939377)."""
    digits = re.sub(r"\D", "", str(raw_phone or ""))
    if len(digits) == 10:
        return f"91{digits}"
    if len(digits) == 12 and digits.startswith("91"):
        return digits
    if len(digits) > 10:
        return digits
    fb_digits = re.sub(r"\D", "", str(fallback or "919000000000"))
    return f"91{fb_digits}" if len(fb_digits) == 10 else fb_digits

def build_wa_url(raw_phone: str, message: str, fallback: str = "919000000000") -> str:
    phone_digits = format_wa_phone(raw_phone, fallback=fallback)
    encoded_msg = urllib.parse.quote(message)
    return f"https://wa.me/{phone_digits}?text={encoded_msg}"

def trigger_chat_turn(prompt_text: str, audio_bytes: bytes = None, photo_bytes: bytes = None):
    """Append user turn, invoke agent immediately, and store assistant response."""
    practice = get_practice(st.session_state.active_practice)
    display_msg = prompt_text or ("🎤 (Voice note sent)" if audio_bytes else "📷 (Prescription photo uploaded)")
    st.session_state.chat_history.append({"role": "user", "content": display_msg})

    with st.spinner(f"🏥 {practice['hospital']} Assistant is replying..."):
        result = run_agent(
            practice_id=st.session_state.active_practice,
            message=prompt_text or "(voice/photo input)",
            thread_id=st.session_state.thread_id,
            audio_bytes=audio_bytes,
            photo_bytes=photo_bytes,
        )

    st.session_state.chat_history.append({
        "role": "assistant",
        "content": result["reply"],
        "cross_referral": result.get("cross_referral"),
        "tyfcb": result.get("tyfcb"),
        "doctor_brief": result.get("doctor_brief"),
    })

# ============================================================================
# PAGE CONFIG & CUSTOM STYLING
# ============================================================================

st.set_page_config(
    page_title="Medical Practice Assistant • BNI Believers",
    page_icon="🏥",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
    .hero-banner {
        background: linear-gradient(135deg, #0B5D51 0%, #0E7C6B 60%, #149682 100%);
        color: white;
        padding: 20px 24px;
        border-radius: 14px;
        margin-bottom: 18px;
        box-shadow: 0 4px 14px rgba(14, 124, 107, 0.18);
    }
    .hero-title {
        font-size: 24px;
        font-weight: 700;
        margin: 0;
        letter-spacing: -0.3px;
    }
    .hero-sub {
        font-size: 14px;
        opacity: 0.92;
        margin-top: 4px;
    }
    .hero-badges {
        margin-top: 12px;
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
    }
    .badge-pill {
        background: rgba(255, 255, 255, 0.18);
        border: 1px solid rgba(255, 255, 255, 0.3);
        padding: 4px 12px;
        border-radius: 999px;
        font-size: 12px;
        font-weight: 600;
    }
    .welcome-box {
        background: #f4fbf9;
        border: 1px solid #cce8e2;
        border-left: 5px solid #0E7C6B;
        padding: 16px 18px;
        border-radius: 10px;
        margin-bottom: 14px;
    }
    .service-card {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        padding: 12px 14px;
        margin-bottom: 8px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.04);
    }
    .service-price {
        color: #0E7C6B;
        font-weight: 700;
        font-size: 14px;
    }
    .booking-card {
        background: #f0f7f6;
        border-left: 4px solid #0E7C6B;
        padding: 12px 16px;
        border-radius: 8px;
        margin: 8px 0;
    }
    .tyfcb-card {
        background: #fffbeb;
        border-left: 4px solid #d97706;
        padding: 12px 16px;
        border-radius: 8px;
        margin: 8px 0;
    }
    .referral-card {
        background: #f0fdf4;
        border-left: 4px solid #16a34a;
        padding: 12px 16px;
        border-radius: 8px;
        margin: 8px 0;
    }
    .brief-card {
        background: #f5f3ff;
        border-left: 4px solid #7c3aed;
        padding: 12px 16px;
        border-radius: 8px;
        margin: 8px 0;
        font-size: 13.5px;
    }
    .urgent-card {
        background: #fef2f2;
        border-left: 5px solid #dc2626;
        padding: 12px 16px;
        border-radius: 8px;
        margin: 8px 0;
    }
    .metric-card {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        padding: 16px;
        text-align: center;
        box-shadow: 0 1px 4px rgba(0,0,0,0.03);
    }
    .metric-value {
        font-size: 28px;
        font-weight: 700;
        color: #0E7C6B;
    }
    .metric-label {
        font-size: 12px;
        color: #64748b;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.4px;
    }
</style>
""", unsafe_allow_html=True)

# ============================================================================
# SESSION STATE
# ============================================================================

if "chat_history" not in st.session_state:
    st.session_state.chat_history = []
if "active_practice" not in st.session_state:
    st.session_state.active_practice = "sakthi_diabetology"
if "thread_id" not in st.session_state:
    st.session_state.thread_id = f"patient_{datetime.now().strftime('%H%M%S')}"
if "booking_statuses" not in st.session_state:
    st.session_state.booking_statuses = {}
if "ack_briefs" not in st.session_state:
    st.session_state.ack_briefs = set()

# ============================================================================
# SIDEBAR: CLINIC SELECTOR & DEMO CONTROLS
# ============================================================================

st.sidebar.title("🏥 Practice Assistant")
st.sidebar.caption("BNI Believers • Multi-Clinic AI Engine")

practices = list_practices()
practice_labels = {
    pid: f"{get_practice(pid)['doctor_name']} — {get_practice(pid)['specialty']}"
    for pid in practices
}

selected = st.sidebar.selectbox(
    "Active Clinic (1-Click Switch)",
    options=practices,
    format_func=lambda pid: practice_labels[pid],
    index=practices.index(st.session_state.active_practice),
)
if selected != st.session_state.active_practice:
    st.session_state.active_practice = selected
    st.session_state.chat_history = []
    st.session_state.thread_id = f"patient_{datetime.now().strftime('%H%M%S')}"
    st.rerun()

practice = get_practice(st.session_state.active_practice)

st.sidebar.markdown(f"""
**{practice['hospital']}**  
{practice['specialty']}  
📞 Roster: `{practice['roster_phone']}`  
📍 {practice.get('address', 'Rajahmundry, AP')}
""")

st.sidebar.divider()
st.sidebar.markdown("**🎬 Live Pitch Controls**")
col_d1, col_d2 = st.sidebar.columns(2)
with col_d1:
    if st.button("▶ /demo Pitch", use_container_width=True):
        with st.spinner("Running 45-sec demo..."):
            st.session_state.demo_output = run_demo(st.session_state.active_practice)
        st.rerun()
with col_d2:
    if st.button("🔄 Reset Chat", use_container_width=True):
        st.session_state.chat_history = []
        st.session_state.thread_id = f"patient_{datetime.now().strftime('%H%M%S')}"
        st.session_state.pop("demo_output", None)
        st.rerun()

if st.sidebar.button("🧹 Reset All Demo Data", use_container_width=True):
    clear_demo_bookings()
    clear_triage_briefs()
    st.session_state.chat_history = []
    st.session_state.booking_statuses = {}
    st.session_state.ack_briefs = set()
    st.rerun()

# QR Code for Mobile Testing
st.sidebar.divider()
st.sidebar.markdown("**📱 Mobile QR Code**")
st.sidebar.caption("Scan with phone camera — zero install")
try:
    app_url = None
    try:
        app_url = st.secrets.get("APP_URL")
    except Exception:
        pass
    if not app_url:
        app_url = os.getenv("APP_URL", "https://your-streamlit-app.streamlit.app")
    qr = qrcode.QRCode(box_size=4, border=2)
    qr.add_data(app_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = BytesIO()
    img.save(buf, format="PNG")
    st.sidebar.image(buf.getvalue(), caption=app_url[:42], use_container_width=True)
except Exception as e:
    st.sidebar.info(f"QR unavailable: {e}")

# ============================================================================
# TOP HERO BANNER
# ============================================================================

all_bookings = get_demo_bookings()
clinic_bookings = [b for b in all_bookings if b.get("practice_id") == st.session_state.active_practice]
avg_wait = max(12, len(clinic_bookings) * practice.get("avg_consult_minutes", 12))
mon_fri_hours = practice.get("hours", {}).get("mon_fri", "9:00 AM – 1:00 PM, 5:00 PM – 9:00 PM")

st.markdown(f"""
<div class="hero-banner">
    <div class="hero-title">🏥 {practice['hospital']}</div>
    <div class="hero-sub">{practice['doctor_name']} • {practice['specialty']}</div>
    <div class="hero-badges">
        <span class="badge-pill">🟢 OPD Open Now</span>
        <span class="badge-pill">🕒 {mon_fri_hours}</span>
        <span class="badge-pill">⏱ Est. Wait: ~{avg_wait} mins</span>
        <span class="badge-pill">🌐 English & తెలుగు Supported</span>
    </div>
</div>
""", unsafe_allow_html=True)

# ============================================================================
# 3-TAB NAVIGATION
# ============================================================================

tab1, tab2, tab3 = st.tabs([
    "📱 Patient Assistant",
    "📊 Doctor Command Center",
    "🤝 BNI Referral Network",
])

# ============================================================================
# TAB 1: PATIENT MOBILE ASSISTANT
# ============================================================================

with tab1:
    if "demo_output" in st.session_state:
        st.info("🎬 **Automated 45-Second Sales Pitch Output**")
        st.code(st.session_state.demo_output, language="text")

    # Welcome Card & Interactive Service Menu when chat is fresh
    if not st.session_state.chat_history:
        st.markdown(f"""
        <div class="welcome-box">
            <strong>Namaste! Welcome to {practice['hospital']}.</strong><br>
            I'm {practice['doctor_name']}'s AI Receptionist. I can book your appointment in 10 seconds,
            share test & consultation fees, check live queue wait times, or prepare a pre-visit summary for the doctor.
        </div>
        """, unsafe_allow_html=True)

        st.markdown("**Popular Services & Ballpark Fees (Click to Book Immediately):**")
        services = practice.get("services", [])
        if services:
            svc_cols = st.columns(min(len(services), 4))
            for idx, svc in enumerate(services[:4]):
                with svc_cols[idx]:
                    st.markdown(f"""
                    <div class="service-card">
                        <strong>{svc['name']}</strong><br>
                        <span class="service-price">{svc['price_range']}</span> • {svc['duration_min']} min
                    </div>
                    """, unsafe_allow_html=True)
                    if st.button(f"Book {svc['name'][:18]}", key=f"svc_btn_{idx}", use_container_width=True):
                        trigger_chat_turn(f"I want to book {svc['name']} for tomorrow morning")
                        st.rerun()

    # Render Chat History
    for msg in st.session_state.chat_history:
        if msg["role"] == "user":
            st.chat_message("user", avatar="🧑").write(msg["content"])
        else:
            st.chat_message("assistant", avatar="🏥").write(msg["content"])
            if msg.get("cross_referral"):
                st.markdown(f'<div class="referral-card">💡 {msg["cross_referral"]}</div>', unsafe_allow_html=True)
            if msg.get("tyfcb"):
                st.markdown(f'<div class="tyfcb-card">🤝 {msg["tyfcb"]}</div>', unsafe_allow_html=True)
            if msg.get("doctor_brief"):
                formatted_brief = msg["doctor_brief"].replace("\n", "<br>")
                st.markdown(f'<div class="brief-card">📋 <strong>Pre-Consultation Brief Sent to Doctor:</strong><br>{formatted_brief}</div>', unsafe_allow_html=True)

    st.divider()

    # Instant One-Click Scenario & Language Quick-Action Pills
    st.markdown("**Quick Actions & Demo Scenarios (1-Click Run):**")
    p_cols = st.columns(5)
    pills = [
        ("📅 Book Slot", "I want to book an appointment"),
        ("💰 Fees & Timings", "What are your consultation fees and clinic timings?"),
        ("🇮🇳 తెలుగులో అడగండి", "రేపు డాక్టర్ గారి అపాయింట్‌మెంట్ టైమింగ్స్ ఏమిటి?"),
        ("🤝 BNI Referral Test", "Dr. Indrajit sent me. I'm Ravi, phone 9876543210, book checkup tomorrow 10 AM"),
        ("🚨 Urgent Triage Test", "I have severe dizziness and sudden chest discomfort"),
    ]
    for idx, (label, prompt_text) in enumerate(pills):
        if p_cols[idx].button(label, key=f"pill_{idx}", use_container_width=True):
            trigger_chat_turn(prompt_text)
            st.rerun()

    # Input Bar + Voice Mic + Prescription Photo Drawer
    in_col, send_col = st.columns([5, 1])
    with in_col:
        user_input = st.text_input(
            "Message",
            key=f"chat_in_{len(st.session_state.chat_history)}",
            placeholder="Type in English or Telugu (e.g., 'I'm Ravi, 9876543210, book tomorrow 10 AM')...",
            label_visibility="collapsed",
        )
    with send_col:
        send_clicked = st.button("Send ➤", type="primary", use_container_width=True)

    with st.expander("🎤 Voice Note / 📷 Upload Prescription Photo / 🔍 Manage My Booking"):
        v_col, ph_col, mg_col = st.columns(3)
        audio_bytes = None
        photo_bytes = None
        with v_col:
            st.markdown("**Voice Note (Telugu / English)**")
            if hasattr(st, "audio_input"):
                mic_audio = st.audio_input("Record voice message", key=f"mic_{len(st.session_state.chat_history)}")
                if mic_audio:
                    audio_bytes = mic_audio.read()
            up_audio = st.file_uploader("Or upload WAV/MP3", type=["wav", "mp3"], key=f"up_aud_{len(st.session_state.chat_history)}")
            if up_audio and not audio_bytes:
                audio_bytes = up_audio.read()

        with ph_col:
            st.markdown("**Prescription / Lab Report OCR**")
            up_photo = st.file_uploader("Upload JPG/PNG", type=["jpg", "jpeg", "png"], key=f"up_img_{len(st.session_state.chat_history)}")
            if up_photo:
                photo_bytes = up_photo.read()
                st.image(photo_bytes, caption="Attached prescription", width=160)

        with mg_col:
            st.markdown("**Check or Cancel Booking**")
            lookup_phone = st.text_input("Enter 10-digit phone", placeholder="9876543210", key="lookup_phone")
            if st.button("Cancel Booking", key="cancel_btn"):
                if lookup_phone:
                    res_msg = modify_booking.invoke({
                        "practice_id": st.session_state.active_practice,
                        "patient_phone": lookup_phone.strip(),
                        "action": "cancel",
                    })
                    st.info(res_msg)
                else:
                    st.warning("Enter your 10-digit phone number first.")

    if send_clicked:
        if not user_input and not audio_bytes and not photo_bytes:
            st.warning("Type a message, record a voice note, or attach a prescription photo.")
        else:
            trigger_chat_turn(user_input, audio_bytes=audio_bytes, photo_bytes=photo_bytes)
            st.rerun()

# ============================================================================
# TAB 2: DOCTOR COMMAND CENTER
# ============================================================================

with tab2:
    triage_list = [t for t in get_triage_briefs() if t.get("practice_id") == st.session_state.active_practice]
    urgent_triage = [t for t in triage_list if t.get("urgency") == "emergency"]
    urgent_bookings = [b for b in clinic_bookings if b.get("urgency") == "priority"]
    total_urgent = len(urgent_triage) + len(urgent_bookings)
    tyfcb_bookings = [b for b in clinic_bookings if b.get("referrer")]

    est_total = sum(
        int(''.join(c for c in re.split(r"[-–]", b.get("estimated_revenue", "0"))[0] if c.isdigit()) or 0)
        for b in clinic_bookings
    )

    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.markdown(f'<div class="metric-card"><div class="metric-value">{len(clinic_bookings)}</div><div class="metric-label">Today\'s OPD Bookings</div></div>', unsafe_allow_html=True)
    with m2:
        st.markdown(f'<div class="metric-card"><div class="metric-value">{total_urgent}</div><div class="metric-label">Urgent / Red-Flag Alerts</div></div>', unsafe_allow_html=True)
    with m3:
        st.markdown(f'<div class="metric-card"><div class="metric-value">{len(tyfcb_bookings)}</div><div class="metric-label">BNI Referrals Logged</div></div>', unsafe_allow_html=True)
    with m4:
        st.markdown(f'<div class="metric-card"><div class="metric-value">₹{est_total:,}</div><div class="metric-label">Est. OPD Revenue</div></div>', unsafe_allow_html=True)

    st.divider()

    # Live Triage & Red-Flag Escalation Inbox
    if triage_list:
        st.markdown("#### 🚨 Live Triage & Pre-Consultation Briefs")
        for idx, t in enumerate(reversed(triage_list)):
            is_emerg = t.get("urgency") == "emergency"
            card_cls = "urgent-card" if is_emerg else "brief-card"
            badge = "🔴 EMERGENCY ESCALATION" if is_emerg else "🟣 ROUTINE PRE-VISIT BRIEF"
            brief_html = t.get("brief", "").replace("\n", "<br>")
            t_col1, t_col2 = st.columns([4, 1])
            with t_col1:
                st.markdown(f"""
                <div class="{card_cls}">
                    <strong>{badge}</strong> • Logged at {t.get('timestamp', '')}<br>
                    <em>Patient said: "{t.get('message', '')}"</em><br><br>
                    {brief_html}
                </div>
                """, unsafe_allow_html=True)
            with t_col2:
                ack_key = f"ack_{idx}_{t.get('timestamp')}"
                if ack_key in st.session_state.ack_briefs:
                    st.success("✅ Reviewed")
                elif st.button("Acknowledge", key=ack_key, use_container_width=True):
                    st.session_state.ack_briefs.add(ack_key)
                    st.rerun()
        st.divider()

    # Main 2-Column Workspace: OPD Queue + TYFCB Summary
    q_col, r_col = st.columns([3, 2])

    with q_col:
        head_c1, head_c2 = st.columns([3, 1])
        with head_c1:
            st.markdown("#### 📅 Today's OPD Queue")
        with head_c2:
            if clinic_bookings:
                csv_buf = StringIO()
                writer = csv.DictWriter(csv_buf, fieldnames=["timestamp", "patient_name", "patient_phone", "service", "date", "time", "urgency", "status", "referrer", "estimated_revenue"], extrasaction="ignore")
                writer.writeheader()
                writer.writerows(clinic_bookings)
                st.download_button("⬇ Export CSV", data=csv_buf.getvalue(), file_name=f"{st.session_state.active_practice}_bookings.csv", mime="text/csv", use_container_width=True)

        if not clinic_bookings:
            st.info("No OPD bookings yet today. Book a slot in the **Patient Assistant** tab to watch it appear here live.")

        review_link = practice.get("google_review_url", "https://g.page/r/your-clinic/review")

        for i, b in enumerate(clinic_bookings):
            b_key = f"{st.session_state.active_practice}_{i}"
            current_status = st.session_state.booking_statuses.get(b_key, b.get("status", "CONFIRMED"))
            urgency_icon = "🔴" if b.get("urgency") == "priority" else "🟢"
            ref_tag = f" • 🤝 Referred by <strong>{b['referrer']}</strong>" if b.get("referrer") else ""
            patient_phone = b.get("patient_phone", "")
            formatted_patient_num = f"+{format_wa_phone(patient_phone)}"

            st.markdown(f"""
            <div class="booking-card">
                <strong>{urgency_icon} {b.get('patient_name', '')}</strong> — {b.get('service', '')}
                <span style="float:right; font-weight:700; color:#0E7C6B;">[{current_status}]</span><br>
                📞 {formatted_patient_num} | 📅 {b.get('date', '')} ({b.get('time', '')}) | 💰 {b.get('estimated_revenue', 'N/A')}{ref_tag}
            </div>
            """, unsafe_allow_html=True)

            # 1) Direct WhatsApp Appointment Confirmation to the PATIENT'S actual number
            confirm_text = (
                f"Hi {b.get('patient_name', '')}, your appointment with {practice['doctor_name']} "
                f"is confirmed for {b.get('date', '')} at {b.get('time', '')}. "
                f"Please arrive 10 min early. - {practice['hospital']}"
            )
            confirm_wa_url = build_wa_url(patient_phone, confirm_text)

            # 2) Direct WhatsApp Google Review Request to the PATIENT'S actual number
            review_text = (
                f"Hi {b.get('patient_name', '')}, thank you for visiting {practice['hospital']} today! "
                f"If you had a great experience with {practice['doctor_name']}, please share a quick 5-star review on Google: {review_link}"
            )
            review_wa_url = build_wa_url(patient_phone, review_text)

            act1, act2, act3, act4 = st.columns(4)
            with act1:
                st.link_button(f"📱 WhatsApp", confirm_wa_url, help=f"Send confirmation via WhatsApp to {formatted_patient_num}", use_container_width=True)
            with act2:
                if st.button("✔ Check-In", key=f"ci_{b_key}", use_container_width=True):
                    st.session_state.booking_statuses[b_key] = "CHECKED-IN"
                    st.rerun()
            with act3:
                st.link_button("⭐ 5★ Review (WA)", review_wa_url, help=f"Send Google Review link via WhatsApp to {formatted_patient_num}", use_container_width=True)
            with act4:
                if st.button("⚠ 1-3★ Alert", key=f"rev_bad_{b_key}", use_container_width=True):
                    st.warning(f"Private callback alert logged for {b.get('patient_name')} ({formatted_patient_num}).")

    with r_col:
        st.markdown("#### 🤝 BNI TYFCB Auto-Tracker")
        if not tyfcb_bookings:
            st.info("When a patient says *'Dr. Indrajit sent me'*, their referral value auto-populates here.")
        for b in tyfcb_bookings:
            st.markdown(f"""
            <div class="tyfcb-card">
                <strong>Referrer: {b.get('referrer', '')}</strong><br>
                Patient: {b.get('patient_name', '')} ({b.get('service', '')})<br>
                Est. Business: <strong>{b.get('estimated_revenue', 'Rs 500')}</strong>
            </div>
            """, unsafe_allow_html=True)

        st.markdown("#### 💡 Active Cross-Referral Triggers")
        for rf in practice.get("cross_referrals", []):
            st.markdown(f"""
            <div class="referral-card">
                <strong>{rf.get('to_category', '')} → {rf.get('to_doctor', '')}</strong><br>
                {rf.get('to_hospital', '')}<br>
                <small><em>Auto-triggers when: {rf.get('trigger', '')}</em></small>
            </div>
            """, unsafe_allow_html=True)

    st.divider()

    # Formatted Clinic Configuration Cards
    st.markdown("#### 🏥 Clinic Configuration & Clinical Guardrails")
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("**🕒 Consultation Hours**")
        for day, hrs in practice.get("hours", {}).items():
            st.write(f"- **{day.replace('_', ' ').title()}:** {hrs}")
        st.markdown("**📋 Patient Prep Instructions**")
        for pr in practice.get("prep_rules", []):
            st.write(f"- {pr}")

    with c2:
        st.markdown("**💳 Services & Fee Schedule**")
        for s in practice.get("services", []):
            st.write(f"- **{s['name']}:** {s['price_range']} ({s['duration_min']} min)")

    with c3:
        st.markdown("**🚨 Red-Flag Escalation Triggers**")
        for rf in practice.get("red_flag_symptoms", []):
            st.error(f"⚠ {rf}")

# ============================================================================
# TAB 3: BNI CHAPTER REFERRAL NETWORK & TYFCB SLIP GENERATOR
# ============================================================================

with tab3:
    st.markdown("### 🤝 BNI Believers — Healthcare Chapter Referral Hub")
    st.caption("Turn every patient visit into trackable chapter referrals and ready-to-log TYFCB slips.")

    roster = load_roster()
    members = roster.get("members", [])

    net_col, slip_col = st.columns([3, 2])

    with net_col:
        h_c1, h_c2 = st.columns([3, 1])
        with h_c1:
            st.markdown("#### 📋 Chapter Healthcare & Allied Directory")
        with h_c2:
            healthcare_only = st.toggle("Healthcare Only", value=True)

        health_keywords = (
            "hospital", "clinic", "doctor", "dr.", "dental", "eye", "cardio",
            "neuro", "ortho", "physio", "gynec", "kidney", "diabet", "pharma",
            "medical", "diagnostic", "lab", "wellness", "nutrition", "ayurved", "homeo"
        )
        filtered_members = [
            m for m in members
            if not healthcare_only or any(
                k in f"{m.get('name', '')} {m.get('business', '')} {m.get('specialty', '')} {m.get('category', '')}".lower()
                for k in health_keywords
            )
        ]

        for idx, m in enumerate(filtered_members):
            m_name = m.get("name", "BNI Member")
            m_biz = m.get("business", m.get("hospital", "Clinic"))
            m_spec = m.get("specialty", m.get("category", "Healthcare"))
            # Read the member's actual phone number from bni_roster.json
            raw_member_phone = m.get("phone") or m.get("mobile") or m.get("contact") or practice.get("roster_phone", "")
            formatted_member_num = f"+{format_wa_phone(raw_member_phone)}"

            intro_msg = (
                f"Hi {m_name}, {practice['doctor_name']} from {practice['hospital']} here. "
                f"Referring a patient to {m_biz} via BNI Believers!"
            )
            intro_url = build_wa_url(raw_member_phone, intro_msg, fallback=practice.get("roster_phone", "919000000000"))

            mc1, mc2 = st.columns([3, 1])
            with mc1:
                st.markdown(f"""
                <div class="service-card">
                    <strong>{m_name}</strong> — <span class="service-price">{m_spec}</span><br>
                    <small>{m_biz} • 📞 {formatted_member_num}</small>
                </div>
                """, unsafe_allow_html=True)
            with mc2:
                st.link_button("📲 Refer Peer", intro_url, help=f"Open WhatsApp chat with {m_name} ({formatted_member_num})", use_container_width=True)

    with slip_col:
        st.markdown("#### 📝 BNI Connect TYFCB Slip Generator")
        st.caption("Copy and paste directly into the BNI Connect mobile app before your weekly meeting:")

        all_referrals = [b for b in all_bookings if b.get("referrer")]
        if all_referrals:
            slip_lines = [
                f"=== BNI BELIEVERS — TYFCB SUMMARY ({datetime.now().strftime('%d %b %Y')}) ===",
                f"Receiving Member: {practice['doctor_name']} ({practice['hospital']})\n",
            ]
            for r in all_referrals:
                slip_lines.append(
                    f"• Thank You To: {r.get('referrer')}\n"
                    f"  Patient: {r.get('patient_name')} | Service: {r.get('service')}\n"
                    f"  Business Closed (Est.): {r.get('estimated_revenue', 'Rs 500')}\n"
                    f"  Referral Type: Tier 1 (Inside Chapter)\n"
                )
            st.code("\n".join(slip_lines), language="text")
        else:
            st.info("No referrals logged in this session yet. Click the **🤝 BNI Referral Test** pill in Tab 1 to generate a live TYFCB slip!")

# ============================================================================
# FOOTER
# ============================================================================

st.divider()
st.caption(
    f"Config-Driven Medical Practice Assistant • BNI Believers, Rajahmundry • "
    f"Active Clinic: {practice['hospital']} • Session: {st.session_state.thread_id}"
)