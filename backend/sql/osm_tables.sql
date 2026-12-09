-- OSM tables, created in schema {schema} (osm, or osm_new during a refresh).
-- ---------------------------------------------------------------
-- OSM data (schema "osm" is swapped wholesale by the weekly refresh)
-- ---------------------------------------------------------------
CREATE SCHEMA IF NOT EXISTS {schema};

CREATE TABLE IF NOT EXISTS {schema}.osm_places (
    id            bigint PRIMARY KEY,          -- osm id, ways offset by 10^12
    osm_type      char(1) NOT NULL,            -- n or w
    name          text,
    kind          text NOT NULL,               -- raw OSM value, e.g. police, pharmacy, park
    types         text[] NOT NULL,             -- HELP_POINT, ACTIVE_PLACE, TRANSIT, RELIEF_SPACE, CROWD_VENUE
    opening_hours text,
    is_24h        boolean NOT NULL DEFAULT false,
    area_m2       real,                        -- for closed ways (parks, grounds)
    entrances     smallint,                    -- paths crossing the boundary, for relief spaces
    geom          geometry(Point, 32643) NOT NULL,
    poly          geometry(Polygon, 32643)
);
CREATE INDEX IF NOT EXISTS {schema}_osm_places_geom_idx ON {schema}.osm_places USING gist (geom);
CREATE INDEX IF NOT EXISTS {schema}_osm_places_types_idx ON {schema}.osm_places USING gin (types);
CREATE INDEX IF NOT EXISTS {schema}_osm_places_name_idx ON {schema}.osm_places (lower(name));
CREATE INDEX IF NOT EXISTS {schema}_osm_places_name_trgm_idx ON {schema}.osm_places USING gin (name gin_trgm_ops);

CREATE TABLE IF NOT EXISTS {schema}.osm_lights (
    id    bigserial PRIMARY KEY,
    kind  text NOT NULL,                       -- lamp, lit_road, unlit_road
    geom  geometry(Geometry, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS {schema}_osm_lights_geom_idx ON {schema}.osm_lights USING gist (geom);

CREATE TABLE IF NOT EXISTS {schema}.walk_nodes (
    id    bigint PRIMARY KEY,
    geom  geometry(Point, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS {schema}_walk_nodes_geom_idx ON {schema}.walk_nodes USING gist (geom);

CREATE TABLE IF NOT EXISTS {schema}.walk_edges (
    id          bigserial PRIMARY KEY,
    source      bigint NOT NULL,
    target      bigint NOT NULL,
    osm_way_id  bigint NOT NULL,
    highway     text NOT NULL,
    lit         text,                          -- yes / no / NULL (unknown)
    name        text,
    length_m    real NOT NULL,
    -- raw nearby-data counts, refreshed with OSM (not scores)
    shops_100m  smallint,
    shop_300m   boolean,
    help_m      real,                          -- distance to nearest police/hospital
    lamp_30m    boolean,
    -- geometry facts precomputed at load (they only change with the weekly refresh)
    mid_lon     float8, mid_lat float8, s_lon float8, s_lat float8, t_lon float8, t_lat float8,
    cell10      text,                          -- crowd cell of the midpoint
    cell11      text,                          -- rating cell of the midpoint
    geom        geometry(LineString, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS {schema}_walk_edges_geom_idx ON {schema}.walk_edges USING gist (geom);
CREATE INDEX IF NOT EXISTS {schema}_walk_edges_source_idx ON {schema}.walk_edges (source);
CREATE INDEX IF NOT EXISTS {schema}_walk_edges_target_idx ON {schema}.walk_edges (target);

CREATE TABLE IF NOT EXISTS {schema}.load_info (
    loaded_at   timestamptz NOT NULL DEFAULT now(),
    source_file text,
    places      integer,
    edges       integer,
    lights      integer
);


-- Partial indexes for the two hottest lookups in scoring
CREATE INDEX IF NOT EXISTS {schema}_help_geom_idx ON {schema}.osm_places USING gist (geom) WHERE kind IN ('police', 'hospital');
CREATE INDEX IF NOT EXISTS {schema}_active_geom_idx ON {schema}.osm_places USING gist (geom) WHERE 'ACTIVE_PLACE' = ANY (types);
CREATE INDEX IF NOT EXISTS {schema}_relief_geom_idx ON {schema}.osm_places USING gist (geom) WHERE 'RELIEF_SPACE' = ANY (types);

-- Street names for search: one row per street name per ~1 km area (a "1st Main Road" exists in
-- many neighbourhoods). Built from walk_edges by load_osm.fill_streets.
CREATE TABLE IF NOT EXISTS {schema}.osm_streets (
  name text NOT NULL,
  lon double precision NOT NULL,
  lat double precision NOT NULL,
  geom geometry(Point, 32643) NOT NULL
);
CREATE INDEX IF NOT EXISTS {schema}_osm_streets_name_trgm_idx ON {schema}.osm_streets USING gin (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS {schema}_osm_streets_geom_idx ON {schema}.osm_streets USING gist (geom);
