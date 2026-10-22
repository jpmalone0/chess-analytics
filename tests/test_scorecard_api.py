"""The scorecard route: loading the window and shaping the payload."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import scorecard as scorecard_module
from app.database import get_db
from app.main import app
from app.models import Move
from engine import db as engine_db
from engine.scorecard import DIMENSIONS
from engine.views import (
    GAME_MOVE_QUALITY_VIEW,
    MOVE_EVALS_VIEW,
    MOVE_QUALITY_VIEW,
    MOVE_SEVERITY_VIEW,
)
from tests.conftest import build_sidecar, make_game, make_player, seed_evals

POSITION_PV_DDL = """
CREATE TABLE position_pv (
    run_id INTEGER NOT NULL, game_id INTEGER NOT NULL, ply INTEGER NOT NULL,
    rank INTEGER NOT NULL, move_uci VARCHAR(6) NOT NULL, cp INTEGER,
    mate_in INTEGER, line TEXT,
    PRIMARY KEY (run_id, game_id, ply, rank)
)
"""


@pytest.fixture(autouse=True)
def _fresh_cache():
    """Every test's first game is game 1 under run 1, so the facts cache would
    otherwise hand one test the previous test's game."""
    scorecard_module._FACTS.clear()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def sidecar():
    eng = build_sidecar(
        MOVE_EVALS_VIEW, MOVE_SEVERITY_VIEW, MOVE_QUALITY_VIEW, GAME_MOVE_QUALITY_VIEW,
        url=engine_db.ENGINE_DATABASE_URL,
    )
    with eng.begin() as conn:
        conn.execute(text(POSITION_PV_DDL))
    yield eng
    eng.dispose()


def legal_game(db, white, black, sans, **kwargs):
    """make_game writes "e4" for every ply; give it a legal sequence instead."""
    n = len(sans)
    g = make_game(db, white, black, 1900, 1900,
                  white_move_times=[5.0] * ((n + 1) // 2),
                  black_move_times=[5.0] * (n // 2), **kwargs)
    for m in db.query(Move).filter(Move.game_id == g.game_id):
        m.move_san = sans[m.ply - 1]
    db.commit()
    return g


def test_an_unknown_player_is_a_404(client, db):
    assert client.get("/api/players/nobody/analytics/scorecard").status_code == 404


def test_no_analyzed_games_is_an_empty_scorecard(client, db, sidecar):
    me, them = make_player(db, "me"), make_player(db, "them")
    make_game(db, me, them, 1900, 1900)
    db.commit()

    body = client.get("/api/players/me/analytics/scorecard").json()
    assert body["games"] == 0
    assert body["small_sample"] is True


def test_an_analyzed_game_gives_eight_rows_from_the_players_seat(client, db, sidecar):
    me, them = make_player(db, "me"), make_player(db, "them")
    # `me` is Black here, so their side is the one that lost 100cp.
    g = legal_game(db, them, me, ["e4", "e5"], result="1-0")
    seed_evals(sidecar, [(0, 0), (1, 0), (2, 100)], game_id=g.game_id)

    body = client.get("/api/players/me/analytics/scorecard").json()
    assert body["games"] == 1
    rows = {r["key"]: r for r in body["rows"]}
    assert list(rows) == [d.key for d in DIMENSIONS]
    assert rows["opening"]["you"] < 0
    # The band is other players' games only; with none analyzed there is no
    # comparison, and the opponent in this game does not stand in for one.
    assert rows["opening"]["band"] is None
    assert body["band_games"] == 0
    assert body["own_avg_elo"] == 1900


def test_an_unreplayable_game_is_skipped_not_fatal(client, db, sidecar):
    me, them = make_player(db, "me"), make_player(db, "them")
    g = make_game(db, me, them, 1900, 1900)   # every ply is "e4"
    db.commit()
    seed_evals(sidecar, [(p, 0) for p in range(7)], game_id=g.game_id)

    r = client.get("/api/players/me/analytics/scorecard")
    assert r.status_code == 200
    assert r.json()["games"] == 0


def test_clocks_reach_the_scorecard(db, sidecar):
    """Speed reads each move's clock."""
    me, them = make_player(db, "me"), make_player(db, "them")
    g = make_game(db, me, them, 1900, 1900, white_move_times=[5.0, 5.0],
                  black_move_times=[5.0], white_clocks=[595.0, 590.0],
                  black_clocks=[595.0])
    for m in db.query(Move).filter(Move.game_id == g.game_id):
        m.move_san = ["e4", "e5", "Nf3"][m.ply - 1]
    db.commit()
    seed_evals(sidecar, [(p, 0) for p in range(4)], game_id=g.game_id)
    engine_db.attach_engine_db(db.connection())

    inputs = scorecard_module._load_inputs(db, [(g.game_id, 1)])
    assert inputs[g.game_id].clocks == [595.0, 595.0, 590.0]


def rated_game(db, sidecar, me, them, elo):
    """`me` is Black at `elo`, and loses 100cp on their move."""
    g = legal_game(db, them, me, ["e4", "e5"], result="1-0")
    g.black_elo = elo
    db.commit()
    seed_evals(sidecar, [(0, 0), (1, 0), (2, 100)], game_id=g.game_id)


def test_the_scorecard_compares_at_your_average_rating(client, db, sidecar):
    """The players line is a straight line in rating, so one reading at your
    average over the window is all the outline needs."""
    me, them = make_player(db, "me"), make_player(db, "them")
    rated_game(db, sidecar, me, them, 1937)

    body = client.get("/api/players/me/analytics/scorecard").json()
    assert body["compare_rating"] == 1937
    assert body["compare_band"] is None
    assert body["compare_source"] == "average"


def test_a_compare_to_band_does_not_move_the_scorecard(client, db, sidecar):
    """Compare To picks Move Quality's bands; the Scorecard stays at your average."""
    me, them = make_player(db, "me"), make_player(db, "them")
    rated_game(db, sidecar, me, them, 1937)

    for band in ("2200", "all"):
        body = client.get(f"/api/players/me/analytics/scorecard?elo_band={band}").json()
        assert body["compare_rating"] == 1937


# White gives back Black's blunder at ply 3: Black handed over 400cp at ply 2,
# and White's reply returns exactly that. Move Quality calls it a Miss, not a
# blunder; the Scorecard must count it the same way.
GIFT_RETURNED = [(0, 0), (1, 0), (2, 400), (3, 0), (4, 0)]
SANS4 = ["e4", "e5", "Nf3", "Nc6"]


def test_blunders_are_counted_as_move_quality_counts_them(client, db, sidecar):
    me, them = make_player(db, "me"), make_player(db, "them")
    g = legal_game(db, me, them, SANS4, result="1/2-1/2")
    seed_evals(sidecar, GIFT_RETURNED, game_id=g.game_id)

    mq = client.get("/api/players/me/analytics/move-quality").json()["totals"]
    assert (mq["blunders"], mq["misses"], mq["moves_scored"]) == (0, 1, 2)
    rows = {r["key"]: r for r in
            client.get("/api/players/me/analytics/scorecard").json()["rows"]}
    assert rows["blunders"]["you"] == mq["blunders"] / mq["moves_scored"]


BLUNDER_AT_PLY_1 = [(0, 0), (1, -310), (2, -310), (3, -310), (4, -310)]
NO_ERRORS = [(p, 0) for p in range(5)]


def other_players_games(db, sidecar, ratings=(1500, 1900, 2300), per_rating=6,
                        evals=BLUNDER_AT_PLY_1, prefix=""):
    """Pairs of strangers at each rating; by default White blunders at ply 1
    every time, so every rating's players blunder on one move in four."""
    n = 0
    for elo in ratings:
        for _ in range(per_rating):
            n += 1
            w, b = make_player(db, f"{prefix}w{n}"), make_player(db, f"{prefix}b{n}")
            g = legal_game(db, w, b, SANS4)
            g.white_elo = g.black_elo = elo
            db.commit()
            seed_evals(sidecar, evals, game_id=g.game_id)


def test_move_quality_reads_the_players_line_at_the_scorecards_rating(db, sidecar):
    me, them = make_player(db, "me"), make_player(db, "them")
    g = legal_game(db, me, them, SANS4)
    seed_evals(sidecar, GIFT_RETURNED, game_id=g.game_id)
    other_players_games(db, sidecar)

    line = scorecard_module.players_move_quality(db, me.player_id, time_class="rapid")
    assert line["rating"] == 1900
    assert line["band"] == [1900, 1999]
    assert line["rates"]["blunders"] == pytest.approx(0.25)
    assert line["rates"]["misses"] == pytest.approx(0.0)
    assert line["rates"]["inaccuracies"] == pytest.approx(0.0)


def test_move_quality_reads_a_picked_band_at_its_lower_edge(db, sidecar):
    me, them = make_player(db, "me"), make_player(db, "them")
    g = legal_game(db, me, them, SANS4)
    seed_evals(sidecar, GIFT_RETURNED, game_id=g.game_id)
    other_players_games(db, sidecar)

    line = scorecard_module.players_move_quality(
        db, me.player_id, time_class="rapid", elo_band="2200")
    assert line["rating"] == 2200


def test_move_quality_has_no_line_without_other_players(db, sidecar):
    me, them = make_player(db, "me"), make_player(db, "them")
    g = legal_game(db, me, them, SANS4)
    seed_evals(sidecar, GIFT_RETURNED, game_id=g.game_id)

    line = scorecard_module.players_move_quality(db, me.player_id, time_class="rapid")
    assert line["rates"] is None


def test_move_quality_also_reads_the_line_three_bands_below_and_above(db, sidecar):
    """Players blunder less as the rating rises, so the bands below show more
    blunders than yours and the bands above fewer."""
    me, them = make_player(db, "me"), make_player(db, "them")
    g = legal_game(db, me, them, SANS4)
    seed_evals(sidecar, GIFT_RETURNED, game_id=g.game_id)
    other_players_games(db, sidecar, ratings=(1500, 1900))
    other_players_games(db, sidecar, ratings=(2300,), evals=NO_ERRORS, prefix="clean")

    line = scorecard_module.players_move_quality(db, me.player_id, time_class="rapid")
    assert [n["rating"] for n in line["neighbors"]] == [1600, 1700, 1800, 2000, 2100, 2200]
    below, above = line["neighbors"][:3], line["neighbors"][3:]
    rates = [n["rates"]["blunders"] for n in below] + [line["rates"]["blunders"]] \
        + [n["rates"]["blunders"] for n in above]
    assert rates == sorted(rates, reverse=True) and len(set(rates)) == len(rates)


def test_no_line_means_no_neighbors(db, sidecar):
    me, them = make_player(db, "me"), make_player(db, "them")
    g = legal_game(db, me, them, SANS4)
    seed_evals(sidecar, GIFT_RETURNED, game_id=g.game_id)

    assert scorecard_module.players_move_quality(db, me.player_id, time_class="rapid")["neighbors"] == []


def test_tier_counts_match_the_move_quality_view(db, sidecar):
    """The Scorecard reads tier counts with the game filter pushed inside the
    query (the view scans every analyzed game); both must give the same counts."""
    me, them = make_player(db, "me"), make_player(db, "them")
    games = [legal_game(db, me, them, SANS4) for _ in range(3)]
    for g, evals in zip(games, (GIFT_RETURNED, BLUNDER_AT_PLY_1,
                                [(0, 0), (1, -60), (2, -60), (3, -180), (4, -180)]), strict=True):
        seed_evals(sidecar, evals, game_id=g.game_id)
    engine_db.attach_engine_db(db.connection())

    keys = [(g.game_id, 1) for g in games]
    got = scorecard_module._load_tiers(db, keys)
    want = {g.game_id: {} for g in games}
    for r in db.execute(text(
            "SELECT game_id, color, moves_scored, inaccuracies, mistakes, blunders, misses "
            "FROM engine.game_move_quality")).mappings():
        want[r["game_id"]][r["color"]] = {k: r[k] for k in
                                          ("moves_scored", "inaccuracies", "mistakes", "blunders", "misses")}
    assert got == want
