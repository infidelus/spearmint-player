"""The graphic equaliser: presets, and the Equaliser window.

There are ten bands, from deep bass (30 Hz) on the left to the very top of
the treble (15 kHz) on the right, each adjustable by 12 dB either way. The
preamp lowers (or raises) the overall level before the equaliser. Boosting
bands can push loud music past the maximum and make it distort ("clip"),
so the presets that boost also turn the preamp down a little.

Your own presets can be saved alongside the built-in ones.
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from spearmint.dialogs import ask_text, confirm  # noqa: E402

BAND_LABELS = ("30", "60", "120", "240", "480", "950",
               "1.9k", "3.8k", "7.5k", "15k")
BAND_COUNT = len(BAND_LABELS)
GAIN_LIMIT = 12.0     # decibels either way
FLAT = "Flat"
CUSTOM_ID = "__custom__"

# Built-in presets: the ten band gains in dB, bass first.
PRESET_BANDS = {
    FLAT:             (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
    "Acoustic":       (4, 4, 3, 1, 2, 2, 3, 3, 3, 2),
    "Bass Boost":     (7, 6, 5, 3, 1, 0, 0, 0, 0, 0),
    "Bass Reducer":   (-6, -5, -4, -2, -1, 0, 0, 0, 0, 0),
    "Classical":      (5, 4, 3, 2, -1, -1, 0, 2, 3, 4),
    "Dance":          (4, 6, 5, 0, 2, 3, 5, 4, 3, 0),
    "Electronic":     (4, 4, 1, 0, -2, 2, 1, 1, 4, 5),
    "Hip-Hop":        (5, 5, 2, 3, -1, -1, 1, -1, 2, 3),
    "Jazz":           (4, 3, 1, 2, -2, -2, 0, 1, 3, 4),
    "Loudness":       (6, 4, 0, 0, -2, 0, -1, -5, 5, 1),
    "Pop":            (-1, -1, 0, 2, 4, 4, 2, 0, -1, -2),
    "Rock":           (5, 4, 3, 1, -1, -1, 1, 2, 3, 4),
    "Small Speakers": (6, 5, 4, 2, 1, 0, 0, -1, -2, -3),
    "Spoken Word":    (-3, -1, 0, 1, 3, 4, 4, 3, 1, -2),
    "Treble Boost":   (0, 0, 0, 0, 0, 1, 3, 5, 6, 7),
    "Vocal":          (-2, -3, -3, 1, 4, 4, 3, 1, 0, -2),
}


def headroom_for(bands):
    """A preamp setting that leaves room for the biggest boost, so loud
    passages do not distort: half the largest boost, turned down."""
    boost = max([0.0] + [float(b) for b in bands])
    return -round(boost) / 2      # half the boost, to the nearest 0.5 dB


def builtin_presets():
    return {name: {"bands": list(bands), "preamp": headroom_for(bands)}
            for name, bands in PRESET_BANDS.items()}


def all_presets(settings):
    """Built-in presets followed by the user's own, as {name: preset}."""
    presets = builtin_presets()
    for name, preset in (settings.get("eq_custom_presets") or {}).items():
        if name not in presets:
            presets[name] = preset
    return presets


def _clean(bands, preamp):
    bands = [max(-GAIN_LIMIT, min(GAIN_LIMIT, float(b)))
             for b in list(bands or [])[:BAND_COUNT]]
    bands += [0.0] * (BAND_COUNT - len(bands))
    preamp = max(-GAIN_LIMIT, min(GAIN_LIMIT, float(preamp or 0)))
    return bands, preamp


def apply_settings(player, settings):
    """Set the player's equaliser from the saved settings."""
    if settings.get("eq_enabled"):
        bands, preamp = _clean(settings.get("eq_bands"),
                               settings.get("eq_preamp"))
    else:
        bands, preamp = [0.0] * BAND_COUNT, 0.0
    for band, gain in enumerate(bands):
        player.set_equaliser_band(band, gain)
    player.set_preamp(preamp)


def _same(a, b):
    return all(abs(float(x) - float(y)) < 0.01 for x, y in zip(a, b))


class EqualiserWindow(Gtk.Window):
    """A small window of sliders. Changes are heard straight away."""

    def __init__(self, parent, settings, player):
        super().__init__(title="Equaliser", transient_for=parent)
        self.settings = settings
        self.player = player
        self._updating = False
        self._save_timeout = 0
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.set_resizable(False)
        self.set_destroy_with_parent(True)
        # Closing the window just hides it, ready for next time.
        self.connect("delete-event", self._on_delete)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        outer.set_border_width(12)
        self.add(outer)

        # Top row: on/off, preset, and preset buttons
        top = Gtk.Box(spacing=6)
        outer.pack_start(top, False, False, 0)
        self.enable_switch = Gtk.Switch()
        self.enable_switch.set_valign(Gtk.Align.CENTER)
        self.enable_switch.set_tooltip_text("Turn the equaliser on or off")
        self.enable_switch.connect("notify::active", self._on_enabled)
        enable_label = Gtk.Label.new_with_mnemonic("_Equaliser")
        enable_label.set_mnemonic_widget(self.enable_switch)
        top.pack_start(enable_label, False, False, 0)
        top.pack_start(self.enable_switch, False, False, 0)

        preset_label = Gtk.Label.new_with_mnemonic("_Preset:")
        preset_label.set_margin_start(18)
        self.preset_combo = Gtk.ComboBoxText()
        self.preset_combo.set_size_request(170, -1)
        preset_label.set_mnemonic_widget(self.preset_combo)
        self.preset_combo.connect("changed", self._on_preset_chosen)
        top.pack_start(preset_label, False, False, 0)
        top.pack_start(self.preset_combo, False, False, 0)

        self.reset_button = Gtk.Button.new_with_mnemonic("_Reset")
        self.reset_button.set_tooltip_text("Set every slider back to 0")
        self.reset_button.connect("clicked", lambda *_: self.reset())
        self.delete_button = Gtk.Button.new_with_mnemonic("_Delete")
        self.delete_button.set_tooltip_text("Delete this saved preset")
        self.delete_button.connect("clicked", lambda *_: self.delete_preset())
        self.save_button = Gtk.Button.new_with_mnemonic("_Save…")
        self.save_button.set_tooltip_text(
            "Save these settings as a preset of your own")
        self.save_button.connect("clicked", lambda *_: self.save_preset())
        for button in (self.reset_button, self.delete_button,
                       self.save_button):
            top.pack_end(button, False, False, 0)

        # The sliders
        self.sliders_box = Gtk.Box(spacing=2)
        outer.pack_start(self.sliders_box, True, True, 0)
        self.preamp_scale, self.preamp_value = self._slider(
            "Preamp", "Overall level before the equaliser")
        self.sliders_box.pack_start(Gtk.Separator(
            orientation=Gtk.Orientation.VERTICAL), False, False, 8)
        self.band_scales = []
        self.band_values = []
        for label in BAND_LABELS:
            scale, value = self._slider(label, f"{label}Hz")
            self.band_scales.append(scale)
            self.band_values.append(value)

        hint = Gtk.Label(
            label="Frequencies in hertz: bass on the left, treble on the "
                  "right. Double-click a slider to set it back to 0.",
            xalign=0, wrap=True)
        hint.get_style_context().add_class("dim-label")
        outer.pack_start(hint, False, False, 0)

        self._fill_presets()
        self._load_from_settings()
        outer.show_all()

    # ---- building -------------------------------------------------------

    def _slider(self, label_text, tooltip):
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        value = Gtk.Label(label="0.0")
        value.set_width_chars(5)
        value.get_style_context().add_class("dim-label")
        scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.VERTICAL, -GAIN_LIMIT, GAIN_LIMIT, 0.5)
        scale.set_inverted(True)         # + at the top
        scale.set_draw_value(False)
        scale.set_size_request(-1, 200)
        scale.add_mark(0, Gtk.PositionType.RIGHT, None)
        scale.set_tooltip_text(tooltip)
        scale.connect("value-changed", self._on_slider_moved)
        scale.connect("button-press-event", self._on_slider_pressed)
        label = Gtk.Label(label=label_text)
        column.pack_start(value, False, False, 0)
        column.pack_start(scale, True, True, 0)
        column.pack_start(label, False, False, 0)
        self.sliders_box.pack_start(column, False, False, 0)
        return scale, value

    def _fill_presets(self, select=None):
        self._updating = True
        self.preset_combo.remove_all()
        for name in all_presets(self.settings):
            self.preset_combo.append(name, name)
        self._updating = False
        if select:
            self.preset_combo.set_active_id(select)

    def _load_from_settings(self):
        s = self.settings
        bands, preamp = _clean(s.get("eq_bands"), s.get("eq_preamp"))
        self._updating = True
        self.enable_switch.set_active(bool(s.get("eq_enabled")))
        self._set_sliders(bands, preamp)
        self._updating = False
        self._show_matching_preset(s.get("eq_preset"))
        self._update_sensitivity()

    def _set_sliders(self, bands, preamp):
        was_updating, self._updating = self._updating, True
        for scale, gain in zip(self.band_scales, bands):
            scale.set_value(gain)
        self.preamp_scale.set_value(preamp)
        self._updating = was_updating
        self._show_values()

    # ---- reading the sliders ------------------------------------------

    def current_bands(self):
        return [scale.get_value() for scale in self.band_scales]

    def _show_values(self):
        for scale, label in zip(self.band_scales + [self.preamp_scale],
                                self.band_values + [self.preamp_value]):
            label.set_text(f"{scale.get_value():+.1f}"
                           if scale.get_value() else "0.0")

    def _show_matching_preset(self, preferred=None):
        """Select the preset the sliders match, or 'Custom' if none."""
        presets = all_presets(self.settings)
        bands = self.current_bands()
        preamp = self.preamp_scale.get_value()
        names = list(presets)
        if preferred in presets:
            names.insert(0, preferred)
        match = None
        for name in names:
            preset = presets[name]
            if _same(preset["bands"], bands) and \
                    abs(preset["preamp"] - preamp) < 0.01:
                match = name
                break
        self._updating = True
        if match:
            if self._custom_index() >= 0:
                self.preset_combo.remove(self._custom_index())
            self.preset_combo.set_active_id(match)
        else:
            if self._custom_index() < 0:
                self.preset_combo.prepend(CUSTOM_ID, "Custom")
            self.preset_combo.set_active_id(CUSTOM_ID)
        self._updating = False
        self.settings.set("eq_preset", match or "")
        self._update_sensitivity()

    def _custom_index(self):
        """Where the 'Custom' entry is in the preset list, or -1."""
        id_column = self.preset_combo.get_id_column()
        for index, row in enumerate(self.preset_combo.get_model()):
            if row[id_column] == CUSTOM_ID:
                return index
        return -1

    def _update_sensitivity(self):
        enabled = self.enable_switch.get_active()
        self.sliders_box.set_sensitive(enabled)
        self.preset_combo.set_sensitive(enabled)
        self.reset_button.set_sensitive(enabled)
        self.save_button.set_sensitive(enabled)
        custom = self.settings.get("eq_custom_presets") or {}
        self.delete_button.set_sensitive(
            enabled and self.preset_combo.get_active_id() in custom)

    # ---- reacting to changes ------------------------------------------

    def _apply(self):
        """Send the sliders to the player and remember them."""
        self.settings.set("eq_bands", self.current_bands())
        self.settings.set("eq_preamp", self.preamp_scale.get_value())
        apply_settings(self.player, self.settings)
        if self._save_timeout:
            GLib.source_remove(self._save_timeout)
        self._save_timeout = GLib.timeout_add_seconds(1, self._save)

    def _save(self):
        self._save_timeout = 0
        self.settings.save()
        return False

    def _on_enabled(self, switch, _param):
        if self._updating:
            return
        self.settings.set("eq_enabled", switch.get_active())
        self._update_sensitivity()
        self._apply()

    def _on_slider_moved(self, _scale):
        self._show_values()
        if self._updating:
            return
        self._apply()
        self._show_matching_preset()

    def _on_slider_pressed(self, scale, event):
        # A double-click puts a slider back to 0.
        if event.type == Gdk.EventType._2BUTTON_PRESS:
            scale.set_value(0)
            return True
        return False

    def _on_preset_chosen(self, combo):
        if self._updating:
            return
        name = combo.get_active_id()
        preset = all_presets(self.settings).get(name)
        if preset is None:
            return
        bands, preamp = _clean(preset["bands"], preset["preamp"])
        self._set_sliders(bands, preamp)
        self._apply()
        self._show_matching_preset(name)

    # ---- preset buttons ----------------------------------------------

    def reset(self):
        self._set_sliders([0.0] * BAND_COUNT, 0.0)
        self._apply()
        self._show_matching_preset(FLAT)

    def save_preset(self):
        current = self.preset_combo.get_active_id()
        custom = dict(self.settings.get("eq_custom_presets") or {})
        default = current if current in custom else "My Preset"
        name = ask_text(self, "Save Preset", "Name of the preset:",
                        default, "_Save")
        if not name:
            return
        if name in PRESET_BANDS or name == "Custom":
            name = f"{name} (mine)"
        custom[name] = {"bands": self.current_bands(),
                        "preamp": self.preamp_scale.get_value()}
        self.settings.set("eq_custom_presets", custom)
        self.settings.save()
        self._fill_presets()
        self._show_matching_preset(name)

    def delete_preset(self):
        name = self.preset_combo.get_active_id()
        custom = dict(self.settings.get("eq_custom_presets") or {})
        if name not in custom:
            return
        if not confirm(self, f"Delete the preset “{name}”?",
                       "The equaliser settings will stay as they are.",
                       "_Delete"):
            return
        del custom[name]
        self.settings.set("eq_custom_presets", custom)
        self.settings.save()
        self._fill_presets()
        self._show_matching_preset()

    def _on_delete(self, *_args):
        self._save()
        self.hide()
        return True
