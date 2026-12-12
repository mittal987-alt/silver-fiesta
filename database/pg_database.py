"""
pg_database.py  -  PostgreSQL data layer for the Document Classification project.

Run schema.sql in pgAdmin FIRST (it creates the tables, triggers and views).
This file only talks to those tables.

Settings are read from environment variables (never write the password in code):
    DB_PASSWORD  (required)
    DB_HOST      (default: localhost)
    DB_PORT      (default: 5432)
    DB_NAME      (default: doc_routing)
    DB_USER      (default: postgres)

Driver: uses psycopg2 if it can be imported, otherwise the pure-Python pg8000.
"""
import json
import os
from contextlib import contextmanager
from pathlib import Path

# ---------------------------------------------------------------- driver
try:
    import psycopg2 as _driver          # fast, but compiled (may be blocked on Windows)
    _DRIVER_NAME = "psycopg2"
except ImportError:
    import pg8000.dbapi as _driver      # pure Python fallback
    _DRIVER_NAME = "pg8000"


def _connect():
    """Open a new connection to PostgreSQL using environment variables."""
    password = os.environ.get("DB_PASSWORD")
    if not password:
        raise RuntimeError(
            "DB_PASSWORD is not set. In PowerShell run:  $env:DB_PASSWORD='your_password'"
        )
    host = os.environ.get("DB_HOST", "localhost")
    port = int(os.environ.get("DB_PORT", "5432"))
    name = os.environ.get("DB_NAME", "doc_routing")
    user = os.environ.get("DB_USER", "postgres")

    if _DRIVER_NAME == "psycopg2":
        return _driver.connect(host=host, port=port, dbname=name, user=user, password=password)
    return _driver.connect(host=host, port=port, database=name, user=user, password=password)


@contextmanager
def _transaction():
    """
    Give the caller a cursor. If everything inside the 'with' block succeeds the
    changes are committed; if any error happens they are rolled back, so we
    never end up with half-saved data.
    """
    connection = _connect()
    try:
        cursor = connection.cursor()
        yield cursor
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _rows_as_dicts(cursor):
    """Turn the rows of the last SELECT into a list of {column_name: value}."""
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


# ---------------------------------------------------------------- setup
_REQUIRED = [
    "users", "documents", "classifications", "extracted_fields", "workflows",
    "workflow_executions", "review_records", "audit_logs",
    "documents_overview", "pending_reviews",
]


def create_database():
    """
    Same name as the old function, but it does not create tables (schema.sql does).
    It checks that the connection works and that every required table/view exists.
    """
    with _transaction() as cursor:
        cursor.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        )
        existing = {row[0] for row in cursor.fetchall()}
    missing = [name for name in _REQUIRED if name not in existing]
    if missing:
        raise RuntimeError(f"Missing in database: {missing}. Run schema.sql in pgAdmin first.")


# ---------------------------------------------------------------- helpers
def _check_confidence(confidence):
    """Confidence must be empty or a number between 0 and 1."""
    if confidence is None:
        return None
    value = float(confidence)
    if not 0 <= value <= 1:
        raise ValueError(f"confidence must be between 0 and 1, got {confidence}")
    return value


def _start_workflow(cursor, document_id, department):
    """Record that a document entered a department's workflow. Returns the workflow id or None."""
    cursor.execute(
        "SELECT id FROM workflows WHERE department = %s AND is_active LIMIT 1",
        (department,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    cursor.execute(
        "INSERT INTO workflow_executions (document_id, workflow_id) VALUES (%s, %s)",
        (document_id, row[0]),
    )
    return row[0]


# ---------------------------------------------------------------- documents
def save_document(filename, document_type, confidence, workflow, review_status,
                  extracted_text=None, file_size_bytes=None, method="keyword"):
    """
    Save one uploaded document with its classification, workflow and (if needed)
    a pending human-review record. Everything happens in ONE transaction.
    Returns the new document id.
    The upload and classification audit entries are written by database triggers.
    """
    confidence = _check_confidence(confidence)
    file_type = Path(filename).suffix.lstrip(".").lower() or "unknown"

    with _transaction() as cursor:
        cursor.execute(
            """
            INSERT INTO documents (original_filename, stored_path, file_type,
                                   file_size_bytes, extracted_text)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id
            """,
            (filename, filename, file_type, file_size_bytes, extracted_text),
        )
        document_id = cursor.fetchone()[0]

        cursor.execute(
            """
            INSERT INTO classifications (document_id, predicted_label, confidence, method)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (document_id, document_type, confidence, method),
        )
        classification_id = cursor.fetchone()[0]

        _start_workflow(cursor, document_id, workflow)

        if review_status == "Pending manual review":
            cursor.execute(
                """
                INSERT INTO review_records (document_id, classification_id, reason)
                VALUES (%s, %s, %s)
                """,
                (document_id, classification_id, "Low confidence or unknown document type"),
            )
    return document_id


def get_all_documents():
    """All documents, newest first, with latest type, workflow and review status."""
    with _transaction() as cursor:
        cursor.execute("SELECT * FROM documents_overview ORDER BY id DESC")
        return _rows_as_dicts(cursor)


def get_pending_reviews():
    """Documents waiting for a human decision."""
    with _transaction() as cursor:
        cursor.execute("SELECT * FROM pending_reviews ORDER BY review_id DESC")
        return _rows_as_dicts(cursor)


def update_document_review(document_id, document_type, workflow, status):
    """
    Record a reviewer's decision on the pending review of a document.
    status: "Approved" or "Rejected". Returns the number of review rows updated
    (0 means this document has no pending review).
    If the reviewer chose a different type than predicted, it is stored as 'corrected'.
    """
    if status not in ("Approved", "Rejected"):
        raise ValueError("status must be 'Approved' or 'Rejected'")

    with _transaction() as cursor:
        cursor.execute(
            """
            SELECT r.id, c.predicted_label
            FROM review_records r
            JOIN classifications c ON c.id = r.classification_id
            WHERE r.document_id = %s AND r.status = 'pending'
            ORDER BY r.id DESC LIMIT 1
            """,
            (document_id,),
        )
        row = cursor.fetchone()
        if row is None:
            return 0
        review_id, predicted_label = row

        if status == "Rejected":
            new_status, corrected_label = "rejected", None
        elif document_type == predicted_label:
            new_status, corrected_label = "approved", None
        else:
            new_status, corrected_label = "corrected", document_type

        cursor.execute(
            """
            UPDATE review_records
            SET status = %s, corrected_label = %s, reviewed_at = now()
            WHERE id = %s
            """,
            (new_status, corrected_label, review_id),
        )
        if new_status != "rejected" and workflow:
            _start_workflow(cursor, document_id, workflow)
        return cursor.rowcount


# ---------------------------------------------------------------- extracted fields
def save_extracted_fields(document_id, fields):
    """Store the extracted fields (a Python dict) as JSONB. Returns the new row id."""
    if not isinstance(fields, dict):
        raise ValueError("fields must be a dict")
    with _transaction() as cursor:
        cursor.execute(
            "INSERT INTO extracted_fields (document_id, fields) VALUES (%s, %s::jsonb) RETURNING id",
            (document_id, json.dumps(fields)),
        )
        return cursor.fetchone()[0]


def get_extracted_fields(document_id):
    """Latest extracted fields of a document as a dict, or None."""
    with _transaction() as cursor:
        cursor.execute(
            "SELECT fields FROM extracted_fields WHERE document_id = %s ORDER BY id DESC LIMIT 1",
            (document_id,),
        )
        row = cursor.fetchone()
    if row is None:
        return None
    return row[0] if isinstance(row[0], dict) else json.loads(row[0])


# ---------------------------------------------------------------- audit log
def add_audit_log(document_id, action, details):
    """
    Add an extra audit entry for a document (e.g. "Document Routed").
    Uploads, classifications and review decisions are already logged by triggers.
    """
    with _transaction() as cursor:
        cursor.execute(
            """
            INSERT INTO audit_logs (action, entity_type, entity_id, details)
            VALUES (%s, 'document', %s, %s::jsonb)
            """,
            (action, document_id, json.dumps({"message": details})),
        )


def get_audit_logs(limit=100):
    """Most recent audit entries first."""
    with _transaction() as cursor:
        cursor.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT %s", (limit,))
        return _rows_as_dicts(cursor)
