"use strict";
// the page: the connection, the state shown in the DOM, exports, the plot picker and the sections: one of the page's scripts, loaded in the order index.html lists them (they share one scope)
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
const sectionOpen = {}; // "plot id:section" -> open, sections start open and "Expert" folds closed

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
// a frequency axis' labels: more decimals than fmtHz's three where a tenth of the axis needs them, so a deep zoom's don't repeat
function fmtHzOn(xmin, xmax) {
    const top = Math.max(Math.abs(xmin), Math.abs(xmax)), unit = SI.find(([scale]) => top >= scale);
    const [scale, suffix] = unit || [1, ""];
    const digits = Math.ceil(-Math.log10((xmax - xmin) / 10 / scale));
    if (!(digits > 3) || !Number.isFinite(digits)) return fmtHz;
    return (v) => (v / scale).toFixed(Math.min(digits, 9)) + suffix;
}
const fmtXOf = (axis, xmin, xmax, full) => axis.xfmt === "freq" ? (full ? fmtHzFull : fmtHzOn(xmin, xmax))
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
    else if (msg.type === "error") { showMessage(msg.data, true); showFieldError(msg.data); }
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

// what a setting was asked for against what it got (the server's `notes`), under the setting
function fieldNote(input, text) {
    const row = input && input.closest(".control-group, .opt-row");
    if (!row) return;
    let n = row.querySelector(":scope > .field-note");
    if (!text) { if (n) n.remove(); return; }
    if (!n) { n = el("div", {className: "field-note"}); row.appendChild(n); }
    n.textContent = text;
}

const newRuntime = (id) => ({id, frame: null, images: {}, tool: "select", zoom: {}, yzoom: {}, zoomFull: {}});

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
            item.draggable = true; // drag a type onto the layout: it docks where it is dropped, as a plot's own header does
            item.ondragstart = (ev) => {
                dragType = n;
                ev.dataTransfer.setData("text/plain", n);
                ev.dataTransfer.effectAllowed = "copy";
                setTimeout(() => { toggleAddMenu(false); document.body.classList.add("dragging-any"); });
            };
            item.ondragend = () => { dragType = null; document.body.classList.remove("dragging-any"); clearDrop(); };
            return item;
        }))));
    showAbout(null);
}

function toggleAddMenu(open) {
    const menu = $("add-menu");
    menu.hidden = open === undefined ? !menu.hidden : !open;
    if (!menu.hidden) { // a small screen's list covers the width: under the button, wherever the toolbar's rows put it
        const under = $("btn-add-plot").getBoundingClientRect().bottom + 4;
        menu.style.top = MOBILE.matches ? `${under}px` : "";
        menu.style.maxHeight = MOBILE.matches ? `calc(100dvh - ${under + 8}px)` : "";
    }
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
    if (typeof refreshSetup === "function") refreshSetup();
    buildAddMenu(s);
    setValue($("in-fs"), s.fs);
    setValue($("in-cf"), s.cf);
    $("btn-sweep-auto").classList.toggle("on", !!s.sweep_auto);
    $("btn-sweep-auto").setAttribute("aria-pressed", !!s.sweep_auto);
    fieldNote($("in-cf"), (s.notes || {}).cf);
    fieldNote($("in-fs"), (s.notes || {}).fs);
    setValue($("in-nfft"), s.nfft_exp);
    setValue($("in-sweep"), +(+s.sweep).toPrecision(4)); // what fits beside the Auto button
    setValue($("in-overlap"), s.overlap);
    setValue($("in-show"), s.show);
    setValue($("in-note"), s.record_note);
    $("lbl-block").textContent = s.block_size;
    $("lbl-derived").textContent = s.derived || "";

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
    updateMeasBar(s);
}

// --- sections: open or folded as the user left them (in the browser), with the less used ones folded to begin with --- //
const LATER = new Set(["g:Calibration", "g:Cursor", "g:Analysis"]); // they apply to every plot and rarely change
let sectionSaved = {};
try { sectionSaved = JSON.parse(localStorage.getItem("pyspecan.sections") || "{}"); } catch { sectionSaved = {}; }
const sectionNow = {};
function restoreSections(root = document) {
    root.querySelectorAll("details[data-key]").forEach((d) => {
        const k = d.dataset.key;
        if (k in sectionSaved) d.open = sectionSaved[k];
        sectionNow[k] = d.open;
    });
}
document.addEventListener("toggle", (ev) => { // toggle does not bubble: caught on the way down
    const d = ev.target;
    if (!(d instanceof HTMLDetailsElement) || !d.dataset.key || sectionNow[d.dataset.key] === d.open) return;
    sectionNow[d.dataset.key] = sectionSaved[d.dataset.key] = d.open;
    try { localStorage.setItem("pyspecan.sections", JSON.stringify(sectionSaved)); } catch { /* private mode: not kept */ }
}, true);
