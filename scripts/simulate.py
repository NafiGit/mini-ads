"""Simulate one day of ad traffic against the real engine.

Usage:  python3 scripts/simulate.py [requests] [nopacing]

Each simulated request picks a search query, a page category and a user,
asks the engine for ads, and then "clicks" each ad with that ad's hidden
true CTR. The engine never sees the true CTRs. It only sees impressions and
clicks, so if its learned CTR ends up close to the truth, the learning works.

Results are printed and also saved as JSON in sim_output/ for charts.
"""

import calendar
import json
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from miniads import auction, db, engine  # noqa: E402
from scripts.seed import seed, CAMPAIGNS  # noqa: E402

# Hidden truth, one CTR per seeded ad in seed order. The engine never reads this.
TRUE_CTR = [0.05, 0.025, 0.02, 0.01, 0.03]

QUERIES = [("running shoes", 40), ("trail running shoes", 15), ("hiking boots", 10),
           ("protein powder", 5), ("bike", 10), ("", 20)]
PAGES = [("sports", 50), ("outdoors", 15), ("health", 10), ("travel", 15), ("news", 10)]
USERS = 3000
DOUBLE_CLICK = 0.05  # share of clicks that get clicked a second time


def pick(rng, choices):
    return rng.choices([c for c, _ in choices], weights=[w for _, w in choices])[0]


def run(n_requests=10000, use_pacing=True, seed_value=7, db_path=None):
    rng = random.Random(seed_value)
    db_path = db_path or os.path.join(ROOT, "sim_output", "sim%s.db" % ("" if use_pacing else "_nopacing"))
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(db_path + suffix):
            os.remove(db_path + suffix)
    conn = db.connect(db_path)
    ad_ids = seed(conn, "2026-12-01", "2026-12-31")
    true_ctr = dict(zip(ad_ids, TRUE_CTR))
    camp_ids = [r[0] for r in conn.execute("SELECT id FROM campaigns ORDER BY id")]
    budgets = {cid: c[2] for cid, c in zip(camp_ids, CAMPAIGNS)}
    # Smallest amount left at which a campaign can no longer enter an auction.
    one_charge = {cid: (c[5] / 1000.0 if c[3] == "cpm" else c[4]) for cid, c in zip(camp_ids, CAMPAIGNS)}

    day_start = calendar.timegm((2026, 12, 1, 0, 0, 0))
    day = db.day_of(day_start)
    step = 86400.0 / n_requests
    timeline = []
    for i in range(n_requests):
        now = day_start + i * step
        n = 2 if rng.random() < 0.5 else 1
        out = engine.serve(conn, slot="s", page=pick(rng, PAGES), kw=pick(rng, QUERIES),
                           uid="u%d" % rng.randrange(USERS), n=n, now=now, rng=rng,
                           use_pacing=use_pacing)
        for ad in out["ads"]:
            token = ad["click_url"].split("token=", 1)[1]
            imp_id = engine.tokens.verify(token)["i"]
            ad_id = conn.execute("SELECT ad_id FROM impressions WHERE id=?", (imp_id,)).fetchone()[0]
            if rng.random() < true_ctr[ad_id]:
                engine.click(conn, token, now=now + 5)
                if rng.random() < DOUBLE_CLICK:
                    engine.click(conn, token, now=now + 6)
        if (i + 1) % 100 == 0:
            snap = {"request": i + 1, "hour": round((now - day_start) / 3600, 3), "pctr": {}, "spend": {}}
            for a in ad_ids:
                imps, clicks = db.ad_stats(conn, a)
                snap["pctr"][a] = auction.predicted_ctr(imps, clicks)
            for cid in camp_ids:
                snap["spend"][cid] = db.spend_today(conn, cid, day)
            timeline.append(snap)

    rep = engine.report(conn, day)
    ads = []
    for a in ad_ids:
        row = conn.execute("SELECT a.headline, a.imps, a.clicks, c.name FROM ads a JOIN campaigns c ON c.id=a.campaign_id WHERE a.id=?", (a,)).fetchone()
        ads.append({"ad_id": a, "headline": row["headline"], "campaign": row["name"],
                    "impressions": row["imps"], "clicks": row["clicks"],
                    "learned_ctr": auction.predicted_ctr(row["imps"], row["clicks"]),
                    "true_ctr": true_ctr[a]})
    result = {"requests": n_requests, "pacing": use_pacing, "budgets": budgets,
              "one_charge": one_charge,
              "ads": ads, "report": rep, "timeline": timeline}
    conn.close()
    return result


def print_summary(r):
    print("Simulated %d requests over one day, pacing %s" % (r["requests"], "ON" if r["pacing"] else "OFF"))
    print()
    print("%-24s %6s %6s %8s %8s" % ("ad", "imps", "clicks", "learned", "true"))
    for a in r["ads"]:
        print("%-24s %6d %6d %7.2f%% %7.2f%%" % (a["headline"][:24], a["impressions"], a["clicks"],
                                                a["learned_ctr"] * 100, a["true_ctr"] * 100))
    print()
    print("%-26s %7s %7s %8s %8s %8s" % ("campaign", "budget", "spend", "avg CPC", "eCPM", "out at"))
    for c in r["report"]["campaigns"]:
        cid = c["campaign_id"]
        out_at = "never"
        for snap in r["timeline"]:
            if r["budgets"][cid] - snap["spend"][cid] < r["one_charge"][cid]:
                out_at = "%5.1fh" % snap["hour"]
                break
        print("%-26s %7.2f %7.2f %8.2f %8.2f %8s" % (c["campaign"][:26], c["daily_budget"], c["spend"],
                                                     c["avg_cpc"], c["ecpm"], out_at))
    print()
    print("invalid clicks:", r["report"]["invalid_clicks"])


if __name__ == "__main__":
    args = sys.argv[1:]
    n = int(args[0]) if args and args[0].isdigit() else 10000
    pacing_on = "nopacing" not in args
    res = run(n, pacing_on)
    print_summary(res)
    out = os.path.join(ROOT, "sim_output", "result%s.json" % ("" if pacing_on else "_nopacing"))
    with open(out, "w") as f:
        json.dump(res, f)
    print("saved", os.path.relpath(out, ROOT))
