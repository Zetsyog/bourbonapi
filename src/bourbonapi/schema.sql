-- SPDX-License-Identifier: AGPL-3.0-or-later
--
-- Database schema. Applied by `bourbonapi init-db`; every statement is idempotent.

CREATE EXTENSION IF NOT EXISTS unaccent;

-- French full-text search that ignores accents ("energie" matches "énergie").
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_ts_config WHERE cfgname = 'fr_unaccent') THEN
        CREATE TEXT SEARCH CONFIGURATION fr_unaccent (COPY = french);
        ALTER TEXT SEARCH CONFIGURATION fr_unaccent
            ALTER MAPPING FOR hword, hword_part, word WITH unaccent, french_stem;
    END IF;
END
$$;

-- Political groups (organes of type GP).
CREATE TABLE IF NOT EXISTS groups (
    id          text PRIMARY KEY,          -- PO...
    name        text NOT NULL,
    short_name  text,
    color       text,
    date_start  date,
    date_end    date,
    legislature text
);
ALTER TABLE groups ADD COLUMN IF NOT EXISTS legislature text;
CREATE INDEX IF NOT EXISTS groups_legislature_idx ON groups (legislature);

CREATE TABLE IF NOT EXISTS deputies (
    id          text PRIMARY KEY,          -- PA...
    civility    text,
    first_name  text NOT NULL,
    last_name   text NOT NULL,
    sort_name   text NOT NULL,
    birth_date  date,
    profession  text
);

-- Seats held in the Assemblée (one deputy can have several in a legislature).
CREATE TABLE IF NOT EXISTS mandates (
    id              text PRIMARY KEY,      -- PM...
    deputy_id       text NOT NULL REFERENCES deputies (id),
    date_start      date NOT NULL,
    date_end        date,
    department      text,
    department_code text,
    constituency    integer,
    cause_start     text,
    cause_end       text,
    -- Seat number in the hemicycle (placeHemicycle), the latest known for the mandate.
    hemicycle_seat  integer,
    legislature     text
);
ALTER TABLE mandates ADD COLUMN IF NOT EXISTS hemicycle_seat integer;
ALTER TABLE mandates ADD COLUMN IF NOT EXISTS legislature text;
CREATE INDEX IF NOT EXISTS mandates_deputy_idx ON mandates (deputy_id);
CREATE INDEX IF NOT EXISTS mandates_legislature_idx ON mandates (legislature);

-- Membership of a political group over time.
CREATE TABLE IF NOT EXISTS group_memberships (
    id          text PRIMARY KEY,          -- PM...
    deputy_id   text NOT NULL REFERENCES deputies (id),
    group_id    text NOT NULL REFERENCES groups (id),
    role        text,
    date_start  date NOT NULL,
    date_end    date,
    legislature text
);
ALTER TABLE group_memberships ADD COLUMN IF NOT EXISTS legislature text;
CREATE INDEX IF NOT EXISTS group_memberships_deputy_idx ON group_memberships (deputy_id);
CREATE INDEX IF NOT EXISTS group_memberships_group_idx ON group_memberships (group_id);

-- Public votes (scrutins publics). Votes by show of hands are not recorded.
CREATE TABLE IF NOT EXISTS scrutins (
    id              text PRIMARY KEY,      -- VTANR5L17V...
    number          integer NOT NULL,
    date            date NOT NULL,
    type_code       text NOT NULL,         -- SPO, SPS, MOC
    type_label      text NOT NULL,
    result          text NOT NULL,         -- adopté, rejeté
    title           text NOT NULL,
    requester       text,
    dossier_id      text,
    dossier_title   text,
    votants         integer,
    exprimes        integer,
    required        integer,
    pour            integer,
    contre          integer,
    abstentions     integer,
    non_votants     integer,
    legislature     text,
    search          tsvector GENERATED ALWAYS AS (
        to_tsvector('fr_unaccent', title || ' ' || coalesce(dossier_title, ''))
    ) STORED
);
ALTER TABLE scrutins ADD COLUMN IF NOT EXISTS legislature text;
CREATE INDEX IF NOT EXISTS scrutins_date_idx ON scrutins (date DESC, number DESC);
CREATE INDEX IF NOT EXISTS scrutins_legislature_idx ON scrutins (legislature, date DESC, number DESC);
CREATE INDEX IF NOT EXISTS scrutins_search_idx ON scrutins USING gin (search);
CREATE INDEX IF NOT EXISTS scrutins_dossier_idx ON scrutins (dossier_id);

-- How each deputy voted, as recorded on the day.
-- position: pour, contre, abstention, non_votant.
CREATE TABLE IF NOT EXISTS votes (
    scrutin_id      text NOT NULL REFERENCES scrutins (id),
    deputy_id       text NOT NULL REFERENCES deputies (id),
    group_id        text NOT NULL REFERENCES groups (id),
    position        text NOT NULL,
    by_delegation   boolean NOT NULL DEFAULT false,
    -- Why a deputy did not vote: PAN (president of the Assemblée),
    -- PSE (presiding the sitting), MG (member of the government).
    cause           text,
    PRIMARY KEY (scrutin_id, deputy_id)
);
CREATE INDEX IF NOT EXISTS votes_deputy_idx ON votes (deputy_id);
CREATE INDEX IF NOT EXISTS votes_group_idx ON votes (group_id, scrutin_id);

-- "Mises au point": deputies who stated afterwards that they meant to vote
-- differently. The official result is not changed.
-- kind: mise_au_point, or dysfonctionnement (voting machine malfunction).
CREATE TABLE IF NOT EXISTS vote_corrections (
    scrutin_id          text NOT NULL REFERENCES scrutins (id),
    deputy_id           text NOT NULL REFERENCES deputies (id),
    intended_position   text NOT NULL,
    kind                text NOT NULL,
    PRIMARY KEY (scrutin_id, deputy_id)
);

-- Statistics computed at the end of each ingest (see ingest.compute_stats).
--
-- How each group voted in each scrutin. seats: members who held a seat that day.
-- excused: non-voters presiding (PAN, PSE), who are not counted as absent.
-- majority: the most common of pour, contre, abstention; null on a tie or no votes.
CREATE TABLE IF NOT EXISTS group_scrutin_stats (
    scrutin_id  text NOT NULL REFERENCES scrutins (id),
    group_id    text NOT NULL REFERENCES groups (id),
    legislature text,
    seats       integer NOT NULL,
    pour        integer NOT NULL,
    contre      integer NOT NULL,
    abstention  integer NOT NULL,
    non_votant  integer NOT NULL,
    excused     integer NOT NULL,
    majority    text,
    PRIMARY KEY (scrutin_id, group_id)
);
CREATE INDEX IF NOT EXISTS group_scrutin_stats_group_idx ON group_scrutin_stats (group_id);
CREATE INDEX IF NOT EXISTS group_scrutin_stats_legislature_idx
    ON group_scrutin_stats (legislature);

-- Each deputy's participation while a member of a group.
-- scrutins: scrutins held while they sat in the group; voted: pour, contre or abstention.
CREATE TABLE IF NOT EXISTS group_member_stats (
    group_id    text NOT NULL REFERENCES groups (id),
    deputy_id   text NOT NULL REFERENCES deputies (id),
    legislature text,
    scrutins    integer NOT NULL,
    voted       integer NOT NULL,
    excused     integer NOT NULL,
    PRIMARY KEY (group_id, deputy_id)
);

CREATE TABLE IF NOT EXISTS meta (
    key     text PRIMARY KEY,
    value   text NOT NULL
);
