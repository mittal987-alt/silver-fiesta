import uuid
from database import (
    add_audit_log,
    create_database,
    get_audit_logs,
    save_document,
    get_all_documents,
    get_pending_reviews,
    update_document_review,
    add_audit_log,
    get_audit_logs
)
from pydantic import BaseModel
from fastapi import FastAPI, UploadFile, File, HTTPException
from pathlib import Path
import shutil

from Classifier import extract_text, classify_document
from router import route_document
from metadata import extract_invoice_metadata
from review import add_to_review_queue

app = FastAPI(title="Document Classification Backend")
@app.on_event("startup")
def startup():
    create_database()

# Create uploads directory
UPLOAD_DIR = Path(__file__).resolve().parent.parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)


@app.get("/")
def home():
    return {
        "message": "Document Classification Backend is running!"
    }

@app.post("/upload")
async def upload_document(file: UploadFile = File(...)):

        # Check filename
    if not file.filename:
        raise HTTPException(
            status_code=400,
            detail="No file selected"
        )

    # Allow only PDF and DOCX
    allowed_extensions = [".pdf", ".docx"]
    extension = Path(file.filename).suffix.lower()

    if extension not in allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail="Only PDF and DOCX files are allowed"
        )

    original_filename = Path(file.filename).name
    filename = f"{uuid.uuid4().hex}_{original_filename}"
    file_path = UPLOAD_DIR / filename

    try:
        # Save uploaded document with a 5 MB limit
        MAX_FILE_SIZE = 5 * 1024 * 1024
        file_size = 0

        with open(file_path, "wb") as buffer:
            while chunk := await file.read(1024 * 1024):
                file_size += len(chunk)

                if file_size > MAX_FILE_SIZE:
                    file_path.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail="File size cannot exceed 5 MB"
                    )

                buffer.write(chunk)
        # Check if uploaded file is empty
        if file_size == 0:
            file_path.unlink(missing_ok=True)

            raise HTTPException(
                status_code=400,
                detail="Uploaded file is empty"
            )

        # Extract text
        try:
            extracted_text = extract_text(str(file_path))
            if not extracted_text.strip():
                raise HTTPException(
                    status_code=400,
                    detail="Could not extract text from the document"
                )

        except HTTPException:
            raise

        except Exception:
            file_path.unlink(missing_ok=True)

            raise HTTPException(
                status_code=400,
                detail="Invalid or corrupted document"
            )

        # Classify document
        document_type, confidence = classify_document(extracted_text)

        # Default values
        review_status = "Not required"
        metadata = {}

        # Check classification confidence
        if document_type == "Unknown Document" or confidence < 0.6:

            add_to_review_queue(filename, document_type)

            workflow = "Manual Review"
            review_status = "Pending manual review"

        else:

            workflow = route_document(document_type)

            if document_type == "Invoice":
                metadata = extract_invoice_metadata(extracted_text)

        # Save ALL documents in SQLite
        document_id = save_document(
            filename,
            document_type,
            confidence,
            workflow,
            review_status
        )

        add_audit_log(
            document_id,
            "Document Uploaded",
            f"File: {filename}"
        )

        add_audit_log(
            document_id,
            "Document Classified",
            f"Type: {document_type}, Confidence: {confidence}"
        )

        add_audit_log(
            document_id,
            "Document Routed",
            f"Workflow: {workflow}"
        )

        return {
            "message": "Document uploaded successfully!",
            "document_id": document_id,
            "filename": filename,
            "document_type": document_type,
            "confidence": confidence,
            "assigned_workflow": workflow,
            "metadata": metadata,
            "review_status": review_status
        }


    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=str(e)
        )

    finally:
        await file.close()

@app.get("/health")
def health_check():
    return {"status": "healthy"}

@app.get("/documents")
def get_documents():

    documents = get_all_documents()

    return {
        "total_documents": len(documents),
        "documents": documents
    }

# Request body for approving a document
class ApprovalRequest(BaseModel):
    document_type: str


# View pending documents
@app.get("/review-queue")
def view_review_queue():
    documents = get_pending_reviews()

    return {
        "total_pending": len(documents),
        "documents": documents
    }


# Approve a document
@app.post("/review/{document_id}/approve")
def approve_document(document_id: int, request: ApprovalRequest):

    allowed_types = ["Invoice", "Resume", "Application Form"]

    if request.document_type not in allowed_types:
        raise HTTPException(
            status_code=400,
            detail="Invalid document type"
        )

    documents = get_all_documents()
    document = next(
        (doc for doc in documents if doc["id"] == document_id),
        None
    )

    if document is None:
        raise HTTPException(
            status_code=404,
            detail="Document not found"
        )

    workflow = route_document(request.document_type)

    update_document_review(
        document_id,
        request.document_type,
        workflow,
        "Approved"
    )

    return {
        "message": "Document approved successfully",
        "document_id": document_id,
        "document_type": request.document_type,
        "assigned_workflow": workflow
    }

# Reject a document
@app.post("/review/{document_id}/reject")
def reject_document(document_id: int):

    documents = get_all_documents()
    document = next(
        (doc for doc in documents if doc["id"] == document_id),
        None
    )

    if document is None:
        raise HTTPException(
            status_code=404,
            detail="Document not found"
        )

    update_document_review(
        document_id,
        document["document_type"],
        document["assigned_workflow"],
        "Rejected"
    )

    add_audit_log(
    document_id,
    "Document Rejected",
    f"Rejected as: {request.document_type}"
    )

    return {
        "message": "Document rejected successfully",
        "document_id": document_id
    }

@app.get("/audit-logs")
def view_audit_logs():
    logs = get_audit_logs()

    return {
        "total_logs": len(logs),
        "logs": logs
    }