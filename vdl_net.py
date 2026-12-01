"""
vdl_net.py - is there a usable internet connection, and is it metered?

Used to wait for the connection instead of failing ("Waiting for connection"),
and for the Wi-Fi-only option.

Android: the system's ConnectivityManager (no network traffic). Desktop: a
quick TCP connection to well-known public DNS servers (no data is sent).
Results are cached for a few seconds, so it is cheap to call often.
"""

import socket
import sys
import threading
import time

IS_ANDROID = hasattr(sys, "getandroidapilevel")

# Android NetworkCapabilities constants
_NET_CAPABILITY_INTERNET = 12
_TRANSPORT_CELLULAR, _TRANSPORT_WIFI, _TRANSPORT_ETHERNET = 0, 1, 3

PROBE_HOSTS = (("1.1.1.1", 443), ("8.8.8.8", 443), ("9.9.9.9", 443))
CACHE_SECONDS = 3.0


class NetState:
    """online: True/False; metered: True (mobile data), False, or None (unknown)."""

    def __init__(self, online, metered=None, kind="unknown"):
        self.online, self.metered, self.kind = online, metered, kind

    def allows(self, wifi_only):
        return self.online and not (wifi_only and self.metered)

    def __repr__(self):
        return f"NetState(online={self.online}, metered={self.metered}, kind={self.kind!r})"


_context = None          # Android: an Activity/Context, set by the app on the main thread
_cache = (0.0, None)
_lock = threading.Lock()


def set_android_context(context):
    global _context
    _context = context


def _android_state():
    if _context is None:
        return NetState(True)                         # can't tell: don't block downloads
    from jnius import cast
    cm = cast("android.net.ConnectivityManager", _context.getSystemService("connectivity"))
    net = cm.getActiveNetwork()
    if net is None:
        return NetState(False, kind="none")
    caps = cm.getNetworkCapabilities(net)
    if caps is None or not caps.hasCapability(_NET_CAPABILITY_INTERNET):
        return NetState(False, kind="none")
    if caps.hasTransport(_TRANSPORT_WIFI) or caps.hasTransport(_TRANSPORT_ETHERNET):
        kind = "wifi"
    elif caps.hasTransport(_TRANSPORT_CELLULAR):
        kind = "mobile"
    else:
        kind = "other"
    return NetState(True, metered=bool(cm.isActiveNetworkMetered()), kind=kind)


def _desktop_state():
    for host in PROBE_HOSTS:
        try:
            socket.create_connection(host, timeout=3).close()
            return NetState(True, metered=False, kind="wifi")
        except OSError:
            continue
    return NetState(False, kind="none")


def network_state(max_age=CACHE_SECONDS):
    """The current NetState (cached for max_age seconds)."""
    global _cache
    with _lock:
        at, state = _cache
        if state is not None and time.time() - at < max_age:
            return state
    try:
        state = _android_state() if IS_ANDROID else _desktop_state()
    except Exception as e:                            # never break downloads over this
        print("VDL: network check failed:", e)
        state = NetState(True)
    with _lock:
        _cache = (time.time(), state)
    return state
