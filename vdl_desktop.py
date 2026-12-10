"""
vdl_desktop.py - links handed to the desktop app (Linux, macOS).

Clicking a magnet link in the browser runs the VDL app entry with the link as an
argument (vdl.desktop: Exec=... %u, MimeType=x-scheme-handler/magnet). When VDL
is already open, that second start gives the link to the open window over a
local socket and quits, so the link never opens a second VDL window - the same
as Android's "tapped magnet link" (vdl_android.android_intent_links).

Kivy-free, so it can be tested without a display.
"""

import os
import socket
import tempfile
import threading
from urllib.parse import quote

SOCKET_NAME = "vdl-links.sock"
MAX_BYTES = 256 * 1024          # far more than any batch of links; the rest is dropped
_REPLY = b"ok"


def links_from_args(args):
    """
    Arguments the app was started with -> the links VDL can start, one per line:
    magnet:, http(s):// and .torrent files (a path or a file:// URI). Anything
    else (Kivy options, stray words) is ignored.
    """
    links = []
    for arg in args or []:
        arg = str(arg or "").strip()
        low = arg.lower()
        if low.startswith(("magnet:", "http://", "https://")):
            links.append(arg)
        elif low.startswith("file://") and low.endswith(".torrent"):
            links.append(arg)
        elif low.endswith(".torrent") and os.path.isfile(arg):
            links.append("file://" + quote(os.path.abspath(arg)))
    return "\n".join(dict.fromkeys(links))


def socket_path():
    """
    Where the open VDL window listens: in the user's private runtime folder, or a
    private folder in /tmp. None where that is not possible (Windows, or a /tmp
    folder that is not ours / not private) - then every start is a new window.
    """
    if not hasattr(socket, "AF_UNIX") or not hasattr(os, "getuid"):
        return None
    base = os.environ.get("XDG_RUNTIME_DIR") or ""
    if not os.path.isdir(base):
        base = os.path.join(tempfile.gettempdir(), f"vdl-{os.getuid()}")
        try:
            os.makedirs(base, mode=0o700, exist_ok=True)
        except OSError:
            return None
    try:
        st = os.stat(base)
    except OSError:
        return None
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        return None                         # someone else could talk to it
    return os.path.join(base, SOCKET_NAME)


def send_to_running(text, path=None, timeout=3.0):
    """Give the links to an open VDL window. True when it took them."""
    path = path or socket_path()
    if not text or not path:
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(path)
            s.sendall(text.encode("utf-8")[:MAX_BYTES])
            s.shutdown(socket.SHUT_WR)
            return s.recv(len(_REPLY)) == _REPLY
    except OSError:
        return False                        # no open window (or a stale socket)


def _someone_listening(path):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            s.connect(path)
            return True
    except OSError:
        return False


class LinkListener:
    """
    The open VDL window's side: calls on_links(text) (from a background thread)
    for every batch of links another start hands over.
    """

    def __init__(self, on_links, path=None):
        self.on_links = on_links
        self.path = path or socket_path()
        self._sock = None
        self._inode = None

    def start(self):
        """Listen. False when not possible or another VDL window already listens."""
        if not self.path:
            return False
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            try:
                sock.bind(self.path)
            except OSError:
                if _someone_listening(self.path):
                    sock.close()
                    return False            # VDL opened twice: the first window keeps the links
                os.unlink(self.path)        # left behind by a VDL that crashed
                sock.bind(self.path)
            os.chmod(self.path, 0o600)
            sock.listen(4)
        except OSError as e:
            print("VDL: cannot listen for links from the browser:", e)
            sock.close()
            return False
        self._sock = sock
        self._inode = os.stat(self.path).st_ino
        threading.Thread(target=self._serve, name="vdl-links", daemon=True).start()
        return True

    def _serve(self):
        while self._sock is not None:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return                      # stopped
            with conn:
                try:
                    conn.settimeout(5.0)
                    data = b""
                    while len(data) < MAX_BYTES:
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        data += chunk
                    text = links_from_args(data[:MAX_BYTES].decode("utf-8", "replace").split())
                    if text:
                        self.on_links(text)
                    conn.sendall(_REPLY)
                except (BrokenPipeError, ConnectionResetError):
                    pass                    # the other side only checked that VDL is open
                except Exception as e:
                    print("VDL: could not take links from the browser:", repr(e))

    def stop(self):
        sock, self._sock = self._sock, None
        if sock is None or not self.path:
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)     # wakes the waiting accept()
        except OSError:
            pass
        sock.close()
        try:                                # remove the socket only while it is still ours
            if os.stat(self.path).st_ino == self._inode:
                os.unlink(self.path)
        except OSError:
            pass
