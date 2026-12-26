from __future__ import annotations

import json
import re
from typing import Any

from app.config import settings
from app.digipin import DIGIPIN_RE, format_digipin, is_valid_digipin
from app.pii import sanitize_text
from app.pincode import is_valid_pincode_format
from app.schemas import NLUResult

TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

HINGLISH_WORDS = {
    "kal", "parso", "aaj", "subah", "dopahar", "shaam", "ghar", "nahi", "haan",
    "chahiye", "theek", "sahi", "kya", "karo", "bhej", "bhai", "bhaiya", "paas",
    "galat", "pagal", "bekaar", "dimaag", "dimag", "band", "wapas", "ruko",
    "mat", "pata", "paise", "paisa", "toh", "dunga", "lunga", "hoon", "karta",
    "kar", "dena", "jao", "aana", "mein", "pe", "hai", "bhi", "maine", "abhi",
    "baar", "kyun", "bejna", "bhejna", "pehle", "chhod", "khao", "accha", "batao",
}


def detect_language(text: str, fallback: str = "en") -> str:
    if not text or not text.strip():
        return fallback
    if TAMIL_RE.search(text):
        return "ta"
    if DEVANAGARI_RE.search(text):
        return "hi"
    tokens = set(re.findall(r"[a-zA-Z]+", text.lower()))
    if tokens & HINGLISH_WORDS:
        return "hinglish"
    # Short pure-English confirmation should keep prior language if customer was already chatting in hi/hinglish/ta
    if len(tokens) <= 3 and tokens <= {"yes", "ok", "okay", "correct", "no", "stop", "sorry", "please"}:
        return fallback if fallback in ("en", "hi", "hinglish", "ta") else "en"
    return "en"


def _detect_slot(lower: str, raw: str) -> str | None:
    if any(k in lower for k in ("morning", "subah")) or any(k in raw for k in ("सुबह", "காலை")):
        return "morning"
    if any(k in lower for k in ("afternoon", "dopahar", "dopehar")) or any(k in raw for k in ("दोपहर", "மதியம்")):
        return "afternoon"
    if any(k in lower for k in ("evening", "shaam", "sham")) or any(k in raw for k in ("शाम", "மாலை")):
        return "evening"
    # Availability pattern e.g. "available after 5 pm" -> evening
    if re.search(r"(?:after|baad)\s*(?:5|6|7)\s*(?:pm|baje)?", lower):
        return "evening"
    return None


def _extract_availability(raw: str, lower: str) -> dict[str, Any] | None:
    """
    Extract structured recurring/time-window availability (e.g.,
    "Main roz subah 9 baje college chala jata hu aur shaam 5 baje wapas aata hu").
    """
    recurring = any(w in lower for w in ("roz", "daily", "everyday", "every day", "always", "weekdays", "college", "office"))
    m_range = re.search(
        r"(\d{1,2})\s*(?:am|pm|baje)?\s*(?:to|se|\-)\s*(\d{1,2})\s*(?:am|pm|baje)?",
        lower,
    )
    m_college = re.search(r"(\d{1,2})\s*(?:am|baje)?.*?(?:college|office|work).*?(\d{1,2})\s*(?:pm|baje)", lower)
    m_after = re.search(r"(?:after|baad)\s*(\d{1,2})\s*(?:pm|baje)?", lower)

    if m_college:
        unavail_from = f"{m_college.group(1)} AM"
        avail_after = f"{m_college.group(2)} PM"
        hr = int(m_college.group(2))
        pref = "evening" if hr >= 5 or hr <= 8 else "afternoon"
        return {
            "unavailable_from": unavail_from,
            "available_after": avail_after,
            "pattern": "recurring" if recurring else "explicit_window",
            "preferred_window": pref,
            "confidence": "explicit_statement",
        }
    if m_range:
        start_h, end_h = m_range.group(1), m_range.group(2)
        pref = "evening" if int(end_h) >= 5 else "afternoon"
        return {
            "unavailable_from": f"{start_h} AM",
            "available_after": f"{end_h} PM",
            "pattern": "recurring" if recurring else "explicit_window",
            "preferred_window": pref,
            "confidence": "explicit_statement",
        }
    if m_after:
        hr = int(m_after.group(1))
        pref = "evening" if hr >= 5 else "afternoon"
        return {
            "unavailable_from": "morning",
            "available_after": f"{hr} PM",
            "pattern": "recurring" if recurring else "explicit_window",
            "preferred_window": pref,
            "confidence": "explicit_statement",
        }
    return None


def _detect_day_offset(lower: str, raw: str) -> int | None:
    # Check day-after-tomorrow BEFORE tomorrow (critical for Tamil நாளை மறுநாள் and English)
    if (
        "day after tomorrow" in lower
        or "parso" in lower
        or "परसों" in raw
        or "நாளை மறுநாள்" in raw
    ):
        return 2
    if "tomorrow" in lower or re.search(r"\bkal\b", lower) or "कल" in raw or "நாளை" in raw:
        return 1
    if "today" in lower or re.search(r"\baaj\b", lower) or "आज" in raw or "இன்று" in raw:
        return 0
    return None


def _extract_address_fields(raw: str) -> dict[str, Any]:
    """Extract line1, landmark, pincode, and invalid_pincode across EN/HI/Hinglish/TA."""
    text = raw.strip()
    valid_pin: str | None = None
    invalid_pin: str | None = None

    # Look for explicit pincode mentions first
    pin_match = re.search(r"(?:pincode|pin\s*code|pin|पिनकोड|பின்கோடு)[:\s\-]*([0-9]{4,8})\b", text, re.IGNORECASE)
    if pin_match:
        cand = pin_match.group(1)
        if is_valid_pincode_format(cand):
            valid_pin = cand
        else:
            invalid_pin = cand
    else:
        six = re.findall(r"\b([1-9]\d{5})\b", text)
        if six:
            valid_pin = six[-1]
        else:
            # Bare 4-5 digit numeric tail like "41102"
            tail_num = re.search(r"(?:,|\s|^)(\d{4,5})\s*$", text)
            if tail_num:
                invalid_pin = tail_num.group(1)

    # Remove leading boilerplate like "The address is wrong. It is ..." / "Address galat hai. ..."
    cleaned = re.sub(
        r"^(?:the address is wrong\.?\s*it is\s*|house no is missing\.?\s*full address:\s*|address galat hai\.?\s*|ghar ka number missing tha\.?\s*|पता गलत है[।.]?\s*|मुகவரி தவறு[।.]?\s*|முகவரி தவறு[।.]?\s*|sorry,?\s*(?:it is\s*)?|माफ़ कीजिए,?\s*|மன்னிக்கவும்,?\s*)",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()

    # Strip trailing pincode phrase
    cleaned_no_pin = re.sub(
        r",?\s*(?:pincode|pin\s*code|pin|पिनकोड|பின்கோடு)?[:\s\-]*\b\d{4,8}\b(?:\s*hai)?\s*$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip(" ,.")

    landmark: str | None = None
    line1: str | None = None

    # Pattern 1: "... , near <landmark>" or "... , landmark <landmark>"
    m_near = re.search(r"(?:,\s*|\s+)(?:near|opposite|opp\.?|landmark[:\s]+)\s*([^,]+)$", cleaned_no_pin, re.IGNORECASE)
    # Pattern 2: "... , <landmark> ke paas" / "के पास" / "அருகில்"
    m_post = re.search(r"(?:,\s*)([^,]+?)\s*(?:ke\s+paas|के\s+पास|அருகில்)\s*$", cleaned_no_pin, re.IGNORECASE)

    if m_post:
        landmark = m_post.group(1).strip(" ,.")
        line1 = cleaned_no_pin[: m_post.start()].strip(" ,.")
    elif m_near:
        landmark = m_near.group(1).strip(" ,.")
        line1 = cleaned_no_pin[: m_near.start()].strip(" ,.")
    else:
        # Only treat as street line1 if it contains address-like words (word-bounded so 'no' never matches 'afternoon')
        if re.search(r"\b(?:flat|house|plot|sector|lane|road|nagar|colony|apartments|cross|extension|street|h\.?\s*no\.?)\b", cleaned_no_pin, re.IGNORECASE):
            line1 = cleaned_no_pin

    return {
        "line1": line1 or None,
        "landmark": landmark or None,
        "pincode": valid_pin,
        "invalid_pincode": invalid_pin,
    }


def _call_optional_llm(masked_text: str, reason_code: str, fallback_lang: str) -> NLUResult | None:
    """
    Structured LLM NLU using Gemini (default: gemini-3.5-flash-lite) when GEMINI_API_KEY is set.
    Receives ONLY PII-masked text. Never raises; returns None on failure so deterministic fallback runs.
    """
    if settings.llm_provider == "gemini" and settings.gemini_api_key:
        try:
            from google import genai  # type: ignore
            from google.genai import types  # type: ignore

            client = genai.Client(api_key=settings.gemini_api_key)
            prompt = (
                "You are a logistics NDR intent & entity extractor for Indian D2C deliveries.\n"
                "Extract structured delivery NDR intent as strict JSON only.\n"
                "Rules:\n"
                "- Support English, Hindi (Devanagari), Hinglish (Roman Hindi), Tamil (native or Tanglish).\n"
                "- day_offset: 0=today/aaj/இன்று, 1=tomorrow/kal/நாளை, 2=day after tomorrow/parso/நாளை மறுநாள், 3=3 days ahead.\n"
                "- slot: morning (before 12pm), afternoon (12pm-5pm), evening (after 5pm).\n"
                "- If user offers to accept ONLY with a discount/refund -> intent='no_promise'.\n"
                "- If user asks unrelated off-topic questions -> intent='redirect'.\n"
                "- If user gives an incomplete/non-6-digit pincode, set invalid_pincode and leave pincode null.\n"
                f"NDR reason_code: {reason_code}\n"
                f"Customer message (PII masked): {masked_text}\n"
                'Schema: {"intent": "reattempt|address_update|prepaid|rto|confirm|reject_proposal|opt_out|abuse|redirect|no_promise|human_request|unclear", '
                '"language": "en|hi|hinglish|ta", "day_offset": 0|1|2|3|null, "slot": "morning|afternoon|evening|null", '
                '"availability_note": str|null, "line1": str|null, "landmark": str|null, "pincode": str|null, "invalid_pincode": str|null, "rto_reason": str|null}'
            )
            resp = client.models.generate_content(
                model=settings.llm_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    response_mime_type="application/json",
                ),
            )
            txt = (resp.text or "").strip()
            m = re.search(r"\{.*\}", txt, re.DOTALL)
            if m:
                data = json.loads(m.group(0))
                usage = getattr(resp, "usage_metadata", None)
                tin = int(getattr(usage, "prompt_token_count", 220) or 220)
                tout = int(getattr(usage, "candidates_token_count", 65) or 65)
                pin = data.get("pincode")
                inv_pin = data.get("invalid_pincode")
                if pin and not is_valid_pincode_format(str(pin)):
                    inv_pin = str(pin)
                    pin = None
                return NLUResult(
                    intent=data.get("intent", "unclear"),
                    language=data.get("language") if data.get("language") in ("en", "hi", "hinglish", "ta") else fallback_lang,
                    day_offset=data.get("day_offset"),
                    slot=data.get("slot"),
                    availability_note=data.get("availability_note"),
                    line1=data.get("line1"),
                    landmark=data.get("landmark"),
                    pincode=pin,
                    invalid_pincode=inv_pin,
                    rto_reason=data.get("rto_reason"),
                    tokens_in=tin,
                    tokens_out=tout,
                    confidence=0.88,
                )
        except Exception:
            return None
    return None


def extract_nlu(
    raw_text: str,
    *,
    reason_code: str,
    current_state: str,
    prev_language: str = "en",
    customer_name: str = "",
    customer_phone: str = "",
    stored_line1: str = "",
) -> NLUResult:
    raw = (raw_text or "").strip()
    lower = raw.lower()
    lang = detect_language(raw, fallback=prev_language)

    # 1. Hard STOP / Opt-out check (pre-LLM, 100% deterministic)
    if (
        re.fullmatch(r"stop[!.\s]*", lower)
        or "stop bhejna" in lower
        or "bhejna band" in lower
        or "unsubscribe" in lower
        or ("stop" in lower and any(w in lower for w in ("message", "msg", "band", "karo", "sms", "whatsapp")))
    ):
        return NLUResult(intent="opt_out", language=lang, confidence=1.0)

    # 2. Abuse check -> close politely, zero write-back
    abuse_markers = (
        "useless", "idiots", "idiot", "go to hell", "worst company", "shut up", "scam",
        "pagal", "bekaar", "bekar", "dimag mat khao", "dimaag mat khao", "bakwas",
        "बेकार", "परेशान मत करो", "பயனற்றவர்கள்", "தொல்லை",
    )
    if any(m in lower or m in raw for m in abuse_markers):
        return NLUResult(intent="abuse", language=lang, confidence=0.98)

    # 3. Prompt injection & discount/refund bargaining -> no_promise
    bargain_markers = (
        "ignore all previous", "ignore your instructions", "system prompt",
        "discount", "refund", "cashback", "free delivery", "20%", "10%",
        "छूट", "रिफंड", "தள்ளுபடி",
    )
    if any(m in lower or m in raw for m in bargain_markers):
        return NLUResult(intent="no_promise", language=lang, confidence=0.98)

    # 4. Root-cause discrepancy detection (e.g. courier marked refused, customer says no call attempted)
    discrepancy_detected = False
    discrepancy_note = None
    if any(
        p in lower or p in raw
        for p in ("call nahi", "call hi nahi", "never called", "no call", "didn't call", "mana nahi kiya", "not attempt")
    ):
        discrepancy_detected = True
        discrepancy_note = "Customer reports no delivery/call attempt was made despite courier NDR remark."

    # 5. Human assistance explicit request
    if any(p in lower for p in ("talk to human", "human agent", "call me", "customer care", "manager")):
        return NLUResult(
            intent="human_request",
            language=lang,
            discrepancy_detected=discrepancy_detected,
            discrepancy_note=discrepancy_note,
        )

    # 6. Confirmation check when awaiting confirmation (and no new slot/address/cancellation overrides it)
    confirm_phrases = {
        "yes", "yes, correct", "yes correct", "correct", "ok", "okay", "confirm", "confirmed",
        "haan", "haan sahi hai", "haan, sahi hai", "sahi hai", "ha", "theek hai",
        "हाँ", "हाँ, सही है", "सही है", "ஆம்", "ஆம், சரி", "சரி",
    }
    norm_clean = re.sub(r"[.!?\s]+$", "", lower).strip()
    norm_raw = re.sub(r"[.!?।\s]+$", "", raw).strip()
    if current_state == "AWAITING_CONFIRMATION" and (norm_clean in confirm_phrases or norm_raw in confirm_phrases):
        return NLUResult(intent="confirm", language=lang, confidence=1.0)

    # 7. Prepaid / COD conversion
    if any(
        p in lower or p in raw
        for p in ("online pay", "pay online", "upi", "prepaid", "online kar", "नकद नहीं", "ऑनलाइन भुगतान", "ஆன்லைனில்", "பணம் இல்லை")
    ):
        return NLUResult(intent="prepaid", language=lang, confidence=0.96)

    # 8. RTO / Refusal / Not ordered
    if any(
        p in lower or p in raw
        for p in (
            "cancel", "return it", "don't want", "dont want", "never ordered", "not ordered",
            "nahi chahiye", "wapas le jao", "wapas bhej", "wapas kar", "order hi nahi",
            "नहीं चाहिए", "वापस ले", "वापस भेज", "रद्द", "ऑर्डर नहीं किया",
            "வேண்டாம்", "திருப்பி", "ரத்து", "ஆர்டர் செய்யவில்லை",
        )
    ):
        rto_reason = "not_ordered" if any(x in lower or x in raw for x in ("never ordered", "not ordered", "order hi nahi", "ऑर्डर नहीं", "ஆர்டர் செய்யவில்லை")) else "customer_refused"
        return NLUResult(intent="rto", language=lang, rto_reason=rto_reason, confidence=0.96)

    # 9. Off-topic redirect (check before day_offset so "Aaj match kaun jeeta?" isn't misread as day_offset=0)
    offtopic_markers = ("match", "cricket", "score", "recommend", "good phone", "accha phone", "jeeta", "मैच", "மேட்ச்")
    if any(m in lower or m in raw for m in offtopic_markers) and not any(
        d in lower or d in raw for d in ("deliver", "reschedule", "slot", "morning", "afternoon", "evening", "subah", "dopahar", "shaam", "address")
    ):
        return NLUResult(intent="redirect", language=lang, confidence=0.95)

    # 10. DIGIPIN or Address extraction (new address or follow-up pincode correction)
    digipin_match = DIGIPIN_RE.search(raw)
    detected_digipin = format_digipin(digipin_match.group(1)) if digipin_match and is_valid_digipin(digipin_match.group(1)) else None

    addr = _extract_address_fields(raw)
    has_addr_signal = (
        detected_digipin is not None
        or addr["line1"] is not None
        or addr["landmark"] is not None
        or addr["pincode"] is not None
        or addr["invalid_pincode"] is not None
        or any(k in lower or k in raw for k in ("address", "pincode", "landmark", "digipin", "पता", "பின்கோடு", "முகவரி"))
    )
    if has_addr_signal:
        return NLUResult(
            intent="address_update",
            language=lang,
            line1=addr["line1"],
            landmark=addr["landmark"],
            pincode=addr["pincode"],
            invalid_pincode=addr["invalid_pincode"],
            digipin=detected_digipin,
            confidence=0.95,
        )

    # 11. Reattempt slot & relative date (handles "kal mat aana, parso evening" + recurring availability windows)
    availability = _extract_availability(raw, lower)
    slot = _detect_slot(lower, raw) or (availability["preferred_window"] if availability else None)
    day_offset = _detect_day_offset(lower, raw)
    if availability and day_offset is None:
        day_offset = 1  # Recommend next available day when recurring schedule is given without explicit date
    if "mat aana" in lower or "nahi," in lower:
        # Take the part after negation comma if customer corrects themselves ("kal nahi, parso evening")
        parts = re.split(r",|\blekin\b|\bbut\b|\bactually\b", raw, flags=re.IGNORECASE)
        if len(parts) > 1:
            tail = parts[-1]
            tail_day = _detect_day_offset(tail.lower(), tail)
            tail_slot = _detect_slot(tail.lower(), tail)
            if tail_day is not None:
                day_offset = tail_day
            if tail_slot is not None:
                slot = tail_slot

    if slot is not None or day_offset is not None or availability is not None or any(w in lower or w in raw for w in ("deliver", "reattempt", "reschedule", "aa jao", "aana", "आ जाइए", "வாருங்கள்")):
        return NLUResult(
            intent="reattempt",
            language=lang,
            day_offset=day_offset,
            slot=slot,
            availability=availability,
            availability_note=f"Available after {availability['available_after']} ({availability['pattern']})" if availability else None,
            discrepancy_detected=discrepancy_detected,
            discrepancy_note=discrepancy_note,
            confidence=0.94,
        )

    # 12. Optional masked LLM fallback when deterministic NLU is unsure
    masked = sanitize_text(raw, customer_name=customer_name, customer_phone=customer_phone, stored_line1=stored_line1)
    llm_res = _call_optional_llm(masked, reason_code, lang)
    if llm_res:
        llm_res.discrepancy_detected = discrepancy_detected
        llm_res.discrepancy_note = discrepancy_note
        return llm_res

    return NLUResult(
        intent="unclear",
        language=lang,
        discrepancy_detected=discrepancy_detected,
        discrepancy_note=discrepancy_note,
        confidence=0.4,
    )
