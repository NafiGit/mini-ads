import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from miniads import auction, db, engine, pacing, tokens  # noqa: E402
from scripts.seed import seed  # noqa: E402

DAY0 = 1796083200  # 2026-12-01 00:00:00 UTC


def cand(ad_id, bid, pctr, rel, bid_type="cpc", campaign_id=None):
    return {"ad_id": ad_id, "campaign_id": campaign_id or ad_id, "bid_type": bid_type,
            "max_cpc": bid if bid_type == "cpc" else 0.0,
            "target_cpm": bid if bid_type == "cpm" else 0.0,
            "pctr": pctr, "relevance": rel}


class AuctionTests(unittest.TestCase):
    def test_predicted_ctr_prior_and_convergence(self):
        self.assertAlmostEqual(auction.predicted_ctr(0, 0), 0.01)
        self.assertAlmostEqual(auction.predicted_ctr(100000, 5000), 5001 / 100100)

    def test_relevance(self):
        self.assertEqual(auction.relevance("running shoes", "", "running shoes, boots", ""), 1.0)
        self.assertEqual(auction.relevance("", "sports", "x", "sports, health"), 0.75)
        self.assertEqual(auction.relevance("bike", "news", "running shoes", "sports"), 0.0)
        partial = auction.relevance("red running shoes", "", "running shoes", "")
        self.assertAlmostEqual(partial, 0.5 + 0.5 * 2 / 3)

    def test_worked_example_two_slots(self):
        # The example from the README.
        ads = [cand(1, 2.00, 0.05, 1.0), cand(2, 3.00, 0.02, 1.0), cand(3, 1.50, 0.04, 0.75)]
        w = auction.run_auction(ads, slots=2)
        self.assertEqual([x["ad_id"] for x in w], [1, 2])
        self.assertEqual(w[0]["price"], 1.21)   # 0.060 / 0.05 + 0.01
        self.assertEqual(w[1]["price"], 2.26)   # 0.045 / 0.02 + 0.01

    def test_winner_never_pays_more_than_bid(self):
        ads = [cand(1, 1.00, 0.05, 1.0), cand(2, 5.00, 0.01, 1.0)]  # ranks 0.050 and 0.050
        w = auction.run_auction(ads, slots=1)
        self.assertLessEqual(w[0]["price"], 1.00)

    def test_price_keeps_position(self):
        # Paying `price` instead of the bid must still beat the next rank.
        rng = random.Random(1)
        for _ in range(500):
            ads = [cand(i, round(rng.uniform(0.1, 3), 2), rng.uniform(0.005, 0.08),
                        rng.choice([0.6, 0.75, 1.0])) for i in range(1, 6)]
            w = auction.run_auction(ads, slots=3)
            ranks = sorted((auction.ad_rank(a) for a in ads), reverse=True)
            for i, x in enumerate(w):
                nxt = ranks[i + 1] if i + 1 < len(ranks) else 0
                if x["price"] < x["max_cpc"]:
                    self.assertGreaterEqual(x["price"] * x["pctr"] * x["relevance"], nxt - 1e-9)

    def test_gsp_prices_fall_down_the_page(self):
        ads = [cand(i, 1.0, ctr, 1.0) for i, ctr in [(1, 0.08), (2, 0.06), (3, 0.04), (4, 0.02)]]
        w = auction.run_auction(ads, slots=3)
        self.assertEqual([x["position"] for x in w], [1, 2, 3])
        self.assertEqual([x["price"] for x in w], [0.76, 0.68, 0.51])

    def test_reserve_price(self):
        ads = [cand(1, 0.01, 0.01, 1.0)]  # eCPM rank 0.1
        self.assertEqual(auction.run_auction(ads, reserve_ecpm=0.5), [])
        w = auction.run_auction([cand(1, 1.00, 0.02, 1.0)], reserve_ecpm=10.0)
        self.assertEqual(w[0]["price"], 0.51)  # 0.010 / 0.02 + 0.01

    def test_one_ad_per_campaign(self):
        ads = [cand(1, 2.0, 0.05, 1.0, campaign_id=9), cand(2, 2.0, 0.04, 1.0, campaign_id=9),
               cand(3, 1.0, 0.01, 1.0)]
        w = auction.run_auction(ads, slots=2)
        self.assertEqual([x["ad_id"] for x in w], [1, 3])

    def test_cpm_and_cpc_compete(self):
        ads = [cand(1, 5.00, 0, 1.0, bid_type="cpm"), cand(2, 0.20, 0.01, 1.0)]  # 0.005 vs 0.002
        w = auction.run_auction(ads, slots=1)
        self.assertEqual(w[0]["ad_id"], 1)
        self.assertEqual(w[0]["price"], 2.01)  # CPM: 0.002 * 1000 / 1.0 + 0.01


class PacingTests(unittest.TestCase):
    def test_on_schedule_always_enters(self):
        self.assertEqual(pacing.participation_probability(10, 100, 0.5), 1.0)

    def test_ahead_of_schedule_throttles(self):
        p = pacing.participation_probability(50, 100, 0.25)
        self.assertAlmostEqual(p, (27 / 50) ** 4)
        self.assertLess(pacing.participation_probability(90, 100, 0.25), p)

    def test_elapsed_fraction(self):
        self.assertAlmostEqual(pacing.elapsed_fraction(DAY0 + 6 * 3600), 0.25)


class TokenTests(unittest.TestCase):
    def test_round_trip(self):
        t = tokens.sign({"i": 5, "a": 2, "e": 99}, b"k")
        self.assertEqual(tokens.verify(t, b"k"), {"i": 5, "a": 2, "e": 99})

    def test_tamper(self):
        t = tokens.sign({"i": 5, "a": 2, "e": 99}, b"k")
        body, sig = t.split(".")
        forged = tokens.sign({"i": 6, "a": 2, "e": 99}, b"k").split(".")[0] + "." + sig
        self.assertIsNone(tokens.verify(forged, b"k"))
        self.assertIsNone(tokens.verify(t, b"other key"))
        self.assertIsNone(tokens.verify("garbage", b"k"))


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(os.path.join(self.tmp.name, "t.db"))
        self.ad_ids = seed(self.conn, "2026-12-01", "2026-12-31")
        self.rng = random.Random(3)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def serve(self, **kw):
        args = dict(kw="running shoes", page="sports", uid="u1", n=1, now=DAY0 + 3600,
                    rng=self.rng, use_pacing=False)
        args.update(kw)
        return engine.serve(self.conn, **args)

    def token(self, out):
        return out["ads"][0]["click_url"].split("token=")[1]

    def test_serve_and_click_charges_once(self):
        out = self.serve()
        self.assertEqual(len(out["ads"]), 1)
        t = self.token(out)
        status, url, note = engine.click(self.conn, t, now=DAY0 + 3605)
        self.assertEqual(status, 302)
        self.assertTrue(url.startswith("https://"))
        self.assertTrue(note.startswith("charged"))
        status, _, note = engine.click(self.conn, t, now=DAY0 + 3606)
        self.assertEqual(note, "duplicate, not charged")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM clicks").fetchone()[0], 1)

    def test_tampered_click_rejected(self):
        t = self.token(self.serve())
        status, url, _ = engine.click(self.conn, t[:-2] + "xx", now=DAY0 + 3605)
        self.assertEqual((status, url), (400, None))

    def test_expired_click_not_charged(self):
        t = self.token(self.serve())
        status, _, note = engine.click(self.conn, t, now=DAY0 + 3600 + engine.TOKEN_TTL + 1)
        self.assertEqual(note, "expired, not charged")

    def test_frequency_cap(self):
        # Stride is capped at 3 impressions per user per day.
        stride = self.conn.execute("SELECT id FROM campaigns WHERE name LIKE 'Stride%'").fetchone()[0]
        for _ in range(6):
            self.serve(kw="trail running shoes", n=2)
        n = db.impressions_for_user_today(self.conn, stride, "u1", "2026-12-01")
        self.assertEqual(n, 3)
        self.assertEqual(db.impressions_for_user_today(self.conn, stride, "u2", "2026-12-01"), 0)

    def test_budget_stops_campaign_and_is_never_exceeded(self):
        self.conn.execute("UPDATE campaigns SET daily_budget = 3.0")
        self.conn.commit()
        for i in range(400):
            out = self.serve(uid="u%d" % i, now=DAY0 + i)
            for ad in out["ads"]:
                engine.click(self.conn, ad["click_url"].split("token=")[1], now=DAY0 + i + 1)
        for row in engine.report(self.conn, "2026-12-01")["campaigns"]:
            self.assertLessEqual(row["spend"], 3.0)
        stride = engine.report(self.conn, "2026-12-01")["campaigns"][0]
        # It stops once less than one max CPC (1.20) is left.
        self.assertGreaterEqual(stride["spend"], 3.0 - 1.20)

    def test_schedule(self):
        self.conn.execute("UPDATE campaigns SET start_date='2027-01-01'")
        self.conn.commit()
        self.assertEqual(self.serve()["ads"], [])

    def test_pacing_throttles_early_spender(self):
        stride = self.conn.execute("SELECT id FROM campaigns WHERE name LIKE 'Stride%'").fetchone()[0]
        db.add_spend(self.conn, stride, "2026-12-01", 30.0)  # 75% of budget by 01:00
        self.conn.commit()
        debug = []
        engine.eligible_candidates(self.conn, "trail running shoes", "sports", "u9", DAY0 + 3600,
                                   random.Random(0), True, debug)
        self.assertIn({"ad_id": self.ad_ids[0], "campaign_id": stride, "skipped": "paced out"}, debug)

    def test_running_total_matches_logs(self):
        for i in range(200):
            out = self.serve(uid="u%d" % i, n=2, now=DAY0 + i, kw="")
            for ad in out["ads"][:1]:
                engine.click(self.conn, ad["click_url"].split("token=")[1], now=DAY0 + i)
        for row in engine.report(self.conn, "2026-12-01")["campaigns"]:
            total = db.spend_today(self.conn, row["campaign_id"], "2026-12-01")
            self.assertAlmostEqual(row["spend"], round(total, 2), places=2)


if __name__ == "__main__":
    unittest.main()
