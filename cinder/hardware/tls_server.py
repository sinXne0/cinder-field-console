"""Small bounded HTTPS/HTTP server with TLS handshake off the accept loop."""

from __future__ import annotations

import ssl
import threading
from http.server import ThreadingHTTPServer


class SecureThreadingHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer with a connection cap and per-worker TLS handshake.

    Wrapping the *listening* socket performs the handshake inside accept(),
    so one stalled client blocks every other connection.  This subclass keeps
    the listen socket plain and wraps accepted sockets in worker threads with
    a short handshake timeout.
    """

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, ssl_context: ssl.SSLContext | None = None,
                 max_clients: int = 32):
        super().__init__(address, handler)
        self.ssl_context = ssl_context
        self._slots = threading.BoundedSemaphore(max(1, int(max_clients)))

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Connection: close\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass
            try:
                self.shutdown_request(request)
            except OSError:
                pass
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            try:
                self.shutdown_request(request)
            except OSError:
                pass
            raise

    def process_request_thread(self, request, client_address):
        try:
            if self.ssl_context is not None:
                try:
                    request.settimeout(10.0)
                    request = self.ssl_context.wrap_socket(
                        request, server_side=True)
                except (ssl.SSLError, OSError):
                    try:
                        self.shutdown_request(request)
                    except OSError:
                        pass
                    return
            try:
                self.finish_request(request, client_address)
            except Exception:
                self.handle_error(request, client_address)
            finally:
                try:
                    self.shutdown_request(request)
                except OSError:
                    pass
        finally:
            self._slots.release()
