"""Schema and initialization for state.sqlite.

STATE_ID identifies this database as a scoped state store.  Every
connection must verify application_id before trusting the schema.
"""

from aos.observe.files import STATE_ID

STATE_VERSION = 1
_MAX_CHANGES = 50000
_PRUNE_BLOCK = 5000

_AT_US = "CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER)"


def _trigger_set(table, entity, key="id"):
    at = _AT_US
    return (
        f"CREATE TRIGGER IF NOT EXISTS {table}_ins AFTER INSERT ON {table} BEGIN\n"
        f"  INSERT INTO changes(entity,entity_key,change,at_us) VALUES({entity},NEW.{key},1,{at});\n"
        f"END;\n"
        f"CREATE TRIGGER IF NOT EXISTS {table}_upd AFTER UPDATE ON {table} BEGIN\n"
        f"  INSERT INTO changes(entity,entity_key,change,at_us) VALUES({entity},NEW.{key},1,{at});\n"
        f"END;\n"
        f"CREATE TRIGGER IF NOT EXISTS {table}_del AFTER DELETE ON {table} BEGIN\n"
        f"  INSERT INTO changes(entity,entity_key,change,at_us) VALUES({entity},OLD.{key},2,{at});\n"
        f"END;\n"
    )


_TABLES = """
CREATE TABLE IF NOT EXISTS meta(
    k TEXT PRIMARY KEY, v TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS observations(
    id INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT NOT NULL, subject TEXT NOT NULL,
    observed REAL NOT NULL, etag TEXT, payload TEXT NOT NULL,
    UNIQUE(repo,subject)) STRICT;
CREATE TABLE IF NOT EXISTS refreshes(
    id INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT NOT NULL, subject TEXT NOT NULL,
    token TEXT NOT NULL, expires REAL NOT NULL,
    UNIQUE(repo,subject)) STRICT;
CREATE TABLE IF NOT EXISTS revisions(
    id INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT NOT NULL, sha TEXT NOT NULL,
    policy TEXT NOT NULL, payload TEXT NOT NULL,
    UNIQUE(repo,sha,policy)) STRICT;
CREATE TABLE IF NOT EXISTS timers(
    id INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT NOT NULL, subject TEXT NOT NULL,
    name TEXT NOT NULL, stamp REAL NOT NULL,
    UNIQUE(repo,subject,name)) STRICT;
CREATE TABLE IF NOT EXISTS deliveries(
    id INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT NOT NULL, scope TEXT NOT NULL,
    observer TEXT NOT NULL, fingerprint TEXT NOT NULL, remind REAL NOT NULL,
    UNIQUE(repo,scope,observer,fingerprint)) STRICT;
CREATE TABLE IF NOT EXISTS receipts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT NOT NULL, attempt TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE(repo,attempt)) STRICT;
CREATE TABLE IF NOT EXISTS routing(
    id INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT NOT NULL, subject TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE(repo,subject)) STRICT;
CREATE TABLE IF NOT EXISTS mail(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT NOT NULL,
    sender TEXT, recipient TEXT NOT NULL, priority INTEGER NOT NULL,
    body TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS changes(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, entity INTEGER NOT NULL,
    entity_key INTEGER NOT NULL, change INTEGER NOT NULL, at_us INTEGER NOT NULL
) STRICT;
"""

_TRIGGERS = (
    _trigger_set("observations", 1)
    + _trigger_set("refreshes", 2)
    + _trigger_set("revisions", 3)
    + _trigger_set("timers", 4)
    + _trigger_set("deliveries", 5)
    + _trigger_set("receipts", 6)
    + _trigger_set("routing", 7)
    + _trigger_set("mail", 8, key="seq")
)

# Full initialization script for a fresh database.
# Commit the identity to the main file before WAL so native calls can read it.
INIT_SQL = (
    f"BEGIN IMMEDIATE;PRAGMA application_id={STATE_ID};"
    + _TABLES
    + _TRIGGERS
    + "INSERT OR IGNORE INTO meta(k,v) VALUES('source',lower(hex(randomblob(16))));"
    "INSERT OR IGNORE INTO meta(k,v) VALUES('generation',lower(hex(randomblob(4))));"
    "INSERT OR IGNORE INTO meta(k,v) VALUES('schema','1');"
    "INSERT OR IGNORE INTO meta(k,v) VALUES('floor','0');"
    f"PRAGMA user_version={STATE_VERSION};"
    "COMMIT;PRAGMA journal_mode=WAL;"
)


def prune_changes(db):
    """Delete the oldest changes block when over _MAX_CHANGES; advance floor."""
    count = db.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
    if count <= _MAX_CHANGES:
        return
    excess = count - _MAX_CHANGES + _PRUNE_BLOCK
    row = db.execute(
        "SELECT seq FROM changes ORDER BY seq ASC LIMIT 1 OFFSET ?", (excess - 1,)
    ).fetchone()
    if row:
        last = row[0]
        db.execute("DELETE FROM changes WHERE seq <= ?", (last,))
        db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('floor',?)", (str(last),))
