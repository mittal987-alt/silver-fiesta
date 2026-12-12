-- =====================================================================
-- schema.sql  -  Intelligent Document Classification & Routing System
-- Database: PostgreSQL (database name: doc_routing)
-- Safe to run more than once: it never drops tables or deletes data.
-- Run it in pgAdmin: Query Tool on doc_routing -> paste -> F5.
-- =====================================================================

-- ---------- 1. TABLES ------------------------------------------------

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    full_name     TEXT        NOT NULL,
    email         TEXT        NOT NULL UNIQUE,
    password_hash TEXT        NOT NULL,
    role          TEXT        NOT NULL DEFAULT 'user'
                  CHECK (role IN ('user', 'reviewer', 'admin')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS documents (
    id                INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id           INTEGER     REFERENCES users(id),   -- optional: backend has no login yet
    original_filename TEXT        NOT NULL,
    stored_path       TEXT        NOT NULL,
    file_type         TEXT        NOT NULL,
    file_size_bytes   BIGINT,
    extracted_text    TEXT,
    uploaded_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- If documents was created earlier with user_id NOT NULL, this relaxes it:
ALTER TABLE documents ALTER COLUMN user_id DROP NOT NULL;

CREATE TABLE IF NOT EXISTS classifications (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id     INTEGER      NOT NULL REFERENCES documents(id),
    predicted_label TEXT         NOT NULL,
    confidence      NUMERIC(5,4) CHECK (confidence >= 0 AND confidence <= 1),
    method          TEXT,
    classified_at   TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS extracted_fields (
    id           INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id  INTEGER     NOT NULL REFERENCES documents(id),
    fields       JSONB       NOT NULL,
    extracted_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS workflows (
    id             INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name           TEXT    NOT NULL UNIQUE,
    document_label TEXT    NOT NULL UNIQUE,
    department     TEXT    NOT NULL,
    is_active      BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS workflow_executions (
    id          INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id INTEGER     NOT NULL REFERENCES documents(id),
    workflow_id INTEGER     NOT NULL REFERENCES workflows(id),
    status      TEXT        NOT NULL DEFAULT 'started'
                CHECK (status IN ('started', 'completed', 'failed')),
    details     JSONB,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS review_records (
    id                INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id       INTEGER     NOT NULL REFERENCES documents(id),
    classification_id INTEGER     NOT NULL REFERENCES classifications(id),
    reason            TEXT        NOT NULL,
    status            TEXT        NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'approved', 'corrected', 'rejected')),
    reviewer_id       INTEGER     REFERENCES users(id),
    corrected_label   TEXT,
    comments          TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_at       TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id          INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     INTEGER     REFERENCES users(id),
    action      TEXT        NOT NULL,
    entity_type TEXT        NOT NULL,
    entity_id   INTEGER,
    details     JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- 2. INDEXES (speed up lookups) ----------------------------

CREATE INDEX IF NOT EXISTS idx_documents_user   ON documents(user_id);
CREATE INDEX IF NOT EXISTS idx_class_document   ON classifications(document_id);
CREATE INDEX IF NOT EXISTS idx_review_status    ON review_records(status);
CREATE INDEX IF NOT EXISTS idx_review_document  ON review_records(document_id);
CREATE INDEX IF NOT EXISTS idx_exec_document    ON workflow_executions(document_id);
CREATE INDEX IF NOT EXISTS idx_audit_entity     ON audit_logs(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_audit_created    ON audit_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_fields_gin       ON extracted_fields USING GIN (fields);

-- ---------- 3. AUDIT TRIGGERS ----------------------------------------

-- 3a. audit_logs is append-only (no UPDATE / DELETE)
CREATE OR REPLACE FUNCTION audit_block_changes() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only: updates and deletes are not allowed';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_append_only ON audit_logs;
CREATE TRIGGER trg_audit_append_only
BEFORE UPDATE OR DELETE ON audit_logs
FOR EACH ROW EXECUTE FUNCTION audit_block_changes();

-- 3b. log every document upload
CREATE OR REPLACE FUNCTION audit_document_upload() RETURNS trigger AS $$
BEGIN
    INSERT INTO audit_logs (user_id, action, entity_type, entity_id, details)
    VALUES (NEW.user_id, 'document_uploaded', 'document', NEW.id,
            jsonb_build_object('filename', NEW.original_filename,
                               'file_type', NEW.file_type));
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_document_upload ON documents;
CREATE TRIGGER trg_audit_document_upload
AFTER INSERT ON documents
FOR EACH ROW EXECUTE FUNCTION audit_document_upload();

-- 3c. log every classification
CREATE OR REPLACE FUNCTION audit_classification() RETURNS trigger AS $$
BEGIN
    INSERT INTO audit_logs (action, entity_type, entity_id, details)
    VALUES ('document_classified', 'classification', NEW.id,
            jsonb_build_object('document_id', NEW.document_id,
                               'label', NEW.predicted_label,
                               'confidence', NEW.confidence,
                               'method', NEW.method));
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_classification ON classifications;
CREATE TRIGGER trg_audit_classification
AFTER INSERT ON classifications
FOR EACH ROW EXECUTE FUNCTION audit_classification();

-- 3d. log review decisions (only when the status really changes)
CREATE OR REPLACE FUNCTION audit_review_change() RETURNS trigger AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO audit_logs (user_id, action, entity_type, entity_id, details)
        VALUES (NEW.reviewer_id, 'review_' || NEW.status, 'review_record', NEW.id,
                jsonb_build_object('document_id', NEW.document_id,
                                   'old_status', OLD.status,
                                   'corrected_label', NEW.corrected_label));
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_audit_review_change ON review_records;
CREATE TRIGGER trg_audit_review_change
AFTER UPDATE ON review_records
FOR EACH ROW EXECUTE FUNCTION audit_review_change();

-- ---------- 4. VIEWS -------------------------------------------------

-- One row per document with its latest classification, workflow and review status
DROP VIEW IF EXISTS documents_overview;
CREATE VIEW documents_overview AS
SELECT d.id,
       d.original_filename                          AS filename,
       COALESCE(r.corrected_label, c.predicted_label) AS document_type,
       c.confidence,
       COALESCE(w.department, 'Manual Review')      AS assigned_workflow,
       CASE r.status
            WHEN 'pending'   THEN 'Pending manual review'
            WHEN 'approved'  THEN 'Approved'
            WHEN 'corrected' THEN 'Approved'
            WHEN 'rejected'  THEN 'Rejected'
            ELSE 'Not required'
       END                                          AS review_status,
       d.uploaded_at
FROM documents d
LEFT JOIN LATERAL (SELECT * FROM classifications cl
                   WHERE cl.document_id = d.id
                   ORDER BY cl.id DESC LIMIT 1) c ON TRUE
LEFT JOIN LATERAL (SELECT * FROM review_records rr
                   WHERE rr.document_id = d.id
                   ORDER BY rr.id DESC LIMIT 1) r ON TRUE
LEFT JOIN LATERAL (SELECT wf.department
                   FROM workflow_executions we
                   JOIN workflows wf ON wf.id = we.workflow_id
                   WHERE we.document_id = d.id
                   ORDER BY we.id DESC LIMIT 1) w ON TRUE;

DROP VIEW IF EXISTS pending_reviews;
CREATE VIEW pending_reviews AS
SELECT r.id AS review_id, d.id AS document_id, d.original_filename AS filename,
       c.predicted_label, c.confidence, r.reason, r.created_at
FROM review_records r
JOIN documents d       ON d.id = r.document_id
JOIN classifications c ON c.id = r.classification_id
WHERE r.status = 'pending';

-- ---------- 5. STARTER DATA ------------------------------------------
-- Only "Finance Department" and "Manual Review" come from router.py.
-- The other departments are PLACEHOLDERS: rename them when the team decides.

INSERT INTO workflows (name, document_label, department) VALUES
 ('Invoice workflow',        'invoice',        'Finance Department'),
 ('Contract workflow',       'contract',       'Legal Department'),
 ('Support ticket workflow', 'support_ticket', 'Support Department'),
 ('ID proof workflow',       'id_proof',       'Verification Department'),
 ('Manual review',           'other',          'Manual Review')
ON CONFLICT DO NOTHING;
