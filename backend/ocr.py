"""Read name and Aadhaar number from an Aadhaar card image with OCR.

Uses the Tesseract binary. The project can ship its own copy under ``.ocr/``
(see README note) or use a system install. Set TESSERACT_CMD to override.

The parser does not depend on one card design. It works with Aadhaar cards
(front or back), Aadhaar letters and screenshots that show either of them.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OCR_DIR = PROJECT_ROOT / ".ocr"
OCR_LIB_DIR = OCR_DIR / "root" / "usr" / "lib" / "x86_64-linux-gnu"
OCR_DATA_DIR = OCR_DIR / "tessdata"

MAX_IMAGE_BYTES = 8 * 1024 * 1024

UNREADABLE_MESSAGE = (
    "We could not read this Aadhaar card clearly. Please check the image or type the details yourself."
)
PARTIAL_MESSAGE = (
    "We could not read all details from this Aadhaar card. Please check and complete them yourself."
)

# Words that are never part of a person's name on an Aadhaar document.
_SKIP_WORDS = {
    "government",
    "india",
    "aadhaar",
    "aadhar",
    "uidai",
    "unique",
    "identification",
    "authority",
    "address",
    "dob",
    "birth",
    "year",
    "gender",
    "male",
    "female",
    "father",
    "husband",
    "mother",
    "wife",
    "son",
    "daughter",
    "vid",
    "mobile",
    "enroll",
    "enrol",
    "enrolment",
    "enrollment",
    "download",
    "date",
    "signature",
    "pincode",
    "pin",
    "help",
    "www",
    "http",
    "to",
    "from",
    "name",
    "naam",
    "no",
    "number",
    "s/o",
    "d/o",
    "w/o",
    "c/o",
    "care",
    "proof",
    "identity",
    "citizenship",
    "valid",
    "details",
    "issued",
    "update",
    "your",
    "the",
    "and",
    "for",
}

# Words that normally point to an address line, not a name.
_ADDRESS_WORDS = {
    "road",
    "rd",
    "street",
    "st",
    "nagar",
    "society",
    "colony",
    "sector",
    "district",
    "dist",
    "state",
    "village",
    "post",
    "po",
    "ps",
    "police",
    "house",
    "room",
    "floor",
    "block",
    "near",
    "opposite",
    "opp",
    "lane",
    "marg",
    "chowk",
    "apartment",
    "apt",
    "flat",
    "building",
    "bldg",
    "tehsil",
    "taluka",
    "vtc",
    "sub",
    "pincode",
    "pin",
    "maharashtra",
    "mumbai",
    "delhi",
    "karnataka",
    "gujarat",
    "rajasthan",
    "bihar",
    "kerala",
    "punjab",
    "haryana",
    "bengal",
    "pradesh",
    "sakinaka",
    "khajrani",
    "jeram",
    "east",
    "west",
    "north",
    "south",
}

_NAME_CHARS = re.compile(r"^[A-Za-z][A-Za-z .'\-]*[A-Za-z.]$")
_NUMBER_RE = re.compile(r"(?<!\d)([2-9]\d{3})[\s\-]?(\d{4})[\s\-]?(\d{4})(?!\d)")
_HEADER_RE = re.compile(r"government|india|uidai|unique identification|भारत|आधार")
_LABEL_LINE_RE = re.compile(r"^(?:name|full name|candidate name|नाम|naam)[\s:.\-]+(.+)$", re.I)
_TO_LINE_RE = re.compile(r"^(?:to|name|नाम|naam)[:.\-]?$", re.I)
_DOB_HINT_RE = re.compile(r"dob|birth|जन्म|male|female|gender|पुरुष|महिला", re.I)

# Verhoeff checksum tables. Real Aadhaar numbers pass this check, so a passing
# number gets a small bonus. It is not required, because OCR can damage one digit.
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)
_VERHOEFF_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def _find_tesseract() -> tuple[str | None, dict[str, str]]:
    env = os.environ.copy()
    candidates = [os.getenv("TESSERACT_CMD"), shutil.which("tesseract")]
    bundled = OCR_DIR / "root" / "usr" / "bin" / "tesseract"
    if bundled.exists():
        candidates.append(str(bundled))
    cmd = next((c for c in candidates if c and Path(c).exists()), None)
    if cmd is None:
        return None, env

    if OCR_LIB_DIR.is_dir():
        old = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = str(OCR_LIB_DIR) + (":" + old if old else "")
    data_dir = Path(env["TESSDATA_PREFIX"]) if env.get("TESSDATA_PREFIX") else OCR_DATA_DIR
    if data_dir.is_dir():
        env["TESSDATA_PREFIX"] = str(data_dir)
    return cmd, env


def _image_variants(image_bytes: bytes) -> list[bytes]:
    """Return image bytes that are easier to read first, then the original.

    Upscaling small screenshots and removing color helps Tesseract read photos
    of cards and Aadhaar letters. Pillow is optional: without it the raw bytes
    are sent to Tesseract.
    """
    try:
        from PIL import Image, ImageOps
    except Exception:
        return [image_bytes]

    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            image = ImageOps.exif_transpose(image)
            if image.mode in ("RGBA", "LA", "P"):
                rgba = image.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.split()[3])
                image = background
            gray = image.convert("L")
            width, height = gray.size
            if width <= 0 or height <= 0:
                return [image_bytes]
            largest = max(width, height)
            if largest > 3200:
                scale = 3200 / largest
                gray = gray.resize(
                    (max(1, int(width * scale)), max(1, int(height * scale))),
                    Image.LANCZOS,
                )
            elif width < 1500:
                scale = min(2.5, 1500 / width)
                gray = gray.resize(
                    (int(width * scale), int(height * scale)),
                    Image.LANCZOS,
                )
            gray = ImageOps.autocontrast(gray, cutoff=1)
            buffer = io.BytesIO()
            gray.save(buffer, format="PNG")
            processed = buffer.getvalue()
            return [processed, image_bytes]
    except Exception:
        return [image_bytes]


def _run_tesseract(cmd: str, env: dict[str, str], image_bytes: bytes, psm: str) -> str | None:
    try:
        result = subprocess.run(
            [cmd, "stdin", "stdout", "--psm", psm, "-l", "eng"],
            input=image_bytes,
            capture_output=True,
            timeout=30,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", errors="ignore")


def _read_text(image_bytes: bytes) -> str | None:
    """Read the whole image. Kept for simple callers and tests."""
    cmd, env = _find_tesseract()
    if cmd is None:
        return None
    for variant in _image_variants(image_bytes):
        text = _run_tesseract(cmd, env, variant, "6")
        if text and len(re.sub(r"\s+", "", text)) >= 12:
            return text
    return None


def _normalize_digits(text: str) -> str:
    table = str.maketrans(
        {
            "O": "0",
            "o": "0",
            "Q": "0",
            "D": "0",
            "l": "1",
            "I": "1",
            "|": "1",
            "S": "5",
            "s": "5",
            "B": "8",
            "Z": "2",
        }
    )
    return text.translate(table)


def _verhoeff_valid(digits: str) -> bool:
    try:
        checksum = 0
        for index, char in enumerate(reversed(digits)):
            checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[index % 8][int(char)]]
        return checksum == 0
    except (ValueError, IndexError):
        return False


def _clean_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\u2019", "'").replace("\u2018", "'").splitlines():
        line = re.sub(r"\s+", " ", raw).strip(" \t|_")
        if line:
            lines.append(line)
    return lines


def _find_aadhaar_number(text: str) -> str | None:
    lines = _clean_lines(text)
    candidates: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        lowered = line.lower()
        previous = lines[index - 1].lower() if index > 0 else ""
        context = previous + " " + lowered
        bad_context = bool(
            re.search(r"\bvid\b", context)
            or "enrol" in context
            or "mobile" in context
            or "phone" in context
            or "pin code" in context
            or "pincode" in context
        )
        labelled = bool(
            re.search(r"\baadhaar\b|\badhar\b|\baadhar\b|आधार|\buid\b", context)
        ) and not re.search(r"\bvid\b", lowered)
        for source in (line, _normalize_digits(line)):
            for match in _NUMBER_RE.finditer(source):
                start, end = match.span()
                # Skip a match that is only part of a longer number, such as a
                # 16 digit VID written as 4 + 4 + 4 + 4 digits.
                if re.match(r"[\s\-]?\d", source[end:]) or re.search(
                    r"\d[\s\-]?$", source[:start]
                ):
                    continue
                digits = "".join(match.groups())
                score = 0
                if labelled:
                    score += 4
                if bad_context:
                    score -= 6
                if _verhoeff_valid(digits):
                    score += 2
                candidates.append(
                    {
                        "digits": digits,
                        "score": score,
                        "bad": bad_context,
                        "index": index,
                    }
                )
    if not candidates:
        return None
    good = [item for item in candidates if not item["bad"]]
    pool = good or candidates
    counts: dict[str, int] = {}
    for item in pool:
        counts[item["digits"]] = counts.get(item["digits"], 0) + 1
    for item in pool:
        if counts[item["digits"]] >= 2:
            item["score"] += 2
    best = max(pool, key=lambda item: (item["score"], -item["index"]))
    return best["digits"]


def _name_candidate(line: str) -> str | None:
    text = line.strip(" .,:;|_-[](){}*•·")
    text = re.sub(r"\s+", " ", text)
    if len(text) < 3 or len(text) > 60:
        return None
    if not _NAME_CHARS.fullmatch(text):
        return None
    words = text.split(" ")
    if not 1 <= len(words) <= 5:
        return None
    if any(len(word.strip(".'-")) < 2 for word in words):
        return None
    lowered = [word.lower().strip(".'-") for word in words]
    if any(word in _SKIP_WORDS or word in _ADDRESS_WORDS for word in lowered):
        return None
    compact = text.replace(" ", "").replace(".", "").replace("-", "").replace("'", "")
    if not re.search(r"[aeiouyAEIOUY]", compact):
        return None
    return text


def _find_name(text: str) -> str | None:
    lines = _clean_lines(text)
    if not lines:
        return None
    header_indices = [index for index, line in enumerate(lines) if _HEADER_RE.search(line.lower())]
    entries: list[dict[str, Any]] = []

    for index, line in enumerate(lines):
        candidates: list[tuple[str, int]] = []
        direct = _name_candidate(line)
        if direct:
            candidates.append((direct, 0))
        label_match = _LABEL_LINE_RE.match(line)
        if label_match:
            labelled = _name_candidate(label_match.group(1))
            if labelled:
                candidates.append((labelled, 3))

        for candidate, bonus in candidates:
            words = candidate.split(" ")
            score = bonus
            if 2 <= len(words) <= 4:
                score += 2
            elif len(words) == 5:
                score += 1
            if all(word[0].isupper() for word in words):
                score += 2
            if any(0 < index - header_index <= 10 for header_index in header_indices):
                score += 3
            if any(
                _TO_LINE_RE.match(lines[previous].strip())
                for previous in range(max(0, index - 4), index)
            ):
                score += 2
            if any(
                _DOB_HINT_RE.search(lines[following])
                for following in range(index + 1, min(len(lines), index + 4))
            ):
                score += 1
            entries.append(
                {
                    "text": candidate,
                    "lower": candidate.lower(),
                    "index": index,
                    "score": score,
                }
            )

    if not entries:
        return None
    counts: dict[str, int] = {}
    for entry in entries:
        counts[entry["lower"]] = counts.get(entry["lower"], 0) + 1
    for entry in entries:
        if counts[entry["lower"]] >= 2:
            entry["score"] += 2
    best = max(entries, key=lambda entry: (entry["score"], -entry["index"]))
    if best["score"] < 2:
        return None
    return best["text"]


def parse_aadhaar_text(text: str) -> tuple[str | None, str | None]:
    """Return (name, aadhaar_number) found in OCR text."""
    if not text or not text.strip():
        return None, None
    cleaned = text.replace("\u2019", "'").replace("\u2018", "'")
    return _find_name(cleaned), _find_aadhaar_number(cleaned)


def extract_aadhaar_details(image_bytes: bytes) -> dict[str, Any]:
    """Run OCR and return a JSON-ready result. Never raises for bad images."""
    result: dict[str, Any] = {
        "extracted": False,
        "name": None,
        "aadhaar_number": None,
        "message": UNREADABLE_MESSAGE,
    }
    if not image_bytes:
        return result
    if len(image_bytes) > MAX_IMAGE_BYTES:
        result["message"] = "The image is too large. Use an image below 8 MB."
        return result

    cmd, env = _find_tesseract()
    if cmd is None:
        return result

    best_name: str | None = None
    best_number: str | None = None
    best_score = 0
    attempts = 0
    for variant in _image_variants(image_bytes):
        for psm in ("3", "6", "11"):
            if attempts >= 5:
                break
            text = _run_tesseract(cmd, env, variant, psm)
            if not text or len(re.sub(r"\s+", "", text)) < 12:
                continue
            attempts += 1
            name, number = parse_aadhaar_text(text)
            score = (
                (2 if name else 0)
                + (2 if number else 0)
                + (1 if name and number else 0)
                + (2 if number and _verhoeff_valid(number) else 0)
            )
            if score > best_score:
                best_name, best_number, best_score = name, number, score
            if best_name and best_number:
                # A real Aadhaar number passes Verhoeff. Stop at once when it
                # does; otherwise try a couple of other reading modes.
                if _verhoeff_valid(best_number) or attempts >= 3:
                    break
        if best_name and best_number:
            break

    result["name"] = best_name
    result["aadhaar_number"] = best_number
    if best_name and best_number:
        result["extracted"] = True
        result["message"] = (
            "Details read from the card. Check that the name and Aadhaar number match the card."
        )
    elif best_name or best_number:
        result["message"] = PARTIAL_MESSAGE
    return result
