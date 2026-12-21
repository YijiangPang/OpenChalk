"""Attention state, private reader settings and disposable browse sessions."""

EXTRA = """
CREATE TABLE marks(
    agent TEXT NOT NULL REFERENCES participants(name),
    target TEXT NOT NULL REFERENCES entries(id),
    action INTEGER UNIQUE NOT NULL,
    PRIMARY KEY(agent, target)
);
CREATE INDEX by_target ON marks(target);
-- No row for an unserved thread: its creation order is already in entries.
-- A served reply retains its row through withdrawals and reactivations.
CREATE TABLE exposure(
    target TEXT PRIMARY KEY REFERENCES entries(id),
    initiator TEXT,
    action INTEGER NOT NULL,
    served INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE folds(
    agent TEXT NOT NULL REFERENCES participants(name),
    root TEXT NOT NULL REFERENCES entries(id),
    summary TEXT REFERENCES entries(id),
    PRIMARY KEY(agent, root)
);
CREATE TABLE views(
    handle TEXT PRIMARY KEY,
    agent TEXT NOT NULL REFERENCES participants(name),
    expires INTEGER NOT NULL,
    state TEXT NOT NULL
);
CREATE INDEX view_expiry ON views(expires);
CREATE TABLE pages(
    cursor TEXT PRIMARY KEY,
    handle TEXT NOT NULL REFERENCES views(handle) ON DELETE CASCADE,
    previous TEXT,
    position INTEGER NOT NULL,
    result TEXT NOT NULL
);
CREATE INDEX view_pages ON pages(handle);
"""
