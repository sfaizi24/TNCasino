"""Which head-to-head games a week's markets price: every matchup in the regular season, and in a playoff week only
the round's games on the road to the title, read from Sleeper's winners bracket. Simulate, odds, playoffs and
validate all take the week's games from week_pairs, so they agree on which teams are in play."""

import json
import sqlite3
from dataclasses import dataclass

from pipeline.steps.league import load_league_settings


@dataclass(frozen=True)
class Game:
    match_id: int
    round: int
    team1: int | None  # a roster id, None until the games feeding this one are decided
    team2: int | None
    team1_from: dict | None  # {"w": m} for the winner of game m, {"l": m} for its loser, None for a seeded team
    team2_from: dict | None


def week_pairs(conn: sqlite3.Connection, league_id: str, week: int) -> list[tuple[int, int]]:
    """The week's games as roster pairs, lower roster first."""
    league = load_league_settings(conn, league_id)
    if week < league.playoff_week_start:
        return matchup_pairs(conn, league_id, week)
    return title_pairs(load_bracket(conn, league_id), week - league.playoff_week_start + 1)


def matchup_pairs(conn: sqlite3.Connection, league_id: str, week: int) -> list[tuple[int, int]]:
    rows = conn.execute(
        "SELECT matchup_id_number, roster_id FROM matchups "
        "WHERE league_id = ? AND week = ? AND matchup_id_number IS NOT NULL "
        "ORDER BY matchup_id_number, roster_id",
        (league_id, week),
    )
    rosters_by_matchup = {}
    for row in rows:
        rosters_by_matchup.setdefault(row["matchup_id_number"], []).append(row["roster_id"])
    return [tuple(rosters) for rosters in rosters_by_matchup.values() if len(rosters) == 2]


def load_bracket(conn: sqlite3.Connection, league_id: str) -> list[Game]:
    stored = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'winners_bracket'").fetchone()
    rows = []
    if stored is not None:
        rows = conn.execute(
            "SELECT * FROM winners_bracket WHERE league_id = ? ORDER BY round, match_id", (league_id,)
        ).fetchall()
    if not rows:
        raise LookupError(f"league.db has no winners bracket for league {league_id}; run the league step")
    return [
        Game(
            match_id=row["match_id"],
            round=row["round"],
            team1=row["team1"],
            team2=row["team2"],
            team1_from=json.loads(row["team1_from"]),
            team2_from=json.loads(row["team2_from"]),
        )
        for row in rows
    ]


def title_games(games: list[Game]) -> list[Game]:
    """The games on the road to the title: each side is a seeded team or the winner of another such game, which
    leaves out the games for third, fifth and seventh place."""
    on_the_road = set()
    for game in sorted(games, key=lambda game: (game.round, game.match_id)):
        sides = (game.team1_from, game.team2_from)
        if all(side is None or side.get("w") in on_the_road for side in sides):
            on_the_road.add(game.match_id)
    return [game for game in games if game.match_id in on_the_road]


def title_pairs(games: list[Game], round_number: int) -> list[tuple[int, int]]:
    """The round's title games as roster pairs, lower roster first, in the bracket's order."""
    pairs = []
    for game in title_games(games):
        if game.round != round_number:
            continue
        if game.team1 is None or game.team2 is None:
            raise LookupError(
                f"the bracket has not set game {game.match_id} of round {round_number}; "
                "rerun the league step once last week is final"
            )
        pairs.append(tuple(sorted((game.team1, game.team2))))
    if not pairs:
        raise LookupError(f"the winners bracket has no round {round_number}")
    return pairs
