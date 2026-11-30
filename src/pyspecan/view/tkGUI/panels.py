import tkinter as tk
from tkinter import ttk

ADD_TAB = " + " # the last notebook tab: selecting it adds a tab

def popup_below(widget: tk.Misc, menu: tk.Menu):
    """Open `menu` under `widget`, as a menu button does (a ttk.Menubutton's indicator draws as a box in our themes)"""
    menu.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())

class PanelView:
    """The area plots live in: a notebook of view tabs, the shown one holding its split tree of panes"""
    def __init__(self, master):
        self.master = master
        self.tabs = ttk.Notebook(master)
        self.tabs.pack(fill=tk.BOTH, expand=True)
        self.pages: list[ttk.Frame] = [] # one per tab, only the shown one has widgets
        self.add_page = ttk.Frame(self.tabs)
        self.tabs.add(self.add_page, text=ADD_TAB)

    def set_tabs(self, names: list[str]):
        """One page per name (in order), then the "+" page"""
        while len(self.pages) < len(names):
            page = ttk.Frame(self.tabs)
            self.tabs.insert(len(self.pages), page)
            self.pages.append(page)
        while len(self.pages) > len(names):
            page = self.pages.pop()
            self.tabs.forget(page)
            page.destroy()
        for page, name in zip(self.pages, names):
            self.tabs.tab(page, text=name)

    def tab_at(self, x_root: int, y_root: int) -> int | None:
        """The index of the tab label under the pointer (root coordinates), None when not over one"""
        try:
            i = self.tabs.index(f"@{x_root - self.tabs.winfo_rootx()},{y_root - self.tabs.winfo_rooty()}")
        except tk.TclError:
            return None
        return i if isinstance(i, int) and 0 <= i < len(self.pages) else None

    def update_layout(self):
        self.tabs.update_idletasks()
        self.master.update_idletasks()

class Panel:
    """One plot: a compact header (name to drag it by, timing, pause, a ⋯ menu) over the drawing area"""
    def __init__(self, parent, master):
        self.parent = parent
        self.master = master
        self.root = ttk.Frame(master, borderwidth=1, relief=tk.GROOVE)
        self.root.pack(fill=tk.BOTH, expand=True)

        self.fr_head = ttk.Frame(self.root)
        self.fr_head.pack(side=tk.TOP, fill=tk.X)
        self.lbl_grip = ttk.Label(self.fr_head, text="⠿", cursor="fleur", padding=(4, 0))
        self.lbl_grip.pack(side=tk.LEFT)
        self.lbl_name = ttk.Label(self.fr_head, text="", cursor="fleur", font=("TkDefaultFont", 9, "bold"))
        self.lbl_name.pack(side=tk.LEFT)
        self.lbl_time = ttk.Label(self.fr_head, text="", style="Time.TLabel")
        self.lbl_time.pack(side=tk.LEFT, padx=6)
        self.btn_more = ttk.Button(self.fr_head, text="⋯", width=2) # settings, export, move, remove
        self.menu_more = tk.Menu(self.fr_head, tearoff=0)
        self.btn_more.pack(side=tk.RIGHT)
        self.btn_enable = ttk.Button(self.fr_head, text="⏸", width=2)
        self.btn_enable.pack(side=tk.RIGHT)

        self.fr_main = ttk.Frame(self.root)
        self.fr_main.pack(fill=tk.BOTH, expand=True)

class InspectorView:
    """A scrollable column, the selected plot's settings go in `body`"""
    def __init__(self, master):
        self.root = ttk.Frame(master, width=270)
        self.title = ttk.Label(self.root, text="", font=("TkDefaultFont", 10, "bold"), padding=(4, 2))
        self.title.pack(side=tk.TOP, fill=tk.X)
        ttk.Separator(self.root, orient=tk.HORIZONTAL).pack(side=tk.TOP, fill=tk.X)
        self.canvas = tk.Canvas(self.root, highlightthickness=0, width=270)
        self.scroll = ttk.Scrollbar(self.root, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.body = ttk.Frame(self.canvas, padding=(4, 2))
        self._win = self.canvas.create_window((0, 0), window=self.body, anchor=tk.NW)
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        for seq, step in (("<Button-4>", -1), ("<Button-5>", 1)):
            self.canvas.bind_all(seq, lambda e, s=step: self._wheel(e, s), add="+")
        self.canvas.bind_all("<MouseWheel>", lambda e: self._wheel(e, -1 if e.delta > 0 else 1), add="+")

    def _wheel(self, event, step):
        """Scroll when the pointer is over the inspector"""
        w = event.widget
        while w is not None:
            if w is self.root:
                self.canvas.yview_scroll(step, "units")
                return
            w = getattr(w, "master", None)

    def clear(self):
        for child in self.body.winfo_children():
            child.destroy()
        self.canvas.yview_moveto(0)
