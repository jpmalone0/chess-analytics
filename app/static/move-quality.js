/* Move quality: inaccuracies, mistakes, blunders and misses, as totals.
 *
 * Engine coverage is a fraction of the corpus, so the empty state is the
 * normal state and says so rather than rendering an empty table. */
/* global fetchJSON, colorParams, queryColor, currentOpeningFilter, baselineParams, currentUsername, setInterval, clearInterval, refreshBandCounts, renderScAnalyze */

const MQ_TIERS = ['inaccuracies', 'mistakes', 'blunders', 'misses'];
// engine.views.ENGINE_RELIABLE_ELO_MAX: the engine cannot judge players above
// it, so no pooled rate or comparison uses their games.
const ENGINE_RELIABLE_ELO_MAX = 2799;

/** The baseline and job list change while a job runs, so they bypass
 *  fetchJSON's request cache. */
async function mqFetchFresh(url, opts) {
    const resp = await fetch(url, opts);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}: ${await resp.text()}`);
    return resp.json();
}

function mqBandName(band) {
    return band.source === 'all'
        ? `all ${band.time_class} players`
        : `${band.elo_lo}–${band.elo_hi} ${band.time_class}`;
}

async function loadMoveQuality(username) {
    const section = document.getElementById('move-quality-section');
    let data, base;
    try {
        [data, base] = await Promise.all([
            fetchJSON(
                `/api/players/${username}/analytics/move-quality`
                + colorParams(queryColor(), currentOpeningFilter)),
            mqFetchFresh(mqBaseUrl = (
                `/api/players/${username}/analytics/move-quality/baseline`
                + baselineParams(queryColor(), currentOpeningFilter)))
                .catch(() => null),
        ]);
    } catch {
        section.classList.add('hidden');
        return;
    }
    const t = data.totals;
    section.classList.remove('hidden');
    renderMqPopulation(base);

    const label = document.getElementById('mq-coverage-label');
    if (!t.games_analyzed) {
        label.textContent = 'No engine-analyzed games in this selection';
        document.getElementById('mq-totals').innerHTML = '';
        return;
    }
    label.textContent =
        `${t.games_analyzed} analyzed games, ${t.moves_scored.toLocaleString()} scored moves`;

    // Players: the Scorecard's players line for each category, read at the
    // same rating as the Scorecard (a band's lower edge, or your average on
    // "All players"), so the two sections never disagree about a 1900 player.
    const line = base && base.line && base.line.rates ? base.line : null;
    document.getElementById('mq-totals').innerHTML = mqBars(t, line);
}

/** One tooltip for every bar segment, shown at once on hover. A native
 *  title attribute waits a second or more and some browsers never show it. */
function mqBindTips() {
    const box = document.getElementById('mq-totals');
    if (box.dataset.tips) return;
    box.dataset.tips = '1';
    const tip = document.createElement('div');
    tip.className = 'mq-tip';
    document.body.appendChild(tip);
    box.addEventListener('mousemove', (e) => {
        const seg = e.target.closest('.mq-seg');
        if (!seg) { tip.style.display = 'none'; return; }
        tip.textContent = seg.dataset.tip;
        tip.style.display = 'block';
        const x = Math.min(e.pageX + 12, window.scrollX + document.documentElement.clientWidth - tip.offsetWidth - 8);
        tip.style.left = `${x}px`;
        tip.style.top = `${e.pageY + 14}px`;
    });
    box.addEventListener('mouseleave', () => { tip.style.display = 'none'; });
}

const MQ_LABELS = { inaccuracies: 'Inaccuracies', mistakes: 'Mistakes', blunders: 'Blunders', misses: 'Misses' };
// Most costly first, so the segment that matters most starts every bar.
const MQ_BAR_ORDER = ['blunders', 'misses', 'mistakes', 'inaccuracies'];

/** One stacked bar per group: flagged moves per 100 moves, split by category.
 *  Per 100 moves, not per game: the two seats of a game can play a different
 *  number of moves, and per game would fold that in. Every bar shares one
 *  scale, so a longer bar has more flagged moves. Players are read off the
 *  players line at your comparison rating and three bands either side of it. */
function mqBars(t, line) {
    const per100 = (rates) => Object.fromEntries(MQ_TIERS.map((k) => [k, 100 * rates[k]]));
    const you = Object.fromEntries(MQ_TIERS.map((k) => [k, 100 * t[k] / t.moves_scored]));
    const perGame = Object.fromEntries(MQ_TIERS.map((k) => [k, t[k] / t.games_analyzed]));
    const players = !line ? [] : [
        ...(line.neighbors || []).map((n) => ({ rating: n.rating, rates: per100(n.rates) })),
        { rating: line.rating, rates: per100(line.rates), own: true },
    ];
    const total = (r) => MQ_TIERS.reduce((s, k) => s + r[k], 0);
    const max = Math.max(total(you), ...players.map((p) => total(p.rates)));
    const avg = line && !line.band ? ' avg' : '';

    const bar = (label, rates, games, cls = '') => `
        <div class="mq-bar-row ${cls}">
            <div class="mq-bar-label">${label}</div>
            <div class="mq-bar-track">
                <div class="mq-bar" style="width:${(100 * total(rates) / max).toFixed(1)}%">
                    ${MQ_BAR_ORDER.map((k) => `<span class="mq-seg mq-seg-${k}" style="flex:${rates[k]}"
                        data-tip="${label} · ${MQ_LABELS[k]}: ${rates[k].toFixed(1)} per 100 moves${games ? ` (${games[k].toFixed(2)} per game)` : ''}"></span>`).join('')}
                </div>
            </div>
            <div class="mq-bar-total"><b>${total(rates).toFixed(1)}</b> per 100 moves</div>
        </div>`;
    const legend = MQ_BAR_ORDER.map((k) => `
        <span class="mq-legend-item"><span class="mq-swatch mq-seg-${k}"></span>${MQ_LABELS[k]}
        <b>${you[k].toFixed(1)}</b></span>`).join('');

    mqBindTips();
    // Most flagged moves first, so you land among the ratings you play like.
    const rows = [{ html: bar('You', you, perGame), total: total(you) },
        ...players.map((p) => ({
            html: bar(`Players at ${p.rating}${p.own ? avg : ''}`, p.rates, null, 'mq-bar-near'),
            total: total(p.rates),
        }))].sort((a, b) => b.total - a.total);
    return rows.map((r) => r.html).join('') + `<div class="mq-legend">${legend}</div>`;
}

// ═══════════════════════════════════════════════════════════
// Population: the Compare-to band's pooled rate, and the button
// ═══════════════════════════════════════════════════════════

let mqPollTimer = null;
let mqActiveCount = 0;
let mqBaseUrl = null;   // the baseline the section last loaded, re-polled for progress

function renderMqPopulation(base) {
    const el = document.getElementById('mq-population');
    // The button lives beside Compare To, so it reads as acting on the band
    // picked there rather than on this section.
    const slot = document.getElementById('band-analyze');
    if (!base || !base.band) { el.innerHTML = ''; slot.innerHTML = ''; return; }
    const b = base.band, t = base.totals, job = base.job;

    // The players figures come from a line fitted over every rating, so its
    // game count is what they rest on; the band's own count is for the button.
    const line = base.line;
    const have = line && line.rates
        ? `Compared with ${line.band_games.toLocaleString()} analyzed games`
        : t.n_games
            ? `${t.n_games.toLocaleString()} analyzed games at ${b.elo_lo}–${b.elo_hi} Elo, not enough to compare yet`
            : 'No analyzed games to compare with yet';
    const notes = [];
    if (!base.curve_fitted) notes.push(`no ${b.time_class} curve is fitted yet, so these games will not be graded until one is`);

    let action;
    if (job) {
        const total = job.games_total ?? job.target_games;
        action = mqJobLabel(job, total);
    } else {
        action = mqAnalyzeButton(base);
    }
    el.innerHTML = `<span>${have}${notes.length ? ' · ' + notes.join(' · ') : ''}</span>`;
    slot.innerHTML = action;
    if (job) mqPoll();
}

/** A job's progress, with a Cancel button while it can still be stopped. */
function mqJobLabel(job, total) {
    if (job.status === 'cancelling') return '<span class="mq-job">Cancelling…</span>';
    const text = job.status === 'queued' ? 'Queued' : `Analyzing ${job.games_done}/${total}`;
    return `<span class="mq-job">${text}</span>
        <button class="baseline-toggle mq-cancel" onclick="cancelJob(this, ${job.job_id})"
            title="Stop before the rest are analyzed; games already finished are kept">Cancel</button>`;
}

/** Ask the server to stop a job. Games already being analyzed finish and are
 *  kept; the rest are dropped. Both sections redraw as the job winds down. */
// eslint-disable-next-line no-unused-vars -- called from the button's onclick
async function cancelJob(btn, jobId) {
    btn.disabled = true;
    try {
        await mqFetchFresh(`/api/population/jobs/${jobId}/cancel`, { method: 'POST' });
    } catch (e) {
        btn.disabled = false;
        console.warn('Cancel failed:', e);
        return;
    }
    loadMoveQuality(currentUsername);
    if (typeof renderScAnalyze === 'function') renderScAnalyze(currentUsername);
}

/** The press, sized to what the local database still has: games are only
 *  sampled from what is already downloaded, so a band can run dry. */
function mqAnalyzeButton(base) {
    const left = base.remaining_games ?? base.default_games;
    if (left === 0) {
        return `<span class="mq-exhausted" title="Every eligible game in this range in your database is analyzed. Looking up more players at this rating adds games.">
            Range fully analyzed</span>`;
    }
    const n = Math.min(base.default_games, left);
    const mins = Math.max(1, Math.round(base.estimated_minutes * n / base.default_games));
    const label = n < base.default_games ? `Analyze last ${n}` : `Analyze ${n} more`;
    return `<button class="baseline-toggle" onclick="startMqPopulation(this, ${n})"
        title="${left.toLocaleString()} unanalyzed games from players in this range left in your database">
        ${label} (~${mins} min)</button>`;
}

async function startMqPopulation(btn, games) {
    btn.disabled = true;
    const q = baselineParams(queryColor(), currentOpeningFilter);
    try {
        await mqFetchFresh(
            `/api/players/${currentUsername}/analytics/move-quality/population`
            + q + (q ? '&' : '?') + `games=${games}`,
            { method: 'POST' });
    } catch (e) {
        btn.disabled = false;
        btn.textContent = 'Failed to start';
        console.warn('Population job failed to start:', e);
        return;
    }
    loadMoveQuality(currentUsername);
}

/** Poll the job list while anything is queued or running. When a job
 *  finishes, reload the section so its games reach the band rate. */
function mqPoll() {
    if (mqPollTimer) return;
    mqPollTimer = setInterval(async () => {
        let jobs;
        try { jobs = (await mqFetchFresh('/api/population/jobs')).jobs; } catch { return; }
        const active = jobs.filter((j) => ['queued', 'running', 'cancelling'].includes(j.status));
        renderMqJobs(active);
        const finished = active.length < mqActiveCount;
        mqActiveCount = active.length;
        if (!active.length) { clearInterval(mqPollTimer); mqPollTimer = null; }
        if (finished || !active.length) {
            loadMoveQuality(currentUsername);
            refreshBandCounts(currentUsername);
        } else if (mqBaseUrl) {
            // The band line carries the running job's count; redraw it.
            try { renderMqPopulation(await mqFetchFresh(mqBaseUrl)); } catch { /* next tick */ }
        }
    }, 5000);
}

function renderMqJobs(active) {
    const el = document.getElementById('mq-jobs');
    el.innerHTML = active.length > 1 ? 'Queue: ' + active.map((j) =>
        `${mqBandName({ ...j, source: j.elo_lo === 0 && j.elo_hi >= ENGINE_RELIABLE_ELO_MAX ? 'all' : 'band' })}`
        + (j.status === 'running' ? ` (${j.games_done}/${j.games_total ?? j.target_games})` : '')
    ).join(' → ') : '';
}
