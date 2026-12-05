"""SQLite storage: schema, connection and the few queries the server needs."""

import os
import sqlite3
import time

DEFAULT_DB = os.environ.get("MINIADS_DB", "miniads.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS advertisers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS campaigns (
    id INTEGER PRIMARY KEY,
    advertiser_id INTEGER NOT NULL REFERENCES advertisers(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    daily_budget REAL NOT NULL,
    bid_type TEXT NOT NULL DEFAULT 'cpc',
    max_cpc REAL NOT NULL DEFAULT 0,
    target_cpm REAL NOT NULL DEFAULT 0,
    start_date TEXT,
    end_date TEXT,
    keywords TEXT NOT NULL DEFAULT '',
    categories TEXT NOT NULL DEFAULT '',
    freq_cap INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS ads (
    id INTEGER PRIMARY KEY,
    campaign_id INTEGER NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    headline TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    display_url TEXT NOT NULL DEFAULT '',
    landing_url TEXT NOT NULL,
    imps INTEGER NOT NULL DEFAULT 0,
    clicks INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS campaign_day (
    campaign_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    spend REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (campaign_id, day)
);
CREATE TABLE IF NOT EXISTS impressions (
    id INTEGER PRIMARY KEY,
    ad_id INTEGER NOT NULL,
    campaign_id INTEGER NOT NULL,
    uid TEXT NOT NULL DEFAULT '',
    slot TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 1,
    ts REAL NOT NULL,
    day TEXT NOT NULL,
    price REAL NOT NULL,
    cost REAL NOT NULL DEFAULT 0,
    viewed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS clicks (
    id INTEGER PRIMARY KEY,
    impression_id INTEGER NOT NULL UNIQUE,
    ad_id INTEGER NOT NULL,
    campaign_id INTEGER NOT NULL,
    uid TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL,
    day TEXT NOT NULL,
    cost REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS invalid_clicks (
    id INTEGER PRIMARY KEY,
    impression_id INTEGER,
    reason TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS imp_camp_day ON impressions(campaign_id, day);
CREATE INDEX IF NOT EXISTS imp_camp_uid_day ON impressions(campaign_id, uid, day);
CREATE INDEX IF NOT EXISTS imp_ad ON impressions(ad_id);
CREATE INDEX IF NOT EXISTS clk_camp_day ON clicks(campaign_id, day);
CREATE INDEX IF NOT EXISTS clk_ad ON clicks(ad_id);
"""


def connect(path=None):
    conn = sqlite3.connect(path or DEFAULT_DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.executescript(SCHEMA)
    return conn


def day_of(ts):
    """UTC calendar day for a unix timestamp, as YYYY-MM-DD."""
    return time.strftime("%Y-%m-%d", time.gmtime(ts))


def active_campaigns_with_ads(conn):
    """Every active campaign joined with its ads, one row per ad."""
    return conn.execute(
        """SELECT c.*, a.id AS ad_id, a.headline, a.description,
                  a.display_url, a.landing_url
           FROM campaigns c JOIN ads a ON a.campaign_id = c.id
           WHERE c.active = 1"""
    ).fetchall()


def spend_today(conn, campaign_id, day):
    """Money spent today. Read from a running total so it stays fast."""
    row = conn.execute(
        "SELECT spend FROM campaign_day WHERE campaign_id=? AND day=?",
        (campaign_id, day),
    ).fetchone()
    return row[0] if row else 0.0


def add_spend(conn, campaign_id, day, amount):
    conn.execute(
        """INSERT INTO campaign_day (campaign_id, day, spend) VALUES (?,?,?)
           ON CONFLICT(campaign_id, day) DO UPDATE SET spend = spend + excluded.spend""",
        (campaign_id, day, amount),
    )


def impressions_for_user_today(conn, campaign_id, uid, day):
    return conn.execute(
        "SELECT COUNT(*) FROM impressions WHERE campaign_id=? AND uid=? AND day=?",
        (campaign_id, uid, day),
    ).fetchone()[0]


def ad_stats(conn, ad_id):
    """Lifetime (impressions, clicks) for one ad, used to learn its CTR.

    Kept as counters on the ads row so each request does not have to count
    the whole log.
    """
    row = conn.execute("SELECT imps, clicks FROM ads WHERE id=?", (ad_id,)).fetchone()
    return (row[0], row[1]) if row else (0, 0)
