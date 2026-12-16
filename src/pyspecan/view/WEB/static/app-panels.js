"use strict";
// the side panels: presets, the inspector, Measure, Trigger, the measurement bar, Setup and links: a classic script, loaded after the one before it (the page's scripts share one scope)

// --- presets: the whole setup under a name (save and recall, "Preset" back to how it started) --- //
function openPresets(anchor) {
    const names = (state && state.presets) || [], factory = (state && state.factory_presets) || [], filled = (state && state.registers) || [];
    const op = (kind, extra) => plotOp(kind, extra);
    const slots = Array.from({length: 10}, (_, i) => i + 1);
    openMenu(anchor, [
        [null, [["Preset (back to how it started)", () => plotOp("preset_default", {})],
            ["Save setup as…", () => { const n = prompt("Name for this setup"); if (n) op("preset_save", {name: n.trim()}); }]]],
        ["Factory layouts", factory.map((n) => [n, () => op("preset_load", {name: n})])],
        ...(names.length ? [["Recall", names.map((n) => [n, () => op("preset_load", {name: n})])],
            ["Delete", names.map((n) => [n, () => confirm(`Delete the setup ${n}?`) && op("preset_del", {name: n}), "danger"])]] : []),
        ...(filled.length ? [["Recall register", filled.map((n) => [`Register ${n}`, () => op("register_load", {n})])]] : []),
        ["Save to register", slots.map((n) => [`Register ${n}${filled.includes(n) ? " (replace)" : ""}`, () => op("register_save", {n})])]]);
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
        buildTrigger(null, null);
        buildMeasure(null, null);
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
    buildTrigger(id, p);
    buildMeasure(id, p);
    updatePlotControls(id, p);
    if (p.marker_kinds) updateMarkers(id, p);
}

// what dragging on empty space draws, a click draws a point. Existing markers are always draggable. The list is the
// server's (state.drag_tools, plots/drag.py)
function toolMenu(id) {
    const sel = el("select", {id: `tool-${id}`, title: "what dragging over the plot draws (existing markers can always be moved and resized)"},
        new Option("a band, then ask", "select"), ...state.drag_tools.map((t) => new Option(t === "off" ? "nothing" : t, t)));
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
            el("div", {className: "mk-title"}, el("b", {textContent: m.id}), el("span", {className: "muted", textContent: m.kind}),
                el("button", {textContent: "✕", title: "remove marker", className: "icon", onclick: () => plotOp("marker_del", {id, marker: m.id})})),
            ...(actions.length ? [el("div", {className: "mk-actions"}, ...actions)] : []),
            ...fields, ...(m.kind === "limit" ? [limitTable(id, m)] : []));
    }));
}


// a limit line's points as a table: frequency and level rows, a step is the same frequency twice
function limitTable(id, m) {
    const rows = String(m.params.points || "").split(",").map((t) => t.trim()).filter(Boolean).map((t) => t.split(":").map((x) => x.trim()));
    const body = el("tbody");
    const send_ = () => {
        const pts = [...body.querySelectorAll("tr")].map((tr) => [...tr.querySelectorAll("input")].map((i) => i.value.trim())).filter(([f, l]) => f && l);
        plotOp("marker_set", {id, marker: m.id, key: "points", value: pts.map(([f, l]) => `${f}:${l}`).join(", ")});
    };
    const row = (f = "", l = "") => {
        const fi = el("input", {value: f, placeholder: "Hz", size: 8, "aria-label": "frequency", onchange: send_});
        const li = el("input", {value: l, placeholder: "level", size: 6, "aria-label": "level", onchange: send_});
        const tr = el("tr", {}, el("td", {}, fi), el("td", {}, li),
            el("td", {}, el("button", {type: "button", className: "icon", textContent: "✕", title: "remove the point", onclick: () => { tr.remove(); send_(); }})));
        return tr;
    };
    body.replaceChildren(...rows.map(([f, l]) => row(f, l)));
    return el("details", {className: "limit-points", open: rows.length > 0},
        el("summary", {textContent: `Line points (${rows.length})`, title: "the limit as freq:level points, tested between the first and the last"}),
        el("table", {className: "trace-table"}, body),
        el("button", {type: "button", textContent: "+ point", onclick: () => body.appendChild(row())}));
}

// --- one-touch measurements (a Measure key): each adds its marker to the selected plot, set up for what is on screen --- //
const MEASURES = [["Channel power", "channel", "power in a band"], ["Occupied bandwidth", "obw", "the band holding 99% of the power"],
    ["Adjacent channel power", "acpr", "power in the channels beside one"], ["Emission mask", "sem", "the spectrum against a mask, pass or fail"],
    ["Harmonics / THD", "harmonics", "the harmonics of a fundamental and their distortion"], ["Third order intercept", "toi", "two tones and their products"],
    ["Noise density", "noise", "noise power per hertz"], ["Spurs", "spurs", "the spurious signals"], ["Peak table", "peaks", "the strongest peaks"],
    ["Limit line", "limit", "a level the trace must stay under, pass or fail"]];
function buildMeasure(id, p) {
    const kinds = p && p.marker_kinds ? MEASURES.filter(([, k]) => k in p.marker_kinds) : [];
    $("sec-measure").hidden = !kinds.length;
    const beepBox = el("input", {type: "checkbox", id: "chk-beep", checked: store("pyspecan.beep") === "1", onchange: (ev) => store("pyspecan.beep", ev.target.checked ? "1" : "0")});
    $("measure-body").replaceChildren(...(kinds.length ? [el("div", {className: "btn-col"}, ...kinds.map(([label, kind, help]) =>
        el("button", {type: "button", textContent: label, title: help, id: `meas-${kind}`, onclick: () => plotOp("marker_add", {id, kind})}))),
        ...("limit" in p.marker_kinds ? [el("label", {className: "inline-check", title: "a beep when a limit starts to fail (the message and the tab title always say)"}, beepBox, " Beep when a limit fails")] : [])] : []));
}

// --- the trigger of the selected plot, in the side panel with the rest of how the signal is captured --- //
function buildTrigger(id, p) {
    const fields = p ? p.fields.filter((f) => f.group === "Trigger") : [];
    $("sec-trigger").hidden = !fields.length;
    if (!fields.length) { $("trigger-body").replaceChildren(); return; }
    $("trigger-title").textContent = `Trigger · ${p.name} ${id}`;
    const adv = fields.filter((f) => f.advanced);
    $("trigger-body").replaceChildren(...fields.filter((f) => !f.advanced).map((f) => buildField(id, f, p)),
        ...(adv.length ? [section(`${id}:Trigger:adv`, "Expert", false, adv.map((f) => buildField(id, f, p)), "advanced")] : []));
}

// go to a control: open the sections around it, then focus it
// a control the present settings don't use: greyed and off, with the reason (and not hidden: it is there for when they do)
function notApplicable(input, na, reason, keepOff = false) {
    const row = input.closest(".control-group, .opt-row") || input.parentElement; // a field in a table has its cell
    row.classList.toggle("na", na);
    if (na) input.disabled = true; else if (!keepOff) input.disabled = false; // a radio control is switched by its own pass
    row.title = na ? reason : "";
}
function focusControl(target) {
    const e = typeof target === "string" ? $(target) : target;
    if (!e) return;
    const panel = e.closest("#controls, #inspector"); // closed (always on a small screen): opened, or the click does nothing
    if (panel) setPanel(panel.id === "inspector" ? "inspector" : "controls", true);
    for (let d = e.closest("details"); d; d = d.parentElement && d.parentElement.closest("details")) d.open = true;
    if (e.hidden) e.hidden = false;
    e.scrollIntoView({block: "nearest"});
    if (e.matches("input, select, button")) e.focus();
}

// --- the measurement bar: what is being measured, always in view; a click goes to the control that sets it --- //
let measSig = "";
function measChips(s) {
    const p = selected && s.plots[selected];
    const set_ = p ? p.settings : {};
    const frame = selected && runtime[selected] ? runtime[selected].frame : null;
    const read = (k) => { const r = frame && (frame.readout || []).find(([name]) => name === k); return r ? r[1] : null; };
    const chips = [["Center", s.cf, "in-cf", "the center frequency"], ["Span", s.fs, "in-fs", "the band shown: the sample rate"]];
    if (p && "rbw" in set_) chips.push(["RBW", read("RBW") || (set_.rbw === "auto" && /Bin ([^,]+)/.exec(s.derived || "")?.[1]) || String(set_.rbw), `f-${selected}-rbw`, "the resolution bandwidth the plot measures with", set_.rbw !== "auto" ? "man" : ""]);
    if (p && "vbw" in set_) chips.push(["VBW", String(set_.vbw), `f-${selected}-vbw`, "the video bandwidth: smoothing across bins", set_.vbw !== "auto" ? "man" : ""]);
    chips.push(["Sweep", `${s.sweep} ms`, "in-sweep", "the time one block covers", s.sweep_auto ? "auto" : ""], ["FFT", `${s.nfft}`, "in-nfft", "points of the FFT"]);
    if (p && "ref_level" in set_) chips.push(["Ref", `${set_.ref_level} ${set_.unit || ""}`.trim(), `f-${selected}-ref_level`, "the reference level at the top of the plot", set_.ref_level !== "auto" ? "man" : ""]);
    const limits = read("Limits");
    if (limits) chips.push(["Limits", limits, `addmk-${selected}`, "every limit marker of the plot together: pass or fail", limits === "FAIL" ? "fail" : ""]);
    if (p && "trig_mode" in set_) chips.push(["Trigger", String(set_.trig_mode), `f-${selected}-trig_mode`, "how the plot is triggered"]);
    if (s.radio && lastGainDb != null) chips.push(["Gain", `${lastGainDb.toFixed(0)} dB`, "seg-gain", "the radio's gain"]);
    if (s.radio) { const a = (s.radio.antennas || []).find((x) => x.selected); if (a) chips.push(["Ant", a.port, "sel-antenna", "the receive antenna"]); }
    return chips;
}
function updateMeasBar(s) {
    const bar = $("measbar");
    const chips = measChips(s);
    const sig = JSON.stringify(chips);
    bar.hidden = !s.ready;
    if (sig === measSig) return;
    measSig = sig;
    bar.replaceChildren(...chips.map(([name, value, target, title, tag]) => {
        const b = el("button", {type: "button", className: "meas", title: `${title}: click to change${tag === "man" ? " (set by hand, not auto)" : ""}`, onclick: () => focusControl(target)},
            el("span", {className: "meas-name", textContent: name}), el("span", {className: `meas-value ${tag === "fail" ? "ro-warn" : ""}`, textContent: value}),
            ...(tag === "man" ? [el("span", {className: "meas-man", textContent: "man"})] : []));
        return b;
    }));
}

// --- Setup: the signal chain from input to display, each block says what it is set to and goes to where to change it --- //
const SETUP_TARGETS = {source: "sec-source", radio: "sec-radio", tuning: "sec-tuning", trigger: "sec-trigger", analysis: "inspector", display: "btn-add-plot"};
function showSetup() {
    renderSetup();
    $("dlg-setup").showModal();
}
// each block says what it is set to and can be changed in place (an overview): a click on its name goes to its settings
function renderSetup() {
    const chain = $("setup-chain");
    const send_ = (e, value) => {
        if (e.scope === "plot") plotOp("set", {id: e.pid, key: e.key, value});
        else set(e.scope === "radio" ? `radio:${e.key}` : e.key, value);
    };
    chain.replaceChildren(...(state.setup || []).flatMap(({name, lines, brief, target, title, edit}, i) => [
        ...(i ? [el("span", {className: "chain-arrow", textContent: "→", "aria-hidden": "true"})] : []),
        el("div", {className: "chain-block", title: `${title}: click the name to go to its settings`},
            el("b", {textContent: name, role: "button", tabIndex: 0, onclick: () => { $("dlg-setup").close(); setTimeout(() => { const to = $(SETUP_TARGETS[target]); focusControl(to && !to.hidden ? to : "inspector"); }, 0); }}),
            ...(brief || lines).filter(Boolean).map((l) => el("span", {textContent: l})),
            ...(edit || []).map((e) => {
                const input = e.kind === "select" ? el("select", {}, ...e.options.map((o) => new Option(o, o))) : el("input", {size: 8});
                input.dataset.edit = `${e.scope}:${e.pid || ""}:${e.key}`;
                input.value = e.value;
                input.setAttribute("aria-label", e.label);
                input.onchange = () => send_(e, input.value);
                if (e.kind !== "select") input.onkeydown = (ev) => { if (ev.key === "Enter") { ev.preventDefault(); input.blur(); } };
                return el("label", {className: "chain-edit"}, el("span", {className: "muted", textContent: e.label}), input);
            })),
    ]));
}
// the dialog stays open while a value changes: the shown values follow the server, but not the one being typed
function refreshSetup() {
    if (!$("dlg-setup").open) return;
    const sig = JSON.stringify((state.setup || []).map((b) => [b.name, b.lines, (b.edit || []).map((e) => [e.key, e.pid, e.options])]));
    if (sig !== refreshSetup.sig) { refreshSetup.sig = sig; if (!$("setup-chain").contains(document.activeElement)) renderSetup(); return; }
    for (const b of state.setup || []) for (const e of b.edit || []) {
        const input = document.querySelector(`#setup-chain [data-edit="${CSS.escape(`${e.scope}:${e.pid || ""}:${e.key}`)}"]`);
        if (input && input !== document.activeElement) input.value = e.value;
    }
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

// settings grouped into collapsible sections, rarely used ones folded under "Expert"
function buildSections(id, p) {
    const groups = {};
    for (const f of p.fields) (groups[f.group] ||= []).push(f);
    return Object.entries(groups).filter(([name]) => name !== "Trigger").map(([name, fields]) => { // Trigger is in the side panel
        const table = name === "Trace" && p.trace_colors ? buildTraceTable(id, p) : null; // the trace modes in one table
        const basic = fields.filter((f) => !f.advanced && !(table && (/^t\d+_mode$/.test(f.key) || f.key === "marker_trace"))), adv = fields.filter((f) => f.advanced);
        const children = [...(table ? [table] : []), ...basic.map((f) => buildField(id, f, p))];
        if (adv.length) children.push(section(`${id}:${name}:adv`, "Expert", false, adv.map((f) => buildField(id, f, p)), "advanced"));
        return section(`${id}:${name}`, name, true, children);
    });
}

// the traces of a spectrum plot as an analyzer shows them: a row each with its color, mode and whether markers read it
function buildTraceTable(id, p) {
    const modes = p.fields.find((f) => f.key === "t1_mode").options;
    const rows = p.trace_colors.map((color, k) => {
        const n = k + 1, key = `t${n}_mode`;
        const mode = fieldInput(`f-${id}-${key}`, {key, kind: "select", options: modes, label: `Trace ${n}`}, (v) => plotOp("set", {id, key, value: v}));
        const select = mode.querySelector("select");
        const marker = el("input", {type: "radio", name: `mt-${id}`, id: `f-${id}-marker_trace-${n}`, title: `markers and measurements read trace ${n}`,
            onchange: () => plotOp("set", {id, key: "marker_trace", value: String(n)})});
        const restart = el("button", {type: "button", className: "icon", textContent: "↻", title: `start trace ${n} over (its hold or average begins again)`,
            onclick: () => plotOp("trace_restart", {id, trace: n})});
        return el("tr", {}, el("td", {}, el("span", {className: "trace-swatch", style: `background:${color}`})), el("td", {textContent: `Trace ${n}`}),
            el("td", {}, select), el("td", {title: "the trace markers read"}, marker), el("td", {}, restart));
    });
    return el("table", {className: "trace-table", id: `traces-${id}`},
        el("thead", {}, el("tr", {}, el("th"), el("th"), el("th", {textContent: "Mode"}), el("th", {textContent: "Markers", title: "the trace markers and measurements read"}), el("th"))),
        el("tbody", {}, ...rows));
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
const UNIT_KEYS = {hz: [["Hz", ""], ["k", "k"], ["M", "M"], ["G", "G"]], time: [["µs", "us"], ["ms", "ms"], ["s", "s"]]}; // ("m" alone is minutes in Sweep and Show time)
let unitBar = null, unitInput = null, unitWatch = null;
// the keys belong to the box that has the focus: a box that was rebuilt under them (the panels redraw as the radio changes) or
// left some other way never says it lost the focus, so while they are up the focus is looked at
function hideUnitBar() {
    if (unitBar) unitBar.hidden = true;
    unitInput = null;
    if (unitWatch) { clearInterval(unitWatch); unitWatch = null; }
}
function showUnitBar(input, unit) {
    unitInput = input;
    if (!unitWatch) unitWatch = setInterval(() => { if (!unitInput || !unitInput.isConnected || document.activeElement !== unitInput) hideUnitBar(); }, 200);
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
    input.addEventListener("blur", () => setTimeout(() => { if (unitInput === input && document.activeElement !== input) hideUnitBar(); }, 150));
    input.addEventListener("keydown", (ev) => {
        if ((ev.key === "ArrowUp" || ev.key === "ArrowDown") && stepQuantity(input, ev.key === "ArrowUp" ? 1 : -1, ev)) ev.preventDefault();
    });
    input.addEventListener("wheel", (ev) => {
        if (document.activeElement === input && stepQuantity(input, ev.deltaY < 0 ? 1 : -1, ev)) ev.preventDefault();
    }, {passive: false});
    input.title = (input.title ? input.title + ". " : "") + (unit === "hz" ? "Units: k, M, G (100M, 2.4 GHz)" : "Units: us, ms, s (10us, 2 ms)") + ". Arrows or the wheel step it.";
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
    const name = el("div", {className: "opt-name"}, label);
    const extra = [];
    if (f.help) { // what it does, readable without a hover (a phone): a ? that opens the sentence under the row
        label.title = f.help;
        const doc = el("div", {className: "opt-doc muted", textContent: f.help, hidden: true});
        name.append(el("button", {type: "button", className: "opt-help", textContent: "?", title: "what this does", "aria-label": `what ${f.label} does`,
            onclick: () => { doc.hidden = !doc.hidden; }}));
        extra.push(doc);
    }
    if (f.auto && f.kind === "text") { // Auto / Manual: on = the plot chooses, off = the value typed
        const btn = el("button", {type: "button", className: "auto-btn", textContent: "Auto", id: `${inputId}-auto`,
            onclick: () => {
                if (input.value.trim().toLowerCase() === "auto") {
                    if (input.dataset.last) send_(input.dataset.last); else { input.value = ""; input.focus(); }
                } else send_("auto");
            }});
        return el("div", {className: "control-group has-auto"}, name, input, btn, ...extra);
    }
    return el("div", {className: "control-group"}, name, input, ...extra);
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
    if (p.trace_colors) for (let n = 1; n <= p.trace_colors.length; n++) {
        const r = $(`f-${id}-marker_trace-${n}`);
        if (r) r.checked = String(p.settings.marker_trace) === String(n);
    }
    for (const f of p.fields) {
        const input = $(`f-${id}-${f.key}`);
        if (!input) continue;
        setValue(input, p.settings[f.key]);
        const auto = $(`f-${id}-${f.key}-auto`);
        if (auto) {
            const on = String(p.settings[f.key]).toLowerCase() === "auto";
            if (!on) input.dataset.last = p.settings[f.key];
            auto.classList.toggle("on", on);
            auto.setAttribute("aria-pressed", on);
            auto.title = on ? "chosen by pyspecan: click to set by hand" : "set by hand: click for auto";
        }
        fieldNote(input, (p.notes || {})[f.key]);
        notApplicable(input, !!(p.inactive || {})[f.key], (p.inactive || {})[f.key]); // greyed, with the reason, when the mode does not use it
    }
}

function applyFrame(data) {
    applyStatus(data.status);
    for (const [id, frame] of Object.entries(data.plots)) {
        // a plot not on the page (the others while one fills a small screen) keeps its latest frame for when it is shown
        const rt = runtime[id] || (state && state.plots[id] ? (runtime[id] = newRuntime(id)) : null);
        if (!rt) continue;
        rt.frame = frame;
        for (const axis of frame.axes) if (axis.surface) axis.surface.bytes = axis.surface.data; // a 3d surface's heights
        if (!rt.container) { // its box is built when it is shown, from this frame
            frame.axes.forEach((axis, i) => { if (axis.image) applyImage(rt, i, axis.image); });
            continue;
        }
        const pt = $(`ptime-${id}`);
        const name = state && state.plots[id] ? state.plots[id].name : "";
        if (pt) pt.textContent = `${frame.title && frame.title !== name ? frame.title + "  " : ""}${(frame.ptime * 1000).toFixed(1)} ms`;
        frame.axes.forEach((axis, i) => {
            if (axis.image) applyImage(rt, i, axis.image);
        });
        applyReadout(rt, frame.readout || []);
        if (id === selected && state) updateMeasBar(state); // the RBW it measured with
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
    const hide = () => { rt.table.hidden = true; rt.table.replaceChildren(); rt.tableRows = {}; rt.tableShape = null; };
    if (!table || !table.rows.length) return hide();
    const groups = [];
    for (const r of table.rows) {
        if (r.id || !groups.length) groups.push({id: r.id, rows: []});
        groups[groups.length - 1].rows.push(r);
    }
    // a marker just removed leaves at once, not with the plot's next frame (a sweep's is seconds away)
    if (p && p.markers) for (let i = groups.length - 1; i >= 0; i--) if (groups[i].id && !marks.has(groups[i].id)) groups.splice(i, 1);
    if (!groups.length) return hide();
    const most = {};
    for (const g of groups) most[g.id] = Math.max(g.rows.length, (rt.tableRows || {})[g.id] || 0);
    rt.tableRows = most;
    const lines = groups.flatMap((g) => [...g.rows.map((r) => ({r, cont: !r.id})),
        ...Array.from({length: most[g.id] - g.rows.length}, () => ({r: null, cont: true}))]);
    // the values change every frame, the rows and their ✕ seldom: rebuilding a row under the pointer between the press and the
    // release of a click loses the click, so only a change of shape rebuilds and the values are written into the cells
    const shape = JSON.stringify([table.columns, lines.map((l) => [l.r ? l.r.id : null, l.cont]), [...marks]]);
    if (rt.tableShape !== shape) {
        rt.tableShape = shape;
        rt.table.hidden = false;
        const id = rt.id;
        const del = (r) => el("td", {className: "mk-del"}, ...(r && r.id && marks.has(r.id)
            ? [el("button", {className: "icon", textContent: "✕", title: `remove marker ${r.id}`,
                onclick: () => plotOp("marker_del", {id, marker: r.id})})] : []));
        const rows = lines.map((l) => el("tr", {className: l.cont ? "cont" : ""}, del(l.r), ...table.columns.map(() => el("td", {textContent: " "}))));
        rt.table.replaceChildren(el("table", {},
            el("thead", {}, el("tr", {}, el("th"), ...table.columns.map((c) => el("th", {textContent: c})))),
            el("tbody", {}, ...rows)));
    }
    const trs = rt.table.querySelectorAll("tbody > tr");
    lines.forEach((l, i) => {
        const tds = trs[i].querySelectorAll("td");
        table.columns.forEach((_, c) => {
            const text = l.r ? l.r.cells[c] : " ";
            if (tds[c + 1].textContent !== text) tds[c + 1].textContent = text;
        });
    });
}

// the measurement table under the plot, rebuilt only when it changed
// a limit that starts to fail is said where you look: a message, the tab's title, and a beep when asked for (Measure)
const limitFails = new Set();
const baseTitle = document.title;
function limitVerdict(rt, rows) {
    const now = (rows.find(([k]) => k === "Limits") || [])[1];
    if (now === rt.limit) return;
    const was = rt.limit;
    rt.limit = now;
    for (const f of [...limitFails]) if (!state.plots[f]) limitFails.delete(f);
    if (now === "FAIL") limitFails.add(rt.id); else limitFails.delete(rt.id);
    document.title = limitFails.size ? `FAIL · ${baseTitle}` : baseTitle;
    if (now === "FAIL" && was === "PASS") {
        showMessage(`Limit FAIL on ${rt.id}`, true);
        if (store("pyspecan.beep") === "1") beep();
    }
}
function beep() {
    try {
        const ctx = beep.ctx ||= new (window.AudioContext || window.webkitAudioContext)();
        const osc = ctx.createOscillator(), gain = ctx.createGain();
        osc.frequency.value = 880;
        gain.gain.value = 0.15;
        osc.connect(gain).connect(ctx.destination);
        osc.start();
        osc.stop(ctx.currentTime + 0.18);
    } catch (e) { /* no audio: the message says it */ }
}

function applyReadout(rt, rows) {
    limitVerdict(rt, rows);
    const key = JSON.stringify(rows);
    if (rt.readoutKey === key) return;
    rt.readoutKey = key;
    rt.readout.hidden = !rows.length;
    rt.readout.replaceChildren(...rows.map(([k, v]) =>
        el("span", {className: "ro-item"}, el("span", {className: "muted", textContent: k + " "}), el("span", {textContent: v, className: v === "OVERLOAD" || v === "FAIL" ? "ro-warn" : ""}))));
}

// images arrive either whole, or as the newest rows of a scrolling history (newest on top)
const MAX_COLS = 4096;
function applyImage(rt, i, im) {
    let bytes = im.data, w = im.cols;
    const n = im.rows_in, h = im.scroll ? im.rows : n;
    if (w > MAX_COLS) { // a canvas this wide draws nothing (and costs a fortune): the strongest of each few columns
        const k = Math.ceil(w / MAX_COLS), pw = Math.ceil(w / k), pooled = new Uint8Array(pw * n);
        for (let r = 0; r < n; r++) for (let c = 0; c < w; c++) {
            const to = r * pw + Math.floor(c / k), v = bytes[r * w + c];
            if (v > pooled[to]) pooled[to] = v;
        }
        bytes = pooled;
        w = pw;
    }
    let st = rt.images[i];
    if (!st || st.w !== w || st.h !== h || (im.scroll && im.clear)) {
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        st = rt.images[i] = {w, h, buf: new Uint8Array(w * h), canvas};
    }
    const buf = st.buf;
    if (!im.scroll) buf.set(bytes);
    else if (n) {
        if (st.partial) buf.copyWithin(0, w); // the stand-in row goes, what is under it moves up to meet the new ones
        if (n >= h) {
            for (let r = 0; r < h; r++) buf.set(bytes.subarray((n - 1 - r) * w, (n - r) * w), r * w);
        } else {
            buf.copyWithin(n * w, 0, (h - n) * w); // scroll down
            for (let r = 0; r < n; r++) buf.set(bytes.subarray((n - 1 - r) * w, (n - r) * w), r * w);
        }
        st.partial = im.partial;
    }
    const lut = lutFor(im.cmap);
    const data = new ImageData(w, h);
    const px = new Uint32Array(data.data.buffer);
    for (let k = 0; k < buf.length; k++) px[k] = lut[buf[k]];
    st.canvas.getContext("2d").putImageData(data, 0, 0);
}
