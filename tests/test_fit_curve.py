"""The curve is fitted from this corpus, never imported.

Lichess publishes k=271.6, fitted on 2300+ rated rapid. Measured here, rapid
fits 360 and bullet 865 -- a 2.4x spread, because a bullet advantage converts far
less reliably. Importing a curve fitted on stronger players overstates every
error.
"""

import math

import pytest
from sqlalchemy import text

import engine.db as engine_db
from engine.fit_curve import collect_pairs, fit_k
from engine.views import MOVE_EVALS_VIEW
from tests.conftest import build_sidecar, make_game, make_player, seed_evals


def _synthetic(k, n_per_bucket=4000):
    """Outcomes generated from a known k, so the fit has a right answer.

    Deterministic rather than sampled: at each centipawn value the expected
    number of wins is emitted exactly, which is what maximum likelihood is
    recovering anyway and keeps the test from being flaky.
    """
    pairs = []
    for cp in range(-800, 801, 50):
        p = 1 / (1 + math.exp(-cp / k))
        wins = round(p * n_per_bucket)
        pairs.extend([(cp, 1.0)] * wins)
        pairs.extend([(cp, 0.0)] * (n_per_bucket - wins))
    return pairs


def test_it_recovers_a_known_curve():
    assert fit_k(_synthetic(360.0)) == 360


def test_it_recovers_a_flatter_curve():
    """Bullet's curve is nearly two and a half times flatter than rapid's."""
    assert fit_k(_synthetic(865.0)) == 865


def test_draws_count_as_half_a_point():
    """The fitted quantity is expected points, which is what makes our
    thresholds comparable to chess.com's published ladder."""
    even = [(0, 0.5)] * 1000
    assert fit_k(even) is not None


def test_no_data_yields_no_curve():
    assert fit_k([]) is None


@pytest.fixture
def sidecar():
    eng = build_sidecar(MOVE_EVALS_VIEW, url=engine_db.ENGINE_DATABASE_URL)
    yield eng
    eng.dispose()


def _pairs(db, time_class="rapid"):
    db.commit()
    engine_db.attach_engine_db(db.connection())
    return sorted(collect_pairs(db.connection(), time_class))


def test_the_curve_reads_every_players_games(db, sidecar):
    """The ruler is shared, so no one player's results set it. Each game counts
    once, from White's side: the curve is symmetric, so Black's side would only
    repeat it."""
    a, b, c, d = (make_player(db, n) for n in "abcd")
    won = make_game(db, a, b, 1900, 1900, result="1-0")
    lost = make_game(db, c, d, 1500, 1500, result="0-1")
    drawn = make_game(db, d, a, 2400, 2400, result="1/2-1/2")
    seed_evals(sidecar, [(19, 0), (20, 100)], game_id=won.game_id)
    seed_evals(sidecar, [(19, 0), (20, -200)], game_id=lost.game_id)
    seed_evals(sidecar, [(19, 0), (20, 30)], game_id=drawn.game_id)

    assert _pairs(db) == [(-200, 0.0), (30, 0.5), (100, 1.0)]


@pytest.mark.parametrize("game_kwargs, status", [
    ({"time_class": "blitz"}, "complete"),
    ({"variant": "chess960"}, "complete"),
    ({}, "partial"),
])
def test_the_curve_leaves_out_what_it_should_not_read(db, sidecar, game_kwargs, status):
    a, b = make_player(db, "a"), make_player(db, "b")
    g = make_game(db, a, b, 1900, 1900, **game_kwargs)
    seed_evals(sidecar, [(19, 0), (20, 100)], game_id=g.game_id)
    with sidecar.begin() as conn:
        conn.execute(text("UPDATE game_coverage SET status = :s"), {"s": status})

    assert _pairs(db) == []
