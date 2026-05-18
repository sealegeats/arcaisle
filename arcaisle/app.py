"""ArcAisle main window — the Tkinter GUI.

Layout is two working columns plus a thin top toolbar and a collapsible
status bar along the bottom:

  toolbar : store selector + "Edit Layouts" + the two Build buttons
  left    : batch input (paste recipe URLs and/or typed items)
  right   : the running list, grouped by source, with per-item delete
  bottom  : a one-line status bar that expands into a full log on click

The layout is responsive — below a width threshold the two columns stack
vertically instead of sitting side by side, so the app stays usable at
half- or quarter-screen.

Recipe fetches run on background threads; results are marshalled back to
the UI thread through a queue drained by an `after()` loop. That's the
only concurrency in the app and it's all contained here.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext

from . import APP_VERSION, theme as t
from .models import GroceryList, MANUAL_SOURCE
from .recipes import fetch_recipe
from .exporters import build_review_lines
from .stores import StoreLibrary
from .store_editor import StoreEditor
from .review_dialog import ReviewDialog

# Below this window width, the two main columns stack instead of sitting
# side by side. Picked so a half-screen window on a 1080p display still
# gets the side-by-side layout, but a quarter-screen one stacks.
_STACK_WIDTH = 760


class ArcAisleApp(tk.Tk):
    """The application window. Owns the grocery list and the store library."""

    def __init__(self) -> None:
        super().__init__()
        self.title(f"ArcAisle {APP_VERSION}")
        self.geometry("1120x720")
        self.minsize(420, 520)
        self.configure(bg=t.NAVY)

        # Resolve ArcReact fonts now that a Tk root exists.
        t.init_fonts()

        self.grocery = GroceryList()
        self.stores = StoreLibrary()

        # Background-fetch plumbing.
        self._results: queue.Queue = queue.Queue()
        self._pending_fetches = 0

        # Responsive-layout state.
        self._stacked = False        # are columns currently stacked?
        self._log_expanded = False   # is the status bar showing full log?

        self._build()
        self._refresh_list()
        self._refresh_store_selector()
        self.after(100, self._drain_queue)

        # Re-evaluate layout on resize.
        self.bind("<Configure>", self._on_resize)

    # -- layout -----------------------------------------------------------

    def _build(self) -> None:
        # Rows: toolbar / main area / status bar.
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self._build_toolbar()
        self._build_main_area()
        self._build_status_bar()

    def _build_toolbar(self) -> None:
        bar = tk.Frame(self, bg=t.NAVY_PANEL, highlightbackground=t.NAVY_LINE,
                       highlightthickness=1)
        bar.grid(row=0, column=0, sticky="ew")
        self._toolbar = bar

        # Wordmark on the far left.
        brand = tk.Frame(bar, bg=t.NAVY_PANEL)
        brand.pack(side="left", padx=(14, 18), pady=8)
        tk.Label(brand, text="ARCAISLE", font=t.display(19), bg=t.NAVY_PANEL,
                 fg=t.ORANGE).pack(side="left")
        tk.Label(brand, text="  an ArcReact Tools project", font=t.body(8),
                 bg=t.NAVY_PANEL, fg=t.MUTED).pack(side="left", pady=(6, 0))

        # Store selector + layout editor.
        store_box = tk.Frame(bar, bg=t.NAVY_PANEL)
        store_box.pack(side="left", padx=4)
        tk.Label(store_box, text="STORE", font=t.display(9),
                 bg=t.NAVY_PANEL, fg=t.MUTED).pack(side="left", padx=(0, 6))
        self._store_var = tk.StringVar(value=self.stores.active_name)
        # OptionMenu is the stock Tk dropdown; we restyle it to fit.
        self._store_menu = tk.OptionMenu(store_box, self._store_var, "")
        self._store_menu.configure(
            font=t.body(10), bg=t.NAVY_INPUT, fg=t.INK,
            activebackground=t.ORANGE, activeforeground=t.NAVY,
            highlightthickness=1, highlightbackground=t.NAVY_LINE,
            relief="flat", borderwidth=0, width=18, anchor="w",
        )
        self._store_menu["menu"].configure(
            bg=t.NAVY_INPUT, fg=t.INK, activebackground=t.ORANGE,
            activeforeground=t.NAVY, font=t.body(10))
        self._store_menu.pack(side="left")
        _Button(store_box, "Edit Layouts\u2026", self._open_store_editor).pack(
            side="left", padx=(6, 0))

        # Review & Export — the single path out of the app. Pruning the
        # list and choosing a format both happen in the dialog this opens.
        actions = tk.Frame(bar, bg=t.NAVY_PANEL)
        actions.pack(side="right", padx=14)
        _Button(actions, "Review & Export", self._on_review,
                kind="primary").pack(side="right")

    def _build_main_area(self) -> None:
        # A container we can re-grid between side-by-side and stacked.
        self._main = tk.Frame(self, bg=t.NAVY)
        self._main.grid(row=1, column=0, sticky="nsew")

        self._input_col = self._make_input_column(self._main)
        self._list_col = self._make_list_column(self._main)

        # Start side-by-side; _apply_layout may restack on first resize.
        self._apply_layout(stacked=False, force=True)

    def _apply_layout(self, stacked: bool, force: bool = False) -> None:
        """Grid the two columns either side-by-side or stacked vertically."""
        if stacked == self._stacked and not force:
            return
        self._stacked = stacked

        for child in (self._input_col, self._list_col):
            child.grid_forget()

        m = self._main
        # Reset weights before re-applying.
        for i in (0, 1):
            m.grid_rowconfigure(i, weight=0)
            m.grid_columnconfigure(i, weight=0)

        if stacked:
            m.grid_columnconfigure(0, weight=1)
            m.grid_rowconfigure(0, weight=1)
            m.grid_rowconfigure(1, weight=2)   # list gets more height
            self._input_col.grid(row=0, column=0, sticky="nsew",
                                 padx=12, pady=(12, 6))
            self._list_col.grid(row=1, column=0, sticky="nsew",
                                padx=12, pady=(6, 12))
        else:
            m.grid_columnconfigure(0, weight=0, minsize=300)
            m.grid_columnconfigure(1, weight=1)
            m.grid_rowconfigure(0, weight=1)
            self._input_col.grid(row=0, column=0, sticky="nsew",
                                 padx=(12, 6), pady=12)
            self._list_col.grid(row=0, column=1, sticky="nsew",
                                padx=(6, 12), pady=12)

    def _panel(self, parent: tk.Widget) -> tk.Frame:
        return tk.Frame(parent, bg=t.NAVY_PANEL,
                        highlightbackground=t.NAVY_LINE, highlightthickness=1)

    def _make_input_column(self, parent: tk.Widget) -> tk.Frame:
        col = tk.Frame(parent, bg=t.NAVY)
        col.grid_rowconfigure(2, weight=1)
        col.grid_columnconfigure(0, weight=1)

        tk.Label(col, text="ADD A BATCH", font=t.display(20), bg=t.NAVY,
                 fg=t.INK, anchor="w").grid(row=0, column=0, sticky="ew")
        tk.Label(col,
                 text="Drop in recipe URLs and/or typed items, one per line. "
                      "Mixed batches are totally fine.",
                 font=t.body(9), bg=t.NAVY, fg=t.MUTED, anchor="w",
                 justify="left", wraplength=270).grid(
            row=1, column=0, sticky="ew", pady=(1, 9))

        well = self._panel(col)
        well.grid(row=2, column=0, sticky="nsew")
        well.grid_rowconfigure(0, weight=1)
        well.grid_columnconfigure(0, weight=1)
        self.input_box = scrolledtext.ScrolledText(
            well, font=t.body(11), bg=t.NAVY_INPUT, fg=t.INK,
            insertbackground=t.ORANGE, relief="flat", borderwidth=0,
            highlightthickness=0, wrap="word", padx=10, pady=10,
        )
        self.input_box.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)

        btns = tk.Frame(col, bg=t.NAVY)
        btns.grid(row=3, column=0, sticky="ew", pady=(9, 0))
        btns.grid_columnconfigure(0, weight=1)
        self.add_btn = _Button(btns, "Add Batch", self._on_add_batch,
                               kind="primary")
        self.add_btn.grid(row=0, column=0, sticky="ew")
        _Button(btns, "Clear", lambda: self.input_box.delete("1.0", "end")
                ).grid(row=0, column=1, padx=(6, 0))
        return col

    def _make_list_column(self, parent: tk.Widget) -> tk.Frame:
        col = tk.Frame(parent, bg=t.NAVY)
        col.grid_rowconfigure(1, weight=1)
        col.grid_columnconfigure(0, weight=1)

        head = tk.Frame(col, bg=t.NAVY)
        head.grid(row=0, column=0, sticky="ew")
        head.grid_columnconfigure(0, weight=1)
        tk.Label(head, text="RUNNING LIST", font=t.display(20), bg=t.NAVY,
                 fg=t.INK, anchor="w").grid(row=0, column=0, sticky="w")
        self.count_label = tk.Label(head, text="0 items", font=t.body(9),
                                    bg=t.NAVY_PANEL, fg=t.ORANGE, padx=10,
                                    pady=4, highlightbackground=t.NAVY_LINE,
                                    highlightthickness=1)
        self.count_label.grid(row=0, column=1, sticky="e")

        outer = self._panel(col)
        outer.grid(row=1, column=0, sticky="nsew", pady=(9, 0))
        outer.grid_rowconfigure(0, weight=1)
        outer.grid_columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(outer, bg=t.NAVY_PANEL, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        sb = tk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=sb.set)

        self.list_frame = tk.Frame(self.canvas, bg=t.NAVY_PANEL)
        self._list_window = self.canvas.create_window(
            (0, 0), window=self.list_frame, anchor="nw")
        self.list_frame.bind(
            "<Configure>",
            lambda e: self.canvas.configure(
                scrollregion=self.canvas.bbox("all")))
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(
                self._list_window, width=e.width))
        # Wheel scrolling activates only while the pointer is over this
        # canvas. Using bind_all unconditionally would mean the main window
        # competes with modal dialogs for wheel events; scoping it with
        # Enter/Leave keeps each scrollable area's wheel handling local.
        self.canvas.bind("<Enter>", self._wheel_bind)
        self.canvas.bind("<Leave>", self._wheel_unbind)
        return col

    def _wheel_bind(self, _event=None) -> None:
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _wheel_unbind(self, _event=None) -> None:
        self.canvas.unbind_all("<MouseWheel>")

    def _build_status_bar(self) -> None:
        """A one-line status bar that expands into a scrollable log on click."""
        bar = tk.Frame(self, bg=t.NAVY_PANEL,
                       highlightbackground=t.NAVY_LINE, highlightthickness=1)
        bar.grid(row=2, column=0, sticky="ew")
        bar.grid_columnconfigure(0, weight=1)
        self._status_bar = bar

        # The always-visible single line.
        line = tk.Frame(bar, bg=t.NAVY_PANEL)
        line.grid(row=0, column=0, sticky="ew")
        line.grid_columnconfigure(1, weight=1)

        self._log_toggle = tk.Label(
            line, text="\u25b8  LOG", font=t.display(9), bg=t.NAVY_PANEL,
            fg=t.MUTED, padx=12, pady=6, cursor="hand2")
        self._log_toggle.grid(row=0, column=0, sticky="w")
        self._log_toggle.bind("<Button-1>", lambda e: self._toggle_log())

        self.status_line = tk.Label(
            line, text="Ready. Add a batch to begin.", font=t.body(9),
            bg=t.NAVY_PANEL, fg=t.INK, anchor="w")
        self.status_line.grid(row=0, column=1, sticky="ew", pady=6)

        # The expandable full log (hidden until toggled).
        self._log_panel = tk.Frame(bar, bg=t.NAVY_PANEL)
        self._log_panel.grid(row=1, column=0, sticky="ew")
        self._log_panel.grid_columnconfigure(0, weight=1)
        self.log_box = scrolledtext.ScrolledText(
            self._log_panel, font=t.body(9), bg=t.NAVY_INPUT, fg=t.MUTED,
            relief="flat", borderwidth=0, wrap="word", padx=10, pady=8,
            state="disabled", height=8,
        )
        self.log_box.grid(row=0, column=0, sticky="ew", padx=1, pady=(0, 1))
        self.log_box.tag_configure("err", foreground=t.ERR)
        self.log_box.tag_configure("ok", foreground=t.TEAL)
        self._log_panel.grid_remove()  # collapsed by default

        self._log("Ready. Add a batch to begin.")

    # -- responsive + log toggle -----------------------------------------

    def _on_resize(self, event) -> None:
        # Only react to the top-level window's own resize events.
        if event.widget is not self:
            return
        self._apply_layout(stacked=event.width < _STACK_WIDTH)

    def _toggle_log(self) -> None:
        self._log_expanded = not self._log_expanded
        if self._log_expanded:
            self._log_panel.grid()
            self._log_toggle.configure(text="\u25be  LOG", fg=t.ORANGE)
        else:
            self._log_panel.grid_remove()
            self._log_toggle.configure(text="\u25b8  LOG", fg=t.MUTED)

    # -- store selector ---------------------------------------------------

    def _refresh_store_selector(self) -> None:
        """Rebuild the store dropdown from the current library."""
        menu = self._store_menu["menu"]
        menu.delete(0, "end")
        for name in self.stores.names():
            menu.add_command(
                label=name,
                command=lambda n=name: self._on_store_changed(n))
        # Make sure the visible value still names a real store.
        if self.stores.active_name not in self.stores.names():
            self.stores.active_name = self.stores.names()[0]
        self._store_var.set(self.stores.active_name)

    def _on_store_changed(self, name: str) -> None:
        self.stores.set_active(name)
        self._store_var.set(name)
        self._log(f"Active store: {name}")

    def _open_store_editor(self) -> None:
        editor = StoreEditor(self, self.stores)
        self.wait_window(editor)          # block until the dialog closes
        self._refresh_store_selector()    # store list may have changed
        self._log("Store layouts updated.")

    # -- batch intake -----------------------------------------------------

    def _on_add_batch(self) -> None:
        raw = self.input_box.get("1.0", "end").strip()
        if not raw:
            return
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        urls = [ln for ln in lines if ln.startswith(("http://", "https://"))]
        manual = [ln for ln in lines if ln not in urls]

        if manual:
            added = self.grocery.add_batch(manual, source=MANUAL_SOURCE)
            self._log(f"Added {len(added)} manual item(s).")
            self._refresh_list()

        for url in urls:
            self._pending_fetches += 1
            self._log(f"Fetching {url} \u2026")
            threading.Thread(target=self._fetch_worker, args=(url,),
                             daemon=True).start()

        self._sync_add_button()
        self.input_box.delete("1.0", "end")

    def _fetch_worker(self, url: str) -> None:
        """Background thread body: fetch one recipe, put the result on the queue.

        Wrapped so that *any* failure — including an unexpected one that
        fetch_recipe's own handling misses, like a missing bundled module in
        a packaged build — still puts a result on the queue. Without this, an
        uncaught exception would kill the thread silently, leaving
        _pending_fetches stuck above zero and the UI frozen at "Fetching...".
        """
        try:
            result = fetch_recipe(url)
        except Exception as exc:
            # Synthesize a failure result so the UI thread can report it
            # and decrement the pending count, instead of hanging forever.
            from .recipes import RecipeResult
            result = RecipeResult(
                url=url, ok=False,
                error=f"Unexpected error ({type(exc).__name__}: {exc})")
        self._results.put(("recipe", result))

    def _drain_queue(self) -> None:
        try:
            while True:
                kind, payload = self._results.get_nowait()
                if kind == "recipe":
                    self._apply_recipe_result(payload)
        except queue.Empty:
            pass
        self.after(120, self._drain_queue)

    def _apply_recipe_result(self, result) -> None:
        self._pending_fetches = max(0, self._pending_fetches - 1)
        if result.ok:
            added = self.grocery.add_batch(result.ingredients,
                                           source=result.title)
            self._log(f"[OK] {result.title}: {len(added)} ingredient(s).",
                      ok=True)
            self._refresh_list()
        else:
            self._log(f"[!] {result.url}: {result.error}", error=True)
        self._sync_add_button()

    def _sync_add_button(self) -> None:
        if self._pending_fetches > 0:
            self.add_btn.set_text(f"Fetching\u2026 ({self._pending_fetches})")
            self.add_btn.set_enabled(False)
        else:
            self.add_btn.set_text("Add Batch")
            self.add_btn.set_enabled(True)

    # -- running list rendering ------------------------------------------

    def _refresh_list(self) -> None:
        for child in self.list_frame.winfo_children():
            child.destroy()

        grouped = self.grocery.grouped_by_source()
        if self.grocery.is_empty:
            tk.Label(self.list_frame,
                     text="\n  Nothing here yet.\n  Add a batch on the left "
                          "and it'll show up here, grouped by recipe.\n",
                     font=t.body(10), bg=t.NAVY_PANEL, fg=t.MUTED,
                     justify="left", anchor="w").pack(fill="x", padx=14,
                                                      pady=10)
        else:
            for source, items in grouped.items():
                if items:
                    self._render_group(source, items)

        self.count_label.configure(text=f"{len(self.grocery)} items")

    def _render_group(self, source: str, items: list) -> None:
        group = tk.Frame(self.list_frame, bg=t.NAVY_PANEL)
        group.pack(fill="x", padx=12, pady=(10, 0))

        header = tk.Frame(group, bg=t.NAVY_PANEL)
        header.pack(fill="x")
        tk.Label(header, text=source.upper(), font=t.display(13),
                 bg=t.NAVY_PANEL, fg=t.ORANGE, anchor="w").pack(side="left")
        tk.Label(header, text=f"  ({len(items)})", font=t.body(9),
                 bg=t.NAVY_PANEL, fg=t.MUTED, anchor="w").pack(side="left")

        for item in items:
            row = tk.Frame(group, bg=t.NAVY_PANEL)
            row.pack(fill="x", pady=1)
            tk.Label(row, text="\u2022", font=t.body(11), bg=t.NAVY_PANEL,
                     fg=t.NAVY_LINE).pack(side="left", padx=(6, 6))
            tk.Label(row, text=item.display, font=t.body(10),
                     bg=t.NAVY_PANEL, fg=t.INK, anchor="w", justify="left",
                     wraplength=460).pack(side="left", fill="x", expand=True)
            x = tk.Label(row, text="\u2715", font=t.body(9), bg=t.NAVY_PANEL,
                         fg=t.MUTED, cursor="hand2")
            x.pack(side="right", padx=(6, 8))
            x.bind("<Button-1>", lambda e, it=item: self._delete_item(it))
            x.bind("<Enter>", lambda e, w=x: w.configure(fg=t.ERR))
            x.bind("<Leave>", lambda e, w=x: w.configure(fg=t.MUTED))

        tk.Frame(self.list_frame, bg=t.NAVY_LINE, height=1).pack(
            fill="x", padx=12, pady=(8, 0))

    def _delete_item(self, item) -> None:
        self.grocery.remove(item)
        self._log(f"Removed: {item.display}")
        self._refresh_list()

    def _on_mousewheel(self, event) -> None:
        try:
            self.canvas.yview_scroll(int(-event.delta / 120), "units")
        except tk.TclError:
            pass

    # -- review & export --------------------------------------------------

    def _on_review(self) -> None:
        """Open the Review & Export dialog.

        Builds the consolidated, editorial-stripped ReviewLine list from the
        current running list, then hands it to the modal. All pruning and
        exporting happens inside the dialog — this method just opens it.
        """
        if self.grocery.is_empty:
            messagebox.showinfo(
                "Nothing to review",
                "Add some items to the list first, then come back to "
                "review and export.")
            return
        lines = build_review_lines(list(self.grocery), self.stores.active)
        self._log(f"Opening review \u2014 {len(lines)} consolidated item(s).")
        dialog = ReviewDialog(self, lines, self.stores.active)
        self.wait_window(dialog)
        self._log("Review closed.")

    # -- status / log -----------------------------------------------------

    def _log(self, message: str, error: bool = False, ok: bool = False) -> None:
        """Append to the full log and mirror the latest line to the bar."""
        # Status bar shows just the most recent line, color-coded.
        first_line = message.splitlines()[0] if message else ""
        self.status_line.configure(
            text=first_line,
            fg=t.ERR if error else (t.TEAL if ok else t.INK))

        # Full log keeps everything.
        self.log_box.configure(state="normal")
        tag = ("err",) if error else (("ok",) if ok else ())
        self.log_box.insert("end", message + "\n", tag)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")


# -- styled button --------------------------------------------------------

class _Button(tk.Label):
    """Flat ArcReact-styled button built on a Label.

    kind='primary' is the filled orange call-to-action; kind='ghost' (the
    default) is the outlined secondary style. Supports enable/disable and
    dynamic text so the same widget can show "Add Batch" / "Fetching…".
    """

    def __init__(self, parent, text, command, kind: str = "ghost"):
        self._primary = kind == "primary"
        super().__init__(
            parent, text=text, font=t.display(11),
            bg=t.ORANGE if self._primary else t.NAVY_PANEL,
            fg=t.NAVY if self._primary else t.INK,
            padx=14, pady=8, cursor="hand2",
            highlightbackground=t.ORANGE if self._primary else t.NAVY_LINE,
            highlightthickness=1,
        )
        self._command = command
        self._enabled = True
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    def _click(self, _e):
        if self._enabled:
            self._command()

    def _enter(self, _e):
        if not self._enabled:
            return
        self.configure(bg=t.ORANGE_HOVER if self._primary else t.NAVY_LINE)

    def _leave(self, _e):
        if not self._enabled:
            return
        self.configure(bg=t.ORANGE if self._primary else t.NAVY_PANEL)

    def set_text(self, text: str):
        self.configure(text=text)

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        if enabled:
            self.configure(
                bg=t.ORANGE if self._primary else t.NAVY_PANEL,
                fg=t.NAVY if self._primary else t.INK, cursor="hand2")
        else:
            self.configure(bg=t.NAVY_LINE, fg=t.MUTED, cursor="arrow")


def main() -> None:
    """Entry point — construct the window and hand control to the Tk loop."""
    app = ArcAisleApp()
    app.mainloop()


if __name__ == "__main__":
    main()
