"""gate_evidence_fold — read the release gate's own evidence back and name what is degrading.
usage: gate_evidence_fold [--gates N] [--slow-s S] [--rerun-min N] [--top N] [--all-stamps] [--json]

The gate has written a junit XML, a progress ledger and a result summary for every stage of
every candidate since F523, and nothing has ever read any of it back. This folds the last N
gates into the four facts a run can act on:

  SLOW      — a test whose worst observed call phase exceeded --slow-s (default 10s). The
              fast suite is contention-bound, so one 24s test is a measurable share of the
              whole inner loop and belongs in a finding, not in a human's memory.
  RERUN     — a nodeid pytest re-ran more than --rerun-min times across the window. The gate
              already tells a load flake from a real failure PER GATE; what it cannot see is
              the same node flaking in gate after gate, which is a fact about the harness.
  MEMORY    — the peak share of its cgroup each stage reached, newest first, with the ceiling
              events that came with it. Read from `memory-peaks.jsonl`, which no result
              summary carries; three runs hand-parsed that file before this existed, which is
              how a fast stage sitting at 89-100% went a week unnoticed (F849). A reading the
              sampler never took, or one whose window does not cover the stage's own work, is
              reported APART from the series rather than folded into it.
  VERDICTS  — one line per gate: verdict, flake ratio, and seconds per stage, so a rising
              gate cost is visible before it is folklore.

Durations are read from the progress ledger, whose rows are written by the process that RAN
the test (see gate_progress.py) — so a figure here is not doubled by the xdist controller.
"""
import argparse
import collections
import json
import os
import sys
from pathlib import Path

import candidate_gate

#: The gate's own default, read from the gate so the two cannot name different directories.
DEFAULT_EVIDENCE = candidate_gate.DEFAULT_EVIDENCE


def gates(evidence, limit, all_stamps=False):
    """The newest `limit` RELEASE gate stamps, newest first, by the mtime of their result file.

    One gate writes `<stamp>.result.json` plus one progress ledger per stage, each named
    `<stamp>…progress.jsonl`. The store is pruned derived state, not a contract, so a gate's
    ledgers are found by that stamp PREFIX rather than by a stage vocabulary this script
    would then have to keep in step with the gate's.

    RELEASE STAMPS ONLY, by default, and that default is the whole point of the filter
    (F636/F665, R2466+R2472, 2026-10-11). The evidence directory is shared with every ad-hoc
    `candidate_gate <tree> tests …` invocation, and the fleet's red-first discipline means a
    DELIBERATE failure is a normal, frequent event in it: scheduler-builder proves each new
    test against an unfixed tree before fixing it, so those nodes fail by design, are re-run
    4x by the flake retry, and land here looking exactly like a flaky node in a gate. Folding
    them produced two wrong headline readings — two chip nodes "flaking at 4 reruns each"
    (they were a red-first proof, 15.8s being a failed expect's 15,000ms timeout, and they
    pass in ~3s with failures=0 in six release XMLs) and a rerun set that appeared to follow
    the newest feature (it followed whichever nodes their author was iterating on).

    The stamp name carries the distinction the fold needs, so no heuristic is required: the
    gate writes `<stamp>-release.result.json` for a release and `<stamp>-tests.result.json`
    for an ad-hoc invocation. `--all-stamps` restores the old behaviour for the rare case of
    auditing ad-hoc runs on purpose.
    """
    results = sorted(evidence.glob('*.result.json'), key=lambda f: f.stat().st_mtime,
                     reverse=True)
    if not all_stamps:
        results = [f for f in results if f.name.endswith('-release.result.json')]
    return [(f.name[: -len('.result.json')], f) for f in results[:limit]]


def memory(evidence, stamps):
    """The gate's own MEMORY record for these stamps, per stage, newest first.

    Read straight out of `memory-peaks.jsonl` rather than out of a result summary: the fold
    above sees only what a `*.result.json` carries, and the memory record is a separate append
    log. Three runs in a row hand-parsed this file because nothing here read it, which is how a
    fast stage sitting at 89-100% of the daemon's own cgroup went unnoticed for a week (F849).

    TWO READINGS THAT ARE NOT MEASUREMENTS, excluded from `series` and reported apart, because
    both read exactly like a stage at its ceiling:
      * `samples: 0` — the sampler never got a reading, so the figure is an UPPER BOUND rather
        than a peak; the tell is a `peak_bytes` a few KB ABOVE `limit_bytes`, which no real
        peak can be. NOT OBSERVED IN THIS FILE: all 535 rows on 2026-11-09 carried
        `samples >= 1` and none exceeded its limit. The shape comes from the UITEST
        container's own reading, which `candidate_gate` prints to stdout (`"bound": "upper"`,
        `proves_no_oom: false`) and which this file does not receive — a run comparing the two
        by eye will otherwise read the ui container as pinned at its ceiling when the sampled
        release-gate figure for the same stage is ~48%. The guard is kept because it costs a
        branch and the alternative is a silent 100%.
      * `covers_stage_work: false` — the window does not span the work the stage did, so the
        peak belongs to something else (a ui stage runs in its own container; the engine's
        cgroup reading for it says nothing about the suite).
    """
    wanted = {stamp for stamp, _ in stamps}
    path = evidence / 'memory-peaks.jsonl'
    rows = []
    try:
        for line in path.read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get('stamp') in wanted:
                rows.append(row)
    except OSError:
        return {'series': {}, 'unsampled': [], 'not_covering': [], 'file': str(path)}
    series, unsampled, not_covering = collections.defaultdict(list), [], []
    for row in rows:
        entry = {'stamp': row.get('stamp'), 'at': row.get('at'),
                 'pct': row.get('peak_pct_of_limit'), 'held_pct': row.get('held_pct_of_limit'),
                 'limit_bytes': row.get('limit_bytes'),
                 'seconds': row.get('seconds'),
                 'ceiling_events': (row.get('events_during_stage') or {}).get('max')}
        if not row.get('samples'):
            unsampled.append({**entry, 'stage': row.get('stage')})
        elif not row.get('covers_stage_work'):
            not_covering.append({**entry, 'stage': row.get('stage')})
        else:
            series[row.get('stage')].append(entry)
    for stage_rows in series.values():
        stage_rows.sort(key=lambda r: str(r['at']), reverse=True)
    return {'series': dict(series), 'unsampled': unsampled,
            'not_covering': not_covering, 'file': str(path)}


def fold(evidence, stamps, slow_s, rerun_min):
    # `slowest` is a MAX over the whole window, so one bad gate and a chronic cost render the
    # same. `seen`/`slow_in` separate them: a node slow in 1 of 3 gates is an incident to date,
    # one slow in 3 of 3 is the suite's cost. Read as "slow_in/seen" beside the seconds.
    slowest, seen, slow_in = {}, collections.Counter(), collections.Counter()
    reruns, verdicts = collections.Counter(), []
    for stamp, result_file in stamps:
        try:
            summary = json.loads(result_file.read_text())
        except (OSError, ValueError):
            continue
        verdicts.append({
            'stamp': stamp,
            # a `release` summary carries a verdict over its stages; a `tests` summary is one
            # stage and says only whether that invocation passed.
            'verdict': (summary.get('verdict')
                        or ('pass' if summary.get('exit_code') == 0 else 'fail')),
            'flake_ratio': summary.get('flake_ratio'),
            'stages': {s['stage']: s['seconds'] for s in summary.get('stages', [])},
        })
        for progress in evidence.glob(f'{stamp}*.progress.jsonl'):
            for line in progress.read_text().splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get('event') != 'report':
                    continue
                node = row.get('nodeid')
                if not node:
                    continue
                if row.get('outcome') == 'rerun':
                    reruns[node] += 1
                duration = float(row.get('duration') or 0)
                if row.get('phase') == 'call':
                    seen[node] += 1
                    if duration >= slow_s:
                        slow_in[node] += 1
                    if duration > slowest.get(node, 0):
                        slowest[node] = duration
    return {
        'gates': len(verdicts),
        'slow': sorted(({'nodeid': n, 'seconds': round(d, 2),
                         'slow_in': slow_in[n], 'seen': seen[n]}
                        for n, d in slowest.items() if d >= slow_s),
                       key=lambda r: -r['seconds']),
        'reruns': sorted(({'nodeid': n, 'reruns': c}
                          for n, c in reruns.items() if c > rerun_min),
                         key=lambda r: -r['reruns']),
        'verdicts': verdicts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence', type=Path,
                        default=Path(os.environ.get('AUDIT_GATE_EVIDENCE', DEFAULT_EVIDENCE)))
    parser.add_argument('--gates', type=int, default=10)
    parser.add_argument('--slow-s', type=float, default=10.0)
    parser.add_argument('--rerun-min', type=int, default=2)
    parser.add_argument('--top', type=int, default=20,
                        help='how many rows of each list the text rendering prints '
                             '(--json always carries them all)')
    parser.add_argument('--all-stamps', action='store_true',
                        help='fold ad-hoc `tests` invocations too (default: release stamps '
                             'only — an ad-hoc run is usually a deliberate red-first proof, '
                             'whose failures and reruns are by design, not flakes)')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    if not args.evidence.is_dir():
        print(f'no gate evidence at {args.evidence}', file=sys.stderr)
        return 2
    stamps = gates(args.evidence, args.gates, all_stamps=args.all_stamps)
    folded = fold(args.evidence, stamps, args.slow_s, args.rerun_min)
    folded['memory'] = memory(args.evidence, stamps)
    folded['window'] = 'all stamps' if args.all_stamps else 'release stamps only'
    if args.json:
        print(json.dumps(folded, indent=2))
        return 0
    print(f'{folded["gates"]} gate(s) folded from {args.evidence}')
    print(f'\nSLOW (call phase over {args.slow_s}s) — {len(folded["slow"])}, top {args.top}')
    for row in folded['slow'][:args.top]:
        print(f'  {row["seconds"]:>7.2f}s  slow in {row["slow_in"]}/{row["seen"]}  '
              f'{row["nodeid"]}')
    print(f'\nRERUN (more than {args.rerun_min} across the window) — '
          f'{len(folded["reruns"])}, top {args.top}')
    for row in folded['reruns'][:args.top]:
        print(f'  {row["reruns"]:>7}x  {row["nodeid"]}')
    mem = folded['memory']
    print('\nMEMORY (per stage, newest first; sampled readings that cover the stage — the '
          'first figure counts reclaimable page cache, "held" is anon+swap, what an OOM is about)')
    for stage, rows in sorted(mem['series'].items()):
        pcts = ' / '.join(f'{r["pct"]}%' + (f' (held {r["held_pct"]}%)' if r['held_pct'] else '')
                          for r in rows if r['pct'] is not None)
        print(f'  {stage:<12} {pcts or "(no sampled reading)"}')
        for row in rows:
            if row['ceiling_events']:
                print(f'               {row["stamp"]:<26} {row["ceiling_events"]} ceiling events')
    for label, rows in (('UNSAMPLED (an upper bound, not a peak)', mem['unsampled']),
                        ('NOT COVERING THE STAGE (another container\'s figure)',
                         mem['not_covering'])):
        if rows:
            print(f'  {label}: '
                  + ', '.join(f'{r["stage"]}@{r["pct"]}%' for r in rows[:args.top]))
    print('\nVERDICTS')
    for row in folded['verdicts']:
        stages = ' '.join(f'{k}={v}s' for k, v in row['stages'].items())
        ratio = '' if row['flake_ratio'] is None else f' flake_ratio={row["flake_ratio"]}'
        print(f'  {row["stamp"]:<26} {row["verdict"]:<8}{ratio}  {stages}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
