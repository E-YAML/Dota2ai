// Dota 2 AI Assistant (V2) — Neo4j AuraDB Cypher Schema & Constraints

CREATE CONSTRAINT hero_internal_name IF NOT EXISTS
FOR (h:Hero) REQUIRE h.internal_name IS UNIQUE;

CREATE CONSTRAINT ability_internal_name IF NOT EXISTS
FOR (a:Ability) REQUIRE a.internal_name IS UNIQUE;

CREATE CONSTRAINT item_internal_name IF NOT EXISTS
FOR (i:Item) REQUIRE i.internal_name IS UNIQUE;

CREATE CONSTRAINT mechanic_name IF NOT EXISTS
FOR (m:Mechanic) REQUIRE m.name IS UNIQUE;

CREATE CONSTRAINT patch_version IF NOT EXISTS
FOR (p:Patch) REQUIRE p.version IS UNIQUE;

CREATE INDEX hero_name_idx IF NOT EXISTS
FOR (h:Hero) ON (h.name);

CREATE INDEX ability_name_idx IF NOT EXISTS
FOR (a:Ability) ON (a.name);

CREATE INDEX item_name_idx IF NOT EXISTS
FOR (i:Item) ON (i.name);
