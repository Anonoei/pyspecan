"""Text the views share: what a number or a file is called wherever it is shown (the JS page has its own copies, see
`app-*.js`, for what it draws itself)"""

def fmt_log10(v: float) -> str:
    """A y value holding log10 of the quantity as the quantity: -3 -> 1e-3"""
    m, e = f"{10.0 ** v:.0e}".split("e")
    return f"{m}e{int(e)}"

def export_filename(plot_name: str, what: str, ext: str) -> str:
    """What an export of plot `plot_name` is saved as (`what`: csv, table, json, png; `ext` has no dot):
    pyspecan-psd.csv, pyspecan-psd-table.csv"""
    stem = "".join(ch if ch.isalnum() else "-" for ch in plot_name.lower()).strip("-")
    return f"pyspecan-{stem}{'-' + what if what in ('table', 'limits') else ''}.{ext}"

def about_text(name: str, a: dict) -> str:
    """What a plot does as plain text (a tooltip, the console's about): its category, Data, Shows, Use, Cost.
    `a` is Plot.about()"""
    lines = [f"{name} ({a['category']})"]
    if a["data"]:
        lines.append(f"Data: {a['data']}")
    if a["shows"]:
        lines.append(f"Shows: {a['shows']}")
    if a["use"]:
        lines += ["Use:", *[f"  • {u}" for u in a["use"]]]
    if a["cost"]:
        lines.append(f"Cost: {a['cost']}")
    return "\n".join(lines)

def cost_text(cost: float | None) -> str:
    """light / medium / heavy, and the number"""
    if cost is None:
        return ""
    tier = "light" if cost < 2 else "medium" if cost < 10 else "heavy"
    num = f"{cost:.2g}" if cost < 10 else f"{cost:.0f}"
    return f"{tier}, about {num}x a PSD"
