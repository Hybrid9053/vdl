"""
vdl_live_ui.py - the Live TV destination (v3.1): Discover, Following and Latest,
channel details and the hand-over to the live player.

Self-contained: its own state lives here (LiveView), not on Root, so Live TV
stays separate from downloads, the Library and the Plan. Root only shows the
screen and calls LiveView.refresh() when the tab opens.

Channels come only from vdl_live (owner-approved, class "A", never YouTube);
the user's Following / recently watched from vdl_live_store.
"""

from kivy.app import App
from kivy.clock import Clock
from kivy.lang import Builder
from kivy.properties import BooleanProperty, ListProperty, ObjectProperty, StringProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.metrics import dp
from kivy.uix.modalview import ModalView

import vdl_live
import vdl_ui as ui
from vdl_i18n import tr

PAGES = ("discover", "following", "latest")


def user_region():
    """The user's country (two letters) from the phone / computer settings, or ''."""
    try:
        import vdl_core
        if vdl_core.IS_ANDROID:
            from jnius import autoclass
            return (autoclass("java.util.Locale").getDefault().getCountry() or "").upper()
        import locale
        loc = locale.getlocale()[0] or ""
        return loc.split("_")[1][:2].upper() if "_" in loc else ""
    except Exception:
        return ""


def channel_sub(channel):
    """'TZ · Swahili, English · News' - what a row says under the name."""
    parts = [channel.country, ", ".join(channel.languages[:2]), ", ".join(channel.categories[:2])]
    return "  ·  ".join(p for p in parts if p)


class LiveTab(ButtonBehavior, Label):
    """Discover / Following / Latest switch at the top of Live TV."""
    active = BooleanProperty(False)


class ChannelRow(ButtonBehavior, BoxLayout):
    channel_id = StringProperty("")
    name = StringProperty("")
    sub = StringProperty("")
    logo = StringProperty("")
    following = BooleanProperty(False)
    view = ObjectProperty(None, allownone=True)

    def on_release(self):
        if self.view:
            self.view.open_channel(self.channel_id)


class ChannelSheet(ModalView):
    """A channel's details: Watch live, Follow, and what it is."""
    view = ObjectProperty(None, allownone=True)
    channel_id = StringProperty("")
    name = StringProperty("")
    sub = StringProperty("")
    description = StringProperty("")
    logo = StringProperty("")
    following = BooleanProperty(False)
    note = StringProperty("")             # e.g. only plays in some countries
    can_watch = BooleanProperty(True)


class LiveView(BoxLayout):
    page = StringProperty("discover")
    query = StringProperty("")
    category = StringProperty("")
    categories = ListProperty([])
    message = StringProperty("")           # shown when a page has nothing to list

    def __init__(self, **kw):
        super().__init__(**kw)
        self.catalogue = None
        self.store = None
        self.region = ""
        self._search = Clock.create_trigger(lambda dt: self.show(), 0.25)

    # ----- data
    def _load(self):
        if self.catalogue is None:
            self.catalogue = vdl_live.load_bundled()
            for cid, reason in self.catalogue.refused:
                print(f"VDL: Live TV channel {cid} not listed: {reason}")
            self.region = user_region()
        if self.store is None:
            app = App.get_running_app()
            folder = getattr(app, "user_data_dir", None)
            if folder:
                try:
                    import vdl_live_store
                    self.store = vdl_live_store.LiveStore(folder)
                except Exception as e:
                    print("VDL: Live TV following/recent not available:", repr(e))

    def _following(self):
        return set(self.store.following()) if self.store else set()

    # ----- pages
    def refresh(self):
        """Called by Root when the Live TV tab opens."""
        self._load()
        self.categories = self.catalogue.categories()
        if self.category not in self.categories:
            self.category = ""
        self.show()

    def set_page(self, page):
        if page in PAGES:
            self.page = page
            self.show()

    def set_query(self, text):
        self.query = text
        self._search()

    def set_category(self, category):
        self.category = "" if category == self.category else category
        self.show()

    def show(self):
        if self.catalogue is None:
            return
        box = self.ids.live_box
        box.clear_widgets()
        following = self._following()
        if self.page == "discover":
            self._fill_chips()
            channels = self.catalogue.find(self.query, self.category)
            self._rows(box, channels, following)
            if not len(self.catalogue):
                self.message = tr("No channels yet.\n\nVDL only lists channels whose broadcasters allow "
                                  "them to be watched in VDL. They will appear here as permissions are "
                                  "confirmed - nothing to set up.")
            elif not channels:
                self.message = tr("No channel matches. Try another word or category.")
            else:
                self.message = ""
        elif self.page == "following":
            ids = self.store.following() if self.store else []
            channels = [c for c in (self.catalogue.get(i) for i in ids) if c]
            self._rows(box, channels, following)
            self.message = "" if channels else tr("Channels you follow appear here.\n\nOpen a channel in "
                                                  "Discover and tap Follow.")
        else:
            recent = [c for c in (self.catalogue.get(i) for i in (self.store.recent() if self.store else []))
                      if c]
            seen = {c.id for c in recent}                  # each channel once on the page
            new = [c for c in self.catalogue.new_channels() if c.id not in seen]
            if recent:
                box.add_widget(self._section(tr("RECENTLY WATCHED")))
                self._rows(box, recent, following)
            if new:
                box.add_widget(self._section(tr("NEW IN VDL")))
                self._rows(box, new, following)
            self.message = "" if (recent or new) else tr("Channels you watched and channels new in VDL "
                                                         "appear here.")

    def _section(self, text):
        from kivy.factory import Factory
        return Factory.SectionLabel(text=text)          # VDL's section heading (vdl_ui.KV)

    def _rows(self, box, channels, following):
        for c in channels:
            box.add_widget(ChannelRow(channel_id=c.id, name=c.name, sub=channel_sub(c), logo=c.logo,
                                      following=c.id in following, view=self))

    def _fill_chips(self):
        chips = self.ids.live_chips
        chips.clear_widgets()
        for cat in ([""] + self.categories) if self.categories else []:
            active = cat == self.category
            chip = ui.FlatButton(text=cat or tr("All"), style="primary" if active else "ghost",
                                 font_size="13sp", size_hint=(None, 1))
            chip.texture_update()
            chip.width = chip.texture_size[0] + dp(28)
            chip.bind(on_release=lambda w, c=cat: self.set_category(c))
            chips.add_widget(chip)

    # ----- a channel
    def open_channel(self, cid):
        channel = self.catalogue.get(cid) if self.catalogue else None
        if channel is None:
            return
        plays = channel.plays_in(self.region)
        note = "" if plays else tr("The broadcaster allows this channel only in: {regions}",
                                   regions=", ".join(channel.regions))
        sheet = ChannelSheet(view=self, channel_id=cid, name=channel.name, sub=channel_sub(channel),
                             description=channel.description, logo=channel.logo,
                             following=bool(self.store and self.store.is_following(cid)),
                             note=note, can_watch=plays)
        sheet.open()
        return sheet

    def toggle_follow(self, sheet):
        if not self.store:
            return
        follow = not sheet.following
        self.store.set_following(sheet.channel_id, follow)
        sheet.following = follow
        self.show()

    def watch(self, sheet):
        channel = self.catalogue.get(sheet.channel_id) if self.catalogue else None
        if channel is None or not channel.plays_in(self.region):
            return
        import vdl_live_player
        ok, problem = vdl_live_player.play(channel)
        if ok:
            if self.store:
                self.store.watched(channel.id)
            sheet.dismiss()
            if self.page == "latest":
                self.show()
        else:
            root = ui.app_root()
            if root:
                root.say(problem, 8)

    def close(self):
        if self.store:
            self.store.close()
            self.store = None


KV = """
#:import tr vdl_i18n.tr
#:import hexc kivy.utils.get_color_from_hex
#:import ui vdl_ui

<LiveTab>:
    font_size: '14sp'
    bold: self.active
    color: hexc(ui.WHITE) if self.active else hexc(ui.SILVER_DIM)
    size_hint_x: None
    width: self.texture_size[0] + dp(24)
    canvas.after:
        Color:
            rgba: hexc(ui.SILVER) if self.active else (0, 0, 0, 0)
        Rectangle:
            pos: self.x + dp(12), self.y + dp(4)
            size: self.width - dp(24), dp(2)

<ChannelRow>:
    orientation: 'horizontal'
    size_hint_y: None
    height: dp(76)
    padding: dp(10), dp(10)
    spacing: dp(12)
    canvas.before:
        Color:
            rgba: hexc(ui.SURFACE2) if self.state == 'down' else hexc(ui.SURFACE)
        RoundedRectangle:
            pos: self.x, self.y + dp(4)
            size: self.width, self.height - dp(8)
            radius: [dp(14)]
    FloatLayout:
        size_hint: None, None
        size: dp(64), dp(48)
        pos_hint: {'center_y': 0.5}
        canvas.before:
            Color:
                rgba: hexc(ui.LINE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(8)]
        LineIcon:
            kind: 'live'
            tint: hexc(ui.SILVER_DIM)
            size_hint: None, None
            size: dp(22), dp(22)
            pos_hint: {'center_x': 0.5, 'center_y': 0.5}
            opacity: 0 if root.logo else 1
        AsyncImage:
            source: root.logo
            fit_mode: 'contain'
            pos_hint: {'x': 0, 'y': 0}
            opacity: 1 if root.logo else 0
    BoxLayout:
        orientation: 'vertical'
        padding: 0, dp(4)
        Label:
            text: root.name
            bold: True
            font_size: '15sp'
            color: hexc(ui.WHITE)
            text_size: self.size
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            valign: 'middle'
        Label:
            text: root.sub
            font_size: '12sp'
            color: hexc(ui.MUTED)
            text_size: self.size
            shorten: True
            shorten_from: 'right'
            halign: 'left'
            valign: 'middle'
    Label:
        text: tr('Following') if root.following else ''
        font_size: '11sp'
        color: hexc(ui.SILVER)
        size_hint_x: None
        width: self.texture_size[0] + dp(6) if root.following else 0

<ChannelSheet>:
    size_hint: (None, None)
    width: min(dp(520), self.parent.width - dp(24)) if self.parent else dp(360)
    height: sheet_box.minimum_height
    background: ''
    background_color: 0, 0, 0, 0
    overlay_color: 0, 0, 0, 0.6
    BoxLayout:
        id: sheet_box
        orientation: 'vertical'
        size_hint_y: None
        height: self.minimum_height
        padding: dp(20), dp(18), dp(20), dp(18)
        spacing: dp(10)
        canvas.before:
            Color:
                rgba: hexc(ui.SURFACE)
            RoundedRectangle:
                pos: self.pos
                size: self.size
                radius: [dp(18)]
        BoxLayout:
            size_hint_y: None
            height: dp(56)
            spacing: dp(14)
            FloatLayout:
                size_hint: None, None
                size: dp(72), dp(54)
                canvas.before:
                    Color:
                        rgba: hexc(ui.LINE)
                    RoundedRectangle:
                        pos: self.pos
                        size: self.size
                        radius: [dp(8)]
                LineIcon:
                    kind: 'live'
                    tint: hexc(ui.SILVER_DIM)
                    size_hint: None, None
                    size: dp(24), dp(24)
                    pos_hint: {'center_x': 0.5, 'center_y': 0.5}
                    opacity: 0 if root.logo else 1
                AsyncImage:
                    source: root.logo
                    fit_mode: 'contain'
                    pos_hint: {'x': 0, 'y': 0}
                    opacity: 1 if root.logo else 0
            BoxLayout:
                orientation: 'vertical'
                Label:
                    text: root.name
                    bold: True
                    font_size: '18sp'
                    color: hexc(ui.WHITE)
                    text_size: self.size
                    shorten: True
                    shorten_from: 'right'
                    halign: 'left'
                    valign: 'middle'
                Label:
                    text: root.sub
                    font_size: '12sp'
                    color: hexc(ui.MUTED)
                    text_size: self.size
                    shorten: True
                    shorten_from: 'right'
                    halign: 'left'
                    valign: 'middle'
        Label:
            text: root.description
            font_size: '13sp'
            color: hexc(ui.SILVER)
            text_size: self.width, None
            size_hint_y: None
            height: self.texture_size[1] if root.description else 0
            halign: 'left'
        Label:
            text: root.note
            font_size: '12sp'
            color: hexc(ui.SILVER_DIM)
            text_size: self.width, None
            size_hint_y: None
            height: self.texture_size[1] if root.note else 0
            halign: 'left'
        BoxLayout:
            size_hint_y: None
            height: dp(46)
            spacing: dp(10)
            FlatButton:
                text: tr('Watch live')
                style: 'primary' if root.can_watch else 'ghost'
                disabled: not root.can_watch
                on_release: root.view.watch(root)
            FlatButton:
                text: tr('Following') if root.following else tr('Follow')
                style: 'ghost'
                size_hint_x: None
                width: dp(130)
                on_release: root.view.toggle_follow(root)

<LiveView>:
    orientation: 'vertical'
    padding: (max(dp(12), (self.width - dp(820)) / 2) if self.width > dp(900) else dp(12)), 0, (max(dp(12), (self.width - dp(820)) / 2) if self.width > dp(900) else dp(12)), dp(4)
    spacing: dp(6)
    BoxLayout:
        size_hint_y: None
        height: dp(40)
        LiveTab:
            text: tr('Discover')
            active: root.page == 'discover'
            on_release: root.set_page('discover')
        LiveTab:
            text: tr('Following')
            active: root.page == 'following'
            on_release: root.set_page('following')
        LiveTab:
            text: tr('Latest')
            active: root.page == 'latest'
            on_release: root.set_page('latest')
        Widget:
    TextInput:
        id: live_search
        hint_text: tr('Search channels')
        multiline: False
        size_hint_y: None
        height: dp(44) if root.page == 'discover' else 0
        opacity: 1 if root.page == 'discover' else 0
        disabled: root.page != 'discover'
        font_size: '15sp'
        padding: dp(14), dp(11)
        background_normal: ''
        background_active: ''
        background_color: hexc(ui.SURFACE)
        foreground_color: hexc(ui.WHITE)
        hint_text_color: hexc(ui.SILVER_DIM)
        cursor_color: hexc(ui.SILVER)
        on_text: root.set_query(self.text)
    ScrollView:
        size_hint_y: None
        height: dp(36) if (root.page == 'discover' and root.categories) else 0
        opacity: 1 if (root.page == 'discover' and root.categories) else 0
        do_scroll_y: False
        bar_width: 0
        BoxLayout:
            id: live_chips
            size_hint_x: None
            width: self.minimum_width
            spacing: dp(8)
    FloatLayout:
        ScrollView:
            pos_hint: {'x': 0, 'y': 0}
            do_scroll_x: False
            bar_width: dp(3)
            bar_color: hexc(ui.SILVER_DIM)
            scroll_type: ['bars', 'content']
            BoxLayout:
                id: live_box
                orientation: 'vertical'
                size_hint_y: None
                height: self.minimum_height
                spacing: dp(2)
                padding: 0, dp(4), 0, dp(16)
        Label:
            text: root.message
            font_size: '14sp'
            color: hexc(ui.MUTED)
            text_size: min(self.width - dp(32), dp(420)), None
            halign: 'center'
            valign: 'top'
            size_hint: 1, None
            height: self.texture_size[1]
            pos_hint: {'center_x': 0.5, 'top': 0.9}
            opacity: 1 if root.message else 0
"""

Builder.load_string(KV, filename="vdl_live_ui.kv")
