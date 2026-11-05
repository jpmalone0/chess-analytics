"""Does forcing less in winning positions improve conversion? ballasack6, 10+0 rapid.

The experiment: from --start on, in winning positions play patiently (trade, stop
counterplay) and calculate forcing lines once, rather than hunting for them. The
same idea cut early-middlegame forcing errors after 2026-10-11.

Everything is measured the same way before and after --start, with the opponents
in the same games as the control, so a change in the opponent pool or in luck
shows up on both sides.

  1. Behaviour (should move first): how often you capture or check while
     winning, and how often you think 20s+.
  2. Forcing decisions while winning, per 100 decisions of each kind:
     over-forcing (quiet best, you forced, cost 10%+), walk-past (forcing best,
     you played quiet, cost 10%+), wrong forcing move (forcing best, you forced
     a worse one, cost 10%+).
  3. Conversion: games where a side first reaches 80% expected score. Points
     scored, share that slipped below 50%, moves until decided (loser below 10%
     for good) and clock spent getting there.

"Winning" is the mover at 75%+ before the move; moves 9+ with at least a minute
left, so openings and scrambles stay out. Game 216956 (a banned cheater) is
excluded.

Run from the repo root:  uv run --no-sync python analysis/conversion_tracker.py --start 2026-10-22
"""

import argparse
import math
import sqlite3

import chess
import numpy as np
import pandas as pd

USERNAME = "ballasack6"
EXCLUDED_GAMES = (216956,)
# K stays at the curve the baseline was measured on, so before and after compare;
# the app's rapid curve has since moved to all players' games.
K, CLAMP, MATE, STEP, MAXP = 315.0, 1000, 10000, 100, 50
WINNING, CONVERTING, SLIP, DECIDED, COSTLY = 0.75, 0.80, 0.50, 0.10, 0.10


def load(con: sqlite3.Connection, start: str):
    pid = con.execute("SELECT player_id FROM players WHERE username = ?", (USERNAME,)).fetchone()[0]
    excluded = ",".join(map(str, EXCLUDED_GAMES))
    g = pd.read_sql(f"""
        SELECT g.game_id, g.white_player_id = {pid} AS me_white, g.result,
               datetime(g.end_time, 'unixepoch', 'localtime') >= '{start}' AS after,
               (SELECT MAX(run_id) FROM e.game_coverage c
                WHERE c.game_id = g.game_id AND c.status = 'complete') AS run_id
        FROM games g
        WHERE {pid} IN (g.white_player_id, g.black_player_id)
          AND g.time_control = '600' AND g.variant IS NULL AND g.game_id NOT IN ({excluded})
    """, con)
    g = g[g.run_id.notna()].astype({"after": bool})
    ids = ",".join(map(str, g.game_id))
    mv = pd.read_sql(f"SELECT game_id, ply, move_number, move_san, clock_seconds AS clock, "
                     f"time_spent_seconds AS spent FROM moves WHERE game_id IN ({ids}) "
                     f"ORDER BY game_id, ply", con)
    sev = pd.read_sql(f"SELECT run_id, game_id, ply, wp_before, wp_loss FROM e.move_severity "
                      f"WHERE game_id IN ({ids})", con).merge(g[["game_id", "run_id"]])
    pv = pd.read_sql(f"SELECT run_id, game_id, ply, move_uci FROM e.position_pv "
                     f"WHERE game_id IN ({ids}) AND rank = 1", con).merge(g[["game_id", "run_id"]])
    ev = pd.read_sql(f"SELECT run_id, game_id, ply, cp, mate_in FROM e.position_evals "
                     f"WHERE game_id IN ({ids})", con).merge(g[["game_id", "run_id"]])
    return g, mv, sev, pv, ev


def white_cp(cp, mate, ply):
    if pd.notna(cp):
        v = float(cp)
    elif pd.isna(mate):
        return np.nan
    elif mate == 0:
        v = -MATE if ply % 2 == 0 else MATE
    elif mate > 0:
        v = MATE - STEP * min(mate, MAXP)
    else:
        v = -MATE + STEP * min(-mate, MAXP)
    return max(-CLAMP, min(CLAMP, v))


def decisions(g, mv, sev, pv) -> pd.DataFrame:
    """One row per move made while winning: who, think time, and the forcing choice."""
    sevd = {(r.game_id, r.ply): (r.wp_before, r.wp_loss) for r in sev.itertuples()}
    best = {(r.game_id, r.ply + 1): r.move_uci for r in pv.itertuples()}   # pv at ply P-1 is move P's
    info = g.set_index("game_id")
    rows = []
    for gid, x in mv.groupby("game_id"):
        board = chess.Board()
        for r in x.itertuples():
            try:
                played = board.parse_san(r.move_san)
            except ValueError:
                break
            key = (gid, r.ply)
            if (r.move_number >= 9 and (r.clock or 0) >= 60 and key in sevd and key in best
                    and sevd[key][0] >= WINNING):
                try:
                    bm = chess.Move.from_uci(best[key])
                except ValueError:
                    bm = None
                if bm is not None and bm in board.legal_moves:
                    rows.append({
                        "after": info.after[gid],
                        "me": (board.turn == chess.WHITE) == bool(info.me_white[gid]),
                        "best_forcing": board.is_capture(bm) or board.gives_check(bm),
                        "played_forcing": board.is_capture(played) or board.gives_check(played),
                        "costly": sevd[key][1] >= COSTLY,
                        "long": (r.spent or 0) > 20,
                    })
            board.push(played)
    return pd.DataFrame(rows)


def conversions(g, mv, ev) -> pd.DataFrame:
    """One row per side that reached CONVERTING in a game, from that side's view."""
    ev = ev.copy()
    ev["wwp"] = [1 / (1 + math.exp(-c / K)) if pd.notna(c) else np.nan
                 for c in (white_cp(c, m, p) for c, m, p in zip(ev.cp, ev.mate_in, ev.ply, strict=True))]
    evd = {gid: x.set_index("ply").wwp.sort_index() for gid, x in ev.groupby("game_id")}
    mvd = {gid: x.set_index("ply").sort_index() for gid, x in mv.groupby("game_id")}
    out = []
    for r in g.itertuples():
        w, m = evd.get(r.game_id), mvd.get(r.game_id)
        if w is None or m is None:
            continue
        me = "white" if r.me_white else "black"
        result = {"1-0": 1.0, "0-1": 0.0, "1/2-1/2": 0.5}[r.result]
        for color in ("white", "black"):
            side = w if color == "white" else 1 - w
            hit = side[(side >= CONVERTING) & (side.index < len(m) - 1)]
            if hit.empty:
                continue
            p0 = int(hit.index[0])
            later = side[side.index >= p0]
            still_alive = (1 - later)[(1 - later) >= DECIDED].index
            decided = min((int(still_alive.max()) + 1) if len(still_alive) else p0, len(m))
            own = m[(m.index > p0) & (m.index <= decided) & (m.index % 2 == (1 if color == "white" else 0))]
            out.append({
                "after": r.after, "me": color == me,
                "points": result if color == "white" else 1 - result,
                "slipped": bool((later < SLIP).any()),
                "moves": (decided - p0) / 2, "secs": own.spent.sum(),
            })
    return pd.DataFrame(out)


def report(d: pd.DataFrame, c: pd.DataFrame, g: pd.DataFrame, start: str) -> None:
    label = {False: f"before {start}", True: f"from {start}"}
    print(f"Games: {label[False]} {int((~g.after).sum())}, {label[True]} {int(g.after.sum())}\n")

    print("1. Behaviour while winning (you / opponents when they are winning)")
    for per in (False, True):
        y, o = d[(d.after == per) & d.me], d[(d.after == per) & ~d.me]
        print(f"   {label[per]:22} captures+checks {100*y.played_forcing.mean():4.1f}% / {100*o.played_forcing.mean():4.1f}%"
              f"   thinks 20s+ {100*y.long.mean():4.1f}% / {100*o.long.mean():4.1f}%   (moves {len(y)} / {len(o)})")

    print("\n2. Forcing decisions while winning: costly (10%+) per 100 decisions of that kind")
    kinds = {
        "over-forcing (quiet best, you forced)": lambda z: (~z.best_forcing, z.played_forcing),
        "walk-past (forcing best, you played quiet)": lambda z: (z.best_forcing, ~z.played_forcing),
        "wrong forcing move (forcing best, you forced)": lambda z: (z.best_forcing, z.played_forcing),
    }
    for name, pick in kinds.items():
        print(f"   {name}")
        for per in (False, True):
            parts = []
            for who, z in (("you", d[(d.after == per) & d.me]), ("them", d[(d.after == per) & ~d.me])):
                chance, chose = pick(z)
                sub = z[chance & chose]
                parts.append(f"{who} {100*sub.costly.mean():5.1f} (n {len(sub)})")
            print(f"     {label[per]:22} " + "   ".join(parts))

    print("\n3. Conversion: from first reaching 80%")
    for per in (False, True):
        for who, z in (("you", c[(c.after == per) & c.me]), ("them", c[(c.after == per) & ~c.me])):
            print(f"   {label[per]:22} {who:4} n {len(z):3}  points {z.points.mean():.2f}  "
                  f"slipped below 50% {100*z.slipped.mean():4.1f}%  moves to decide {z.moves.median():4.1f}  "
                  f"clock used {z.secs.median():4.0f}s")
    y_after = c[c.after & c.me]
    if len(y_after):
        p = c[~c.after & c.me].slipped.mean()
        se = math.sqrt(p * (1 - p) / len(y_after))
        print(f"\n   Your slip rate from {start} would need to fall below about {100*(p - 1.96*se):.0f}% "
              f"(baseline {100*p:.0f}%, {len(y_after)} winning positions so far) to stand out from chance.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--start", default="2026-10-22", help="first day of the experiment (local date)")
    ap.add_argument("--db", default="chess_analytics.db")
    ap.add_argument("--engine-db", default="chess_engine.db")
    args = ap.parse_args()
    con = sqlite3.connect(args.db, timeout=30)
    con.execute(f"ATTACH '{args.engine_db}' AS e")
    g, mv, sev, pv, ev = load(con, args.start)
    report(decisions(g, mv, sev, pv), conversions(g, mv, ev), g, args.start)


if __name__ == "__main__":
    main()
