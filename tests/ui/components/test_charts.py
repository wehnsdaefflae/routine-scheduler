"""The charts: their colours follow the theme, and a run without a recorded price is never drawn as
one that cost nothing."""

from __future__ import annotations

import pytest

CHART = """([type, prices]) => import('/static/components/ui/charts.js').then((m) => {
  const day = (back) => new Date(Date.now() - back * 86400000).toISOString().slice(0, 10);
  const runs = prices.map(([back, notional]) => ({
    day: day(back), routine: 'a', tokens_in: 1, tokens_out: 1, cost: 0, elapsed_s: 1,
    notional: notional ?? 0, unpriced_runs: notional == null ? 1 : 0 }));
  const node = m.chartNode({ metric: 'notional', group: 'none', range: 7, type }, runs,
                           m.colorMap(runs, 'none'));
  document.body.append(node);
  const tips = [...node.querySelectorAll('rect[fill="transparent"]')].map((hit) => {
    hit.dispatchEvent(new MouseEvent('mousemove', { clientX: 5, clientY: 5 }));
    return [...document.querySelector('.chart-tip').children].slice(1).map((l) => l.textContent);
  });
  m.hideTip();
  const out = { tips, text: node.textContent,
                beside: node.querySelector('[data-left-out]')?.textContent ?? null,
                lines: [...node.querySelectorAll('polyline')].map(
                  (l) => new Set(l.getAttribute('points').split(' ')).size) };
  node.remove();
  return out;
})"""


@pytest.fixture
def chart(ui, ui_page):
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    return lambda type_, prices: ui_page.evaluate(CHART, [type_, prices])


def test_unpriced_runs_are_counted_beside_the_sum(chart):
    """In all, and at the day they belong to."""
    got = chart("bars", [[1, 2.0], [1, None], [0, None], [0, None]])
    assert got["beside"] == "+ 3 runs unpriced"
    assert got["tips"][-2:] == [["total: $2.00", "1 run unpriced"], ["2 runs unpriced"]]


def test_a_line_breaks_at_a_day_nobody_priced(chart):
    """Days 6..0 back: four known, the unpriced one, two known. A quiet day is a real zero."""
    assert chart("line", [[4, 1.0], [2, None], [1, 1.0]])["lines"] == [4, 2]


def test_a_range_with_no_priced_run_draws_no_chart_of_zeros(chart):
    """Nothing is known, which is said in words."""
    got = chart("bars", [[0, None]])
    assert got["text"] == "no notional cost known in this range · 1 run unpriced"
    assert got["tips"] == []


def test_priced_and_free_runs_need_no_note(chart):
    """A price of nothing is a price."""
    got = chart("bars", [[0, 0.0], [0, 1.5]])
    assert got["beside"] is None and got["tips"][-1] == ["total: $1.50"]


MARKS = """(theme) => import('/static/components/ui/charts.js').then((m) => {
  document.documentElement.dataset.theme = theme;
  const day = new Date().toISOString().slice(0, 10);
  const runs = ['alpha', 'beta'].map((routine, i) => ({
    day, routine, tokens_in: 100 * (i + 1), tokens_out: 0, cost: 0, elapsed_s: 1 }));
  const node = m.chartNode({ metric: 'tokens', group: 'routine', range: 7, type: 'bar' },
                           runs, m.colorMap(runs, 'routine'));
  document.body.append(node);
  const probe = document.createElement('span');
  document.body.append(probe);
  const token = (name) => { probe.style.color = `var(${name})`;
                            return getComputedStyle(probe).color; };
  const out = {
    fills: [...node.querySelectorAll('svg rect[stroke]')].map((r) => getComputedStyle(r).fill),
    swatches: [...node.querySelectorAll('.chart-swatch')].map(
      (s) => getComputedStyle(s).backgroundColor),
    tokens: [token('--series-1'), token('--series-2')], slug: m.slugColor('anything') };
  node.remove(); probe.remove();
  return out;
})"""


def test_the_marks_and_the_legend_wear_the_themes_series_colours(ui, ui_page):
    """The larger share takes the first colour, in the bars and in the legend alike, and another
    theme has another set."""
    ui_page.goto(ui.url)
    ui_page.wait_for_selector(".topbar")
    dark, light = (ui_page.evaluate(MARKS, theme) for theme in ("dark", "light"))
    for got in (dark, light):
        assert sorted(set(got["fills"])) == sorted(got["tokens"]), got
        assert got["swatches"] == got["tokens"], got
        assert got["slug"].startswith("var(--series-"), got
    assert dark["tokens"][0] != light["tokens"][0], "the series colour ignores the theme"
