"use strict";
// pyspecan web view: all logic lives in the server, this only draws and forwards input.

const $ = (id) => document.getElementById(id);
const SI = [[1e9, "G"], [1e6, "M"], [1e3, "k"]];
const MARGIN = {l: 62, r: 12, t: 8, b: 24};
const GRID = "rgba(255,255,255,0.15)", TEXT = "#bbb";
const DIV_LINE = "rgba(255,255,255,0.22)", DIVS = 10; // the division lines, drawn over the data; 10 across and 10 up, as an analyzer's screen

// colormaps arrive in the state as stops [[pos, [r, g, b]], ...] (channels 0..1), expanded to 256 packed ABGR entries
const LUTS = {};
function lutFor(name) {
    if (LUTS[name]) return LUTS[name];
    const stops = (state && state.colormaps && state.colormaps[name]) || [[0, [0, 0, 0]], [1, [1, 1, 1]]];
    const lut = new Uint32Array(256);
    for (let i = 0; i < 256; i++) {
        const t = i / 255;
        let k = 0;
        while (k < stops.length - 2 && t > stops[k + 1][0]) k++;
        const [p0, c0] = stops[k], [p1, c1] = stops[k + 1];
        const f = Math.min(Math.max((t - p0) / (p1 - p0 || 1), 0), 1);
        const ch = [0, 1, 2].map((c) => Math.round((c0[c] + (c1[c] - c0[c]) * f) * 255));
        lut[i] = (255 << 24) | (ch[2] << 16) | (ch[1] << 8) | ch[0];
    }
    return (LUTS[name] = lut);
}

let ws = null;
let state = null;
let layoutSig = "";
const runtime = {};      // plot id -> {frame, canvas, images: {axis index: {w, h, buf, canvas}}}
const sectionOpen = {}; // "plot id:section" -> open, sections start open and "Advanced" folds closed

function fmtHz(v) {
    for (const [scale, suffix] of SI) {
        if (Math.abs(v) >= scale) return `${(v / scale).toFixed(3).replace(/\.?0+$/, "")}${suffix}`;
    }
    return v.toFixed(0);
}
// a frequency with enough digits to place a marker by, 12.3456 MHz
function fmtHzFull(v) {
    for (const [scale, suffix] of SI) {
        if (Math.abs(v) >= scale) return `${(v / scale).toFixed(4).replace(/\.?0+$/, "")} ${suffix}Hz`;
    }
    return `${v.toFixed(1).replace(/\.0$/, "")} Hz`;
}
const fmtLog10 = (v) => { const [m, e] = (10 ** v).toExponential(0).split("e"); return `${m}e${+e}`; }; // y holds log10 of the value
// seconds, in the unit that shows `span` (default: v itself), as plots.frame.fmt_time
function fmtTime(v, span) {
    const a = Math.abs(span ?? v);
    const [scale, name] = a >= 1 ? [1, "s"] : a >= 1e-3 ? [1e-3, "ms"] : a >= 1e-6 ? [1e-6, "µs"] : [1e-9, "ns"];
    return `${+(v / scale).toPrecision(4)} ${name}`;
}
// the x formatter of an axis over [xmin, xmax]
const fmtXOf = (axis, xmin, xmax, full) => axis.xfmt === "freq" ? (full ? fmtHzFull : fmtHz)
    : axis.xfmt === "time" ? (v) => fmtTime(v, xmax - xmin) : fmtNum;
// trace point i's x: its own, or one point per bin across the axis' x range, or i without one (see plots.frame.Trace)
const traceX = (s, i, axis) => (s.x ? s.x[i] : axis.xmin != null && axis.xmax != null ? axis.xmin + (i * (axis.xmax - axis.xmin)) / s.y.length : i);
const fmtNum = (v) => (Math.abs(v) >= 1000 || (v !== 0 && Math.abs(v) < 0.01) ? v.toExponential(1) : +v.toFixed(2) + "");

// --- connection --- //
function send(msg) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}
const cmd = (c) => send({type: "cmd", cmd: c});
const set = (key, value) => send({type: "set", key, value});
const plotOp = (op, extra) => send({type: "plot", op, ...extra});

// The websocket opens only once the server answers a plain request: browsers hold back new websockets to a host whose
// earlier ones failed (Firefox: network.websocket.delay-failed-reconnects, growing up to a minute), so retrying the
// websocket itself while the server is down or starting would make the page wait long after the server is up
let retryMs = 250;
async function connect() {
    try {
        const res = await fetch("/api/status", {cache: "no-store"});
        if (!res.ok) throw new Error(`status ${res.status}`);
    } catch (e) {
        setTimeout(connect, retryMs);
        retryMs = Math.min(retryMs * 2, 4000);
        return;
    }
    retryMs = 250;
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.binaryType = "arraybuffer"; // frames: a json header and the arrays they reference
    ws.onopen = () => {
        setConnected(true);
        traceCache.clear(); // the server starts this connection with every array
        sendVisible();
    };
    ws.onclose = () => {
        setConnected(false);
        setTimeout(connect, retryMs);
    };
    let inbox = Promise.resolve(); // inflating is async: messages are handled one after the other, in order
    ws.onmessage = (ev) => { // a failure is thrown outside the queue (it shows as a page error), the queue goes on
        inbox = inbox.then(() => receive(ev.data)).catch((e) => setTimeout(() => { throw e; }));
    };
}

async function receive(data) {
    const msg = data instanceof ArrayBuffer ? decodeBinary(await inflate(data)) : JSON.parse(data);
    if (msg.type === "state") applyState(withStatic(msg.data));
    else if (msg.type === "frame") { applyFrame(msg.data); send({type: "ack"}); } // the server waits for these
    else if (msg.type === "error") showMessage(msg.data, true);
}

// a background tab gets no frames: no bandwidth for what nobody looks at, and playback pauses when no page is visible
const sendVisible = () => send({type: "visible", value: document.visibilityState !== "hidden"});
document.addEventListener("visibilitychange", sendVisible);

// binary messages, see controller/WEB/wire.py: [u32 header length][json header][padding to 8][arrays]. In the header
// an array is {"$": [offset, length, type, ...]}, offset from the start of the array area; f8 / u1 are viewed in place.
// A trace's y / z come as "q2" (int16 steps from mid, byte shuffled) or "d2" (the change since the previous frame), any
// of its arrays as {"$k": 1} when it did not change: both resolve against what is cached under the trace's key "k"
const traceCache = new Map(); // "key/field" -> {val, q, mid, step}
async function inflate(buf) { // [u32 0xffffffff][zlib stream]: deflated once on the server for every client
    if (new DataView(buf).getUint32(0, true) !== 0xffffffff) return buf;
    const stream = new Blob([new Uint8Array(buf, 4)]).stream().pipeThrough(new DecompressionStream("deflate"));
    return new Response(stream).arrayBuffer();
}
const ARRAY_TYPES = {f8: Float64Array, f4: Float32Array, u1: Uint8Array};
function unshuffle(buf, off, n) { // all low bytes, then all high bytes -> int16
    const b = new Uint8Array(buf, off, 2 * n), q = new Int16Array(n);
    for (let i = 0; i < n; i++) q[i] = (b[n + i] << 8) | b[i]; // the store wraps it to int16
    return q;
}
function resolveArray(key, v) {
    if (v.$k) { const c = traceCache.get(key); return c ? c.val : null; }
    let q = v.q, mid = v.mid, step = v.step;
    if (v.delta) {
        const c = traceCache.get(key);
        if (!c || !c.q || c.q.length !== q.length) return null; // can not happen: the server sends d2 only after the base
        const d = q;
        q = new Int16Array(d.length);
        for (let i = 0; i < d.length; i++) q[i] = c.q[i] + d[i]; // wraps as the server's subtraction did
        mid = c.mid; step = c.step;
    }
    const val = new Float32Array(q.length);
    for (let i = 0; i < q.length; i++) val[i] = q[i] === -32768 ? NaN : mid + q[i] * step;
    traceCache.set(key, {val, q, mid, step});
    return val;
}
function decodeBinary(buf) {
    const hlen = new DataView(buf).getUint32(0, true);
    const base = (4 + hlen + 7) & ~7;
    const msg = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, hlen)), (k, v) => {
        if (!v || typeof v !== "object" || !Array.isArray(v.$)) return v;
        const [off, n, type, mid, step] = v.$;
        if (type === "q2") return {q: unshuffle(buf, base + off, n), mid, step};
        if (type === "d2") return {q: unshuffle(buf, base + off, n), delta: true};
        return new ARRAY_TYPES[type](buf, base + off, n);
    });
    if (msg.type !== "frame") return msg;
    for (const frame of Object.values(msg.data.plots))
        for (const axis of frame.axes)
            for (const t of axis.traces)
                for (const f of ["x", "y", "z"]) {
                    const v = t[f], key = `${t.k}/${f}`;
                    if (v == null) continue;
                    if (v.$k || v.q) t[f] = resolveArray(key, v);
                    else traceCache.set(key, {val: v}); // x, float64
                }
    return msg;
}

// the parts of the state that never change come once, with the first state of a connection; later ones leave them out,
// and a plot's settings fields with them (they are its type's, in plot_fields)
const STATIC_STATE = ["plot_types", "plot_info", "categories", "colormaps", "plot_fields", "drag_tools"];
let staticState = {};
function withStatic(s) {
    if (s.plot_fields) staticState = Object.fromEntries(STATIC_STATE.map((k) => [k, s[k]]));
    const out = {...staticState, ...s};
    for (const p of Object.values(out.plots || {})) p.fields ||= (staticState.plot_fields || {})[p.name] || [];
    return out;
}

function setConnected(ok) {
    const el = $("connection-status");
    el.className = `status ${ok ? "connected" : "disconnected"}`;
    el.title = ok ? "connected" : "disconnected";
}

let errorUntil = 0;
function showMessage(text, isError = false) {
    if (isError) errorUntil = Date.now() + 5000;
    else if (Date.now() < errorUntil) return; // keep errors visible for a few seconds
    $("lbl-message").textContent = text;
}

// --- state -> DOM --- //
function setValue(el, value) {
    if (document.activeElement === el) return; // don't clobber what the user is typing
    if (el.type === "checkbox") el.checked = !!value;
    else el.value = value;
}

const newRuntime = (id) => ({id, frame: null, images: {}, tool: "channel", zoom: {}, zoomFull: {}});

function fillSelect(el, options, label = (o) => o) {
    if (el.options.length === options.length && options.every((o, i) => el.options[i].value === o)) return;
    el.replaceChildren(...options.map((o) => new Option(label(o), o)));
}

function applyStatus(s) {
    showMessage(s.message);
    $("btn-start").disabled = s.playing;
    $("btn-stop").disabled = !s.playing;
    if (s.radio_live) applyRadioLive(s.radio_live);
    applyKept(s);
    applyStream(s.stream);
    if (s.cur_samp !== undefined) {
        $("lbl-time").textContent = `${s.time_cur} / ${state ? state.time_tot : ""}`;
        if (!seeking) $("sld-samp").value = s.cur_samp;
    }
}

// --- export: a plot's latest frame as a file (traces / table / everything from the server, the picture from its canvas) --- //
const EXPORTS = [["csv", "Traces (CSV)"], ["table", "Table (CSV)"], ["json", "Frame (JSON)"], ["png", "Image (PNG)"]];
function exportMenu(id, p) {
    const sel = el("select", {id: `export-${id}`, className: "export-menu", title: "save this plot's latest frame"},
        new Option("Export…", ""), ...EXPORTS.map(([v, label]) => new Option(label, v)));
    sel.onchange = () => { const what = sel.value; sel.value = ""; if (what) exportPlot(id, p.name, what); };
    return sel;
}

function download(href, name) {
    const a = el("a", {href, download: name});
    document.body.appendChild(a);
    a.click();
    a.remove();
}

function exportPlot(id, name, what) {
    if (what !== "png") { download(`/api/export/${id}?what=${what}`, ""); return; } // the server names the file
    const rt = runtime[id];
    if (!rt || !rt.canvas) return;
    const stem = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
    download(rt.canvas.toDataURL("image/png"), `pyspecan-${stem}.png`);
}

// --- the plot picker: plot types grouped by category, what each does in a card beside the list --- //
let addMenuSig = null;
function buildAddMenu(s) {
    const sig = JSON.stringify([s.plot_types, s.categories]);
    if (sig === addMenuSig) return;
    addMenuSig = sig;
    const info = s.plot_info || {};
    const groups = (s.categories || ["Other"]).map((c) => [c, s.plot_types.filter((n) => (info[n] || {}).category === c)])
        .filter(([, names]) => names.length);
    const known = new Set(groups.flatMap(([, names]) => names));
    const rest = s.plot_types.filter((n) => !known.has(n)); // a category this view does not know
    if (rest.length) groups.push(["Other", rest]);
    $("add-menu-list").replaceChildren(...groups.map(([c, names]) => el("div", {className: "add-menu-group"},
        el("div", {className: "add-menu-cat", textContent: c}),
        ...names.map((n) => {
            const item = el("button", {className: "add-menu-item", textContent: n, role: "menuitem"}); // the card says what it does
            item.dataset.name = n;
            item.onmouseenter = item.onfocus = () => showAbout(n, info[n]);
            item.onclick = () => { addPending = true; plotOp("add", {name: n}); toggleAddMenu(false); };
            return item;
        }))));
    showAbout(null);
}

function toggleAddMenu(open) {
    const menu = $("add-menu");
    menu.hidden = open === undefined ? !menu.hidden : !open;
    if (!menu.hidden) { showAbout(null); const first = menu.querySelector(".add-menu-item"); if (first) first.focus({preventScroll: true}); }
}

// what a plot does: the category, Data (its input and what is done to it), Shows, Use, and its cost
function aboutCard(name, a) {
    if (!a) return [el("p", {className: "muted", textContent: "Point at a plot to see what it does"})];
    const part = (label, text) => (text ? [el("div", {className: "about-label", textContent: label}), el("p", {textContent: text})] : []);
    return [el("div", {className: "about-name", textContent: name}), el("div", {className: "muted about-cat", textContent: a.category}),
        ...part("Data", a.data), ...part("Shows", a.shows),
        ...(a.use && a.use.length ? [el("div", {className: "about-label", textContent: "Use"}),
            el("ul", {}, ...a.use.map((u) => el("li", {textContent: u})))] : []),
        ...part("Cost", a.cost)];
}
function showAbout(name, a) { $("add-menu-info").replaceChildren(...aboutCard(name, a)); }

// the same as plain text, for a native tooltip (the plot's name in its header, the menu items)
function aboutText(name, a) {
    if (!a) return name;
    const lines = [`${name} (${a.category})`];
    if (a.data) lines.push(`Data: ${a.data}`);
    if (a.shows) lines.push(`Shows: ${a.shows}`);
    if (a.use && a.use.length) lines.push("Use:", ...a.use.map((u) => `  • ${u}`));
    if (a.cost) lines.push(`Cost: ${a.cost}`);
    return lines.join("\n");
}

function applyState(s) {
    state = s;
    buildAddMenu(s);
    setValue($("in-fs"), s.fs);
    setValue($("in-cf"), s.cf);
    setValue($("in-nfft"), s.nfft_exp);
    setValue($("in-sweep"), s.sweep);
    setValue($("in-overlap"), s.overlap);
    setValue($("in-show"), s.show);
    setValue($("in-note"), s.record_note);
    $("lbl-block").textContent = s.block_size;

    const isFile = s.max_samp !== undefined;
    document.querySelectorAll(".file-only").forEach((el) => (el.hidden = !isFile));
    if (isFile) {
        fillSelect($("sel-fmt"), s.formats);
        setValue($("sel-fmt"), s.fmt);
        $("lbl-path").textContent = s.path || "no file selected";
        $("sld-samp").max = s.max_samp;
    }
    applyRadio(s.radio);
    applyWelcome(s);
    applyStatus(s);
    applyGlobals(s.globals);
    syncPlots(s);
}

// --- settings every plot shares (calibration), under the source settings --- //
let globalsSig = null;
function applyGlobals(g) {
    if (!g) return;
    const sig = JSON.stringify(g.fields);
    if (sig !== globalsSig) {
        globalsSig = sig;
        const groups = {};
        for (const f of g.fields) (groups[f.group] ||= []).push(f);
        $("globals").replaceChildren(...Object.entries(groups).map(([name, fields]) =>
            el("details", {className: "section", open: true}, el("summary", {textContent: name}),
                ...fields.map((f) => fieldInput(`g-${f.key}`, f, (v) => set(f.key, v))))));
    }
    for (const f of g.fields) setValue($(`g-${f.key}`), g.settings[f.key]);
}

// keyboard shortcuts of the page (not while typing in a field or with a dialog open): the list is in the dialog of "?"
function bindKeys() {
    const cycle = (by) => {
        const ids = visibleIds(state);
        if (!ids.length) return;
        const next = ids[(Math.max(ids.indexOf(selected), 0) + by + ids.length) % ids.length];
        if (MOBILE.matches) focusPlot(next); else select(next);
    };
    const zoomKey = (factor) => {
        const rt = selected && runtime[selected], g = rt && rt.geom && rt.geom[0];
        if (g && !g.is3d) zoomAround(selected, 0, (g.xmin + g.xmax) / 2, factor);
    };
    const file = () => state && state.max_samp !== undefined;
    const keys = {
        " ": () => cmd(state.playing ? "stop" : "start"),
        n: () => file() && cmd("next"), p: () => file() && cmd("prev"), r: () => cmd("reset"),
        "[": () => cycle(-1), "]": () => cycle(1),
        "+": () => zoomKey(0.5), "=": () => zoomKey(0.5), "-": () => zoomKey(2),
        "0": () => { if (selected && runtime[selected]) { runtime[selected].zoom = {}; drawPlot(selected); } },
        m: () => selected && plotOp("marker_add", {id: selected, kind: "peak", params: {}}),
        g: () => state.radio && state.radio.control !== "watching" && set("radio:gain", "auto"),
        s: () => setPanel("controls", !panelOpen("controls")), i: () => setPanel("inspector", !panelOpen("inspector")),
        "?": () => $("dlg-keys").showModal(),
    };
    document.addEventListener("keydown", (ev) => {
        if (ev.ctrlKey || ev.metaKey || ev.altKey || !state || document.querySelector("dialog[open]")) return;
        if (ev.target.closest && ev.target.closest("input, select, textarea, button, [contenteditable]") && ev.key === " ") return; // Space on a button presses it
        if (ev.target.closest && ev.target.closest("input, select, textarea, [contenteditable]")) return;
        const act = keys[ev.key];
        if (!act) return;
        ev.preventDefault();
        act();
    });
}

// nothing to look at yet (no file chosen, no radio open): say how to get one, with the choices there are
function applyWelcome(s) {
    const card = $("welcome");
    card.hidden = s.ready !== false;
    if (card.hidden) return;
    const actions = $("welcome-actions");
    actions.replaceChildren();
    const button = (text, onclick) => actions.append(el("button", {textContent: text, onclick}));
    if (s.sink === "SinkFile") {
        $("welcome-title").textContent = "No file open";
        $("welcome-text").textContent = "Open a capture to look at it: a SigMF recording, or raw IQ (pick its format and sample rate in Source).";
        button("Open file…", () => $("btn-open").click());
    } else if (s.sink === "SinkLive") {
        $("welcome-title").textContent = "No radio yet";
        $("welcome-text").textContent = radioList.length ? "Pick the radio to use:" : "No radio is attached to the pyspecan server and no pysdrlib server was named. Plug one in, or start pyspecan with -d <radio> or --servers <host>.";
        for (const r of radioList) button(r.label, () => set("device", r.target));
        button("Look again", async () => { await loadRadios(); applyWelcome(state); });
    } else {
        $("welcome-title").textContent = "Waiting for a sender";
        $("welcome-text").textContent = "The stream shows up here when its sender connects.";
    }
}

// --- the radio of a live sink --- //
let radioList = [];
function applyRadio(r) {
    document.querySelectorAll(".radio-only").forEach((el) => (el.hidden = !r));
    if (!r) return;
    applyRadioLive(r);
    const what = {none: "Choose one above", local: "Radio on the pyspecan server", controlling: "Controlling", watching: "Watching, it is controlled elsewhere"}[r.control];
    $("lbl-radio").textContent = `${what}: ${r.device}` + (r.lag > 0.1 ? ` (${Math.round(r.lag * 1000)} ms behind)` : "");
    $("btn-claim").textContent = r.control === "controlling" ? "Release" : "Claim";
    $("btn-claim").disabled = r.control === "local" || r.control === "none";
    for (const id of ["in-fs", "in-cf", "btn-autogain"]) $(id).disabled = r.control === "watching"; // it can be looked at, not told what to do
    if (r.inverted) $("lbl-radio").textContent += " - spectrum mirrored, corrected";
    if (r.hardware_text) $("lbl-radio").textContent += ` (${r.hardware_text})`;
    const ants = r.antennas || [];
    $("grp-antenna").hidden = !ants.length;
    const asel = $("sel-antenna");
    fillSelect(asel, ants.map((a) => a.port), (port) => ants.find((a) => a.port === port).label);
    const cur = ants.find((a) => a.selected);
    asel.value = cur ? cur.port : "";
    asel.disabled = r.control === "watching";
    applyRadioOptions(r.options || [], r.control === "watching");
    const sel = $("sel-radio");
    if (!radioList.length) sel.replaceChildren(new Option(r.device, ""));
}
// the radio's own controls (gain and its stages, the filter, reference error, clock, DC correction...): the rows are what the
// radio says it has, built again only when that changes, else their values follow the radio (not the one being typed in)
let radioOptsSig = "";
function applyRadioOptions(opts, watching) {
    const box = $("radio-options");
    const sig = JSON.stringify(opts.map((o) => [o.key, o.kind, o.choices, o.label]));
    if (sig !== radioOptsSig) {
        radioOptsSig = sig;
        box.replaceChildren(...opts.map(radioRow));
    }
    for (const o of opts) {
        const input = box.querySelector(`[data-opt="${CSS.escape(o.key)}"]`);
        if (!input) continue;
        input.disabled = watching && o.key !== "dc"; // DC correction is done here, on what arrives: a viewer can have it too
        const slider = box.querySelector(`[data-opt-slider="${CSS.escape(o.key)}"]`);
        if (slider) { slider.disabled = input.disabled; if (slider !== document.activeElement && o.value != null) slider.value = o.value; }
        if (input === document.activeElement) continue;
        if (o.kind === "bool") input.checked = !!o.value;
        else input.value = o.value == null ? "" : (o.kind === "number" && typeof o.value === "number" ? +o.value.toFixed(4) : o.value);
        const range = o.min != null && o.max != null ? `${o.min} to ${o.max}${o.unit ? " " + o.unit : ""}` : "";
        input.title = [o.doc, range].filter(Boolean).join(": ");
    }
}
function radioRow(o) {
    const send = (value) => set("radio:" + o.key, value);
    let input;
    let slider = null;
    if (o.kind === "bool") input = el("input", {type: "checkbox", onchange: (e) => send(e.target.checked)});
    else if (o.kind === "choice") input = el("select", {onchange: (e) => send(e.target.value)}, ...o.choices.map((c) => new Option(c, c)));
    else {
        input = el("input", {spellcheck: false, onchange: (e) => { if (slider) slider.value = e.target.value; send(e.target.value); }});
        if (o.key.startsWith("gain:") && o.min != null && o.max != null) { // a gain stage: a slider, its number beside it
            slider = el("input", {type: "range", min: o.min, max: o.max, step: o.step || 1, className: "opt-slider",
                                  oninput: (e) => { input.value = e.target.value; }, onchange: (e) => send(e.target.value)});
            slider.dataset.optSlider = o.key;
        }
    }
    input.dataset.opt = o.key;
    if (o.key === "bandwidth") quantity(input, "hz");
    const label = el("label", {textContent: o.label + (o.unit && o.kind === "number" ? ` (${o.unit})` : ""), title: o.doc || ""});
    const row = el("div", {className: "control-group"}, label, ...(slider ? [slider] : []), input);
    if (!o.doc) return row;
    // what it does, readable without a hover (a phone): a ? that opens the sentence under the row
    const doc = el("div", {className: "opt-doc muted", textContent: o.doc, hidden: true});
    const help = el("button", {className: "opt-help", textContent: "?", title: "what this does", onclick: () => { doc.hidden = !doc.hidden; }});
    row.append(help);
    return el("div", {className: "opt-row"}, row, doc);
}

// a network stream (TCP IQ): who sends, and the rate samples arrive at against the one declared
const fmtRate = (r) => r >= 1e6 ? `${(r / 1e6).toFixed(3)} MS/s` : r >= 1e3 ? `${(r / 1e3).toFixed(3)} kS/s` : `${r.toFixed(1)} S/s`;
function applyStream(st) {
    document.querySelectorAll(".stream-only").forEach((el) => (el.hidden = !st));
    if (!st) return;
    const where = st.listen ? `listening on ${st.address}` : `server ${st.address}`;
    const parts = [st.peer ? `From ${st.peer} (${where})` : st.listen ? `Waiting for a sender on ${st.address}` : `Waiting for ${st.address}`];
    if (st.measured) parts.push(`arriving at ${fmtRate(st.measured)}` + (st.mismatch ? `, not the ${fmtRate(st.declared)} declared` : ""));
    $("lbl-stream").textContent = parts.join(", ");
    $("lbl-stream").classList.toggle("danger", !!st.mismatch);
    $("btn-measured").disabled = !st.measured;
}

// what changes block to block: samples lost, the recording
let keepSeconds = null;
function applyKept(s) { // the samples kept for "Save last" (--keep)
    if (s.keep !== undefined) keepSeconds = s.keep;
    const b = $("btn-savebuffer");
    b.hidden = !keepSeconds;
    if (keepSeconds) b.textContent = `Save last ${s.kept != null ? s.kept.toFixed(1) : 0} s`;
}
function applyRadioLive(r) {
    const parts = [];
    if (r.idle) parts.push("Radio released: nobody was watching, it is taken again when a page is");
    $("btn-overload").hidden = !r.overload; // also with the Source panel closed
    $("btn-overload").title = r.overload ? `${r.overload}. Click: auto gain (the least with about the best SNR, below clipping)` : "";
    const over = $("lbl-overload");
    over.hidden = !r.overload;
    over.textContent = r.overload ? `⚠ ${r.overload}` : "";
    if (r.peak_dbfs != null) {
        const level = $("meter-level");
        level.value = Math.max(-80, r.peak_dbfs);
        level.title = `peak ${r.peak_dbfs.toFixed(1)} dBFS` + (r.gain_db != null ? `, gain ${r.gain_db.toFixed(0)} dB` : "") + (r.clip ? `, ${(r.clip * 100).toPrecision(2)}% at full scale` : "");
        level.classList.toggle("hot", !!r.overload);
        $("lbl-meter").textContent = `${r.peak_dbfs.toFixed(0)} dBFS`;
    }
    if (r.servers !== undefined && r.servers !== lastServers) { // a pysdrlib server came or went (--browse): the radio list is asked for, once
        const first = lastServers === null;
        lastServers = r.servers;
        if (!first) loadRadios();
    }
    if (r.unlocked) parts.push(`⚠ not locked: ${r.unlocked}`);
    if (r.rate_warning) parts.push(`⚠ ${r.rate_warning}`);
    if (r.dropped) parts.push(`${r.dropped.toLocaleString()} samples lost by the radio`);
    if (r.recording) parts.push(`Recording ${r.recording.seconds.toFixed(1)} s to ${r.recording.path}`);
    else if (r.record_error) parts.push(r.record_error);
    $("lbl-radio-live").textContent = parts.join(" · ");
    $("btn-record").textContent = r.recording ? "Stop recording" : "Record";
    $("btn-record").classList.toggle("recording", !!r.recording);
}
let lastServers = null; // the sink's count of changes to the servers on the network
async function loadRadios() {
    try {
        const res = await fetch("/api/radios");
        if (!res.ok) return;
        radioList = (await res.json()).filter((o) => o.target);
        const sel = $("sel-radio");
        sel.replaceChildren(new Option(state && state.radio ? state.radio.device : "", ""), ...radioList.map((o) => new Option(o.label, o.target)));
        if (state) applyWelcome(state);
    } catch (e) { /* the list is a convenience, typing nothing works too */ }
}

// --- plots: the shown tab's split tree, each plot in a box with a compact header --- //
const MIN_PANE = 140; // [px] a pane is not dragged smaller than this
let selected = null;  // the plot the inspector shows
let maxId = null;     // a plot filling its tab (client only)
const MOBILE = matchMedia("(max-width: 760px)"); // a phone, or a narrow window: one plot at a time, the panels as sheets from the bottom
let autoMax = false;  // maxId was set by the mobile layout, not by the ⤢ button
let resizing = false; // a gutter is being dragged: sizes from the server wait
let addPending = false; // a plot was picked from "+ Add plot": the next new one is selected
let knownPlots = new Set();

const isLeaf = (node) => typeof node === "string";
const leaves = (node) => (node == null ? [] : isLeaf(node) ? [node] : node.children.flatMap(leaves));
const shape = (node) => (node == null || isLeaf(node) ? node : [node.split, node.children.map(shape)]); // without sizes
const visibleIds = (s) => leaves(s.tabs[s.active].root);

function syncPlots(s) {
    for (const id of Object.keys(runtime)) if (!(id in s.plots)) { dropRuntime(id); }
    const fresh = Object.keys(s.plots).filter((id) => !knownPlots.has(id));
    knownPlots = new Set(Object.keys(s.plots));
    if (addPending && fresh.length) { addPending = false; selected = fresh[fresh.length - 1]; }
    if (selected && !visibleIds(s).includes(selected)) selected = null;
    if (maxId && !visibleIds(s).includes(maxId)) maxId = null;
    focusForMobile(s);
    const sig = JSON.stringify([shape(s.tabs[s.active].root), s.active, maxId,
        Object.entries(s.plots).map(([id, p]) => [id, p.name, p.link])]);
    if (sig !== layoutSig) {
        layoutSig = sig;
        buildPlots(s);
    } else if (!resizing) applySizes(s);
    buildTabs(s);
    buildPlotBar(s);
    for (const [id, p] of Object.entries(s.plots)) { updatePlotControls(id, p); markersChanged(id, p); }
    buildInspector(s);
}

// --- a small screen: one plot fills the tab, chips under the tabs switch between them --- //
function focusForMobile(s) {
    const ids = visibleIds(s);
    if (!selected) { // a link to a plot: #plot=p2
        const m = /plot=(\w+)/.exec(location.hash);
        if (m && ids.includes(m[1])) selected = m[1];
    }
    if (!MOBILE.matches) {
        if (autoMax) { maxId = null; autoMax = false; }
        return;
    }
    if (!selected && ids.length) selected = ids[0];
    if (selected && maxId !== selected) { maxId = selected; autoMax = true; }
}

function focusPlot(id) {
    selected = id;
    history.replaceState(null, "", `#plot=${id}`);
    layoutSig = "";
    syncPlots(state);
}

let barSig = null;
function buildPlotBar(s) {
    const bar = $("plotbar");
    const ids = MOBILE.matches ? visibleIds(s) : [];
    const sig = JSON.stringify([ids.map((id) => [id, s.plots[id].name]), selected]);
    if (sig === barSig) return;
    barSig = sig;
    bar.hidden = ids.length < 2;
    bar.replaceChildren(...ids.map((id) => el("button", {className: `chip${id === selected ? " active" : ""}`, role: "tab",
        textContent: s.plots[id].name, title: id, onclick: () => focusPlot(id)})));
    const on = bar.querySelector(".chip.active");
    if (on) on.scrollIntoView({inline: "center", block: "nearest"});
}

function dropRuntime(id) {
    const rt = runtime[id];
    if (rt && rt.observer) rt.observer.disconnect();
    delete runtime[id];
    if (selected === id) selected = null;
}

function el(tag, props = {}, ...children) {
    const e = Object.assign(document.createElement(tag), props);
    e.append(...children);
    return e;
}

function buildPlots(s) {
    const tab = s.tabs[s.active];
    const tail = el("div", {className: "drop-tail", textContent: "drop here: under everything in this tab"});
    tail.ondragenter = (ev) => { if (dragId) ev.preventDefault(); }; // only a cancelled dragenter makes it the drop target
    tail.ondragover = (ev) => { if (!dragId) return; ev.preventDefault(); clearDrop(); tail.classList.add("drop-end"); };
    tail.ondragleave = () => tail.classList.remove("drop-end");
    tail.ondrop = (ev) => { ev.preventDefault(); const id = dragId; clearDrop(); plotOp("move", {id, where: "end", tab: state.active}); };
    const body = maxId ? plotBox(maxId, s.plots[maxId])
        : tab.root == null ? el("div", {className: "empty-tab muted", textContent: "This tab is empty: “+ Add plot” puts a plot here, or drag one onto the tab"})
        : buildNode(tab.root, [], s);
    body.classList.add("tree-root");
    $("panels").replaceChildren(body, tail);
}

// a split: its children side by side ("h") or stacked ("v"), each its share of the length, gutters between them
function buildNode(node, path, s) {
    if (isLeaf(node)) return plotBox(node, s.plots[node]);
    const box = el("div", {className: `split ${node.split}`});
    box.dataset.path = JSON.stringify(path);
    node.children.forEach((c, i) => {
        if (i) box.append(gutter(box, node, path, i));
        const child = buildNode(c, [...path, i], s);
        child.classList.add("split-child");
        child.style.flex = `${node.sizes[i]} 1 0px`;
        box.append(child);
    });
    return box;
}

const splitKids = (box) => [...box.children].filter((c) => !c.classList.contains("gutter"));

// sizes changed, the structure did not: only the shares move
function applySizes(s) {
    const walk = (node, path) => {
        if (node == null || isLeaf(node)) return;
        const box = $("panels").querySelector(`.split[data-path="${JSON.stringify(path)}"]`);
        if (box) splitKids(box).forEach((k, i) => { k.style.flexGrow = node.sizes[i]; });
        node.children.forEach((c, i) => walk(c, [...path, i]));
    };
    if (!maxId) walk(s.tabs[s.active].root, []);
}

function gutter(box, node, path, i) {
    const g = el("div", {className: `gutter ${node.split}`, title: "drag to resize, double-click to share equally"});
    g.onpointerdown = (ev) => {
        if (ev.button !== 0) return;
        ev.preventDefault();
        g.setPointerCapture(ev.pointerId);
        g.classList.add("active");
        resizing = true;
        const horiz = node.split === "h", pos = (e) => (horiz ? e.clientX : e.clientY);
        const kids = splitKids(box), a = kids[i - 1], b = kids[i];
        const len = (k) => { const r = k.getBoundingClientRect(); return horiz ? r.width : r.height; };
        const sizes = kids.map((k) => +k.style.flexGrow || 1);
        const lenA = len(a), total = lenA + len(b), share = sizes[i - 1] + sizes[i], start = pos(ev);
        const lo = Math.min(MIN_PANE, total / 2), hi = total - lo;
        g.onpointermove = (e) => {
            const na = Math.min(Math.max(lenA + pos(e) - start, lo), hi);
            sizes[i - 1] = (share * na) / total;
            sizes[i] = share - sizes[i - 1];
            a.style.flexGrow = sizes[i - 1];
            b.style.flexGrow = sizes[i];
        };
        g.onpointerup = g.onpointercancel = () => {
            g.onpointermove = g.onpointerup = g.onpointercancel = null;
            g.classList.remove("active");
            resizing = false;
            plotOp("resize", {tab: state.active, path, sizes});
        };
    };
    g.ondblclick = () => plotOp("resize", {tab: state.active, path, sizes: node.children.map(() => 1)});
    return g;
}

// --- view tabs: only the shown tab's plots run --- //
let tabsSig = null, tabConfirm = null, tabEditing = null, dragTab = null;
function buildTabs(s) {
    const sig = JSON.stringify([s.tabs.map((t) => [t.name, leaves(t.root).length]), s.active, tabConfirm, tabEditing]);
    if (sig === tabsSig) return;
    tabsSig = sig;
    const items = s.tabs.map((t, i) => {
        const n = leaves(t.root).length;
        const tab = el("div", {className: `tab${i === s.active ? " active" : ""}`, role: "tab",
            title: `${t.name}: ${n} plot${n === 1 ? "" : "s"}. Double-click to rename, drag to reorder, drop a plot here to move it`});
        tab.dataset.tab = i;
        if (tabEditing === i) {
            const input = el("input", {className: "tab-rename", value: t.name, maxLength: 40, size: Math.max(t.name.length, 6)});
            const done = (commit) => {
                if (tabEditing !== i) return;
                tabEditing = null;
                if (commit && input.value.trim() && input.value.trim() !== t.name) plotOp("tab_rename", {tab: i, name: input.value.trim()});
                buildTabs(state);
            };
            input.onkeydown = (ev) => { if (ev.key === "Enter") done(true); else if (ev.key === "Escape") done(false); };
            input.onblur = () => done(true);
            tab.append(input);
            setTimeout(() => { input.focus(); input.select(); });
            return tab;
        }
        tab.append(el("span", {className: "tab-name", textContent: t.name}),
            el("span", {className: "tab-count muted", textContent: n, title: `${n} plot${n === 1 ? "" : "s"}`}));
        if (s.tabs.length > 1) {
            if (tabConfirm === i) {
                tab.append(el("button", {className: "tab-confirm danger", textContent: `Remove ${n} plot${n === 1 ? "" : "s"}?`,
                    onclick: (ev) => { ev.stopPropagation(); tabConfirm = null; plotOp("tab_del", {tab: i}); }}));
            } else {
                tab.append(el("button", {className: "tab-close", textContent: "✕", title: "remove the tab and its plots",
                    onclick: (ev) => {
                        ev.stopPropagation();
                        if (!n) { plotOp("tab_del", {tab: i}); return; }
                        tabConfirm = i; buildTabs(state);
                        setTimeout(() => { if (tabConfirm === i) { tabConfirm = null; buildTabs(state); } }, 4000);
                    }}));
            }
        }
        tab.onclick = () => { if (i !== state.active) plotOp("tab_show", {tab: i}); };
        tab.ondblclick = () => { tabEditing = i; buildTabs(state); };
        tab.draggable = true;
        tab.ondragstart = (ev) => { dragTab = i; ev.dataTransfer.setData("text/plain", `tab ${i}`); ev.dataTransfer.effectAllowed = "move"; };
        tab.ondragend = () => { dragTab = null; clearDrop(); };
        tab.ondragenter = (ev) => { if (dragId || (dragTab !== null && dragTab !== i)) ev.preventDefault(); };
        tab.ondragover = (ev) => {
            if (!dragId && (dragTab === null || dragTab === i)) return;
            ev.preventDefault();
            if (!tab.classList.contains("drop-end")) { clearDrop(); tab.classList.add("drop-end"); }
        };
        tab.ondragleave = (ev) => { if (!tab.contains(ev.relatedTarget)) tab.classList.remove("drop-end"); };
        tab.ondrop = (ev) => {
            ev.preventDefault();
            clearDrop();
            if (dragId) plotOp("move", {id: dragId, where: "tab", tab: i});
            else if (dragTab !== null && dragTab !== i) plotOp("tab_move", {tab: dragTab, to: i});
        };
        return tab;
    });
    const add = el("button", {id: "btn-tab-add", className: "tab-add", textContent: "+", title: "a new, empty view tab",
        onclick: () => plotOp("tab_add", {})});
    $("tabbar").replaceChildren(...items, add);
}

// --- drag & drop: a plot is dropped on the half of another plot it should go to, or on a tab --- //
let dragId = null;
function zoneAt(box, ev) {
    const r = box.getBoundingClientRect();
    const fx = (ev.clientX - r.left) / r.width, fy = (ev.clientY - r.top) / r.height;
    const d = {left: fx, right: 1 - fx, above: fy, below: 1 - fy};
    return Object.keys(d).reduce((a, b) => (d[a] <= d[b] ? a : b)); // the nearest edge
}
function clearDrop() {
    document.querySelectorAll("[class*='drop-']").forEach((e) =>
        e.classList.remove("drop-left", "drop-right", "drop-above", "drop-below", "drop-end"));
}
function bindDrag(id, container, header) {
    header.draggable = true;
    header.ondragstart = (ev) => {
        dragId = id;
        ev.dataTransfer.setData("text/plain", id);
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setDragImage(container, 20, 10);
        setTimeout(() => { container.classList.add("dragging"); document.body.classList.add("dragging-any"); });
    };
    header.ondragend = () => {
        dragId = null;
        container.classList.remove("dragging");
        document.body.classList.remove("dragging-any");
        clearDrop();
    };
    container.ondragenter = (ev) => { if (dragId && dragId !== id) ev.preventDefault(); };
    container.ondragover = (ev) => {
        if (!dragId || dragId === id) return;
        ev.preventDefault();
        ev.dataTransfer.dropEffect = "move";
        const zone = zoneAt(container, ev);
        if (!container.classList.contains(`drop-${zone}`)) { clearDrop(); container.classList.add(`drop-${zone}`); }
    };
    container.ondragleave = (ev) => { if (!container.contains(ev.relatedTarget)) clearDrop(); };
    container.ondrop = (ev) => {
        if (!dragId || dragId === id) return;
        ev.preventDefault();
        const moving = dragId, where = zoneAt(container, ev);
        clearDrop();
        plotOp("move", {id: moving, target: id, where});
    };
}

// a plot's box, built once and moved around the tree (its canvas and images stay); rebuilt when its type or link changes
function plotBox(id, p) {
    const rt = runtime[id] || (runtime[id] = newRuntime(id));
    const sig = JSON.stringify([p.name, p.link]);
    if (rt.container && rt.boxSig === sig) {
        rt.container.classList.toggle("selected", selected === id);
        rt.container.style.flex = "";
        rt.container.classList.remove("split-child", "tree-root");
        return rt.container;
    }
    if (rt.observer) rt.observer.disconnect();
    rt.boxSig = sig;
    const pause = el("button", {id: `pause-${id}`, className: "icon",
        onclick: () => plotOp("set", {id, key: "enabled", value: !state.plots[id].settings.enabled})});
    const max = el("button", {className: "icon", textContent: "⤢", title: "fill the tab with this plot (again: back)",
        onclick: () => { maxId = maxId === id ? null : id; layoutSig = ""; syncPlots(state); }});
    const more = el("button", {id: `menu-${id}`, className: "icon", textContent: "⋯", title: "settings, export, move, remove",
        onclick: (ev) => { ev.stopPropagation(); openMenu(more, plotMenu(id)); }});
    const ptime = el("span", {id: `ptime-${id}`, className: "muted ptime", title: "the plot's title for this frame, and the time it took to compute"});
    rt.canvas = el("canvas");
    rt.zoomBtn = el("button", {className: "icon", textContent: "1:1", hidden: true, title: "show the whole axis again (also: double-click the plot)",
        onclick: () => { rt.zoom = {}; drawPlot(id); }});
    bindCanvas(id, rt.canvas);
    const header = el("div", {className: "plot-header", title: "drag to move: drop on a side of another plot, or on a tab"},
        el("span", {className: "grip", textContent: "⠿"}),
        el("b", {textContent: p.name, className: "plot-name", title: aboutText(p.name, ((state && state.plot_info) || {})[p.name])}),
        el("span", {className: "muted plot-id", textContent: id}),
        ...linkChip(p), ptime,
        el("span", {className: "right"}, rt.zoomBtn, pause, max, more));
    rt.readout = el("div", {className: "readout", hidden: true});
    rt.table = el("div", {className: "mtable", hidden: true});
    rt.readoutKey = rt.tableKey = null;
    const container = el("div", {className: `plot${selected === id ? " selected" : ""}`, id: `plot-${id}`}, header,
        el("div", {className: "canvas-box"}, rt.canvas), rt.readout, el("div", {className: "mk-panel"}, rt.table));
    container.addEventListener("pointerdown", () => select(id), true);
    bindDrag(id, container, header);
    rt.observer = new ResizeObserver(() => drawPlot(id));
    rt.observer.observe(rt.canvas.parentElement);
    rt.container = container;
    if (rt.frame) { applyReadout(rt, rt.frame.readout || []); applyTable(rt, rt.frame.table); }
    return container;
}

function select(id, open = false) {
    if (open) setPanel("inspector", true);
    if (selected === id) return;
    selected = id;
    history.replaceState(null, "", `#plot=${id}`); // the address is a link to this plot
    document.querySelectorAll(".plot.selected").forEach((e) => e.classList.remove("selected"));
    const box = $(`plot-${id}`);
    if (box) box.classList.add("selected");
    if (state) buildInspector(state);
}

// --- the ⋯ menu of a plot, and the one popup menu of the page --- //
function plotMenu(id) {
    const p = state.plots[id];
    const others = state.tabs.map((t, i) => [t, i]).filter(([, i]) => i !== state.active);
    return [
        [null, [["Settings…", () => select(id, true)]]],
        ...(p.actions && p.actions.length ? [["Actions", p.actions.map((a) => [a, () => plotOp("act", {id, action: a})])]] : []),
        ["Export", EXPORTS.map(([v, label]) => [label, () => exportPlot(id, p.name, v)])],
        ["Move to tab", [...others.map(([t, i]) => [t.name, () => plotOp("move", {id, where: "tab", tab: i})]),
            ["New tab", () => plotOp("tab_add", {move: id})]]],
        [null, [["Remove", () => plotOp("del", {id}), "danger"]]],
    ];
}

function openMenu(anchor, groups) {
    const menu = $("popup-menu");
    menu.replaceChildren(...groups.flatMap(([title, items]) => [
        ...(title ? [el("div", {className: "menu-title", textContent: title})] : [el("div", {className: "menu-sep"})]),
        ...items.map(([label, fn, cls]) => el("button", {className: `menu-item ${cls || ""}`, textContent: label, role: "menuitem",
            onclick: () => { closeMenu(); fn(); }}))]).slice(1)); // no separator on top
    menu.hidden = false;
    const r = anchor.getBoundingClientRect(), m = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(4, Math.min(r.right - m.width, innerWidth - m.width - 4))}px`;
    menu.style.top = `${r.bottom + m.height + 4 > innerHeight ? Math.max(4, r.top - m.height - 2) : r.bottom + 2}px`;
    const first = menu.querySelector(".menu-item");
    if (first) first.focus({preventScroll: true});
}
function closeMenu() { $("popup-menu").hidden = true; }

// --- side panels: the source on the left, the inspector on the right, each folds away --- //
function store(key, value) {
    try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch (e) { /* no storage: not remembered */ }
    return null;
}
function setPanel(name, open) {
    const box = $(name === "inspector" ? "inspector" : "controls");
    if (open && MOBILE.matches) { // one sheet at a time
        const other = name === "inspector" ? "controls" : "inspector";
        $(other).classList.add("collapsed");
        $(`btn-${other}`).setAttribute("aria-expanded", false);
    }
    box.classList.toggle("collapsed", !open);
    if (!MOBILE.matches) store(`pyspecan.${name}`, open ? "1" : "0"); // a phone starts with both away, whatever the desktop kept
    $(`btn-${name}`).setAttribute("aria-expanded", open);
    document.querySelector(".pyspecan").classList.toggle("sheet-open", MOBILE.matches && (panelOpen("controls") || panelOpen("inspector")));
}
const panelOpen = (name) => !$(name === "inspector" ? "inspector" : "controls").classList.contains("collapsed");

// --- the inspector: everything about the selected plot --- //
let inspectorSig = null;
function buildInspector(s) {
    const p = selected && s.plots[selected];
    const sig = JSON.stringify(p ? [selected, p.name, p.link, p.linkable, p.actions, Object.keys(p.marker_kinds || {}), s.plot_types,
        p.link ? s.links[p.link] : null] : null);
    if (sig === inspectorSig) { if (p) updateMarkers(selected, p); return; }
    inspectorSig = sig;
    const body = $("inspector-body");
    if (!p) {
        body.replaceChildren(el("p", {className: "muted hint", textContent: "Select a plot to see its settings: click it, or “Settings…” in its ⋯ menu."}));
        return;
    }
    const id = selected;
    const type = el("select", {id: `type-${id}`, title: "change the plot's type, keeping its place, link and markers"},
        ...s.plot_types.map((n) => new Option(n, n)));
    type.value = p.name;
    type.onchange = () => plotOp("type", {id, name: type.value});
    const parts = [
        el("div", {className: "insp-head"}, el("b", {textContent: p.name}), el("span", {className: "muted", textContent: ` ${id}`})),
        el("div", {className: "control-group"}, el("label", {htmlFor: type.id, textContent: "Type"}), type),
        ...buildSections(id, p),
    ];
    if (p.marker_kinds) {
        const editor = el("div", {className: "marker-editor", id: `markers-${id}`});
        parts.push(section(`${id}:Markers`, "Markers", true, [
            el("div", {className: "control-group"}, el("label", {htmlFor: `addmk-${id}`, textContent: "Add"}), markerMenu(id, p)),
            el("div", {className: "control-group"}, el("label", {htmlFor: `tool-${id}`, textContent: "Drag draws"}), toolMenu(id)),
            editor]));
        runtime[id].markerSig = null;
        runtime[id].editor = editor;
    }
    if (p.linkable.length || p.link) {
        const members = p.link ? (s.links[p.link] || []).filter((m) => m !== id) : [];
        parts.push(section(`${id}:Link`, "Link", true, [
            el("div", {className: "control-group"}, el("label", {textContent: "Link"}), ...linkMenu(id, p)),
            ...(members.length ? [el("div", {className: "muted small", textContent: `shares level, processing and markers with ${members.join(", ")}`})] : [])]));
    }
    parts.push(section(`${id}:Export`, "Actions & export", true, [
        ...(p.actions || []).map((a) => el("button", {textContent: a, title: a, className: "plot-action", onclick: () => plotOp("act", {id, action: a})})),
        exportMenu(id, p)]));
    body.replaceChildren(...parts);
    updatePlotControls(id, p);
    if (p.marker_kinds) updateMarkers(id, p);
}

// what dragging on empty space draws, a click draws a point. Existing markers are always draggable. The list is the
// server's (state.drag_tools, plots/drag.py)
function toolMenu(id) {
    const sel = el("select", {id: `tool-${id}`, title: "what dragging over the plot draws (existing markers can always be moved and resized)"},
        ...state.drag_tools.map((t) => new Option(t === "off" ? "nothing" : t, t)));
    sel.value = runtime[id].tool;
    sel.onchange = () => { runtime[id].tool = sel.value; };
    return sel;
}

// "+ Marker" menu: one entry per marker kind the plot offers
function markerMenu(id, p) {
    const sel = el("select", {id: `addmk-${id}`, title: "add a marker or measurement"},
        new Option("+ Marker", ""), ...Object.keys(p.marker_kinds).map((k) => new Option(k, k)));
    sel.onchange = () => { if (sel.value) plotOp("marker_add", {id, kind: sel.value}); sel.value = ""; };
    return sel;
}

const ACTION_LABELS = {prev: "▲ prev", next: "▼ next", left: "◀ left", right: "▶ right", "to center": "→ center", "to ref": "→ ref"}; // a marker's actions, see MarkerKind.ACTIONS

// a plot's markers changed: a drag released on it is answered
function markersChanged(id, p) {
    const rt = runtime[id];
    if (!rt || !p.markers) return;
    const sig = JSON.stringify(p.markers);
    if (rt.markersSeen === sig) return;
    rt.markersSeen = sig;
    if (rt.table && rt.frame) applyTable(rt, rt.frame.table); // the ✕ of a marker's rows
    if (rt.drag && rt.drag.committed) { rt.drag = null; drawPlot(id); }
}

// one row of editable settings per marker (in the inspector), rebuilt only when the markers change
function updateMarkers(id, p) {
    const rt = runtime[id];
    if (!rt || !rt.editor || !p.markers) return;
    const sig = JSON.stringify(p.markers);
    if (rt.markerSig === sig) return;
    rt.markerSig = sig;
    rt.editor.hidden = !p.markers.length;
    rt.editor.replaceChildren(...p.markers.map((m) => {
        const fields = m.fields.map((f) => {
            const input = f.kind === "select"
                ? el("select", {}, ...f.options.map((o) => new Option(o, o)))
                : el("input", {type: f.kind === "check" ? "checkbox" : f.kind === "number" ? "number" : "text",
                               placeholder: f.hint || "", min: f.min ?? "", max: f.max ?? "", step: f.step ?? "any", size: 8});
            setValue(input, m.params[f.key]);
            commitOn(input, f, (v) => plotOp("marker_set", {id, marker: m.id, key: f.key, value: v}));
            return el("label", {className: "mk-field"}, el("span", {className: "muted", textContent: f.label + " "}), input);
        });
        const actions = (m.actions || []).map((a) => el("button", {textContent: ACTION_LABELS[a] || a, title: `${a} peak`,
            onclick: () => plotOp("marker_act", {id, marker: m.id, action: a})}));
        return el("div", {className: "mk-row"},
            el("div", {className: "mk-title"}, el("b", {textContent: m.id}), el("span", {className: "muted", textContent: m.kind}), ...actions,
                el("button", {textContent: "✕", title: "remove marker", className: "icon", onclick: () => plotOp("marker_del", {id, marker: m.id})})),
            ...fields);
    }));
}

// --- links: linked plots share level / processing settings, the auto ref level and markers --- //
function linkChip(p) {
    if (!p.link) return [];
    const others = state.links[p.link] || [];
    return [el("span", {className: "link-chip", textContent: `🔗 ${p.link}`, title: `linked with ${others.join(", ")}`})];
}

function linkMenu(id, p) {
    if (!p.linkable.length && !p.link) return [];
    const sel = el("select", {className: "link-menu", title: "link to another plot: they share ref level, scale, VBW, window, unit and markers"},
        new Option(p.link ? `Linked ${p.link}` : "Link…", ""),
        ...(p.link ? [new Option("Unlink", "-")] : []),
        ...p.linkable.filter((t) => !p.link || state.plots[t].link !== p.link)
            .map((t) => new Option(`→ ${state.plots[t].name} (${t})`, t)));
    sel.onchange = () => {
        if (sel.value === "-") plotOp("unlink", {id});
        else if (sel.value) plotOp("link", {id, target: sel.value});
        sel.value = "";
    };
    return [sel];
}

// settings grouped into collapsible sections, rarely used ones folded under "Advanced"
function buildSections(id, p) {
    const groups = {};
    for (const f of p.fields) (groups[f.group] ||= []).push(f);
    return Object.entries(groups).map(([name, fields]) => {
        const basic = fields.filter((f) => !f.advanced), adv = fields.filter((f) => f.advanced);
        const children = basic.map((f) => buildField(id, f, p));
        if (adv.length) children.push(section(`${id}:${name}:adv`, "Advanced", false, adv.map((f) => buildField(id, f, p)), "advanced"));
        return section(`${id}:${name}`, name, true, children);
    });
}

function section(key, title, dflt, children, cls = "") {
    const d = el("details", {className: `section ${cls}`, open: sectionOpen[key] ?? dflt},
        el("summary", {textContent: title}), el("div", {className: "section-body"}, ...children));
    d.ontoggle = () => { sectionOpen[key] = d.open; };
    return d;
}

// a value is sent when it changes: Enter, leaving the field, a number's arrows, a pick. The server's answer (the value
// it took, or the old one with an error) shows once the field is left
// a field that takes a quantity with a unit (100M, 2.4 GHz, 10u, 5 ms): unit keys under it while it has the focus (a phone's
// keyboard has no easy letters), and the arrows or the wheel step it by one in its leading digit (Shift: ten times, Alt: a tenth)
const UNIT_KEYS = {hz: [["Hz", ""], ["k", "k"], ["M", "M"], ["G", "G"]], time: [["µs", "u"], ["ms", "m"], ["s", "s"]]};
let unitBar = null;
function showUnitBar(input, unit) {
    if (!unitBar) {
        unitBar = el("div", {className: "unit-bar", role: "toolbar", "aria-label": "units"});
        unitBar.onmousedown = unitBar.onpointerdown = (ev) => ev.preventDefault(); // the field keeps the focus
        document.body.append(unitBar);
    }
    unitBar.replaceChildren(...UNIT_KEYS[unit].map(([text, suffix]) => el("button", {textContent: text, type: "button", onclick: () => {
        const m = /^\s*([-+]?[\d.]+(?:e[-+]?\d+)?)/i.exec(input.value);
        if (!m) return;
        input.value = m[1] + suffix; // the number, with the unit that was pressed
        input.dispatchEvent(new Event("change"));
    }})));
    const r = input.getBoundingClientRect();
    unitBar.hidden = false;
    unitBar.style.left = `${Math.max(4, Math.min(r.left, innerWidth - 190))}px`;
    unitBar.style.top = `${Math.max(4, r.top - 36)}px`;
}
function stepQuantity(input, dir, ev) {
    const m = /^\s*([-+]?[\d.]+(?:e[-+]?\d+)?)\s*([a-zµ]*)\s*$/i.exec(input.value);
    if (!m) return false;
    const v = parseFloat(m[1]), base = v === 0 ? 1 : 10 ** Math.floor(Math.log10(Math.abs(v)));
    const step = base * (ev.shiftKey ? 10 : ev.altKey ? 0.1 : 1);
    input.value = `${+(v + dir * step).toPrecision(8)}${m[2]}`;
    input.dispatchEvent(new Event("change"));
    return true;
}
function quantity(input, unit) {
    if (!UNIT_KEYS[unit]) return;
    input.addEventListener("focus", () => showUnitBar(input, unit));
    input.addEventListener("blur", () => { if (unitBar) setTimeout(() => { if (document.activeElement !== input) unitBar.hidden = true; }, 150); });
    input.addEventListener("keydown", (ev) => {
        if ((ev.key === "ArrowUp" || ev.key === "ArrowDown") && stepQuantity(input, ev.key === "ArrowUp" ? 1 : -1, ev)) ev.preventDefault();
    });
    input.addEventListener("wheel", (ev) => {
        if (document.activeElement === input && stepQuantity(input, ev.deltaY < 0 ? 1 : -1, ev)) ev.preventDefault();
    }, {passive: false});
    input.title = (input.title ? input.title + ". " : "") + (unit === "hz" ? "Units: k, M, G (100M, 2.4 GHz)" : "Units: u, m, s (10u, 2 ms)") + ". Arrows or the wheel step it.";
}

function commitOn(input, f, send_) {
    if (f.unit) quantity(input, f.unit);
    input.onchange = () => send_(f.kind === "check" ? input.checked : input.value);
    if (f.kind !== "check" && f.kind !== "select") input.onkeydown = (ev) => { if (ev.key === "Enter") input.blur(); };
}

function fieldInput(inputId, f, send_) {
    const input = f.kind === "select"
        ? el("select", {}, ...f.options.map((o) => new Option(o, o)))
        : el("input", {type: f.kind === "check" ? "checkbox" : f.kind === "number" ? "number" : "text",
                       placeholder: f.hint || "", min: f.min ?? "", max: f.max ?? "", step: f.step ?? "any"});
    input.id = inputId;
    commitOn(input, f, send_);
    const label = el("label", {htmlFor: input.id, textContent: f.label});
    if (f.help) label.title = f.help;
    return el("div", {className: "control-group"}, label, input);
}

function buildField(id, f, p) {
    const group = fieldInput(`f-${id}-${f.key}`, f, (v) => plotOp("set", {id, key: f.key, value: v}));
    if (p.link && f.scope === "link") {
        group.classList.add("linked");
        group.querySelector("label").title = `shared by link ${p.link}`;
    }
    return group;
}

function updatePlotControls(id, p) {
    const pause = $(`pause-${id}`);
    if (pause) {
        pause.textContent = p.settings.enabled ? "⏸" : "▶";
        pause.title = p.settings.enabled ? "pause this plot" : "resume this plot";
        pause.closest(".plot").classList.toggle("paused", !p.settings.enabled);
    }
    if (id !== selected) return;
    for (const f of p.fields) { const input = $(`f-${id}-${f.key}`); if (input) setValue(input, p.settings[f.key]); }
}

function applyFrame(data) {
    applyStatus(data.status);
    for (const [id, frame] of Object.entries(data.plots)) {
        // a plot not on the page (the others while one fills a small screen) keeps its latest frame for when it is shown
        const rt = runtime[id] || (state && state.plots[id] ? (runtime[id] = newRuntime(id)) : null);
        if (!rt) continue;
        rt.frame = frame;
        if (!rt.container) { // its box is built when it is shown, from this frame
            frame.axes.forEach((axis, i) => { if (axis.image) applyImage(rt, i, axis.image); });
            continue;
        }
        const pt = $(`ptime-${id}`);
        const name = state && state.plots[id] ? state.plots[id].name : "";
        if (pt) pt.textContent = `${frame.title && frame.title !== name ? frame.title + "  " : ""}${(frame.ptime * 1000).toFixed(1)} ms`;
        frame.axes.forEach((axis, i) => {
            if (axis.image) applyImage(rt, i, axis.image);
            if (axis.surface) axis.surface.bytes = axis.surface.data; // a 3d surface's heights
        });
        applyReadout(rt, frame.readout || []);
        applyTable(rt, frame.table);
        drawPlot(id);
    }
}

// the marker table: results of the markers, read only (they are edited in the rows below it). Each marker keeps
// the most rows it has had (blank ones fill in), so rows coming and going (signals found and lost) do not resize
// the canvas above it every frame; a marker removed drops its rows
function applyTable(rt, table) {
    const p = state && state.plots[rt.id];
    const marks = new Set(((p && p.markers) || []).map((m) => m.id)); // rows of a marker get its ✕
    const key = JSON.stringify([table, [...marks]]);
    if (rt.tableKey === key) return;
    rt.tableKey = key;
    rt.table.hidden = !table || !table.rows.length;
    if (rt.table.hidden) { rt.table.replaceChildren(); rt.tableRows = {}; return; }
    const groups = [];
    for (const r of table.rows) {
        if (r.id || !groups.length) groups.push({id: r.id, rows: []});
        groups[groups.length - 1].rows.push(r);
    }
    const most = {};
    for (const g of groups) most[g.id] = Math.max(g.rows.length, (rt.tableRows || {})[g.id] || 0);
    rt.tableRows = most;
    const id = rt.id;
    const del = (r) => el("td", {className: "mk-del"}, ...(r.id && marks.has(r.id)
        ? [el("button", {className: "icon", textContent: "✕", title: `remove marker ${r.id}`,
            onclick: () => plotOp("marker_del", {id, marker: r.id})})] : []));
    const blank = () => el("tr", {className: "cont"}, el("td"), ...table.columns.map(() => el("td", {textContent: " "})));
    const rows = groups.flatMap((g) => [
        ...g.rows.map((r) => el("tr", {className: r.id ? "" : "cont"}, del(r), ...r.cells.map((c) => el("td", {textContent: c})))),
        ...Array.from({length: most[g.id] - g.rows.length}, blank)]);
    rt.table.replaceChildren(el("table", {},
        el("thead", {}, el("tr", {}, el("th"), ...table.columns.map((c) => el("th", {textContent: c})))),
        el("tbody", {}, ...rows)));
}

// the measurement table under the plot, rebuilt only when it changed
function applyReadout(rt, rows) {
    const key = JSON.stringify(rows);
    if (rt.readoutKey === key) return;
    rt.readoutKey = key;
    rt.readout.hidden = !rows.length;
    rt.readout.replaceChildren(...rows.map(([k, v]) =>
        el("span", {className: "ro-item"}, el("span", {className: "muted", textContent: k + " "}), el("span", {textContent: v}))));
}

// images arrive either whole, or as the newest rows of a scrolling history (newest on top)
function applyImage(rt, i, im) {
    const bytes = im.data;
    const w = im.cols, n = im.rows_in, h = im.scroll ? im.rows : n;
    let st = rt.images[i];
    if (!st || st.w !== w || st.h !== h || (im.scroll && im.clear)) {
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        st = rt.images[i] = {w, h, buf: new Uint8Array(w * h), canvas};
    }
    const buf = st.buf;
    if (!im.scroll) buf.set(bytes);
    else if (n >= h) {
        for (let r = 0; r < h; r++) buf.set(bytes.subarray((n - 1 - r) * w, (n - r) * w), r * w);
    } else {
        buf.copyWithin(n * w, 0, (h - n) * w); // scroll down
        for (let r = 0; r < n; r++) buf.set(bytes.subarray((n - 1 - r) * w, (n - r) * w), r * w);
    }
    const lut = lutFor(im.cmap);
    const data = new ImageData(w, h);
    const px = new Uint32Array(data.data.buffer);
    for (let k = 0; k < buf.length; k++) px[k] = lut[buf[k]];
    st.canvas.getContext("2d").putImageData(data, 0, 0);
}

// --- mouse: draw, move and resize markers --- //
const EDGE_PX = 6, MIN_DRAG_PX = 6, MAX_HZ_DIGITS = 1;
const hz_ = (v) => v.toFixed(MAX_HZ_DIGITS); // a plain number of Hz, the server parses it like "1.2M"

// zooming the x axis (wheel, pinch, shift-drag): only an axis with a range of its own, so the window keeps its place while data come
const zoomable = (axis) => axis.xmin != null && axis.xmax != null && !axis.xlog && !axis.square && axis.projection !== "3d";
function setZoom(id, i, lo, hi) {
    const rt = runtime[id], g = rt.geom[i];
    if (!g || g.is3d || g.xlog) return;
    const full = g.fmax - g.fmin, span = Math.min(Math.max(hi - lo, full / 2000), full);
    if (span >= full * 0.999) delete rt.zoom[i];
    else { const start = Math.min(Math.max(lo, g.fmin), g.fmax - span); rt.zoom[i] = [start, start + span]; }
    drawPlot(id);
}
const zoomAround = (id, i, at, factor) => { // factor < 1: closer; `at` stays where it is on the screen
    const g = runtime[id].geom[i];
    if (g && !g.is3d) setZoom(id, i, at - (at - g.xmin) * factor, at + (g.xmax - at) * factor);
};
function startPinch(rt) {
    const [a, b] = [...rt.pointers.values()], i = axisAt(rt, (a[1] + b[1]) / 2), g = rt.geom[i];
    rt.drag = rt.pan = null; // the first finger was only starting a marker
    rt.pinch = g && zoomable(rt.frame.axes[i])
        ? {i, dist: Math.max(Math.abs(a[0] - b[0]), 20), mid: (a[0] + b[0]) / 2, lo: g.xmin, hi: g.xmax, g: {...g}} : null;
}
function movePinch(id, rt) {
    const [a, b] = [...rt.pointers.values()], p = rt.pinch;
    const scale = p.dist / Math.max(Math.abs(a[0] - b[0]), 20), mid = (a[0] + b[0]) / 2;
    const span = (p.hi - p.lo) * scale, t0 = (p.mid - p.g.x0) / p.g.w, t1 = (mid - p.g.x0) / p.g.w;
    const lo = p.lo + t0 * (p.hi - p.lo) - t1 * span;
    setZoom(id, p.i, lo, lo + span);
}

function pointerPos(rt, ev) {
    const r = rt.canvas.getBoundingClientRect();
    return [ev.clientX - r.left, ev.clientY - r.top];
}
function axisAt(rt, py) {
    return (rt.geom || []).findIndex((g) => g && py >= g.y0 && py <= g.y0 + g.h);
}
// data x <-> pixel x of an axis' geometry (on a log axis, see Axis.xlog, in log10 of the values)
const dataX = (g, px) => g.xlog ? 10 ** (Math.log10(g.xmin) + ((px - g.x0) / g.w) * Math.log10(g.xmax / g.xmin))
    : g.xmin + ((px - g.x0) / g.w) * (g.xmax - g.xmin);
const pixX = (g, v) => g.xlog ? g.x0 + (Math.log10(v / g.xmin) / Math.log10(g.xmax / g.xmin)) * g.w
    : g.x0 + ((v - g.xmin) / (g.xmax - g.xmin)) * g.w;
const dataY = (g, py) => g.ymax - ((py - g.y0) / g.h) * (g.ymax - g.ymin);
const pixY = (g, v) => g.y0 + (1 - (v - g.ymin) / (g.ymax - g.ymin)) * g.h;
const hasLevels = (g, axis) => !g.isImage || axis.ymin != null;
// is pixel row py inside a band's y span (always for a band without one), as plots.drag._in_y
function inBandY(g, axis, b, py) {
    if ((b.ylo == null && b.yhi == null) || !hasLevels(g, axis)) return true;
    const a = pixY(g, b.yhi ?? g.ymax), z = pixY(g, b.ylo ?? g.ymin);
    return py >= Math.min(a, z) - EDGE_PX && py <= Math.max(a, z) + EDGE_PX;
}

// the marker, level line or band edge under the pointer: {i, mode: "marker" | "level" | "left" | "right" | "move", owner, edit, lo, hi}
// (for "level" lo / hi are its y), as plots.drag.hit_test
function hitTest(rt, px, py) {
    const i = axisAt(rt, py);
    if (i < 0 || !rt.frame) return null;
    const g = rt.geom[i], axis = rt.frame.axes[i];
    if (!g || g.is3d) return null;
    const lv = axis.levels;
    if (lv && lv.edit && onScale(g.scale, px, py)) { // the level scale: the handle nearest the pointer jumps to it
        const s = g.scale, yOf = (v) => s.y + (1 - (v - s.rlo) / (s.rhi - s.rlo)) * s.h;
        const which = Math.abs(py - yOf(lv.hi)) <= Math.abs(py - yOf(lv.lo)) ? "hi" : "lo";
        return {i, mode: "scale", which, key: lv.edit[which === "lo" ? 0 : 1], val: lv[which], range: [s.rlo, s.rhi], lo: 0, hi: 0};
    }
    for (const m of axis.markers || []) { // points first: they sit on top of the bands
        if (!m.edit || m.kind === "hline" || Math.abs(pixX(g, m.x) - px) > EDGE_PX) continue;
        const ym = Math.min(Math.max(g.y0 + (1 - (m.y - g.ymin) / (g.ymax - g.ymin)) * g.h, g.y0 + 26), g.y0 + g.h); // as drawMarkers places the triangle
        if (m.kind === "vline" || g.isImage || Math.abs(py - (ym - 7)) <= 10)
            return {i, mode: "marker", owner: m.owner, edit: m.edit, lo: m.x, hi: m.x};
    }
    if (hasLevels(g, axis)) {
        for (const m of axis.markers || []) {
            if (m.edit && m.kind === "hline" && Math.abs(pixY(g, m.y) - py) <= EDGE_PX)
                return {i, mode: "level", owner: m.owner, edit: m.edit, lo: m.y, hi: m.y};
        }
    }
    const bands = (axis.bands || []).filter((b) => b.edit && inBandY(g, axis, b, py));
    for (const b of [...bands].reverse()) {
        const a = pixX(g, b.lo), z = pixX(g, b.hi);
        const near = (v) => Math.abs(v - px) <= EDGE_PX;
        const hit = {i, owner: b.owner, edit: b.edit, lo: b.lo, hi: b.hi};
        if (near(a) && (!near(z) || Math.abs(a - px) <= Math.abs(z - px))) return {...hit, mode: "left"};
        if (near(z)) return {...hit, mode: "right"};
    }
    for (const b of [...bands].reverse()) {
        if (px > pixX(g, b.lo) && px < pixX(g, b.hi)) return {i, mode: "move", owner: b.owner, edit: b.edit, lo: b.lo, hi: b.hi};
    }
    return null;
}

// the axis with the band / marker being dragged drawn where the pointer is (the server only hears about it on release)
function dragged(rt, axis, i) {
    const d = rt.drag;
    if (!d || d.i !== i) return axis;
    const lo = Math.min(d.lo, d.hi), hi = Math.max(d.lo, d.hi);
    if (d.mode === "new") {
        return {...axis, bands: [...(axis.bands || []), {lo, hi, color: "#5cb85c", alpha: 0.15, label: "", edit: ["freq", "bw"]}]};
    }
    if (d.mode === "scale") return {...axis, levels: {...axis.levels, [d.which]: d.val, shown: d.range}};
    const same = (m) => m.edit && m.owner === d.owner && m.edit === d.edit;
    if (d.mode === "marker") {
        return {...axis, markers: (axis.markers || []).map((m) => (same(m) && m.kind !== "hline" ? {...m, x: d.lo} : m))};
    }
    if (d.mode === "level") {
        return {...axis, markers: (axis.markers || []).map((m) => (same(m) && m.kind === "hline" ? {...m, y: d.lo} : m))};
    }
    // only the band grabbed: the plot's own boxes (found signals) share owner and settings, so it is the one of them
    // nearest where the grabbed one was
    const c0 = (d.lo0 + d.hi0) / 2, w0 = Math.abs(d.hi0 - d.lo0);
    let k = -1, best = Infinity;
    (axis.bands || []).forEach((b, j) => {
        if (b.owner !== d.owner || !b.edit || b.edit[1] !== d.edit[1]) return;
        const off = Math.abs((b.lo + b.hi) / 2 - c0) + Math.abs(b.hi - b.lo - w0);
        if (off < best) { best = off; k = j; }
    });
    return {...axis, bands: (axis.bands || []).map((b, j) => (j === k ? {...b, lo, hi} : b))};
}

// can new markers be drawn on axis i: a frequency axis of a plot that has markers
const canDraw = (id, rt, i) => rt.tool !== "off" && i >= 0 && !!rt.frame && rt.frame.axes[i].xfmt === "freq"
    && !!(state.plots[id] && state.plots[id].markers);

function bindCanvas(id, canvas) {
    canvas.style.touchAction = "none";
    const rt0 = runtime[id];
    rt0.pointers = new Map(); // touches down: two of them are a pinch
    canvas.addEventListener("wheel", (ev) => {
        const rt = runtime[id], [px, py] = pointerPos(rt, ev), i = axisAt(rt, py), g = rt.geom && rt.geom[i];
        if (!g || g.is3d || g.xlog || !zoomable(rt.frame.axes[i])) return;
        ev.preventDefault();
        if (Math.abs(ev.deltaX) > Math.abs(ev.deltaY)) { // sideways: along the axis
            const d = (ev.deltaX / g.w) * (g.xmax - g.xmin);
            setZoom(id, i, g.xmin + d, g.xmax + d);
        } else zoomAround(id, i, dataX(g, Math.min(Math.max(px, g.x0), g.x0 + g.w)), Math.exp(ev.deltaY * (ev.ctrlKey ? 0.01 : 0.002)));
    }, {passive: false});
    canvas.addEventListener("pointerleave", () => { const rt = runtime[id]; rt.hover = null; if (!rt.drag) drawPlot(id); });
    canvas.addEventListener("pointermove", (ev) => {
        const rt = runtime[id];
        if (rt.pointers.has(ev.pointerId)) rt.pointers.set(ev.pointerId, pointerPos(rt, ev));
        if (rt.pinch) { if (rt.pointers.size >= 2) movePinch(id, rt); return; }
        if (rt.pan) { // shift- or middle-drag along the axis
            const [px] = pointerPos(rt, ev), d = ((rt.pan.px - px) / rt.pan.g.w) * (rt.pan.hi - rt.pan.lo);
            setZoom(id, rt.pan.i, rt.pan.lo + d, rt.pan.hi + d);
            return;
        }
        [rt.hover_x, rt.hover_y] = pointerPos(rt, ev);
        rt.hover = true;
        if (rt.turn) { // turning a 3d axis
            const t = rt.turn, v = view3d(rt, t.i);
            v.az = t.az - (rt.hover_x - t.px) * 0.5;
            v.el = Math.min(90, Math.max(-90, t.el + (rt.hover_y - t.py) * 0.5));
            drawPlot(id);
            return;
        }
        if (!rt.drag || rt.drag.committed) { // a released drag only shows where it was dropped until the server answers
            drawPlot(id);
            const [px, py] = pointerPos(rt, ev), hit = hitTest(rt, px, py);
            const i = axisAt(rt, py);
            if (i >= 0 && rt.geom[i] && rt.geom[i].is3d) { canvas.style.cursor = "grab"; return; }
            canvas.style.cursor = hit ? (hit.mode === "move" ? "grab" : hit.mode === "level" || hit.mode === "scale" ? "ns-resize" : "ew-resize")
                : (canDraw(id, rt, i) ? "crosshair" : "");
            return;
        }
        const [qx, qy] = pointerPos(rt, ev), d = rt.drag, g = rt.geom[d.i];
        if (d.mode === "scale") { moveScale(id, rt, d, g, qy); return; }
        const x = dataX(g, Math.min(Math.max(qx, g.x0), g.x0 + g.w));
        if (d.mode === "level") {
            const y = dataY(g, Math.min(Math.max(qy, g.y0), g.y0 + g.h));
            d.lo = d.hi = y;
            d.moved = d.moved || Math.abs(pixY(g, y) - pixY(g, d.startY)) > 2;
            drawPlot(id);
            return;
        }
        if (d.mode === "left") d.lo = Math.min(x, d.hi);
        else if (d.mode === "right") d.hi = Math.max(x, d.lo);
        else if (d.mode === "move") { const dx = x - d.startX; d.lo = d.lo0 + dx; d.hi = d.hi0 + dx; }
        else if (d.mode === "marker") d.lo = d.hi = x;
        else d.hi = x; // new: lo is where it started
        d.moved = d.moved || Math.abs(pixX(g, x) - pixX(g, d.startX)) > 2;
        drawPlot(id);
    });
    canvas.addEventListener("pointerdown", (ev) => {
        const rt = runtime[id];
        if (!rt.frame) return;
        const [px, py] = pointerPos(rt, ev);
        if (ev.pointerType === "touch") rt.pointers.set(ev.pointerId, [px, py]); // a mouse never pinches (and a missed release would leave it counted)
        if (rt.pointers.size === 2) { canvas.setPointerCapture(ev.pointerId); startPinch(rt); ev.preventDefault(); return; }
        if (rt.pointers.size > 2 || rt.pinch) return;
        const at = axisAt(rt, py);
        const panAxis = rt.geom[at];
        if ((ev.button === 1 || (ev.button === 0 && ev.shiftKey)) && panAxis && zoomable(rt.frame.axes[at])) {
            rt.pan = {i: at, px, lo: panAxis.xmin, hi: panAxis.xmax, g: {...panAxis}};
            canvas.setPointerCapture(ev.pointerId);
            ev.preventDefault();
            return;
        }
        if (ev.button !== 0) return;
        if (at >= 0 && rt.geom[at] && rt.geom[at].is3d) { // turn the view
            const v = view3d(rt, at);
            rt.turn = {i: at, px, py, az: v.az, el: v.el};
            canvas.setPointerCapture(ev.pointerId);
            canvas.style.cursor = "grabbing";
            ev.preventDefault();
            return;
        }
        let d = hitTest(rt, px, py);
        if (!d) {
            const i = axisAt(rt, py);
            if (!canDraw(id, rt, i)) return;
            const g = rt.geom[i], x = dataX(g, px);
            d = {i, mode: "new", lo: x, hi: x};
        }
        const g = rt.geom[d.i], x = dataX(g, px);
        rt.drag = {...d, startX: x, startY: d.mode === "level" ? d.lo : dataY(g, py), lo0: d.lo, hi0: d.hi, startPx: px, moved: false};
        canvas.setPointerCapture(ev.pointerId);
        if (d.mode === "scale") { moveScale(id, rt, rt.drag, g, py); ev.preventDefault(); return; }
        canvas.style.cursor = d.mode === "move" ? "grabbing" : canvas.style.cursor;
        ev.preventDefault();
    });
    const finish = (ev, cancel) => {
        const rt = runtime[id];
        rt.pointers.delete(ev.pointerId);
        if (rt.pinch) { if (rt.pointers.size < 2) rt.pinch = null; return; }
        if (rt.pan) { rt.pan = null; return; }
        if (rt.turn) { rt.turn = null; canvas.style.cursor = "grab"; return; }
        const d = rt.drag;
        if (!d) return;
        // a plain click on a marker does nothing, on a box of the plot's (a found signal) it applies the box
        if (cancel || !(d.moved || d.mode === "new" || (["move", "left", "right"].includes(d.mode) && !d.owner && Array.isArray(d.edit)))) rt.drag = null;
        else commitDrag(id, rt, d, rt.geom[d.i]);
        drawPlot(id);
    };
    canvas.addEventListener("pointerup", (ev) => finish(ev, false));
    canvas.addEventListener("dblclick", (ev) => { // a 3d axis back to its first view
        const rt = runtime[id], [qx, qy] = pointerPos(rt, ev), i = axisAt(rt, qy);
        const lv = i >= 0 && rt.frame && rt.frame.axes[i].levels;
        if (lv && lv.edit && rt.geom[i] && onScale(rt.geom[i].scale, qx, qy)) { // the level scale back to auto
            rt.drag = null;
            for (const key of lv.edit) plotOp("set", {id, key, value: "auto"});
            return;
        }
        if (i >= 0 && rt.zoom[i]) { delete rt.zoom[i]; drawPlot(id); return; } // the whole axis again
        if (i >= 0 && rt.geom[i] && rt.geom[i].is3d) { const cam = CAMERAS[rt.frame.axes[i].camera]; rt.view3d[i] = cam ? {az: cam[0], el: cam[1]} : {...VIEW3D}; drawPlot(id); }
    });
    canvas.addEventListener("pointercancel", (ev) => finish(ev, true));
}

// a level scale's handle follows the pointer (kept a step inside the other), the plot hears of it as it goes
// (at most every 150 ms, so the image recolors while dragging) and at the end (commitDrag)
function moveScale(id, rt, d, g, py) {
    const lv = rt.frame.axes[d.i].levels, other = d.which === "lo" ? lv.hi : lv.lo;
    const s = {...g.scale, rlo: d.range[0], rhi: d.range[1]}, min = (s.rhi - s.rlo) / 200;
    const v = scaleLevel(s, py);
    d.val = d.which === "lo" ? Math.min(v, other - min) : Math.max(v, other + min);
    d.moved = true;
    const now = performance.now();
    if (!d.sentAt || now - d.sentAt > 150) { d.sentAt = now; plotOp("set", {id, key: d.key, value: +d.val.toFixed(1) + ""}); }
    drawPlot(id);
}

// send what a finished drag means: move / resize an existing marker, or add a new one
function commitDrag(id, rt, d, g) {
    if (d.mode === "scale") {
        plotOp("set", {id, key: d.key, value: +d.val.toFixed(1) + ""});
        const mine = rt.drag = {...d, committed: true};
        setTimeout(() => { if (rt.drag === mine) { rt.drag = null; drawPlot(id); } }, 1500);
        return;
    }
    const lo = Math.min(d.lo, d.hi), hi = Math.max(d.lo, d.hi);
    const wide = (pixX(g, hi) - pixX(g, lo)) >= MIN_DRAG_PX;
    let sent = true;
    if (d.mode === "new") {
        if (rt.tool === "point" && !wide) plotOp("marker_add", {id, kind: "point", params: {freq: hz_(d.hi)}});
        else if (rt.tool !== "point" && wide) {
            const params = rt.tool === "obw" ? {freq: hz_((lo + hi) / 2), span: hz_(hi - lo)} : {freq: hz_((lo + hi) / 2), bw: hz_(hi - lo)};
            plotOp("marker_add", {id, kind: rt.tool, params});
        } else sent = false;
    } else {
        const params = d.mode === "level" ? {[d.edit]: +d.lo.toPrecision(6) + ""}
            : d.mode === "marker" ? {[d.edit]: hz_(d.lo)}
            : {[d.edit[0]]: hz_((lo + hi) / 2), [d.edit[1]]: hz_(Math.max(hi - lo, 1))};
        if (d.owner) plotOp("marker_set", {id, marker: d.owner, params});
        else for (const [key, value] of Object.entries(params)) plotOp("set", {id, key, value}); // a mark of the plot itself
    }
    if (!sent || !d.moved) { rt.drag = null; return; } // a click on a box applies it where it is: nothing to show
    // keep showing the dropped position until the server's state arrives (or a moment passes)
    const mine = rt.drag = {...d, committed: true};
    setTimeout(() => { if (rt.drag === mine) { rt.drag = null; drawPlot(id); } }, 1500);
}

// --- drawing --- //
function extent(axis, key) {
    const lo = axis[key + "min"], hi = axis[key + "max"];
    if (lo != null && hi != null) return [lo, hi];
    let mn = Infinity, mx = -Infinity;
    for (const s of axis.traces || []) {
        const arr = s[key] || (key === "x" ? s.y.map((_, i) => i) : s.y);
        for (const v of arr) { if (v < mn) mn = v; if (v > mx) mx = v; }
    }
    if (!isFinite(mn)) return [0, 1];
    if (mn === mx) { mn -= 0.5; mx += 0.5; }
    const pad = (mx - mn) * 0.05;
    return [lo ?? mn - pad, hi ?? mx + pad];
}

function drawPlot(id) {
    const rt = runtime[id];
    if (!rt || !rt.canvas || !rt.canvas.isConnected) return; // a plot not on the page (another tab, one maximized)
    const canvas = rt.canvas, dpr = window.devicePixelRatio || 1;
    const cw = canvas.parentElement.clientWidth, ch = canvas.parentElement.clientHeight;
    if (canvas.width !== Math.round(cw * dpr) || canvas.height !== Math.round(ch * dpr)) {
        canvas.width = Math.round(cw * dpr);
        canvas.height = Math.round(ch * dpr);
        canvas.style.width = cw + "px";
        canvas.style.height = ch + "px";
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cw, ch);
    if (!rt.frame) return;
    const axes = rt.frame.axes, ah = ch / axes.length;
    rt.geom = [];
    axes.forEach((axis, i) => {
        const [fmin, fmax] = axis.image ? [axis.xmin ?? 0, axis.xmax ?? 1] : extent(axis, "x");
        const known = rt.zoomFull[i];
        if (rt.zoom[i] && (!zoomable(axis) || (known && (known[0] !== fmin || known[1] !== fmax)))) delete rt.zoom[i]; // retuned: it is another range
        rt.zoomFull[i] = [fmin, fmax];
        const out = {view: view3d(rt, i, axis.camera), zoom: rt.zoom[i]};
        drawAxis(ctx, dragged(rt, axis, i), rt.images[i], 0, i * ah, cw, ah, out);
        rt.geom[i] = out.geom;
    });
    if (rt.zoomBtn) rt.zoomBtn.hidden = !Object.keys(rt.zoom).length;
    drawHover(ctx, id, rt);
}

// crosshair with the frequency / level under the pointer, and the edges of a band being dragged
function drawHover(ctx, id, rt) {
    if (!rt.hover && !rt.drag) return;
    if (rt.drag && rt.drag.mode === "scale") return;
    const i = rt.drag ? rt.drag.i : axisAt(rt, rt.hover_y);
    const g = rt.geom[i], axis = i >= 0 && rt.frame.axes[i];
    if (!g || !axis || g.is3d) return;
    const px = Math.min(Math.max(rt.hover_x, g.x0), g.x0 + g.w), py = Math.min(Math.max(rt.hover_y, g.y0), g.y0 + g.h);
    const inside = rt.hover_x >= g.x0 && rt.hover_x <= g.x0 + g.w && rt.hover_y >= g.y0 && rt.hover_y <= g.y0 + g.h;
    if (!inside && !rt.drag) return;
    const fx = fmtXOf(axis, g.xmin, g.xmax, true), x = dataX(g, px);
    const xname = axis.xfmt === "freq" ? "f" : axis.xfmt === "time" ? "t" : "x";
    const lines = [];
    const unit = (state.plots[id] && state.plots[id].settings.unit) || "";
    if (rt.drag && rt.drag.mode !== "marker" && rt.drag.mode !== "level") {
        const lo = Math.min(rt.drag.lo, rt.drag.hi), hi = Math.max(rt.drag.lo, rt.drag.hi);
        lines.push(`${fx(lo)} – ${fx(hi)}`, `width ${fx(hi - lo)}   center ${fx((lo + hi) / 2)}`);
    } else {
        lines.push(`${xname} ${fx(x)}`);
        const span = g.isImage && axis.ymin == null && axis.image && axis.image.span;
        if (span) lines.push(`${fmtTime(((py - g.y0) / g.h) * span, span)} ago`);
    }
    if (!g.isImage) {
        const y = g.ymax - ((py - g.y0) / g.h) * (g.ymax - g.ymin);
        const fy = axis.yfmt === "log10" ? fmtLog10 : axis.yfmt === "freq" ? fmtHzFull : axis.yfmt === "logfreq" ? (v) => fmtHzFull(10 ** v)
            : (v) => v.toFixed(2);
        lines.push(`cursor ${fy(y)} ${unit}`.trim());
        const t = (axis.traces || [])[axis.traces.length - 1]; // the plot's own trace is the last one
        if (t && t.y.length && !rt.drag) {
            const k = t.x ? t.x.reduce((b, v, n) => (Math.abs(v - x) < Math.abs(t.x[b] - x) ? n : b), 0)
                          : Math.round(((x - g.xmin) / (g.xmax - g.xmin)) * t.y.length);
            lines.push(`trace  ${fy(t.y[Math.min(Math.max(k, 0), t.y.length - 1)])} ${unit}`.trim());
        }
    }
    ctx.save();
    ctx.beginPath(); ctx.rect(g.x0, g.y0, g.w, g.h); ctx.clip();
    ctx.strokeStyle = "rgba(255,255,255,0.35)"; ctx.lineWidth = 1; ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.moveTo(px, g.y0); ctx.lineTo(px, g.y0 + g.h);
    if (!g.isImage) { ctx.moveTo(g.x0, py); ctx.lineTo(g.x0 + g.w, py); }
    ctx.stroke(); ctx.setLineDash([]);
    ctx.font = "12px sans-serif"; ctx.textAlign = "right";
    const wText = Math.max(...lines.map((l) => ctx.measureText(l).width)) + 12, hText = lines.length * 15 + 6;
    const bx = g.x0 + g.w - wText - 4, by = g.y0 + 4;
    ctx.fillStyle = "rgba(10,10,10,0.8)"; ctx.fillRect(bx, by, wText, hText);
    ctx.strokeStyle = "rgba(255,255,255,0.25)"; ctx.strokeRect(bx, by, wText, hText);
    ctx.fillStyle = "#eee";
    lines.forEach((l, n) => ctx.fillText(l, bx + wText - 6, by + 16 + n * 15));
    ctx.restore();
}

function drawTraces(ctx, axis, xOf, yOf) {
    for (const s of axis.traces) {
        const n = s.y.length;
        ctx.strokeStyle = ctx.fillStyle = s.color;
        ctx.globalAlpha = s.alpha ?? 1;
        ctx.lineWidth = s.width ?? 1.5;
        if (s.kind === "scatter") {
            for (let i = 0; i < n; i++) ctx.fillRect(xOf(s.x[i]) - 1, yOf(s.y[i]) - 1, 2, 2);
            continue;
        }
        ctx.beginPath();
        for (let i = 0; i < n; i++) {
            const x = xOf(traceX(s, i, axis));
            const y = yOf(s.y[i]);
            if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
        }
        ctx.stroke();
    }
}

function drawAxis(ctx, axis, image, ox, oy, W, H, out = {}) {
    if (axis.projection === "3d") return drawAxis3d(ctx, axis, ox, oy, W, H, out);
    let x0 = ox + MARGIN.l, y0 = oy + MARGIN.t, w = W - MARGIN.l - MARGIN.r, h = H - MARGIN.t - MARGIN.b;
    if (w <= 10 || h <= 10) return;
    const isImage = !!axis.image;
    const scaleW = isImage && axis.levels && w > 240 ? 96 : 0; // a level scale (histogram and two-ended slider) beside the image
    const bar = !scaleW && isImage && (axis.ymin != null || axis.zmin != null) && w > 160; // a color bar: relative hits (a level axis image) or levels (zmin..zmax)
    if (scaleW) w -= scaleW;
    else if (bar) w -= 44;
    if (axis.square) {
        const side = Math.min(w, h);
        x0 += (w - side) / 2; w = side; h = side;
    }
    const [fmin, fmax] = isImage ? [axis.xmin ?? 0, axis.xmax ?? 1] : extent(axis, "x");
    let [xmin, xmax] = [fmin, fmax];
    if (out.zoom && zoomable(axis)) { // a window into the axis (wheel, pinch, drag): what it shows, the geometry says the whole
        [xmin, xmax] = [Math.max(fmin, out.zoom[0]), Math.min(fmax, out.zoom[1])];
        if (!(xmax > xmin)) [xmin, xmax] = [fmin, fmax];
    }
    const [ymin, ymax] = isImage && axis.ymin == null ? [0, 1] : extent(axis, "y");
    const xlog = !!axis.xlog && xmin > 0 && xmax > xmin;
    const lx0 = xlog ? Math.log10(xmin) : 0, lspan = xlog ? Math.log10(xmax) - lx0 : 1;
    const xOf = xlog ? (v) => x0 + ((Math.log10(v) - lx0) / lspan) * w : (v) => x0 + ((v - xmin) / (xmax - xmin)) * w;
    const yOf = (v) => y0 + (1 - (v - ymin) / (ymax - ymin)) * h;
    const fmtX = fmtXOf(axis, xmin, xmax, false);
    const fmtY = axis.yfmt === "log10" ? fmtLog10 : axis.yfmt === "freq" ? fmtHz : axis.yfmt === "logfreq" ? (v) => fmtHz(10 ** v) : fmtNum;
    const labelY = !isImage || axis.ymin != null; // a scrolling image has no y values to label
    out.geom = {x0, y0, w, h, xmin, xmax, ymin, ymax, isImage, xlog, fmin, fmax};

    ctx.font = "12px sans-serif";
    ctx.lineWidth = 1;
    ctx.fillStyle = TEXT;
    // labels outside the plot area now, the division lines over the data after it (drawGrid)
    const ystep = labelStep(h / DIVS, 20), xstep = labelStep(w / DIVS, 72); // label every division that has room
    const span = isImage && axis.ymin == null ? axis.image.span : null; // a scrolling image's rows as time back from the newest
    if (labelY || span) for (let i = 0; i <= DIVS; i += ystep) {
        ctx.textAlign = "right";
        ctx.fillText(span ? fmtTime((i / DIVS) * span, span) : fmtY(ymax - (i / DIVS) * (ymax - ymin)), x0 - 6, y0 + (i / DIVS) * h + 4);
    }
    const xlines = [];
    if (xlog) { // a line at every decade (labeled) and its 2..9 (faint)
        for (let d = Math.floor(lx0); d <= Math.ceil(lx0 + lspan); d++) {
            for (let m = 1; m < 10; m++) {
                const v = m * 10 ** d;
                if (v < xmin || v > xmax) continue;
                xlines.push([xOf(v), m === 1 ? 1 : 0.35]);
                if (m === 1) { ctx.textAlign = "center"; ctx.fillText(fmtX(v), xOf(v), y0 + h + 16); }
            }
        }
    } else {
        for (let i = 0; i <= DIVS; i++) {
            const x = x0 + (i / DIVS) * w;
            xlines.push([x, 1]);
            if (i % xstep) continue;
            ctx.textAlign = i === 0 ? "left" : i === DIVS ? "right" : "center";
            ctx.fillText(fmtX(xmin + (i / DIVS) * (xmax - xmin)), x, y0 + h + 16);
        }
    }
    const grid = () => drawGrid(ctx, xlines, x0, y0, w, h);
    ctx.strokeStyle = GRID;
    ctx.strokeRect(x0, y0, w, h);
    if (xmin > fmin || xmax < fmax) { // say it is a window, and how big
        ctx.textAlign = "right";
        ctx.fillStyle = TEXT;
        ctx.fillText(`${((fmax - fmin) / (xmax - xmin)).toFixed(1)}× zoom`, x0 + w - 6, y0 + 14);
    }

    if (isImage) {
        if (image) {
            ctx.imageSmoothingEnabled = false;
            if (xmin > fmin || xmax < fmax) { // the columns of the window
                const cols = image.canvas.width, sx = ((xmin - fmin) / (fmax - fmin)) * cols, sw = ((xmax - xmin) / (fmax - fmin)) * cols;
                ctx.drawImage(image.canvas, sx, 0, Math.max(sw, 1), image.canvas.height, x0, y0, w, h);
            } else ctx.drawImage(image.canvas, x0, y0, w, h);
        }
        if (bar) drawColorbar(ctx, axis.image.cmap, x0 + w + 8, y0, 10, h, axis.zmin, axis.zmax);
        if (scaleW) out.geom.scale = drawLevelScale(ctx, axis.image.cmap, axis.levels, x0 + w + 10, y0, scaleW - 12, h);
        grid();
        drawBands(ctx, axis, xOf, isImage && axis.ymin == null ? null : yOf, x0, y0, w, h);
        if (axis.ymin != null && axis.traces.length) { // traces over a level axis image (persistence)
            ctx.save();
            ctx.beginPath(); ctx.rect(x0, y0, w, h); ctx.clip();
            drawTraces(ctx, axis, xOf, yOf);
            ctx.restore();
        }
        drawMarkers(ctx, axis, xOf, yOf, x0, y0, w, h);
        drawOffscale(ctx, axis, x0, y0, w, h);
        return;
    }
    ctx.save();
    ctx.beginPath(); ctx.rect(x0, y0, w, h); ctx.clip();
    drawBands(ctx, axis, xOf, isImage && axis.ymin == null ? null : yOf, x0, y0, w, h);
    drawTraces(ctx, axis, xOf, yOf);
    ctx.restore(); // also restores globalAlpha
    grid();
    drawMarkers(ctx, axis, xOf, yOf, x0, y0, w, h);
    drawOffscale(ctx, axis, x0, y0, w, h);
}

// the levels a scale shows: the histogram's and the colors', with a margin (plots.frame.Levels.range)
function levelRange(lv) {
    if (lv.shown) return lv.shown; // held while a handle is dragged
    const n = (lv.counts || []).length;
    const lo = Math.min(lv.lo, n ? lv.start : lv.lo), hi = Math.max(lv.hi, n ? lv.start + lv.step * n : lv.hi);
    const m = Math.max((hi - lo) * 0.08, 1);
    return [lo - m, hi + m];
}

// an image's level scale (as R&S's color mapping): a histogram of the levels the image holds, each bar in the color
// its level gets, the color map from lo to hi (clipped past them) and a handle at each end to drag. Returns its geometry
function drawLevelScale(ctx, cmap, lv, x, y, W, h) {
    const [rlo, rhi] = levelRange(lv);
    const lut = lutFor(cmap), yOf = (v) => y + (1 - (v - rlo) / (rhi - rlo)) * h;
    const color = (v) => { const c = lut[Math.round(Math.min(Math.max((v - lv.lo) / (lv.hi - lv.lo), 0), 1) * 255)];
        return `rgb(${c & 255},${(c >> 8) & 255},${(c >> 16) & 255})`; };
    const hw = W - 46, gx = x + hw + 3; // histogram, then the color bar, then the labels
    ctx.save();
    ctx.fillStyle = "rgba(255,255,255,0.04)";
    ctx.fillRect(x, y, hw, h);
    const counts = lv.counts || [], top = Math.log1p(Math.max(1, ...counts));
    counts.forEach((c, j) => { // bars grow left from the color bar, log scaled so the tails show
        if (!c) return;
        const v = lv.start + j * lv.step, ya = yOf(v + lv.step), len = (Math.log1p(c) / top) * hw;
        ctx.fillStyle = color(v + lv.step / 2);
        ctx.fillRect(x + hw - len, ya, len, Math.max(1, yOf(v) - ya));
    });
    for (let r = 0; r < h; r++) { ctx.fillStyle = color(rhi - (r / h) * (rhi - rlo)); ctx.fillRect(gx, y + r, 8, 1); }
    ctx.strokeStyle = GRID; ctx.strokeRect(gx, y, 8, h);
    ctx.font = "11px sans-serif"; ctx.textAlign = "left";
    let yl = yOf(lv.lo), yh = yOf(lv.hi);
    const handle = (yy, label, ly) => {
        ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.moveTo(x, yy); ctx.lineTo(gx + 8, yy); ctx.stroke();
        ctx.fillStyle = "#fff";
        ctx.beginPath(); ctx.moveTo(gx + 9, yy); ctx.lineTo(gx + 15, yy - 5); ctx.lineTo(gx + 15, yy + 5); ctx.closePath(); ctx.fill();
        ctx.fillText(label, gx + 17, Math.min(Math.max(ly, y + 9), y + h - 1) + 4);
    };
    const gap = 13, mid = (yl + yh) / 2, apart = yl - yh < gap; // labels kept apart when the handles are close
    ctx.fillStyle = "#777";
    if (yOf(rhi) + 10 < yh - gap) ctx.fillText(fmtNum(+rhi.toFixed(1)), gx + 17, y + 10);
    if (yOf(rlo) - 2 > yl + gap) ctx.fillText(fmtNum(+rlo.toFixed(1)), gx + 17, y + h - 2);
    handle(yh, fmtNum(+lv.hi.toFixed(1)), apart ? mid - gap / 2 : yh);
    handle(yl, fmtNum(+lv.lo.toFixed(1)), apart ? mid + gap / 2 : yl);
    ctx.restore();
    return {x, y, w: W, h, rlo, rhi};
}

// the level at pixel row py of a level scale
const scaleLevel = (s, py) => s.rlo + (1 - (Math.min(Math.max(py, s.y), s.y + s.h) - s.y) / s.h) * (s.rhi - s.rlo);
const onScale = (s, px, py) => !!s && px >= s.x - 4 && px <= s.x + s.w + 4 && py >= s.y - 6 && py <= s.y + s.h + 6;

// every `step`th division labeled, the first step (1, 2, 5, 10) leaving `room` px between labels
function labelStep(px, room) {
    return [1, 2, 5, 10].find((k) => k * px >= room) || DIVS;
}

// the division lines over the data: 10 up, and the x lines given ([x, alpha]), translucent so the data shows through
function drawGrid(ctx, xlines, x0, y0, w, h) {
    ctx.save();
    ctx.lineWidth = 1;
    ctx.strokeStyle = DIV_LINE;
    ctx.beginPath();
    for (let i = 1; i < DIVS; i++) { const y = Math.round(y0 + (i / DIVS) * h) + 0.5; ctx.moveTo(x0, y); ctx.lineTo(x0 + w, y); }
    ctx.stroke();
    for (const [x, alpha] of xlines) {
        if (x <= x0 + 0.5 || x >= x0 + w - 0.5) continue; // the frame draws the edges
        ctx.globalAlpha = alpha;
        ctx.beginPath(); ctx.moveTo(Math.round(x) + 0.5, y0); ctx.lineTo(Math.round(x) + 0.5, y0 + h); ctx.stroke();
    }
    ctx.restore();
}

// the color map of an image, bottom to top: levels zmin..zmax when given, else 0..1 (the share of the brightest
// pixel's hits, as tk's color bar)
function drawColorbar(ctx, cmap, x, y, w, h, zmin = null, zmax = null) {
    const lut = lutFor(cmap);
    for (let r = 0; r < h; r++) {
        const c = lut[Math.round((1 - r / Math.max(h - 1, 1)) * 255)];
        ctx.fillStyle = `rgb(${c & 255},${(c >> 8) & 255},${(c >> 16) & 255})`;
        ctx.fillRect(x, y + r, w, 1);
    }
    ctx.strokeStyle = GRID; ctx.strokeRect(x, y, w, h);
    ctx.fillStyle = TEXT; ctx.textAlign = "left"; ctx.font = "11px sans-serif";
    const levels = zmin != null && zmax != null;
    for (const v of [0, 0.5, 1]) ctx.fillText(levels ? fmtNum(zmin + v * (zmax - zmin)) : v.toFixed(1), x + w + 3, y + (1 - v) * (h - 8) + 8);
}

// --- 3d axes: an orthographic view of the data box, turned by dragging, a double click resets it --- //
const VIEW3D = {az: -60, el: 28};
const CAMERAS = {default: [-60, 28], waterfall: [0, 40], front: [0, 0], side: [-90, 0], top: [0, 90], isometric: [-45, 35]}; // plots.frame.CAMERAS
function view3d(rt, i, camera) {
    rt.view3d = rt.view3d || {};
    rt.camera3d = rt.camera3d || {};
    if (camera && CAMERAS[camera] && rt.camera3d[i] !== camera) { // the plot names another camera than the last: turn to it (a drag turns away)
        rt.camera3d[i] = camera;
        rt.view3d[i] = {az: CAMERAS[camera][0], el: CAMERAS[camera][1]};
    }
    return rt.view3d[i] || (rt.view3d[i] = {...VIEW3D});
}

// data (x, y, z) -> pixel [px, py] in the box (x0, y0, w, h), for the axis' ranges, box aspect and the view
function projector(axis, view, x0, y0, w, h) {
    const r = {x: extent(axis, "x"), y: extent(axis, "y"), z: extent(axis, "z")};
    const asp = axis.aspect || [1, 1, 1], am = Math.max(...asp);
    const a = asp.map((v) => v / am);
    const az = view.az * Math.PI / 180, el = view.el * Math.PI / 180;
    const ca = Math.cos(az), sa = Math.sin(az), ce = Math.cos(el), se = Math.sin(el);
    const unit = (x, y, z) => [((x - r.x[0]) / (r.x[1] - r.x[0]) - 0.5) * a[0], ((y - r.y[0]) / (r.y[1] - r.y[0]) - 0.5) * a[1],
                                ((z - r.z[0]) / (r.z[1] - r.z[0]) - 0.5) * a[2]];
    const raw = (x, y, z) => { // screen x, screen y (up), depth (away from the viewer)
        const [X, Y, Z] = unit(x, y, z);
        const depth = X * sa + Y * ca;
        return [X * ca - Y * sa, Z * ce + depth * se, depth * ce - Z * se];
    };
    const corners = [];
    for (const x of r.x) for (const y of r.y) for (const z of r.z) corners.push([x, y, z]);
    const pr = corners.map((c) => raw(...c));
    const sx = pr.map((p) => p[0]), sy = pr.map((p) => p[1]);
    const lo = [Math.min(...sx), Math.min(...sy)], hi = [Math.max(...sx), Math.max(...sy)];
    const s = 0.86 * Math.min(w / (hi[0] - lo[0] || 1), h / (hi[1] - lo[1] || 1));
    const cx = x0 + w / 2 - s * (lo[0] + hi[0]) / 2, cy = y0 + h / 2 + s * (lo[1] + hi[1]) / 2;
    const P = (x, y, z) => { const p = raw(x, y, z); return [cx + s * p[0], cy - s * p[1]]; };
    P.depth = (x, y, z) => raw(x, y, z)[2];
    P.r = r;
    return P;
}

function drawAxis3d(ctx, axis, ox, oy, W, H, out) {
    const x0 = ox + 8, y0 = oy + 8, w = W - 16, h = H - 16;
    if (w <= 20 || h <= 20) return;
    const P = projector(axis, out.view || VIEW3D, x0, y0, w, h), r = P.r;
    out.geom = {x0: ox, y0: oy, w: W, h: H, is3d: true};
    const line = (a, b) => { const p = P(...a), q = P(...b); ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke(); };
    ctx.lineWidth = 1; ctx.strokeStyle = GRID; ctx.font = "11px sans-serif"; ctx.fillStyle = TEXT;
    // the floor's grid and the box: the edges at the back are drawn, the ones in front would hide the data
    const [xa, xb] = r.x, [ya, yb] = r.y, [za, zb] = r.z;
    for (let k = 0; k <= 4; k++) {
        const x = xa + (k / 4) * (xb - xa), y = ya + (k / 4) * (yb - ya);
        line([x, ya, za], [x, yb, za]); line([xa, y, za], [xb, y, za]);
    }
    const backX = P.depth(xa, 0, 0) > P.depth(xb, 0, 0) ? xa : xb, backY = P.depth(0, ya, 0) > P.depth(0, yb, 0) ? ya : yb;
    for (let k = 0; k <= 4; k++) { // the two back walls
        const z = za + (k / 4) * (zb - za);
        line([backX, ya, z], [backX, yb, z]); line([xa, backY, z], [xb, backY, z]);
    }
    line([backX, backY, za], [backX, backY, zb]);
    // labels on the front edges of the floor, z up the back corner
    const frontY = backY === ya ? yb : ya, frontX = backX === xa ? xb : xa;
    const fx = fmtXOf(axis, xa, xb, false), fy = axis.yfmt === "freq" ? fmtHz : fmtNum;
    ctx.textAlign = "center";
    for (let k = 0; k <= 4; k += 2) {
        const x = xa + (k / 4) * (xb - xa), p = P(x, frontY, za);
        ctx.fillText(fx(x), p[0], p[1] + 14);
        const y = ya + (k / 4) * (yb - ya), q = P(frontX, y, za);
        ctx.fillText(fy(y), q[0] + (q[0] > x0 + w / 2 ? 18 : -18), q[1] + 12);
        const z = za + (k / 4) * (zb - za), t = P(backX, backY, z);
        ctx.fillText(fmtNum(z), t[0] + (t[0] > x0 + w / 2 ? 22 : -22), t[1] + 4);
    }
    if (axis.ylabel) { const q = P(frontX, (ya + yb) / 2, za); ctx.fillText(axis.ylabel, q[0] + (q[0] > x0 + w / 2 ? 40 : -40), q[1] + 26); }
    if (axis.surface) drawSurface(ctx, axis.surface, P);
    // bands lie on the floor
    for (const b of axis.bands || []) {
        const lo = Math.max(b.lo, xa), hi = Math.min(b.hi, xb), yl = b.ylo ?? ya, yh = b.yhi ?? yb;
        if (hi <= lo) continue;
        const pts = [[lo, yl], [hi, yl], [hi, yh], [lo, yh]].map(([x, y]) => P(x, y, za));
        ctx.globalAlpha = b.alpha ?? 0.15; ctx.fillStyle = b.color;
        ctx.beginPath(); pts.forEach((p, k) => (k ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]))); ctx.closePath(); ctx.fill();
        ctx.globalAlpha = 1;
    }
    for (const s of axis.traces || []) {
        const n = s.y.length;
        ctx.strokeStyle = ctx.fillStyle = s.color; ctx.globalAlpha = s.alpha ?? 1; ctx.lineWidth = s.width ?? 1.5;
        const z = (k) => (s.z ? s.z[k] : za);
        if (s.kind === "scatter") {
            for (let k = 0; k < n; k++) { const p = P(traceX(s, k, axis), s.y[k], z(k)); ctx.fillRect(p[0] - 1, p[1] - 1, 2, 2); }
        } else {
            ctx.beginPath();
            for (let k = 0; k < n; k++) { const p = P(traceX(s, k, axis), s.y[k], z(k)); if (k) ctx.lineTo(p[0], p[1]); else ctx.moveTo(p[0], p[1]); }
            ctx.stroke();
        }
        ctx.globalAlpha = 1;
    }
    ctx.fillStyle = TEXT; ctx.textAlign = "left";
    ctx.fillText("drag to turn", ox + 6, oy + H - 6);
}

// a height field as a surface of quads colored by height, drawn back to front so the near ones cover the far ones
function drawSurface(ctx, sf, P) {
    const rows = sf.rows, cols = sf.cols, b = sf.bytes;
    if (!b || rows < 2 || cols < 2) return;
    const [xa, xb] = P.r.x, [ya, yb] = P.r.y, [za, zb] = P.r.z;
    const pts = new Float32Array(rows * cols * 2);
    for (let r = 0; r < rows; r++) {
        const y = ya + (r / (rows - 1)) * (yb - ya);
        for (let c = 0; c < cols; c++) {
            const p = P(xa + (c / (cols - 1)) * (xb - xa), y, za + (b[r * cols + c] / 255) * (zb - za));
            pts[(r * cols + c) * 2] = p[0]; pts[(r * cols + c) * 2 + 1] = p[1];
        }
    }
    const lut = lutFor(sf.cmap), css = new Array(256);
    for (let v = 0; v < 256; v++) { const c = lut[v]; css[v] = `rgb(${c & 255},${(c >> 8) & 255},${(c >> 16) & 255})`; }
    const rowsBack = P.depth(0, yb, 0) > P.depth(0, ya, 0), colsBack = P.depth(xb, 0, 0) > P.depth(xa, 0, 0);
    const order = (n, back) => (back ? [...Array(n - 1).keys()].reverse() : [...Array(n - 1).keys()]);
    const rOrder = order(rows, rowsBack), cOrder = order(cols, colsBack);
    ctx.lineWidth = 0.6;
    for (const r of rOrder) {
        for (const c of cOrder) {
            const k = [r * cols + c, r * cols + c + 1, (r + 1) * cols + c + 1, (r + 1) * cols + c];
            const v = Math.max(b[k[0]], b[k[1]], b[k[2]], b[k[3]]);
            ctx.fillStyle = ctx.strokeStyle = css[v]; // the edge in the same color hides the seams between quads
            ctx.beginPath();
            ctx.moveTo(pts[k[0] * 2], pts[k[0] * 2 + 1]);
            for (let q = 1; q < 4; q++) ctx.lineTo(pts[k[q] * 2], pts[k[q] * 2 + 1]);
            ctx.closePath(); ctx.fill(); ctx.stroke();
        }
    }
}

// shaded x spans (channels), or boxes when they have a y span (`yOf` null: no levels, y spans are ignored), under the traces
function drawBands(ctx, axis, xOf, yOf, x0, y0, w, h) {
    ctx.save();
    ctx.beginPath(); ctx.rect(x0, y0, w, h); ctx.clip();
    ctx.textAlign = "left";
    for (const b of axis.bands || []) {
        const a = Math.max(xOf(b.lo), x0), z = Math.min(xOf(b.hi), x0 + w);
        const boxed = yOf && (b.ylo != null || b.yhi != null);
        const top = boxed && b.yhi != null ? Math.max(yOf(b.yhi), y0) : y0;
        const btm = boxed && b.ylo != null ? Math.min(yOf(b.ylo), y0 + h) : y0 + h;
        if (z <= a || btm <= top) continue;
        ctx.globalAlpha = b.alpha ?? 0.15;
        ctx.fillStyle = b.color;
        ctx.fillRect(a, top, z - a, btm - top);
        ctx.globalAlpha = 1;
        if (b.edit || boxed) { // a band the mouse can move / resize, or a box: show its edges
            ctx.strokeStyle = b.color; ctx.globalAlpha = 0.7; ctx.lineWidth = 1;
            if (boxed) ctx.strokeRect(a, top, z - a, btm - top);
            else { ctx.beginPath(); ctx.moveTo(a, top); ctx.lineTo(a, btm); ctx.moveTo(z, top); ctx.lineTo(z, btm); ctx.stroke(); }
            ctx.globalAlpha = 1;
        }
        if (b.label) { ctx.fillStyle = b.color; ctx.fillText(b.label, a + 3, btm - 5); }
    }
    ctx.restore();
}

// markers: a triangle on the point with its label, a vertical line, or a dashed level line (not on an image without levels)
function drawMarkers(ctx, axis, xOf, yOf, x0, y0, w, h) {
    ctx.save();
    ctx.beginPath(); ctx.rect(x0, y0, w, h); ctx.clip();
    ctx.lineWidth = 1;
    ctx.textAlign = "left";
    // labels step out of each other's way: one that would overlap an earlier one moves a line up (down at the top edge)
    const placed = [];
    const label = (text, x, y, step) => {
        const wd = ctx.measureText(text).width, ht = 12;
        let yy = y;
        for (let k = 0; k < 6; k++) {
            const hit = placed.some((r) => x < r.x + r.w + 2 && r.x < x + wd + 2 && yy - ht < r.y && r.y - ht < yy);
            if (!hit) break;
            yy += step;
        }
        placed.push({x, y: yy, w: wd});
        ctx.fillText(text, x, yy);
    };
    for (const m of axis.markers || []) {
        ctx.strokeStyle = ctx.fillStyle = m.color;
        if (m.kind === "hline") {
            const y = yOf(m.y);
            if ((axis.image && axis.ymin == null) || y < y0 || y > y0 + h) continue;
            ctx.setLineDash([6, 3]);
            ctx.beginPath(); ctx.moveTo(x0, y); ctx.lineTo(x0 + w, y); ctx.stroke();
            ctx.setLineDash([]);
            if (m.label) { ctx.textAlign = "right"; ctx.fillText(m.label, x0 + w - 3, y - 3); ctx.textAlign = "left"; }
            continue;
        }
        const x = xOf(m.x);
        if (x < x0 || x > x0 + w) continue;
        if (m.kind === "vline") {
            ctx.beginPath(); ctx.moveTo(x, y0); ctx.lineTo(x, y0 + h); ctx.stroke();
            if (m.label) label(m.label, x + 3, y0 + 12, 13);
            continue;
        }
        const y = Math.min(Math.max(yOf(m.y), y0 + 26), y0 + h);
        ctx.beginPath(); ctx.moveTo(x, y - 2); ctx.lineTo(x - 5, y - 11); ctx.lineTo(x + 5, y - 11); ctx.closePath(); ctx.fill();
        if (m.label) label(m.label, Math.min(x + 6, x0 + w - 24), y - 13, y - 13 - 13 > y0 + 10 ? -13 : 13);
    }
    ctx.restore();
}

// the data is entirely above / below the y range
function drawOffscale(ctx, axis, x0, y0, w, h) {
    if (!axis.offscale) return;
    ctx.fillStyle = "#e6d84a";
    ctx.textAlign = "left";
    ctx.fillText(axis.offscale === "above" ? "▲ above range" : "▼ below range", x0 + 8, axis.offscale === "above" ? y0 + 16 : y0 + h - 8);
}

// --- inputs --- //
let seeking = false;
function bindInputs() {
    document.querySelectorAll("[data-set]").forEach((e) => {
        const key = e.dataset.set;
        e.addEventListener("change", () => set(key, e.value)); // Enter, leaving the field, a number's arrows
        if (e.tagName !== "SELECT") e.addEventListener("keydown", (ev) => { if (ev.key === "Enter") e.blur(); });
    });
    quantity($("in-fs"), "hz");
    quantity($("in-cf"), "hz");
    $("btn-start").onclick = () => cmd("start");
    $("btn-stop").onclick = () => cmd("stop");
    $("btn-reset").onclick = () => cmd("reset");
    $("btn-trigger").onclick = () => cmd("trigger");
    $("btn-report").onclick = () => { window.location = "/api/report"; };
    $("btn-prev").onclick = () => cmd("prev");
    $("btn-next").onclick = () => cmd("next");
    $("btn-add-plot").onclick = (ev) => { ev.stopPropagation(); toggleAddMenu(); };
    document.addEventListener("click", (ev) => {
        if (!$("add-menu").hidden && !ev.target.closest(".add-menu")) toggleAddMenu(false);
        if (!$("popup-menu").hidden && !ev.target.closest("#popup-menu")) closeMenu();
    });
    document.addEventListener("keydown", (ev) => {
        if (ev.key !== "Escape") return;
        if (!$("add-menu").hidden) toggleAddMenu(false);
        if (!$("popup-menu").hidden) closeMenu();
    });
    for (const name of ["controls", "inspector"]) {
        setPanel(name, !MOBILE.matches && store(`pyspecan.${name}`) !== "0");
        $(`btn-${name}`).onclick = () => setPanel(name, !panelOpen(name));
    }
    const layoutFile = $("in-layout");
    $("btn-layout-load").onclick = () => layoutFile.click();
    layoutFile.onchange = async () => {
        const file = layoutFile.files[0];
        layoutFile.value = ""; // picking the same file again still loads it
        if (file) plotOp("layout_load", {text: await file.text()});
    };
    const sld = $("sld-samp");
    sld.addEventListener("pointerdown", () => (seeking = true));
    sld.addEventListener("change", () => { seeking = false; set("samp", sld.value); });
    $("btn-more").onclick = (ev) => {
        ev.stopPropagation();
        const press = (id) => () => $(id).click();
        openMenu($("btn-more"), [[null, [["Reset", press("btn-reset")], ["Report", press("btn-report")], ["Trigger", press("btn-trigger")],
            ["Save layout", press("btn-layout-save")], ["Load layout", press("btn-layout-load")]]]]);
    };
    $("sheet-backdrop").onclick = () => { setPanel("controls", false); setPanel("inspector", false); };
    const smallScreen = () => { // the layout changes with the window (a phone turned, a window resized)
        document.querySelector(".pyspecan").classList.toggle("mobile", MOBILE.matches);
        if (MOBILE.matches) { setPanel("controls", false); setPanel("inspector", false); }
        else document.querySelector(".pyspecan").classList.remove("sheet-open");
        barSig = null;
        if (state) { layoutSig = ""; syncPlots(state); }
    };
    MOBILE.addEventListener("change", smallScreen);
    document.querySelector(".pyspecan").classList.toggle("mobile", MOBILE.matches);
    bindKeys();
    $("btn-keys").onclick = () => $("dlg-keys").showModal();
    $("btn-savebuffer").onclick = () => cmd("save_buffer");
    $("btn-autogain").onclick = $("btn-overload").onclick = () => set("radio:gain", "auto");
    $("btn-claim").onclick = () => cmd(state.radio.control === "controlling" ? "release" : "claim");
    $("btn-reconnect").onclick = () => cmd("reconnect");
    $("btn-measured").onclick = () => set("fs", "measured");
    $("btn-record").onclick = () => cmd($("btn-record").classList.contains("recording") ? "record_stop" : "record");
    $("sel-antenna").addEventListener("change", (e) => set("antenna", e.target.value));
    $("sel-radio").addEventListener("focus", loadRadios); // fresh when it is about to be used
    $("sel-radio").addEventListener("change", (e) => { if (e.target.value) set("device", e.target.value); });
    $("btn-open").onclick = () => openDialog(null);
    $("btn-dir-go").onclick = () => browse($("in-dir").value);
    $("in-dir").onkeydown = (ev) => { if (ev.key === "Enter") { ev.preventDefault(); browse($("in-dir").value); } };
}

// --- file picker --- //
async function browse(path) {
    const err = $("lbl-dir-error");
    err.textContent = "";
    const res = await fetch("/api/fs" + (path ? `?path=${encodeURIComponent(path)}` : ""));
    if (!res.ok) { err.textContent = (await res.json()).detail; return; }
    const d = await res.json();
    $("in-dir").value = d.path;
    const item = (label, cls, onclick) => el("li", {className: cls, textContent: label, onclick});
    const sep = d.path.includes("\\") ? "\\" : "/";
    const join = (n) => d.path.replace(/[\\/]$/, "") + sep + n;
    $("lst-files").replaceChildren(
        ...(d.parent ? [item("📁 ..", "dir", () => browse(d.parent))] : []),
        ...d.entries.map((e) => e.dir
            ? item(`📁 ${e.name}`, "dir", () => browse(join(e.name)))
            : item(`${e.name}  (${fmtSize(e.size)})`, "file", () => { set("path", join(e.name)); $("dlg-file").close(); })));
}

function fmtSize(n) {
    for (const [u, s] of [[1e9, "GB"], [1e6, "MB"], [1e3, "kB"]]) if (n >= u) return `${(n / u).toFixed(1)} ${s}`;
    return `${n} B`;
}

function openDialog(path) {
    $("dlg-file").showModal();
    browse(path);
}

document.addEventListener("DOMContentLoaded", () => {
    bindInputs();
    connect();
});
