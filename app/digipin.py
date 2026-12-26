from __future__ import annotations

import re

# Official India Post DIGIPIN 4x4 grid layout & bounding box (2.5..38.5 N, 63.5..99.5 E)
GRID = [
    ["F", "C", "9", "8"],
    ["J", "3", "2", "7"],
    ["K", "4", "5", "6"],
    ["L", "M", "P", "T"],
]

MIN_LAT = 2.5
MAX_LAT = 38.5
MIN_LON = 63.5
MAX_LON = 99.5

DIGIPIN_RE = re.compile(r"\b([23456789CFJKLMPT]{3}-?[23456789CFJKLMPT]{3}-?[23456789CFJKLMPT]{4})\b", re.IGNORECASE)


def is_valid_digipin(code: str | None) -> bool:
    if not code:
        return False
    clean = code.strip().upper().replace("-", "")
    return len(clean) == 10 and all(ch in "23456789CFJKLMPT" for ch in clean)


def format_digipin(code: str) -> str:
    clean = code.strip().upper().replace("-", "")
    return f"{clean[:3]}-{clean[3:6]}-{clean[6:]}"


def encode_digipin(lat: float, lon: float) -> str:
    """Encode WGS84 (lat, lon) within India bounds into a 10-char DIGIPIN (XXX-XXX-XXXX)."""
    if not (MIN_LAT <= lat <= MAX_LAT and MIN_LON <= lon <= MAX_LON):
        raise ValueError(f"Coordinates ({lat}, {lon}) outside India DIGIPIN bounding box")

    min_lat, max_lat = MIN_LAT, MAX_LAT
    min_lon, max_lon = MIN_LON, MAX_LON
    code_chars: list[str] = []

    for _ in range(10):
        lat_div = (max_lat - min_lat) / 4.0
        lon_div = (max_lon - min_lon) / 4.0

        # Rows go top-to-bottom (max_lat down to min_lat)
        row = int((max_lat - lat) / lat_div)
        row = max(0, min(3, row))
        col = int((lon - min_lon) / lon_div)
        col = max(0, min(3, col))

        code_chars.append(GRID[row][col])

        max_lat = max_lat - row * lat_div
        min_lat = max_lat - lat_div
        min_lon = min_lon + col * lon_div
        max_lon = min_lon + lon_div

    return format_digipin("".join(code_chars))


def decode_digipin(code: str) -> tuple[float, float]:
    """Decode a 10-char DIGIPIN back to approximate center (lat, lon)."""
    if not is_valid_digipin(code):
        raise ValueError(f"Invalid DIGIPIN: {code}")
    clean = code.strip().upper().replace("-", "")
    pos_map = {GRID[r][c]: (r, c) for r in range(4) for c in range(4)}

    min_lat, max_lat = MIN_LAT, MAX_LAT
    min_lon, max_lon = MIN_LON, MAX_LON
    for ch in clean:
        row, col = pos_map[ch]
        lat_div = (max_lat - min_lat) / 4.0
        lon_div = (max_lon - min_lon) / 4.0
        max_lat = max_lat - row * lat_div
        min_lat = max_lat - lat_div
        min_lon = min_lon + col * lon_div
        max_lon = min_lon + lon_div

    return round((min_lat + max_lat) / 2.0, 6), round((min_lon + max_lon) / 2.0, 6)
