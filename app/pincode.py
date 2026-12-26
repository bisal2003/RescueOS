from __future__ import annotations

import re

# Offline India Post prefix & pilot city registry for zero-latency validation + cold-start language routing
PINCODE_PREFIX_CITY: dict[str, dict[str, str]] = {
    "110": {"city": "Delhi", "state": "Delhi", "default_lang": "hi"},
    "226": {"city": "Lucknow", "state": "Uttar Pradesh", "default_lang": "hi"},
    "302": {"city": "Jaipur", "state": "Rajasthan", "default_lang": "hinglish"},
    "400": {"city": "Mumbai", "state": "Maharashtra", "default_lang": "hinglish"},
    "411": {"city": "Pune", "state": "Maharashtra", "default_lang": "hinglish"},
    "500": {"city": "Hyderabad", "state": "Telangana", "default_lang": "en"},
    "560": {"city": "Bengaluru", "state": "Karnataka", "default_lang": "en"},
    "600": {"city": "Chennai", "state": "Tamil Nadu", "default_lang": "ta"},
    "641": {"city": "Coimbatore", "state": "Tamil Nadu", "default_lang": "ta"},
    "800": {"city": "Patna", "state": "Bihar", "default_lang": "hi"},
}

CITY_ALIASES: dict[str, str] = {
    "bangalore": "bengaluru",
    "bengaluru": "bengaluru",
    "delhi": "delhi",
    "new delhi": "delhi",
    "mumbai": "mumbai",
    "pune": "pune",
    "hyderabad": "hyderabad",
    "chennai": "chennai",
    "coimbatore": "coimbatore",
    "lucknow": "lucknow",
    "patna": "patna",
    "jaipur": "jaipur",
}

UNSERVICEABLE_TEST_PINCODES = {"000000", "999999", "799999"}


def is_valid_pincode_format(pincode: str | None) -> bool:
    if not pincode:
        return False
    return bool(re.fullmatch(r"[1-9]\d{5}", pincode.strip()))


def infer_language_from_pincode(pincode: str | None, city: str | None = None) -> str:
    """Cold-start language inference when customer.preferred_language is null."""
    if pincode and len(pincode) >= 3:
        meta = PINCODE_PREFIX_CITY.get(pincode[:3])
        if meta:
            return meta["default_lang"]
    if city:
        c = CITY_ALIASES.get(city.strip().lower(), city.strip().lower())
        for meta in PINCODE_PREFIX_CITY.values():
            if meta["city"].lower() == c:
                return meta["default_lang"]
    return "en"


def local_pincode_lookup(pincode: str, expected_city: str | None = None) -> dict:
    pin = (pincode or "").strip()
    if not is_valid_pincode_format(pin):
        return {
            "pincode": pin,
            "valid_format": False,
            "serviceable": False,
            "city_match": False,
            "reason": "Pincode must be a valid 6-digit Indian postal code (cannot start with 0).",
        }
    if pin in UNSERVICEABLE_TEST_PINCODES:
        return {
            "pincode": pin,
            "valid_format": True,
            "serviceable": False,
            "city_match": False,
            "reason": "Pincode is currently unserviceable.",
        }
    meta = PINCODE_PREFIX_CITY.get(pin[:3])
    city_match = True
    detected_city = meta["city"] if meta else (expected_city or "Unknown")
    if meta and expected_city:
        norm_expected = CITY_ALIASES.get(expected_city.strip().lower(), expected_city.strip().lower())
        city_match = meta["city"].lower() == norm_expected
    return {
        "pincode": pin,
        "valid_format": True,
        "serviceable": True,
        "city": detected_city,
        "state": meta["state"] if meta else "India",
        "city_match": city_match,
        "reason": "" if city_match else f"Pincode {pin} maps to {detected_city}, not {expected_city}.",
    }


def score_address_completeness(line1: str | None, landmark: str | None, city: str | None, pincode: str | None, serviceable: bool = False) -> dict:
    score = 0
    missing = []
    if is_valid_pincode_format(pincode):
        score += 25
    else:
        missing.append("valid_pincode")
    if line1 and len(line1.strip()) >= 6:
        score += 20
        if re.search(r"\d+|flat|house|plot|b-|h\.no", line1, re.IGNORECASE):
            score += 20
        else:
            missing.append("house_or_flat_number")
    else:
        missing.append("street_address")
    if landmark and len(landmark.strip()) >= 3:
        score += 15
    else:
        missing.append("landmark")
    if city and len(city.strip()) >= 2:
        score += 10
    else:
        missing.append("city")
    if serviceable:
        score += 10
    return {"score": score, "missing": missing}
