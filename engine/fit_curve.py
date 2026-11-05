"""Fit the win-probability curve, one k per time class.

    python -m engine.fit_curve --time-class rapid

wp(cp) = 1 / (1 + exp(-cp / k)), fitted by maximum likelihood against observed
results with draws scored 0.5. That makes the fitted quantity expected points,
the same quantity chess.com's published thresholds are denominated in.

Only fills a time class that has no curve yet. Refitting is a deliberate act
(--refit), because a silent refit moves every historical count.
"""

import argparse
import math
from datetime import datetime
from typing import Optional

from sqlalchemy import text

from engine.db import SessionLocal, analysis_engine
from engine.models import WpCurve
from engine.views import init_engine_db

# Search bounds for k. Below 150 the curve is steeper than any observed
# population; above 1200 it is flat enough to be indistinguishable from noise.
K_MIN, K_MAX, K_STEP = 150, 1200, 5

# Early plies are book and late ones are decided; both are uninformative about
# how an evaluation converts. Beyond +/-2500 the result is already settled.
PLY_LO, PLY_HI, CP_ABS_MAX = 20, 99, 2500


def _nll(k: float, pairs) -> float:
    """Negative log-likelihood of the observed results under this k."""
    total = 0.0
    for cp, score in pairs:
        p = 1.0 / (1.0 + math.exp(-cp / k))
        p = min(max(p, 1e-9), 1 - 1e-9)
        total -= score * math.log(p) + (1 - score) * math.log(1 - p)
    return total


def fit_k(pairs) -> Optional[int]:
    """The k minimising negative log-likelihood. None when there is no data.

    pairs: [(cp_from_the_player's_side, score in {0, 0.5, 1})]
    """
    pairs = list(pairs)
    if not pairs:
        return None
    return min(range(K_MIN, K_MAX + 1, K_STEP), key=lambda k: _nll(float(k), pairs))


def collect_pairs(conn, time_class: str):
    """Every scored position in one time class, with its result.

    Every analyzed game counts, whoever played it, because every player in the
    time class is measured with this curve. Each game counts once, from White's
    side: the curve is symmetric, so Black's side would only repeat it.
    """
    return [
        (row[0], row[1])
        for row in conn.execute(text("""
            SELECT mv.cp_after,
                   CASE g.result WHEN '1-0' THEN 1.0 WHEN '0-1' THEN 0.0 ELSE 0.5 END
            FROM   games g
            JOIN   engine.game_coverage c
              ON   c.game_id = g.game_id AND c.status = 'complete'
            JOIN   engine.move_evals mv
              ON   mv.game_id = g.game_id AND mv.run_id = c.run_id
            WHERE  g.time_class = :tc
              AND  g.variant IS NULL
              AND  g.result IN ('1-0', '0-1', '1/2-1/2')
              AND  mv.ply BETWEEN :lo AND :hi
              AND  ABS(mv.cp_after) < :cap
        """), {"tc": time_class, "lo": PLY_LO, "hi": PLY_HI, "cap": CP_ABS_MAX})
    ]


def fit_time_class(time_class: str, refit: bool = False) -> Optional[int]:
    """Fit and store k for one time class. Returns the k, or None if no data."""
    with SessionLocal() as session:
        existing = session.get(WpCurve, time_class)
        if existing is not None and not refit:
            return int(existing.k)

    with analysis_engine().connect() as conn:
        pairs = collect_pairs(conn, time_class)

    k = fit_k(pairs)
    if k is None:
        return None

    with SessionLocal() as session:
        session.merge(WpCurve(
            time_class=time_class, k=float(k), n=len(pairs),
            fitted_at=datetime.utcnow(),
            source=f"mle over all analyzed {time_class} games",
        ))
        session.commit()
    return k


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--time-class", action="append", dest="time_classes",
                   choices=["bullet", "blitz", "rapid", "daily"],
                   help="repeatable; default: bullet, blitz and rapid")
    p.add_argument("--refit", action="store_true",
                   help="overwrite an existing curve (moves every historical count)")
    args = p.parse_args(argv)

    init_engine_db()
    for tc in args.time_classes or ["bullet", "blitz", "rapid"]:
        k = fit_time_class(tc, refit=args.refit)
        print(f"{tc:8s} k = {k}" if k else f"{tc:8s} no analyzed games, skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
