"""Turn scanned pages into claim fields.

1. read_file   - OCR: find every piece of text on a page and where it sits.
2. page_kind   - decide if the page is a bill, discharge summary, ID and so on.
3. extract     - pull out the fields. Each one keeps the page and box it came from,
                 so an officer can always check it against the scan.

Everything here runs on our own server. No page image leaves it.
"""
import math
import re
import statistics
import threading
from datetime import date, datetime
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import pymupdf

NON_PAYABLE = ["Admission kit", "Toiletries", "Attendant charges", "Documentation charges", "Gloves",
               "Diet charges for attendant", "Telephone charges", "Cosmetic charges"]
PROPORTIONATE = ["Nursing charges", "Doctor visit charges", "Surgeon fees", "Anaesthetist fees", "OT charges"]
KNOWN_ITEMS = ["Room rent", "ICU charges", *PROPORTIONATE, "Pharmacy", "Implants", "Consumables",
               "Diagnostics", *NON_PAYABLE]
KNOWN_DIAGNOSES = ["Dengue fever", "Typhoid fever", "Pneumonia", "Acute appendicitis", "Fracture of radius", "Cataract",
                   "Inguinal hernia", "Knee replacement", "Osteoarthritis of knee", "Hysterectomy", "Uterine fibroid",
                   "Kidney stone", "Renal calculus", "Chronic kidney disease", "Acute gastroenteritis", "Tonsillitis",
                   "Chronic tonsillitis", "Malaria", "Viral fever", "Acute bronchitis", "Gallstones"]
MAX_PAGES = 60

_ocr = None
_ocr_lock = threading.Lock()


# ---------- 1. Reading ----------

def read_file(path, image_dir=None, image_name="page"):
    """OCR every page of a PDF or photo."""
    global _ocr
    pages = []
    with pymupdf.open(path) as doc:
        if len(doc) > MAX_PAGES:
            raise ValueError(f"{Path(path).name} has more than {MAX_PAGES} pages")
        for number, page in enumerate(doc, 1):
            # Draw at 150 dpi, but never wider or taller than 2000 pixels.
            scale = min(150 / 72, 2000 / max(page.rect.width, page.rect.height))
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False, colorspace=pymupdf.csRGB)
            image = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3)[:, :, ::-1].copy()
            with _ocr_lock:
                if _ocr is None:
                    from rapidocr_onnxruntime import RapidOCR
                    # 1400 pixels is enough to read these scans and keeps memory near 450 MB.
                    _ocr = RapidOCR(use_cls=False, max_side_len=1400)
                found, _ = _ocr(image)
            lines = [{"text": text, "quad": [[float(x), float(y)] for x, y in quad]}
                     for quad, text, _score in (found or [])]
            saved = None
            if image_dir:
                saved = f"{image_name}-{number}.jpg"
                pix.save(Path(image_dir) / saved, jpg_quality=80)
            pages.append({"file": Path(path).name, "page": number, "width": pix.w, "height": pix.h,
                          "image": saved, "lines": straighten(lines)})
    return pages


def straighten(lines):
    """Give each line a box, and a row position ("y") corrected for a tilted scan."""
    slopes = []
    for line in lines:
        (x0, y0), (x1, y1) = line["quad"][0], line["quad"][1]
        if x1 - x0 > 80:
            slopes.append((y1 - y0) / (x1 - x0))
    slope = statistics.median(slopes) if slopes else 0
    result = []
    for line in lines:
        xs, ys = [p[0] for p in line["quad"]], [p[1] for p in line["quad"]]
        box = [min(xs), min(ys), max(xs), max(ys)]
        middle_x, middle_y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        result.append({"text": line["text"], "box": [round(v) for v in box],
                       "y": middle_y - slope * middle_x})
    return sorted(result, key=lambda l: (l["y"], l["box"][0]))


# ---------- Small text helpers ----------

def squash(text):
    """OCR often drops spaces, so compare text with only its letters and digits."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def alike(a, b):
    return SequenceMatcher(None, squash(a), squash(b)).ratio()


def parse_date(text):
    text = text.replace(" ", "")
    if m := re.search(r"(20\d\d)[-/.](\d\d?)[-/.](\d\d?)", text):
        y, mth, d = map(int, m.groups())
    elif m := re.search(r"(\d\d?)[-/.](\d\d?)[-/.](20\d\d)", text):  # Indian order: day first
        d, mth, y = map(int, m.groups())
    elif m := re.search(r"(\d\d?)[-/]?([A-Za-z]{3})[a-z]*[-/,]?(20\d\d)", text):
        try:
            return datetime.strptime("".join(m.groups()), "%d%b%Y").date().isoformat()
        except ValueError:
            return None
    else:
        return None
    try:
        return date(y, mth, d).isoformat()
    except ValueError:
        return None


def parse_amount(text):
    """'Rs 1,08,000.00' -> 108000. Returns None if it does not look like money."""
    text = re.sub(r"^(rs\.?|inr|₹)", "", text.replace(" ", "").lower()).replace("o", "0")
    if not re.fullmatch(r"[\d,.]*\d", text):
        return None
    if m := re.fullmatch(r"([\d,.]+)[.,](\d\d)", text):  # the last two digits are paise
        return round(int(re.sub(r"\D", "", m[1])) + int(m[2]) / 100)
    return int(re.sub(r"\D", "", text))


# ---------- 2. Sorting pages ----------

def page_kind(page):
    texts = [squash(l["text"]) for l in page["lines"]]
    everything = " ".join(texts)
    if "dischargesummary" in everything or "dischargecard" in everything:
        return "discharge"
    if "finalbill" in everything or "invoice" in everything or "particulars" in everything:
        return "bill"
    if "suminsured" in everything or ("starrhealthinsurance" in everything and "member" in everything):
        return "id"
    if "mbbs" in everything or any(t.startswith("rx") for t in texts):
        return "prescription"
    return "other"


# ---------- 3. Fields ----------

def find_value(page, *labels):
    """Find 'Label: value', where the value is in the same piece of text or to its right."""
    for label in labels:
        for line in page["lines"]:
            if not squash(line["text"]).startswith(squash(label)):
                continue
            if ":" in line["text"] and squash(line["text"].split(":", 1)[1]):
                return line["text"].split(":", 1)[1].strip(), line["box"]
            height = line["box"][3] - line["box"][1]
            right = [o for o in page["lines"]
                     if o["box"][0] > line["box"][0] + 40 and abs(o["y"] - line["y"]) < height * 0.6]
            if right:
                value = min(right, key=lambda o: abs(o["y"] - line["y"]))
                return value["text"].strip(), value["box"]
    return None, None


def field(page, value, box):
    return {"value": value, "file": page["file"], "page": page["page"], "image": page["image"],
            "box": box, "width": page["width"], "height": page["height"]}


def clean_name(text):
    text = re.split(r"(?i)collected|age\b|sex\b", text)[0]
    text = re.sub(r"^(mr|mrs|ms)\.?\s+", "", text.strip(" .:|"), flags=re.I)
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).strip()  # "VenkatPillai" -> "Venkat Pillai"


def tidy(text, known, needed):
    """Swap in the known spelling if it is close enough: 'Acuteappendicitis' -> 'Acute appendicitis'."""
    best = max(known, key=lambda k: alike(text, k))
    return best if alike(text, best) >= needed else text.strip()


def read_bill(page):
    """Read the table: names on the left, amounts on the right, matched by row."""
    lines, problems = page["lines"], []
    top = next((l["y"] for l in lines if squash(l["text"]).startswith("particulars")), None)
    totals = [l for l in lines if squash(l["text"]).startswith(("total", "grandtotal", "netamount"))]
    bottom = totals[-1]["y"] if totals else math.inf
    if top is None:
        return [], None, ["The bill's table heading could not be read"]

    amounts = [l for l in lines if l["box"][0] > page["width"] * 0.5 and l["y"] > top
               and parse_amount(l["text"]) is not None]

    def amount_beside(line):
        near = [a for a in amounts if abs(a["y"] - line["y"]) < (line["box"][3] - line["box"][1]) * 0.65]
        return min(near, key=lambda a: abs(a["y"] - line["y"])) if near else None

    items, used, total = [], [], None
    for line in lines:
        if not top < line["y"] < bottom - 5 or line["box"][0] > page["width"] * 0.5:
            continue
        joined = re.match(r"(.*?[A-Za-z)])\s*([\d,]+\.\d\d)$", line["text"])  # name and amount in one piece
        amount = None if joined else amount_beside(line)
        if joined:
            items.append({"name": tidy(joined[1], KNOWN_ITEMS, 0.8), "amount": parse_amount(joined[2]),
                          "source": field(page, line["text"], line["box"])})
        elif amount:
            used.append(id(amount))
            box = [line["box"][0], min(line["box"][1], amount["box"][1]),
                   amount["box"][2], max(line["box"][3], amount["box"][3])]
            items.append({"name": tidy(line["text"], KNOWN_ITEMS, 0.8), "amount": parse_amount(amount["text"]),
                          "source": field(page, line["text"], box)})
        elif len(squash(line["text"])) > 3 and "amount" not in squash(line["text"]):
            problems.append(f"No amount could be read for '{line['text']}'")
    if not totals and amounts and items:  # the word TOTAL was unreadable: is the last number the sum?
        last = max(amounts, key=lambda a: a["y"])
        if id(last) not in used and parse_amount(last["text"]) == sum(i["amount"] for i in items):
            used.append(id(last))
            total = field(page, parse_amount(last["text"]), last["box"])
    for a in amounts:
        if top + 10 < a["y"] < bottom - 10 and id(a) not in used:
            problems.append(f"The amount {a['text']} has no readable item name")

    if totals:
        beside = amount_beside(totals[-1])
        if beside:
            total = field(page, parse_amount(beside["text"]), beside["box"])
    if total is None:
        problems.append("The bill's printed total could not be read")
    return items, total, problems


def extract(pages):
    """Collect the fields of one claim from all of its pages."""
    for page in pages:
        page["kind"] = page_kind(page)
    by_kind = lambda kind: [p for p in pages if p["kind"] == kind]
    seen = {"names": [], "ages": [], "admissions": [], "discharges": []}
    problems, bills = [], []

    def note(key, page, value, box):
        if value:
            seen[key].append({**field(page, value, box), "kind": page["kind"]})

    # The discharge summary is the best source, then the bill, then the rest.
    for page in by_kind("discharge") + by_kind("bill") + by_kind("id") + by_kind("prescription") + by_kind("other"):
        text, box = find_value(page, "Patient name", "Patient", "Name", "Member")
        if text and len(squash(text)) > 2:
            note("names", page, clean_name(text), box)
        if page["kind"] in ("discharge", "bill"):
            text, box = find_value(page, "Age")
            age = re.search(r"\d{1,3}", text or "")
            note("ages", page, int(age[0]) if age else None, box)
            text, box = find_value(page, "Date of admission", "Admission date", "Admitted")
            note("admissions", page, parse_date(text or ""), box)
            text, box = find_value(page, "Date of discharge", "Discharge date", "Discharged:")
            note("discharges", page, parse_date(text or ""), box)

    for page in by_kind("bill"):
        items, total, bill_problems = read_bill(page)
        number, _ = find_value(page, "Bill No", "Invoice No")
        room, room_box = find_value(page, "Room")
        bill = {"number": (number or "").upper().replace(" ", ""), "items": items, "total": total,
                "hospital": page["lines"][0]["text"] if page["lines"] else "",
                "room": field(page, room, room_box) if room else None,
                "date": parse_date(find_value(page, "Bill Date")[0] or "")}
        # The pack has claims with the same page twice. Count such a bill once.
        same = [b for b in bills if squash(b["number"]) == squash(bill["number"])
                and (b["total"] or {}).get("value") == (total or {}).get("value")]
        if not same:
            bills.append(bill)
            problems += bill_problems

    diagnosis = procedure = None
    day_care_text = False
    for page in by_kind("discharge"):
        text, box = find_value(page, "Diagnosis", "Final diagnosis")
        if text and not diagnosis:
            name = re.sub(r"\s*\(.*$", "", text)  # drop the code: "Pneumonia (J18.9)"
            diagnosis = field(page, tidy(name, KNOWN_DIAGNOSES, 0.92), box)
        text, box = find_value(page, "Procedure")
        if text and not procedure:
            procedure = field(page, text, box)
        day_care_text |= any("daycare" in squash(l["text"]) for l in page["lines"])

    first = lambda key: seen[key][0] if seen[key] else None
    fields = {"patient_name": first("names"), "age": first("ages"), "admission_date": first("admissions"),
              "discharge_date": first("discharges"), "diagnosis": diagnosis, "procedure": procedure}
    for name in ("patient_name", "admission_date", "discharge_date", "diagnosis"):
        if not fields[name]:
            problems.append(f"The {name.replace('_', ' ')} could not be read")
    if not bills:
        problems.append("No bill was found")
    return {"fields": fields, "seen": seen, "bills": bills, "day_care_text": day_care_text,
            "problems": problems,
            "pages": [{k: p[k] for k in ("file", "page", "kind", "image", "width", "height")} for p in pages]}
