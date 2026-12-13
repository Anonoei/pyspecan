"""The commands about the plots: list, add, move, link, tabs, layouts, markers, settings, export"""
import pathlib
import shutil
import textwrap
from typing import TYPE_CHECKING

from ...plots import PLOTS, layout, tree
from ...view.CUI.draw import draw_frame

if TYPE_CHECKING:
    from .host import Host
else:
    Host = object


class PlotCommands(Host):
    """Commands of the CUI controller that change the plots"""
    def cmd_plots(self, args):
        print("  global  " + "  ".join(f"{k}={v}" for k, v in self.plots.globals.items()))
        tabs = self.plots.tabs
        for i, t in enumerate(tabs):
            if len(tabs) > 1:
                shown = i == self.plots.active
                print(f"  tab {i + 1} {t.name}" + (" (shown)" if shown else f" (hidden, its plots don't run: `tab {i + 1}` shows it)"))
            for pid in tree.leaves(t.root):
                self._print_plot(pid, self.plots.get(pid))

    def _print_plot(self, pid, plot):
        link = f" [{plot.link.id}]" if plot.link is not None else ""
        values = plot.settings()
        print(f"  {pid:<4} {plot.NAME}{link}{'' if values['enabled'] else ' (paused)'}")
        groups: dict[str, list[str]] = {}
        for s in plot.SETTINGS:
            mark = "*" if plot.link is not None and s.scope == "link" else ""
            groups.setdefault(s.group, []).append(f"{s.key}{mark}={values[s.key]}")
        for name, items in groups.items():
            print(f"       {name:<12} " + "  ".join(items))

    def cmd_link(self, args):
        self._need(args, 2, "link <id> <target>")
        print(f"  {args[0]} -> {self.link_plot(args[0], args[1])}")

    def cmd_unlink(self, args):
        self._need(args, 1, "unlink <id>")
        self.unlink_plot(args[0])

    def cmd_cal(self, args):
        self._need(args, 2, "cal <key> <value>")
        self.setting(args[0], args[1])

    def cmd_save(self, args):
        self._need(args, 1, "save <file>")
        path = pathlib.Path(" ".join(args)).expanduser()
        path.write_text(self.save_layout() + "\n")
        print(f"  saved {path}")

    def cmd_savestate(self, args):
        self._need(args, 1, "savestate <file>")
        path = pathlib.Path(" ".join(args)).expanduser()
        path.write_text(self.save_state() + "\n")
        print(f"  saved {path}")

    def cmd_register(self, args):
        """register [list | save <n> | load <n> | del <n>]: the numbered registers (1 to 10)"""
        what = args[0] if args else "list"
        if what in ("save", "load", "del"):
            self._need(args, 2, f"register {what} <n>")
        if what == "save":
            print(f"  saved register {self.save_register(args[1])}")
        elif what == "load":
            try:
                self.recall_register(args[1])
            finally:
                self.frames.clear()
                self.scrollers.clear()
            self.cmd_plots([])
        elif what == "del":
            self.delete_register(args[1])
            print(f"  cleared register {args[1]}")
        elif what == "list":
            print("  " + (", ".join(map(str, self.registers())) or "all empty") + "  (register save <n>)")
        else:
            raise ValueError("register [list | save <n> | load <n> | del <n>]")

    def cmd_traces(self, args):
        """traces [plot [n restart]]: a plot's traces: mode, color and the one markers read; `traces p1 2 restart` starts one over"""
        pid = args[0] if args else next(iter(self.plots.visible()), None)
        if pid is None:
            raise ValueError("no plot")
        plot = self.plots.get(pid)
        if not hasattr(plot, "restart_trace"):
            raise ValueError(f"{plot.NAME} has no traces")
        if len(args) == 3 and args[2] == "restart":
            self.restart_trace(pid, int(args[1]) - 1)
        info = self.get_state()["plots"][pid]
        settings = info["settings"]
        for n, color in enumerate(info["trace_colors"], 1):
            mark = "*" if str(settings["marker_trace"]) == str(n) else " "
            print(f"  {mark} trace {n}  {settings[f't{n}_mode']:<14} {color}")
        print("  (* the trace markers read)")

    def cmd_autocouple(self, args):
        """autocouple [plot]: sweep time, RBW, VBW and reference level back to auto"""
        print("  " + self.auto_couple(args[0] if args else None))

    def cmd_autotune(self, args):
        """autotune [plot]: tune to the strongest signal shown"""
        print("  " + self.auto_tune(args[0] if args else None))

    def cmd_preset(self, args):
        """preset [list | save <name> | load <name> | del <name> | default]"""
        what, name = (args[0] if args else "list"), " ".join(args[1:])
        if what in ("save", "load", "del"):
            self._need(args, 2, f"preset {what} <name>")
        if what == "save":
            print(f"  saved preset {self.save_preset(name)}")
        elif what == "load":
            try:
                self.recall_preset(name)
            finally:
                self.frames.clear()
                self.scrollers.clear()
            self.cmd_plots([])
        elif what == "del":
            self.delete_preset(name)
            print(f"  deleted preset {name}")
        elif what == "default":
            try:
                self.preset_default()
            finally:
                self.frames.clear()
                self.scrollers.clear()
            self.cmd_plots([])
        elif what == "list":
            print("  factory: " + ", ".join(self.factory_presets()))
            print("  yours:   " + (", ".join(self.presets()) or "none (preset save <name>)"))
        else:
            raise ValueError("preset [list | save <name> | load <name> | del <name> | default]")

    def cmd_recall(self, args):
        self._need(args, 1, "recall <file>")
        try:
            self.load_state(pathlib.Path(" ".join(args)).expanduser().read_text())
        finally: # a state recalled with a problem has still replaced the plots
            self.frames.clear()
            self.scrollers.clear()
        self.cmd_plots([])

    def cmd_load(self, args):
        self._need(args, 1, "load <file>")
        self.load_layout(pathlib.Path(" ".join(args)).expanduser().read_text())
        self.frames.clear()
        self.scrollers.clear()
        self.cmd_plots([])

    def cmd_types(self, args):
        """The plot types by category, each with what it shows (cut to the line)"""
        info = self.plot_info()
        width = shutil.get_terminal_size((100, 20)).columns
        for category, names in self.plot_groups():
            print(f"  {category}")
            for n in names:
                line = f"    {n:<22} {info[n]['shows']}"
                print(line if len(line) <= width else line[:width - 1] + "…")
        print("  about <type> tells more")

    def cmd_about(self, args):
        self._need(args, 1, "about <type>")
        from ...plots.format import about_text  # plain text, as the tk tooltip
        name = layout.resolve_type(" ".join(args))
        width = shutil.get_terminal_size((100, 20)).columns
        for line in about_text(name, self.plot_info().get(name) or PLOTS.get(name).about()).split("\n"):
            print(textwrap.fill(line, width - 2, initial_indent="  ", subsequent_indent="      "))

    def cmd_add(self, args):
        self._need(args, 1, "add <type>")
        print(f"  added {self.add_plot(layout.resolve_type(' '.join(args)))}")

    def cmd_del(self, args):
        self._need(args, 1, "del <id>")
        self.del_plot(args[0])
        self.frames.pop(args[0], None)

    def cmd_type(self, args):
        self._need(args, 2, "type <id> <type>")
        self.set_plot_type(args[0], layout.resolve_type(" ".join(args[1:])))
        self.frames.pop(args[0], None)
        for k in [k for k in self.scrollers if k[0] == args[0]]:
            del self.scrollers[k]

    def cmd_move(self, args):
        self._need(args, 2, "move <id> <left|right|above|below> <target>  |  move <id> end  |  move <id> tab <n>")
        where = args[1]
        if where == "tab":
            self._need(args, 3, "move <id> tab <n>")
            self.move_plot(args[0], None, "tab", self._tab_index(args[2]))
        else:
            if where != "end":
                self._need(args, 3, "move <id> <left|right|above|below> <target>")
            self.move_plot(args[0], args[2] if len(args) > 2 else None, where)
        self.cmd_layout([])

    def _tab_index(self, text: str) -> int:
        """A tab by its number (1 is the first) or its name"""
        names = [t.name for t in self.plots.tabs]
        if text in names:
            return names.index(text)
        if text.isdigit() and 1 <= int(text) <= len(names):
            return int(text) - 1
        raise ValueError(f"no tab {text!r}, there are: " + ", ".join(f"{i} {n}" for i, n in enumerate(names, 1)))

    def _tree_lines(self, node, indent="    ", share="") -> list[str]:
        if not tree.is_split(node):
            plot = self.plots.get(node)
            return [f"{indent}{node} {plot.NAME}{share}"]
        lines = [f"{indent}{'side by side' if node.dir == 'h' else 'stacked'}{share}"]
        for c, size in zip(node.children, node.sizes):
            lines += self._tree_lines(c, indent + "  ", f"  ({size:.0%})")
        return lines

    def cmd_layout(self, args):
        for i, t in enumerate(self.plots.tabs):
            shown = i == self.plots.active
            count = len(tree.leaves(t.root))
            print(f"  {'*' if shown else ' '} {i + 1} {t.name}  ({count} plot{'s' if count != 1 else ''})")
            if shown:
                print("\n".join(self._tree_lines(t.root)) if t.root is not None else "      empty: add <type>")

    def cmd_tab(self, args):
        if not args:
            self.cmd_layout([])
            return
        op = args[0].lower()
        if op == "new":
            i = self.add_tab(" ".join(args[1:]) or None)
            print(f"  tab {i + 1} {self.plots.tabs[i].name}, shown")
        elif op == "rename":
            self._need(args, 3, "tab rename <n> <name>")
            self.rename_tab(self._tab_index(args[1]), " ".join(args[2:]))
        elif op in ("del", "rm"):
            self._need(args, 2, "tab del <n>")
            i = self._tab_index(args[1])
            gone = tree.leaves(self.plots.tabs[i].root)
            self.del_tab(i)
            for pid in gone:
                self.frames.pop(pid, None)
        else:
            self.show_tab(self._tab_index(" ".join(args)))
            self.cmd_layout([])

    def cmd_marker(self, args):
        self._need(args, 2, "marker <id> add <kind> [key=value ...] | set <marker> <key> <value> | del <marker> | act <marker> <action> | kinds")
        pid, op, rest = args[0], args[1].lower(), args[2:]
        if op == "kinds":
            for kind, fields in self.plots.get(pid).markers.kinds().items():
                print(f"  {kind:<8} " + "  ".join(f["key"] for f in fields))
        elif op == "add":
            self._need(rest, 1, "marker <id> add <kind> [key=value ...]")
            params = dict(kv.split("=", 1) for kv in rest[1:] if "=" in kv)
            print(f"  added {self.add_marker(pid, rest[0], **params)}")
        elif op == "set":
            self._need(rest, 3, "marker <id> set <marker> <key> <value>")
            self.set_marker(pid, rest[0], rest[1], " ".join(rest[2:]))
        elif op in ("del", "rm"):
            self._need(rest, 1, "marker <id> del <marker>")
            self.del_marker(pid, rest[0])
        elif op == "act":
            self._need(rest, 2, "marker <id> act <marker> <action> (a peak marker: prev, next, left, right; a point, peak or counter: to center, to ref)")
            self.marker_action(pid, rest[0], rest[1].lower())
        else:
            raise ValueError("usage: marker <id> add|set|del|act|kinds ...")

    def cmd_export(self, args):
        self._need(args, 3, "export <id> csv|table|limits|json|txt <file>")
        pid, what, path = args[0], args[1].lower(), pathlib.Path(" ".join(args[2:])).expanduser()
        if what == "txt": # the drawing, as this console shows it (without colors)
            if pid not in self.frames:
                raise ValueError(f"{pid} has drawn nothing yet: step or play first")
            frame, images = self.frames[pid]
            width, height = self.view.size()
            text = "\n".join(draw_frame(frame, images, width, height, use_color=False)) + "\n"
        else:
            text = self.export(pid, what)
        path.write_text(text, encoding="utf-8")
        print(f"  saved {path}")

    def cmd_run(self, args):
        self._need(args, 1, "run <file>")
        path = pathlib.Path(" ".join(args)).expanduser()
        lines = path.read_text().splitlines()
        for no, line in enumerate(lines, 1):
            if not self.execute(line):
                raise ValueError(f"{path.name} line {no} failed, stopped there: {line.strip()}")
        print(f"  ran {len(lines)} lines of {path.name}")

    def cmd_wait(self, args):
        import time
        self._need(args, 1, "wait <seconds>")
        try:
            seconds = float(args[0])
        except ValueError:
            raise ValueError(f"wait <seconds>: {args[0]!r} is not a number") from None
        if not 0 <= seconds <= 3600:
            raise ValueError("wait between 0 and 3600 seconds")
        time.sleep(seconds)

    def cmd_listen(self, args):
        from pysdrlib import units
        self._need(args, 1, "listen am|fm|nfm|usb|lsb|off [freq] [bandwidth] [file.wav]")
        if args[0].lower() == "off":
            print(f"  {self.listen(None)}")
            return
        freq = units.parse_hz(args[1]) if len(args) > 1 and args[1] != "-" else None
        bw = units.parse_hz(args[2]) if len(args) > 2 and args[2] != "-" else None
        print(f"  {self.listen(args[0], freq, bw, args[3] if len(args) > 3 else None)}")

    def cmd_trigrec(self, args):
        from ...plots.settings import parse_time
        self._need(args, 1, "trigrec <directory>|off [before] [after]")
        pre = parse_time(args[1]) if len(args) > 1 else 0.0
        post = parse_time(args[2]) if len(args) > 2 else 1.0
        print(f"  {self.trigger_record(args[0] if args[0].lower() != 'off' else None, pre, post)}")

    def cmd_calibrate(self, args):
        self._need(args, 2, "calibrate <id> <dBm>")
        try:
            level = float(args[1])
        except ValueError:
            raise ValueError(f"calibrate <id> <dBm>: {args[1]!r} is not a number") from None
        print(f"  {self.calibrate(args[0], level)}")

    def cmd_report(self, args):
        self._need(args, 1, "report <file> [title]")
        path = pathlib.Path(args[0]).expanduser()
        path.write_text(self.report(" ".join(args[1:]) or "pyspecan report"), encoding="utf-8")
        print(f"  saved {path}")

    def cmd_act(self, args):
        self._need(args, 2, "act <id> <action>")
        self.plot_action(args[0], " ".join(args[1:]))

    def cmd_set(self, args):
        self._need(args, 3, "set <id> <key> <value>")
        self.set_plot(args[0], args[1], " ".join(args[2:]))
        self.cmd_plots([])
