"""The Review & Export dialog — review the list, prune it, export it.

This is the middle step of the app's flow: batch in -> **review** -> export.
It opens a modal showing the consolidated, editorial-stripped shopping
list. The user can:

  * flip between a by-recipe and a by-aisle grouping (review convenience)
  * move any line to a collapsed "Already Have" section (excluded from
    export, can be moved back)
  * export the kept lines to HTML or TXT — both aisle-sorted

The dialog owns a list of ReviewLine objects built once from the app's
GroceryList. Toggling kept/un-kept just flips a flag and re-renders; the
heavy lifting (consolidation, cleaning, categorizing) already happened in
build_review_lines() before the dialog opened.
"""

from __future__ import annotations

import os
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox

from . import theme as t
from .exporters import (ReviewLine, review_lines_by_section,
                        review_lines_by_recipe, build_text_list,
                        build_html_checklist)
from .models import MANUAL_SOURCE
from .stores import StoreProfile


class ReviewDialog(tk.Toplevel):
    """Modal dialog for reviewing, pruning, and exporting the shopping list.

    Construct with the parent window, the pre-built ReviewLine list, and
    the active store profile. The dialog is self-contained — it mutates the
    `kept` flags on the ReviewLines it was given, but the caller doesn't
    need to read anything back; export happens from inside the dialog.
    """

    def __init__(self, parent: tk.Tk, lines: list[ReviewLine],
                 profile: StoreProfile | None):
        super().__init__(parent)
        self.lines = lines
        self.profile = profile

        self.title("ArcAisle — Review & Export")
        self.configure(bg=t.NAVY)
        self.geometry("720x620")
        self.minsize(560, 480)
        self.transient(parent)
        self.grab_set()

        # View state: "aisle" or "recipe" grouping; whether the "Already
        # Have" tray is expanded.
        self._view = "aisle"
        self._tray_open = False

        self._build()
        self._render()

        # Ensure the global wheel binding is torn down when the dialog
        # closes — whether via the Close button or the window's X. Without
        # this, a binding could survive if the pointer was over the canvas
        # at close time, then fire on the destroyed canvas.
        self.protocol("WM_DELETE_WINDOW", self._close)

        # Center on the parent.
        self.update_idletasks()
        px, py = parent.winfo_x(), parent.winfo_y()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        x = px + (pw - self.winfo_width()) // 2
        y = py + (ph - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _close(self) -> None:
        """Tear down and close — unbinds the wheel handler first."""
        try:
            self._canvas.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass
        self.destroy()

    # -- layout -----------------------------------------------------------

    def _build(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)   # the scrolling list area

        self._build_header()
        self._build_viewbar()
        self._build_list_area()
        self._build_tray()
        self._build_export_bar()

    def _build_header(self) -> None:
        header = tk.Frame(self, bg=t.NAVY)
        header.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 4))
        tk.Label(header, text="REVIEW & EXPORT", font=t.display(20),
                 bg=t.NAVY, fg=t.INK, anchor="w").pack(fill="x")
        store_note = (f"Sorted for {self.profile.name}."
                      if self.profile is not None else "")
        tk.Label(header,
                 text=f"Move anything you already have into \u201cAlready "
                      f"Have.\u201d Everything else gets exported. {store_note}",
                 font=t.body(9), bg=t.NAVY, fg=t.MUTED, justify="left",
                 anchor="w", wraplength=660).pack(fill="x", pady=(2, 0))

    def _build_viewbar(self) -> None:
        """The Recipe / Aisle grouping toggle plus the live item count."""
        bar = tk.Frame(self, bg=t.NAVY)
        bar.grid(row=1, column=0, sticky="ew", padx=18, pady=(8, 4))
        bar.grid_columnconfigure(2, weight=1)

        tk.Label(bar, text="GROUP BY", font=t.display(9), bg=t.NAVY,
                 fg=t.MUTED).grid(row=0, column=0, padx=(0, 8))

        toggle = tk.Frame(bar, bg=t.NAVY)
        toggle.grid(row=0, column=1)
        self._btn_aisle = _Toggle(toggle, "Aisle",
                                  lambda: self._set_view("aisle"))
        self._btn_aisle.pack(side="left")
        self._btn_recipe = _Toggle(toggle, "Recipe",
                                   lambda: self._set_view("recipe"))
        self._btn_recipe.pack(side="left", padx=(4, 0))

        self._count_label = tk.Label(bar, text="", font=t.body(9),
                                     bg=t.NAVY_PANEL, fg=t.ORANGE, padx=10,
                                     pady=3, highlightbackground=t.NAVY_LINE,
                                     highlightthickness=1)
        self._count_label.grid(row=0, column=3, sticky="e")

    def _build_list_area(self) -> None:
        """Scrollable canvas holding the grouped, kept review lines."""
        outer = tk.Frame(self, bg=t.NAVY_PANEL,
                         highlightbackground=t.NAVY_LINE, highlightthickness=1)
        outer.grid(row=2, column=0, sticky="nsew", padx=18, pady=(4, 6))
        outer.grid_rowconfigure(0, weight=1)
        outer.grid_columnconfigure(0, weight=1)

        self._canvas = tk.Canvas(outer, bg=t.NAVY_PANEL, highlightthickness=0)
        self._canvas.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)
        sb = tk.Scrollbar(outer, orient="vertical",
                          command=self._canvas.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self._canvas.configure(yscrollcommand=sb.set)

        self._list_frame = tk.Frame(self._canvas, bg=t.NAVY_PANEL)
        self._list_window = self._canvas.create_window(
            (0, 0), window=self._list_frame, anchor="nw")
        self._list_frame.bind(
            "<Configure>",
            lambda e: self._canvas.configure(
                scrollregion=self._canvas.bbox("all")))
        self._canvas.bind(
            "<Configure>",
            lambda e: self._canvas.itemconfigure(
                self._list_window, width=e.width))
        # Wheel scrolling is activated only while the pointer is over the
        # canvas, and bound to the canvas itself — not bind_all. bind_all
        # would leave a dangling binding after the dialog is destroyed,
        # firing on a widget that no longer exists.
        self._canvas.bind("<Enter>", self._wheel_bind)
        self._canvas.bind("<Leave>", self._wheel_unbind)

    def _wheel_bind(self, _event=None) -> None:
        self._canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _wheel_unbind(self, _event=None) -> None:
        self._canvas.unbind_all("<MouseWheel>")

    def _build_tray(self) -> None:
        """The collapsible 'Already Have' tray, between list and export bar."""
        tray = tk.Frame(self, bg=t.NAVY)
        tray.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 4))
        tray.grid_columnconfigure(0, weight=1)

        # Clickable header row that expands/collapses the tray.
        self._tray_toggle = tk.Label(
            tray, text="", font=t.display(10), bg=t.NAVY_PANEL,
            fg=t.MUTED, padx=12, pady=7, cursor="hand2", anchor="w",
            highlightbackground=t.NAVY_LINE, highlightthickness=1)
        self._tray_toggle.grid(row=0, column=0, sticky="ew")
        self._tray_toggle.bind("<Button-1>", lambda e: self._toggle_tray())

        # The tray body — a short scrollable list of set-aside items.
        self._tray_body = tk.Frame(tray, bg=t.NAVY_PANEL,
                                   highlightbackground=t.NAVY_LINE,
                                   highlightthickness=1)
        self._tray_body.grid(row=1, column=0, sticky="ew")
        self._tray_body.grid_columnconfigure(0, weight=1)
        self._tray_inner = tk.Frame(self._tray_body, bg=t.NAVY_PANEL)
        self._tray_inner.pack(fill="x", padx=1, pady=1)
        self._tray_body.grid_remove()   # collapsed by default

    def _build_export_bar(self) -> None:
        bar = tk.Frame(self, bg=t.NAVY)
        bar.grid(row=4, column=0, sticky="ew", padx=18, pady=(6, 14))
        bar.grid_columnconfigure(0, weight=1)

        _Button(bar, "Close", self._close).grid(row=0, column=0, sticky="w")

        right = tk.Frame(bar, bg=t.NAVY)
        right.grid(row=0, column=1, sticky="e")
        _Button(right, "Export TXT", self._export_txt).pack(
            side="left", padx=(0, 6))
        _Button(right, "Export HTML", self._export_html,
                kind="primary").pack(side="left")

    # -- view toggle ------------------------------------------------------

    def _set_view(self, view: str) -> None:
        self._view = view
        self._render()

    def _toggle_tray(self) -> None:
        self._tray_open = not self._tray_open
        if self._tray_open:
            self._tray_body.grid()
        else:
            self._tray_body.grid_remove()
        self._render_tray()

    def _on_mousewheel(self, event) -> None:
        # Guard against a stale event arriving after the canvas is gone —
        # belt-and-braces alongside the Enter/Leave bind scoping.
        try:
            self._canvas.yview_scroll(int(-event.delta / 120), "units")
        except tk.TclError:
            pass

    # -- rendering --------------------------------------------------------

    def _render(self) -> None:
        """Redraw everything — main list, tray, counts, toggle states."""
        self._btn_aisle.set_active(self._view == "aisle")
        self._btn_recipe.set_active(self._view == "recipe")
        self._render_main_list()
        self._render_tray()
        self._update_count()

    def _render_main_list(self) -> None:
        for child in self._list_frame.winfo_children():
            child.destroy()

        kept = [ln for ln in self.lines if ln.kept]
        if not kept:
            tk.Label(self._list_frame,
                     text="\n  Everything's been set aside.\n  Nothing left "
                          "to export \u2014 move something back below.\n",
                     font=t.body(10), bg=t.NAVY_PANEL, fg=t.MUTED,
                     justify="left", anchor="w").pack(fill="x", padx=14,
                                                      pady=10)
            return

        # Group according to the active view.
        if self._view == "aisle":
            groups = review_lines_by_section(self.lines, self.profile,
                                             kept_only=True)
        else:
            groups = review_lines_by_recipe(self.lines, kept_only=True)

        for group_name, group_lines in groups.items():
            self._render_group(group_name, group_lines)

    def _render_group(self, name: str, lines: list[ReviewLine]) -> None:
        block = tk.Frame(self._list_frame, bg=t.NAVY_PANEL)
        block.pack(fill="x", padx=12, pady=(10, 0))

        head = tk.Frame(block, bg=t.NAVY_PANEL)
        head.pack(fill="x")
        tk.Label(head, text=name.upper(), font=t.display(13),
                 bg=t.NAVY_PANEL, fg=t.ORANGE, anchor="w").pack(side="left")
        tk.Label(head, text=f"  ({len(lines)})", font=t.body(9),
                 bg=t.NAVY_PANEL, fg=t.MUTED).pack(side="left")

        for line in lines:
            row = tk.Frame(block, bg=t.NAVY_PANEL)
            row.pack(fill="x", pady=1)

            # "Set aside" control — moves the line into the Already-Have tray.
            aside = tk.Label(row, text="\u2212", font=t.display(12),
                             bg=t.NAVY_PANEL, fg=t.MUTED, cursor="hand2",
                             width=2)
            aside.pack(side="left", padx=(6, 4))
            aside.bind("<Button-1>",
                       lambda e, ln=line: self._set_kept(ln, False))
            aside.bind("<Enter>", lambda e, w=aside: w.configure(fg=t.TEAL))
            aside.bind("<Leave>", lambda e, w=aside: w.configure(fg=t.MUTED))

            tk.Label(row, text=line.text, font=t.body(10), bg=t.NAVY_PANEL,
                     fg=t.INK, anchor="w", justify="left",
                     wraplength=440).pack(side="left", fill="x", expand=True)

            # In aisle view, show the source as a dim tag; in recipe view
            # it's redundant (the group header *is* the source).
            if self._view == "aisle" and line.sources != [MANUAL_SOURCE]:
                tk.Label(row, text=line.source_label, font=t.body(8),
                         bg=t.NAVY_PANEL, fg=t.BLUE, anchor="e").pack(
                    side="right", padx=(6, 10))

        tk.Frame(self._list_frame, bg=t.NAVY_LINE, height=1).pack(
            fill="x", padx=12, pady=(8, 0))

    def _render_tray(self) -> None:
        """Redraw the 'Already Have' toggle label and (if open) its contents."""
        set_aside = [ln for ln in self.lines if not ln.kept]
        arrow = "\u25be" if self._tray_open else "\u25b8"
        self._tray_toggle.configure(
            text=f"{arrow}  ALREADY HAVE  ({len(set_aside)})",
            fg=t.ORANGE if self._tray_open else t.MUTED)

        for child in self._tray_inner.winfo_children():
            child.destroy()
        if not self._tray_open:
            return

        if not set_aside:
            tk.Label(self._tray_inner,
                     text="  Nothing set aside yet.",
                     font=t.body(9), bg=t.NAVY_PANEL, fg=t.MUTED,
                     anchor="w").pack(fill="x", padx=10, pady=8)
            return

        for line in set_aside:
            row = tk.Frame(self._tray_inner, bg=t.NAVY_PANEL)
            row.pack(fill="x", pady=1, padx=4)
            # "Put back" control.
            back = tk.Label(row, text="\u002b", font=t.display(12),
                            bg=t.NAVY_PANEL, fg=t.MUTED, cursor="hand2",
                            width=2)
            back.pack(side="left", padx=(4, 4))
            back.bind("<Button-1>",
                      lambda e, ln=line: self._set_kept(ln, True))
            back.bind("<Enter>", lambda e, w=back: w.configure(fg=t.ORANGE))
            back.bind("<Leave>", lambda e, w=back: w.configure(fg=t.MUTED))
            tk.Label(row, text=line.text, font=t.body(9), bg=t.NAVY_PANEL,
                     fg=t.MUTED, anchor="w").pack(side="left", fill="x",
                                                  expand=True)

    def _update_count(self) -> None:
        kept = sum(1 for ln in self.lines if ln.kept)
        self._count_label.configure(text=f"{kept} to buy")

    # -- mutations --------------------------------------------------------

    def _set_kept(self, line: ReviewLine, kept: bool) -> None:
        """Move a line between the main list and the Already-Have tray."""
        line.kept = kept
        # If the user just set something aside and the tray is open, keep it
        # open so they see where it went; otherwise leave tray state alone.
        self._render()

    # -- export -----------------------------------------------------------

    def _has_anything_to_export(self) -> bool:
        if any(ln.kept for ln in self.lines):
            return True
        messagebox.showinfo(
            "Nothing to export",
            "Every item is in \u201cAlready Have.\u201d Move something back "
            "to the list first.", parent=self)
        return False

    def _export_html(self) -> None:
        if not self._has_anything_to_export():
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="Export HTML Shopping List",
            defaultextension=".html",
            initialfile="arcaisle_shopping_list.html",
            filetypes=[("HTML file", "*.html")],
        )
        if not path:
            return
        html_text = build_html_checklist(self.lines, self.profile)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(html_text)
        if messagebox.askyesno(
                "Exported", f"Saved {os.path.basename(path)}.\n\n"
                            "Open it in your browser now?", parent=self):
            webbrowser.open(f"file://{os.path.abspath(path)}")

    def _export_txt(self) -> None:
        if not self._has_anything_to_export():
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="Export Text Shopping List",
            defaultextension=".txt",
            initialfile="arcaisle_shopping_list.txt",
            filetypes=[("Text file", "*.txt")],
        )
        if not path:
            return
        text = build_text_list(self.lines, self.profile)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        messagebox.showinfo(
            "Exported", f"Saved {os.path.basename(path)}.", parent=self)


# -- small styled controls ------------------------------------------------
# Duplicated from app.py rather than imported, to keep this dialog free of a
# circular import back into the main window module.

class _Button(tk.Label):
    """Flat ArcReact-styled button. kind='primary' fills orange."""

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
        self.bind("<Button-1>", lambda e: self._command())
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    def _enter(self, _e):
        self.configure(bg=t.ORANGE_HOVER if self._primary else t.NAVY_LINE)

    def _leave(self, _e):
        self.configure(bg=t.ORANGE if self._primary else t.NAVY_PANEL)


class _Toggle(tk.Label):
    """A segmented-control-style toggle button (Aisle / Recipe)."""

    def __init__(self, parent, text, command):
        super().__init__(
            parent, text=text, font=t.display(10), padx=14, pady=6,
            cursor="hand2", highlightthickness=1,
            highlightbackground=t.NAVY_LINE)
        self._command = command
        self._active = False
        self.bind("<Button-1>", lambda e: self._command())
        self.set_active(False)

    def set_active(self, active: bool) -> None:
        self._active = active
        if active:
            self.configure(bg=t.ORANGE, fg=t.NAVY)
        else:
            self.configure(bg=t.NAVY_PANEL, fg=t.MUTED)
