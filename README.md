# MLB — Runner on Third, Failed to Score

A Python script that reads MLB play-by-play data and computes, **for each team**, how
often a baserunner reaches third base but is **not** scored — split by the number of
outs at the moment that runner first arrives at third (**0, 1, or 2 outs**).

This is a situational-hitting / base-running metric: a runner on third with fewer than
two outs is one of the most valuable offensive states in baseball, and the rate at
which a team strands those runners says a lot about its contact hitting and clutch
performance.

## The exercise

> Read play-by-play data from MLB and calculate, for each team, how often they get a
> runner on third base and fail to score that runner, segregated by when the runner
> first gets on third (0, 1, or 2 outs).

### What counts as an "opportunity"

A runner counts as having **reached third** when a play's runner movement *ends* at
`3B` — i.e. the runner is standing on third base at the end of a plate appearance or
mid-PA event (steal, wild pitch, etc.). A runner who merely rounds third on his way home
(e.g. scoring from first on a double) is **not** counted, because he was never *on* third.

### What counts as a "failure"

For each runner who reaches third, we check whether **that same runner** scores later in
the **same half-inning**. If he does not — stranded at inning's end, picked off, caught
stealing, thrown out, or out on the bases — it is counted as a failure to score.

### The out buckets

Each opportunity is bucketed by the number of outs **at the start of the play on which
the runner reaches third** ("reached third with N outs"). This is the intuitive reading
of "when the runner first gets on third."

## Data source

The free, public **MLB Stats API** (`statsapi.mlb.com`) — no API key required:

| Purpose | Endpoint |
| --- | --- |
| Schedule (gamePks, team names, status) | `/api/v1/schedule?sportId=1&season=YYYY&gameType=R` |
| Play-by-play (runner movements, out counts) | `/api/v1/game/{gamePk}/playByPlay` |

Only **completed** games (`status.abstractGameState == "Final"`) are processed. Team
names come from the schedule; the play-by-play endpoint supplies the per-play runner
movements and out counts.

## Algorithm

For each game, plays are walked in order and grouped by half-inning. The batting team is
the away team in the top half, the home team in the bottom half. Within each half-inning
the script tracks:

- `current_outs` — reset to 0 at the start of each half-inning, updated to
  `play.count.outs` (the out total *after* each play).
- `third_runners` — `{runner_id: outs_at_arrival}`, recorded the first time a runner's
  movement ends at `3B`.
- `scored` — the set of runner IDs who scored (`movement.end == "score"`) that inning.

At the end of each half-inning, every tracked runner adds one opportunity to its team's
bucket; if the runner is not in `scored`, it also adds one failure.

> Note: the play-by-play `about` object has no `outs` field, so start-of-play outs are
> tracked manually from each play's resulting `count.outs`.

## Usage

Requires Python 3 and `requests` (standard library otherwise — no other dependencies).

```bash
# Full current season (default --season 2026, regular season)
python3 runner_on_third.py

# A specific completed season
python3 runner_on_third.py --season 2025

# A date range
python3 runner_on_third.py --start-date 2026-04-01 --end-date 2026-04-30

# A single team
python3 runner_on_third.py --team "Yankees"

# Quick test: cap the number of games
python3 runner_on_third.py --limit 15
```

### Options

| Flag | Default | Description |
| --- | --- | --- |
| `--season` | `2026` | Season year |
| `--game-type` | `R` | Game type code (`R` = regular season) |
| `--start-date` | — | Filter start date `YYYY-MM-DD` |
| `--end-date` | — | Filter end date `YYYY-MM-DD` |
| `--team` | — | Only games involving teams matching this substring |
| `--limit` | — | Cap the number of games processed |
| `--out` | `runner_on_third_<season>.csv` | CSV output path |
| `--cache-dir` | `./cache` | Directory for cached play-by-play JSON |

Each game's play-by-play JSON is cached under `--cache-dir`, so re-runs and follow-up
queries are fast and don't re-hit the API.

## Output

The script writes a CSV and prints a formatted table to the console. For each team there
are three rows (outs = 0, 1, 2) plus a `Total` row:

```
team,outs_when_reached_third,opportunities,failed_to_score,fail_pct
Atlanta Braves,0,83,12,14.5
Atlanta Braves,1,114,46,40.4
Atlanta Braves,2,89,42,47.2
Atlanta Braves,Total,286,100,35.0
...
```

- `opportunities` — runners who reached third in that out state
- `failed_to_score` — those who did not score
- `fail_pct` — `failed_to_score / opportunities`, as a percentage

As expected, fail rates rise with the out count (a runner on third with no outs scores far
more often than one who arrives with two outs).

## Files

| Path | Description |
| --- | --- |
| `runner_on_third.py` | The analysis script |
| `runner_on_third_<season>.csv` | Generated results |
| `cache/` | Cached play-by-play JSON (one file per gamePk) |
