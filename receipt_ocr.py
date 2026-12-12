"""Local receipt image preparation and Tesseract OCR parsing."""

from datetime import date
from io import BytesIO
import os
from pathlib import Path
import re
import warnings

MAX_RECEIPT_BYTES = 8 * 1024 * 1024
MAX_IMAGE_PIXELS = 24_000_000
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}

_MONEY_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:INR\s*|Rs\.?\s*|₹\s*)?"
    r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_TOTAL_PATTERNS = (
    ("grand_total", re.compile(r"\bgrand\s*total\b|\btotal\s*due\b|\bamount\s*due\b|\bbalance\s*due\b|\bnet\s*payable\b|\btotal\s*payable\b", re.I)),
    ("total", re.compile(r"(?<!sub)\btotal\b|\bamount\s*paid\b|\bto\s*pay\b", re.I)),
)
_EXCLUDED_ITEM_LABELS = re.compile(
    r"\b(sub[\s-]*total|grand[\s-]*total|total|amount\s*due|balance\s*due|"
    r"net\s*payable|tax|gst|cgst|sgst|vat|discount|change|cash|card|"
    r"invoice|receipt|date|phone|mobile|address|thank\s*you)\b",
    re.I,
)


def _image_dependencies():
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as error:
        raise RuntimeError(
            "Receipt image support is missing. Install the project requirements."
        ) from error
    return Image, ImageOps, UnidentifiedImageError


def prepare_receipt(file_storage):
    """Validate and re-encode a receipt image or the first page of a PDF."""
    Image, ImageOps, UnidentifiedImageError = _image_dependencies()
    filename = Path(file_storage.filename or "").name
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Choose a JPG, JPEG, PNG, WEBP, or PDF receipt.")

    raw = file_storage.stream.read(MAX_RECEIPT_BYTES + 1)
    if not raw:
        raise ValueError("The selected receipt file is empty.")
    if len(raw) > MAX_RECEIPT_BYTES:
        raise ValueError("Receipt files must be 8 MB or smaller.")

    if extension == ".pdf":
        if not raw.startswith(b"%PDF-"):
            raise ValueError("The selected file is not a valid PDF.")
        document = None
        page = None
        try:
            import pypdfium2 as pdfium

            document = pdfium.PdfDocument(raw)
            if len(document) < 1:
                raise ValueError("The PDF does not contain a page.")
            page = document[0]
            width, height = page.get_size()
            if width <= 0 or height <= 0:
                raise ValueError("The PDF page has invalid dimensions.")
            scale = min(2.0, 3600 / max(width, height))
            if scale < 0.01:
                raise ValueError("The PDF page is too large to scan safely.")
            image = page.render(scale=scale).to_pil()
        except ValueError:
            raise
        except Exception as error:
            raise ValueError("The PDF could not be opened. Try exporting its first page as an image.") from error
        finally:
            if page is not None:
                page.close()
            if document is not None:
                document.close()
    else:
        expected_format = {
            ".jpg": "JPEG",
            ".jpeg": "JPEG",
            ".png": "PNG",
            ".webp": "WEBP",
        }[extension]
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(raw)) as source:
                    if source.format != expected_format:
                        raise ValueError(
                            f"The file contents do not match its {extension[1:].upper()} extension."
                        )
                    if source.width * source.height > MAX_IMAGE_PIXELS:
                        raise ValueError("The image is too large to process safely.")
                    source.load()
                    image = ImageOps.exif_transpose(source)
        except ValueError:
            raise
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
            raise ValueError("The image could not be opened. Choose a valid JPG, PNG, or WEBP.") from error

    if image.width * image.height > MAX_IMAGE_PIXELS:
        raise ValueError("The image is too large to process safely.")
    image = image.convert("RGB")
    output = BytesIO()
    image.save(output, format="JPEG", quality=88, optimize=True)
    image.close()
    return {
        "data": output.getvalue(),
        "mime_type": "image/jpeg",
        "filename": filename[:180] or "receipt",
    }


def _tesseract():
    try:
        import pytesseract
    except ImportError as error:
        raise RuntimeError(
            "Receipt OCR is missing. Install the project requirements."
        ) from error
    executable = os.environ.get("TESSERACT_CMD")
    if executable:
        pytesseract.pytesseract.tesseract_cmd = executable
    try:
        pytesseract.get_tesseract_version()
    except (pytesseract.TesseractNotFoundError, OSError) as error:
        raise RuntimeError(
            "Tesseract OCR is not installed or not on PATH. Install Tesseract OCR "
            "and set TESSERACT_CMD to its executable if needed."
        ) from error
    return pytesseract


def recognize_text(receipt_bytes):
    """Run local OCR against the safe, normalized image bytes."""
    Image, _, _ = _image_dependencies()
    pytesseract = _tesseract()
    try:
        with Image.open(BytesIO(receipt_bytes)) as image:
            text = pytesseract.image_to_string(
                image,
                lang=os.environ.get("TESSERACT_LANG", "eng"),
                config="--psm 6",
                timeout=25,
            )
    except RuntimeError:
        raise
    except Exception as error:
        raise RuntimeError(
            "Tesseract could not read this receipt. Try a sharper, well-lit photo."
        ) from error
    if not isinstance(text, str):
        raise RuntimeError("Tesseract returned an invalid OCR result.")
    return text[:12000]


def _parse_money(line):
    matches = list(_MONEY_RE.finditer(line))
    for match in reversed(matches):
        normalized = match.group(1).replace(",", "")
        try:
            value = float(normalized)
        except ValueError:
            continue
        if 0 < value < 1_000_000_000:
            return round(value, 2)
    return None


def _receipt_date(text):
    patterns = (
        re.compile(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b"),
        re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](20\d{2}|\d{2})\b"),
    )
    for pattern_index, pattern in enumerate(patterns):
        for match in pattern.finditer(text):
            try:
                if pattern_index == 0:
                    year, month, day = map(int, match.groups())
                else:
                    day, month, year = map(int, match.groups())
                    if year < 100:
                        year += 2000
                parsed = date(year, month, day)
                if date(2000, 1, 1) <= parsed <= date.today():
                    return parsed.isoformat()
            except ValueError:
                continue
    month_names = {
        name.lower(): number
        for number, names in enumerate(
            (
                ("",), ("jan", "january"), ("feb", "february"), ("mar", "march"),
                ("apr", "april"), ("may",), ("jun", "june"), ("jul", "july"),
                ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"),
                ("nov", "november"), ("dec", "december"),
            )
        )
        for name in names
        if name
    }
    named_date = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3,9})[,]?\s+(20\d{2})\b")
    for match in named_date.finditer(text):
        month = month_names.get(match.group(2).lower())
        if month:
            try:
                parsed = date(int(match.group(3)), month, int(match.group(1)))
                if parsed <= date.today():
                    return parsed.isoformat()
            except ValueError:
                continue
    return None


def _labelled_amount(lines, pattern):
    for line in lines:
        if pattern.search(line):
            amount = _parse_money(line)
            if amount is not None:
                return amount
    return None


def _component_amount(lines, pattern, total_pattern):
    total = _labelled_amount(lines, total_pattern)
    if total is not None:
        return total
    amounts = [
        amount
        for line in lines
        if pattern.search(line)
        if (amount := _parse_money(line)) is not None
    ]
    return round(sum(amounts), 2) if amounts else None


def _tax_amount(lines):
    specific = _component_amount(
        lines,
        re.compile(r"\b(?:cgst|sgst|igst|vat)\b", re.I),
        re.compile(r"\b(?:total\s*tax|tax\s*total|gst\s*total)\b", re.I),
    )
    if specific is not None:
        return specific
    return _component_amount(
        lines,
        re.compile(r"\b(?:tax|gst)\b", re.I),
        re.compile(r"\b(?:total\s*tax|tax\s*total|gst\s*total)\b", re.I),
    )


def _extract_items(lines):
    items = []
    for index, line in enumerate(lines):
        if _EXCLUDED_ITEM_LABELS.search(line):
            continue
        values = list(_MONEY_RE.finditer(line))
        if not values:
            continue
        value = _parse_money(line)
        if value is None:
            continue
        name = line[:values[-1].start()].strip(" \t|:-")
        name = re.sub(r"\s{2,}", " ", name)
        name = re.sub(r"\b(?:qty|quantity|price|each|rate)\b", "", name, flags=re.I).strip()
        if (
            not re.search(r"[A-Za-z]", name)
            and index > 0
            and re.fullmatch(r"\s*(?:INR|Rs\.?|₹)?\s*[0-9][0-9,.]*\s*", line, re.I)
        ):
            previous = lines[index - 1]
            if not _EXCLUDED_ITEM_LABELS.search(previous) and not _MONEY_RE.search(previous):
                name = previous.strip()
        if len(name) < 2 or not re.search(r"[A-Za-z]", name):
            continue
        items.append({"name": name[:90], "amount": value})
        if len(items) == 30:
            break
    return items


def parse_receipt(text):
    """Extract receipt fields without guessing a total from an ordinary photo."""
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    normalized_text = "\n".join(lines)
    merchant = None
    merchant_exclusions = re.compile(
        r"\b(receipt|tax\s*invoice|invoice|bill\s*no|invoice\s*no|"
        r"gstin|date|time|phone|mobile|cashier|thank\s*you|www\.|"
        r"subtotal|sub\s*total|grand\s*total|total|amount\s*due)\b",
        re.I,
    )
    for line in lines[:8]:
        if (
            len(line) >= 2
            and re.search(r"[A-Za-z]", line)
            and not merchant_exclusions.search(line)
            and not _MONEY_RE.search(line)
        ):
            merchant = line[:100]
            break

    final_total = None
    for _, pattern in _TOTAL_PATTERNS:
        candidates = [
            amount for line in lines if pattern.search(line)
            if (amount := _parse_money(line)) is not None
        ]
        if candidates:
            final_total = candidates[-1]
            break

    subtotal = _labelled_amount(
        lines, re.compile(r"\bsub[\s-]*total\b|\bsubtotal\b", re.I)
    )
    tax = _tax_amount(lines)
    discount = _component_amount(
        lines,
        re.compile(r"\bdiscount\b|\bsavings\b", re.I),
        re.compile(r"\b(?:total\s*discount|discount\s*total)\b", re.I),
    )
    calculation = None
    if final_total is None and subtotal is not None:
        final_total = round(subtotal + (tax or 0) - (discount or 0), 2)
        if final_total > 0:
            calculation = "Calculated from the receipt subtotal, tax, and discount."
        else:
            final_total = None

    payment_method = None
    payment_patterns = (
        ("UPI", r"\bupi\b|google\s*pay|phonepe|paytm"),
        ("Card", r"\bcard\b|visa|mastercard|credit|debit"),
        ("Cash", r"\bcash\b"),
        ("Bank transfer", r"\b(?:bank|neft|imps|rtgs)\s*(?:transfer|payment)?\b"),
    )
    for method, pattern in payment_patterns:
        if re.search(pattern, normalized_text, re.I):
            payment_method = method
            break

    items = _extract_items(lines)
    if final_total is None and subtotal is None and items:
        final_total = round(sum(item["amount"] for item in items), 2)
        calculation = (
            f"Calculated from {len(items)} extracted item line(s); "
            "review for any receipt-level tax or discount."
        )
    description = ", ".join(item["name"] for item in items[:3]) or merchant or ""
    return {
        "merchant": merchant,
        "amount": final_total,
        "date": _receipt_date(normalized_text),
        "description": description[:250],
        "subtotal": subtotal,
        "tax": tax,
        "discount": discount,
        "calculation": calculation,
        "line_items": items,
        "payment_method": payment_method,
        "ocr_text": normalized_text[:8000],
        "amount_found": final_total is not None,
    }
