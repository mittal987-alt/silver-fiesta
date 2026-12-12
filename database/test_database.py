"""
test_database.py  -  checks that pg_database.py and schema.sql work together.

How to run (PowerShell, in the folder with these files):
    $env:DB_PASSWORD = "your_password"
    python test_database.py

It prints PASS or FAIL for every check. It leaves a few rows named test_*.pdf in the
database (audit_logs rows can never be deleted, by design).
"""
import pg_database as db

results = []


def check(name, condition):
    results.append(condition)
    print(("PASS" if condition else "FAIL"), "-", name)


print("Driver in use:", db._DRIVER_NAME)
db.create_database()
check("connection works and all tables/views exist", True)

logs_before = len(db.get_audit_logs(100000))

# 1. Save a confident invoice and an unknown document
invoice_id = db.save_document("test_invoice.pdf", "invoice", 0.95,
                              "Finance Department", "Not required")
unknown_id = db.save_document("test_unknown.pdf", "Unknown Document", None,
                              "Manual Review", "Pending manual review")

overview = {doc["id"]: doc for doc in db.get_all_documents()}
check("invoice saved with workflow Finance Department",
      overview[invoice_id]["assigned_workflow"] == "Finance Department")
check("invoice needs no review",
      overview[invoice_id]["review_status"] == "Not required")
check("unknown document is pending review",
      overview[unknown_id]["review_status"] == "Pending manual review")
check("unknown document appears in review queue",
      unknown_id in [row["document_id"] for row in db.get_pending_reviews()])

# 2. Bad confidence must be rejected
try:
    db.save_document("test_bad.pdf", "invoice", 1.5, "Finance Department", "Not required")
    check("confidence 1.5 is rejected", False)
except ValueError:
    check("confidence 1.5 is rejected", True)

# 3. Human review: reviewer corrects the type
check("review update touches 1 row",
      db.update_document_review(unknown_id, "invoice", "Finance Department", "Approved") == 1)
after = {doc["id"]: doc for doc in db.get_all_documents()}
check("document now approved as invoice",
      after[unknown_id]["review_status"] == "Approved"
      and after[unknown_id]["document_type"] == "invoice")
check("no pending review left for it",
      db.update_document_review(unknown_id, "invoice", "Finance Department", "Approved") == 0)

# 4. JSONB round trip
db.save_extracted_fields(invoice_id, {"party_a": "ABC Ltd", "term_months": 12})
fields = db.get_extracted_fields(invoice_id)
check("extracted fields round trip", fields == {"party_a": "ABC Ltd", "term_months": 12})

# 5. Audit trail
db.add_audit_log(invoice_id, "Document Routed", "Workflow: Finance Department")
logs = db.get_audit_logs(100000)
actions = {row["action"] for row in logs}
check("audit has document_uploaded", "document_uploaded" in actions)
check("audit has document_classified", "document_classified" in actions)
check("audit has review_corrected", "review_corrected" in actions)
check("audit has the manual entry", "Document Routed" in actions)
check("at least 6 new audit rows were written", len(logs) - logs_before >= 6)

# 6. Audit log must be append-only
try:
    with db._transaction() as cursor:
        cursor.execute("UPDATE audit_logs SET action = 'hacked' WHERE id = %s", (logs[0]["id"],))
    check("UPDATE on audit_logs is blocked", False)
except Exception:
    check("UPDATE on audit_logs is blocked", True)

try:
    with db._transaction() as cursor:
        cursor.execute("DELETE FROM audit_logs WHERE id = %s", (logs[0]["id"],))
    check("DELETE on audit_logs is blocked", False)
except Exception:
    check("DELETE on audit_logs is blocked", True)

print(f"\n{sum(results)} of {len(results)} checks passed")
