import re


def extract_invoice_metadata(text):

    metadata = {}

    # Extract invoice number
    invoice_number = re.search(
        r"invoice\s*(?:number|no|#)?\s*[:\-]?\s*([A-Z0-9\-]+)",
        text,
        re.IGNORECASE
    )

    # Extract date
    invoice_date = re.search(
        r"\b\d{2}[-/]\d{2}[-/]\d{4}\b",
        text
    )

    # Extract total amount
    amount = re.search(
        r"(?:total|amount due)\s*[:\-]?\s*(?:₹|Rs\.?|INR)?\s*([\d,]+\.?\d*)",
        text,
        re.IGNORECASE
    )

    metadata["invoice_number"] = (
        invoice_number.group(1) if invoice_number else None
    )

    metadata["invoice_date"] = (
        invoice_date.group(0) if invoice_date else None
    )

    metadata["total_amount"] = (
        amount.group(1) if amount else None
    )

    return metadata
