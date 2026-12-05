"""Budget pacing: spread a daily budget across the day.

Without pacing, a campaign with lots of matching traffic spends its whole
budget in the first hours and vanishes for the rest of the day. This module
uses probabilistic throttling: when a campaign has spent more than its share
of the budget for the time of day, it skips some auctions on purpose.
"""

# Let a campaign run this far ahead of the straight line before throttling,
# as a fraction of the daily budget. Stops a single early click from
# switching the campaign off.
SLACK = 0.02

# How hard the throttle bites once a campaign is ahead of schedule.
STEEPNESS = 4


def elapsed_fraction(ts):
    """Share of the current UTC day that has passed, from 0 to 1."""
    return (ts % 86400) / 86400.0


def participation_probability(spent, budget, elapsed, slack=SLACK, steepness=STEEPNESS):
    """Chance that the campaign enters this auction.

    target = budget x (elapsed + slack) is where spend "should" be by now.
    At or under target: always enter. Over target: enter with probability
    (target / spent) ** steepness, so the further ahead it is, the more
    auctions it sits out.
    """
    if budget <= 0:
        return 0.0
    target = budget * min(1.0, elapsed + slack)
    if spent <= target:
        return 1.0
    return (target / spent) ** steepness
