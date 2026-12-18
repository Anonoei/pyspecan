"use strict";
// the source side: frequencies and bands, the shared calibration settings and the radio: a classic script, loaded after the one before it (the page's scripts share one scope)

// --- jump to a frequency: bands, the ones used lately, ones saved here (all kept in the browser) --- //
const BANDS = [["FM broadcast", "98M"], ["Air band", "127M"], ["NOAA weather", "162.475M"], ["70 cm ISM", "433.92M"], ["868 MHz SRD", "868M"],
               ["915 MHz ISM", "915M"], ["ADS-B", "1090M"], ["GPS L1", "1575.42M"], ["Wi-Fi 2.4 GHz ch 6", "2437M"]];
const loadList = (key) => { try { return JSON.parse(localStorage.getItem(key) || "[]"); } catch { return []; } };
const saveList = (key, v) => { try { localStorage.setItem(key, JSON.stringify(v)); } catch { /* not kept */ } };
function fillBands() {
    const group = (label, items) => items.length ? [el("optgroup", {label}, ...items.map(([text, value]) => new Option(text, value)))] : [];
    $("sel-band").replaceChildren(new Option("Choose…", ""),
        ...group("Used lately", loadList("pyspecan.recent_cf").map((v) => [v, v])),
        ...group("Saved", loadList("pyspecan.saved_cf")),
        ...group("Bands", BANDS.map(([name, v]) => [`${name} (${v})`, v])),
        new Option("★ Save this frequency…", "__save"));
}
function rememberCf(value) {
    value = String(value).trim();
    if (!value) return;
    saveList("pyspecan.recent_cf", [value, ...loadList("pyspecan.recent_cf").filter((v) => v !== value)].slice(0, 6));
    fillBands();
}
function pickBand(value) {
    $("sel-band").value = "";
    if (value === "__save") {
        const here = $("in-cf").value;
        const name = prompt("Name for " + here, here);
        if (name) { saveList("pyspecan.saved_cf", [...loadList("pyspecan.saved_cf").filter(([, v]) => v !== here), [name, here]]); fillBands(); }
    } else if (value) {
        set("cf", value);
        rememberCf(value);
    }
}

// a value the server refuses is marked on the field that was just changed, with the reason under it, not only in the status line
let lastEdited = null, lastEditedAt = 0;
function clearFieldError(input) {
    if (!input || !input.classList || !input.classList.contains("invalid")) return;
    input.classList.remove("invalid");
    input.removeAttribute("aria-invalid");
    if (input._error) { input._error.remove(); input._error = null; }
}
function showFieldError(text) {
    const input = lastEdited;
    if (!input || !input.isConnected || performance.now() - lastEditedAt > 4000 || input.type === "checkbox") return;
    clearFieldError(input);
    input.classList.add("invalid");
    input.setAttribute("aria-invalid", "true");
    const row = input.closest(".opt-row, .control-group") || input;
    input._error = el("div", {className: "field-error", textContent: text, role: "alert"});
    row.insertAdjacentElement("afterend", input._error);
}
document.addEventListener("change", (ev) => { lastEdited = ev.target; lastEditedAt = performance.now(); clearFieldError(ev.target); }, true);
document.addEventListener("input", (ev) => clearFieldError(ev.target), true);

// --- settings every plot shares (calibration), under the source settings --- //
let globalsSig = null;
function applyGlobals(g) {
    if (!g) return;
    const sig = JSON.stringify(g.fields);
    if (sig !== globalsSig) {
        globalsSig = sig;
        const groups = {};
        for (const f of g.fields) (groups[f.group] ||= []).push(f);
        const field = (f) => fieldInput(`g-${f.key}`, f, (v) => set(f.key, v));
        const fold = (key, title, children, advanced = false) => {
            const d = el("details", {className: "section" + (advanced ? " advanced" : ""), open: !advanced && !LATER.has(key)}, el("summary", {textContent: title}), ...children);
            d.dataset.key = key;
            return d;
        };
        $("globals").replaceChildren(el("h4", {className: "panel-heading", textContent: "All plots", title: "settings every plot shares"}),
            ...Object.entries(groups).map(([name, fields]) => {
                const adv = fields.filter((f) => f.advanced);
                return fold(`g:${name}`, name, [...fields.filter((f) => !f.advanced).map(field),
                    ...(adv.length ? [fold(`g:${name}:adv`, "Expert", adv.map(field), true)] : [])]);
            }));
        restoreSections($("globals"));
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
        "0": () => { if (selected && runtime[selected]) resetZoom(selected); },
        "Backspace": () => { if (selected && runtime[selected]) zoomBack(selected); },
        m: () => selected && plotOp("marker_add", {id: selected, kind: "peak", params: {}}),
        g: () => state.radio && state.radio.control !== "watching" && set("radio:gain", "auto"),
        s: () => setPanel("controls", !panelOpen("controls")), i: () => setPanel("inspector", !panelOpen("inspector")),
        o: () => showSetup(),
        t: () => plotOp("autotune", {id: selected || undefined}),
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
    const watching = r.control === "watching";
    const status = [{none: "Choose a radio above", local: "On the pyspecan server", controlling: "Controlling it", watching: "Watching"}[r.control]];
    if (r.inverted) status.push("spectrum mirrored, corrected");
    if (r.hardware_text) status.push(r.hardware_text);
    $("lbl-radio").textContent = status.join(" · ");
    $("banner-watch").hidden = !watching; // said once, with the way out, instead of every field greyed with no reason
    $("btn-claim").hidden = r.control !== "controlling"; // Claim has nothing to do on a radio here, and Take control is in the banner
    for (const id of ["in-fs", "in-cf", "sel-band", "btn-autogain", "btn-autoclip"]) $(id).disabled = watching; // it can be looked at, not told what to do
    const ants = r.antennas || [];
    $("grp-antenna").hidden = !ants.length;
    const asel = $("sel-antenna");
    fillSelect(asel, ants.map((a) => a.port), (port) => ants.find((a) => a.port === port).label);
    const cur = ants.find((a) => a.selected);
    asel.value = cur ? cur.port : "";
    asel.disabled = watching;
    applyRadioOptions(r.options || [], watching);
    const sel = $("sel-radio");
    if (!radioList.length) sel.replaceChildren(new Option(r.device, ""));
}
// the radio's own controls (gain and its stages, the filter, reference error, clock, DC correction...): the rows are what the
// radio says it has, built again only when that changes, else their values follow the radio (not the one being typed in).
// The server says where each belongs (`group`) and whether it is for the experienced (`advanced`, folded away).
let radioOptsSig = "";
function applyRadioOptions(opts, watching) {
    const sig = JSON.stringify(opts.map((o) => [o.key, o.kind, o.choices, o.label, o.group, o.advanced]));
    if (sig !== radioOptsSig) {
        radioOptsSig = sig;
        buildRadioOptions(opts);
    }
    const find = (key) => document.querySelector(`#controls [data-opt="${CSS.escape(key)}"]`);
    for (const o of opts) {
        const input = find(o.key);
        if (!input) continue;
        if (input.classList.contains("seg")) { // the gain mode: one pressed button
            input.querySelectorAll("button").forEach((b) => { b.setAttribute("aria-pressed", String(b.dataset.value === o.value)); b.disabled = watching; });
            continue;
        }
        const fixed = !!o.inactive; // another control's mode does not use it (the gain stages in a tracking mode): the server says so
        input.disabled = (watching && o.key !== "dc") || fixed; // DC correction is done here, on what arrives: a viewer can have it too
        input.closest(".opt-row").classList.toggle("fixed", fixed);
        input.closest(".opt-row").title = o.inactive || "";
        fieldNote(input, o.note);
        const slider = document.querySelector(`#controls [data-opt-slider="${CSS.escape(o.key)}"]`);
        if (slider) { slider.disabled = input.disabled; if (slider !== document.activeElement && o.value != null) slider.value = o.value; }
        if (input === document.activeElement) continue;
        if (o.kind === "bool") input.checked = !!o.value;
        else input.value = o.value == null ? "" : (o.kind === "number" && typeof o.value === "number" ? +o.value.toFixed(4) : o.value);
        const range = o.min != null && o.max != null ? `${o.min} to ${o.max}${o.unit ? " " + o.unit : ""}` : "";
        input.title = [o.doc, range].filter(Boolean).join(": ");
    }
}
const GAIN_MODES = {
    manual: ["Manual", "you set the gain"],
    track: ["Track", "keeps the gain at the least with about the best SNR as the signal changes"],
    "track-clip": ["Track (safe)", "keeps the gain at the highest that doesn't clip as the signal changes"],
    agc: ["AGC", "the radio's own gain control"],
};
// the rows of the groups: a heading over each group when there are several, the groups in the order a radio is set up
const GROUP_ORDER = ["Tuning", "Gain", "Clock", "DDC", "Corrections", "Radio"];
function groupedRows(opts, quiet = []) {
    const groups = GROUP_ORDER.map((name) => [name, opts.filter((o) => (o.group || "Radio") === name)]).filter(([, rows]) => rows.length);
    return groups.map(([name, rows]) => el("section", {className: "opt-group"},
        ...(groups.length > 1 && !quiet.includes(name) ? [el("h4", {textContent: name})] : []),
        ...rows.map(radioRow)));
}
function buildRadioOptions(opts) {
    const mode = opts.find((o) => o.key === "gain_mode");
    const rest = opts.filter((o) => o !== mode);
    const tuning = rest.filter((o) => o.group === "Tuning");
    const gain = rest.filter((o) => o.group === "Gain" && !o.advanced);
    const others = rest.filter((o) => o.group !== "Tuning" && !(o.group === "Gain" && !o.advanced));
    const seg = $("seg-gain");
    seg.hidden = !mode;
    seg.dataset.opt = "gain_mode";
    seg.replaceChildren(...(mode ? mode.choices.map((c) => {
        const [text, title] = GAIN_MODES[c] || [c, ""];
        const b = el("button", {type: "button", className: "seg-btn", textContent: text, title, onclick: () => set("radio:gain_mode", c)});
        b.dataset.value = c;
        return b;
    }) : []));
    $("gain-basic").replaceChildren(...gain.map(radioRow));
    $("tuning-basic").replaceChildren(...tuning.filter((o) => !o.advanced).map(radioRow));
    $("tuning-adv-body").replaceChildren(...tuning.filter((o) => o.advanced).map(radioRow));
    $("tuning-adv").hidden = !tuning.some((o) => o.advanced);
    $("radio-basic").replaceChildren(...groupedRows(others.filter((o) => !o.advanced)));
    $("radio-adv-body").replaceChildren(...groupedRows(others.filter((o) => o.advanced)));
    $("radio-adv").hidden = !others.some((o) => o.advanced);
}
// a row: the name (and a ? for what it does) on the left, the control on the right in one column, a gain stage's slider under both
function radioRow(o) {
    const send = (value) => set("radio:" + o.key, value);
    let input;
    let slider = null;
    if (o.kind === "bool") input = el("input", {type: "checkbox", onchange: (e) => send(e.target.checked)});
    else if (o.kind === "choice") input = el("select", {onchange: (e) => send(e.target.value)}, ...o.choices.map((c) => new Option(c, c)));
    else {
        input = el("input", {spellcheck: false, onchange: (e) => { if (slider) slider.value = e.target.value; send(e.target.value); }});
        if (o.key.startsWith("gain:") && o.min != null && o.max != null) { // a gain stage: a slider, its number beside the name
            slider = el("input", {type: "range", min: o.min, max: o.max, step: o.step || 1, className: "opt-slider",
                                  oninput: (e) => { input.value = e.target.value; }, onchange: (e) => send(e.target.value)});
            slider.dataset.optSlider = o.key;
        }
    }
    input.dataset.opt = o.key;
    input.classList.add("opt-input");
    if (o.key === "bandwidth" || o.key === "lo_offset") quantity(input, "hz");
    let text = o.label + (o.unit && o.kind === "number" ? ` (${o.unit})` : "");
    if (o.group === "DDC") text = text === "DDC" ? "Enabled" : text.replace(/^DDC /, "").replace(/^./, (c) => c.toUpperCase()); // under its heading
    const name = el("div", {className: "opt-name"}, el("label", {textContent: text, title: o.doc || ""}));
    const row = el("div", {className: "opt-row" + (slider ? " has-slider" : "")}, name, input, ...(slider ? [slider] : []));
    if (o.doc) {
        // what it does, readable without a hover (a phone): a ? that opens the sentence under the row
        const doc = el("div", {className: "opt-doc muted", textContent: o.doc, hidden: true});
        name.append(el("button", {className: "opt-help", textContent: "?", title: "what this does", "aria-label": `what ${o.label} does`, onclick: () => { doc.hidden = !doc.hidden; }}));
        row.append(doc);
    }
    return row;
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
    if (r.radios_seen !== undefined && r.radios_seen !== lastRadios) { // a radio or a server came, went or changed: the list is asked for, once
        const first = lastRadios === null;
        lastRadios = r.radios_seen;
        if (!first) loadRadios();
    }
    if (r.gain_db != null) lastGainDb = r.gain_db;
    $("health").replaceChildren(...healthChips(r));
    if (r.recording) parts.push(`Recording ${r.recording.seconds.toFixed(1)} s to ${r.recording.path}`);
    else if (r.record_error) parts.push(r.record_error);
    $("lbl-radio-live").textContent = parts.join(" · ");
    $("btn-record").textContent = r.recording ? "Stop recording" : "Record";
    $("btn-record").classList.toggle("recording", !!r.recording);
}
// the radio's state as chips in one row, a problem in color: what was spread over the status line, the live line and the badge
let lastGainDb = null;
function healthChips(r) {
    const chip = (text, level, title = "") => el("span", {className: `chip ${level}`, textContent: text, title});
    const chips = [];
    if (lastGainDb != null) chips.push(chip(`Gain ${lastGainDb.toFixed(0)} dB`, "", "the gain the radio is set to"));
    if (r.unlocked) chips.push(chip("Not locked", "bad", r.unlocked));
    chips.push(r.dropped ? chip(`${r.dropped.toLocaleString()} lost`, "warn", "samples the radio could not deliver in time") : chip("None lost", "ok", "no samples lost since playback began"));
    if (r.rate_warning) chips.push(chip("Rate too high", "warn", r.rate_warning));
    if (r.lag > 0.1) chips.push(chip(`${Math.round(r.lag * 1000)} ms behind`, "warn", "how far behind the radio the display is"));
    return chips;
}
let lastRadios = null; // the sink's count of changes to the servers on the network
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
