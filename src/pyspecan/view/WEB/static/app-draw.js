"use strict";
// drawing: markers by the mouse, the canvases and the 3d axes: a classic script, loaded after the one before it (the page's scripts share one scope)

// --- mouse: draw, move and resize markers --- //
const EDGE_PX = 6, MIN_DRAG_PX = 6, MAX_HZ_DIGITS = 1, OVERVIEW_H = 4;
const hz_ = (v) => v.toFixed(MAX_HZ_DIGITS); // a plain number of Hz, the server parses it like "1.2M"

// zooming the x axis (wheel, pinch, shift-drag): only an axis with a range of its own, so the window keeps its place while data come
const zoomable = (axis) => axis.xmin != null && axis.xmax != null && !axis.xlog && !axis.square && axis.projection !== "3d";
// a plot with a "view" setting tells the server its frequency window: it draws the window in more detail, and linked plots follow
const sharesZoom = (id, axis) => axis.xfmt === "freq" && !!state.plots[id] && "view" in (state.plots[id].settings || {});
function setZoom(id, i, lo, hi) {
    const rt = runtime[id], g = rt.geom[i];
    if (!g || g.is3d || g.xlog) return;
    const full = g.fmax - g.fmin, span = Math.min(Math.max(hi - lo, full / 200000), full);
    rememberZoom(rt);
    if (span >= full * 0.999) delete rt.zoom[i];
    else { const start = Math.min(Math.max(lo, g.fmin), g.fmax - span); rt.zoom[i] = [start, start + span]; }
    zoomChanged(id, i);
}
// where the zoom was, for Backspace: one step for a run of wheel notches or a whole drag
function rememberZoom(rt) {
    const now = performance.now();
    if (now - (rt.zoomAt || -1e9) > 500) (rt.zoomBack ||= []).push({x: {...rt.zoom}, y: {...rt.yzoom}});
    if (rt.zoomBack && rt.zoomBack.length > 50) rt.zoomBack.shift();
    rt.zoomAt = now;
}
function zoomChanged(id, i, now = false) {
    const rt = runtime[id], axis = rt.frame && rt.frame.axes[i];
    if (axis && sharesZoom(id, axis)) {
        const z = rt.zoom[i];
        rt.viewWant = z ? `${z[0].toFixed(3)}:${z[1].toFixed(3)}` : "";
        if (now) { clearTimeout(rt.viewTimer); sendView(id); } // one act, not a gesture still going
        else if (!rt.viewTimer) rt.viewTimer = setTimeout(() => sendView(id), 120);
    }
    drawPlot(id);
}
function sendView(id) {
    const rt = runtime[id];
    if (!rt) return;
    rt.viewTimer = null;
    const value = rt.viewWant;
    if (value === (rt.viewSent ?? state.plots[id].settings.view)) return;
    (rt.viewEchoes ||= []).push(value);
    if (rt.viewEchoes.length > 30) rt.viewEchoes.shift();
    rt.viewSent = value;
    plotOp("set", {id, key: "view", value});
    const p = state.plots[id], range = value ? value.split(":").map(Number) : null;
    for (const other of (p.link && state.links[p.link]) || []) { // the linked plots follow now, not a round trip later
        const o = runtime[other];
        if (other === id || !o || !o.frame) continue;
        (o.viewEchoes ||= []).push(value);
        o.viewSent = value;
        o.frame.axes.forEach((axis, i) => {
            if (axis.xfmt !== "freq" || !zoomable(axis)) return;
            if (range) o.zoom[i] = [...range]; else delete o.zoom[i];
        });
        drawPlot(other);
    }
}
// the window the server has for this plot (set here, in a linked plot or in another browser), taken when it changes
function adoptView(id, rt) {
    const p = state.plots[id];
    if (!p || !p.settings || !("view" in p.settings) || !rt.frame) return;
    const v = p.settings.view;
    if (v === rt.viewSeen) return;
    const mine = (rt.viewEchoes || []).indexOf(v);
    rt.viewSeen = v;
    if (mine >= 0) { rt.viewEchoes.splice(0, mine + 1); return; } // our own, coming back
    if (rt.viewTimer) return;
    rt.viewSent = v;
    const range = v ? v.split(":").map(Number) : null;
    rt.frame.axes.forEach((axis, i) => {
        if (axis.xfmt !== "freq" || !zoomable(axis)) return;
        if (range && range.every(Number.isFinite)) rt.zoom[i] = range;
        else delete rt.zoom[i];
    });
}
function resetZoom(id) {
    const rt = runtime[id], shared = Object.keys(rt.zoom).map(Number);
    rememberZoom(rt);
    rt.zoom = {}; rt.yzoom = {};
    for (const i of shared) zoomChanged(id, i, true);
    drawPlot(id);
}
function zoomBack(id) {
    const rt = runtime[id], was = (rt.zoomBack || []).pop();
    if (!was) return false;
    const touched = new Set([...Object.keys(rt.zoom), ...Object.keys(was.x)].map(Number));
    rt.zoom = was.x; rt.yzoom = was.y; rt.zoomAt = -1e9;
    for (const i of touched) zoomChanged(id, i, true);
    drawPlot(id);
    return true;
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
    && !!state.plots[id] && (rt.tool === "select" || !!state.plots[id].markers);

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
        if (rt.pan) { // shift- or middle-drag along the axis, or the overview's window
            const [px] = pointerPos(rt, ev), pg = rt.pan.g, d = rt.pan.over ? ((px - rt.pan.px) / pg.w) * (pg.fmax - pg.fmin) : ((rt.pan.px - px) / pg.w) * (rt.pan.hi - rt.pan.lo);
            setZoom(id, rt.pan.i, rt.pan.lo + d, rt.pan.hi + d);
            return;
        }
        if (rt.box) { [rt.box.x1, rt.box.y1] = pointerPos(rt, ev); drawPlot(id); return; }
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
        const over = (rt.geom || []).findIndex((g) => g && g.overview && px >= g.x0 && px <= g.x0 + g.w && Math.abs(py - g.overview.y - OVERVIEW_H / 2) <= EDGE_PX);
        if (ev.button === 0 && over >= 0) {
            const g = rt.geom[over], half = (g.xmax - g.xmin) / 2, at = g.fmin + ((px - g.x0) / g.w) * (g.fmax - g.fmin);
            let [lo, hi] = [g.xmin, g.xmax];
            if (at < lo || at > hi) { [lo, hi] = [at - half, at + half]; setZoom(id, over, lo, hi); lo = rt.zoom[over] ? rt.zoom[over][0] : g.fmin; hi = lo + 2 * half; }
            rt.pan = {i: over, px, lo, hi, g: {...g}, over: true};
            canvas.setPointerCapture(ev.pointerId);
            ev.preventDefault();
            return;
        }
        const at = axisAt(rt, py);
        const panAxis = rt.geom[at];
        if ((ev.button === 1 || (ev.button === 0 && ev.shiftKey)) && panAxis && zoomable(rt.frame.axes[at])) {
            rt.pan = {i: at, px, lo: panAxis.xmin, hi: panAxis.xmax, g: {...panAxis}};
            canvas.setPointerCapture(ev.pointerId);
            ev.preventDefault();
            return;
        }
        if (ev.button !== 0) return;
        closeBandMenu();
        if (ev.altKey && panAxis && !panAxis.is3d && zoomable(rt.frame.axes[at])) { // a box: both axes at once
            rt.box = {i: at, x0: px, y0: py, x1: px, y1: py};
            canvas.setPointerCapture(ev.pointerId);
            ev.preventDefault();
            return;
        }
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
        if (rt.box) { const b = rt.box; rt.box = null; if (!cancel) boxZoom(id, b); drawPlot(id); return; }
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
        if (i >= 0 && (rt.zoom[i] || rt.yzoom[i])) { resetZoom(id); return; } // the whole axis again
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
        if (rt.tool === "select") {
            rt.drag = null;
            if (wide && d.moved) openBandMenu(id, d.i, lo, hi);
            return;
        }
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
    adoptView(id, rt);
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
        const known = rt.zoomFull[i], z = rt.zoom[i];
        if (z && !zoomable(axis)) delete rt.zoom[i];
        else if (z && known && (known[0] !== fmin || known[1] !== fmax) && (axis.xfmt !== "freq" || z[1] <= fmin || z[0] >= fmax)) delete rt.zoom[i]; // retuned away from it
        rt.zoomFull[i] = [fmin, fmax];
        const out = {view: view3d(rt, i, axis.camera), zoom: rt.zoom[i], yzoom: rt.yzoom[i]};
        drawAxis(ctx, withSelection(rt, dragged(rt, axis, i), i), rt.images[i], 0, i * ah, cw, ah, out);
        rt.geom[i] = out.geom;
    });
    if (rt.box) {
        const b = rt.box;
        ctx.strokeStyle = "#5cb85c"; ctx.lineWidth = 1; ctx.setLineDash([4, 3]);
        ctx.strokeRect(Math.min(b.x0, b.x1), Math.min(b.y0, b.y1), Math.abs(b.x1 - b.x0), Math.abs(b.y1 - b.y0));
        ctx.setLineDash([]);
    }
    if (rt.zoomBtn) rt.zoomBtn.hidden = !Object.keys(rt.zoom).length && !Object.keys(rt.yzoom).length;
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
    let [ymin, ymax] = isImage && axis.ymin == null ? [0, 1] : extent(axis, "y");
    const [fymin, fymax] = [ymin, ymax];
    if (out.yzoom && !isImage) [ymin, ymax] = out.yzoom;
    const xlog = !!axis.xlog && xmin > 0 && xmax > xmin;
    const lx0 = xlog ? Math.log10(xmin) : 0, lspan = xlog ? Math.log10(xmax) - lx0 : 1;
    const xOf = xlog ? (v) => x0 + ((Math.log10(v) - lx0) / lspan) * w : (v) => x0 + ((v - xmin) / (xmax - xmin)) * w;
    const yOf = (v) => y0 + (1 - (v - ymin) / (ymax - ymin)) * h;
    const fmtX = fmtXOf(axis, xmin, xmax, false);
    const fmtY = axis.yfmt === "log10" ? fmtLog10 : axis.yfmt === "freq" ? fmtHz : axis.yfmt === "logfreq" ? (v) => fmtHz(10 ** v) : fmtNum;
    const labelY = !isImage || axis.ymin != null; // a scrolling image has no y values to label
    out.geom = {x0, y0, w, h, xmin, xmax, ymin, ymax, isImage, xlog, fmin, fmax, fymin, fymax};

    ctx.font = "12px sans-serif";
    ctx.lineWidth = 1;
    ctx.fillStyle = TEXT;
    // labels outside the plot area now, the division lines over the data after it (drawGrid)
    // label every division that has room: an end label hangs inwards, so its neighbour needs half as much again
    const widest = Math.max(ctx.measureText(fmtX(xmin)).width, ctx.measureText(fmtX(xmax)).width);
    const ystep = labelStep(h / DIVS, 20), xstep = labelStep(w / DIVS, Math.max(40, 1.5 * widest + 10));
    const span = isImage && axis.ymin == null ? axis.image.span : null; // a scrolling image's rows as time back from the newest
    if (labelY || span) for (let i = 0; i <= DIVS; i += ystep) {
        ctx.textAlign = "right";
        ctx.fillText(span ? fmtTime((i / DIVS) * span, span) : fmtY(ymax - (i / DIVS) * (ymax - ymin)), x0 - 6, y0 + (i / DIVS) * h + 4);
    }
    if (axis.ylabel && ctx.measureText(axis.ylabel).width <= h) { // up the left edge, what the axis shows
        ctx.save();
        ctx.translate(ox + 11, y0 + h / 2);
        ctx.rotate(-Math.PI / 2);
        ctx.textAlign = "center";
        ctx.fillStyle = "#888";
        ctx.fillText(axis.ylabel, 0, 0);
        ctx.restore();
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
        const times = (fmax - fmin) / (xmax - xmin);
        ctx.fillText(`${times < 10 ? times.toFixed(1) : Math.round(times)}× zoom`, x0 + w - 6, y0 + 14);
        // the overview: the whole axis above the plot, the window on it (drag it to move the window)
        const oy0 = y0 - OVERVIEW_H - 2, ow = Math.max(((xmax - xmin) / (fmax - fmin)) * w, 6);
        const ox0 = x0 + Math.min(((xmin - fmin) / (fmax - fmin)) * w, w - ow);
        ctx.fillStyle = "rgba(255,255,255,0.08)";
        ctx.fillRect(x0, oy0, w, OVERVIEW_H);
        ctx.fillStyle = "rgba(92,184,92,0.75)";
        ctx.fillRect(ox0, oy0, ow, OVERVIEW_H);
        out.geom.overview = {y: oy0};
    }

    if (isImage) {
        if (image) {
            ctx.imageSmoothingEnabled = false;
            const [ia, iz] = axis.image.x || [fmin, fmax]; // what of the axis the image covers
            const a = Math.max(xmin, ia), z = Math.min(xmax, iz);
            if (z > a) {
                const cols = image.canvas.width, sx = ((a - ia) / (iz - ia)) * cols, sw = ((z - a) / (iz - ia)) * cols;
                ctx.drawImage(image.canvas, sx, 0, Math.max(sw, 1e-3), image.canvas.height, xOf(a), y0, xOf(z) - xOf(a), h);
            }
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

// an image's level scale (as a color mapping): a histogram of the levels the image holds, each bar in the color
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
    // an axis seen end on (a camera looking along it) has no room: its labels would be on top of each other
    const seen = (a, b) => { const p = P(...a), q = P(...b); return Math.hypot(q[0] - p[0], q[1] - p[1]) > 40; };
    const xSeen = seen([xa, frontY, za], [xb, frontY, za]), ySeen = seen([frontX, ya, za], [frontX, yb, za]), zSeen = seen([backX, backY, za], [backX, backY, zb]);
    for (let k = 0; k <= 4; k += 2) {
        const x = xa + (k / 4) * (xb - xa), p = P(x, frontY, za);
        if (xSeen) ctx.fillText(fx(x), p[0], p[1] + 14);
        const y = ya + (k / 4) * (yb - ya), q = P(frontX, y, za);
        if (ySeen) ctx.fillText(fy(y), q[0] + (q[0] > x0 + w / 2 ? 18 : -18), q[1] + 12);
        const z = za + (k / 4) * (zb - za), t = P(backX, backY, z);
        if (zSeen) ctx.fillText(fmtNum(z), t[0] + (t[0] > x0 + w / 2 ? 22 : -22), t[1] + 4);
    }
    if (axis.ylabel && ySeen) { const q = P(frontX, (ya + yb) / 2, za); ctx.fillText(axis.ylabel, q[0] + (q[0] > x0 + w / 2 ? 40 : -40), q[1] + 26); }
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
    const placed = []; // labels, so one over another moves up a line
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
        if (b.label) {
            const wd = ctx.measureText(b.label).width, lx = a + 3;
            let ly = btm - 5;
            for (let k = 0; k < 6 && placed.some((r) => lx < r.x + r.w + 2 && r.x < lx + wd + 2 && Math.abs(r.y - ly) < 12); k++) ly -= 12;
            placed.push({x: lx, y: ly, w: wd});
            ctx.fillStyle = b.color; ctx.fillText(b.label, lx, ly);
        }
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

// --- a selected band: the menu that asks what to do with it, and the selection the plots share --- //
function boxZoom(id, b) {
    const rt = runtime[id], g = rt.geom[b.i], axis = rt.frame.axes[b.i];
    const cx = (v) => Math.min(Math.max(v, g.x0), g.x0 + g.w), cy = (v) => Math.min(Math.max(v, g.y0), g.y0 + g.h);
    if (Math.abs(cx(b.x1) - cx(b.x0)) < MIN_DRAG_PX) return;
    const xs = [dataX(g, cx(b.x0)), dataX(g, cx(b.x1))].sort((a, z) => a - z);
    setZoom(id, b.i, xs[0], xs[1]);
    if (!axis.image && Math.abs(cy(b.y1) - cy(b.y0)) >= MIN_DRAG_PX) // levels too, where the axis is lines
        rt.yzoom[b.i] = [dataY(g, cy(b.y0)), dataY(g, cy(b.y1))].sort((a, z) => a - z);
}
// a setting's frequency ("433.9M", "1.2e6") in Hz, NaN for blank
function hzOf(text) {
    const m = /^\s*([-+]?[\d.]+(?:e[-+]?\d+)?)\s*([kKMG]?)\s*(?:hz)?\s*$/i.exec(String(text ?? ""));
    return m ? Number(m[1]) * ({k: 1e3, m: 1e6, g: 1e9}[m[2].toLowerCase()] || 1) : NaN;
}
const canSelect = () => !!(state && state.globals && "dsp_freq" in state.globals.settings); // (not without rpps)
function selection() {
    const s = state && state.globals && state.globals.settings;
    const f = s ? hzOf(s.dsp_freq) : NaN, bw = s ? hzOf(s.dsp_bw) : NaN;
    return Number.isFinite(f) && bw > 0 ? [f - bw / 2, f + bw / 2] : null;
}
let bandMenu = null; // {id, i, lo, hi, root}
function closeBandMenu() {
    if (!bandMenu) return;
    const {id, root} = bandMenu;
    bandMenu = null;
    root.remove();
    if (runtime[id]) drawPlot(id);
}
function withSelection(rt, axis, i) {
    if (axis.xfmt !== "freq" || axis.projection === "3d") return axis;
    const extra = [], sel = selection();
    if (bandMenu && bandMenu.id === rt.id && bandMenu.i === i) extra.push({lo: bandMenu.lo, hi: bandMenu.hi, color: "#5cb85c", alpha: 0.18, label: ""});
    if (sel) extra.push({lo: sel[0], hi: sel[1], color: "#4dd0e1", alpha: 0.08, label: "selection"});
    return extra.length ? {...axis, bands: [...(axis.bands || []), ...extra]} : axis;
}
function selectBand(lo, hi) {
    set("dsp_freq", hz_((lo + hi) / 2));
    set("dsp_bw", hz_(hi - lo));
}
const ANALYZE = ["Power Meter", "Zero Span", "Analog Demod", "Constellation", "Waveform ID", "Cepstrum"]; // the plots that take the selection
function openBandMenu(id, i, lo, hi) {
    closeBandMenu();
    const rt = runtime[id], g = rt.geom[i], p = state.plots[id];
    const root = el("div", {className: "band-menu", role: "dialog"});
    root.setAttribute("aria-label", "selected band");
    const row = el("div", {className: "band-menu-row"});
    const act = (label, title, fn) => el("button", {textContent: label, title, onclick: () => { closeBandMenu(); fn(); }});
    const pick = (label, title, entries) => {
        const sel = el("select", {title}, new Option(label, ""), ...entries.map(([text]) => new Option(text, text)));
        sel.onchange = () => { const e = entries.find(([text]) => text === sel.value); closeBandMenu(); if (e) e[1](); };
        return sel;
    };
    row.append(act("Zoom", "show only this band", () => setZoom(id, i, lo, hi)));
    if (p.markers) {
        const mark = (kind, params) => () => plotOp("marker_add", {id, kind, params: {freq: hz_((lo + hi) / 2), ...params}});
        row.append(pick("Measure", "add a measurement of this band", [
            ["Channel power", mark("channel", {bw: hz_(hi - lo)})],
            ["ACPR", mark("acpr", {bw: hz_(hi - lo)})],
            ["Occupied bandwidth", mark("obw", {span: hz_(hi - lo)})],
        ]));
    }
    const plots = ANALYZE.filter((n) => (state.plot_types || []).includes(n));
    if (canSelect()) row.append(pick("Analyze", "select this band and add a plot of it", plots.map((n) => [n, () => {
        selectBand(lo, hi);
        plotOp("add", {name: n, target: id, where: "below"});
    }])));
    if (canSelect()) row.append(act("Select", "make this the band that plots without one of their own use", () => selectBand(lo, hi)));
    if (selection()) row.append(act("Deselect", "clear the selected band", () => { set("dsp_freq", ""); set("dsp_bw", ""); }));
    if (!$("in-cf").disabled && state.ready !== false && state.max_samp === undefined)
        row.append(act("Tune here", "center the radio on this band", () => set("cf", hz_((lo + hi) / 2))));
    root.append(el("div", {className: "band-menu-title", textContent: `${fmtHzFull(lo)} – ${fmtHzFull(hi)}  ·  ${fmtHz(hi - lo)}`}), row);
    document.querySelector(".pyspecan").append(root); // inside it: the page's colors and controls
    bandMenu = {id, i, lo, hi, root};
    const r = rt.canvas.getBoundingClientRect();
    const mid = r.left + (pixX(g, lo) + pixX(g, hi)) / 2, w = root.offsetWidth;
    root.style.left = Math.max(4, Math.min(mid - w / 2, window.innerWidth - w - 4)) + "px";
    root.style.top = Math.max(4, Math.min(r.top + g.y0 + 24, window.innerHeight - root.offsetHeight - 4)) + "px";
    drawPlot(id);
}
document.addEventListener("pointerdown", (ev) => {
    if (bandMenu && !bandMenu.root.contains(ev.target) && !ev.target.closest("canvas")) closeBandMenu();
}, true);
document.addEventListener("keydown", (ev) => {
    if (bandMenu && ev.key === "Escape") { ev.stopPropagation(); closeBandMenu(); }
}, true);
