"""A listener whose player buffer is full reads slowly or not at all for a while.

Production lost the end of songs for them (2026-12-29): the server gave up after 20 s,
and closing early made the hosting proxy (Envoy) drop what it had not read yet.
"""
import http.client
import io
import socket
import threading
import time
import unittest
from unittest.mock import Mock, patch

from test_security import onda
from streaming import ResumableResponse, resumable

SONG = bytes(range(256)) * 4 * 6000  # ~6 MB: more than the sockets can hold


class Upstream(io.BytesIO):
    """An HTTP response for SONG[start:], optionally dying after some bytes."""
    def __init__(self, start=0, end=None, die_after=None, total=len(SONG)):
        end = len(SONG) - 1 if end is None else end
        super().__init__(SONG[start:end + 1][:die_after]); self.status = 206
        self.names = {'content-type': 'audio/mp4', 'content-length': str(end - start + 1), 'content-range': f'bytes {start}-{end}/{total}'}
    def getheader(self, name, default=None): return self.names.get(name.lower(), default)


def envoy(target, pause, seen):
    """One proxied request. Like Envoy, a full buffer stops reads, and an origin that
    closes meanwhile ends the response there (checked with a peek at the end of data)."""
    listener = socket.create_server(('127.0.0.1', 0))
    def run():
        client, _ = listener.accept(); origin = socket.create_connection(target)
        origin.sendall(client.recv(65536)); got = b''
        while b'\r\n\r\n' not in got: got += origin.recv(65536)
        head, body = got.split(b'\r\n\r\n', 1)
        length = next(int(l.split(b':')[1]) for l in head.split(b'\r\n') if l.lower().startswith(b'content-length'))
        client.sendall(got); time.sleep(pause)
        while len(body) < length:
            data = origin.recv(65536)
            if not data: break
            body += data; client.sendall(data)
        # Everything arrived. Did the origin wait for us, or had it already closed?
        origin.settimeout(.5)
        try: seen['origin_closed_first'] = origin.recv(1) == b''
        except TimeoutError: seen['origin_closed_first'] = False
        except OSError: seen['origin_closed_first'] = True
        origin.close(); client.close(); listener.close()
    threading.Thread(target=run, daemon=True).start()
    return listener.getsockname()[1]


class SlowListenerTests(unittest.TestCase):
    def serve(self, response):
        class Handler(onda.Handler):
            def dispatch(self):
                self.started = time.perf_counter(); self.audio_video_id = None; self.audio_request_id = 'test'
                self.connection.settimeout(1)  # what an ordinary request gets
                with patch.object(self, 'session', return_value=({}, {})):
                    self.relay(None, Mock(), response, 'audio/mp4', 1)
        server = onda.OndaHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close); self.addCleanup(server.shutdown)
        return server.server_port

    def read(self, port):
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=15)
        self.addCleanup(connection.close); connection.request('GET', '/')
        return connection.getresponse()

    def test_paused_reader_gets_the_whole_song_and_the_server_never_closes_first(self):
        seen = {}; port = self.serve(Upstream())
        response = self.read(envoy(('127.0.0.1', port), 2.5, seen))
        self.assertTrue(response.read() == SONG)
        for _ in range(40):
            if 'origin_closed_first' in seen: break
            time.sleep(.05)
        self.assertFalse(seen['origin_closed_first'])

    def test_broken_upstream_still_closes_at_once(self):
        response = self.read(self.serve(Upstream(die_after=100000))); started = time.monotonic()
        with self.assertRaises(http.client.IncompleteRead): response.read()
        self.assertLess(time.monotonic() - started, 5)


class ResumableTests(unittest.TestCase):
    def drain(self, stream):
        parts = []
        while data := stream.read1(65536): parts.append(data)
        return b''.join(parts)

    def wrap(self, first, opener):
        first.ivox_reopen = opener
        connection, stream = resumable(Mock(), first)
        self.assertIsInstance(stream, ResumableResponse); self.assertIs(connection, stream)
        return stream

    def test_dropped_connections_continue_at_the_exact_byte(self):
        calls = []
        def reopen(start, end):
            calls.append(start); return Mock(), Upstream(start, end, die_after=900000)
        with patch('streaming.time.sleep'):
            stream = self.wrap(Upstream(die_after=700000), reopen)
            self.assertTrue(self.drain(stream) == SONG)
        self.assertEqual(calls[:2], [700000, 1600000])
        self.assertEqual(stream.getheader('Content-Length'), str(len(SONG)))

    def test_another_file_is_never_spliced_in(self):
        stream = self.wrap(Upstream(die_after=1000), lambda s, e: (Mock(), Upstream(s, e, total=5)))
        self.assertEqual(len(stream.read1(65536)), 1000)
        with self.assertRaises(OSError): stream.read1(65536)

    def test_dead_url_is_bounded(self):
        opener = Mock(side_effect=ConnectionResetError()); stream = self.wrap(Upstream(die_after=0), opener)
        with patch('streaming.time.sleep'), self.assertRaises(OSError): stream.read1()
        self.assertEqual(opener.call_count, 3)

    def test_other_responses_are_left_alone(self):
        connection, response = Mock(), Upstream()
        self.assertEqual(resumable(connection, response), (connection, response))


if __name__ == '__main__': unittest.main()
