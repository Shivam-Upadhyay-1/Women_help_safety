-- Haven map feature schema (map_feature_workflow.txt, DATA TABLES).
-- Geometries are stored in EPSG:32643 (UTM 43N, metres) for fast distance work.
-- There is deliberately NO table of street safety scores: only raw data.

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgrouting;
CREATE EXTENSION IF NOT EXISTS pg_trgm;   -- fast name search (ILIKE '%...%')

-- OSM tables live in schema osm: see osm_tables.sql (created by scripts/load_osm.py).

-- ---------------------------------------------------------------
-- Accounts
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id               bigserial PRIMARY KEY,
    email            text NOT NULL UNIQUE,
    name             text,
    is_admin         boolean NOT NULL DEFAULT false,
    consent_location boolean NOT NULL DEFAULT false,
    consent_presence boolean NOT NULL DEFAULT false,
    consent_at       timestamptz,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS login_codes (
    email       text PRIMARY KEY,
    code_hash   text NOT NULL,
    expires_at  timestamptz NOT NULL,
    attempts    smallint NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  text PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at  timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    id          bigserial PRIMARY KEY,
    owner_id    bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        text NOT NULL,
    email       text NOT NULL,
    relation    text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (owner_id, email)
);

-- ---------------------------------------------------------------
-- Admin data
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS venues (
    id        bigserial PRIMARY KEY,
    name      text NOT NULL,
    kind      text,
    radius_m  real NOT NULL DEFAULT 300,
    reviewed  boolean NOT NULL DEFAULT false,
    geom      geometry(Point, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS venues_geom_idx ON venues USING gist (geom);

CREATE TABLE IF NOT EXISTS relief_places (
    id         bigserial PRIMARY KEY,
    name       text NOT NULL,
    venue_id   bigint REFERENCES venues(id) ON DELETE SET NULL,
    area_m2    real NOT NULL,
    exits      smallint NOT NULL DEFAULT 1,
    closed     boolean NOT NULL DEFAULT false,
    reviewed   boolean NOT NULL DEFAULT false,
    geom       geometry(Point, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS relief_places_geom_idx ON relief_places USING gist (geom);

CREATE TABLE IF NOT EXISTS venue_exits (
    id        bigserial PRIMARY KEY,
    venue_id  bigint NOT NULL REFERENCES venues(id) ON DELETE CASCADE,
    name      text,
    reviewed  boolean NOT NULL DEFAULT false,
    geom      geometry(Point, 32643) NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id         bigserial PRIMARY KEY,
    name       text NOT NULL,
    starts_at  timestamptz NOT NULL,
    ends_at    timestamptz NOT NULL,
    geom       geometry(Point, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS events_geom_idx ON events USING gist (geom);

-- ---------------------------------------------------------------
-- Crowds, reports and ratings
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS crowd_reports (
    id           bigserial PRIMARY KEY,
    cell         text NOT NULL,
    level        text NOT NULL CHECK (level IN ('empty', 'normal', 'busy', 'cant_move')),
    weight       real NOT NULL DEFAULT 1,
    reporter_id  bigint REFERENCES users(id) ON DELETE SET NULL,
    removed      boolean NOT NULL DEFAULT false,
    created_at   timestamptz NOT NULL DEFAULT now(),
    geom         geometry(Point, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS crowd_reports_time_idx ON crowd_reports (created_at);
CREATE INDEX IF NOT EXISTS crowd_reports_geom_idx ON crowd_reports USING gist (geom);

CREATE TABLE IF NOT EXISTS crowd_state (
    cell        text PRIMARY KEY,
    level       text NOT NULL,
    reason      text,
    official    boolean NOT NULL DEFAULT false,
    note        text,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS danger_reports (
    id           bigserial PRIMARY KEY,
    reporter_id  bigint REFERENCES users(id) ON DELETE SET NULL,
    removed      boolean NOT NULL DEFAULT false,
    created_at   timestamptz NOT NULL DEFAULT now(),
    geom         geometry(Point, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS danger_reports_geom_idx ON danger_reports USING gist (geom);

CREATE TABLE IF NOT EXISTS light_reports (
    id           bigserial PRIMARY KEY,
    reporter_id  bigint REFERENCES users(id) ON DELETE SET NULL,
    removed      boolean NOT NULL DEFAULT false,
    created_at   timestamptz NOT NULL DEFAULT now(),
    geom         geometry(Point, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS light_reports_geom_idx ON light_reports USING gist (geom);

CREATE TABLE IF NOT EXISTS trips (
    id          bigserial PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mode        text NOT NULL,
    route       geometry(LineString, 32643),
    cells       text[] NOT NULL DEFAULT '{}',  -- rating cells the GPS track actually passed
    started_at  timestamptz NOT NULL DEFAULT now(),
    ended_at    timestamptz,
    rated       boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS ratings (
    id          bigserial PRIMARY KEY,
    cell        text NOT NULL,
    period      text NOT NULL CHECK (period IN ('day', 'night')),
    score       smallint NOT NULL CHECK (score BETWEEN 1 AND 5),
    rater_id    bigint REFERENCES users(id) ON DELETE SET NULL,
    trip_id     bigint REFERENCES trips(id) ON DELETE SET NULL,
    removed     boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ratings_cell_idx ON ratings (cell, period);

CREATE TABLE IF NOT EXISTS presence (
    user_id  bigint PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    cell     text NOT NULL,
    seen_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS presence_usual (
    cell       text NOT NULL,
    week_hour  smallint NOT NULL,             -- 0..167
    mean       real NOT NULL,
    samples    integer NOT NULL,
    PRIMARY KEY (cell, week_hour)
);

CREATE TABLE IF NOT EXISTS escape_assignments (
    id          bigserial PRIMARY KEY,
    crowd_key   text NOT NULL,
    place_key   text NOT NULL,
    who         text NOT NULL,                 -- 'u:<user id>' or 'd:<device id>' (no names)
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (crowd_key, who)
);

-- ---------------------------------------------------------------
-- Markers, sharing, notifications
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS markers (
    id          bigserial PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    geom        geometry(Point, 32643) NOT NULL
);

CREATE TABLE IF NOT EXISTS shares (
    id          bigserial PRIMARY KEY,
    owner_id    bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ends_at     timestamptz NOT NULL,
    stopped_at  timestamptz,
    dest_name   text,
    destination geometry(Point, 32643),
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS share_viewers (
    share_id   bigint NOT NULL REFERENCES shares(id) ON DELETE CASCADE,
    viewer_id  bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (share_id, viewer_id)
);

CREATE TABLE IF NOT EXISTS live_positions (
    user_id     bigint PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    accuracy_m  real,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    geom        geometry(Point, 32643) NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id          bigserial PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        text NOT NULL,
    payload     jsonb NOT NULL,
    read        boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS email_log (
    id          bigserial PRIMARY KEY,
    to_email    text NOT NULL,
    subject     text NOT NULL,
    mode        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------
-- Usage caps (Phase 0.5)
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS api_usage (
    day    date NOT NULL,
    kind   text NOT NULL,
    count  integer NOT NULL DEFAULT 0,
    PRIMARY KEY (day, kind)
);

-- Case A: "tell me when it clears"
CREATE TABLE IF NOT EXISTS crowd_watches (
    id          bigserial PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cell        text NOT NULL,
    place_name  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    notified_at timestamptz,
    UNIQUE (user_id, cell)
);

-- Route alerts already sent (7.6), so each is sent once
CREATE TABLE IF NOT EXISTS trip_alerts (
    trip_id   bigint NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    cell      text NOT NULL,
    level     text NOT NULL,
    sent_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (trip_id, cell, level)
);

-- ---------------------------------------------------------------
-- SOS alerts by SMS and phone call through the gateway phone (gateway_phone/README.md)
-- ---------------------------------------------------------------
ALTER TABLE contacts ADD COLUMN IF NOT EXISTS phone text;
CREATE UNIQUE INDEX IF NOT EXISTS contacts_owner_phone ON contacts (owner_id, phone) WHERE phone IS NOT NULL;

CREATE TABLE IF NOT EXISTS sos_events (
    id          bigserial PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status      text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'ended')),
    lon         double precision,
    lat         double precision,
    started_at  timestamptz NOT NULL DEFAULT now(),
    ended_at    timestamptz
);
CREATE INDEX IF NOT EXISTS sos_events_user_active ON sos_events (user_id) WHERE status = 'active';

CREATE TABLE IF NOT EXISTS sos_jobs (
    id          bigserial PRIMARY KEY,
    sos_id      bigint NOT NULL REFERENCES sos_events(id) ON DELETE CASCADE,
    contact_id  bigint REFERENCES contacts(id) ON DELETE SET NULL,
    kind        text NOT NULL CHECK (kind IN ('sms', 'call', 'safe_sms')),
    seq         int NOT NULL,
    to_phone    text NOT NULL,
    body        text,
    status      text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'sending', 'ok', 'error', 'expired', 'cancelled')),
    error       text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    sent_at     timestamptz,
    done_at     timestamptz
);
CREATE INDEX IF NOT EXISTS sos_jobs_queue ON sos_jobs (status, created_at) WHERE status IN ('queued', 'sending');

-- ---------------------------------------------------------------
-- Live location sharing with a trail, and SOS sharing (Live page)
-- Raw points live only while a share runs; when it ends they become one simplified
-- line (shares.trail). The owner keeps that record 30 days; after an SOS the contacts
-- can still see it for 7 days.
-- ---------------------------------------------------------------
ALTER TABLE trips ADD COLUMN IF NOT EXISTS dest_name text;
ALTER TABLE trips ADD COLUMN IF NOT EXISTS destination geometry(Point, 32643);

ALTER TABLE shares ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'share';
ALTER TABLE shares DROP CONSTRAINT IF EXISTS shares_kind_check;
ALTER TABLE shares ADD CONSTRAINT shares_kind_check CHECK (kind IN ('share', 'sos'));
ALTER TABLE shares ADD COLUMN IF NOT EXISTS sos_id bigint REFERENCES sos_events(id) ON DELETE SET NULL;
ALTER TABLE shares ADD COLUMN IF NOT EXISTS trip_id bigint REFERENCES trips(id) ON DELETE SET NULL;
ALTER TABLE shares ADD COLUMN IF NOT EXISTS route geometry(LineString, 32643);   -- planned route, if on a trip
ALTER TABLE shares ADD COLUMN IF NOT EXISTS trail geometry(LineString, 32643);   -- path taken, written when it ends
ALTER TABLE shares ADD COLUMN IF NOT EXISTS finalized boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS shares_owner_active ON shares (owner_id) WHERE stopped_at IS NULL;

CREATE TABLE IF NOT EXISTS share_points (
    id          bigserial PRIMARY KEY,
    share_id    bigint NOT NULL REFERENCES shares(id) ON DELETE CASCADE,
    at          timestamptz NOT NULL DEFAULT now(),
    accuracy_m  real,
    geom        geometry(Point, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS share_points_share_at ON share_points (share_id, at);

-- ---------------------------------------------------------------
-- Companion (chatbot): one vector store for Haven's safety guidance and the user's own notes,
-- and the conversation (kept 7 days: enough to continue a chat or review an SOS, not a chat archive).
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS companion_docs (
    id          bigserial PRIMARY KEY,
    owner_id    bigint REFERENCES users(id) ON DELETE CASCADE,     -- NULL = Haven guidance
    kind        text NOT NULL CHECK (kind IN ('guidance', 'note')),
    source      text,                                              -- guidance: file#section
    title       text,
    body        text NOT NULL,
    tags        text[] NOT NULL DEFAULT '{}',
    content_hash text,
    embedding   real[] NOT NULL,                                   -- 384-d, all-MiniLM-L6-v2, unit length
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS companion_docs_source ON companion_docs (source) WHERE kind = 'guidance';
CREATE INDEX IF NOT EXISTS companion_docs_owner ON companion_docs (owner_id) WHERE kind = 'note';

CREATE TABLE IF NOT EXISTS companion_messages (
    id          bigserial PRIMARY KEY,
    user_id     bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role        text NOT NULL CHECK (role IN ('user', 'assistant')),
    mode        text NOT NULL DEFAULT 'normal' CHECK (mode IN ('normal', 'sos')),
    text        text NOT NULL,
    actions     jsonb NOT NULL DEFAULT '[]',
    sos_id      bigint REFERENCES sos_events(id) ON DELETE SET NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS companion_messages_user ON companion_messages (user_id, id);
-- Example questions per guidance entry (n × 384, flattened): matched question-to-question, scored as the best of all.
ALTER TABLE companion_docs ADD COLUMN IF NOT EXISTS cue_embeddings real[] NOT NULL DEFAULT '{}';
