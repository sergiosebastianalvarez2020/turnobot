CREATE UNIQUE INDEX conversation_sessions_business_identity ON conversation_sessions(business_id, id);
CREATE TABLE conversation_flow_state (
    business_id BIGINT NOT NULL,
    session_id BIGINT NOT NULL,
    intent TEXT NOT NULL CHECK (intent IN ('idle', 'book', 'availability', 'lookup', 'reschedule', 'cancel')),
    pending TEXT NOT NULL CHECK (pending IN ('idle', 'service', 'resource', 'date', 'slot', 'handoff', 'management')),
    service_id BIGINT,
    resource_id BIGINT,
    local_date TEXT,
    local_time TEXT,
    revision BIGINT NOT NULL CHECK (revision > 0),
    expires_at BIGINT NOT NULL,
    PRIMARY KEY (business_id, session_id),
    FOREIGN KEY (business_id, session_id) REFERENCES conversation_sessions(business_id, id) ON DELETE CASCADE
);
