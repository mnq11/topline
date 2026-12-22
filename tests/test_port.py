"""The server falls back to the nearest free port when the requested one is busy or blocked."""
import os
import socket
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class PortFallbackTests(unittest.TestCase):
    def test_nearest_free_port(self):
        sys.path.insert(0, os.path.join(ROOT, "server"))
        import app
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        busy = blocker.getsockname()[1]
        srv = None
        try:
            srv = app.make_server("127.0.0.1", busy)
            self.assertGreater(srv.server_address[1], busy)
            self.assertLess(srv.server_address[1], busy + 50)
        finally:
            if srv:
                srv.server_close()
            blocker.close()


if __name__ == "__main__":
    unittest.main()
