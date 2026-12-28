CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username VARCHAR(64) NOT NULL UNIQUE,
    display_name VARCHAR(120),
    password_hash VARCHAR(255) NOT NULL,
    is_admin BOOLEAN NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL,
    last_login_at DATETIME,
    totp_secret VARCHAR(64),
    totp_enabled BOOLEAN NOT NULL DEFAULT 0,
    totp_recovery_codes TEXT
);

CREATE TABLE IF NOT EXISTS user_sessions (
    token VARCHAR(64) NOT NULL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    created_at DATETIME NOT NULL,
    expires_at DATETIME NOT NULL,
    last_seen_at DATETIME,
    ip VARCHAR(64),
    user_agent VARCHAR(255),
    mfa_pending BOOLEAN NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_user_sessions_user_id ON user_sessions (user_id);
CREATE INDEX IF NOT EXISTS ix_user_sessions_expires_at ON user_sessions (expires_at);

CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    prefix VARCHAR(16) NOT NULL,
    name VARCHAR(120) NOT NULL,
    created_at DATETIME NOT NULL,
    last_used_at DATETIME
);
CREATE INDEX IF NOT EXISTS ix_api_tokens_user_id ON api_tokens (user_id);

CREATE TABLE IF NOT EXISTS login_events (
    id INTEGER PRIMARY KEY,
    username VARCHAR(64) NOT NULL,
    user_id INTEGER REFERENCES users (id) ON DELETE SET NULL,
    success BOOLEAN NOT NULL,
    reason VARCHAR(64),
    ip VARCHAR(64),
    user_agent VARCHAR(255),
    at DATETIME NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_login_events_username ON login_events (username);

CREATE TABLE IF NOT EXISTS uptime_hours (
    name VARCHAR(128) NOT NULL,
    hour DATETIME NOT NULL,
    up INTEGER NOT NULL,
    degraded INTEGER NOT NULL,
    down INTEGER NOT NULL,
    PRIMARY KEY (name, hour)
);
CREATE INDEX IF NOT EXISTS ix_uptime_hours_hour ON uptime_hours (hour);
-- Tapes' container was called music until December 2026.
UPDATE OR IGNORE uptime_hours SET name = 'tapes' WHERE name = 'music';

CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY,
    name VARCHAR(60) NOT NULL UNIQUE,
    key_hash VARCHAR(64) NOT NULL UNIQUE,
    created_at DATETIME NOT NULL,
    last_seen DATETIME,
    report TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_hours (
    device_id INTEGER NOT NULL REFERENCES devices (id) ON DELETE CASCADE,
    model VARCHAR(120) NOT NULL,
    hour DATETIME NOT NULL,
    calls INTEGER NOT NULL,
    input INTEGER NOT NULL,
    cached INTEGER NOT NULL,
    output INTEGER NOT NULL,
    PRIMARY KEY (device_id, model, hour)
);
CREATE INDEX IF NOT EXISTS ix_model_hours_hour ON model_hours (hour);

CREATE TABLE IF NOT EXISTS app_hours (
    app VARCHAR(60) NOT NULL,
    hour DATETIME NOT NULL,
    calls INTEGER NOT NULL,
    input INTEGER NOT NULL,
    cached INTEGER NOT NULL,
    output INTEGER NOT NULL,
    PRIMARY KEY (app, hour)
);
CREATE INDEX IF NOT EXISTS ix_app_hours_hour ON app_hours (hour);

CREATE TABLE IF NOT EXISTS tool_hours (
    app VARCHAR(60) NOT NULL,
    tool VARCHAR(80) NOT NULL,
    hour DATETIME NOT NULL,
    calls INTEGER NOT NULL,
    failed INTEGER NOT NULL,
    refused INTEGER NOT NULL,
    timed INTEGER NOT NULL,
    ms INTEGER NOT NULL,
    scheduled INTEGER NOT NULL,
    PRIMARY KEY (app, tool, hour)
);
CREATE INDEX IF NOT EXISTS ix_tool_hours_hour ON tool_hours (hour);

CREATE TABLE IF NOT EXISTS tool_failures (
    app VARCHAR(60) NOT NULL,
    tool VARCHAR(80) NOT NULL,
    hour DATETIME NOT NULL,
    reason VARCHAR(160) NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (app, tool, hour, reason)
);
CREATE INDEX IF NOT EXISTS ix_tool_failures_hour ON tool_failures (hour);

CREATE TABLE IF NOT EXISTS installed_apps (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    app VARCHAR(40) NOT NULL,
    version_code INTEGER NOT NULL,
    version_name VARCHAR(40) NOT NULL,
    seen_at DATETIME NOT NULL,
    UNIQUE (user_id, app)
);

-- Notifications: the stack's one key for the push services, the browsers that asked for them,
-- and what was sent.
CREATE TABLE IF NOT EXISTS push_key (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    private BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS push_subscriptions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    endpoint TEXT NOT NULL UNIQUE,
    subscription TEXT NOT NULL,
    user_agent VARCHAR(255),
    created_at DATETIME NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    app VARCHAR(60) NOT NULL,
    title VARCHAR(120) NOT NULL,
    body TEXT NOT NULL,
    url TEXT NOT NULL,
    sent_at DATETIME NOT NULL,
    reached INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_notifications_sent_at ON notifications (sent_at);
