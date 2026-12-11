"""
vdl_torrent.py - BitTorrent downloads (magnet links and .torrent files) for VDL.

The work is done by aria2 (https://aria2.github.io), driven through its
XML-RPC interface on 127.0.0.1 with a random secret token:
  * Desktop: the system `aria2c` (sudo apt install aria2 / brew install aria2).
  * Android: the official aria2 Android build, shipped inside the APK as
    lib/arm64-v8a/libaria2c.so (64-bit ARM phones, Android 9 or newer).

Downloads stop as soon as they finish (no seeding), so VDL does not keep
uploading in the background.
"""

import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import xmlrpc.client
from urllib.parse import unquote, urlparse

IS_ANDROID = hasattr(sys, "getandroidapilevel") or "ANDROID_ARGUMENT" in os.environ
MIN_ANDROID_API = 28      # the official aria2 Android build needs Android 9+

# Used when a magnet link has no trackers of its own: a DHT entry point so
# peers can be found from a fresh start, plus a few large public trackers.
DHT_ENTRY_POINT = "router.bittorrent.com:6881"
# Checked answering on 2026-12-11 (UDP tracker handshake)
PUBLIC_TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://explodie.org:6969/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://open.tracker.cl:1337/announce",
    "udp://tracker.qu.ax:6969/announce",
    "udp://tracker.theoks.net:6969/announce",
]

STATUS_KEYS = ["status", "totalLength", "completedLength", "downloadSpeed", "numSeeders",
               "connections", "followedBy", "errorMessage", "errorCode", "bittorrent", "dir", "files"]


def is_torrent_link(url):
    """True for magnet links and links/paths ending in .torrent."""
    u = (url or "").strip()
    if u.lower().startswith("magnet:?"):
        return True
    return urlparse(u).path.lower().endswith(".torrent")


def local_torrent_path(uri):
    """Path of a local .torrent file given as file:///path/x.torrent, else None."""
    u = (uri or "").strip()
    if u.lower().startswith("file://") and u.lower().endswith(".torrent"):
        return unquote(urlparse(u).path)
    return None


def _android_context():
    from jnius import autoclass
    return autoclass("org.kivy.android.PythonActivity").mActivity


def find_aria2():
    """Return (path_to_aria2c, None) or (None, reason it is unavailable)."""
    if not IS_ANDROID:
        path = shutil.which("aria2c")
        if path:
            return path, None
        return None, "torrent downloads need aria2 - install it (e.g. sudo apt install aria2)"
    try:
        from jnius import autoclass
        sdk = autoclass("android.os.Build$VERSION").SDK_INT
        abis = list(autoclass("android.os.Build").SUPPORTED_ABIS)
        lib_dir = _android_context().getApplicationInfo().nativeLibraryDir
    except Exception as e:
        return None, f"could not inspect this phone ({e})"
    if sdk < MIN_ANDROID_API:
        return None, "torrent downloads need Android 9 or newer"
    path = os.path.join(lib_dir, "libaria2c.so")
    if "arm64-v8a" not in abis or not os.access(path, os.X_OK):
        return None, "torrent downloads are only available on 64-bit ARM phones"
    return path, None


RPC_TIMEOUT = 15        # seconds for one call to aria2
SPAWN_TIMEOUT = 20      # seconds to launch the aria2 process


def _popen_with_timeout(args, env, err_file, timeout):
    """
    Launch aria2 with a time limit. Python starts programs by cloning the app
    process (fork); on Android, if another thread is busy inside native code at
    that moment the clone can hang before aria2 starts (seen on the emulator
    while another download ran). Then give up instead of blocking a download.
    """
    result = {}

    def launch():
        try:
            if IS_ANDROID:
                result["proc"] = _JavaProcess.start(args, env, err_file.name)
            else:
                result["proc"] = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL,
                                                  stdout=subprocess.DEVNULL, stderr=err_file)
        except Exception as e:                    # reported to the caller below
            result["error"] = e

    t = threading.Thread(target=launch, daemon=True)
    t.start()
    t.join(timeout)
    if "proc" in result:
        return result["proc"]
    if "error" in result:
        raise RuntimeError(f"aria2 could not start: {result['error']}")
    raise RuntimeError("the download engine (aria2) did not start in time - try again")


class _TimeoutTransport(xmlrpc.client.Transport):
    def __init__(self, timeout):
        super().__init__()
        self._timeout = timeout

    def make_connection(self, host):
        conn = super().make_connection(host)
        conn.timeout = self._timeout
        return conn


class _JavaProcess:
    """
    Android: start aria2 with Java's ProcessBuilder instead of Python's
    subprocess. Python clones the whole app process (fork) to start a program,
    and on Android that clone can hang before the program starts (seen on the
    emulator). ProcessBuilder is the standard thread-safe way for Android apps.
    Offers the small part of the Popen interface VDL uses.
    """

    def __init__(self, jproc):
        self._p = jproc
        self.returncode = None

    @classmethod
    def start(cls, args, env, err_path):
        from jnius import autoclass
        command = autoclass("java.util.ArrayList")()
        for arg in args:
            command.add(str(arg))
        builder = autoclass("java.lang.ProcessBuilder")(command)
        java_env = builder.environment()
        for key in ("HOME",):
            if key in env:
                java_env.put(key, env[key])
        File = autoclass("java.io.File")
        builder.redirectOutput(File(os.devnull))
        builder.redirectError(File(err_path))
        return cls(builder.start())

    @property
    def pid(self):
        try:
            return self._p.pid()
        except Exception:
            return None

    def poll(self):
        if self.returncode is None and not self._p.isAlive():
            self.returncode = self._p.exitValue()
        return self.returncode

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.time() + timeout
        while self.poll() is None:
            if deadline is not None and time.time() > deadline:
                raise subprocess.TimeoutExpired("aria2c", timeout)
            time.sleep(0.1)
        return self.returncode

    def kill(self):
        try:
            self._p.destroyForcibly()
        except Exception:
            pass


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Aria2:
    """One aria2c process, started on first use and controlled over XML-RPC."""

    def __init__(self, binary, download_dir, state_dir, ca_file=None):
        self.binary = binary
        self.download_dir = download_dir
        self.state_dir = state_dir
        self.ca_file = ca_file
        self.port = _free_port()
        self.secret = secrets.token_hex(16)
        self.proc = None
        self._lock = threading.Lock()

    # ----- process
    def start(self):
        os.makedirs(self.download_dir, exist_ok=True)
        os.makedirs(self.state_dir, exist_ok=True)
        args = [
            self.binary,
            "--enable-rpc=true", f"--rpc-listen-port={self.port}", "--rpc-listen-all=false",
            f"--conf-path={self._write_conf()}",   # holds the RPC secret (not on the command line)
            f"--dir={self.download_dir}",
            "--seed-time=0", "--bt-save-metadata=false",
            "--follow-torrent=mem", "--follow-metalink=mem",
            "--continue=true", "--auto-file-renaming=true",
            "--file-allocation=none", "--max-concurrent-downloads=5",
            "--bt-max-peers=80", "--enable-dht=true",
            # aria2's default 50K stops looking for more peers once a torrent
            # passes 50 KB/s - it then sits on a handful of peers
            "--bt-request-peer-speed-limit=10M", "--enable-dht6=false",
            f"--dht-file-path={os.path.join(self.state_dir, 'dht.dat')}",
            f"--dht-entry-point={DHT_ENTRY_POINT}",
            f"--bt-tracker={','.join(PUBLIC_TRACKERS)}",
            "--summary-interval=0", "--console-log-level=error", "--quiet=true",
            f"--log={os.path.join(self.state_dir, 'aria2.log')}", "--log-level=notice",
        ]
        if not IS_ANDROID:
            # Quit if VDL dies. Not on Android: the app sandbox stops aria2 from
            # seeing VDL's process, so it would quit at once (Android already
            # kills an app's child processes together with the app).
            args.append(f"--stop-with-process={os.getpid()}")
        if self.ca_file:
            args.append(f"--ca-certificate={self.ca_file}")
        if IS_ANDROID:
            # Android has no /etc/resolv.conf: use the system resolver instead of c-ares.
            args.append("--async-dns=false")
        env = dict(os.environ, HOME=self.state_dir)
        err_path = os.path.join(self.state_dir, "aria2-stderr.txt")
        with open(err_path, "wb") as err_file:     # a file, so a full pipe can never block aria2
            self.proc = _popen_with_timeout(args, env, err_file, SPAWN_TIMEOUT)
        deadline = time.time() + 10
        while time.time() < deadline:
            if self.proc.poll() is not None:
                with open(err_path, "rb") as fh:
                    err = fh.read().decode(errors="replace").strip()
                raise RuntimeError(f"aria2 could not start: {err or 'exit code %s' % self.proc.returncode}")
            try:
                self._call("getVersion")
                return
            except (ConnectionError, OSError):
                time.sleep(0.2)
        raise RuntimeError("aria2 did not respond")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self._call("shutdown")
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()

    # ----- RPC
    def _write_conf(self):
        """aria2 settings file readable only by this user: keeps the RPC secret
        out of the process list (/proc/<pid>/cmdline) on shared computers."""
        path = os.path.join(self.state_dir, "aria2-rpc.conf")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(f"rpc-secret={self.secret}\n")
        os.chmod(path, 0o600)
        return path

    def _call(self, method, *params):
        with self._lock:
            # A time limit, so a stalled aria2 cannot block every download and Cancel
            server = xmlrpc.client.ServerProxy(f"http://127.0.0.1:{self.port}/rpc",
                                               transport=_TimeoutTransport(RPC_TIMEOUT))
            try:
                return getattr(server.aria2, method)(f"token:{self.secret}", *params)
            except (ConnectionError, OSError) as e:
                # If aria2 quit, report why instead of a bare connection error
                if self.proc is not None and self.proc.poll() is not None:
                    raise RuntimeError(f"aria2 stopped (exit code {self.proc.returncode}): "
                                       f"{self.last_log_line()}") from e
                raise

    def last_log_line(self):
        try:
            with open(os.path.join(self.state_dir, "aria2.log"), errors="replace") as fh:
                lines = [ln.strip() for ln in fh if "ERROR" in ln or "WARN" in ln]
            return lines[-1][-200:] if lines else "no error logged"
        except OSError:
            return "no log"

    def add(self, uri, options=None):
        options = options or {}
        path = local_torrent_path(uri)
        if path:                               # a .torrent file on this device
            with open(path, "rb") as fh:
                return self._call("addTorrent", xmlrpc.client.Binary(fh.read()), [], options)
        return self._call("addUri", [uri], options)

    def status(self, gid):
        return self._call("tellStatus", gid, STATUS_KEYS)

    def remove(self, gid):
        try:
            self._call("forceRemove", gid)
        except Exception:
            pass


def torrent_name(status):
    """Name of the torrent from an aria2 status (None while fetching metadata)."""
    info = (status.get("bittorrent") or {}).get("info") or {}
    return info.get("name")


def output_path(status):
    """Where the finished download is: the torrent's folder or its single file."""
    name = torrent_name(status)
    if name:
        return os.path.join(status.get("dir") or "", name)
    files = status.get("files") or []
    return files[0].get("path") if files else None
