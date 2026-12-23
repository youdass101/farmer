/*
 * Dashboard enhancement layer, loaded by waste.html and production.html.
 * Input: chart dictionaries emitted by analytics.py through the json_script
 * blocks in analytics_charts.html; DOM hooks come from the shared templates.
 * Output: SVG charts, exact-value tables, sorting, tabs and filter loading state.
 * No network requests or production writes: GET forms remain normal navigation.
 * Layout/colors belong to farmer/sass/pages/_analytics.scss; SVG attributes
 * below describe chart geometry, not inline CSS.
 */
(() => {
    const format = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });
    const svgNamespace = 'http://www.w3.org/2000/svg';

    // Build text nodes rather than HTML so crop names and notes cannot inject markup.
    // Takes a tag, nullable text, attribute map and SVG flag; returns an unattached
    // DOM node used by the rendering helpers. Appending it is the caller's job.
    function element(tag, text, attributes = {}, svg = false) {
        const node = svg ? document.createElementNS(svgNamespace, tag) : document.createElement(tag);
        Object.entries(attributes).forEach(([name, value]) => node.setAttribute(name, value));
        if (text !== null) node.textContent = text;
        return node;
    }

    // Offer the same underlying numbers in a readable table beside every chart.
    // Takes a target element and chart {title, unit, labels, series[{name, values}]}.
    // Appends a table and returns nothing; mountCharts calls it only on expansion.
    function renderDataTable(container, chart) {
        if (!container) return;
        const table = element('table', null, { class: 'insights-table' });
        table.append(element('caption', `${chart.title} (${chart.unit})`));
        const head = element('thead', null);
        const headings = element('tr', null);
        ['Group', ...chart.series.map(series => series.name)].forEach(label => headings.append(element('th', label, { scope: 'col' })));
        head.append(headings); table.append(head);
        const body = element('tbody', null);
        chart.labels.forEach((label, index) => {
            const row = element('tr', null);
            row.append(element('th', label, { scope: 'row' }));
            chart.series.forEach(series => row.append(element('td', series.values[index] == null ? '—' : format.format(series.values[index]))));
            body.append(row);
        });
        table.append(body); container.append(table);
    }

    // Draw scaled SVG lines or horizontal bars, with accessible values and tooltips.
    // Takes a chart target, the shared chart payload and Set of visible series
    // indexes. Replaces only that target's children; it never changes source data.
    function renderChart(container, chart, visible) {
        container.replaceChildren();
        if (!chart.labels.length) { container.append(element('p', 'No matching events.')); return; }
        const active = chart.series.map((series, index) => ({ ...series, index })).filter(series => visible.has(series.index));
        if (!active.length) { container.append(element('p', 'Select a series to display.')); return; }
        const values = active.flatMap(series => series.values).filter(value => value != null && Number.isFinite(value));
        const max = values.reduce((highest, value) => Math.max(highest, value), 1);
        const line = chart.kind === 'line';
        const width = 800;
        const height = line ? 320 : Math.max(180, chart.labels.length * (active.length * 24 + 24) + 45);
        const svg = element('svg', null, { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': `${chart.title}, ${chart.unit}` }, true);
        svg.append(element('title', `${chart.title} (${chart.unit}). Exact values are in View chart data.`, {}, true));
        if (line) {
            const left = 78, right = 765, top = 35, bottom = 255;
            for (let step = 0; step <= 4; step++) {
                const y = bottom - (bottom - top) * step / 4;
                svg.append(element('line', null, { x1: left, x2: right, y1: y, y2: y, class: 'chart-grid' }, true));
                svg.append(element('text', format.format(max * step / 4), { x: left - 10, y: y + 4, 'text-anchor': 'end', class: 'chart-label' }, true));
            }
            const x = index => chart.labels.length === 1 ? (left + right) / 2 : left + (right - left) * index / (chart.labels.length - 1);
            active.forEach(series => {
                let segment = [];
                // Nulls are missing observations, not zero values; do not join across them.
                // End each contiguous segment when an observation is missing.
                const flush = () => { if (segment.length) svg.append(element('polyline', null, { points: segment.join(' '), class: `chart-line chart-color--${series.index % 4}` }, true)); segment = []; };
                series.values.forEach((value, index) => {
                    if (value == null) { flush(); return; }
                    const y = bottom - (bottom - top) * value / max;
                    segment.push(`${x(index)},${y}`);
                    if (chart.labels.length <= 120) {
                        const dot = element('circle', null, { cx: x(index), cy: y, r: 4, class: `chart-dot chart-color--${series.index % 4}`, tabindex: '0' }, true);
                        dot.append(element('title', `${chart.labels[index]} · ${series.name}: ${format.format(value)} ${chart.unit}`, {}, true));
                        svg.append(dot);
                    }
                });
                flush();
            });
            const stride = Math.max(1, Math.ceil(chart.labels.length / 6));
            chart.labels.forEach((label, index) => {
                if (index % stride === 0 || index === chart.labels.length - 1) svg.append(element('text', label, { x: x(index), y: 285, 'text-anchor': 'middle', class: 'chart-label' }, true));
            });
            svg.append(element('text', chart.unit, { x: left, y: 18, class: 'chart-label' }, true));
        } else {
            const left = 270, plotWidth = 410, step = active.length * 24 + 24;
            chart.labels.forEach((label, index) => {
                const y = 28 + index * step;
                const text = element('text', label.length > 30 ? `${label.slice(0, 28)}…` : label, { x: 255, y: y + 12, 'text-anchor': 'end', class: 'chart-label' }, true);
                text.append(element('title', label, {}, true)); svg.append(text);
                active.forEach((series, seriesIndex) => {
                    const value = series.values[index], rowY = y + seriesIndex * 24;
                    if (value == null) { svg.append(element('text', '—', { x: left, y: rowY + 13, class: 'chart-label' }, true)); return; }
                    const bar = element('rect', null, { x: left, y: rowY, width: plotWidth * value / max, height: 16, rx: 3, class: `chart-bar chart-color--${series.index % 4}`, tabindex: '0' }, true);
                    bar.append(element('title', `${label} · ${series.name}: ${format.format(value)} ${chart.unit}`, {}, true)); svg.append(bar);
                    svg.append(element('text', `${format.format(value)} ${chart.unit}`, { x: left + plotWidth * value / max + 8, y: rowY + 13, class: 'chart-label' }, true));
                });
            });
        }
        container.append(svg);
        if (line) {
            const readout = element('output', 'Hover or tap the chart for exact values.', { class: 'chart-readout', 'aria-live': 'off' });
            // One readout avoids creating thousands of focusable points for long histories.
            // Maps a pointer/click's chart position back to a label index and writes
            // exact values below the SVG; returns nothing and applies no CSS styles.
            const showPoint = event => {
                const bounds = svg.getBoundingClientRect();
                const position = ((event.clientX - bounds.left) * 800 / bounds.width - 78) / (765 - 78);
                const index = Math.max(0, Math.min(chart.labels.length - 1, Math.round(position * (chart.labels.length - 1))));
                readout.textContent = `${chart.labels[index]} · ` + active.map(series => `${series.name}: ${series.values[index] == null ? '—' : format.format(series.values[index])} ${chart.unit}`).join(' · ');
            };
            svg.addEventListener('pointermove', showPoint);
            svg.addEventListener('click', showPoint);
            container.append(readout);
        }
    }

    // Legends toggle series without changing filters or the underlying data table.
    // Takes no arguments: discovers [data-chart-source] JSON blocks and connects
    // each group/index to its chart and table targets. Group names must match
    // analytics_charts.html's chart_group so multiple tabs cannot collide.
    function mountCharts() {
        document.querySelectorAll('[data-chart-source]').forEach(source => {
            const payload = source.querySelector('script');
            const group = source.dataset.chartSource;
            let charts;
            try { charts = JSON.parse(payload.textContent); } catch { return; }
            charts.forEach((chart, index) => {
                const container = document.querySelector(`[data-chart-group="${group}"][data-chart-index="${index}"]`);
                if (!container) return;
                const visible = new Set(chart.series.map((_, seriesIndex) => seriesIndex));
                const legend = element('div', null, { class: 'chart-legend', 'aria-label': 'Toggle chart series' });
                chart.series.forEach((series, seriesIndex) => {
                    const button = element('button', series.name, { type: 'button', 'aria-pressed': 'true', class: `chart-series chart-series--${seriesIndex % 4}` });
                    button.addEventListener('click', () => {
                        if (visible.has(seriesIndex)) visible.delete(seriesIndex); else visible.add(seriesIndex);
                        button.setAttribute('aria-pressed', String(visible.has(seriesIndex)));
                        renderChart(container, chart, visible);
                    });
                    legend.append(button);
                });
                container.before(legend);
                renderChart(container, chart, visible);
                const tableContainer = document.querySelector(`[data-chart-group="${group}"][data-chart-table="${index}"]`);
                // Defer potentially large source tables until a reader asks to inspect them.
                tableContainer.closest('details').addEventListener('toggle', () => {
                    if (tableContainer.closest('details').open && !tableContainer.firstChild) renderDataTable(tableContainer, chart);
                });
            });
        });
    }

    // Sort only the visible page, preserving numeric values and announcing direction.
    // Reads [data-sortable] tables and optional cell data-sort values. Clicks
    // reorder existing tbody rows and update aria-sort; no server request occurs.
    function mountSorting() {
        document.querySelectorAll('[data-sortable]').forEach(table => {
            table.querySelectorAll('thead th').forEach((heading, column) => {
                const button = heading.querySelector('button');
                if (!button) return;
                button.addEventListener('click', () => {
                    const ascending = heading.getAttribute('aria-sort') !== 'ascending';
                    table.querySelectorAll('thead th').forEach(other => other.removeAttribute('aria-sort'));
                    heading.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
                    const rows = Array.from(table.tBodies[0].rows);
                    if (rows.some(row => row.cells.length <= column)) return;
                    const value = row => row.cells[column].dataset.sort ?? row.cells[column].textContent.trim();
                    rows.sort((a, b) => {
                        const left = value(a), right = value(b);
                        const numeric = left !== '' && right !== '' && Number.isFinite(Number(left)) && Number.isFinite(Number(right));
                        return (numeric ? Number(left) - Number(right) : left.localeCompare(right)) * (ascending ? 1 : -1);
                    });
                    rows.forEach(row => table.tBodies[0].append(row));
                });
            });
        });
    }

    // Native links remain usable without JS; enhanced tabs support keyboard navigation.
    // Connects .insights-tabs href hashes to production.html section IDs. Outputs
    // ARIA tab/panel relationships and hidden states; preserves the HTML fallback.
    function mountTabs() {
        const navigation = document.querySelector('.insights-tabs');
        if (!navigation) return;
        const links = Array.from(navigation.querySelectorAll('a'));
        navigation.setAttribute('role', 'tablist');
        // Keep one selected tab in the keyboard order and connect it to its panel.
        // Takes one tab anchor; updates all sibling tabs/panels and returns nothing.
        const activate = link => {
            links.forEach((item, index) => {
                const panel = document.querySelector(item.getAttribute('href'));
                const selected = item === link;
                item.id = `analytics-tab-${index}`; item.setAttribute('role', 'tab');
                item.setAttribute('aria-selected', String(selected)); item.setAttribute('aria-controls', panel.id);
                item.tabIndex = selected ? 0 : -1;
                panel.setAttribute('role', 'tabpanel'); panel.setAttribute('aria-labelledby', item.id); panel.hidden = !selected;
            });
        };
        links.forEach((link, index) => {
            link.addEventListener('click', () => activate(link));
            link.addEventListener('keydown', event => {
                let next;
                if (event.key === 'ArrowRight') next = (index + 1) % links.length;
                if (event.key === 'ArrowLeft') next = (index - 1 + links.length) % links.length;
                if (event.key === 'Home') next = 0;
                if (event.key === 'End') next = links.length - 1;
                if (next !== undefined) { event.preventDefault(); activate(links[next]); links[next].focus(); }
            });
        });
        activate(links.find(link => link.getAttribute('href') === location.hash) || links[0]);
    }

    // Reflect custom-date selection and expose pending navigation to assistive technology.
    // Reads the shared GET form. Toggles date fields, sets a loading label on
    // submit and restores it on browser history navigation. Server validation
    // remains authoritative in AnalyticsFilterForm; this changes presentation only.
    function mountFilters() {
        const form = document.querySelector('.insights-filters');
        if (!form) return;
        const period = form.querySelector('[name="period"]');
        // R&D reuses the filter shell with explicit dates rather than preset codes.
        const update = () => { if (period) form.querySelectorAll('[data-custom-date]').forEach(field => { field.hidden = period.value !== 'custom'; }); };
        if (period) { period.addEventListener('change', update); update(); }
        form.addEventListener('submit', () => {
            document.querySelector('.insights').setAttribute('aria-busy', 'true');
            form.querySelector('button[type="submit"]').textContent = 'Loading…';
        });
        window.addEventListener('pageshow', () => {
            document.querySelector('.insights').removeAttribute('aria-busy');
            form.querySelector('button[type="submit"]').textContent = 'Apply filters';
        });
    }
    // The script is loaded with defer, so template DOM hooks already exist here.
    mountCharts(); mountSorting(); mountTabs(); mountFilters();
})();
