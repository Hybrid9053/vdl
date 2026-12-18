"""
vdl_ui.py - VDL's look (v2.6): colours, icons, widgets and the screen layout.

Identity: near-black background, graphite surfaces, silver for primary actions
and progress, white text, one restrained red for errors only. The icons are
VDL's own simple line drawings (no icon font or third-party artwork).

Destinations - Collect (bring links in), Live TV (v3.1, vdl_live_ui.py), Plan
(v3.0), Activity (in progress / needs attention) and Library (finished) - plus
Settings behind the gear icon.
Lists use RecycleView, so hundreds of downloads scroll smoothly.
"""

import math

from kivy.app import App
from kivy.clock import Clock
from kivy.graphics import Color, Ellipse, Line
from kivy.metrics import dp
from kivy.properties import (ObjectProperty, BooleanProperty, ListProperty, NumericProperty, OptionProperty,
                             StringProperty)
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.recycleview.views import RecycleDataViewBehavior
from kivy.uix.widget import Widget
from kivy.utils import get_color_from_hex as hexc

from vdl_text import fit_words

# ----------------------------------------------------------------- colours
BG = "#0B0B0D"
SURFACE = "#16171A"
SURFACE2 = "#212327"
LINE = "#2C2F35"
SILVER = "#C9CED6"
SILVER_DIM = "#7D838D"
WHITE = "#F5F6F7"
MUTED = "#8A8F98"
RED = "#E5484D"

PROGRESS = {               # progress bar colour per status kind
    "active": SILVER, "done": WHITE, "error": RED, "idle": SILVER_DIM,
}
BUTTON_STYLES = {          # (background, text)
    "primary": (SILVER, BG), "ghost": (SURFACE2, WHITE), "danger": ("#3A1A1C", "#FF8A8D"),
}


def app_root():
    app = App.get_running_app()
    return getattr(app, "root_widget", None)


# ----------------------------------------------------------------- widgets
class TitleLabel(Label):
    """A title in at most `lines` lines, shortened at a word with an ellipsis -
    the beginning always stays (Kivy's max_lines/shorten can keep the end or
    cut words)."""
    full_text = StringProperty("")
    lines = NumericProperty(2)

    def __init__(self, **kw):
        super().__init__(**kw)
        self._fit_trigger = Clock.create_trigger(self._fit, 0)
        # a new title is fitted at once (no empty frame when the list reuses a row);
        # size / font changes are fitted on the next frame
        self.bind(full_text=self._fit, width=self._fit_trigger, lines=self._fit_trigger,
                  font_size=self._fit_trigger, bold=self._fit_trigger)
        self._fit()                  # (text and width may already be final when created)

    def _fit(self, *_):
        if self.width <= 1:
            return
        label = self._label
        measure = lambda t: label.get_extents(t)[0]                              # noqa: E731
        self.text = fit_words(self.full_text.split(), self.width, int(self.lines), measure)


class FlatButton(Button):
    """Colours come from `style` (computed in the KV rule, so recycled list
    rows always match their data); `custom_bg` overrides the background."""
    style = OptionProperty("ghost", options=list(BUTTON_STYLES))
    custom_bg = ListProperty([])


class LineIcon(Widget):
    """VDL's own line icons, drawn with Kivy graphics so they stay sharp at any size."""
    kind = StringProperty("collect")
    tint = ListProperty(hexc(SILVER))
    icon_size = NumericProperty(dp(24))     # drawn at most this big, centred in the widget

    def __init__(self, **kw):
        super().__init__(**kw)
        # redraw once per frame, after layouts have settled (drawing during a
        # layout pass could leave the icon at a stale position)
        self._redraw = Clock.create_trigger(self.redraw, -1)
        self.bind(pos=self._redraw, size=self._redraw, kind=self._redraw, tint=self._redraw,
                  icon_size=self._redraw)

    def redraw(self, *_):
        self.canvas.clear()
        s = min(self.width, self.height, self.icon_size)
        if s <= 0:
            return
        cx, cy = self.center
        u = s / 24.0                       # drawn on a 24-unit grid
        w = max(1.2, 1.6 * u)

        def P(x, y):                       # grid point -> screen point
            return [cx + (x - 12) * u, cy + (y - 12) * u]

        with self.canvas:
            Color(*self.tint)
            k = self.kind
            if k == "collect":             # circle with a plus
                Line(circle=(cx, cy, 9 * u), width=w)
                Line(points=P(12, 7) + P(12, 17), width=w)
                Line(points=P(7, 12) + P(17, 12), width=w)
            elif k == "activity":          # arrow down into a tray
                Line(points=P(12, 19) + P(12, 6), width=w)
                Line(points=P(7.5, 10.5) + P(12, 6) + P(16.5, 10.5), width=w)
                Line(points=P(4, 15) + P(4, 4) + P(20, 4) + P(20, 15), width=w)
            elif k == "plan":              # v3.0 Phase 2: a play mark and a list (what's next)
                Line(points=P(4, 19.5) + P(4, 12.5) + P(9.5, 16) + P(4, 19.5), width=w)
                Line(points=P(12.5, 16) + P(20, 16), width=w)
                Line(points=P(4, 9) + P(20, 9), width=w)
                Line(points=P(4, 4) + P(20, 4), width=w)
            elif k == "live":              # v3.1: a screen with an antenna (Live TV)
                Line(rounded_rectangle=(*P(3, 4), 18 * u, 12 * u, 2 * u), width=w)
                Line(points=P(8, 21) + P(12, 16.5) + P(16, 21), width=w)
            elif k == "more":              # v3.0 Phase 2: three dots (a row's menu)
                for y in (5, 12, 19):
                    Ellipse(pos=(cx - 1.6 * u, cy + (y - 12) * u - 1.6 * u), size=(3.2 * u, 3.2 * u))
            elif k == "library":           # four tiles
                for x, y in ((4, 13), (13, 13), (4, 4), (13, 4)):
                    Line(rounded_rectangle=(*P(x, y), 7 * u, 7 * u, 1.5 * u), width=w)
            elif k == "gear":              # cog: ring + teeth
                Line(circle=(cx, cy, 3.2 * u), width=w)
                Line(circle=(cx, cy, 7 * u), width=w)
                for n in range(8):
                    a = n * math.pi / 4
                    Line(points=[cx + 7 * u * math.cos(a), cy + 7 * u * math.sin(a),
                                 cx + 10 * u * math.cos(a), cy + 10 * u * math.sin(a)], width=w)
            elif k == "back":              # arrow left
                Line(points=P(19, 12) + P(5, 12), width=w)
                Line(points=P(11, 18) + P(5, 12) + P(11, 6), width=w)
            elif k == "logo":              # VDL mark: a downward chevron over a bar
                Line(points=P(5, 16) + P(12, 8) + P(19, 16), width=w * 1.3)
                Line(points=P(5, 4) + P(19, 4), width=w * 1.3)
            elif k == "dot":
                Ellipse(pos=(cx - 3 * u, cy - 3 * u), size=(6 * u, 6 * u))


class IconButton(ButtonBehavior, LineIcon):
    pass


class SideNav(BoxLayout):
    """Side navigation of wide windows; `owner` is the Root it controls."""
    owner = ObjectProperty(None, allownone=True)
    tab = StringProperty("")
    badge = StringProperty("")
    version = StringProperty("")


class DetailPane(BoxLayout):
    """Details of the selected download (wide windows); `owner` is the Root."""
    owner = ObjectProperty(None, allownone=True)
    key = StringProperty("")
    title = StringProperty("")
    thumb = StringProperty("")
    info = StringProperty("")


class NavItem(ButtonBehavior, BoxLayout):
    """One entry of the side navigation (wide windows)."""
    text = StringProperty("")
    kind = StringProperty("collect")
    active = BooleanProperty(False)
    badge = StringProperty("")


class TabButton(ButtonBehavior, BoxLayout):
    text = StringProperty("")
    kind = StringProperty("collect")
    active = BooleanProperty(False)
    badge = StringProperty("")


class SettingToggle(ButtonBehavior, BoxLayout):
    title = StringProperty("")
    sub = StringProperty("")
    active = BooleanProperty(False)


class _Row(RecycleDataViewBehavior, BoxLayout):
    """Shared behaviour of list rows: up to two buttons, tap for details."""
    key = StringProperty("")
    title = StringProperty("")
    status = StringProperty("")
    progress = NumericProperty(0)
    bar = ListProperty(hexc(SILVER))
    status_color = ListProperty(hexc(MUTED))
    action = StringProperty("")
    action2 = StringProperty("")
    action_style = StringProperty("ghost")
    action2_style = StringProperty("ghost")

    def do_action(self, which=1):
        root = app_root()
        if root:
            root.row_action(self.key, self.action if which == 1 else self.action2)

    def on_touch_up(self, touch):
        if super().on_touch_up(touch):            # a button handled it
            return True
        for child in self.walk(restrict=True):     # a tap on a button is not a tap on the row
            if isinstance(child, FlatButton) and not child.disabled and child.opacity \
                    and child.collide_point(*touch.pos):
                return True
        if self.collide_point(*touch.pos) and abs(touch.y - touch.oy) < dp(12) \
                and abs(touch.x - touch.ox) < dp(12):
            root = app_root()
            if root:
                root.row_details(self.key)        # a tap (not a scroll)
            return True
        return False


class JobRow(_Row):
    """One download in the Activity list (data comes from Root.activity_data)."""


class PendingRow(_Row):
    """One collected link in Collect (data comes from Root.collect_data)."""
    sub = StringProperty("")
    sub_color = ListProperty(hexc(MUTED))
    thumb = StringProperty("")
    chip = StringProperty("")
    chip_style = StringProperty("ghost")
    chip2 = StringProperty("")                 # subtitles chip (Ask / Automatic mode)

    def do_chip(self, which=1):
        root = app_root()
        if root:
            if which == 2:
                root.collect_subtitle_chip(self.key, self)
            else:
                root.collect_chip(self.key, self)

    def do_later(self):                        # v3.0 Phase 2: keep it for later (Plan > Up next)
        root = app_root()
        if root:
            root.collect_later(self.key)

    # v3.0 Phase 2: on a narrow row (a phone) the quality chip is shortened ("...") so that the
    # Later chip always fits beside it instead of disappearing under Get / Remove.
    def on_kv_post(self, base_widget):
        super().on_kv_post(base_widget)
        later = self.ids.get("later")
        if later is None:
            return
        self._fit_later = Clock.create_trigger(self._fit_chips)
        later.parent.bind(width=self._fit_later)
        later.bind(width=self._fit_later)
        self.bind(chip=self._fit_later, chip2=self._fit_later)

    def _fit_chips(self, *_):
        later = self.ids.later
        box = later.parent
        chip1, chip2 = box.children[-1], box.children[-2]        # (Kivy keeps children last-first)
        pad = dp(20)                                               # (a chip is its text + dp(20))
        room = box.width - later.width - 3 * box.spacing           # what the two chips may use
        chips = [c for c, shown in ((chip1, self.chip), (chip2, self.chip2)) if shown]
        natural = {c: c._label.get_extents(c.text)[0] + pad for c in chips}
        if sum(natural.values()) <= room:
            fits = natural
        else:                                    # share the room: a short chip keeps its size
            fits, left = {}, room
            for n, c in enumerate(sorted(chips, key=natural.get)):
                share = left / (len(chips) - n)
                fits[c] = min(natural[c], share)
                left -= fits[c]
        for c in (chip1, chip2):
            if c in fits and fits[c] < natural[c]:
                c.shorten, c.shorten_from = True, "right"
                c.text_size = (max(fits[c] - pad, dp(8)), None)
            else:
                c.shorten, c.text_size = False, (None, None)


class LibraryRow(_Row):
    """One finished download in the Library (data comes from Root.library_data)."""
    sub = StringProperty("")
    missing = BooleanProperty(False)
    thumb = StringProperty("")
    icon = StringProperty("library")
    progress = NumericProperty(0)
    selected = BooleanProperty(False)        # shown in the details pane (wide windows)


class ContinueCard(ButtonBehavior, BoxLayout):
    """A part-watched video in Continue Watching: tap to continue."""
    key = StringProperty("")
    title = StringProperty("")
    sub = StringProperty("")
    thumb = StringProperty("")
    progress = NumericProperty(0)

    def on_release(self):
        root = app_root()
        if root:
            root.continue_play(self.key)


class PlanRow(ButtonBehavior, BoxLayout):
    """v3.0 Phase 2: one entry of the Plan. Tap: its menu; the button: the main thing
    (Continue / Play / Get / Retry / Play again); a second button where needed (Done)."""
    key = StringProperty("")
    title = StringProperty("")
    sub = StringProperty("")
    thumb = StringProperty("")
    icon = StringProperty("library")
    progress = NumericProperty(0)
    missing = BooleanProperty(False)
    action = StringProperty("")              # identifier (play, get, retry, again, done)
    action_label = StringProperty("")        # what the button says (translated)
    action2 = StringProperty("")
    action2_label = StringProperty("")
    section = StringProperty("")

    def on_release(self):
        root = app_root()
        if root:
            root.plan_menu(self.key)

    def do_action(self, which=1):
        root = app_root()
        if root:
            root.plan_action(self.key, self.action if which == 1 else self.action2)


class SpaceChip(FlatButton):
    space_id = NumericProperty(-1)


# ----------------------------------------------------------------- layout
KV = """
#:import tr vdl_i18n.tr
#:import hexc kivy.utils.get_color_from_hex
#:import ui vdl_ui
#:import NoTransition kivy.uix.screenmanager.NoTransition

<FlatButton>:
    background_normal: ''
    background_down: ''
    background_color: 0, 0, 0, 0
    color: hexc(ui.BUTTON_STYLES[self.style][1])
    font_size: '14sp'
    bold: True
    canvas.before:
        Color:
            rgba: (lambda c: c if self.state == 'normal' else [x * 0.8 for x in c[:3]] + [1])(self.custom_bg or hexc(ui.BUTTON_STYLES[self.style][0]))
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(12)]

<Option@SpinnerOption>:
    background_normal: ''
    background_color: hexc(ui.SURFACE2)
    color: hexc(ui.WHITE)
    height: dp(48)
    font_size: '15sp'

<FlatSpinner@Spinner>:
    option_cls: 'Option'
    background_normal: ''
    background_down: ''
    background_color: 0, 0, 0, 0
    color: hexc(ui.WHITE)
    font_size: '14sp'
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE2)
        RoundedRectangle:
            pos: self.pos
            size: self.size
            radius: [dp(12)]

<Muted@Label>:
    color: hexc(ui.MUTED)
    font_size: '13sp'
    text_size: self.width, None
    size_hint_y: None
    height: self.texture_size[1]
    halign: 'left'

<Heading@Label>:
    color: hexc(ui.WHITE)
    bold: True
    font_size: '22sp'
    text_size: self.width, None
    size_hint_y: None
    height: dp(34)
    halign: 'left'

<SectionLabel@Label>:
    color: hexc(ui.SILVER_DIM)
    bold: True
    font_size: '12sp'
    text_size: self.width, None
    size_hint_y: None
    height: dp(34)
    halign: 'left'
    valign: 'bottom'

<TabButton>:
    orientation: 'vertical'
    padding: 0, dp(8), 0, dp(6)
    spacing: dp(2)
    FloatLayout:
        LineIcon:
            kind: root.kind
            tint: hexc(ui.WHITE) if root.active else hexc(ui.SILVER_DIM)
            size_hint: None, None
            size: dp(24), dp(24)
            pos_hint: {'center_x': 0.5, 'center_y': 0.5}
        Label:
            text: root.badge
            font_size: '10sp'
            bold: True
            color: hexc(ui.BG)
            size_hint: None, None
            size: (max(dp(18), self.texture_size[0] + dp(8)), dp(16)) if root.badge else (0, 0)
            pos_hint: {'center_x': 0.68, 'center_y': 0.85}
            opacity: 1 if root.badge else 0
            canvas.before:
                Color:
                    rgba: hexc(ui.SILVER)
                RoundedRectangle:
                    pos: self.pos
                    size: self.size
                    radius: [dp(8)]
    Label:
        text: root.text
        font_size: '12sp'
        bold: root.active
        color: hexc(ui.WHITE) if root.active else hexc(ui.SILVER_DIM)
        size_hint_y: None
        height: dp(16)

<SettingToggle>:
    size_hint_y: None
    height: dp(64)
    spacing: dp(12)
    BoxLayout:
        orientation: 'vertical'
        padding: 0, dp(10)
        Label:
            text: root.title
            color: hexc(ui.WHITE)
            font_size: '15sp'
            text_size: self.size
            halign: 'left'
            valign: 'middle'
        Label:
            text: root.sub
            color: hexc(ui.MUTED)
            font_size: '12sp'
            text_size: self.size
            halign: 'left'
            valign: 'middle'
            shorten: True
    Widget:
        size_hint: None, None
        size: dp(46), dp(26)
        pos_hint: {'center_y': 0.5}
        canvas:
            Color:
                rgba: hexc(ui.SILVER) if root.active else hexc(ui.LINE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(13)]
            Color:
                rgba: hexc(ui.BG) if root.active else hexc(ui.SILVER_DIM)
            Ellipse:
                pos: (self.right - dp(23), self.y + dp(3)) if root.active else (self.x + dp(3), self.y + dp(3))
                size: dp(20), dp(20)

<SettingChoice@BoxLayout>:
    title: ''
    size_hint_y: None
    height: dp(56)
    spacing: dp(12)
    Label:
        text: root.title
        color: hexc(ui.WHITE)
        font_size: '15sp'
        text_size: self.size
        halign: 'left'
        valign: 'middle'

<JobRow>:
    orientation: 'horizontal'
    padding: dp(14), dp(10), dp(10), dp(10)
    spacing: dp(10)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE)
        RoundedRectangle:
            pos: self.x, self.y + dp(4)
            size: self.width, self.height - dp(8)
            radius: [dp(14)]
    BoxLayout:
        orientation: 'vertical'
        spacing: dp(6)
        padding: 0, dp(4)
        Label:
            text: root.title
            bold: True
            font_size: '14sp'
            color: hexc(ui.WHITE)
            text_size: self.width, None
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            size_hint_y: None
            height: dp(20)
        Widget:
            size_hint_y: None
            height: dp(4)
            canvas:
                Color:
                    rgba: hexc(ui.LINE)
                RoundedRectangle:
                    pos: self.pos
                    size: self.size
                    radius: [dp(2)]
                Color:
                    rgba: root.bar
                RoundedRectangle:
                    pos: self.pos
                    size: self.width * max(0, min(1, root.progress)), self.height
                    radius: [dp(2)]
        Label:
            text: root.status
            font_size: '12sp'
            color: root.status_color
            text_size: self.width, None
            shorten: True
            halign: 'left'
            size_hint_y: None
            height: dp(18)
    BoxLayout:
        orientation: 'vertical'
        spacing: dp(6)
        size_hint: None, None
        width: dp(84)
        height: dp(70) if root.action2 else dp(32)
        pos_hint: {'center_y': 0.5}
        # fixed heights: recycled rows switch between one and two buttons
        FlatButton:
            text: root.action
            style: root.action_style
            font_size: '12sp'
            size_hint_y: None
            height: dp(32)
            opacity: 1 if root.action else 0
            disabled: not root.action
            on_release: root.do_action(1)
        FlatButton:
            text: root.action2
            style: root.action2_style
            font_size: '12sp'
            size_hint_y: None
            height: dp(32) if root.action2 else 0
            opacity: 1 if root.action2 else 0
            disabled: not root.action2
            on_release: root.do_action(2)

<PendingRow>:
    orientation: 'horizontal'
    padding: dp(10), dp(10), dp(10), dp(10)
    spacing: dp(10)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE)
        RoundedRectangle:
            pos: self.x, self.y + dp(4)
            size: self.width, self.height - dp(8)
            radius: [dp(14)]
    FloatLayout:
        size_hint: None, None
        size: dp(92), dp(52)
        pos_hint: {'center_y': 0.5}
        canvas.before:
            Color:
                rgba: hexc(ui.LINE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(8)]
        LineIcon:
            kind: 'collect'
            tint: hexc(ui.SILVER_DIM)
            size_hint: None, None
            size: dp(22), dp(22)
            pos_hint: {'center_x': 0.5, 'center_y': 0.5}
            opacity: 0 if root.thumb else 1
        Image:
            source: root.thumb
            fit_mode: 'cover'
            size_hint: 1, 1
            pos_hint: {'x': 0, 'y': 0}
            opacity: 1 if root.thumb else 0
    BoxLayout:
        orientation: 'vertical'
        spacing: dp(2)
        Label:
            text: root.title
            bold: True
            font_size: '14sp'
            color: hexc(ui.WHITE)
            text_size: self.width, None
            shorten: True
            halign: 'left'
            size_hint_y: None
            height: dp(20)
        Label:
            text: root.sub
            font_size: '12sp'
            color: root.sub_color
            text_size: self.width, None
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            size_hint_y: None
            height: dp(18)
        BoxLayout:
            spacing: dp(6)
            FlatButton:
                text: root.chip
                style: root.chip_style
                font_size: '12sp'
                size_hint: None, None
                height: dp(26)
                width: (self.texture_size[0] + dp(20)) if root.chip else 0
                opacity: 1 if root.chip else 0
                disabled: not root.chip
                on_release: root.do_chip()
            FlatButton:
                text: root.chip2
                font_size: '12sp'
                size_hint: None, None
                height: dp(26)
                width: (self.texture_size[0] + dp(20)) if root.chip2 else 0
                opacity: 1 if root.chip2 else 0
                disabled: not root.chip2
                on_release: root.do_chip(2)
            # v3.0 Phase 2 (plan) - begin
            FlatButton:
                id: later
                text: tr('Later')
                font_size: '12sp'
                size_hint: None, None
                height: dp(26)
                width: self.texture_size[0] + dp(20)
                on_release: root.do_later()
            # v3.0 Phase 2 (plan) - end
            Widget:
    BoxLayout:
        orientation: 'vertical'
        spacing: dp(6)
        size_hint: None, None
        width: dp(84)
        height: dp(70) if root.action2 else dp(32)
        pos_hint: {'center_y': 0.5}
        FlatButton:
            text: root.action
            style: root.action_style
            font_size: '12sp'
            size_hint_y: None
            height: dp(32)
            opacity: 1 if root.action else 0
            disabled: not root.action
            on_release: root.do_action(1)
        FlatButton:
            text: root.action2
            style: root.action2_style
            font_size: '12sp'
            size_hint_y: None
            height: dp(32) if root.action2 else 0
            opacity: 1 if root.action2 else 0
            disabled: not root.action2
            on_release: root.do_action(2)

<ContinueCard>:
    orientation: 'vertical'
    size_hint: None, None
    size: dp(144), dp(100)
    spacing: dp(4)
    FloatLayout:
        size_hint_y: None
        height: dp(76)
        canvas.before:
            Color:
                rgba: hexc(ui.SURFACE2)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(10)]
        LineIcon:
            kind: 'activity'
            tint: hexc(ui.SILVER_DIM)
            size_hint: None, None
            size: dp(24), dp(24)
            pos_hint: {'center_x': 0.5, 'center_y': 0.5}
            opacity: 0 if root.thumb else 1
        Image:
            source: root.thumb
            fit_mode: 'cover'
            size_hint: 1, 1
            pos_hint: {'x': 0, 'y': 0}
            opacity: 1 if root.thumb else 0
        Label:
            text: root.sub
            font_size: '11sp'
            bold: True
            color: hexc(ui.WHITE)
            size_hint: None, None
            size: self.texture_size[0] + dp(10), dp(18)
            pos_hint: {'right': 0.97, 'y': 0.06}
            canvas.before:
                Color:
                    rgba: 0, 0, 0, 0.7
                RoundedRectangle:
                    pos: self.pos
                    size: self.size
                    radius: [dp(4)]
        Widget:
            size_hint: None, None
            pos_hint: {'x': 0, 'y': 0}
            size: self.parent.width * root.progress, dp(3)
            canvas:
                Color:
                    rgba: hexc(ui.SILVER)
                Rectangle:
                    pos: self.pos
                    size: self.size
    TitleLabel:
        full_text: root.title
        lines: 1
        font_size: '12sp'
        color: hexc(ui.WHITE)
        text_size: self.width, None
        halign: 'left'
        size_hint_y: None
        height: dp(20)

<LibraryRow>:
    orientation: 'horizontal'
    padding: dp(10), dp(10), dp(10), dp(10)
    spacing: dp(10)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE2) if root.selected else hexc(ui.SURFACE)
        RoundedRectangle:
            pos: self.x, self.y + dp(4)
            size: self.width, self.height - dp(8)
            radius: [dp(14)]
    FloatLayout:
        size_hint: None, None
        size: dp(92), dp(52)
        pos_hint: {'center_y': 0.5}
        canvas.before:
            Color:
                rgba: hexc(ui.LINE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(8)]
        LineIcon:
            kind: root.icon
            tint: hexc(ui.SILVER_DIM)
            size_hint: None, None
            size: dp(22), dp(22)
            pos_hint: {'center_x': 0.5, 'center_y': 0.5}
            opacity: 0 if root.thumb else 1
        Image:
            source: root.thumb
            fit_mode: 'cover'
            size_hint: 1, 1
            pos_hint: {'x': 0, 'y': 0}
            opacity: (0.45 if root.missing else 1) if root.thumb else 0
        # watched so far: a thin silver line along the bottom of the thumbnail
        Widget:
            size_hint: None, None
            pos_hint: {'x': 0, 'y': 0}
            size: self.parent.width * root.progress, dp(3)
            opacity: 1 if root.progress > 0 else 0
            canvas:
                Color:
                    rgba: hexc(ui.SILVER)
                Rectangle:
                    pos: self.pos
                    size: self.size
    BoxLayout:
        orientation: 'vertical'
        padding: 0, dp(6)
        TitleLabel:
            full_text: root.title
            lines: 2
            bold: True
            font_size: '14sp'
            color: hexc(ui.MUTED) if root.missing else hexc(ui.WHITE)
            text_size: self.width, None
            halign: 'left'
            size_hint_y: None
            height: self.texture_size[1]
        Label:
            text: root.sub
            font_size: '12sp'
            color: hexc(ui.MUTED)
            text_size: self.width, None
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            valign: 'top'
    BoxLayout:
        orientation: 'vertical'
        spacing: dp(6)
        size_hint: None, None
        width: dp(76)
        height: dp(70) if root.action2 else dp(32)
        pos_hint: {'center_y': 0.5}
        FlatButton:
            text: root.action
            style: root.action_style
            font_size: '12sp'
            size_hint_y: None
            height: dp(32)
            opacity: 1 if root.action else 0
            disabled: not root.action
            on_release: root.do_action(1)
        FlatButton:
            text: root.action2
            style: root.action2_style
            font_size: '12sp'
            size_hint_y: None
            height: dp(32) if root.action2 else 0
            opacity: 1 if root.action2 else 0
            disabled: not root.action2
            on_release: root.do_action(2)

# v3.0 Phase 2 (plan) - begin
<PlanRow>:
    orientation: 'horizontal'
    size_hint_y: None
    height: dp(88)
    padding: dp(10), dp(10), dp(10), dp(10)
    spacing: dp(10)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE2) if self.state == 'down' else hexc(ui.SURFACE)
        RoundedRectangle:
            pos: self.x, self.y + dp(4)
            size: self.width, self.height - dp(8)
            radius: [dp(14)]
    FloatLayout:
        size_hint: None, None
        size: dp(92), dp(52)
        pos_hint: {'center_y': 0.5}
        canvas.before:
            Color:
                rgba: hexc(ui.LINE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(8)]
        LineIcon:
            kind: root.icon
            tint: hexc(ui.SILVER_DIM)
            size_hint: None, None
            size: dp(22), dp(22)
            pos_hint: {'center_x': 0.5, 'center_y': 0.5}
            opacity: 0 if root.thumb else 1
        Image:
            source: root.thumb
            fit_mode: 'cover'
            size_hint: 1, 1
            pos_hint: {'x': 0, 'y': 0}
            opacity: (0.45 if root.missing else 1) if root.thumb else 0
        Widget:
            size_hint: None, None
            pos_hint: {'x': 0, 'y': 0}
            size: self.parent.width * root.progress, dp(3)
            opacity: 1 if root.progress > 0 else 0
            canvas:
                Color:
                    rgba: hexc(ui.SILVER)
                Rectangle:
                    pos: self.pos
                    size: self.size
    BoxLayout:
        orientation: 'vertical'
        padding: 0, dp(6)
        TitleLabel:
            full_text: root.title
            lines: 2
            bold: True
            font_size: '14sp'
            color: hexc(ui.MUTED) if root.missing else hexc(ui.WHITE)
            text_size: self.width, None
            halign: 'left'
            size_hint_y: None
            height: self.texture_size[1]
        Label:
            text: root.sub
            font_size: '12sp'
            color: hexc(ui.RED) if root.missing else hexc(ui.MUTED)
            text_size: self.width, None
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            valign: 'top'
    BoxLayout:
        orientation: 'vertical'
        spacing: dp(6)
        size_hint: None, None
        width: dp(92)
        height: dp(70) if root.action2 else dp(32)
        pos_hint: {'center_y': 0.5}
        FlatButton:
            text: root.action_label
            style: 'primary' if root.section != 'done' else 'ghost'
            font_size: '12sp'
            size_hint_y: None
            height: dp(32)
            opacity: 1 if root.action else 0
            disabled: not root.action
            on_release: root.do_action(1)
        FlatButton:
            text: root.action2_label
            font_size: '12sp'
            size_hint_y: None
            height: dp(32) if root.action2 else 0
            opacity: 1 if root.action2 else 0
            disabled: not root.action2
            on_release: root.do_action(2)
    IconButton:
        kind: 'more'
        tint: hexc(ui.SILVER)
        size_hint: None, None
        size: dp(32), dp(48)
        icon_size: dp(20)
        pos_hint: {'center_y': 0.5}
        on_release: root.on_release()

# v3.0 Phase 2 (plan) - end
<ListView@RecycleView>:
    bar_width: dp(3)
    bar_color: hexc(ui.SILVER_DIM)
    scroll_type: ['bars', 'content']
    RecycleBoxLayout:
        orientation: 'vertical'
        default_size: None, dp(88)
        default_size_hint: 1, None
        size_hint_y: None
        height: self.minimum_height

<EmptyNote@Label>:
    color: hexc(ui.MUTED)
    font_size: '14sp'
    halign: 'center'
    valign: 'middle'
    text_size: self.width * 0.8, None

<AboutView>:
    size_hint: 0.92, None
    height: dp(596)
    background: ''
    background_color: 0, 0, 0, 0
    overlay_color: 0, 0, 0, 0.8
    BoxLayout:
        orientation: 'vertical'
        padding: dp(20)
        spacing: dp(10)
        canvas.before:
            Color:
                rgba: hexc(ui.SURFACE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(20)]
        LineIcon:
            kind: 'logo'
            tint: hexc(ui.SILVER)
            icon_size: dp(48)
            size_hint_y: None
            height: dp(56)
        Label:
            text: 'VDL'
            bold: True
            font_size: '24sp'
            color: hexc(ui.WHITE)
            size_hint_y: None
            height: dp(30)
        Label:
            text: tr('Collect. Understand. Organize. Continue.  -  version {version}', version=root.version)
            font_size: '12sp'
            color: hexc(ui.MUTED)
            size_hint_y: None
            height: dp(18)
        Widget:
            size_hint_y: None
            height: dp(4)
        Label:
            text: tr('Made by')
            font_size: '13sp'
            color: hexc(ui.MUTED)
            size_hint_y: None
            height: dp(18)
        Label:
            text: root.author
            bold: True
            font_size: '20sp'
            color: hexc(ui.SILVER)
            size_hint_y: None
            height: dp(30)
        Label:
            text: tr('Follow me for updates and new projects')
            font_size: '13sp'
            color: hexc(ui.MUTED)
            size_hint_y: None
            height: dp(20)
        FlatButton:
            text: 'GitHub  -  @Hybrid9053'
            size_hint_y: None
            height: dp(48)
            on_release: root.visit(root.github)
        FlatButton:
            text: 'LinkedIn  -  Ibrahim Abdalla Sharif'
            custom_bg: hexc('#0A66C2')
            size_hint_y: None
            height: dp(48)
            on_release: root.visit(root.linkedin)
        FlatButton:
            text: tr('Source code & new versions')
            size_hint_y: None
            height: dp(48)
            on_release: root.visit(root.repo)
        Label:
            text: tr('Free & open source (MIT) - powered by yt-dlp, aria2 and Kivy.\\nOnly download content you have the right to save.')
            font_size: '11sp'
            color: hexc(ui.SILVER_DIM)
            halign: 'center'
            text_size: self.width, None
            size_hint_y: None
            height: dp(34)
        FlatButton:
            text: tr('Open-source licences')
            size_hint_y: None
            height: dp(46)
            on_release: root.show_licences()
        FlatButton:
            text: tr('Close')
            style: 'primary'
            size_hint_y: None
            height: dp(46)
            on_release: root.dismiss()

<DetailPane>:
    orientation: 'vertical'
    padding: dp(16), dp(4), dp(16), dp(12)
    spacing: dp(10)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE)
        RoundedRectangle:
            pos: self.x + dp(4), self.y + dp(6)
            size: self.width - dp(12), self.height - dp(10)
            radius: [dp(16)]
    FloatLayout:
        size_hint_y: None
        height: self.width * 9 / 16 if root.key else 0
        opacity: 1 if root.key else 0
        canvas.before:
            Color:
                rgba: hexc(ui.LINE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(12)]
        LineIcon:
            kind: 'library'
            tint: hexc(ui.SILVER_DIM)
            size_hint: None, None
            size: dp(34), dp(34)
            pos_hint: {'center_x': 0.5, 'center_y': 0.5}
            opacity: 0 if root.thumb else 1
        Image:
            source: root.thumb
            fit_mode: 'cover'
            size_hint: 1, 1
            pos_hint: {'x': 0, 'y': 0}
            opacity: 1 if root.thumb else 0
    TitleLabel:
        full_text: root.title
        lines: 3
        bold: True
        font_size: '17sp'
        color: hexc(ui.WHITE)
        text_size: self.width, None
        halign: 'left'
        size_hint_y: None
        height: self.texture_size[1]
    Label:
        text: root.info
        markup: True
        font_size: '13sp'
        color: hexc(ui.SILVER)
        text_size: self.width, None
        halign: 'left'
        size_hint_y: None
        height: self.texture_size[1]
    BoxLayout:
        id: detail_actions
        orientation: 'vertical'
        spacing: dp(8)
        size_hint_y: None
        height: self.minimum_height
    Label:
        text: '' if root.key else tr('Select a download to see its details here.')
        font_size: '14sp'
        color: hexc(ui.MUTED)
        text_size: self.width, None
        halign: 'center'
        valign: 'middle'
    Widget:
        size_hint_y: None
        height: 0

<NavItem>:
    size_hint_y: None
    height: dp(46)
    padding: dp(14), 0, dp(10), 0
    spacing: dp(12)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE2) if root.active else (0, 0, 0, 0)
        RoundedRectangle:
            pos: self.x + dp(8), self.y + dp(3)
            size: self.width - dp(16), self.height - dp(6)
            radius: [dp(10)]
    LineIcon:
        kind: root.kind
        tint: hexc(ui.WHITE) if root.active else hexc(ui.SILVER_DIM)
        size_hint: None, None
        size: dp(22), dp(22)
        pos_hint: {'center_y': 0.5}
    Label:
        text: root.text
        bold: root.active
        font_size: '15sp'
        color: hexc(ui.WHITE) if root.active else hexc(ui.SILVER)
        text_size: self.size
        halign: 'left'
        valign: 'middle'
    Label:
        text: root.badge
        font_size: '11sp'
        bold: True
        color: hexc(ui.BG)
        size_hint: None, None
        size: (max(dp(20), self.texture_size[0] + dp(10)), dp(18)) if root.badge else (0, 0)
        pos_hint: {'center_y': 0.5}
        opacity: 1 if root.badge else 0
        canvas.before:
            Color:
                rgba: hexc(ui.SILVER)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(9)]

<SideNav>:
    orientation: 'vertical'
    padding: 0, dp(14), 0, dp(14)
    spacing: dp(2)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE)
        Rectangle:
            pos: self.pos
            size: self.size
        Color:
            rgba: hexc(ui.LINE)
        Rectangle:
            pos: self.right - 1, self.y
            size: 1, self.height
    BoxLayout:
        size_hint_y: None
        height: dp(56)
        padding: dp(18), 0, dp(10), dp(10)
        spacing: dp(10)
        LineIcon:
            kind: 'logo'
            tint: hexc(ui.SILVER)
            size_hint: None, None
            size: dp(28), dp(28)
            pos_hint: {'center_y': 0.5}
        Label:
            text: 'VDL'
            bold: True
            font_size: '22sp'
            color: hexc(ui.WHITE)
            text_size: self.size
            halign: 'left'
            valign: 'middle'
    NavItem:
        text: tr('Collect')
        kind: 'collect'
        active: root.tab == 'collect'
        on_release: root.owner.show_tab('collect')
    # v3.1 (live) - begin
    NavItem:
        text: tr('Live TV')
        kind: 'live'
        active: root.tab == 'live'
        on_release: root.owner.show_tab('live')
    # v3.1 (live) - end
    # v3.0 Phase 2 (plan) - begin
    NavItem:
        text: tr('Plan')
        kind: 'plan'
        active: root.tab == 'plan'
        on_release: root.owner.show_tab('plan')
    # v3.0 Phase 2 (plan) - end
    NavItem:
        text: tr('Activity')
        kind: 'activity'
        active: root.tab == 'activity'
        badge: root.badge
        on_release: root.owner.show_tab('activity')
    NavItem:
        text: tr('Library')
        kind: 'library'
        active: root.tab == 'library'
        on_release: root.owner.show_tab('library')
    Widget:
    NavItem:
        text: tr('Settings')
        kind: 'gear'
        active: root.tab == 'settings'
        on_release: root.owner.show_tab('settings')
    Label:
        text: tr('version {version}', version=root.version)
        font_size: '11sp'
        color: hexc(ui.SILVER_DIM)
        size_hint_y: None
        height: dp(26)

<Root>:
    orientation: 'horizontal'
    padding: 0, root.inset_top, 0, root.inset_bottom
    canvas.before:
        Color:
            rgba: hexc(ui.BG)
        Rectangle:
            pos: self.pos
            size: self.size
        Color:
            rgba: hexc(ui.SURFACE)          # under the gesture bar: same colour as the tabs
        Rectangle:
            pos: self.pos
            size: self.width, root.inset_bottom

    # ---------------- side navigation (wide windows: desktop, tablets)
    SideNav:
        owner: root
        tab: root.tab
        badge: root.activity_badge
        version: root.version
        size_hint_x: None
        width: dp(212) if root.wide else 0
        opacity: 1 if root.wide else 0
        disabled: not root.wide

    BoxLayout:
        orientation: 'vertical'
        # ---------------- header
        BoxLayout:
            size_hint_y: None
            height: dp(60)
            padding: dp(12), dp(6), dp(8), dp(6)
            spacing: dp(6)
            IconButton:
                kind: 'back' if root.tab == 'settings' else 'logo'
                tint: hexc(ui.SILVER)
                size_hint_x: None
                width: dp(40) if (root.tab == 'settings' or not root.wide) else dp(4)
                opacity: 1 if (root.tab == 'settings' or not root.wide) else 0
                on_release: root.go_back() if root.tab == 'settings' else None
            Label:
                text: root.title_text
                bold: True
                font_size: '20sp'
                color: hexc(ui.WHITE)
                text_size: self.size
                halign: 'left'
                valign: 'middle'
            IconButton:
                kind: 'gear'
                tint: hexc(ui.WHITE) if root.tab == 'settings' else hexc(ui.SILVER_DIM)
                size_hint_x: None
                width: 0 if root.wide else dp(48)
                opacity: 0 if root.wide else 1
                disabled: root.wide
                on_release: root.show_tab('settings')

        FlatButton:
            text: root.update_text
            style: 'primary'
            font_size: '14sp'
            size_hint: 1, None
            height: dp(44) if root.update_text else 0
            opacity: 1 if root.update_text else 0
            disabled: not root.update_text
            on_release: root.open_update()

        ScreenManager:
            id: sm
            transition: NoTransition()

            # ---------------- COLLECT
            Screen:
                name: 'collect'
                BoxLayout:
                    orientation: 'vertical'
                    padding: (max(dp(14), (self.width - dp(820)) / 2) if root.wide else dp(14)), dp(2), (max(dp(14), (self.width - dp(820)) / 2) if root.wide else dp(14)), dp(4)
                    spacing: dp(10)
                    TextInput:
                        id: link_input
                        hint_text: tr('Paste one or more links - or share them to VDL from any app')
                        multiline: True
                        size_hint_y: None
                        height: dp(86)
                        font_size: '15sp'
                        padding: dp(14), dp(12)
                        background_normal: ''
                        background_active: ''
                        background_color: hexc(ui.SURFACE)
                        foreground_color: hexc(ui.WHITE)
                        hint_text_color: hexc(ui.SILVER_DIM)
                        cursor_color: hexc(ui.SILVER)
                        selection_color: hexc(ui.SILVER)[:3] + [0.35]
                    BoxLayout:
                        size_hint_y: None
                        height: dp(48)
                        spacing: dp(8)
                        FlatButton:
                            text: tr('Paste')
                            on_release: root.paste()
                        FlatButton:
                            text: tr('Preview')
                            on_release: root.preview_from_input()
                        FlatButton:
                            text: tr('Download')
                            style: 'primary'
                            on_release: root.add_from_input()
                    BoxLayout:
                        size_hint_y: None
                        height: dp(40)
                        spacing: dp(8)
                        Label:
                            text: tr('Quality for Download')
                            color: hexc(ui.MUTED)
                            font_size: '13sp'
                            text_size: self.size
                            halign: 'left'
                            valign: 'middle'
                        FlatSpinner:
                            text: root.quality_label
                            values: root.quality_values
                            font_size: '13sp'
                            size_hint_x: None
                            width: dp(150)
                            on_text: root.set_choice('quality_label', self.text)
                    BoxLayout:
                        size_hint_y: None
                        height: dp(36) if root.collect_data else 0
                        opacity: 1 if root.collect_data else 0
                        spacing: dp(8)
                        Label:
                            text: root.collect_summary
                            color: hexc(ui.SILVER)
                            font_size: '13sp'
                            text_size: self.size
                            halign: 'left'
                            valign: 'middle'
                            shorten: True
                        FlatButton:
                            text: tr('Clear')
                            font_size: '12sp'
                            size_hint_x: None
                            width: dp(64)
                            disabled: not root.collect_data
                            on_release: root.collect_clear()
                        FlatButton:
                            text: tr('Get all')
                            style: 'primary'
                            font_size: '12sp'
                            size_hint_x: None
                            width: dp(80)
                            disabled: not root.collect_data
                            on_release: root.collect_get_all()
                    RelativeLayout:
                        ListView:
                            id: collect_list
                            viewclass: 'PendingRow'
                            data: root.collect_data
                        EmptyNote:
                            text: root.collect_note
                            opacity: 0 if root.collect_data else 1

            # ---------------- ACTIVITY
            # v3.1 (live) - begin
            Screen:
                name: 'live'
                LiveView:
                    id: live_view
            # v3.1 (live) - end
            # v3.0 Phase 2 (plan) - begin
            Screen:
                name: 'plan'
                BoxLayout:
                    orientation: 'vertical'
                    padding: (max(dp(12), (self.width - dp(820)) / 2) if root.wide else dp(12)), dp(0), (max(dp(12), (self.width - dp(820)) / 2) if root.wide else dp(12)), dp(4)
                    spacing: dp(6)
                    TextInput:
                        id: plan_search
                        hint_text: tr('Find in Plan')
                        multiline: False
                        size_hint_y: None
                        height: 0
                        opacity: 0
                        disabled: True
                        font_size: '15sp'
                        padding: dp(14), dp(10)
                        background_normal: ''
                        background_active: ''
                        background_color: hexc(ui.SURFACE)
                        foreground_color: hexc(ui.WHITE)
                        hint_text_color: hexc(ui.SILVER_DIM)
                        cursor_color: hexc(ui.SILVER)
                        on_text: root.plan_search(self.text)
                    ScrollView:
                        do_scroll_x: False
                        bar_width: dp(3)
                        bar_color: hexc(ui.SILVER_DIM)
                        scroll_type: ['bars', 'content']
                        BoxLayout:
                            id: plan_box
                            orientation: 'vertical'
                            size_hint_y: None
                            height: self.minimum_height
                            spacing: dp(2)
                            padding: 0, dp(4), 0, dp(16)
            # v3.0 Phase 2 (plan) - end
            Screen:
                name: 'activity'
                BoxLayout:
                    orientation: 'vertical'
                    padding: dp(12), dp(0), dp(12), dp(4)
                    spacing: dp(6)
                    BoxLayout:
                        size_hint_y: None
                        height: dp(40)
                        spacing: dp(8)
                        padding: dp(4), 0
                        Label:
                            text: root.activity_summary
                            markup: True
                            color: hexc(ui.SILVER)
                            font_size: '13sp'
                            text_size: self.size
                            halign: 'left'
                            valign: 'middle'
                            shorten: True
                        FlatButton:
                            text: tr('Pause all')
                            font_size: '12sp'
                            size_hint_x: None
                            width: dp(88) if root.running else 0
                            opacity: 1 if root.running else 0
                            disabled: not root.running
                            on_release: root.pause_all()
                        FlatButton:
                            text: tr('Clear')
                            font_size: '12sp'
                            size_hint_x: None
                            width: dp(70) if root.can_clear else 0
                            opacity: 1 if root.can_clear else 0
                            disabled: not root.can_clear
                            on_release: root.clear_finished()
                    RelativeLayout:
                        ListView:
                            id: activity_list
                            viewclass: 'JobRow'
                            data: root.activity_data
                        EmptyNote:
                            text: tr('Nothing in progress.\\nAdd links in Collect, or share them to VDL.')
                            opacity: 0 if root.activity_data else 1

            # ---------------- LIBRARY
            Screen:
                name: 'library'
                BoxLayout:
                    orientation: 'horizontal'
                    BoxLayout:
                        orientation: 'vertical'
                        padding: dp(12), dp(0), dp(12), dp(4)
                        spacing: dp(6)
                        TextInput:
                            id: library_search
                            hint_text: tr('Search title, site or channel')
                            multiline: False
                            size_hint_y: None
                            height: dp(40)
                            font_size: '15sp'
                            padding: dp(14), dp(10)
                            background_normal: ''
                            background_active: ''
                            background_color: hexc(ui.SURFACE)
                            foreground_color: hexc(ui.WHITE)
                            hint_text_color: hexc(ui.SILVER_DIM)
                            cursor_color: hexc(ui.SILVER)
                            on_text: root.set_library_query(self.text)
                        # Spaces: All - each Space - Edit (filled in by Root.refresh_spaces)
                        ScrollView:
                            do_scroll_y: False
                            size_hint_y: None
                            height: dp(32) if root.has_history else 0
                            opacity: 1 if root.has_history else 0
                            bar_width: 0
                            BoxLayout:
                                id: space_chips
                                size_hint_x: None
                                width: self.minimum_width
                                spacing: dp(6)
                        # type filters and Continue Watching fold away while the list is scrolled
                        ScrollView:
                            do_scroll_y: False
                            size_hint_y: None
                            height: 0 if root.library_collapsed else dp(30)
                            opacity: 0 if root.library_collapsed else 1
                            disabled: root.library_collapsed
                            bar_width: 0
                            BoxLayout:
                                size_hint_x: None
                                width: self.minimum_width
                                spacing: dp(6)
                                FlatButton:
                                    text: root.chip_labels[0]
                                    style: 'primary' if root.library_category == 'All' else 'ghost'
                                    font_size: '12sp'
                                    size_hint_x: None
                                    width: self.texture_size[0] + dp(22)
                                    on_release: root.set_library_category('All')
                                FlatButton:
                                    text: root.chip_labels[1]
                                    style: 'primary' if root.library_category == 'Video' else 'ghost'
                                    font_size: '12sp'
                                    size_hint_x: None
                                    width: self.texture_size[0] + dp(22)
                                    on_release: root.set_library_category('Video')
                                FlatButton:
                                    text: root.chip_labels[2]
                                    style: 'primary' if root.library_category == 'Audio' else 'ghost'
                                    font_size: '12sp'
                                    size_hint_x: None
                                    width: self.texture_size[0] + dp(22)
                                    on_release: root.set_library_category('Audio')
                                FlatButton:
                                    text: root.chip_labels[3]
                                    style: 'primary' if root.library_category == 'Torrents' else 'ghost'
                                    font_size: '12sp'
                                    size_hint_x: None
                                    width: self.texture_size[0] + dp(22)
                                    on_release: root.set_library_category('Torrents')
                                FlatButton:
                                    text: root.chip_labels[4]
                                    style: 'primary' if root.library_category == 'Files' else 'ghost'
                                    font_size: '12sp'
                                    size_hint_x: None
                                    width: self.texture_size[0] + dp(22)
                                    on_release: root.set_library_category('Files')
                                # v3.1.1 (photos) - begin
                                FlatButton:
                                    text: root.chip_labels[5] if len(root.chip_labels) > 5 else tr('Photos')
                                    style: 'primary' if root.library_category == 'Photos' else 'ghost'
                                    font_size: '12sp'
                                    size_hint_x: None
                                    width: self.texture_size[0] + dp(22)
                                    on_release: root.set_library_category('Photos')
                                # v3.1.1 (photos) - end
                        # Continue Watching (only when something is part-watched and no filter is on)
                        BoxLayout:
                            orientation: 'vertical'
                            size_hint_y: None
                            height: dp(122) if root.continue_count and not root.library_collapsed else 0
                            opacity: 1 if root.continue_count and not root.library_collapsed else 0
                            disabled: not root.continue_count or root.library_collapsed
                            SectionLabel:
                                text: tr('CONTINUE WATCHING')
                                height: dp(20)
                            ScrollView:
                                do_scroll_y: False
                                bar_width: 0
                                BoxLayout:
                                    id: continue_strip
                                    size_hint_x: None
                                    width: self.minimum_width
                                    spacing: dp(10)
                        BoxLayout:
                            size_hint_y: None
                            height: dp(28)
                            spacing: dp(8)
                            padding: dp(4), 0
                            Label:
                                text: root.library_summary
                                color: hexc(ui.SILVER)
                                font_size: '13sp'
                                text_size: self.size
                                halign: 'left'
                                valign: 'middle'
                                shorten: True
                            FlatButton:
                                text: tr('Open folder')
                                font_size: '12sp'
                                size_hint_x: None
                                width: dp(104) if root.can_open_folder else 0
                                opacity: 1 if root.can_open_folder else 0
                                disabled: not root.can_open_folder
                                height: dp(30)
                                size_hint_y: None
                                on_release: root.open_folder()
                        RelativeLayout:
                            ListView:
                                id: library_list
                                viewclass: 'LibraryRow'
                                data: root.library_data
                                on_scroll_y: root.library_scrolled(self)
                            EmptyNote:
                                text: root.library_empty
                                opacity: 0 if root.library_data else 1
                    # details of the selected download (wide windows; phones use a popup)
                    DetailPane:
                        id: detail_pane
                        owner: root
                        key: root.detail_key
                        title: root.detail_title
                        thumb: root.detail_thumb
                        info: root.detail_info
                        size_hint_x: None
                        width: max(dp(320), self.parent.width * 0.38) if root.wide else 0
                        opacity: 1 if root.wide else 0
                        disabled: not root.wide

            # ---------------- SETTINGS
            Screen:
                name: 'settings'
                # v3.0 Phase 1 (data safety) - begin
                on_enter: root.refresh_storage_info()
                # v3.0 Phase 1 (data safety) - end
                ScrollView:
                    do_scroll_x: False
                    bar_width: dp(3)
                    GridLayout:
                        cols: 1
                        size_hint_y: None
                        height: self.minimum_height
                        # wide windows: a readable column, centred
                        padding: (max(dp(18), (self.width - dp(760)) / 2) if root.wide else dp(18)), 0, (max(dp(18), (self.width - dp(760)) / 2) if root.wide else dp(18)), dp(18)
                        spacing: dp(2)
                        SectionLabel:
                            text: tr('DOWNLOADS')
                        SettingChoice:
                            title: tr('Quality')
                            FlatSpinner:
                                text: root.quality_label
                                values: root.quality_values
                                size_hint_x: None
                                width: dp(170)
                                on_text: root.set_choice('quality_label', self.text)
                        SettingChoice:
                            title: tr('At the same time')
                            FlatSpinner:
                                text: root.parallel_label
                                values: root.parallel_values
                                size_hint_x: None
                                width: dp(170)
                                on_text: root.set_choice('parallel_label', self.text)
                        SettingToggle:
                            title: tr('Wi-Fi only')
                            sub: tr('Wait for Wi-Fi instead of using mobile data')
                            active: root.wifi_only
                            on_release: root.toggle('wifi_only')
                        SettingToggle:
                            title: tr('Turbo')
                            sub: tr('Faster YouTube downloads (several connections)')
                            active: root.turbo
                            on_release: root.toggle('turbo')
                        SettingToggle:
                            title: tr('Whole playlists')
                            sub: tr('A playlist or channel link downloads every video')
                            active: root.playlist
                            on_release: root.toggle('playlist')
                        SettingToggle:
                            title: tr('Shared links start right away')
                            sub: tr('Off: links shared to VDL wait in Collect for a preview')
                            active: root.share_starts
                            on_release: root.toggle('share_starts')
                        SettingToggle:
                            title: tr('Notifications')
                            sub: tr('Tell me when a download is ready or failed')
                            active: root.notify
                            on_release: root.toggle('notify')
                        SectionLabel:
                            text: tr('PLAYBACK')
                        SettingChoice:
                            title: tr('Play videos')
                            height: dp(56) if root.is_android else 0
                            opacity: 1 if root.is_android else 0
                            disabled: not root.is_android
                            FlatSpinner:
                                text: root.player_label
                                values: root.player_values
                                size_hint_x: None
                                width: dp(170)
                                on_text: root.set_choice('player_label', self.text)
                        Muted:
                            text: tr("You can always choose another app from a video's menu.") if root.is_android else tr("Videos open in your computer's player. Subtitle files saved next to a video are picked up by VLC, mpv and most players.")
                        SectionLabel:
                            text: tr('SUBTITLES')
                        SettingChoice:
                            title: tr('Get subtitles')
                            FlatSpinner:
                                text: root.subtitle_mode_label
                                values: root.subtitle_mode_values
                                size_hint_x: None
                                width: dp(170)
                                on_text: root.set_choice('subtitle_mode_label', self.text)
                        SettingChoice:
                            title: tr('Languages')
                            FlatSpinner:
                                text: root.subtitle_langs_label
                                values: root.subtitle_langs_values
                                size_hint_x: None
                                width: dp(210)
                                on_text: root.set_choice('subtitle_langs_label', self.text)
                        SettingToggle:
                            title: tr('Use automatic captions')
                            sub: tr("Machine-made captions when the uploader gave no subtitles")
                            active: root.auto_captions
                            on_release: root.toggle('auto_captions')
                        Muted:
                            text: tr("Ask me: choose on the Preview card or from a video's menu. Automatic: uploader subtitles in your languages, else automatic captions. Machine translations are only used when you choose them.")
                        SectionLabel:
                            text: tr('STORAGE')
                        Muted:
                            text: tr('Saving to: {folder}', folder=root.folder)
                        # v3.0 Phase 1 (data safety) - begin
                        Muted:
                            id: storage_info
                            text: ''
                        # v3.0 Phase 1 (data safety) - end
                        Widget:
                            size_hint_y: None
                            height: dp(8)
                        FlatButton:
                            text: tr('Open folder')
                            size_hint_y: None
                            height: dp(46) if root.can_open_folder else 0
                            opacity: 1 if root.can_open_folder else 0
                            disabled: not root.can_open_folder
                            on_release: root.open_folder()
                        Widget:
                            size_hint_y: None
                            height: dp(8) if root.has_history else 0
                        FlatButton:
                            text: tr('Find older downloads')
                            size_hint_y: None
                            height: dp(46) if root.has_history else 0
                            opacity: 1 if root.has_history else 0
                            disabled: not root.has_history
                            on_release: root.find_older_downloads(asked=True)
                        Muted:
                            text: tr("Adds files in VDL's download folder that are not in your Library (for example from older versions of VDL). Files are not moved or changed.") if root.has_history else ""
                        # v3.0 Phase 1 (data safety) - begin
                        Widget:
                            size_hint_y: None
                            height: dp(8) if root.has_history else 0
                        FlatButton:
                            text: tr('Back up Library')
                            size_hint_y: None
                            height: dp(46) if root.has_history else 0
                            opacity: 1 if root.has_history else 0
                            disabled: not root.has_history
                            on_release: root.backup_library()
                        Widget:
                            size_hint_y: None
                            height: dp(8) if root.has_history else 0
                        FlatButton:
                            text: tr('Restore from a backup')
                            size_hint_y: None
                            height: dp(46) if root.has_history else 0
                            opacity: 1 if root.has_history else 0
                            disabled: not root.has_history
                            on_release: root.restore_library()
                        Muted:
                            text: tr("A backup is one file with your Library list, Spaces, Plan, playback positions and settings - not the downloaded files themselves. VDL never uploads it.") if root.has_history else ""
                        # v3.0 Phase 1 (data safety) - end
                        SectionLabel:
                            text: tr('ABOUT')
                        Muted:
                            text: tr('VDL {version}  -  made by {author}', version=root.version, author=root.author)
                        Widget:
                            size_hint_y: None
                            height: dp(8)
                        FlatButton:
                            text: tr('About VDL & the author')
                            size_hint_y: None
                            height: dp(46)
                            on_release: root.show_about()

        # ---------------- message line (e.g. "Added 2 links")
        Label:
            text: root.message
            markup: True
            color: hexc(ui.WHITE)
            font_size: '13sp'
            size_hint_y: None
            height: dp(30) if root.message else 0
            opacity: 1 if root.message else 0
            canvas.before:
                Color:
                    rgba: hexc(ui.SURFACE2)
                Rectangle:
                    pos: self.pos
                    size: self.size

        # ---------------- tab bar
        BoxLayout:
            size_hint_y: None
            height: 0 if root.wide else dp(62)
            opacity: 0 if root.wide else 1
            disabled: root.wide
            canvas.before:
                Color:
                    rgba: hexc(ui.SURFACE)
                Rectangle:
                    pos: self.pos
                    size: self.size
                Color:
                    rgba: hexc(ui.LINE)
                Rectangle:
                    pos: self.x, self.top - 1
                    size: self.width, 1
            TabButton:
                text: tr('Collect')
                kind: 'collect'
                active: root.tab == 'collect'
                on_release: root.show_tab('collect')
            # v3.1 (live) - begin
            TabButton:
                text: tr('Live TV')
                kind: 'live'
                active: root.tab == 'live'
                on_release: root.show_tab('live')
            # v3.1 (live) - end
            # v3.0 Phase 2 (plan) - begin
            TabButton:
                text: tr('Plan')
                kind: 'plan'
                active: root.tab == 'plan'
                on_release: root.show_tab('plan')
            # v3.0 Phase 2 (plan) - end
            TabButton:
                text: tr('Activity')
                kind: 'activity'
                active: root.tab == 'activity'
                badge: root.activity_badge
                on_release: root.show_tab('activity')
            TabButton:
                text: tr('Library')
                kind: 'library'
                active: root.tab == 'library'
                on_release: root.show_tab('library')
"""
