"""The store-layout editor — a modal dialog for managing store profiles.

Lets the user create named stores, rename or delete them, and reorder the
aisle sections within each one to match how that store is physically laid
out. Changes are saved to the StoreLibrary (and thus to disk) as they're
made, so closing the dialog never loses anything.

Reordering uses simple Move Up / Move Down buttons rather than true
drag-and-drop: Tkinter has no native drag support for listboxes, and the
button approach is unambiguous, keyboard-friendly, and far less code to
get right.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog

from . import theme as t
from .stores import StoreLibrary


class StoreEditor(tk.Toplevel):
    """Modal dialog for editing the store-profile library.

    Construct it with the shared StoreLibrary and the parent window; it
    mutates the library in place. After it closes, the caller should
    refresh anything that depends on the store list (the main window's
    store dropdown).
    """

    def __init__(self, parent: tk.Tk, library: StoreLibrary):
        super().__init__(parent)
        self.library = library
        self.title("ArcAisle — Store Layouts")
        self.configure(bg=t.NAVY)
        self.geometry("680x500")
        self.minsize(620, 460)

        # Modal: grab focus, block the parent until closed.
        self.transient(parent)
        self.grab_set()

        self._selected_store: str | None = None
        self._build()
        self._refresh_store_list()

        # Center on the parent window.
        self.update_idletasks()
        px, py = parent.winfo_x(), parent.winfo_y()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        x = px + (pw - self.winfo_width()) // 2
        y = py + (ph - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    # -- layout -----------------------------------------------------------

    def _build(self) -> None:
        self.grid_columnconfigure(0, weight=0, minsize=220)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Header gets its own frame with title and subtitle stacked in
        # separate rows — gridding both into one row of the parent made
        # them overlap and clipped the title.
        header = tk.Frame(self, bg=t.NAVY)
        header.grid(row=0, column=0, columnspan=2, sticky="ew",
                    padx=18, pady=(14, 4))
        tk.Label(header, text="STORE LAYOUTS", font=t.display(20),
                 bg=t.NAVY, fg=t.INK, anchor="w").pack(fill="x")
        tk.Label(header,
                 text="Reorder each store's aisles to match how you actually "
                      "walk it. Your shopping lists sort to match.",
                 font=t.body(9), bg=t.NAVY, fg=t.MUTED, justify="left",
                 wraplength=620, anchor="w").pack(fill="x", pady=(2, 0))

        self._build_store_column()
        self._build_section_column()

        # Bottom bar: just a Done button — everything autosaves.
        bar = tk.Frame(self, bg=t.NAVY)
        bar.grid(row=2, column=0, columnspan=2, sticky="ew", padx=18,
                 pady=(8, 14))
        bar.grid_columnconfigure(0, weight=1)
        tk.Label(bar, text="Changes save automatically.", font=t.body(8),
                 bg=t.NAVY, fg=t.MUTED).grid(row=0, column=0, sticky="w")
        _Button(bar, "Done", self.destroy, kind="primary").grid(
            row=0, column=1, sticky="e")

    def _build_store_column(self) -> None:
        col = tk.Frame(self, bg=t.NAVY)
        col.grid(row=1, column=0, sticky="nsew", padx=(18, 9), pady=10)
        col.grid_rowconfigure(1, weight=1)
        col.grid_columnconfigure(0, weight=1)

        tk.Label(col, text="STORES", font=t.display(13), bg=t.NAVY,
                 fg=t.ORANGE).grid(row=0, column=0, sticky="w", pady=(0, 4))

        # The list of store names.
        list_wrap = tk.Frame(col, bg=t.NAVY_LINE, highlightthickness=0)
        list_wrap.grid(row=1, column=0, sticky="nsew")
        self.store_list = tk.Listbox(
            list_wrap, font=t.body(10), bg=t.NAVY_INPUT, fg=t.INK,
            selectbackground=t.ORANGE, selectforeground=t.NAVY,
            relief="flat", borderwidth=0, highlightthickness=1,
            highlightbackground=t.NAVY_LINE, activestyle="none",
            exportselection=False,
        )
        self.store_list.pack(fill="both", expand=True, padx=1, pady=1)
        self.store_list.bind("<<ListboxSelect>>", self._on_store_select)

        btns = tk.Frame(col, bg=t.NAVY)
        btns.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        btns.grid_columnconfigure((0, 1, 2), weight=1)
        _Button(btns, "New", self._new_store).grid(
            row=0, column=0, sticky="ew", padx=(0, 3))
        _Button(btns, "Rename", self._rename_store).grid(
            row=0, column=1, sticky="ew", padx=3)
        _Button(btns, "Delete", self._delete_store).grid(
            row=0, column=2, sticky="ew", padx=(3, 0))

    def _build_section_column(self) -> None:
        col = tk.Frame(self, bg=t.NAVY)
        col.grid(row=1, column=1, sticky="nsew", padx=(9, 18), pady=10)
        col.grid_rowconfigure(1, weight=1)
        col.grid_columnconfigure(0, weight=1)

        self.section_header = tk.Label(
            col, text="AISLE ORDER", font=t.display(13), bg=t.NAVY,
            fg=t.ORANGE)
        self.section_header.grid(row=0, column=0, sticky="w", pady=(0, 4))

        list_wrap = tk.Frame(col, bg=t.NAVY_LINE)
        list_wrap.grid(row=1, column=0, sticky="nsew")
        self.section_list = tk.Listbox(
            list_wrap, font=t.body(10), bg=t.NAVY_INPUT, fg=t.INK,
            selectbackground=t.ORANGE, selectforeground=t.NAVY,
            relief="flat", borderwidth=0, highlightthickness=1,
            highlightbackground=t.NAVY_LINE, activestyle="none",
            exportselection=False,
        )
        self.section_list.pack(fill="both", expand=True, padx=1, pady=1)

        btns = tk.Frame(col, bg=t.NAVY)
        btns.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        btns.grid_columnconfigure((0, 1, 2), weight=1)
        _Button(btns, "\u25b2  Move Up", lambda: self._move(-1)).grid(
            row=0, column=0, sticky="ew", padx=(0, 3))
        _Button(btns, "\u25bc  Move Down", lambda: self._move(1)).grid(
            row=0, column=1, sticky="ew", padx=3)
        _Button(btns, "Reset Order", self._reset_order).grid(
            row=0, column=2, sticky="ew", padx=(3, 0))

    # -- store list handlers ---------------------------------------------

    def _refresh_store_list(self, select: str | None = None) -> None:
        self.store_list.delete(0, "end")
        names = self.library.names()
        for name in names:
            self.store_list.insert("end", name)
        # Decide what to select: explicit request, else keep current, else first.
        target = select or self._selected_store or (names[0] if names else None)
        if target in names:
            idx = names.index(target)
            self.store_list.selection_set(idx)
            self.store_list.see(idx)
            self._selected_store = target
            self._refresh_section_list()

    def _on_store_select(self, _event=None) -> None:
        sel = self.store_list.curselection()
        if not sel:
            return
        self._selected_store = self.store_list.get(sel[0])
        self._refresh_section_list()

    def _new_store(self) -> None:
        name = simpledialog.askstring(
            "New Store", "Name this store layout:", parent=self)
        if name is None:
            return
        profile = self.library.add(name)
        if profile is None:
            messagebox.showwarning(
                "Can't add store",
                "That name is blank or already in use.", parent=self)
            return
        self._refresh_store_list(select=profile.name)

    def _rename_store(self) -> None:
        if self._selected_store is None:
            return
        new = simpledialog.askstring(
            "Rename Store", "New name:", parent=self,
            initialvalue=self._selected_store)
        if new is None:
            return
        if not self.library.rename(self._selected_store, new):
            messagebox.showwarning(
                "Can't rename",
                "That name is blank or already in use.", parent=self)
            return
        self._refresh_store_list(select=new.strip())

    def _delete_store(self) -> None:
        if self._selected_store is None:
            return
        if not messagebox.askyesno(
                "Delete Store",
                f"Delete the layout for \"{self._selected_store}\"?",
                parent=self):
            return
        if not self.library.delete(self._selected_store):
            messagebox.showwarning(
                "Can't delete",
                "You need at least one store layout.", parent=self)
            return
        self._selected_store = None
        self._refresh_store_list()

    # -- section list handlers -------------------------------------------

    def _refresh_section_list(self) -> None:
        self.section_list.delete(0, "end")
        if self._selected_store is None:
            self.section_header.configure(text="AISLE ORDER")
            return
        profile = self.library.get(self._selected_store)
        if profile is None:
            return
        self.section_header.configure(
            text=f"AISLE ORDER — {self._selected_store.upper()}")
        for i, section in enumerate(profile.sections, start=1):
            self.section_list.insert("end", f"  {i}.  {section}")

    def _current_sections(self) -> list[str]:
        """Read the section order back out of the listbox (strips numbering)."""
        items = []
        for raw in self.section_list.get(0, "end"):
            # Format is "  N.  Section Name" — split off everything up to
            # the first ". " and take the remainder.
            after = raw.split(".", 1)[1] if "." in raw else raw
            items.append(after.strip())
        return items

    def _move(self, direction: int) -> None:
        """Move the selected section up (-1) or down (+1) by one position."""
        if self._selected_store is None:
            return
        sel = self.section_list.curselection()
        if not sel:
            return
        idx = sel[0]
        new_idx = idx + direction
        sections = self._current_sections()
        if not (0 <= new_idx < len(sections)):
            return
        sections[idx], sections[new_idx] = sections[new_idx], sections[idx]
        self.library.update_sections(self._selected_store, sections)
        self._refresh_section_list()
        self.section_list.selection_set(new_idx)
        self.section_list.see(new_idx)

    def _reset_order(self) -> None:
        if self._selected_store is None:
            return
        from .stores import DEFAULT_SECTIONS
        self.library.update_sections(
            self._selected_store, list(DEFAULT_SECTIONS))
        self._refresh_section_list()


# A compact button matching the main window's style, duplicated here so the
# dialog has no import dependency on app.py (which would be circular).
class _Button(tk.Label):
    """Flat ArcReact-styled button. kind='primary' fills orange."""

    def __init__(self, parent, text, command, kind: str = "ghost"):
        primary = kind == "primary"
        super().__init__(
            parent, text=text, font=t.display(10),
            bg=t.ORANGE if primary else t.NAVY_PANEL,
            fg=t.NAVY if primary else t.INK,
            padx=12, pady=7, cursor="hand2",
            highlightbackground=t.ORANGE if primary else t.NAVY_LINE,
            highlightthickness=1,
        )
        self._command = command
        self._primary = primary
        self.bind("<Button-1>", lambda e: self._command())
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    def _enter(self, _e):
        self.configure(bg=t.ORANGE_HOVER if self._primary else t.NAVY_LINE)

    def _leave(self, _e):
        self.configure(bg=t.ORANGE if self._primary else t.NAVY_PANEL)
