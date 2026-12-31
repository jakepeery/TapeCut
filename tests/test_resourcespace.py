import cgi
import csv
import hashlib
import json
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import resourcespace as rs

KEY = 'secret-key'


class FakeResourceSpace:
    """Just enough of the ResourceSpace API, checking signatures like the real server."""

    def __init__(self):
        self.resources, self.collections, self.calls = {}, {}, []
        self.fail_upload = False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                query = urllib.parse.urlsplit(self.path).query
                fake.answer(self, query, None)

            def do_POST(self):
                form = cgi.FieldStorage(fp=self.rfile, headers=self.headers,
                                        environ={'REQUEST_METHOD': 'POST'})
                fake.answer(self, form.getvalue('query'), form['file'].file.read())

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/api/'

    def answer(self, handler, query, upload):
        unsigned, _, sign = query.rpartition('&sign=')
        if hashlib.sha256((KEY + unsigned).encode()).hexdigest() != sign:
            handler.send_response(401)
            handler.end_headers()
            return
        params = dict(urllib.parse.parse_qsl(unsigned, keep_blank_values=True))
        function = params['function']
        self.calls.append(function)
        result = None
        if function == 'create_collection':
            result = 100 + len(self.collections)
            self.collections[result] = dict(name=params['name'], resources=[])
        elif function == 'create_resource':
            result = 1 + len(self.resources)
            self.resources[result] = dict(type=int(params['resource_type']), archive=int(params['archive']),
                                          fields=json.loads(params['metadata']), file=None)
        elif function == 'update_field':
            self.resources[int(params['resource'])]['fields'][params['field']] = params['value']
            result = True
        elif function == 'add_resource_to_collection':
            self.collections[int(params['collection'])]['resources'].append(int(params['resource']))
            result = True
        elif function == 'upload_multipart':
            if self.fail_upload:
                handler.send_response(500)
                handler.end_headers()
                return
            self.resources[int(params['ref'])]['file'] = upload
            handler.send_response(204)
            handler.end_headers()
            return
        body = json.dumps(result).encode()
        handler.send_response(200)
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class SendTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name) / 'cache'
        self.cache.mkdir()
        self.folder = Path(temp.name) / 'VHS 2 - 20261225-101734'
        self.folder.mkdir()
        (self.folder / 'VHS 2_Party.mkv').write_bytes(b'party video')
        (self.folder / 'VHS 2_Tee Ball.mkv').write_bytes(b'tee ball video')
        self.write_table('Larson Christmas Party')
        self.server = FakeResourceSpace()
        self.addCleanup(self.server.close)
        self.settings = dict(url=self.server.url, user='tapecut', key=KEY, resource_type=3,
                             fields={'Title': 8, 'Date': 12, 'People': 75, 'Favorite': 90, 'Tape': 91, 'Event': 92})

    def write_table(self, title):
        with (self.folder / 'metadata.csv').open('w', encoding='utf-8-sig', newline='') as stream:
            out = csv.writer(stream)
            out.writerow(['File', 'Start seconds', 'End seconds', 'Event title', 'Title', 'Date', 'Place',
                          'People', 'Categories', 'Description', 'Favorite'])
            out.writerow(['VHS 2_Party.mkv', 4.5, 36.9, 'Party', title, '12/24/92', '',
                          'Casey Allen, Geri Holbrook', '', '', 'Yes'])
            out.writerow(['VHS 2_Tee Ball.mkv', 40, 90, 'Tee Ball', 'Tee Ball', '', '', '', '', '', 'No'])
            out.writerow(['VHS 2_Missing.mkv', 90, 99, 'Gone', 'Gone', '', '', '', '', '', ''])

    def send(self, **kw):
        return rs.send(self.folder, settings=self.settings, record_folder=self.cache, progress=lambda _: None, **kw)

    def test_uploads_clips_with_metadata_into_one_collection(self):
        self.assertEqual(self.send(), 'VHS 2: 2 uploaded, 0 updated, 0 unchanged.')
        party = self.server.resources[1]
        self.assertEqual(party['fields'], {'8': 'Larson Christmas Party', '12': '1992-12-24',
                                           '75': 'Casey Allen, Geri Holbrook', '90': 'Yes',
                                           '91': 'VHS 2', '92': 'Party'})
        self.assertEqual((party['type'], party['archive'], party['file']), (3, 0, b'party video'))
        self.assertNotIn('90', self.server.resources[2]['fields'])  # Favorite "No" stays empty
        self.assertEqual(self.server.collections, {100: dict(name='VHS 2', resources=[1, 2])})

    def test_second_run_only_updates_changed_fields(self):
        self.send()
        self.write_table('Christmas Party at the Larsons')
        self.server.calls.clear()
        self.assertEqual(self.send(), 'VHS 2: 0 uploaded, 1 updated, 1 unchanged.')
        self.assertEqual(self.server.calls, ['update_field'])
        self.assertEqual(self.server.resources[1]['fields']['8'], 'Christmas Party at the Larsons')
        self.assertEqual(len(self.server.resources), 2)

    def test_failed_upload_resumes_into_the_same_resource(self):
        self.server.fail_upload = True
        with self.assertRaises(rs.ResourceSpaceError):
            self.send()
        self.server.fail_upload = False
        self.send()
        self.assertEqual(len(self.server.resources), 2)
        self.assertEqual(self.server.resources[1]['file'], b'party video')

    def test_clips_marked_delete_me_are_skipped(self):
        self.write_table('delete  me')
        self.assertEqual(self.send(), 'VHS 2: 1 uploaded, 0 updated, 0 unchanged, 1 skipped by title.')
        self.assertEqual([r['fields']['8'] for r in self.server.resources.values()], ['Tee Ball'])

    def test_wrong_key_is_refused(self):
        self.settings['key'] = 'wrong'
        with self.assertRaisesRegex(rs.ResourceSpaceError, '401'):
            self.send()

    def test_dry_run_sends_nothing(self):
        lines = []
        rs.send(self.folder, settings=self.settings, record_folder=self.cache, progress=lines.append, dry_run=True)
        self.assertEqual(len(lines), 2)
        self.assertFalse(self.server.calls)


if __name__ == '__main__':
    unittest.main()
