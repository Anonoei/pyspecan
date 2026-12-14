"use strict";
// the inputs, the file picker and start up: a classic script, loaded after the one before it (the page's scripts share one scope)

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
    quantity($("in-sweep"), "time");
    quantity($("in-show"), "time");
    $("in-cf").addEventListener("change", () => rememberCf($("in-cf").value));
    $("sel-band").addEventListener("change", (e) => pickBand(e.target.value));
    fillBands();
    restoreSections();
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
        openMenu($("btn-more"), [[null, [["Save / recall…", () => openPresets($("btn-more"))], ["Reset", press("btn-reset")], ["Report", press("btn-report")], ["Trigger", press("btn-trigger")],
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
    $("btn-setup").onclick = () => showSetup();
    $("btn-presets").onclick = (ev) => { ev.stopPropagation(); openPresets($("btn-presets")); };
    $("btn-sweep-auto").onclick = () => set("sweep", state.sweep_auto ? String(state.sweep) : "auto");
    $("btn-autocouple").onclick = () => plotOp("autocouple", {id: selected || undefined});
    $("btn-autotune").onclick = () => plotOp("autotune", {id: selected || undefined});
    $("btn-savebuffer").onclick = () => cmd("save_buffer");
    $("btn-autogain").onclick = $("btn-overload").onclick = () => set("radio:gain", "auto");
    $("btn-autoclip").onclick = () => set("radio:gain", "auto-clip");
    $("btn-claim").onclick = () => cmd("release");
    $("btn-take").onclick = () => cmd("claim");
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
