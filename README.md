# Chess Analytics

A dashboard that measures a chess.com player against players of the same rating. It pulls a player's games from the chess.com API and runs Stockfish on every position. Then it compares the player's errors, clock use and results with thousands of other players' games.

![Dashboard](documentation/screenshots/dashboard.png)

## What it shows

- **Scorecard.** Rates eight parts of a player's game: opening, middlegame, endgame, tactics found, blunders, converting advantages, resourcefulness and speed. Seven of them are given as an Elo estimate. Each estimate comes from a weighted regression over other players' games, read at the player's own rating, with a confidence interval.
- **Move Quality.** Counts blunders, misses, mistakes and inaccuracies per 100 moves and places the player among rating bands from 1600 to 2200. Errors are measured as lost win probability, using a curve fitted to all analyzed games for each time control.
- **Openings, rating history and clock use.** Win rates by opening and color, rating over time, and move times compared with opponents.

## Data

- 217,000 games and 18 million moves from 57,000 chess.com players.
- 3,200 games evaluated by Stockfish (depth 14, top three moves stored), about 226,000 positions.

## Stack

- **Backend:** FastAPI and SQLAlchemy over SQLite, with `python-chess` for PGN parsing.
- **Engine:** Stockfish, run in parallel worker processes.
- **Analysis:** NumPy and pandas.
- **Frontend:** plain JavaScript and Chart.js.
- **Tests:** pytest (372 tests), ruff and mypy.

## Running it

Install [uv](https://docs.astral.sh/uv/) and Stockfish (`brew install stockfish`, or set `STOCKFISH_PATH`).

```bash
uv sync
uv run uvicorn app.main:app --port 8420
```

Open http://localhost:8420, enter a chess.com username and press Analyze. The app downloads the player's games on demand.

To evaluate a player's games with Stockfish from the command line:

```bash
uv run python -m engine.cli --player <username> --time-class rapid --since 2026-01-01
```

Then fit the win-probability curve:

```bash
uv run python -m engine.fit_curve --time-class rapid
```

Run the tests with `uv run pytest`.
