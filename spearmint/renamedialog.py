"""The Rename Files window.

You choose a pattern for the file names and/or one for the album folders,
and the list underneath shows exactly what would happen, updating as you
type. Anything that would go wrong (two files getting the same name, a
name that already exists, a pattern that would move files out of your
music folder) is shown in the list, and the Rename button stays greyed
out until it is sorted.
"""

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from spearmint import renamer  # noqa: E402

HELP_TEXT = (
    "<b>Fields:</b> %title%  %artist%  %albumartist%  %album%  %year%  "
    "%track%  %tracktotal%  %discnumber%  %disctotal%  %genre%  "
    "%composer%\n"
    "<b>Functions:</b> $num(%track%,2) pads to two digits (03) · "
    "$lower(…) · $upper(…) · $title(…) · $left(…,n) · "
    "$if(%disc%,yes,no)\n"
    "<b>Folders:</b> each / is one folder level, counted up from the file. "
    "%albumartist%/%album% renames the album folder and the artist folder "
    "above it. End with /disc %discnumber% to put each disc in a folder "
    "of its own inside the album folder.\n"
    "The file extension is kept, and the characters / \\ * ? \" | : are "
    "removed from names."
)
MAX_SAVED_PATTERNS = 12


class RenameDialog(Gtk.Dialog):

    def __init__(self, parent, files, settings, roots):
        count = len(files)
        super().__init__(title=f"Rename Files ({count:,} "
                               f"track{'s' if count != 1 else ''})",
                         transient_for=parent, modal=True)
        self.files = files
        self.settings = settings
        self.roots = renamer.with_real_paths(roots)
        self.plan = None
        self._timeout = 0
        self.set_default_size(860, 560)
        self.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        self.rename_button = self.add_button("_Rename",
                                             Gtk.ResponseType.OK)
        self.rename_button.get_style_context().add_class("suggested-action")

        box = self.get_content_area()
        box.set_border_width(12)
        box.set_spacing(8)

        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        box.pack_start(grid, False, False, 0)
        self.file_check, self.file_combo = self._pattern_row(
            grid, 0, "Rename _files:", "rename_files",
            "rename_file_patterns", renamer.DEFAULT_FILE_PATTERNS)
        self.folder_check, self.folder_combo = self._pattern_row(
            grid, 1, "Rename f_olders:", "rename_folders",
            "rename_folder_patterns", renamer.DEFAULT_FOLDER_PATTERNS)

        expander = Gtk.Expander.new_with_mnemonic("Pattern _help")
        help_label = Gtk.Label(xalign=0, wrap=True)
        help_label.set_markup(HELP_TEXT.replace("&", "&amp;"))
        help_label.set_margin_top(4)
        help_label.get_style_context().add_class("dim-label")
        expander.add(help_label)
        box.pack_start(expander, False, False, 0)

        self.summary = Gtk.Label(xalign=0)
        box.pack_start(self.summary, False, False, 4)

        # Preview: icon, now, will be, problem, colour
        self.store = Gtk.ListStore(str, str, str, str)
        view = Gtk.TreeView(model=self.store)
        view.set_enable_search(False)
        icon = Gtk.CellRendererPixbuf()
        view.append_column(Gtk.TreeViewColumn("", icon, icon_name=0))
        for title, index in (("Now", 1), ("Will be", 2)):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.START)
            column = Gtk.TreeViewColumn(title, renderer, text=index)
            column.set_expand(True)
            column.set_resizable(True)
            if index == 2:
                column.set_cell_data_func(renderer, self._style_new_name)
            view.append_column(column)
        view.set_tooltip_column(3)
        scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroller.add(view)
        box.pack_start(scroller, True, True, 0)

        self.notes = Gtk.Label(xalign=0, wrap=True)
        self.notes.get_style_context().add_class("dim-label")
        box.pack_start(self.notes, False, False, 0)

        self._closed = False
        self.connect("response", self._finish_update)
        self.connect("destroy", self._on_destroy)
        self.show_all()
        self._update()

    def _finish_update(self, *_args):
        """If the window is closed moments after a change, bring the plan
        up to date first rather than leaving it for later."""
        if self._timeout:
            GLib.source_remove(self._timeout)
            self._update()

    def _on_destroy(self, *_args):
        self._closed = True
        if self._timeout:
            GLib.source_remove(self._timeout)
            self._timeout = 0

    # ---- building -------------------------------------------------------

    def _pattern_row(self, grid, row, label, enabled_key, patterns_key,
                     defaults):
        check = Gtk.CheckButton.new_with_mnemonic(label)
        check.set_active(bool(self.settings.get(enabled_key)))
        combo = Gtk.ComboBoxText.new_with_entry()
        combo.set_hexpand(True)
        saved = list(self.settings.get(patterns_key) or [])
        for pattern in saved + [d for d in defaults if d not in saved]:
            combo.append_text(pattern)
        combo.set_active(0)
        check.connect("toggled", lambda *_: self._changed())
        combo.get_child().connect("changed", lambda *_: self._changed())
        grid.attach(check, 0, row, 1, 1)
        grid.attach(combo, 1, row, 1, 1)
        return check, combo

    @staticmethod
    def _style_new_name(column, renderer, model, it, _data):
        """New names in bold, shortened at the start so the file name
        shows; problems in normal type, shortened at the end so the
        explanation can be read (the whole of it is in the tooltip)."""
        problem = model[it][0] == "dialog-warning-symbolic"
        renderer.set_property("weight", Pango.Weight.NORMAL if problem
                              else Pango.Weight.BOLD)
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END
                              if problem else Pango.EllipsizeMode.START)

    # ---- updating the preview -------------------------------------------

    def file_pattern(self):
        if not self.file_check.get_active():
            return None
        return self.file_combo.get_child().get_text().strip() or None

    def folder_pattern(self):
        if not self.folder_check.get_active():
            return None
        return self.folder_combo.get_child().get_text().strip() or None

    def _changed(self):
        if self._closed:
            return
        self.file_combo.set_sensitive(self.file_check.get_active())
        self.folder_combo.set_sensitive(self.folder_check.get_active())
        if self._timeout:
            GLib.source_remove(self._timeout)
        self._timeout = GLib.timeout_add(250, self._update)

    def _short(self, path):
        """A path relative to its music folder, to keep the list tidy."""
        root = renamer.music_folder_for(path, self.roots)
        return path[len(root) + 1:] if root else path

    def _update(self):
        self._timeout = 0
        self.file_combo.set_sensitive(self.file_check.get_active())
        self.folder_combo.set_sensitive(self.folder_check.get_active())
        self.plan = plan = renamer.plan_rename(
            self.files, self.file_pattern(), self.folder_pattern(),
            roots=self.roots)
        self.store.clear()

        for old, new in plan.folder_moves:
            self.store.append(["folder-symbolic", self._short(old) + "/",
                               self._short(new) + "/",
                               "This folder is renamed, with everything "
                               "in it"])
        for folder, message in plan.problems.items():
            if folder not in dict(plan.rows):
                self.store.append(["dialog-warning-symbolic",
                                   self._short(folder), message, message])
        unchanged = 0
        for old, new in plan.rows:
            if old in plan.problems:
                self.store.append(["dialog-warning-symbolic",
                                   self._short(old), plan.problems[old],
                                   plan.problems[old]])
            elif old != new:
                self.store.append(["audio-x-generic-symbolic",
                                   self._short(old), self._short(new), ""])
            else:
                unchanged += 1

        problems = len(plan.problems)
        changing = sum(1 for old, new in plan.rows if old != new)
        if problems:
            self.summary.set_markup(
                f"<b>{problems:,} problem{'s' if problems != 1 else ''} "
                f"to sort out first</b> – hover over a line for details.")
        elif not plan.has_changes:
            self.summary.set_markup(
                "<b>Nothing would change.</b> The names already match the "
                "pattern.")
        else:
            parts = [f"{changing:,} file{'s' if changing != 1 else ''} "
                     f"renamed or moved"]
            if plan.folder_moves:
                folders = len(plan.folder_moves)
                parts.append(f"{folders:,} folder"
                             f"{'s' if folders != 1 else ''} renamed")
            if unchanged:
                parts.append(f"{unchanged:,} already right")
            self.summary.set_markup("<b>" + ", ".join(parts) + "</b>")
        self.notes.set_text("\n".join(plan.notes))
        self.notes.set_visible(bool(plan.notes))
        self.rename_button.set_sensitive(plan.has_changes and not problems)
        return False

    # ---- remembering patterns -----------------------------------------

    def remember_patterns(self):
        for key, enabled_key, check, pattern in (
                ("rename_file_patterns", "rename_files", self.file_check,
                 self.file_pattern()),
                ("rename_folder_patterns", "rename_folders",
                 self.folder_check, self.folder_pattern())):
            self.settings.set(enabled_key, check.get_active())
            if pattern:
                saved = [p for p in (self.settings.get(key) or [])
                         if p != pattern]
                self.settings.set(key, ([pattern] + saved)
                                  [:MAX_SAVED_PATTERNS])
        self.settings.save()
