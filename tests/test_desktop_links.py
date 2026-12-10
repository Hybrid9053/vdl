"""
Desktop link hand-off (vdl_desktop.py): a magnet link clicked in the browser
starts in VDL - in the open window when there is one, never a second window.
"""

import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import vdl_desktop  # noqa: E402

MAGNET = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Big+Buck+Bunny&tr=udp%3A%2F%2Ftracker.example%3A1337"


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "needs Unix sockets")
class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="vdl-links-")
        self.path = os.path.join(self.dir, "links.sock")
        self.got = []
        self.event = threading.Event()
        self.listeners = []

    def tearDown(self):
        for listener in self.listeners:
            listener.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def listener(self):
        def on_links(text):
            self.got.append(text)
            self.event.set()
        listener = vdl_desktop.LinkListener(on_links, path=self.path)
        self.listeners.append(listener)
        return listener


class LinksFromArgs(unittest.TestCase):
    def test_magnet_from_the_browser(self):
        self.assertEqual(vdl_desktop.links_from_args([MAGNET]), MAGNET)

    def test_web_links_and_torrent_uri(self):
        args = ["https://example.com/v", "http://x.org/a", "file:///home/u/a%20b.torrent"]
        self.assertEqual(vdl_desktop.links_from_args(args).splitlines(), args)

    def test_torrent_path_becomes_file_uri(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "my file.torrent")
            open(path, "wb").close()
            text = vdl_desktop.links_from_args([path])
            self.assertTrue(text.startswith("file://") and text.endswith("my%20file.torrent"))
            import vdl_core
            self.assertEqual(vdl_core.extract_urls(text), [text])   # add_links accepts it

    def test_ignores_other_arguments(self):
        self.assertEqual(vdl_desktop.links_from_args(["--size=800x600", "", None, "hello",
                                                      "/no/such/file.torrent", "ftp://x"]), "")

    def test_duplicates_once(self):
        self.assertEqual(vdl_desktop.links_from_args([MAGNET, MAGNET]), MAGNET)

    def test_magnet_survives_add_links_parsing(self):
        import vdl_core
        self.assertEqual(vdl_core.extract_urls(vdl_desktop.links_from_args([MAGNET])), [MAGNET])


class HandOff(Base):
    def test_open_window_takes_the_link(self):
        self.assertTrue(self.listener().start())
        self.assertTrue(vdl_desktop.send_to_running(MAGNET, path=self.path))
        self.assertTrue(self.event.wait(3))
        self.assertEqual(self.got, [MAGNET])

    def test_no_open_window(self):
        self.assertFalse(vdl_desktop.send_to_running(MAGNET, path=self.path))

    def test_nothing_to_send(self):
        self.assertTrue(self.listener().start())
        self.assertFalse(vdl_desktop.send_to_running("", path=self.path))

    def test_socket_is_private(self):
        self.assertTrue(self.listener().start())
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_stale_socket_from_a_crash_is_replaced(self):
        dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        dead.bind(self.path)
        dead.close()                                # file left, nobody listening
        self.assertFalse(vdl_desktop.send_to_running(MAGNET, path=self.path))
        self.assertTrue(self.listener().start())
        self.assertTrue(vdl_desktop.send_to_running(MAGNET, path=self.path))

    def test_second_window_does_not_steal_the_links(self):
        self.assertTrue(self.listener().start())
        self.assertFalse(self.listener().start())
        self.assertTrue(vdl_desktop.send_to_running(MAGNET, path=self.path))
        self.assertTrue(self.event.wait(3))
        self.assertEqual(self.got, [MAGNET])

    def test_only_links_are_passed_on(self):
        self.assertTrue(self.listener().start())
        self.assertTrue(vdl_desktop.send_to_running(f"rm -rf / {MAGNET} --evil", path=self.path))
        self.assertTrue(self.event.wait(3))
        self.assertEqual(self.got, [MAGNET])

    def test_stop_removes_the_socket(self):
        listener = self.listener()
        self.assertTrue(listener.start())
        listener.stop()
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(vdl_desktop.send_to_running(MAGNET, path=self.path))

    def test_stop_keeps_a_newer_windows_socket(self):
        first = self.listener()
        self.assertTrue(first.start())
        first._sock.close()  # type: ignore[union-attr]  # first window hung up without cleaning
        os.unlink(self.path)
        second = self.listener()
        self.assertTrue(second.start())
        first.stop()
        self.assertTrue(os.path.exists(self.path))


@unittest.skipUnless(hasattr(os, "getuid"), "Unix only")
class SocketPath(unittest.TestCase):
    def test_runtime_dir(self):
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o700)
            old = os.environ.get("XDG_RUNTIME_DIR")
            os.environ["XDG_RUNTIME_DIR"] = d
            try:
                self.assertEqual(vdl_desktop.socket_path(), os.path.join(d, vdl_desktop.SOCKET_NAME))
                os.chmod(d, 0o777)                  # other users could connect: refuse
                self.assertIsNone(vdl_desktop.socket_path())
            finally:
                if old is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = old


if __name__ == "__main__":
    unittest.main()
