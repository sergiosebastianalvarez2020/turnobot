CREATE UNIQUE INDEX conversation_sessions_business_identity ON conversation_sessions(business_id, id);
CREATE TABLE conversation_flow_state (
    business_id INTEGER NOT NULL,
    session_id INTEGER NOT NULL,
    intent TEXT NOT NULL CHECK (intent IN ('idle', 'book', 'availability', 'lookup', 'reschedule', 'cancel')),
    pending TEXT NOT NULL CHECK (pending IN ('idle', 'service', 'resource', 'date', 'slot', 'handoff', 'management')),
    service_id INTEGER,
    resource_id INTEGER,
    local_date TEXT,
    local_time TEXT,
    revision INTEGER NOT NULL CHECK (revision > 0),
    expires_at INTEGER NOT NULL,
    PRIMARY KEY (business_id, session_id),
    FOREIGN KEY (business_id, session_id) REFERENCES conversation_sessions(business_id, id) ON DELETE CASCADE
);
