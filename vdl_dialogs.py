"""
vdl_dialogs.py - VDL's small shared dialogs: a sheet of choices, a text
prompt and a yes/no confirmation (used by the Library, Spaces and subtitle
menus).

v2.9.0 (WP4): moved unchanged from Root in main.py. DialogsMixin is a plain
mixin of Root: the methods run with the same `self` (the Root widget) as
before; it has no state, no __init__ and no Kivy properties of its own.
"""

from kivy.clock import Clock
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.modalview import ModalView
from kivy.utils import get_color_from_hex as hexc

import vdl_ui as ui
from vdl_i18n import tr


class DialogsMixin:
    """Root's dialog helpers (moved unchanged from main.py)."""

    def _sheet(self, title, buttons, note="", on_dismiss=None):
        """A list of choices. buttons: [(text, callback, style)] - style 'primary'/'ghost'/'' (label).
        on_dismiss: called when the sheet is closed without choosing anything."""
        from kivy.uix.label import Label
        from kivy.uix.scrollview import ScrollView
        sheet = ModalView(size_hint=(0.92, None), background="", background_color=hexc(ui.SURFACE),
                          overlay_color=(0, 0, 0, 0.7))
        chosen = []
        if on_dismiss:
            sheet.bind(on_dismiss=lambda *a: None if chosen else on_dismiss())
        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(16), size_hint_y=None)
        box.bind(minimum_height=box.setter("height"))
        if title:
            head = Label(text=title, bold=True, font_size="15sp", color=hexc(ui.WHITE), size_hint_y=None,
                         height=dp(32), halign="left", valign="middle", shorten=True)
            head.bind(size=lambda w, v: setattr(w, "text_size", v))
            box.add_widget(head)
        if note:
            info = Label(text=note, font_size="12sp", color=hexc(ui.MUTED), size_hint_y=None,
                         halign="left", valign="top")
            info.bind(width=lambda w, v: setattr(w, "text_size", (v, None)),
                      texture_size=lambda w, v: setattr(w, "height", v[1]))
            box.add_widget(info)
        for text, callback, style in buttons:
            if callback is None:
                label = Label(text=text, font_size="13sp", color=hexc(ui.SILVER), size_hint_y=None,
                              height=dp(28), halign="left", valign="middle", shorten=True)
                label.bind(size=lambda w, v: setattr(w, "text_size", v))
                box.add_widget(label)
                continue
            button = ui.FlatButton(text=text, size_hint_y=None, height=dp(48), font_size="14sp")
            button.style = style or "ghost"
            button.bind(on_release=lambda b, cb=callback: (chosen.append(1), sheet.dismiss(), cb()))
            box.add_widget(button)
        scroll = ScrollView(do_scroll_x=False)
        scroll.add_widget(box)
        sheet.add_widget(scroll)
        sheet.height = min(Window.height * 0.85, box.height + dp(4)) if box.height else dp(300)
        box.bind(height=lambda w, v: setattr(sheet, "height", min(Window.height * 0.85, v + dp(4))))
        sheet.open()
        return sheet

    def _ask_text(self, title, text, ok_label, on_ok):
        from kivy.uix.textinput import TextInput
        sheet = ModalView(size_hint=(0.92, None), height=dp(176), background="",
                          background_color=hexc(ui.SURFACE), overlay_color=(0, 0, 0, 0.7))
        box = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(16))
        from kivy.uix.label import Label
        head = Label(text=title, bold=True, font_size="15sp", color=hexc(ui.WHITE), size_hint_y=None,
                     height=dp(28), halign="left", valign="middle")
        head.bind(size=lambda w, v: setattr(w, "text_size", v))
        field = TextInput(text=text, multiline=False, size_hint_y=None, height=dp(44), font_size="15sp",
                          background_normal="", background_active="", background_color=hexc(ui.LINE),
                          foreground_color=hexc(ui.WHITE), cursor_color=hexc(ui.SILVER),
                          padding=(dp(12), dp(11)))
        row = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
        cancel = ui.FlatButton(text=tr("Cancel"))
        ok = ui.FlatButton(text=ok_label)
        ok.style = "primary"

        def done(*_):
            sheet.dismiss()
            on_ok(field.text)
        cancel.bind(on_release=lambda b: sheet.dismiss())
        ok.bind(on_release=done)
        field.bind(on_text_validate=done)
        row.add_widget(cancel)
        row.add_widget(ok)
        for w in (head, field, row):
            box.add_widget(w)
        sheet.add_widget(box)
        sheet.open()
        Clock.schedule_once(lambda dt: setattr(field, "focus", True), 0.2)

    def _confirm(self, title, note, ok_label, on_ok):
        self._sheet(title, [(ok_label, on_ok, "primary"), (tr("Cancel"), lambda: None, "ghost")], note=note)

    def _confirm_danger(self, title, note, ok_label, on_ok):
        """(v3.0) A confirmation for something that can't be undone: Cancel first, the action in red."""
        self._sheet(title, [(tr("Cancel"), lambda: None, "ghost"), (ok_label, on_ok, "danger")], note=note)
