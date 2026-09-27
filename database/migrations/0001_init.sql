-- Vidu S2 AI 助手 · 初始化迁移（PostgreSQL 16，对应 app/models.py）
-- 本地默认 SQLite（init_db 自动建表）；生产使用本文件由 migra / alembic 执行。

CREATE TABLE IF NOT EXISTS users (
    id          SERIAL PRIMARY KEY,
    name       VARCHAR(128) DEFAULT 'Guest',
    avatar     VARCHAR(512),
    language   VARCHAR(16)  DEFAULT 'zh-CN',
    timezone   VARCHAR(64)  DEFAULT 'Asia/Shanghai',
    created_at TIMESTAMPTZ  DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sessions (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER REFERENCES users(id),
    vidu_session_id VARCHAR(128),
    agent_id        VARCHAR(64) DEFAULT 'default',
    status          VARCHAR(32) DEFAULT 'active',
    created_at      TIMESTAMPTZ  DEFAULT now(),
    ended_at       TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS messages (
    id           SERIAL PRIMARY KEY,
    session_id   INTEGER REFERENCES sessions(id),
    role         VARCHAR(32),
    content      TEXT DEFAULT '',
    content_type VARCHAR(32) DEFAULT 'text',
    created_at   TIMESTAMPTZ  DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tasks (
    id           SERIAL PRIMARY KEY,
    user_id      INTEGER REFERENCES users(id),
    title        VARCHAR(256) DEFAULT '',
    status       VARCHAR(32) DEFAULT 'pending',
    input        TEXT,
    result       TEXT,
    created_at   TIMESTAMPTZ  DEFAULT now(),
    completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS tool_calls (
    id         SERIAL PRIMARY KEY,
    task_id    INTEGER REFERENCES tasks(id),
    tool_name  VARCHAR(64),
    arguments  TEXT DEFAULT '{}',
    result     TEXT,
    status     VARCHAR(32) DEFAULT 'success',
    created_at TIMESTAMPTZ  DEFAULT now()
);

CREATE TABLE IF NOT EXISTS memories (
    id         SERIAL PRIMARY KEY,
    user_id    INTEGER REFERENCES users(id),
    category   VARCHAR(64) DEFAULT 'preference',
    key        VARCHAR(128),
    value      TEXT DEFAULT '',
    embedding  TEXT,                       -- pgvector 升级时改为 vector
    created_at TIMESTAMPTZ  DEFAULT now(),
    UNIQUE (user_id, category, key)
);

CREATE TABLE IF NOT EXISTS vidu_sessions (
    id              SERIAL PRIMARY KEY,
    session_id      INTEGER REFERENCES sessions(id),
    vidu_session_id VARCHAR(128),
    rtc_info        TEXT,
    ws_url          VARCHAR(512),
    status          VARCHAR(32) DEFAULT 'created',
    created_at      TIMESTAMPTZ  DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agent_configs (
    id             SERIAL PRIMARY KEY,
    name           VARCHAR(64) DEFAULT 'default',
    llm_provider   VARCHAR(64) DEFAULT 'mock',
    llm_model      VARCHAR(128) DEFAULT 'mock-model',
    persona        TEXT DEFAULT '',
    system_prompt  TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS files (
    id         SERIAL PRIMARY KEY,
    user_id    INTEGER REFERENCES users(id),
    filename   VARCHAR(256),
    path       VARCHAR(512),
    size       INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ  DEFAULT now()
);

-- 长期记忆向量检索升级（§20.3）：取消注释并在启用 pgvector 扩展后使用
-- CREATE EXTENSION IF NOT EXISTS vector;
-- ALTER TABLE memories ALTER COLUMN embedding TYPE vector(1536);
