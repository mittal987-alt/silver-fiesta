from pypdf import PdfReader
from docx import Document
import os
import pytesseract
from pdf2image import convert_from_path

pytesseract.pytesseract.tesseract_cmd = r'C:\Program Files\Tesseract-OCR\tesseract.exe'

def extract_text(file_path):
    extension = os.path.splitext(file_path)[1].lower()

    if extension == ".pdf":
        reader = PdfReader(file_path)
        text = ""

        for page in reader.pages:
            text += page.extract_text() or ""

        # If normal extraction fails, use OCR
        if not text.strip():
            images = convert_from_path(file_path, poppler_path=r"C:\Program Files\poppler-26.09.0\Library\bin")

            for image in images:
                text += pytesseract.image_to_string(image)

        return text

    elif extension == ".docx":
        document = Document(file_path)
        text = ""

        for paragraph in document.paragraphs:
            text += paragraph.text + " "

        return text

    else:
        return ""

def classify_document(text):

    text = text.lower()

    if not text.strip():
        return "Unknown Document", 0

    scores = {
        "Invoice": 0,
        "Resume": 0,
        "Application Form": 0
    }

    invoice_keywords = [
        "invoice",
        "amount due",
        "invoice number",
        "total amount",
        "payment due"
    ]

    resume_keywords = [
        "resume",
        "work experience",
        "education",
        "skills",
        "professional experience"
    ]

    application_keywords = [
        "application",
        "applicant",
        "application form",
        "personal details"
    ]

    for keyword in invoice_keywords:
        if keyword in text:
            scores["Invoice"] += 1

    for keyword in resume_keywords:
        if keyword in text:
            scores["Resume"] += 1

    for keyword in application_keywords:
        if keyword in text:
            scores["Application Form"] += 1

    best_type = max(scores, key=scores.get)
    highest_score = scores[best_type]

    if highest_score == 0:
        return "Unknown Document"

    return best_type
