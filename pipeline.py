"""OCR and field extraction for dental claim documents.

Routes
  digital - PDF with a text layer: words are read with their positions, so
            values can be matched to the label printed above or beside them.
  clean   - scanned PDF or clean image: table lines are removed, then OCR.
  photo   - phone-style photo: OCR on the image as it is.

Every route ends with the same CDT code repair and the same line-item parser.
"""
import hashlib
import os
import re

import cv2
import numpy as np
import pymupdf
import pytesseract
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))

# Point pytesseract at the Tesseract program if it is not on PATH.
# Set TESSERACT_CMD to override; on Windows the default install folder is tried.
_TESS = os.environ.get("TESSERACT_CMD")
if not _TESS and os.name == "nt":
    _default = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    _TESS = _default if os.path.exists(_default) else None
if _TESS:
    pytesseract.pytesseract.tesseract_cmd = _TESS
CDT = set(open(os.path.join(HERE, "data", "cdt_codes.txt")).read().split())
PHOTO_EXTREME_MAX = 0.93  # below this share of near-black/near-white pixels = photo
QUADRANT_AREAS = {"10", "20", "30", "40"}
ALL_AREAS = {"00", "01", "02"} | QUADRANT_AREAS
TOKEN = re.compile(r"(?<![\w$.,])[A-Za-z0-9]{4,6}(?![\w.,])")
ROW = re.compile(
    r"(?P<date>\d{2}/\d{2}/\d{4})\s+(?P<cells>.*?)\s*(?P<code>D\d{4})\s+"
    r"(?P<desc>.*?)\s+\$?(?P<fee>\d[\d,]*\.\d{2})\s*$"
)


# ---------- helpers ----------
def sha256(data):
    return hashlib.sha256(data).hexdigest()


def extreme_fraction(gray):
    hist = np.bincount(gray.ravel(), minlength=256) / gray.size
    return float(hist[:20].sum() + hist[235:].sum())


def clean_for_ocr(gray):
    """Remove table and box lines, then binarise. Returns dark text on white."""
    bw = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                               cv2.THRESH_BINARY_INV, 41, 15)
    h_len = max(40, gray.shape[1] // 25)
    v_len = max(40, gray.shape[0] // 25)
    horiz = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (h_len, 1)))
    vert = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, v_len)))
    cleaned = cv2.subtract(bw, cv2.bitwise_or(horiz, vert))
    return cv2.bitwise_not(cleaned)


def _fix_token(tok):
    if tok in CDT:
        return tok
    digits = tok.upper().replace("O", "0")[-4:]
    if digits.isdigit() and ("D" + digits) in CDT and len(tok) in (4, 5, 6):
        return "D" + digits
    return tok


def repair_codes(text):
    """Fix misread CDT codes, but only to codes that exist in the ADA list."""
    return TOKEN.sub(lambda m: _fix_token(m.group(0)), text)


def group_lines(words):
    """words: (x0, y0, x1, y1, text, ...). Returns lines, each sorted left to right."""
    ws = sorted(words, key=lambda w: (w[1], w[0]))
    lines = []
    for w in ws:
        if lines and abs(lines[-1][0][1] - w[1]) < 2:
            lines[-1].append(w)
        else:
            lines.append([w])
    for line in lines:
        line.sort(key=lambda w: w[0])
    return lines


def value_below(flat, label, occurrence=1):
    """Find a label on the page and return the value printed just beneath it."""
    toks = label.split()
    hits = [i for i in range(len(flat))
            if all(i + j < len(flat) and flat[i + j][4] == toks[j] for j in range(len(toks)))]
    if len(hits) < occurrence:
        return None
    anchor = flat[hits[occurrence - 1]]
    below = [w for w in flat if 4 <= w[1] - anchor[1] <= 16]
    start = [w for w in below if abs(w[0] - anchor[0]) <= 12]  # first word sits under the label
    if not start:
        return None
    top = min(w[1] for w in start)
    row = sorted((w for w in below if abs(w[1] - top) < 1.5), key=lambda w: w[0])
    if not row or abs(row[0][0] - anchor[0]) > 12:
        return None
    # Follow the value along its row until a wide gap (the next cell starts there)
    picked = [row[0]]
    for w in row[1:]:
        if w[0] - picked[-1][2] <= 12:
            picked.append(w)
        else:
            break
    return " ".join(w[4] for w in picked) or None


def positional_fields(page1_words):
    flat = [w for line in group_lines(page1_words) for w in line]
    out = {}

    def put(key, value):
        if value:
            out[key] = value

    pn = value_below(flat, "Patient name, address, city, state, zip")
    if pn:
        parts = [p.strip() for p in pn.split(",")]
        if len(parts) >= 2:
            put("name", f"{parts[0]}, {parts[1]}")
            put("address", ", ".join(parts[2:]))
    put("dob", normalise_date(value_below(flat, "Date of birth (MM/DD/CCYY)", 2)
                              or value_below(flat, "Date of birth (MM/DD/CCYY)", 1)))
    put("dos", normalise_date(value_below(flat, "Date of service")))
    put("patient_id", value_below(flat, "Patient ID / account no."))
    put("member_id", value_below(flat, "Subscriber ID"))
    put("group_number", value_below(flat, "Plan / group number"))
    put("payer_id", value_below(flat, "Payer ID"))
    ins = value_below(flat, "Company / plan name, address")
    if ins:
        put("insurer", ins.split(",")[0].strip())
    dent = value_below(flat, "Treating dentist (NPI)")
    if dent:
        put("dentist", re.sub(r"\s*\(NPI.*$", "", dent).strip())
    put("phone", value_below(flat, "Phone"))
    sex = value_below(flat, "Gender", 2)
    if sex:
        put("sex", {"M": "Male", "F": "Female"}.get(sex, sex))
    return out


def normalise_date(s):
    """Turn MM/DD/YYYY (or 2-digit year) into YYYY-MM-DD for the form."""
    m = re.search(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", s or "")
    if not m:
        return None
    mo, d, y = int(m.group(1)), int(m.group(2)), m.group(3)
    if mo > 12:
        mo, d = d, mo
    if len(y) == 2:
        y = ("19" if int(y) > 30 else "20") + y
    return f"{y}-{mo:02d}-{d:02d}"


def _near(label, value, text, window=120):
    m = re.search(label + r"(?P<gap>.{0,%d}?)(?P<val>%s)" % (window, value), text,
                  re.IGNORECASE | re.DOTALL)
    return m.group("val").strip() if m else None


def regex_fields(text):
    """Fallback rules for OCR text, where the layout is lost."""
    dates = re.findall(r"\d{2}/\d{2}/\d{4}", text)
    out = {
        "member_id": _near(r"Subscriber ID", r"[A-Z]{3}\d{7}", text)
                     or (re.search(r"\b((?:DBA|SDA|MBR)\d{7})\b", text) or [None, None])[1],
        "group_number": (re.search(r"\b(GRP\d{2,5})\b", text) or [None, None])[1],
        "payer_id": _near(r"Payer ID", r"\d{5}", text),
        "insurer": (re.search(r"(Sample Dental Plan \w+|Demo \w+ \w+ \w+|Demo Mutual Dental \w+)", text)
                    or [None, None])[1],
        "dob": normalise_date(dates[0]) if dates else None,
        "dos": normalise_date(_near(r"Date of service", r"\d{2}/\d{2}/\d{4}", text)),
        "total_fee": (lambda v: v.replace("$", "").replace(",", "") if v else None)(
            _near(r"Total fee", r"\$?[\d,]+\.\d{2}", text)),
        "dentist": (re.search(r"(Dr\. [A-Z]\. [A-Za-z]+)", text) or [None, None])[1],
    }
    return {k: v for k, v in out.items() if v}


def parse_line_items(lines):
    items = []
    for line in lines:
        m = ROW.search(line.strip())
        if not m:
            continue
        cells = m.group("cells").split()
        area = next((c for c in cells if c in ALL_AREAS), None)
        rest = [c for c in cells if c != area]
        tooth = next((c for c in rest if c.isdigit()), None)
        surface = next((c for c in rest if re.fullmatch(r"[MODBLFI]{1,3}", c)), None)
        items.append({
            "date": normalise_date(m.group("date")),
            "code": m.group("code"),
            "area": area,
            "tooth": tooth,
            "surface": surface,
            "description": m.group("desc"),
            "fee": float(m.group("fee").replace(",", "")),
        })
    return items


# ---------- main entry point ----------
def process(filename, data):
    """Read one uploaded file. Returns a dict the app can show and save."""
    result = {"source": filename, "sha256": sha256(data), "route": None,
              "pages": 1, "header": {}, "line_items": [], "raw_text": "", "warnings": []}

    if filename.lower().endswith(".pdf"):
        doc = pymupdf.open(stream=data, filetype="pdf")
        result["pages"] = len(doc)
        page_words = [pg.get_text("words") for pg in doc]
        chars = sum(len(w[4]) for words in page_words for w in words)
        if chars > 40:
            result["route"] = "digital"
            page_text = []
            for words in page_words:
                page_text.append("\n".join(" ".join(w[4] for w in line)
                                           for line in group_lines(words)))
            text = "\n".join(page_text)
            result["raw_text"] = text
            result["header"] = {**regex_fields(text), **positional_fields(page_words[0])}
            result["line_items"] = parse_line_items(text.splitlines())
        else:
            result["route"] = "clean"
            pages_text = []
            for pg in doc:
                pix = pg.get_pixmap(dpi=300, colorspace=pymupdf.csGRAY)
                gray = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
                pages_text.append(pytesseract.image_to_string(
                    Image.fromarray(clean_for_ocr(gray)), config="--psm 4"))
            _finish_ocr(result, "\n".join(pages_text))
    else:
        gray = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if gray is None:
            result["warnings"].append("Could not read this image file.")
            return result
        if extreme_fraction(gray) >= PHOTO_EXTREME_MAX:
            result["route"] = "clean"
            img = Image.fromarray(clean_for_ocr(gray))
        else:
            result["route"] = "photo"
            img = Image.fromarray(gray)
        _finish_ocr(result, pytesseract.image_to_string(img, config="--psm 4"))

    if not result["line_items"]:
        result["warnings"].append("No procedure lines were recognised. Check the document or add rows by hand.")
    return result


def _finish_ocr(result, raw):
    text = repair_codes(raw)
    result["raw_text"] = text
    result["header"] = regex_fields(text)
    result["line_items"] = parse_line_items(text.splitlines())
    # Without a printed date of service, the procedure rows carry the date
    if not result["header"].get("dos") and result["line_items"]:
        result["header"]["dos"] = result["line_items"][0]["date"]
