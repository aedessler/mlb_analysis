#!/usr/bin/env python3
"""Analyze MLB play-by-play data: how often each team gets a runner on third base
and fails to score that runner, split by the number of outs when the runner first
reaches third (0, 1, or 2 outs).

Data source: the free, no-auth MLB Stats API (statsapi.mlb.com).
  - Schedule (gamePks + team names + status):
      /api/v1/schedule?sportId=1&season=YYYY&gameType=R
  - Play-by-play (runner movements + out counts):
      /api/v1/game/{gamePk}/playByPlay

A runner "reaches third" when a play's runner movement ends at "3B". The out bucket
is the out count at the START of that play ("reached third with N outs"). The runner
is counted as a success if that same runner later scores in the same half-inning,
otherwise it is a failure (stranded, picked off, caught stealing, inning ended, etc.).
"""

import argparse
import csv
import json
import os
import sys
import time
from collections import defaultdict

import requests

API = "https://statsapi.mlb.com"
SESSION = requests.Session()


def get_json(url, params=None, retries=3, backoff=1.5):
    """GET a URL and return parsed JSON, with light retry/backoff."""
    last_err = None
    for attempt in range(retries):
        try:
            resp = SESSION.get(url, params=params, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except Exception as err:  # network hiccup, 5xx, etc.
            last_err = err
            time.sleep(backoff * (attempt + 1))
    raise RuntimeError(f"failed to GET {url}: {last_err}")


def fetch_schedule(season, game_type, start_date, end_date):
    """Return list of (gamePk, home_name, away_name) for completed games."""
    params = {"sportId": 1, "season": season, "gameType": game_type}
    if start_date:
        params["startDate"] = start_date
    if end_date:
        params["endDate"] = end_date
    data = get_json(f"{API}/api/v1/schedule", params=params)
    games = []
    for date in data.get("dates", []):
        for g in date.get("games", []):
            status = g.get("status", {})
            # Only completed games have full, final play-by-play.
            if status.get("abstractGameState") != "Final":
                continue
            teams = g.get("teams", {})
            home = teams.get("home", {}).get("team", {}).get("name")
            away = teams.get("away", {}).get("team", {}).get("name")
            pk = g.get("gamePk")
            if pk and home and away:
                games.append((pk, home, away))
    return games


def fetch_pbp(game_pk, cache_dir):
    """Return playByPlay JSON for a game, using an on-disk cache."""
    cache_path = None
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        cache_path = os.path.join(cache_dir, f"{game_pk}.json")
        if os.path.exists(cache_path):
            try:
                with open(cache_path) as fh:
                    return json.load(fh)
            except (OSError, ValueError):
                pass  # corrupt cache -> refetch
    data = get_json(f"{API}/api/v1/game/{game_pk}/playByPlay")
    if cache_path:
        try:
            with open(cache_path, "w") as fh:
                json.dump(data, fh)
        except OSError:
            pass
    return data


def process_game(pbp, home, away, opportunities, failures):
    """Update counters from one game's play-by-play.

    opportunities[team][outs] / failures[team][outs] are nested dicts keyed by
    outs-bucket (0, 1, 2).
    """
    plays = pbp.get("allPlays", [])

    cur_inning_key = None
    current_outs = 0
    third_runners = {}  # runner_id -> outs at start of play when first reached 3B
    scored = set()      # runner_ids who scored this half-inning
    batting_team = None

    def flush():
        if not batting_team:
            return
        for rid, bucket in third_runners.items():
            opportunities[batting_team][bucket] += 1
            if rid not in scored:
                failures[batting_team][bucket] += 1

    for play in plays:
        about = play.get("about", {})
        inning = about.get("inning")
        is_top = about.get("isTopInning")
        key = (inning, is_top)

        if key != cur_inning_key:
            # New half-inning: flush the previous one, then reset state.
            flush()
            cur_inning_key = key
            current_outs = 0
            third_runners = {}
            scored = set()
            batting_team = away if is_top else home

        start_outs = current_outs
        for r in play.get("runners", []):
            details = r.get("details", {})
            runner = details.get("runner", {})
            rid = runner.get("id")
            end = r.get("movement", {}).get("end")
            if rid is None:
                continue
            if end == "3B" and rid not in third_runners and start_outs in (0, 1, 2):
                third_runners[rid] = start_outs
            elif end == "score":
                scored.add(rid)

        # count.outs is the out total AFTER the play completes
        out_after = play.get("count", {}).get("outs")
        if out_after is not None:
            current_outs = out_after

    flush()  # flush the final half-inning


def main():
    parser = argparse.ArgumentParser(
        description="Per-team rate of stranding a runner that reached third base, "
        "split by outs when the runner arrived at third."
    )
    parser.add_argument("--season", type=int, default=2026, help="Season year (default 2026)")
    parser.add_argument("--game-type", default="R", help="Game type code (default R = regular season)")
    parser.add_argument("--start-date", help="Filter start date YYYY-MM-DD")
    parser.add_argument("--end-date", help="Filter end date YYYY-MM-DD")
    parser.add_argument("--team", help="Only include games involving teams matching this substring")
    parser.add_argument("--limit", type=int, help="Cap number of games processed (for testing)")
    parser.add_argument("--out", default=None, help="CSV output path")
    parser.add_argument("--cache-dir", default="./cache", help="Directory for cached play-by-play JSON")
    args = parser.parse_args()

    out_path = args.out or f"runner_on_third_{args.season}.csv"

    print(f"Fetching schedule for {args.season} (gameType={args.game_type})...", file=sys.stderr)
    games = fetch_schedule(args.season, args.game_type, args.start_date, args.end_date)

    if args.team:
        needle = args.team.lower()
        games = [g for g in games if needle in g[1].lower() or needle in g[2].lower()]
    if args.limit:
        games = games[: args.limit]

    print(f"Processing {len(games)} completed games...", file=sys.stderr)

    opportunities = defaultdict(lambda: {0: 0, 1: 0, 2: 0})
    failures = defaultdict(lambda: {0: 0, 1: 0, 2: 0})

    for i, (pk, home, away) in enumerate(games, 1):
        try:
            pbp = fetch_pbp(pk, args.cache_dir)
            process_game(pbp, home, away, opportunities, failures)
        except Exception as err:
            print(f"  ! skipping game {pk}: {err}", file=sys.stderr)
        if i % 50 == 0 or i == len(games):
            print(f"  ...{i}/{len(games)} games", file=sys.stderr)

    # Build sorted rows.
    teams = sorted(opportunities.keys())
    rows = []  # (team, outs_label, opp, fail, fail_pct)
    for team in teams:
        t_opp = t_fail = 0
        for outs in (0, 1, 2):
            opp = opportunities[team][outs]
            fail = failures[team][outs]
            t_opp += opp
            t_fail += fail
            pct = (100.0 * fail / opp) if opp else 0.0
            rows.append((team, str(outs), opp, fail, pct))
        tpct = (100.0 * t_fail / t_opp) if t_opp else 0.0
        rows.append((team, "Total", t_opp, t_fail, tpct))

    # Write CSV.
    with open(out_path, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "team", "outs_when_reached_third", "opportunities",
            "failed_to_score", "fail_pct",
        ])
        for team, outs, opp, fail, pct in rows:
            writer.writerow([team, outs, opp, fail, f"{pct:.1f}"])
    print(f"\nWrote {out_path}", file=sys.stderr)

    # Print console table.
    if not rows:
        print("No data (no completed games matched the filters).")
        return
    header = f"{'Team':<24} {'Outs':>5} {'Opps':>6} {'Failed':>7} {'Fail%':>7}"
    print()
    print(header)
    print("-" * len(header))
    for team, outs, opp, fail, pct in rows:
        team_label = team if outs == "0" else ""
        sep = "" if outs != "Total" else ""
        print(f"{team_label:<24} {outs:>5} {opp:>6} {fail:>7} {pct:>6.1f}%")
        if outs == "Total":
            print("-" * len(header))


if __name__ == "__main__":
    main()
