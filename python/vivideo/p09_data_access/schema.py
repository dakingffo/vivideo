"""V1.4 SQLite 物理表结构与完整性约束定义。"""

SETTINGS_SCHEMA = '''
CREATE TABLE IF NOT EXISTS model_configs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    model TEXT NOT NULL,
    api_key TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS model_selections (
    space_id TEXT PRIMARY KEY,
    config_id TEXT NOT NULL REFERENCES model_configs(id) ON DELETE CASCADE
);
'''

SPACE_SCHEMA = '''
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '新对话',
    updated INTEGER NOT NULL,
    memory TEXT NOT NULL DEFAULT '',
    memory_version INTEGER NOT NULL DEFAULT 0 CHECK(memory_version >= 0),
    deleted INTEGER NOT NULL DEFAULT 0 CHECK(deleted IN (0, 1))
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS requests (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    message TEXT NOT NULL,
    personalized INTEGER NOT NULL CHECK(personalized IN (0, 1)),
    status TEXT NOT NULL CHECK(status IN ('pending', 'complete', 'failed', 'cancelled')),
    result TEXT,
    started REAL NOT NULL,
    UNIQUE(id, session_id)
);

CREATE TABLE IF NOT EXISTS request_attempts (
    request_id TEXT PRIMARY KEY REFERENCES requests(id) ON DELETE CASCADE,
    generation INTEGER NOT NULL CHECK(generation >= 1),
    need_version INTEGER NOT NULL CHECK(need_version >= 0)
);

CREATE TABLE IF NOT EXISTS cancelled_requests (
    id TEXT PRIMARY KEY REFERENCES requests(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS session_needs (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id),
    version INTEGER NOT NULL DEFAULT 0 CHECK(version >= 0),
    conditions TEXT NOT NULL DEFAULT '{}',
    pending_question TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS need_revisions (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    version INTEGER NOT NULL CHECK(version >= 1),
    request_id TEXT NOT NULL,
    conditions TEXT NOT NULL,
    pending_question TEXT NOT NULL,
    evidence TEXT NOT NULL,
    created INTEGER NOT NULL,
    PRIMARY KEY(session_id, version),
    FOREIGN KEY(request_id, session_id) REFERENCES requests(id, session_id)
);

CREATE TABLE IF NOT EXISTS trait_proposals (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    request_id TEXT NOT NULL,
    text TEXT NOT NULL,
    evidence TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'confirmed', 'ignored', 'merged')),
    resolved_trait_id TEXT REFERENCES space_traits(id) ON DELETE SET NULL,
    generation INTEGER NOT NULL DEFAULT 1 CHECK(generation >= 1),
    FOREIGN KEY(request_id, session_id) REFERENCES requests(id, session_id)
);

CREATE TABLE IF NOT EXISTS space_traits (
    id TEXT PRIMARY KEY,
    text TEXT UNIQUE NOT NULL,
    source_kind TEXT NOT NULL DEFAULT 'manual' CHECK(source_kind IN ('manual', 'dialogue')),
    source_proposal TEXT UNIQUE REFERENCES trait_proposals(id) ON DELETE SET NULL,
    created INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    url TEXT UNIQUE NOT NULL,
    query TEXT NOT NULL DEFAULT '',
    created INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS media_assets (
    video_id TEXT PRIMARY KEY REFERENCES videos(id),
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'missing' CHECK(state IN ('missing', 'queued', 'downloading', 'processing', 'ready', 'failed', 'evicted')),
    relative_path TEXT,
    thumbnail_path TEXT,
    subtitle_path TEXT,
    duration REAL NOT NULL DEFAULT 0,
    bytes INTEGER NOT NULL DEFAULT 0 CHECK(bytes >= 0),
    pinned INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0, 1)),
    last_access REAL NOT NULL DEFAULT 0,
    playback_until REAL NOT NULL DEFAULT 0,
    metadata TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS preparations (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    request_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    phase TEXT NOT NULL CHECK(phase IN ('clarifying', 'recommending')),
    topic TEXT NOT NULL,
    queries TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft', 'active', 'obsolete', 'completed', 'failed')),
    error TEXT NOT NULL DEFAULT '',
    conditions TEXT NOT NULL DEFAULT '{}',
    generation INTEGER NOT NULL DEFAULT 1 CHECK(generation >= 1),
    expected_need_version INTEGER NOT NULL DEFAULT 0 CHECK(expected_need_version >= 0),
    need_version INTEGER,
    created REAL NOT NULL,
    UNIQUE(id, request_id),
    UNIQUE(session_id, revision),
    FOREIGN KEY(request_id, session_id) REFERENCES requests(id, session_id)
);

CREATE TABLE IF NOT EXISTS plan_candidates (
    plan_id TEXT NOT NULL REFERENCES preparations(id) ON DELETE CASCADE,
    video_id TEXT NOT NULL REFERENCES videos(id),
    PRIMARY KEY(plan_id, video_id)
);

CREATE TABLE IF NOT EXISTS pending_recommendations (
    plan_id TEXT NOT NULL,
    request_id TEXT NOT NULL REFERENCES requests(id),
    video_id TEXT NOT NULL REFERENCES videos(id),
    rank INTEGER NOT NULL CHECK(rank BETWEEN 1 AND 3),
    reason TEXT NOT NULL,
    facts TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY(plan_id, request_id, video_id),
    UNIQUE(request_id, rank),
    FOREIGN KEY(plan_id, request_id) REFERENCES preparations(id, request_id)
);

CREATE TABLE IF NOT EXISTS download_jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    target TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    priority INTEGER NOT NULL DEFAULT 0,
    manual INTEGER NOT NULL DEFAULT 0 CHECK(manual IN (0, 1)),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 3),
    owner TEXT,
    lease_until REAL NOT NULL DEFAULT 0,
    not_before REAL NOT NULL DEFAULT 0,
    reserved INTEGER NOT NULL DEFAULT 0 CHECK(reserved >= 0),
    progress REAL NOT NULL DEFAULT 0 CHECK(progress >= 0 AND progress <= 1),
    error TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    updated REAL NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS active_media_job
    ON download_jobs(kind, target)
    WHERE status IN ('queued', 'running');

CREATE TABLE IF NOT EXISTS media_settings (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    quota_bytes INTEGER NOT NULL CHECK(quota_bytes > 0)
);

CREATE TABLE IF NOT EXISTS video_feedback (
    video_id TEXT PRIMARY KEY REFERENCES videos(id),
    kind TEXT NOT NULL CHECK(kind IN ('like', 'dislike')),
    source_session_id TEXT REFERENCES sessions(id),
    updated INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback_events (
    id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL REFERENCES videos(id),
    kind TEXT NOT NULL CHECK(kind IN ('like', 'dislike', 'clear')),
    session_id TEXT REFERENCES sessions(id),
    created INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS watch_events (
    id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL REFERENCES videos(id),
    session_id TEXT REFERENCES sessions(id),
    watched_seconds REAL NOT NULL CHECK(watched_seconds > 0),
    duration_seconds REAL NOT NULL CHECK(duration_seconds > 0),
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS recommendation_evidence (
    request_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    need_version INTEGER NOT NULL CHECK(need_version >= 0),
    conditions TEXT NOT NULL,
    context TEXT NOT NULL,
    observations TEXT NOT NULL DEFAULT '[]',
    created INTEGER NOT NULL,
    FOREIGN KEY(request_id, session_id) REFERENCES requests(id, session_id)
);

CREATE TABLE IF NOT EXISTS recommendation_items (
    request_id TEXT NOT NULL REFERENCES recommendation_evidence(request_id) ON DELETE CASCADE,
    video_id TEXT NOT NULL REFERENCES videos(id),
    rank INTEGER NOT NULL CHECK(rank BETWEEN 1 AND 3),
    facts TEXT NOT NULL,
    created INTEGER NOT NULL,
    PRIMARY KEY(request_id, video_id),
    UNIQUE(request_id, rank)
);

CREATE TABLE IF NOT EXISTS collections (
    video_id TEXT PRIMARY KEY REFERENCES videos(id),
    created INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_updated ON sessions(deleted, updated DESC);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE INDEX IF NOT EXISTS idx_feedback_updated ON video_feedback(updated DESC);
CREATE INDEX IF NOT EXISTS idx_evidence_session ON recommendation_evidence(session_id, created);
CREATE INDEX IF NOT EXISTS idx_collections_created ON collections(created DESC, video_id DESC);
CREATE INDEX IF NOT EXISTS idx_download_jobs_created ON download_jobs(created DESC, id DESC);
'''
