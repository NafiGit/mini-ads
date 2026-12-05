"""The auction: predicted CTR, relevance, ad rank and generalized second price.

This is a teaching model. Google describes Ad Rank as built from your bid,
ad quality, thresholds, context and more, but it does not publish a formula.
The maths here is a simple, common textbook version so you can see the moving
parts: score = bid x predicted CTR x relevance, and each winner pays just
enough to keep its position.
"""

import re

# Bayesian prior for CTR: like starting every ad with A clicks out of A+B views.
# A=1, B=99 means a new ad is assumed to have a 1% CTR until data says otherwise.
PRIOR_CLICKS = 1.0
PRIOR_NON_CLICKS = 99.0

# Smallest step a winner pays above the price that would tie the next ad.
MIN_INCREMENT = 0.01

# Relevance score when the page category matches but no keyword does.
CATEGORY_MATCH = 0.75


def predicted_ctr(impressions, clicks, a=PRIOR_CLICKS, b=PRIOR_NON_CLICKS):
    """Smoothed CTR: (clicks + a) / (impressions + a + b).

    With no data this is a / (a + b). As impressions grow, the prior fades
    and the estimate moves toward the real clicks / impressions.
    """
    return (clicks + a) / (impressions + a + b)


def tokens(text):
    return set(t for t in re.split(r"[^a-z0-9]+", (text or "").lower()) if t)


def split_list(csv_text):
    return [p.strip().lower() for p in (csv_text or "").split(",") if p.strip()]


def relevance(query, page_category, keywords_csv, categories_csv):
    """How well a campaign's targeting fits this request, from 0 to 1.

    1.0   the query equals one of the campaign keywords
    0.5+  some words overlap (0.5 + 0.5 x Jaccard overlap of the best keyword)
    0.75  only the page category matches
    0     nothing matches, so the campaign is not eligible
    """
    q = (query or "").strip().lower()
    q_tokens = tokens(q)
    kw_score = 0.0
    for phrase in split_list(keywords_csv):
        if q and phrase == q:
            kw_score = 1.0
            break
        p_tokens = tokens(phrase)
        if q_tokens and p_tokens:
            overlap = len(q_tokens & p_tokens) / len(q_tokens | p_tokens)
            if overlap > 0:
                kw_score = max(kw_score, 0.5 + 0.5 * overlap)
    cat_score = 0.0
    if page_category and page_category.strip().lower() in split_list(categories_csv):
        cat_score = CATEGORY_MATCH
    return max(kw_score, cat_score)


def bid_per_impression(c):
    """Turn a CPC or CPM bid into money per single impression."""
    if c["bid_type"] == "cpm":
        return c["target_cpm"] / 1000.0
    return c["max_cpc"] * c["pctr"]


def quality(c):
    """The multiplier that turns this ad's bid into its rank.

    For a CPC ad the bid is per click, so quality = pCTR x relevance.
    For a CPM ad the bid is already per impression (after dividing by
    1000), so quality = relevance / 1000 applied to the CPM number.
    """
    if c["bid_type"] == "cpm":
        return c["relevance"] / 1000.0
    return c["pctr"] * c["relevance"]


def ad_rank(c):
    """Expected value of showing this ad once, weighted by relevance."""
    return bid_per_impression(c) * c["relevance"]


def own_bid(c):
    return c["target_cpm"] if c["bid_type"] == "cpm" else c["max_cpc"]


def run_auction(candidates, slots=1, reserve_ecpm=0.0):
    """Rank candidates and price the winners with generalized second price.

    candidates: list of dicts with ad_id, campaign_id, bid_type, max_cpc,
    target_cpm, pctr and relevance.
    slots: how many ads the page can show.
    reserve_ecpm: floor, in money per 1000 impressions of ad rank. Ads below
    it never win, and the last winner pays at least the floor.

    Each winner pays the smallest bid that would still beat the ad ranked
    just below it: next_rank / own_quality + MIN_INCREMENT, never more than
    its own bid. The price is per click for CPC ads and per 1000 impressions
    for CPM ads.
    """
    reserve_rank = reserve_ecpm / 1000.0
    scored = []
    for c in candidates:
        if c["relevance"] <= 0:
            continue
        c = dict(c)
        c["rank"] = ad_rank(c)
        if c["rank"] <= 0 or c["rank"] < reserve_rank:
            continue
        scored.append(c)

    # Keep only the best ad of each campaign, so one advertiser cannot
    # take two positions on the same page.
    best = {}
    for c in scored:
        cur = best.get(c["campaign_id"])
        if cur is None or (c["rank"], -c["ad_id"]) > (cur["rank"], -cur["ad_id"]):
            best[c["campaign_id"]] = c
    ranked = sorted(best.values(), key=lambda c: (-c["rank"], c["ad_id"]))

    winners = []
    for i, c in enumerate(ranked[:slots]):
        if i + 1 < len(ranked):
            next_rank = max(ranked[i + 1]["rank"], reserve_rank)
        else:
            next_rank = reserve_rank
        raw = next_rank / quality(c)
        price = min(own_bid(c), round(raw + MIN_INCREMENT, 2))
        c["price"] = price
        c["position"] = i + 1
        winners.append(c)
    return winners
