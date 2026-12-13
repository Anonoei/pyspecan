"use strict";
// the plots on the page: boxes, the small screen, tabs, drag and drop and the menus: a classic script, loaded after the one before it (the page's scripts share one scope)

// --- plots: the shown tab's split tree, each plot in a box with a compact header --- //
const MIN_PANE = 140; // [px] a pane is not dragged smaller than this
let selected = null;  // the plot the inspector shows
let maxId = null;     // a plot filling its tab (client only)
const MOBILE = matchMedia("(max-width: 760px), (pointer: coarse) and (max-height: 500px), (pointer: coarse) and (max-width: 900px)"); // a phone, or a narrow window: one plot at a time, the panels as sheets from the bottom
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
    tail.ondragenter = (ev) => { if (dragId || dragType) ev.preventDefault(); }; // only a cancelled dragenter makes it the drop target
    tail.ondragover = (ev) => { if (!dragId && !dragType) return; ev.preventDefault(); clearDrop(); tail.classList.add("drop-end"); };
    tail.ondragleave = () => tail.classList.remove("drop-end");
    tail.ondrop = (ev) => {
        ev.preventDefault();
        const id = dragId, type = dragType;
        clearDrop();
        if (type) { addPending = true; plotOp("add", {name: type, where: "end", tab: state.active}); } else plotOp("move", {id, where: "end", tab: state.active});
    };
    const body = maxId ? plotBox(maxId, s.plots[maxId])
        : tab.root == null ? el("div", {className: "empty-tab muted", textContent: "This tab is empty: “+ Add plot” puts a plot here, or drag a plot type from “+ Add plot” onto it"})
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
let dragType = null; // a plot type dragged out of the + Add plot menu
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
    const accepts = () => dragType || (dragId && dragId !== id);
    container.ondragenter = (ev) => { if (accepts()) ev.preventDefault(); };
    container.ondragover = (ev) => {
        if (!accepts()) return;
        ev.preventDefault();
        ev.dataTransfer.dropEffect = "move";
        const zone = zoneAt(container, ev);
        if (!container.classList.contains(`drop-${zone}`)) { clearDrop(); container.classList.add(`drop-${zone}`); }
    };
    container.ondragleave = (ev) => { if (!container.contains(ev.relatedTarget)) clearDrop(); };
    container.ondrop = (ev) => {
        if (!accepts()) return;
        ev.preventDefault();
        const moving = dragId, type = dragType, where = zoneAt(container, ev);
        clearDrop();
        if (type) { addPending = true; plotOp("add", {name: type, target: id, where}); } else plotOp("move", {id: moving, target: id, where});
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
    rt.readoutKey = rt.tableShape = null;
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
            onclick: (ev) => { ev.stopPropagation(); closeMenu(); fn(); }}))]).slice(1)); // no separator on top
    // (the click stops here: an item that opens another menu has replaced this button, which would count as a click outside)
    menu.hidden = false;
    const r = anchor.getBoundingClientRect(), m = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(4, Math.min(r.right - m.width, innerWidth - m.width - 4))}px`;
    menu.style.top = `${r.bottom + m.height + 4 > innerHeight ? Math.max(4, r.top - m.height - 2) : r.bottom + 2}px`;
    const first = menu.querySelector(".menu-item");
    if (first) first.focus({preventScroll: true});
}
