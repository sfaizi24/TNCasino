import json

import pytest

from pipeline import bracket
from pipeline.db import connect
from pipeline.settings import Settings
from pipeline.steps import league

LEAGUE_ID = "L2026"
LEAGUE_SETTINGS = {
    "playoff_teams": 8,
    "playoff_week_start": 15,
    "waiver_type": 2,
    "waiver_budget": 100,
    "num_teams": 12,
}
# A synthetic twelve-team league whose roster ids are the seeds: eight make a fixed bracket, one round a week, with
# Sleeper's games for third, fifth and seventh place beside the title road.
ROUND_ONE = {1: (1, 8), 2: (4, 5), 3: (2, 7), 4: (3, 6)}
LATER_GAMES = [
    (2, 5, {"w": 1}, {"w": 2}, None),
    (2, 6, {"w": 3}, {"w": 4}, None),
    (2, 7, {"l": 1}, {"l": 2}, None),
    (2, 8, {"l": 3}, {"l": 4}, None),
    (3, 9, {"w": 5}, {"w": 6}, 1),
    (3, 10, {"l": 5}, {"l": 6}, 3),
    (3, 11, {"w": 7}, {"w": 8}, 5),
    (3, 12, {"l": 7}, {"l": 8}, 7),
]
# Round one's upsets put seeds 5 and 6 through; round two goes to seeds 5 and 2.
WINNERS = {1: 1, 2: 5, 3: 2, 4: 6, 5: 5, 6: 2, 7: 4, 8: 3}


def sleeper_bracket(decided: list[int]) -> list[dict]:
    """The winners bracket as Sleeper serves it once the games in `decided` are final."""
    games = [{"r": 1, "m": m, "t1": t1, "t2": t2} for m, (t1, t2) in ROUND_ONE.items()]
    games += [
        {"r": r, "m": m, "t1_from": t1_from, "t2_from": t2_from, "p": p} for r, m, t1_from, t2_from, p in LATER_GAMES
    ]
    by_match = {game["m"]: game for game in games}
    for game in games:
        for side in ("t1", "t2"):
            source = game.get(f"{side}_from")
            if source is None:
                continue
            ((outcome, match_id),) = source.items()
            game[side] = by_match[match_id].get(outcome)
        if game["m"] in decided:
            winner = WINNERS[game["m"]]
            game["w"], game["l"] = winner, game["t2"] if winner == game["t1"] else game["t1"]
    return games


def write_league(settings: Settings, games: list[dict], matchups: list[tuple[int, int | None]] = ()) -> None:
    """The league row, Sleeper's winners bracket and the week's (roster_id, matchup_id) rows in league.db."""
    conn = connect(settings, "league")
    conn.executescript(league.MIRROR_TABLES + league.BRACKET_TABLE)
    conn.execute(
        "INSERT INTO leagues (league_id, name, season, roster_positions, settings) VALUES (?, 'Test', '2026', ?, ?)",
        (settings.league_id, json.dumps(["QB", "RB", "BN"]), json.dumps(LEAGUE_SETTINGS)),
    )
    league.insert_rows(conn, "winners_bracket", [league.bracket_row(settings.league_id, game) for game in games])
    conn.executemany(
        "INSERT INTO matchups (matchup_id, league_id, week, roster_id, matchup_id_number) VALUES (?, ?, ?, ?, ?)",
        [
            (f"{settings.week}_{roster_id}", settings.league_id, settings.week, roster_id, matchup_id)
            for roster_id, matchup_id in matchups
        ],
    )
    conn.commit()
    conn.close()


def pairs_in_week(tmp_path, week: int, games: list[dict], matchups=()) -> list[tuple[int, int]]:
    settings = Settings(season=2026, week=week, league_id=LEAGUE_ID, data_dir=tmp_path)
    write_league(settings, games, matchups)
    conn = connect(settings, "league")
    try:
        return bracket.week_pairs(conn, LEAGUE_ID, week)
    finally:
        conn.close()


def test_the_first_round_prices_the_eight_playoff_teams(tmp_path):
    # Sleeper also pairs the four teams out of the playoffs; their consolation games are not priced.
    consolation = [(9, 5), (10, 5), (11, 6), (12, 6)]

    pairs = pairs_in_week(tmp_path, 15, sleeper_bracket(decided=[]), consolation)

    assert pairs == [(1, 8), (4, 5), (2, 7), (3, 6)]


def test_the_semifinals_leave_out_the_game_for_fifth_place(tmp_path):
    pairs = pairs_in_week(tmp_path, 16, sleeper_bracket(decided=[1, 2, 3, 4]))

    assert pairs == [(1, 5), (2, 6)]


def test_the_final_leaves_out_the_games_for_third_fifth_and_seventh(tmp_path):
    pairs = pairs_in_week(tmp_path, 17, sleeper_bracket(decided=[1, 2, 3, 4, 5, 6, 7, 8]))

    assert pairs == [(2, 5)]


def test_the_regular_season_prices_every_matchup(tmp_path):
    matchups = [(2, 1), (1, 1), (4, 2), (3, 2), (5, None)]

    assert pairs_in_week(tmp_path, 14, [], matchups) == [(1, 2), (3, 4)]


def test_a_round_the_bracket_has_not_set_is_refused(tmp_path):
    with pytest.raises(LookupError, match="has not set game 6 of round 2"):
        pairs_in_week(tmp_path, 16, sleeper_bracket(decided=[1, 2]))


def test_a_playoff_week_needs_the_bracket(tmp_path):
    with pytest.raises(LookupError, match="no winners bracket"):
        pairs_in_week(tmp_path, 15, [])


def test_title_games_follow_the_winners_only():
    games = [
        bracket.Game(row["m"], row["r"], None, None, row.get("t1_from"), row.get("t2_from"))
        for row in sleeper_bracket([])
    ]

    assert [game.match_id for game in bracket.title_games(games)] == [1, 2, 3, 4, 5, 6, 9]
