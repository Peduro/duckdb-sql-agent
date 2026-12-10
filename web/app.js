// Demo page for duckdb-sql-agent. No framework, no build step.
// Everything from the server is inserted with textContent, never innerHTML.
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const form = $("#ask-form");
  const input = $("#q");
  const button = $("#go");
  const counter = $("#count");
  const out = $("#out");
  const chips = Array.from(document.querySelectorAll(".chip"));
  const MAX = 300;
  const SVG = "http://www.w3.org/2000/svg";
  const SERIES = ["#8fcfb3", "#d7b98d", "#a4aba6"];
  const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

  let busy = false;
  let ticker = null;
  let chartObserver = null;

  // ---------- tiny DOM helpers ----------
  function h(tag, props, ...kids) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else node.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return node;
  }
  function s(tag, attrs, text) {
    const node = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // ---------- input ----------
  function updateCount() {
    const n = input.value.length;
    counter.textContent = `${n}/${MAX}`;
    counter.classList.toggle("near", n > MAX - 40);
  }
  input.addEventListener("input", updateCount);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      form.requestSubmit();
    }
  });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    ask(input.value);
  });
  for (const chip of chips) {
    chip.addEventListener("click", () => {
      input.value = chip.textContent.trim();
      updateCount();
      ask(input.value);
    });
  }

  function setBusy(on) {
    busy = on;
    button.disabled = on;
    button.textContent = on ? "Asking…" : "Ask";
    for (const chip of chips) chip.disabled = on;
    if (!on && ticker) {
      clearInterval(ticker);
      ticker = null;
    }
  }

  // ---------- request ----------
  async function ask(raw) {
    const question = raw.trim().slice(0, MAX);
    if (busy) return;
    if (question.length < 3) {
      show(question, note("bad", "Type a question first.", "Questions need at least 3 characters."));
      input.focus();
      return;
    }
    const url = new URL(location.href);
    url.searchParams.set("q", question);
    history.replaceState(null, "", url);

    setBusy(true);
    showLoading(question);
    let res;
    let body = null;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 90000);
    try {
      res = await fetch("/ask", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ question, explain: true }),
        signal: ctrl.signal,
      });
      body = await res.json().catch(() => null);
    } catch (err) {
      clearTimeout(timer);
      setBusy(false);
      show(question, err.name === "AbortError"
        ? note("bad", "That took too long.", "Try again, or ask something a bit simpler.")
        : note("bad", "Couldn't reach the server.", "Check your connection and try again."));
      return;
    }
    clearTimeout(timer);
    setBusy(false);
    if (!res.ok) {
      show(question, httpError(res.status, body && body.detail));
      return;
    }
    show(question, renderResult(body));
  }

  function httpError(status, detail) {
    const text = typeof detail === "string" ? detail : "";
    if (status === 429) {
      const wait = (text.match(/(\d+)s/) || [])[1];
      return note("warm", "You're asking faster than this demo allows.",
        `It takes up to 8 questions a minute per visitor. Try again in ${wait ? wait + " seconds" : "a minute"}.`);
    }
    if (status === 422) return note("bad", "That question doesn't fit.", "Questions need to be 3 to 300 characters.");
    if (status === 503 && /busy/i.test(text)) {
      return note("warm", "A couple of questions are already running.", "Try again in a few seconds.");
    }
    if (status === 503) return note("bad", "The demo isn't available right now.", "Please try again later.");
    if (status === 504) return note("bad", "That took too long.", "Try again, or ask something a bit simpler.");
    return note("bad", "Something went wrong on the server.", "Try again in a moment.");
  }

  // ---------- rendering ----------
  function show(question, ...nodes) {
    if (chartObserver) {
      chartObserver.disconnect();
      chartObserver = null;
    }
    out.hidden = false;
    out.replaceChildren(h("p", { class: "out-q", text: question ? `> ${question}` : "" }), ...nodes.flat());
  }

  function showLoading(question) {
    const label = h("span", { text: "Writing SQL… 0.0s" });
    const hint = h("p", { class: "meta", hidden: true,
      text: "The first question on a fresh server also builds the database, which adds a few seconds." });
    show(question, h("div", { class: "status", role: "status" }, h("span", { class: "spinner", "aria-hidden": "true" }), label), hint);
    const start = performance.now();
    ticker = setInterval(() => {
      const t = (performance.now() - start) / 1000;
      label.textContent = `${t < 3 ? "Writing SQL" : "Checking, running and explaining"}… ${t.toFixed(1)}s`;
      if (t > 6) hint.hidden = false;
    }, 100);
    out.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function note(kind, title, text) {
    return h("div", { class: `note ${kind}` }, h("strong", { text: title }), text ? h("span", { text }) : null);
  }

  function renderResult(r) {
    const nodes = [];
    if (r.status === "unanswerable") {
      nodes.push(note("warm", "This database can't answer that.", r.reason || ""));
      nodes.push(trace(r, false));
      return nodes;
    }
    if (r.status !== "ok") {
      const reason = r.reason || "";
      if (/rate limit|\b429\b|try again in a minute/i.test(reason)) {
        nodes.push(note("warm", "The free model quota is busy, try again in a minute.",
          "This demo runs on a free API tier that allows a limited number of tokens per minute."));
      } else {
        nodes.push(note("bad", "Couldn't get a working query.", reason));
      }
      if (r.attempts && r.attempts.length) nodes.push(trace(r, true));
      return nodes;
    }

    nodes.push(h("p", { class: "answer", text: r.answer || "Here's what the query returned." }));
    const tokens = (r.prompt_tokens || 0) + (r.completion_tokens || 0);
    const meta = h("p", { class: "meta" },
      `${r.rows.length} row${r.rows.length === 1 ? "" : "s"}${r.truncated ? " (capped)" : ""}`,
      ` · ${r.llm_calls} model call${r.llm_calls === 1 ? "" : "s"} · ${tokens.toLocaleString("en-US")} tokens`,
      ` · ${(r.latency_ms / 1000).toFixed(1)}s`,
      r.wait_ms > 500 ? ` (${(r.wait_ms / 1000).toFixed(0)}s of it waiting for the free model quota)` : "",
      r.repaired ? h("span", { class: "fixed", text: ` · fixed itself after ${r.attempts.length - 1} failed attempt${r.attempts.length > 2 ? "s" : ""}` }) : null);
    nodes.push(meta);
    if (r.chart) {
      const box = h("div", { class: "chart" });
      nodes.push(box);
      // draw after it's in the page so we know its width
      requestAnimationFrame(() => mountChart(box, r.chart, r.columns, r.rows));
    }
    nodes.push(table(r.columns, r.rows));
    nodes.push(trace(r, r.repaired));
    return nodes;
  }

  const STAGES = { ok: ["ran", "ok"], guard: ["rejected by the guard", "err"], execute: ["failed to run", "err"] };

  function trace(r, open) {
    const n = (r.attempts || []).length;
    const title = n > 1 ? `SQL · ${n} attempts${r.repaired ? ", fixed itself" : ""}` : n ? "Show the SQL" : "Details";
    const box = h("details", { class: "trace", open: open || undefined }, h("summary", { text: title }));
    if (!n) {
      box.append(h("div", { class: "attempt" }, h("p", { class: "meta", text: "The model declined before writing any SQL." })));
    }
    (r.attempts || []).forEach((a, i) => {
      const [label, cls] = STAGES[a.stage] || [a.stage, ""];
      box.append(h("div", { class: "attempt" },
        h("span", { class: `tag ${cls}`, text: `attempt ${i + 1} · ${label}` }),
        a.sql ? h("pre", null, h("code", { text: a.sql })) : null,
        a.error ? h("p", { class: "err-text", text: a.error }) : null));
    });
    return box;
  }

  // ---------- table ----------
  function isNum(v) {
    return typeof v === "number" && Number.isFinite(v);
  }
  function fmt(v, col) {
    if (v === null || v === undefined) return "null";
    if (isNum(v)) {
      if (Number.isInteger(v)) return Math.abs(v) < 10000 || /year|key|id$/i.test(col) ? String(v) : v.toLocaleString("en-US");
      return v.toLocaleString("en-US", { maximumFractionDigits: 2 });
    }
    return String(v);
  }
  function table(columns, rows) {
    const LIMIT = 200;
    const numeric = columns.map((_, i) => rows.length > 0 && rows.every((r) => r[i] === null || isNum(r[i])));
    const head = h("tr", null, columns.map((c, i) => h("th", { class: numeric[i] ? "num" : null, scope: "col", text: c })));
    const body = rows.slice(0, LIMIT).map((r) =>
      h("tr", null, r.map((v, i) => h("td", { class: numeric[i] ? "num" : null, text: fmt(v, columns[i]) }))));
    const wrap = h("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": "Query result" },
      h("table", null, h("thead", null, head), h("tbody", null, body)));
    if (!rows.length) return [wrap, h("p", { class: "table-note", text: "The query returned no rows." })];
    if (rows.length > LIMIT) return [wrap, h("p", { class: "table-note", text: `Showing the first ${LIMIT} of ${rows.length} rows.` })];
    return wrap;
  }

  // ---------- charts (inline SVG) ----------
  function mountChart(box, chart, columns, rows) {
    const xi = columns.indexOf(chart.x);
    const yis = (chart.y || []).map((c) => columns.indexOf(c)).filter((i) => i >= 0).slice(0, 3);
    if (xi < 0 || !yis.length) return box.remove();
    const data = rows.filter((r) => yis.every((i) => isNum(r[i])));
    if (data.length < (chart.kind === "line" ? 2 : 1)) return box.remove();

    let lastWidth = 0;
    const draw = () => {
      const width = Math.floor(box.clientWidth);
      if (!width || width === lastWidth) return;
      lastWidth = width;
      const svg = chart.kind === "line" ? lineChart(width, data, xi, yis) : barChart(width, data, xi, yis[0]);
      const label = `${chart.kind} chart of ${yis.map((i) => columns[i]).join(", ")} by ${columns[xi]}`;
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", label);
      const kids = [svg];
      if (yis.length > 1) {
        kids.push(h("div", { class: "legend" }, yis.map((i, k) =>
          h("span", null, h("i", { style: `background:${SERIES[k]}` }), columns[i]))));
      }
      box.replaceChildren(...kids);
    };
    draw();
    chartObserver = new ResizeObserver(() => requestAnimationFrame(draw));
    chartObserver.observe(box);
  }

  function niceTicks(lo, hi, count) {
    if (hi === lo) hi = lo + 1;
    const raw = (hi - lo) / count;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((st) => st >= raw) || raw;
    const start = Math.floor(lo / step) * step;
    const ticks = [];
    for (let v = start; v <= hi + step * 0.5; v += step) ticks.push(Number(v.toPrecision(12)));
    return ticks;
  }

  function xLabel(v) {
    const t = String(v);
    return /^\d{4}-\d{2}-\d{2}/.test(t) ? t.slice(0, 10) : t;
  }

  function lineChart(W, data, xi, yis) {
    const H = Math.round(Math.min(300, Math.max(200, W * 0.42)));
    const m = { top: 12, right: 16, bottom: 28, left: 52 };
    const iw = W - m.left - m.right;
    const ih = H - m.top - m.bottom;
    const values = data.flatMap((r) => yis.map((i) => r[i]));
    const ticks = niceTicks(Math.min(0, ...values), Math.max(0, ...values), 4);
    const lo = ticks[0];
    const hi = ticks[ticks.length - 1];
    const x = (k) => m.left + (data.length === 1 ? iw / 2 : (k * iw) / (data.length - 1));
    const y = (v) => m.top + ih - ((v - lo) / (hi - lo || 1)) * ih;
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H });

    for (const t of ticks) {
      svg.append(s("line", { class: "grid", x1: m.left, x2: W - m.right, y1: y(t), y2: y(t) }));
      svg.append(s("text", { x: m.left - 8, y: y(t) + 4, "text-anchor": "end" }, compact.format(t)));
    }
    const maxLabels = Math.max(2, Math.floor(iw / 64));
    const every = Math.ceil(data.length / maxLabels);
    data.forEach((r, k) => {
      if (k % every === 0 || k === data.length - 1) {
        const anchor = k === 0 ? "start" : k === data.length - 1 ? "end" : "middle";
        svg.append(s("text", { x: x(k), y: H - 8, "text-anchor": anchor }, xLabel(r[xi])));
      }
    });
    yis.forEach((i, si) => {
      const d = data.map((r, k) => `${k ? "L" : "M"}${x(k).toFixed(1)},${y(r[i]).toFixed(1)}`).join("");
      svg.append(s("path", { d, fill: "none", stroke: SERIES[si], "stroke-width": 2, "stroke-linejoin": "round" }));
      if (data.length <= 40) {
        data.forEach((r, k) => svg.append(s("circle", { cx: x(k), cy: y(r[i]), r: 3, fill: SERIES[si] })));
      }
    });
    return svg;
  }

  function barChart(W, data, xi, yi) {
    const rowH = 28;
    const barH = 16;
    const labelW = Math.min(Math.round(W * 0.38), 200);
    const valueW = 58;
    const plotW = Math.max(40, W - labelW - valueW);
    const H = data.length * rowH + 4;
    const vals = data.map((r) => r[yi]);
    const lo = Math.min(0, ...vals);
    const hi = Math.max(0, ...vals);
    const sx = (v) => labelW + ((v - lo) / (hi - lo || 1)) * plotW;
    const maxChars = Math.max(4, Math.floor((labelW - 10) / 6.8));
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H });
    data.forEach((r, k) => {
      const yTop = k * rowH + 2;
      const label = String(r[xi] ?? "null");
      const text = s("text", { x: labelW - 10, y: yTop + barH - 3, "text-anchor": "end" },
        label.length > maxChars ? label.slice(0, maxChars - 1) + "…" : label);
      text.append(s("title", {}, label));
      svg.append(text);
      const x0 = sx(Math.min(0, r[yi]));
      const x1 = sx(Math.max(0, r[yi]));
      svg.append(s("rect", { x: x0, y: yTop, width: Math.max(1, x1 - x0), height: barH, rx: 3, fill: SERIES[0] }));
      svg.append(s("text", { class: "val", x: x1 + 6, y: yTop + barH - 3 }, compact.format(r[yi])));
    });
    return svg;
  }

  // ---------- start ----------
  updateCount();
  const initial = new URLSearchParams(location.search).get("q");
  if (initial) {
    input.value = initial.slice(0, MAX);
    updateCount();
    ask(input.value);
  }
})();
