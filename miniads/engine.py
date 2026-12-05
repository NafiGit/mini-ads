"""The ad decision engine: eligibility, pacing, auction, logging and clicks.

The HTTP server and the simulation both call these functions, so the
simulation exercises exactly the same logic as a real request.
"""

import random
import time

from . import auction, db, pacing, tokens

RESERVE_ECPM = float(0.10)   # floor: 0.10 per 1000 impressions of ad rank
TOKEN_TTL = 3600              # click and view links expire after one hour
EXPLORE = 0.10                # ad rotation: try a random ad of a campaign 10% of the time


def eligible_candidates(conn, kw, page, uid, now, rng=random, use_pacing=True, debug=None):
    """Filter every active ad down to the ones allowed into this auction."""
    day = db.day_of(now)
    elapsed = pacing.elapsed_fraction(now)
    out = []
    spend_cache, freq_cache, pace_cache = {}, {}, {}
    for row in db.active_campaigns_with_ads(conn):
        cid = row["id"]
        why = None
        rel = auction.relevance(kw, page, row["keywords"], row["categories"])
        if rel <= 0:
            why = "no keyword or category match"
        elif row["start_date"] and day < row["start_date"]:
            why = "not started"
        elif row["end_date"] and day > row["end_date"]:
            why = "ended"
        else:
            if cid not in spend_cache:
                spend_cache[cid] = db.spend_today(conn, cid, day)
            spent = spend_cache[cid]
            one_charge = row["target_cpm"] / 1000.0 if row["bid_type"] == "cpm" else row["max_cpc"]
            if row["daily_budget"] - spent < one_charge:
                why = "budget spent"
            elif row["freq_cap"] and uid:
                if cid not in freq_cache:
                    freq_cache[cid] = db.impressions_for_user_today(conn, cid, uid, day)
                if freq_cache[cid] >= row["freq_cap"]:
                    why = "frequency cap"
            if why is None and use_pacing:
                if cid not in pace_cache:
                    p = pacing.participation_probability(spent, row["daily_budget"], elapsed)
                    pace_cache[cid] = rng.random() < p
                if not pace_cache[cid]:
                    why = "paced out"
        if why:
            if debug is not None:
                debug.append({"ad_id": row["ad_id"], "campaign_id": cid, "skipped": why})
            continue
        imps, clicks = db.ad_stats(conn, row["ad_id"])
        out.append({
            "ad_id": row["ad_id"],
            "campaign_id": cid,
            "bid_type": row["bid_type"],
            "max_cpc": row["max_cpc"],
            "target_cpm": row["target_cpm"],
            "pctr": auction.predicted_ctr(imps, clicks),
            "relevance": rel,
            "headline": row["headline"],
            "description": row["description"],
            "display_url": row["display_url"],
            "landing_url": row["landing_url"],
        })
    return rotate_ads(out, rng)


def rotate_ads(cands, rng=random, explore=EXPLORE):
    """Pick one ad per campaign before the auction.

    Usually the ad with the best predicted CTR. With probability `explore`
    a random one instead, so a new ad still gets impressions and a chance to
    prove itself. Without this, whichever ad got lucky first would win
    forever and the others would never be measured.
    """
    by_campaign = {}
    for c in cands:
        by_campaign.setdefault(c["campaign_id"], []).append(c)
    picked = []
    for cid, ads in by_campaign.items():
        if len(ads) > 1 and rng.random() < explore:
            picked.append(rng.choice(ads))
        else:
            picked.append(max(ads, key=lambda a: (a["pctr"], -a["ad_id"])))
    return picked


def serve(conn, slot="", page="", kw="", uid="", n=1, now=None, rng=random,
          use_pacing=True, want_debug=False):
    """Run one ad request end to end and log the impressions it creates."""
    now = time.time() if now is None else now
    day = db.day_of(now)
    debug = [] if want_debug else None
    cands = eligible_candidates(conn, kw, page, uid, now, rng, use_pacing, debug)
    winners = auction.run_auction(cands, slots=n, reserve_ecpm=RESERVE_ECPM)
    result = []
    for w in winners:
        cost = 0.0
        if w["bid_type"] == "cpm":
            # CPM campaigns pay when the ad is served. Never past the budget.
            left = conn.execute(
                "SELECT daily_budget FROM campaigns WHERE id=?", (w["campaign_id"],)
            ).fetchone()[0] - db.spend_today(conn, w["campaign_id"], day)
            cost = max(0.0, min(w["price"] / 1000.0, left))
        cur = conn.execute(
            """INSERT INTO impressions (ad_id, campaign_id, uid, slot, position, ts, day, price, cost)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (w["ad_id"], w["campaign_id"], uid, slot, w["position"], now, day, w["price"], cost),
        )
        imp_id = cur.lastrowid
        conn.execute("UPDATE ads SET imps = imps + 1 WHERE id=?", (w["ad_id"],))
        if cost:
            db.add_spend(conn, w["campaign_id"], day, cost)
        tok = tokens.sign({"i": imp_id, "a": w["ad_id"], "e": int(now) + TOKEN_TTL})
        ad = {
            "position": w["position"],
            "headline": w["headline"],
            "description": w["description"],
            "display_url": w["display_url"],
            "click_url": "/click?token=" + tok,
            "view_url": "/view?token=" + tok,
        }
        if want_debug:
            ad["debug"] = {
                "ad_id": w["ad_id"], "bid_type": w["bid_type"],
                "bid": auction.own_bid(w), "pctr": round(w["pctr"], 4),
                "relevance": round(w["relevance"], 3),
                "ecpm_rank": round(w["rank"] * 1000, 4), "price": w["price"],
            }
        result.append(ad)
    conn.commit()
    out = {"slot": slot, "ads": result}
    if want_debug:
        out["debug"] = {
            "candidates": [
                {"ad_id": c["ad_id"], "campaign_id": c["campaign_id"],
                 "ecpm_rank": round(auction.ad_rank(c) * 1000, 4)}
                for c in sorted(cands, key=lambda c: -auction.ad_rank(c))
            ],
            "skipped": debug,
        }
    return out


def click(conn, token, now=None):
    """Validate a click token, charge once, return (status, landing_url, note)."""
    now = time.time() if now is None else now
    payload = tokens.verify(token or "")
    if not payload:
        conn.execute("INSERT INTO invalid_clicks (impression_id, reason, ts) VALUES (NULL,'bad signature',?)", (now,))
        conn.commit()
        return 400, None, "bad signature"
    imp = conn.execute(
        """SELECT i.*, a.landing_url, c.bid_type, c.daily_budget
           FROM impressions i JOIN ads a ON a.id = i.ad_id
           JOIN campaigns c ON c.id = i.campaign_id WHERE i.id=?""",
        (payload["i"],),
    ).fetchone()
    if imp is None or imp["ad_id"] != payload["a"]:
        conn.execute("INSERT INTO invalid_clicks (impression_id, reason, ts) VALUES (?,'unknown impression',?)", (payload["i"], now))
        conn.commit()
        return 404, None, "unknown impression"
    landing = imp["landing_url"]
    if now > payload["e"]:
        conn.execute("INSERT INTO invalid_clicks (impression_id, reason, ts) VALUES (?,'expired',?)", (imp["id"], now))
        conn.commit()
        return 302, landing, "expired, not charged"
    dup = conn.execute("SELECT 1 FROM clicks WHERE impression_id=?", (imp["id"],)).fetchone()
    if dup:
        conn.execute("INSERT INTO invalid_clicks (impression_id, reason, ts) VALUES (?,'duplicate',?)", (imp["id"], now))
        conn.commit()
        return 302, landing, "duplicate, not charged"
    cost = 0.0
    if imp["bid_type"] == "cpc":
        # Charge the second price set at auction time, never past the budget.
        day = db.day_of(now)
        left = imp["daily_budget"] - db.spend_today(conn, imp["campaign_id"], day)
        cost = max(0.0, min(imp["price"], left))
    conn.execute(
        "INSERT INTO clicks (impression_id, ad_id, campaign_id, uid, ts, day, cost) VALUES (?,?,?,?,?,?,?)",
        (imp["id"], imp["ad_id"], imp["campaign_id"], imp["uid"], now, db.day_of(now), cost),
    )
    conn.execute("UPDATE ads SET clicks = clicks + 1 WHERE id=?", (imp["ad_id"],))
    if cost:
        db.add_spend(conn, imp["campaign_id"], db.day_of(now), cost)
    conn.commit()
    return 302, landing, "charged %.2f" % cost


def view(conn, token):
    """Viewability beacon: mark the impression as viewed (50% for 1s)."""
    payload = tokens.verify(token or "")
    if not payload:
        return False
    conn.execute("UPDATE impressions SET viewed=1 WHERE id=? AND ad_id=?", (payload["i"], payload["a"]))
    conn.commit()
    return True


def report(conn, day=None):
    """Per campaign totals. day=None means all time."""
    where, args = "", ()
    if day:
        where, args = " AND day=?", (day,)
    rows = []
    for c in conn.execute("SELECT c.*, v.name AS advertiser FROM campaigns c JOIN advertisers v ON v.id=c.advertiser_id ORDER BY c.id"):
        imps, viewed, imp_cost = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(viewed),0), COALESCE(SUM(cost),0) FROM impressions WHERE campaign_id=?" + where,
            (c["id"],) + args).fetchone()
        clicks, clk_cost = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(cost),0) FROM clicks WHERE campaign_id=?" + where,
            (c["id"],) + args).fetchone()
        spend = imp_cost + clk_cost
        rows.append({
            "campaign_id": c["id"], "campaign": c["name"], "advertiser": c["advertiser"],
            "bid_type": c["bid_type"], "daily_budget": c["daily_budget"],
            "impressions": imps, "viewable": viewed, "clicks": clicks,
            "ctr": round(clicks / imps, 4) if imps else 0.0,
            "spend": round(float(spend), 2),
            "avg_cpc": round(clk_cost / clicks, 2) if clicks else 0.0,
            "ecpm": round(spend / imps * 1000, 2) if imps else 0.0,
        })
    invalid = conn.execute("SELECT reason, COUNT(*) AS n FROM invalid_clicks GROUP BY reason").fetchall()
    return {"day": day or "all", "campaigns": rows,
            "invalid_clicks": {r["reason"]: r["n"] for r in invalid}}
