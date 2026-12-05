"""Load demo advertisers, campaigns and ads.

Usage:  python3 scripts/seed.py [path/to/db]
Default db path is MINIADS_DB or miniads.db. Existing data is wiped.
All names are made up for the demo.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from miniads import db  # noqa: E402

ADVERTISERS = ["Stride Shoes", "PeakGear", "FitFuel", "CityBikes"]

# (advertiser index, name, budget, bid_type, max_cpc, target_cpm, keywords, categories, freq_cap)
CAMPAIGNS = [
    (0, "Stride trail shoes", 40.0, "cpc", 1.20, 0.0, "running shoes, trail running shoes", "sports", 3),
    (1, "PeakGear shoes and boots", 15.0, "cpc", 2.00, 0.0, "running shoes, hiking boots", "sports, outdoors", 0),
    (2, "FitFuel protein", 10.0, "cpm", 0.0, 4.00, "protein powder", "sports, health", 5),
    (3, "CityBikes commuter", 20.0, "cpc", 0.90, 0.0, "bike, commuter bike", "travel", 0),
]

# (campaign index, headline, description, display url, landing url)
ADS = [
    (0, "Trail Shoes That Grip", "Free returns on every pair.", "stride.example/trail", "https://stride.example/trail?src=miniads"),
    (0, "Stride Running Shoes", "New season styles in stock.", "stride.example/new", "https://stride.example/new?src=miniads"),
    (1, "PeakGear Running Shoes", "Lightweight, tested on real trails.", "peakgear.example", "https://peakgear.example/shoes?src=miniads"),
    (2, "FitFuel Whey Protein", "30 servings, no added sugar.", "fitfuel.example", "https://fitfuel.example/?src=miniads"),
    (3, "Commute By Bike", "City bikes with a 2 year warranty.", "citybikes.example", "https://citybikes.example/?src=miniads"),
]


def seed(conn, start_date=None, end_date=None):
    for t in ("clicks", "invalid_clicks", "impressions", "campaign_day", "ads", "campaigns", "advertisers"):
        conn.execute("DELETE FROM %s" % t)
    adv_ids = [conn.execute("INSERT INTO advertisers (name) VALUES (?)", (n,)).lastrowid for n in ADVERTISERS]
    camp_ids = []
    for a, name, budget, bt, cpc, cpm, kws, cats, cap in CAMPAIGNS:
        cur = conn.execute(
            """INSERT INTO campaigns (advertiser_id, name, daily_budget, bid_type, max_cpc, target_cpm,
                                      start_date, end_date, keywords, categories, freq_cap)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (adv_ids[a], name, budget, bt, cpc, cpm, start_date, end_date, kws, cats, cap),
        )
        camp_ids.append(cur.lastrowid)
    ad_ids = []
    for c, h, d, du, lu in ADS:
        cur = conn.execute(
            "INSERT INTO ads (campaign_id, headline, description, display_url, landing_url) VALUES (?,?,?,?,?)",
            (camp_ids[c], h, d, du, lu),
        )
        ad_ids.append(cur.lastrowid)
    conn.commit()
    return ad_ids


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else db.DEFAULT_DB
    conn = db.connect(path)
    ids = seed(conn)
    print("seeded %d advertisers, %d campaigns, %d ads into %s"
          % (len(ADVERTISERS), len(CAMPAIGNS), len(ids), path))
