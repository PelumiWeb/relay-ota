CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    hash TEXT NOT NULL
);

CREATE TABLE apps (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    api_key_hash TEXT UNIQUE
);

CREATE TABLE channels (
    id INTEGER PRIMARY KEY,
    app_id INTEGER NOT NULL REFERENCES apps(id),
    name TEXT NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    UNIQUE (app_id, name)
);

CREATE TABLE assets (
    sha256 TEXT PRIMARY KEY,
    hash_b64url TEXT NOT NULL,
    content_type TEXT NOT NULL,
    file_extension TEXT,
    size INTEGER NOT NULL
);

CREATE TABLE updates (
    id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL,
    channel_id INTEGER NOT NULL REFERENCES channels(id),
    platform TEXT NOT NULL CHECK (platform IN ('ios', 'android')),
    runtime_version TEXT NOT NULL,
    launch_asset TEXT NOT NULL REFERENCES assets(sha256),
    message TEXT,
    expo_config TEXT,
    rolled_back_from TEXT REFERENCES updates(id),
    created_at TEXT NOT NULL
);
CREATE INDEX updates_lookup ON updates (channel_id, platform, runtime_version, created_at);
CREATE INDEX updates_group ON updates (group_id);

CREATE TABLE update_assets (
    update_id TEXT NOT NULL REFERENCES updates(id),
    asset_sha256 TEXT NOT NULL REFERENCES assets(sha256),
    PRIMARY KEY (update_id, asset_sha256)
);

CREATE TABLE checks (
    id INTEGER PRIMARY KEY,
    update_id TEXT NOT NULL REFERENCES updates(id),
    checked_at TEXT NOT NULL
);
CREATE INDEX checks_update ON checks (update_id);
