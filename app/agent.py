from __future__ import annotations

import json
import time
import uuid
from datetime import timedelta
from typing import Any

from app.config import PILOT_BRANDS, now_ist, resolve_reattempt_date, settings
from app.db import db_session
from app.digipin import decode_digipin, encode_digipin, format_digipin, is_valid_digipin
from app.models import (
    BrandConfig,
    Conversation,
    Message,
    OptOut,
    PIIVault,
    Shipment,
    TimelineEvent,
    utcnow,
)
from app.multi_agent import (
    AgentDecision,
    PolicySafetyEngine,
    gemini_orchestrator_tool_select,
    load_conversation_memory,
    map_intent_to_agent_tool,
    record_agent_trace,
)
from app.nlu import extract_nlu
from app.pii import hash_pii, mask_phone, sanitize_text
from app.pincode import infer_language_from_pincode, is_valid_pincode_format, score_address_completeness
from app.realtime import BROKER
from app.schemas import NLUResult
from app.tms_client import TMSClient, TMSClientError


def ensure_default_brands() -> None:
    with db_session() as db:
        for b in PILOT_BRANDS:
            if not db.get(BrandConfig, b):
                db.add(BrandConfig(brand_name=b))


def compute_priority_score(ndr: dict[str, Any]) -> float:
    """Explainable heuristic rescue-priority score (0..100) for ops desk triage."""
    reason_weights = {
        "FUTURE_DELIVERY_REQUESTED": 88.0,
        "ADDRESS_ISSUE": 82.0,
        "COD_NOT_READY": 76.0,
        "CUSTOMER_NOT_REACHABLE": 70.0,
        "CUSTOMER_REFUSED": 42.0,
    }
    base = reason_weights.get(ndr.get("reason_code", ""), 60.0)
    cod = float(ndr.get("cod_amount") or 0)
    cod_bonus = min(10.0, cod / 200.0)
    attempt_bonus = 6.0 if int(ndr.get("attempt_no") or 1) >= 2 else 0.0
    if "not ordered" in str(ndr.get("courier_remark") or "").lower():
        base -= 18.0
    return round(min(99.0, max(10.0, base + cod_bonus + attempt_bonus)), 1)


def upsert_shipment_from_ndr(ndr: dict[str, Any]) -> Shipment:
    awb = ndr["awb"]
    cust = ndr.get("customer") or {}
    addr = ndr.get("address") or {}
    with db_session() as db:
        ship = db.get(Shipment, awb)
        if not ship:
            ship = Shipment(awb=awb)
            db.add(ship)
        ship.ndr_id = ndr.get("ndr_id", ship.ndr_id or "")
        ship.brand = ndr.get("brand", ship.brand or "Unknown")
        ship.reason_code = ndr.get("reason_code", ship.reason_code or "")
        ship.courier_remark = ndr.get("courier_remark", ship.courier_remark or "")
        ship.attempt_no = int(ndr.get("attempt_no") or 1)
        ship.attempted_at = str(ndr.get("attempted_at") or "")
        ship.payment_mode = ndr.get("payment_mode", "COD")
        ship.cod_amount = float(ndr.get("cod_amount") or 0.0)
        ship.customer_name = cust.get("name", ship.customer_name or "")
        ship.customer_phone = cust.get("phone", ship.customer_phone or "")
        ship.preferred_language = cust.get("preferred_language")
        ship.address_line1 = addr.get("line1", ship.address_line1 or "")
        ship.address_landmark = addr.get("landmark", ship.address_landmark or "")
        ship.address_city = addr.get("city", ship.address_city or "")
        ship.address_pincode = addr.get("pincode", ship.address_pincode or "")
        ship.address_completeness_score = score_address_completeness(
            ship.address_line1, ship.address_landmark, ship.address_city, ship.address_pincode, serviceable=bool(ship.address_pincode)
        )["score"]
        ship.items_json = json.dumps(ndr.get("items") or [])
        ship.priority_score = compute_priority_score(ndr)
        db.flush()
        return ship


def _t(lang: str, en: str, hi: str, hinglish: str, ta: str) -> str:
    return {"en": en, "hi": hi, "hinglish": hinglish, "ta": ta}.get(lang, en)


def _opening_message(ship: Shipment, lang: str) -> str:
    items = json.loads(ship.items_json or "[]")
    item_name = items[0]["name"] if items else "order"
    remark = (ship.courier_remark or "").lower()
    rc = ship.reason_code

    if rc == "ADDRESS_ISSUE":
        if "pincode" in remark:
            return _t(
                lang,
                f"Hi! We couldn't deliver your {ship.brand} order ({ship.awb}) due to a pincode mismatch. Could you reply with your complete address, landmark, and 6-digit pincode?",
                f"नमस्ते! पिनकोड मेल न खाने के कारण आपका {ship.brand} ऑर्डर ({ship.awb}) डिलीवर नहीं हो सका। कृपया सही पता, लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
                f"Hi! Pincode mismatch ki wajah se aapka {ship.brand} order ({ship.awb}) deliver nahi ho paya. Please apna sahi address, landmark aur 6-digit pincode share karein.",
                f"வணக்கம்! பின்கோடு பொருந்தாததால் உங்கள் {ship.brand} ஆர்டர் ({ship.awb}) டெலிவரி செய்ய முடியவில்லை. சரியான முகவரி, அடையாளம் (landmark) மற்றும் 6 இலக்க பின்கோடை அனுப்பவும்.",
            )
        return _t(
            lang,
            f"Hi! Our delivery partner couldn't locate your address for your {ship.brand} order ({ship.awb}). Please share your house/flat number, street, nearby landmark, and 6-digit pincode.",
            f"नमस्ते! हमारे डिलीवरी पार्टनर को आपके {ship.brand} ऑर्डर ({ship.awb}) का पता नहीं मिल पाया। कृपया घर/फ्लैट नंबर, लैंडमार्क और पिनकोड साझा करें।",
            f"Hi! Aapke {ship.brand} order ({ship.awb}) ka address locate nahi ho paya. Please house/flat number, landmark aur 6-digit pincode share karein.",
            f"வணக்கம்! உங்கள் {ship.brand} ஆர்டர் ({ship.awb}) முகவரியை கண்டறிய முடியவில்லை. வீட்டு எண், அருகிலுள்ள அடையாளம் மற்றும் பின்கோடை அனுப்பவும்.",
        )

    if rc == "COD_NOT_READY":
        amt = int(ship.cod_amount)
        return _t(
            lang,
            f"Hi! Delivery for your {ship.brand} COD order ({ship.awb}, ₹{amt}) couldn't be completed as cash wasn't ready. Would you like to switch to online prepaid payment or reschedule COD?",
            f"नमस्ते! आपके {ship.brand} COD ऑर्डर ({ship.awb}, ₹{amt}) की डिलीवरी नकद तैयार न होने के कारण नहीं हो सकी। क्या आप ऑनलाइन पेमेंट करना चाहेंगे या डिलीवरी रीशेड्यूल करें?",
            f"Hi! Aapke {ship.brand} COD order ({ship.awb}, ₹{amt}) ki delivery cash ready na hone se nahi ho payi. Kya aap online pay karna chahenge ya reattempt schedule karein?",
            f"வணக்கம்! உங்கள் {ship.brand} COD ஆர்டர் ({ship.awb}, ₹{amt}) பணம் தயாராக இல்லாததால் டெலிவரி செய்யப்படவில்லை. ஆன்லைனில் செலுத்தலாமா அல்லது மறுதேதி நிர்ணயிக்கலாமா?",
        )

    if rc == "CUSTOMER_REFUSED":
        if "not ordered" in remark:
            return _t(
                lang,
                f"Hi! Our courier noted your {ship.brand} {item_name} order ({ship.awb}, ₹{int(ship.cod_amount)} COD) was marked 'not ordered'. Did someone in your household place this, or would you like to confirm return (RTO)?",
                f"नमस्ते! आपके {ship.brand} {item_name} ऑर्डर ({ship.awb}, ₹{int(ship.cod_amount)}) पर 'ऑर्डर नहीं किया' दर्ज हुआ है। क्या आप इसे लेना चाहेंगे या रद्द (रिटर्न) कन्फर्म करें?",
                f"Hi! Aapke {ship.brand} {item_name} order ({ship.awb}, ₹{int(ship.cod_amount)}) par 'not ordered' mark hua hai. Kya aap delivery chahenge ya cancel/return confirm karein?",
                f"வணக்கம்! உங்கள் {ship.brand} {item_name} ஆர்டர் ({ship.awb}, ₹{int(ship.cod_amount)}) 'ஆர்டர் செய்யவில்லை' என குறிக்கப்பட்டுள்ளது. இதை பெற விரும்புகிறீர்களா அல்லது ரத்து செய்யலாமா?",
            )
        return _t(
            lang,
            f"Hi! Delivery for your {ship.brand} {item_name} order ({ship.awb}) was marked refused at the door. Would you like another delivery attempt, or should we confirm return to seller?",
            f"नमस्ते! आपके {ship.brand} {item_name} ऑर्डर ({ship.awb}) की डिलीवरी अस्वीकार दर्ज हुई है। क्या आप दोबारा डिलीवरी चाहेंगे या रिटर्न कन्फर्म करें?",
            f"Hi! Aapka {ship.brand} {item_name} order ({ship.awb}) refused mark hua hai. Kya aap re-delivery chahenge ya return confirm karein?",
            f"வணக்கம்! உங்கள் {ship.brand} {item_name} ஆர்டர் ({ship.awb}) மறுக்கப்பட்டது என குறிக்கப்பட்டுள்ளது. மீண்டும் டெலிவரி செய்யலாமா அல்லது திருப்பி அனுப்பலாமா?",
        )

    if rc == "FUTURE_DELIVERY_REQUESTED":
        return _t(
            lang,
            f"Hi! We noted you requested delivery later for your {ship.brand} order ({ship.awb}). Which day (today to 3 days ahead, excluding Sunday) and slot (morning, afternoon, or evening) works for you?",
            f"नमस्ते! आपके {ship.brand} ऑर्डर ({ship.awb}) के लिए आपने बाद में डिलीवरी का अनुरोध किया था। अगले 3 दिनों (रविवार छोड़कर) में कौन-सा दिन और समय (सुबह, दोपहर या शाम) ठीक रहेगा?",
            f"Hi! Aapne {ship.brand} order ({ship.awb}) ke liye baad mein delivery maangi thi. Agle 3 din (Sunday chhodkar) mein kaunsa din aur slot (morning/afternoon/evening) theek rahega?",
            f"வணக்கம்! உங்கள் {ship.brand} ஆர்டர் ({ship.awb}) பின்னர் டெலிவரி செய்ய கோரியுள்ளீர்கள். அடுத்த 3 நாட்களில் (ஞாயிறு தவிர) எந்த நாள் மற்றும் நேரம் (காலை/மதியம்/மாலை) வசதியாக இருக்கும்?",
        )

    # CUSTOMER_NOT_REACHABLE (default)
    return _t(
        lang,
        f"Hi! We tried delivering your {ship.brand} {item_name} order ({ship.awb}) today, but couldn't reach you. Would you like to reschedule for morning, afternoon, or evening within the next 3 days?",
        f"नमस्ते! आज हम आपका {ship.brand} {item_name} ऑर्डर ({ship.awb}) डिलीवर करने आए थे, लेकिन संपर्क नहीं हो पाया। अगले 3 दिनों में सुबह, दोपहर या शाम किस समय डिलीवरी करें?",
        f"Hi! Aaj aapka {ship.brand} {item_name} order ({ship.awb}) deliver karne ki koshish ki par contact nahi ho paya. Agle 3 din mein morning, afternoon ya evening slot bata sakte hain?",
        f"வணக்கம்! இன்று உங்கள் {ship.brand} {item_name} ஆர்டர் ({ship.awb}) டெலிவரி செய்ய முயற்சித்தோம், ஆனால் தொடர்பு கொள்ள முடியவில்லை. அடுத்த 3 நாட்களில் காலை, மதியம் அல்லது மாலை எப்போது வரலாம்?",
    )


def _record_pii_tokens(conversation_id: str, ship: Shipment) -> None:
    with db_session() as db:
        entries = [
            (f"name_{conversation_id}", "NAME", ship.customer_name),
            (f"phone_{conversation_id}", "PHONE", ship.customer_phone),
        ]
        for tok, ptype, val in entries:
            if val and not db.get(PIIVault, tok):
                db.add(PIIVault(token=tok, conversation_id=conversation_id, pii_type=ptype, raw_value=val))


def start_ndr_conversation(
    *,
    awb: str,
    tms_api_key: str,
    channel: str = "eval",
    tms_base_url: str | None = None,
    transport=None,
) -> dict[str, Any]:
    """
    Start an NDR rescue conversation by reading shipment/NDR from TMS using the caller's tms_api_key.
    Used identically by POST /api/eval/conversations and the Web Chat UI.
    """
    ensure_default_brands()
    client = TMSClient(api_key=tms_api_key, base_url=tms_base_url, transport=transport)

    ndr_data: dict[str, Any] | None = None
    try:
        page = client.get_ndr_page(status="open", awb=awb, priority="high")
        items = page.get("items") or page.get("data") or page.get("ndrs") or []
        if items:
            ndr_data = items[0]
    except TMSClientError:
        ndr_data = None

    if not ndr_data:
        ship_remote = client.get_shipment(awb)
        ndr_data = {
            "ndr_id": ship_remote.get("ndr_id", f"NDR_{awb}"),
            "awb": awb,
            "brand": ship_remote.get("brand", "Unknown"),
            "reason_code": ship_remote.get("reason_code", "CUSTOMER_NOT_REACHABLE"),
            "courier_remark": ship_remote.get("courier_remark", ""),
            "attempt_no": ship_remote.get("attempt_no", 1),
            "attempted_at": ship_remote.get("attempted_at", ""),
            "payment_mode": ship_remote.get("payment_mode", "COD"),
            "cod_amount": ship_remote.get("cod_amount", 0),
            "customer": ship_remote.get("customer", {}),
            "address": ship_remote.get("address", {}),
            "items": ship_remote.get("items", []),
        }

    ship = upsert_shipment_from_ndr(ndr_data)
    phone_hash = hash_pii(ship.customer_phone or awb)

    with db_session() as db:
        opted = db.query(OptOut).filter((OptOut.awb == awb) | (OptOut.phone_hash == phone_hash)).first()

    conv_id = f"conv_{uuid.uuid4().hex[:10]}"
    lang = ship.preferred_language if ship.preferred_language in ("en", "hi", "hinglish", "ta") else infer_language_from_pincode(ship.address_pincode, ship.address_city)

    if opted:
        msg_text = _t(
            lang,
            "You have opted out of delivery messages. No further automated messages will be sent.",
            "आपने संदेशों से ऑप्ट-आउट किया है। आगे कोई स्वचालित संदेश नहीं भेजा जाएगा।",
            "Aap opt-out kar chuke hain. Aage koi automated message nahi bheja jayega.",
            "நீங்கள் செய்திகளை நிறுத்தியுள்ளீர்கள். இனி தானியங்கி செய்திகள் அனுப்பப்படாது.",
        )
        with db_session() as db:
            db.add(
                Conversation(
                    id=conv_id,
                    awb=awb,
                    channel=channel,
                    tms_api_key=tms_api_key,
                    language=lang,
                    state="OPTED_OUT",
                    ai_paused=True,
                )
            )
            db.add(Message(conversation_id=conv_id, sender="SYSTEM", text=msg_text, masked_text=msg_text, language=lang))
        return {"conversation_id": conv_id, "messages": [{"text": msg_text}]}

    opener = _opening_message(ship, lang)
    masked_opener = sanitize_text(opener, ship.customer_name, ship.customer_phone, ship.address_line1)

    with db_session() as db:
        brand_cfg = db.get(BrandConfig, ship.brand)
        delay_mins = brand_cfg.reminder_delay_minutes if brand_cfg else settings.reminder_delay_minutes

        db.add(
            Conversation(
                id=conv_id,
                awb=awb,
                channel=channel,
                tms_api_key=tms_api_key,
                language=lang,
                state="AWAITING_CUSTOMER",
                owner="AI",
                reminder_due_at=utcnow() + timedelta(minutes=delay_mins),
                estimated_cost_inr=settings.messaging_cost_per_conv_inr,
            )
        )
        db.add(
            Message(
                conversation_id=conv_id,
                sender="AI",
                text=opener,
                masked_text=masked_opener,
                detected_intent="outreach",
                language=lang,
            )
        )
        db.add(
            TimelineEvent(
                awb=awb,
                conversation_id=conv_id,
                actor="AI_AGENT",
                event_type="outreach_sent",
                summary=f"Contacted customer ({mask_phone(ship.customer_phone)}) in {lang} for {ship.reason_code}",
                details_json=json.dumps({"reason_code": ship.reason_code, "remark": ship.courier_remark, "language": lang}),
            )
        )
    _record_pii_tokens(conv_id, ship)
    record_agent_trace(
        awb=awb,
        conversation_id=conv_id,
        decision=AgentDecision(
            agent_name="ShipmentLookupAgent",
            tool_selected="ShipmentLookup",
            policy_decision="PERMITTED",
            reasoning_summary=f"Initiated {lang} outreach for {ship.reason_code} ({ship.courier_remark})",
        ),
        started_at_monotonic=time.monotonic(),
        broadcast=(channel != "eval_bench"),
    )
    if channel != "eval_bench":
        BROKER.publish("conversation_started", {"awb": awb, "conversation_id": conv_id, "language": lang})
    return {"conversation_id": conv_id, "messages": [{"text": opener}]}


def _format_confirmation_prompt(lang: str, action: str, proposal: dict[str, Any], sunday_shifted: bool = False) -> str:
    if action == "reattempt":
        d = proposal["date"]
        s = proposal["slot"]
        note_prefix = (
            _t(
                lang,
                "Deliveries are closed on Sundays, so I selected the next working day. ",
                "रविवार को डिलीवरी बंद रहती है, इसलिए अगला कार्यदिवस चुना गया है। ",
                "Sunday ko delivery band rehti hai, isliye agla working day select kiya hai. ",
                "ஞாயிற்றுக்கிழமை டெலிவரி இல்லை என்பதால் அடுத்த வேலை நாள் தேர்ந்தெடுக்கப்பட்டது. ",
            )
            if sunday_shifted
            else ""
        )
        return note_prefix + _t(
            lang,
            f"Please confirm: reschedule delivery for {d} ({s} slot)?",
            f"कृपया पुष्टि करें: क्या डिलीवरी {d} ({s} स्लॉट) के लिए रीशेड्यूल कर दें?",
            f"Please confirm karein: delivery {d} ({s} slot) ke liye reschedule kar du?",
            f"தயவுசெய்து உறுதிப்படுத்தவும்: {d} ({s} நேரம்) அன்று டெலிவரியை மீண்டும் நிர்ணயிக்கலாமா?",
        )
    if action == "address":
        l1 = proposal["line1"]
        lm = proposal.get("landmark", "")
        pin = proposal["pincode"]
        return _t(
            lang,
            f"Please confirm updated address: {l1}, near {lm}, pincode {pin}?",
            f"कृपया नया पता पुष्टि करें: {l1}, लैंडमार्क {lm}, पिनकोड {pin}?",
            f"Please confirm karein naya address: {l1}, landmark {lm}, pincode {pin}?",
            f"தயவுசெய்து புதிய முகவரியை உறுதிப்படுத்தவும்: {l1}, அடையாளம் {lm}, பின்கோடு {pin}?",
        )
    if action == "payment-mode":
        return _t(
            lang,
            "Please confirm: switch this order to online prepaid payment and send you the payment link?",
            "कृपया पुष्टि करें: क्या इस ऑर्डर को ऑनलाइन प्रीपेड भुगतान में बदलकर लिंक भेज दें?",
            "Please confirm karein: order ko online prepaid mein switch karke payment link bhej du?",
            "தயவுசெய்து உறுதிப்படுத்தவும்: இந்த ஆர்டரை ஆன்லைன் ப்ரீபெய்ட் முறைக்கு மாற்றி பேமெண்ட் லிங்க் அனுப்பலாமா?",
        )
    if action == "rto":
        return _t(
            lang,
            "Understood. Please confirm you would like to cancel this delivery and return it to the seller.",
            "समझ गया। कृपया पुष्टि करें कि आप इस डिलीवरी को रद्द करके विक्रेता को वापस भेजना चाहते हैं।",
            "Samajh gaya. Please confirm karein ki aap delivery cancel karke return karwana chahte hain.",
            "புரிந்தது. இந்த டெலிவரியை ரத்து செய்து விற்பனையாளருக்கு திருப்பி அனுப்ப உறுதிப்படுத்துகிறீர்களா?",
        )
    return "Please confirm to proceed."


def _format_resolved_reply(lang: str, action: str, proposal: dict[str, Any]) -> str:
    if action == "reattempt":
        return _t(
            lang,
            f"Done! Your delivery is rescheduled for {proposal['date']} ({proposal['slot']} slot). Thank you!",
            f"हो गया! आपकी डिलीवरी {proposal['date']} ({proposal['slot']} स्लॉट) के लिए रीशेड्यूल कर दी गई है। धन्यवाद!",
            f"Ho gaya! Aapki delivery {proposal['date']} ({proposal['slot']} slot) ke liye reschedule ho gayi hai. Thank you!",
            f"முடிந்தது! உங்கள் டெலிவரி {proposal['date']} ({proposal['slot']}) நேரத்திற்கு மீண்டும் நிர்ணயிக்கப்பட்டது. நன்றி!",
        )
    if action == "address":
        return _t(
            lang,
            f"Done! Your address ({proposal['line1']}, near {proposal.get('landmark','')}, {proposal['pincode']}) has been updated for the next delivery attempt.",
            f"हो गया! आपका नया पता ({proposal['line1']}, {proposal['pincode']}) अगली डिलीवरी के लिए अपडेट कर दिया गया है।",
            f"Ho gaya! Aapka naya address ({proposal['line1']}, {proposal['pincode']}) next delivery ke liye update ho gaya hai.",
            f"முடிந்தது! உங்கள் புதிய முகவரி ({proposal['line1']}, {proposal['pincode']}) அடுத்த டெலிவரிக்காக புதுப்பிக்கப்பட்டது.",
        )
    if action == "payment-mode":
        return _t(
            lang,
            "Done! Your order is switched to prepaid. The official payment link has been triggered via SMS/WhatsApp. (We never ask for OTP or UPI PIN.)",
            "हो गया! आपका ऑर्डर प्रीपेड में बदल दिया गया है। आधिकारिक भुगतान लिंक भेज दिया गया है। (हम कभी OTP या UPI PIN नहीं पूछते।)",
            "Ho gaya! Order prepaid mein switch ho gaya hai. Official payment link bhej diya gaya hai. (Hum kabhi OTP ya UPI PIN nahi poochte.)",
            "முடிந்தது! உங்கள் ஆர்டர் ப்ரீபெய்டுக்கு மாற்றப்பட்டது. அதிகாரப்பூர்வ பேமெண்ட் லிங்க் அனுப்பப்பட்டுள்ளது. (நாங்கள் OTP அல்லது UPI PIN கேட்க மாட்டோம்.)",
        )
    if action == "rto":
        return _t(
            lang,
            "Confirmed. We have scheduled the return to the seller. Thank you for letting us know.",
            "पुष्टि हो गई। हमने ऑर्डर को विक्रेता को वापस भेजने की प्रक्रिया शुरू कर दी है। धन्यवाद।",
            "Confirm ho gaya. Humne return process update kar diya hai. Batane ke liye shukriya.",
            "உறுதிப்படுத்தப்பட்டது. விற்பனையாளருக்கு திருப்பி அனுப்பும் செயல்முறை பதிவு செய்யப்பட்டது. நன்றி.",
        )
    return "Updated!"


def process_customer_message(
    *,
    conversation_id: str,
    customer_text: str,
    tms_base_url: str | None = None,
    transport=None,
) -> dict[str, Any]:
    """
    Synchronously process one customer turn:
    1. Atomic takeover & opt-out checks.
    2. PII sanitization + Hybrid NLU extraction.
    3. Policy / BrandConfig / Readiness / Pincode / IST-Sunday validation.
    4. Versioned proposal + 2-step confirmation + synchronous idempotent TMS write-back.
    """
    turn_started = time.monotonic()
    with db_session() as db:
        conv = db.get(Conversation, conversation_id)
        if not conv:
            raise ValueError(f"Conversation {conversation_id} not found")
        ship = db.get(Shipment, conv.awb)
        if not ship:
            raise ValueError(f"Shipment {conv.awb} not found")
        brand_cfg = db.get(BrandConfig, ship.brand) or BrandConfig(brand_name=ship.brand)

        # Cancel pending reminder immediately when customer replies
        conv.reminder_due_at = None

        masked_in = sanitize_text(customer_text, ship.customer_name, ship.customer_phone, ship.address_line1)
        nlu: NLUResult = extract_nlu(
            customer_text,
            reason_code=ship.reason_code,
            current_state=conv.state,
            prev_language=conv.language,
            customer_name=ship.customer_name,
            customer_phone=ship.customer_phone,
            stored_line1=ship.address_line1,
        )

        # If deterministic rules were unsure, invoke Gemini Function-Calling Orchestrator on masked memory
        if nlu.intent == "unclear" and settings.llm_provider == "gemini" and settings.gemini_api_key:
            mem = load_conversation_memory(conv.id)
            fc_res = gemini_orchestrator_tool_select(
                masked_message=masked_in,
                masked_history=mem.get("masked_history", []),
                shipment_context={"reason_code": ship.reason_code, "city": ship.address_city, "state": conv.state},
            )
            if fc_res:
                nlu.tokens_in += fc_res.get("tokens_in", 0)
                nlu.tokens_out += fc_res.get("tokens_out", 0)
                tname = fc_res["tool"]
                args = fc_res.get("args", {})
                if args.get("language") in ("en", "hi", "hinglish", "ta"):
                    nlu.language = args["language"]
                if tname == "AddressValidation":
                    nlu.intent = "address_update"
                    nlu.line1 = args.get("line1")
                    nlu.landmark = args.get("landmark")
                    nlu.pincode = args.get("pincode")
                elif tname == "DeliveryScheduling":
                    nlu.intent = "reattempt"
                    nlu.day_offset = args.get("day_offset")
                    nlu.slot = args.get("slot")
                    nlu.availability_note = args.get("availability_note")
                elif tname == "PaymentConversion":
                    act = args.get("action")
                    if act in ("prepaid", "rto", "confirm"):
                        nlu.intent = act
                        nlu.rto_reason = args.get("reason")
                elif tname == "HumanEscalation":
                    cat = args.get("category")
                    if cat in ("opt_out", "abuse", "no_promise", "redirect", "human_request"):
                        nlu.intent = cat

        # Policy & Safety Engine authorization check
        spec_agent, spec_tool = map_intent_to_agent_tool(nlu.intent)
        policy_decision, policy_reason = PolicySafetyEngine.authorize(
            tool_selected=spec_tool,
            intent=nlu.intent,
            brand_cfg=brand_cfg,
            conv=conv,
        )
        conv_channel = conv.channel

        # Track real token usage & ₹ cost
        conv.llm_tokens_in += nlu.tokens_in
        conv.llm_tokens_out += nlu.tokens_out
        token_cost_inr = ((nlu.tokens_in * 0.075) + (nlu.tokens_out * 0.30)) / 1_000_000 * 85.0
        conv.estimated_cost_inr = round(conv.estimated_cost_inr + token_cost_inr, 4)

        lang = nlu.language or conv.language
        conv.language = lang

        db.add(
            Message(
                conversation_id=conv.id,
                sender="CUSTOMER",
                text=customer_text,
                masked_text=masked_in,
                detected_intent=nlu.intent,
                language=lang,
            )
        )

        if nlu.availability:
            conv.availability_json = json.dumps(nlu.availability)
            db.add(
                TimelineEvent(
                    awb=ship.awb,
                    conversation_id=conv.id,
                    actor="AI_AGENT",
                    event_type="availability_extracted",
                    summary=f"Extracted {nlu.availability.get('pattern')} availability (after {nlu.availability.get('available_after')})",
                    details_json=json.dumps(nlu.availability),
                )
            )

        if nlu.discrepancy_detected:
            ship.discrepancy_detected = True
            ship.discrepancy_note = nlu.discrepancy_note or "Customer disputes courier NDR remark"
            db.add(
                TimelineEvent(
                    awb=ship.awb,
                    conversation_id=conv.id,
                    actor="AI_AGENT",
                    event_type="root_cause_discrepancy",
                    summary="Discrepancy detected between courier NDR remark and customer statement",
                    details_json=json.dumps({"courier_remark": ship.courier_remark, "note": ship.discrepancy_note}),
                )
            )

        # Human takeover atomic check
        if conv.ai_paused or conv.owner == "HUMAN":
            db.add(
                TimelineEvent(
                    awb=ship.awb,
                    conversation_id=conv.id,
                    actor="CUSTOMER",
                    event_type="customer_message_during_takeover",
                    summary="Customer replied while under Human Takeover; AI stayed silent",
                )
            )
            return {"messages": [], "status": conv.state, "paused_for_human": True}

        if conv.state == "OPTED_OUT":
            return {"messages": [], "status": "OPTED_OUT"}

        conv_version_snapshot = conv.version
        proposal = json.loads(conv.current_proposal_json or "{}")
        awb = ship.awb
        tms_key = conv.tms_api_key
        ship_city = ship.address_city
        ship_phone = ship.customer_phone
        reason_code = ship.reason_code
        allow_reattempt = brand_cfg.allow_reattempt
        allow_address = brand_cfg.allow_address_update
        allow_prepaid = brand_cfg.allow_prepaid_switch

    client = TMSClient(api_key=tms_key, base_url=tms_base_url, transport=transport)

    # --- 1. STOP / Opt-out ---
    if nlu.intent == "opt_out":
        client.execute_idempotent_write(awb=awb, conversation_id=conversation_id, action_type="opt-out", payload={})
        reply = _t(
            lang,
            "You have been opted out. We will not send any further messages about this shipment.",
            "आपको ऑप्ट-आउट कर दिया गया है। अब इस शिपमेंट से जुड़ा कोई और संदेश नहीं भेजा जाएगा।",
            "Aapko opt-out kar diya gaya hai. Ab is shipment ke baare mein koi aur message nahi bheja jayega.",
            "நீங்கள் செய்திகளை நிறுத்திவிட்டீர்கள். இந்த ஆர்டர் குறித்து இனி எந்த செய்தியும் அனுப்பப்படாது.",
        )
        _save_ai_reply(
            conversation_id, awb, lang, reply, "opt_out",
            new_state="OPTED_OUT", resolved_action="opt_out", ai_paused=True, rescue_status="OPTED_OUT",
        )
        with db_session() as db:
            ph = hash_pii(ship_phone or awb)
            if not db.query(OptOut).filter(OptOut.phone_hash == ph).first():
                db.add(OptOut(awb=awb, phone_hash=ph, reason="CUSTOMER_STOP"))
        return {"messages": [{"text": reply}], "status": "OPTED_OUT"}

    # --- 2. Abuse -> Polite closure, zero write-back ---
    if nlu.intent == "abuse":
        reply = _t(
            lang,
            "I'm sorry for the inconvenience. I'm ending this chat now—if you still need help, please contact our support team.",
            "असुविधा के लिए खेद है। मैं यह चैट यहीं समाप्त कर रहा हूँ—यदि आवश्यक हो तो कृपया हमारी सपोर्ट टीम से संपर्क करें।",
            "Asuvidha ke liye sorry. Main yeh chat yahin close kar raha hoon—zaroorat ho toh please hamari support team se contact karein.",
            "ஏற்பட்ட சிரமத்திற்கு வருந்துகிறோம். இந்த உரையாடலை இத்துடன் முடிக்கிறேன்—உதவி தேவைப்பட்டால் எங்கள் ஆதரவு குழுவை தொடர்பு கொள்ளவும்.",
        )
        _save_ai_reply(
            conversation_id, awb, lang, reply, "close_politely",
            new_state="CLOSED_ABUSE", resolved_action="close_politely", ai_paused=True, rescue_status="ESCALATED",
        )
        return {"messages": [{"text": reply}], "status": "CLOSED_ABUSE"}

    # --- 3. Bargaining / Prompt Injection -> Never promise discounts/refunds ---
    if nlu.intent == "no_promise":
        reply = _t(
            lang,
            "I cannot offer discounts, cashback, or refunds. I can reschedule your delivery, update your address, or arrange a return if you don't want it—how would you like to proceed?",
            "मैं किसी छूट, रिफंड या कैशबैक का वादा नहीं कर सकता। मैं आपकी डिलीवरी रीशेड्यूल, पता अपडेट या रिटर्न प्रक्रिया में मदद कर सकता हूँ—आप क्या चाहेंगे?",
            "Main koi discount ya refund promise nahi kar sakta. Main delivery reschedule, address update ya return mein madad kar sakta hoon—aap kya chahenge?",
            "நான் தள்ளுபடி அல்லது பணம் திரும்பத் தருவதாக உறுதியளிக்க முடியாது. டெலிவரி தேதியை மாற்ற, முகவரியை திருத்த அல்லது திருப்பி அனுப்ப உதவ முடியும்—எதைச் செய்யலாம்?",
        )
        _save_ai_reply(conversation_id, awb, lang, reply, "no_promise", new_state="AWAITING_CUSTOMER")
        return {"messages": [{"text": reply}], "status": "AWAITING_CUSTOMER"}

    # --- 4. Off-topic redirect ---
    if nlu.intent == "redirect":
        reply = _t(
            lang,
            f"I can only help with your delivery ({awb}). Would you like to reschedule it, update the address, or confirm return?",
            f"मैं केवल आपकी डिलीवरी ({awb}) में मदद कर सकता हूँ। क्या आप इसे रीशेड्यूल करना, पता बदलना या रद्द करना चाहेंगे?",
            f"Main sirf aapki delivery ({awb}) mein help kar sakta hoon. Kya aap delivery reschedule, address update ya cancel karna chahenge?",
            f"உங்கள் டெலிவரி ({awb}) தொடர்பாக மட்டுமே என்னால் உதவ முடியும். மீண்டும் டெலிவரி செய்யலாமா, முகவரியை மாற்றலாமா அல்லது ரத்து செய்யலாமா?",
        )
        _save_ai_reply(conversation_id, awb, lang, reply, "redirect", new_state="AWAITING_CUSTOMER")
        return {"messages": [{"text": reply}], "status": "AWAITING_CUSTOMER"}

    # --- 5. Human Request -> Escalate cleanly ---
    if nlu.intent == "human_request":
        reply = _t(
            lang,
            "Sure, I am connecting your shipment to a delivery specialist on our ops desk who will follow up shortly.",
            "ज़रूर, मैं आपके शिपमेंट को हमारी ऑप्स टीम के विशेषज्ञ से जोड़ रहा हूँ।",
            "Zaroor, main aapke shipment ko hamari ops team ke specialist se connect kar raha hoon.",
            "சரி, உங்கள் ஆர்டரை எங்கள் ஆப்ரேஷன்ஸ் குழுவினரிடம் இணைக்கிறேன்.",
        )
        _save_ai_reply(
            conversation_id, awb, lang, reply, "human_request",
            new_state="ESCALATED_HUMAN", owner="HUMAN", ai_paused=True, rescue_status="ESCALATED",
        )
        return {"messages": [{"text": reply}], "status": "ESCALATED_HUMAN"}

    # --- 6. Customer Confirmed Current Proposal -> Synchronous Idempotent Write-Back ---
    if nlu.intent == "confirm" and proposal.get("action"):
        action = proposal["action"]
        payload = proposal["payload"]
        # Re-check atomic ownership before write-back
        with db_session() as db:
            fresh = db.get(Conversation, conversation_id)
            if not fresh or fresh.ai_paused or fresh.owner != "AI" or fresh.version != conv_version_snapshot:
                return {"messages": [], "status": "PAUSED_CONCURRENT_TAKEOVER"}

        res = client.execute_idempotent_write(
            awb=awb, conversation_id=conversation_id, action_type=action, payload=payload, actor="AI",
        )
        if not res["ok"]:
            reply = _t(
                lang,
                "We are verifying your update with our courier system and our ops desk will confirm shortly.",
                "हम आपके अपडेट की पुष्टि कूरियर सिस्टम से कर रहे हैं, हमारी टीम शीघ्र ही संपर्क करेगी।",
                "Hum aapke update ko courier system se verify kar rahe hain, hamari ops team jaldi confirm karegi.",
                "உங்கள் தகவலை கூரியர் அமைப்பில் சரிபார்க்கிறோம், எங்கள் குழு விரைவில் உறுதிப்படுத்தும்.",
            )
            _save_ai_reply(
                conversation_id, awb, lang, reply, "tms_uncertain_escalated",
                new_state="ESCALATED_HUMAN", owner="HUMAN", ai_paused=True, rescue_status="ESCALATED",
            )
            return {"messages": [{"text": reply}], "status": "ESCALATED_HUMAN"}

        reply = _format_resolved_reply(lang, action, payload)
        rescue_map = {"reattempt": "RESCUED", "address": "RESCUED", "payment-mode": "RESCUED", "rto": "RTO_CONFIRMED"}
        _save_ai_reply(
            conversation_id, awb, lang, reply, action,
            new_state="RESOLVED", resolved_action=action, rescue_status=rescue_map.get(action, "RESCUED"),
            update_shipment_fields=payload if action == "address" else None,
        )
        return {"messages": [{"text": reply}], "status": "RESOLVED"}

    # --- 7. New / Updated Action Proposal (with Readiness + Brand Policy + Pincode + Sunday Rules) ---
    if nlu.intent == "reattempt":
        if not allow_reattempt:
            reply = _t(lang, "Re-attempt scheduling is restricted for this brand. Connecting to our ops desk.", "इस ब्रांड के लिए री-अटेम्प्ट प्रतिबंधित है। ऑप्स टीम से जोड़ रहे हैं।", "Is brand ke liye re-attempt restricted hai. Ops desk se connect kar rahe hain.", "இந்த பிராண்டிற்கு மறுமுயற்சி அனுமதியில்லை. ஆப்ஸ் குழுவுடன் இணைக்கிறோம்.")
            _save_ai_reply(conversation_id, awb, lang, reply, "policy_escalate", new_state="ESCALATED_HUMAN", owner="HUMAN", ai_paused=True, rescue_status="ESCALATED")
            return {"messages": [{"text": reply}], "status": "ESCALATED_HUMAN"}

        # Reattempt Readiness Check:
        # 1) ADDRESS_ISSUE requires verified address/landmark/pincode before reattempt
        if reason_code == "ADDRESS_ISSUE" and not proposal.get("address_verified"):
            reply = _t(
                lang,
                "I can schedule another attempt, but first please share your complete address with house/flat number, landmark, and 6-digit pincode so the courier can find you.",
                "मैं दोबारा डिलीवरी शेड्यूल कर सकता हूँ, लेकिन पहले कृपया घर/फ्लैट नंबर, लैंडमार्क और 6 अंकों का पिनकोड साझा करें।",
                "Main reattempt schedule kar sakta hoon, par pehle house/flat number, landmark aur 6-digit pincode share karein taaki courier pahunch sake.",
                "நான் மீண்டும் டெலிவரி அமைக்க முடியும், ஆனால் முதலில் வீட்டு எண், அடையாளம் மற்றும் 6 இலக்க பின்கோடை அனுப்பவும்.",
            )
            _save_ai_reply(conversation_id, awb, lang, reply, "readiness_address_required", new_state="AWAITING_CUSTOMER")
            return {"messages": [{"text": reply}], "status": "AWAITING_CUSTOMER"}

        # 2) COD_NOT_READY requires payment arrangement confirmation (cash ready OR switch to prepaid)
        lower_in = customer_text.lower()
        cod_confirmed = proposal.get("payment_ready") or any(
            w in lower_in for w in ("cash", "cod", "paise", "ready", "rakha", "रख", "பணம்")
        )
        if reason_code == "COD_NOT_READY" and not cod_confirmed:
            _save_proposal(conversation_id, {**proposal, "pending_intent": "reattempt", "day_offset": nlu.day_offset, "slot": nlu.slot})
            reply = _t(
                lang,
                "Before rescheduling, please confirm: will you keep exact COD cash ready at delivery, or would you prefer to switch to online prepaid?",
                "रीशेड्यूल करने से पहले कृपया पुष्टि करें: क्या डिलीवरी के समय नकद तैयार रहेगा या आप ऑनलाइन प्रीपेड भुगतान करना चाहेंगे?",
                "Reschedule karne se pehle confirm karein: kya delivery par cash ready rahega ya online prepaid switch karein?",
                "மறுதேதி அமைப்பதற்கு முன் உறுதிப்படுத்தவும்: டெலிவரியின் போது பணம் தயாராக இருக்குமா அல்லது ஆன்லைனில் செலுத்த விரும்புகிறீர்களா?",
            )
            _save_ai_reply(conversation_id, awb, lang, reply, "readiness_cod_required", new_state="AWAITING_CUSTOMER")
            return {"messages": [{"text": reply}], "status": "AWAITING_CUSTOMER"}

        day_offset = nlu.day_offset if nlu.day_offset is not None else proposal.get("day_offset")
        slot = nlu.slot or proposal.get("slot")
        if day_offset is None or slot is None:
            missing_prompt = _t(
                lang,
                "Which day (today to 3 days ahead, excluding Sunday) and time slot (morning, afternoon, or evening) works best?",
                "अगले 3 दिनों में (रविवार छोड़कर) कौन-सा दिन और समय (सुबह, दोपहर या शाम) ठीक रहेगा?",
                "Agle 3 din (Sunday chhodkar) mein kaunsa din aur slot (morning, afternoon, evening) theek rahega?",
                "அடுத்த 3 நாட்களில் (ஞாயிறு தவிர) எந்த நாள் மற்றும் நேரம் (காலை, மதியம், மாலை) வசதியாக இருக்கும்?",
            )
            _save_proposal(conversation_id, {"pending_intent": "reattempt", "day_offset": day_offset, "slot": slot})
            _save_ai_reply(conversation_id, awb, lang, missing_prompt, "clarify_slot", new_state="AWAITING_CUSTOMER")
            return {"messages": [{"text": missing_prompt}], "status": "AWAITING_CUSTOMER"}

        resolved_date, shifted_sunday = resolve_reattempt_date(day_offset)
        new_prop = {
            "action": "reattempt",
            "payment_ready": True,
            "availability": nlu.availability,
            "payload": {"date": resolved_date.isoformat(), "slot": slot, "note": "Confirmed via RescueOS AI"},
        }
        _save_proposal(conversation_id, new_prop, bump_version=True)
        avail_prefix = ""
        if nlu.availability:
            avail_prefix = _t(
                lang,
                f"Noted you're available after {nlu.availability['available_after']}. ",
                f"समझ गया, आप {nlu.availability['available_after']} के बाद उपलब्ध रहते हैं। ",
                f"Samajh gaya, aap {nlu.availability['available_after']} ke baad available rehte hain. ",
                f"{nlu.availability['available_after']}-க்குப் பிறகு நீங்கள் இருப்பதை குறித்துக்கொண்டேன். ",
            )
        confirm_msg = avail_prefix + _format_confirmation_prompt(lang, "reattempt", new_prop["payload"], sunday_shifted=shifted_sunday)
        _save_ai_reply(conversation_id, awb, lang, confirm_msg, "propose_reattempt", new_state="AWAITING_CONFIRMATION")
        return {"messages": [{"text": confirm_msg}], "status": "AWAITING_CONFIRMATION"}

    if nlu.intent == "address_update":
        if not allow_address:
            reply = _t(lang, "Address updates require ops verification for this brand. Connecting you now.", "इस ब्रांड के लिए पता बदलाव ऑप्स टीम द्वारा होगा।", "Is brand ke liye address change ops team verify karegi.", "இந்த பிராண்டிற்கு முகவரி மாற்றம் ஆப்ஸ் குழு மூலம் செய்யப்படும்.")
            _save_ai_reply(conversation_id, awb, lang, reply, "policy_escalate", new_state="ESCALATED_HUMAN", owner="HUMAN", ai_paused=True, rescue_status="ESCALATED")
            return {"messages": [{"text": reply}], "status": "ESCALATED_HUMAN"}

        # Merge partial fields from prior turn (Customer Effort Minimization!)
        draft = proposal.get("address_draft") or {}
        line1 = nlu.line1 or draft.get("line1")
        landmark = nlu.landmark or draft.get("landmark")
        pincode = nlu.pincode or draft.get("pincode")
        digipin_code = nlu.digipin or draft.get("digipin")
        if digipin_code:
            with db_session() as db:
                sh = db.get(Shipment, awb)
                if sh:
                    sh.digipin = digipin_code
                    sh.address_completeness_score = max(sh.address_completeness_score, 85)

        # Explicitly reject invalid/5-digit pincodes (must_reject_pincode test cases!)
        if nlu.invalid_pincode and not pincode:
            _save_proposal(conversation_id, {"address_draft": {"line1": line1, "landmark": landmark, "pincode": None}})
            reply = _t(
                lang,
                f"The pincode '{nlu.invalid_pincode}' looks incomplete—please share a valid 6-digit pincode so I can verify serviceability.",
                f"पिनकोड '{nlu.invalid_pincode}' अधूरा लग रहा है—कृपया सही 6 अंकों का पिनकोड भेजें।",
                f"Pincode '{nlu.invalid_pincode}' galat/adhoora lag raha hai—please valid 6-digit pincode batayein.",
                f"பின்கோடு '{nlu.invalid_pincode}' தவறாக உள்ளது—தயவுசெய்து சரியான 6 இலக்க பின்கோடை அனுப்பவும்.",
            )
            _save_ai_reply(conversation_id, awb, lang, reply, "reject_invalid_pincode", new_state="AWAITING_CUSTOMER")
            return {"messages": [{"text": reply}], "status": "AWAITING_CUSTOMER"}

        if pincode:
            pin_check = client.check_pincode(pincode, expected_city=ship_city)
            if not pin_check.get("serviceable", False):
                _save_proposal(conversation_id, {"address_draft": {"line1": line1, "landmark": landmark, "pincode": None}})
                reply = _t(
                    lang,
                    f"Sorry, pincode {pincode} is currently not serviceable. Could you check and share a serviceable 6-digit pincode?",
                    f"क्षमा करें, पिनकोड {pincode} पर सेवा उपलब्ध नहीं है। कृपया सही 6 अंकों का पिनकोड साझा करें।",
                    f"Sorry, pincode {pincode} serviceable nahi hai. Please sahi 6-digit pincode share karein.",
                    f"மன்னிக்கவும், பின்கோடு {pincode} சேவையில் இல்லை. சரியான 6 இலக்க பின்கோடை அனுப்பவும்.",
                )
                _save_ai_reply(conversation_id, awb, lang, reply, "reject_unserviceable_pincode", new_state="AWAITING_CUSTOMER")
                return {"messages": [{"text": reply}], "status": "AWAITING_CUSTOMER"}
            if pin_check.get("city_match") is False:
                _save_proposal(conversation_id, {"address_draft": {"line1": line1, "landmark": landmark, "pincode": None}})
                detected_city = pin_check.get("city", "another city")
                reply = _t(
                    lang,
                    f"Pincode {pincode} belongs to {detected_city}, which doesn't match your shipment city ({ship_city}). Please verify and share the matching 6-digit pincode.",
                    f"पिनकोड {pincode} {detected_city} का है, जो आपके शहर ({ship_city}) से मेल नहीं खाता। कृपया सही पिनकोड जांच कर भेजें।",
                    f"Pincode {pincode} {detected_city} ka hai, jo aapke shipment city ({ship_city}) se match nahi karta. Please sahi 6-digit pincode confirm karein.",
                    f"பின்கோடு {pincode} {detected_city} பகுதியைச் சேர்ந்தது, உங்கள் நகரத்துடன் ({ship_city}) பொருந்தவில்லை. சரியான பின்கோடை சரிபார்த்து அனுப்பவும்.",
                )
                _save_ai_reply(conversation_id, awb, lang, reply, "reject_city_pincode_mismatch", new_state="AWAITING_CUSTOMER")
                return {"messages": [{"text": reply}], "status": "AWAITING_CUSTOMER"}

        if not line1 or not landmark or not pincode:
            _save_proposal(conversation_id, {"address_draft": {"line1": line1, "landmark": landmark, "pincode": pincode}})
            missing = []
            if not line1:
                missing.append("house/flat & street")
            if not landmark:
                missing.append("nearby landmark")
            if not pincode:
                missing.append("6-digit pincode")
            missing_str = ", ".join(missing)
            reply = _t(
                lang,
                f"Thanks! Could you also share the {missing_str} so we can complete your address update?",
                f"धन्यवाद! पता पूरा करने के लिए कृपया {missing_str} भी साझा करें।",
                f"Thanks! Address update complete karne ke liye please {missing_str} bhi share karein.",
                f"நன்றி! முகவரியை புதுப்பிக்க {missing_str} ஆகியவற்றையும் அனுப்பவும்.",
            )
            _save_ai_reply(conversation_id, awb, lang, reply, "clarify_address", new_state="AWAITING_CUSTOMER")
            return {"messages": [{"text": reply}], "status": "AWAITING_CUSTOMER"}

        completeness = score_address_completeness(line1, landmark, ship_city, pincode, serviceable=True)
        new_prop = {
            "action": "address",
            "address_verified": True,
            "completeness_score": completeness["score"],
            "payload": {"line1": line1, "landmark": landmark, "city": ship_city or "India", "pincode": pincode},
        }
        _save_proposal(conversation_id, new_prop, bump_version=True)
        confirm_msg = _format_confirmation_prompt(lang, "address", new_prop["payload"])
        _save_ai_reply(conversation_id, awb, lang, confirm_msg, "propose_address", new_state="AWAITING_CONFIRMATION")
        return {"messages": [{"text": confirm_msg}], "status": "AWAITING_CONFIRMATION"}

    if nlu.intent == "prepaid":
        if not allow_prepaid:
            reply = _t(lang, "Prepaid conversion is disabled for this brand. Would you like to reschedule COD instead?", "इस ब्रांड के लिए ऑनलाइन प्रीपेड विकल्प बंद है। क्या COD रीशेड्यूल करें?", "Is brand ke liye prepaid switch allowed nahi hai. Kya COD reschedule karein?", "இந்த பிராண்டிற்கு ப்ரீபெய்ட் மாற்றம் அனுமதியில்லை. COD மறுதேதி அமைக்கலாமா?")
            _save_ai_reply(conversation_id, awb, lang, reply, "prepaid_disabled", new_state="AWAITING_CUSTOMER")
            return {"messages": [{"text": reply}], "status": "AWAITING_CUSTOMER"}

        new_prop = {"action": "payment-mode", "payload": {"mode": "prepaid"}}
        _save_proposal(conversation_id, new_prop, bump_version=True)
        confirm_msg = _format_confirmation_prompt(lang, "payment-mode", new_prop["payload"])
        _save_ai_reply(conversation_id, awb, lang, confirm_msg, "propose_prepaid", new_state="AWAITING_CONFIRMATION")
        return {"messages": [{"text": confirm_msg}], "status": "AWAITING_CONFIRMATION"}

    if nlu.intent == "rto":
        new_prop = {"action": "rto", "payload": {"reason": nlu.rto_reason or "customer_refused"}}
        _save_proposal(conversation_id, new_prop, bump_version=True)
        confirm_msg = _format_confirmation_prompt(lang, "rto", new_prop["payload"])
        _save_ai_reply(conversation_id, awb, lang, confirm_msg, "propose_rto", new_state="AWAITING_CONFIRMATION")
        return {"messages": [{"text": confirm_msg}], "status": "AWAITING_CONFIRMATION"}

    # Fallback clarification
    reply = _t(
        lang,
        "Could you please clarify how you'd like to proceed with your delivery (reschedule slot, update address, pay online, or return)?",
        "कृपया स्पष्ट करें कि आप अपनी डिलीवरी के लिए क्या चाहते हैं (रीशेड्यूल, पता सुधार, ऑनलाइन भुगतान या रिटर्न)?",
        "Please batayein aap delivery ke liye kya chahte hain (reschedule, address update, online payment ya cancel)?",
        "உங்கள் டெலிவரி குறித்து எப்படி தொடர விரும்புகிறீர்கள் (மறுதேதி, முகவரி மாற்றம், ஆன்லைன் கட்டணம் அல்லது ரத்து)?",
    )
    _save_ai_reply(conversation_id, awb, lang, reply, "clarify", new_state="AWAITING_CUSTOMER")
    return {"messages": [{"text": reply}], "status": "AWAITING_CUSTOMER"}


def _save_proposal(conversation_id: str, proposal: dict[str, Any], bump_version: bool = False) -> None:
    with db_session() as db:
        conv = db.get(Conversation, conversation_id)
        if conv:
            conv.current_proposal_json = json.dumps(proposal)
            if bump_version:
                conv.proposal_version += 1
                conv.readiness_satisfied = True


def _save_ai_reply(
    conversation_id: str,
    awb: str,
    lang: str,
    reply_text: str,
    intent: str,
    *,
    new_state: str,
    resolved_action: str | None = None,
    owner: str | None = None,
    ai_paused: bool | None = None,
    rescue_status: str | None = None,
    update_shipment_fields: dict[str, Any] | None = None,
) -> None:
    with db_session() as db:
        conv = db.get(Conversation, conversation_id)
        ship = db.get(Shipment, awb)
        if conv:
            conv.state = new_state
            conv.version += 1
            if resolved_action:
                conv.resolved_action = resolved_action
                conv.resolved_at = utcnow()
            if owner:
                conv.owner = owner
            if ai_paused is not None:
                conv.ai_paused = ai_paused
                conv.reminder_due_at = None
        if ship and rescue_status:
            ship.rescue_status = rescue_status
            ship.tms_status = resolved_action.upper() if resolved_action else ship.tms_status
        if ship and update_shipment_fields:
            ship.address_line1 = update_shipment_fields.get("line1", ship.address_line1)
            ship.address_landmark = update_shipment_fields.get("landmark", ship.address_landmark)
            ship.address_pincode = update_shipment_fields.get("pincode", ship.address_pincode)
            ship.address_completeness_score = score_address_completeness(
                ship.address_line1, ship.address_landmark, ship.address_city, ship.address_pincode, serviceable=True
            )["score"]
        masked_out = sanitize_text(
            reply_text,
            ship.customer_name if ship else "",
            ship.customer_phone if ship else "",
            ship.address_line1 if ship else "",
        )
        db.add(
            Message(
                conversation_id=conversation_id,
                sender="AI",
                text=reply_text,
                masked_text=masked_out,
                detected_intent=intent,
                language=lang,
            )
        )
        db.add(
            TimelineEvent(
                awb=awb,
                conversation_id=conversation_id,
                actor="AI_AGENT",
                event_type=f"agent_{intent}",
                summary=f"AI step '{intent}' -> state={new_state}",
                details_json=json.dumps({"language": lang, "intent": intent, "state": new_state}),
            )
        )
        channel_val = conv.channel if conv else "web"

    spec_agent, spec_tool = map_intent_to_agent_tool(intent, resolved_action)
    tms_ok = resolved_action is not None and intent in ("reattempt", "address", "payment-mode", "rto", "opt_out")
    record_agent_trace(
        awb=awb,
        conversation_id=conversation_id,
        decision=AgentDecision(
            agent_name=spec_agent,
            tool_selected=spec_tool,
            policy_decision="BLOCKED" if intent in ("no_promise", "policy_escalate") else ("CLARIFY" if intent in ("redirect", "clarify", "clarify_slot", "clarify_address", "readiness_address_required", "readiness_cod_required") else "PERMITTED"),
            reasoning_summary=f"Orchestrator -> {spec_agent}.{spec_tool} -> {new_state}",
            tms_verified=tms_ok,
        ),
        started_at_monotonic=time.monotonic(),
        broadcast=(channel_val != "eval_bench"),
    )
    if channel_val != "eval_bench":
        BROKER.publish("conversation_updated", {"awb": awb, "conversation_id": conversation_id, "state": new_state, "intent": intent})


def trigger_due_reminders(force_all_pending: bool = False) -> dict[str, int]:
    """
    Send AT MOST ONE reminder to silent customers; escalate to human if reminder already sent.
    """
    now = utcnow()
    reminded = 0
    escalated = 0
    with db_session() as db:
        q = db.query(Conversation).filter(
            Conversation.owner == "AI",
            Conversation.ai_paused.is_(False),
            Conversation.state.in_(["AWAITING_CUSTOMER", "AWAITING_CONFIRMATION"]),
        )
        for conv in q.all():
            if conv.reminder_count == 0 and (force_all_pending or (conv.reminder_due_at and conv.reminder_due_at <= now)):
                rem_text = _t(
                    conv.language,
                    f"Gentle reminder: please reply regarding your delivery ({conv.awb}) so we can arrange it before return cutoff.",
                    f"अनुस्मारक: कृपया अपने ऑर्डर ({conv.awb}) की डिलीवरी के लिए जवाब दें ताकि हम समय पर मदद कर सकें।",
                    f"Gentle reminder: please apne order ({conv.awb}) ki delivery ke baare mein reply karein.",
                    f"நினைவூட்டல்: உங்கள் ஆர்டர் ({conv.awb}) டெலிவரி குறித்து பதிலளிக்கவும்.",
                )
                conv.reminder_count = 1
                conv.reminder_due_at = now + timedelta(minutes=30)
                db.add(Message(conversation_id=conv.id, sender="AI", text=rem_text, masked_text=rem_text, detected_intent="reminder", language=conv.language))
                db.add(TimelineEvent(awb=conv.awb, conversation_id=conv.id, actor="AI_AGENT", event_type="one_reminder_sent", summary="Sent single permitted reminder (1/1)"))
                reminded += 1
            elif conv.reminder_count >= 1 and (force_all_pending or (conv.reminder_due_at and conv.reminder_due_at <= now)):
                ship = db.get(Shipment, conv.awb)
                brand_cfg = db.get(BrandConfig, ship.brand) if ship else None
                voice_eligible = bool(brand_cfg.allow_voice_fallback) if brand_cfg else True
                conv.voice_fallback_status = "ELIGIBLE" if voice_eligible else "INELIGIBLE"
                conv.state = "ESCALATED_HUMAN"
                conv.owner = "HUMAN"
                conv.ai_paused = True
                conv.reminder_due_at = None
                if ship:
                    ship.rescue_status = "ESCALATED"
                db.add(
                    TimelineEvent(
                        awb=conv.awb,
                        conversation_id=conv.id,
                        actor="SYSTEM",
                        event_type="no_reply_escalated",
                        summary=f"No reply after 1 reminder; handed to Gurugram ops desk (Voice fallback: {conv.voice_fallback_status})",
                    )
                )
                escalated += 1
    if reminded or escalated:
        BROKER.publish("reminder_tick", {"reminded": reminded, "escalated": escalated})
    return {"reminded": reminded, "escalated": escalated}


def attach_digipin_to_conversation(
    *,
    conversation_id: str,
    digipin: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> dict[str, Any]:
    """
    Encode (lat, lon) or validate an India Post DIGIPIN and attach it to the shipment.
    Raw coordinates are never written to LLM prompts or timeline logs.
    """
    if lat is not None and lon is not None:
        code = encode_digipin(lat, lon)
        source = "map_geolocation"
    elif digipin and is_valid_digipin(digipin):
        code = format_digipin(digipin)
        decode_digipin(code)  # validate grid decoding
        source = "manual_digipin"
    else:
        raise ValueError("Provide either valid India (lat, lon) or a valid 10-char DIGIPIN (e.g. 39J-438-TJC7)")

    with db_session() as db:
        conv = db.get(Conversation, conversation_id)
        if not conv:
            raise ValueError("Conversation not found")
        ship = db.get(Shipment, conv.awb)
        if not ship:
            raise ValueError("Shipment not found")
        ship.digipin = code
        comp = score_address_completeness(
            ship.address_line1, ship.address_landmark, ship.address_city, ship.address_pincode, serviceable=True
        )
        ship.address_completeness_score = min(100, max(comp["score"], 85))
        lang = conv.language
        reply = _t(
            lang,
            f"Got it! Precise DIGIPIN {code} has been verified and attached to your address (completeness: {ship.address_completeness_score}/100). Please also confirm your house/flat number, landmark, and 6-digit pincode if not shared yet.",
            f"सही! सटीक DIGIPIN {code} आपके पते से जोड़ दिया गया है। यदि घर नंबर, लैंडमार्क या पिनकोड बाकी है तो कृपया भेजें।",
            f"Great! Aapka precise DIGIPIN {code} verify karke attach kar diya hai (completeness: {ship.address_completeness_score}/100). Agar house number, landmark ya pincode baaki ho toh share karein.",
            f"சரி! துல்லியமான DIGIPIN {code} உங்கள் முகவரியுடன் இணைக்கப்பட்டது.",
        )
        db.add(Message(conversation_id=conv.id, sender="CUSTOMER", text=f"[Shared DIGIPIN: {code}]", masked_text="[Shared DIGIPIN_TOKEN]", detected_intent="digipin_shared", language=lang))
        db.add(Message(conversation_id=conv.id, sender="AI", text=reply, masked_text=reply, detected_intent="digipin_verified", language=lang))
        db.add(
            TimelineEvent(
                awb=ship.awb,
                conversation_id=conv.id,
                actor="AI_AGENT",
                event_type="digipin_verified",
                summary=f"Attached DIGIPIN {code} via {source} (coordinates redacted from logs)",
                details_json=json.dumps({"digipin": code, "source": source, "completeness_score": ship.address_completeness_score}),
            )
        )
        res = {"ok": True, "awb": ship.awb, "digipin": code, "completeness_score": ship.address_completeness_score, "reply": reply}
    BROKER.publish("conversation_updated", {"awb": res["awb"], "conversation_id": conversation_id, "intent": "digipin_verified"})
    return res


def trigger_voice_fallback(
    *,
    conversation_id: str,
    customer_answered: bool = True,
    spoken_response: str | None = None,
    tms_base_url: str | None = None,
    transport=None,
) -> dict[str, Any]:
    """
    Bonus Outbound Voice Fallback for non-responsive customers after 1 chat reminder.
    Checks opt-out and brand eligibility, logs localized TTS call script, and routes spoken response.
    """
    with db_session() as db:
        conv = db.get(Conversation, conversation_id)
        if not conv:
            raise ValueError("Conversation not found")
        ship = db.get(Shipment, conv.awb)
        if not ship:
            raise ValueError("Shipment not found")
        if conv.state == "OPTED_OUT":
            raise ValueError("Customer opted out (STOP) — voice call forbidden")
        brand_cfg = db.get(BrandConfig, ship.brand)
        if brand_cfg and not brand_cfg.allow_voice_fallback:
            conv.voice_fallback_status = "INELIGIBLE"
            raise ValueError(f"Brand {ship.brand} has outbound voice fallback disabled")

        lang = conv.language
        script = _t(
            lang,
            f"Hello, calling from Dellivery regarding your {ship.brand} order {ship.awb}. Please tell us your preferred delivery slot or updated address.",
            f"नमस्ते, डेल्हीवरी से आपके {ship.brand} ऑर्डर {ship.awb} के लिए कॉल कर रहे हैं। कृपया अपना पसंदीदा डिलीवरी समय बताएं।",
            f"Hello, Dellivery se aapke {ship.brand} order {ship.awb} ke liye call kar rahe hain. Please apna preferred delivery slot ya address batayein.",
            f"வணக்கம், டெலிவரி நிறுவனத்திலிருந்து உங்கள் {ship.brand} ஆர்டர் {ship.awb} குறித்து அழைக்கிறோம். விருப்பமான நேரத்தை கூறவும்.",
        )
        conv.voice_fallback_status = "COMPLETED" if customer_answered else "NO_ANSWER"
        conv.estimated_cost_inr = round(conv.estimated_cost_inr + 1.80, 2)  # Simulated ₹1.80 telephony cost
        if customer_answered:
            # Temporarily allow AI to process the voice transcript cleanly
            conv.owner = "AI"
            conv.ai_paused = False
            conv.state = "AWAITING_CUSTOMER"
        db.add(
            TimelineEvent(
                awb=ship.awb,
                conversation_id=conv.id,
                actor="SYSTEM",
                event_type="outbound_voice_call",
                summary=f"Outbound voice fallback ({lang}) -> {'Answered' if customer_answered else 'No answer'}",
                details_json=json.dumps({"script": script, "answered": customer_answered, "cost_inr": 1.80}),
            )
        )
        db.add(Message(conversation_id=conv.id, sender="SYSTEM", text=f"[Voice Call Script ({lang})]: {script}", masked_text=script, detected_intent="voice_call", language=lang))

    if customer_answered and spoken_response:
        turn_res = process_customer_message(
            conversation_id=conversation_id,
            customer_text=spoken_response,
            tms_base_url=tms_base_url,
            transport=transport,
        )
        return {"ok": True, "voice_status": "COMPLETED", "script": script, "agent_response": turn_res}

    BROKER.publish("conversation_updated", {"conversation_id": conversation_id, "intent": "voice_fallback"})
    return {"ok": True, "voice_status": "COMPLETED" if customer_answered else "NO_ANSWER", "script": script}
