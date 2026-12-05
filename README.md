# mini-ads

A tiny, readable ad server you can run on a laptop. It does the core jobs of a
search and display ad system like Google Ads, in under 800 lines of Python
standard library code plus a small JavaScript tag:

* advertisers, campaigns and ads, managed through a small JSON API
* an ad request endpoint and a publisher JavaScript tag
* an auction: eligibility, predicted CTR, relevance, reserve price and
  generalized second price (GSP) across several slots
* signed click links, click charging and a duplicate click rule
* a viewability beacon (50% of the ad on screen for 1 second)
* daily budget pacing
* reporting as JSON and a small HTML dashboard
* a simulation that shows CTR learning and pacing working, and unit tests

It is a teaching project. The auction maths is a common textbook model, not
Google's real formula, which Google does not publish. See
[Limitations](#limitations-vs-real-google-ads).

This repo goes with the BlogLLM series
[How Online Ads Work](https://blogllm.com/series/how-online-ads-work), part 7:
[Build your own Google Ads clone](https://blogllm.com/p/build-your-own-google-ads-clone).

## Architecture

```mermaid
flowchart LR
    P[Publisher page with tag.js] ==>|GET /serve| S[server.py]
    S ==> E[engine.py: eligibility, pacing]
    E ==> A[auction.py: rank and GSP price]
    E ==> D[(SQLite)]
    S ==>|ads JSON with signed links| P
    P ==>|POST /view after 50% for 1s| S
    U[Reader clicks] ==>|GET /click?token| S
    S ==>|302| L[Advertiser landing page]
    R[Dashboard] ==>|GET /report| S
```

| File | Job |
|:-|:-|
| `miniads/auction.py` | predicted CTR, relevance, ad rank, GSP pricing. Pure functions. |
| `miniads/pacing.py` | probabilistic budget throttle |
| `miniads/tokens.py` | HMAC SHA256 signed click and view tokens |
| `miniads/engine.py` | eligibility, ad rotation, serving, click charging, reports |
| `miniads/db.py` | SQLite schema and queries |
| `miniads/server.py` | HTTP routes and the JSON CRUD API |
| `static/tag.js` | publisher tag: fills slots, renders ads, sends the view beacon |
| `static/demo.html` | a demo publisher page using the tag |
| `static/dashboard.html` | report table |
| `scripts/seed.py` | demo advertisers, campaigns and ads |
| `scripts/simulate.py` | 10,000 simulated requests with hidden true CTRs |
| `scripts/demo_curl.sh` | walks through every endpoint with curl |
| `tests/test_miniads.py` | unit tests |

## Quick start

Needs Python 3.8 or newer. No packages to install.

```sh
python3 scripts/seed.py              # creates miniads.db with demo data
python3 -m miniads.server            # http://127.0.0.1:8080
```

Then open:

* http://127.0.0.1:8080/static/demo.html for the publisher demo page
* http://127.0.0.1:8080/dashboard for the report

In another terminal:

```sh
sh scripts/demo_curl.sh              # serve, view, click, duplicate, tamper, report
python3 scripts/simulate.py          # one simulated day with pacing
python3 scripts/simulate.py 10000 nopacing
python3 -m unittest discover -s tests
```

Settings come from environment variables:

| Variable | Default | Meaning |
|:-|:-|:-|
| `MINIADS_PORT` | `8080` | HTTP port |
| `MINIADS_DB` | `miniads.db` | SQLite file |
| `MINIADS_SECRET` | a dev only value in `tokens.py` | HMAC key for click links. Set your own outside local dev. |
| `MINIADS_QUIET` | unset | `1` turns off request logs |

## API

| Method and path | What it does |
|:-|:-|
| `GET /serve?slot=&page=&kw=&uid=&n=&debug=` | Runs an auction. `kw` is the search query, `page` the page category, `uid` a user id for frequency caps, `n` the number of ads (1 to 4). `debug=1` adds ranks and prices. |
| `GET /click?token=` | Checks the signature, charges the click once, then 302 to the landing URL. |
| `GET or POST /view?token=` | Marks the impression as viewable. Returns 204. |
| `GET /report?day=YYYY-MM-DD` | Impressions, viewable, clicks, CTR, spend, avg CPC and eCPM per campaign. No `day` means all time. |
| `GET /dashboard` | HTML view of the report. |
| `GET, POST /api/advertisers` | List or create. |
| `GET, POST /api/campaigns` | List or create. |
| `GET, POST /api/ads` | List or create. |
| `GET, PATCH, DELETE /api/<resource>/<id>` | Read, update or delete one row. |

Campaign fields: `advertiser_id`, `name`, `daily_budget`, `bid_type` (`cpc` or
`cpm`), `max_cpc`, `target_cpm`, `start_date`, `end_date` (YYYY-MM-DD, UTC),
`keywords` and `categories` (comma separated), `freq_cap` (impressions per
user per day, 0 for none), `active`.

Ad fields: `campaign_id`, `headline`, `description`, `display_url`,
`landing_url`.

The API has no authentication. Run it on localhost only, or put it behind
your own auth.

### Publisher tag

```html
<div data-miniads-slot="top" data-page="sports" data-kw="running shoes" data-n="2"></div>
<script src="http://127.0.0.1:8080/static/tag.js" async></script>
```

The tag uses `IntersectionObserver` and sends the view beacon once at least
half of the ad's pixels have been in view for one continuous second, which is
the display ad rule in the IAB and MRC viewable impression guidelines.

## How the auction works

For every request:

1. **Eligibility.** A campaign enters only if its keywords or page categories
   match, today is inside its start and end dates, it has at least one maximum
   charge of budget left, the user is under its frequency cap, and the pacing
   throttle lets it in.
2. **Ad rotation.** One ad per campaign: usually the one with the best
   predicted CTR, a random one 10% of the time so new ads get measured.
3. **Predicted CTR.** `pCTR = (clicks + 1) / (impressions + 1 + 99)`. A new
   ad starts at 1% and moves toward its real CTR as data comes in.
4. **Relevance.** 1.0 for an exact keyword match, 0.5 to 1.0 for partial word
   overlap, 0.75 for a page category match only.
5. **Ad rank.** `rank = max_cpc x pCTR x relevance` for CPC ads, which is the
   expected money per impression. For CPM ads, `rank = target_cpm / 1000 x
   relevance`. Both are in the same unit, so they compete in one auction.
6. **Reserve.** Ads whose rank is below the floor (0.10 eCPM) are dropped.
7. **GSP price.** Sort by rank. Each winner pays the smallest bid that still
   beats the ad below it: `price = next_rank / (pCTR x relevance) + 0.01`,
   capped at its own bid. The last winner prices against the reserve.

### Worked example

Query `running shoes`, two ad slots, three eligible CPC ads:

| Ad | Max CPC | pCTR | Relevance | Rank (per impression) |
|:-|:-|:-|:-|:-|
| A | 2.00 | 5% | 1.00 | 2.00 x 0.05 x 1.00 = 0.100 |
| B | 3.00 | 2% | 1.00 | 3.00 x 0.02 x 1.00 = 0.060 |
| C | 1.50 | 4% | 0.75 | 1.50 x 0.04 x 0.75 = 0.045 |

* A wins slot 1 even though B bid more, because A is far more likely to be
  clicked. A pays `0.060 / (0.05 x 1.00) + 0.01 = 1.21` per click.
* B wins slot 2 and pays `0.045 / (0.02 x 1.00) + 0.01 = 2.26` per click.
* C gets nothing.

This example is a unit test (`test_worked_example_two_slots`).

### Pacing

`target = daily_budget x (fraction of day passed + 0.02)`. If spend is at or
under target the campaign enters every auction. If it is ahead, it enters with
probability `(target / spend) ^ 4`. The simulation shows the effect: without
pacing the two shoe campaigns ran out of budget at about 03:24 and 06:12
simulated time; with pacing they lasted until about 19:54 and 16:36.

## Limitations vs real Google Ads

This is the skeleton, not the animal. Real systems add, among much else:

* Machine learned click and conversion prediction with many signals, not a
  per ad smoothed average. Position bias is ignored here.
* Google's Ad Rank also uses ad rank thresholds, the context of the search and
  the expected impact of assets, and Google does not publish the formula.
* Conversion tracking and automated bidding (Smart Bidding).
* Real invalid traffic detection. Here it is only "one charge per impression"
  and signed, expiring links.
* Budgets that can spend up to twice the daily amount on some days, with a
  monthly limit, as Google documents. Here a campaign never passes its daily
  budget.
* Separate auctions and exchanges for display (AdX, OpenRTB), privacy rules,
  consent, brand safety, creative review, many currencies and time zones,
  scale and latency budgets.
* Day boundaries here are UTC only. Click costs are checked against the budget
  at click time, so a busy campaign can stop a little below its budget.

## References

* Google Ads Help, [About Ad Rank](https://support.google.com/google-ads/answer/1722122?hl=)
* Google Ads Help, [Actual cost per click (CPC)](https://support.google.com/google-ads/answer/6297?hl=en-AU&ref_topic=24937)
* Google Ads Help, [About spending limits](https://support.google.com/google-ads/answer/10486637)
* MRC and IAB, [Viewable Ad Impression Measurement Guidelines](https://www.iab.com/wp-content/uploads/2015/06/MRC-Viewable-Ad-Impression-Measurement-Guideline.pdf)
* Edelman, Ostrovsky and Schwarz, [Internet Advertising and the Generalized Second Price Auction](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=861164), American Economic Review, 2007

## License

MIT, see [LICENSE](LICENSE).
