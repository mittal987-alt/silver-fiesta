from multiprocessing import connection
import sqlite3
from pathlib import Path

# Database location
DB_PATH = Path(__file__).resolve().parent / "documents.db"


# Create database and table
def create_database():

    connection = sqlite3.connect(DB_PATH)

    cursor = connection.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id INTEGER,
        action TEXT NOT NULL,
        details TEXT,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
""")

    connection.commit()
    connection.close()


# Insert document information
def save_document(
    filename,
    document_type,
    confidence,
    workflow,
    review_status
):

    connection = sqlite3.connect(DB_PATH)

    cursor = connection.cursor()

    cursor.execute("""
        INSERT INTO documents (
            filename,
            document_type,
            confidence,
            assigned_workflow,
            review_status
        )
        VALUES (?, ?, ?, ?, ?)
    """, (
        filename,
        document_type,
        confidence,
        workflow,
        review_status
    ))

    connection.commit()

    document_id = cursor.lastrowid

    connection.close()

    return document_id


# Retrieve all documents
def get_all_documents():

    connection = sqlite3.connect(DB_PATH)

    connection.row_factory = sqlite3.Row

    cursor = connection.cursor()

    cursor.execute("SELECT * FROM documents ORDER BY id DESC")

    documents = [dict(row) for row in cursor.fetchall()]

    connection.close()

    return documents
def get_pending_reviews():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    cursor = connection.cursor()

    cursor.execute("""
        SELECT * FROM documents
        WHERE review_status = 'Pending manual review'
        ORDER BY id DESC
    """)

    documents = [dict(row) for row in cursor.fetchall()]
    connection.close()
    return documents


def update_document_review(document_id, document_type, workflow, status):
    connection = sqlite3.connect(DB_PATH)
    cursor = connection.cursor()

    cursor.execute("""
        UPDATE documents
        SET document_type = ?,
            assigned_workflow = ?,
            review_status = ?
        WHERE id = ?
    """, (document_type, workflow, status, document_id))

    connection.commit()
    updated_rows = cursor.rowcount
    connection.close()

    return updated_rows

def add_audit_log(document_id, action, details):
    connection = sqlite3.connect(DB_PATH)
    cursor = connection.cursor()

    cursor.execute("""
        INSERT INTO audit_logs (document_id, action, details)
        VALUES (?, ?, ?)
    """, (document_id, action, details))

    connection.commit()
    connection.close()


def get_audit_logs():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    cursor = connection.cursor()

    cursor.execute("""
        SELECT * FROM audit_logs
        ORDER BY id DESC
    """)

    logs = [dict(row) for row in cursor.fetchall()]
    connection.close()
    return logs
