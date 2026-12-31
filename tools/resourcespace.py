"""Send an exported folder of clips to ResourceSpace, with their metadata.

An export folder holds the clips and metadata.csv (one row per clip: title, date,
place, people, categories, description, favourite). This module uploads each clip
as a new resource through the ResourceSpace API, fills its fields from that row,
and adds it to a collection named after the folder.

Nothing is deleted, here or on the server. Each upload is remembered in
CACHE/resourcespace-uploads.json, so running the same folder again skips clips
already sent and only updates fields whose values changed in TapeCut.

Settings live in CACHE/resourcespace.json, never in the repository:

    {
      "url": "https://photos.example.com/api/",
      "user": "tapecut",
      "key": "<the user's API key from ResourceSpace>",
      "resource_type": 3,
      "fields": {"Title": 8, "Date": 12, "Place": 76, "People": 75,
                 "Categories": 73, "Description": 18, "Favorite": 90,
                 "Tape": 91, "Event": 92}
    }

`fields` maps TapeCut's names to ResourceSpace field numbers; leave out any
field the server does not have. Tape and Event are filled from the export.
Clips whose title is in `skip_titles` (default: "Delete Me", how the owner
marks junk) are never uploaded.

API rules (ResourceSpace knowledge base, API page): every call is
/api/?user=..&function=..&params, signed with sign = sha256(key + query string).
Uploads POST query, sign and user plus the file as multipart field "file"; the
file is not part of the signature. Two details the documentation does not give
are settings to check on the real server: the date format (ISO, YYYY-MM-DD, is
sent) and how a tag field takes several values (a comma-separated list is sent).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))  # the program's modules
import csv
import hashlib
import json
import mimetypes
import sys
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from engine import CACHE
from kodi_nfo import iso_date
from metadata import FIELDS

SETTINGS = 'resourcespace.json'
RECORD = 'resourcespace-uploads.json'
ACTIVE = 0  # archive state "Active"
SKIP_TITLES = ('Delete Me',)


class ResourceSpaceError(Exception):
    """The server refused a call or answered something unexpected."""


class Client:
    """A minimal ResourceSpace API client: signed GET calls and multipart uploads."""

    def __init__(self, url, user, key, timeout=600):
        self.url = url if url.endswith('/') else url + '/'
        self.user, self.key, self.timeout = user, key, timeout

    def signed(self, function, params):
        """(query string, signature) for a call. Parameter order is kept."""
        query = urllib.parse.urlencode([('user', self.user), ('function', function), *params])
        return query, hashlib.sha256((self.key + query).encode()).hexdigest()

    def call(self, function, *params):
        """Call `function` with (name, value) params and return the decoded answer."""
        query, sign = self.signed(function, params)
        return self._read(urllib.request.Request(f'{self.url}?{query}&sign={sign}'), function)

    def upload(self, ref, file):
        """Upload a clip's video file into resource `ref` (upload_multipart)."""
        query, sign = self.signed('upload_multipart', [('ref', ref), ('no_exif', 1), ('revert', 0)])
        boundary = uuid.uuid4().hex
        fields = {'query': f'{query}&sign={sign}', 'sign': sign, 'user': self.user}
        head = b''.join(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
                        for name, value in fields.items())
        kind = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
        head += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{file.name}"\r\n'
                 f'Content-Type: {kind}\r\n\r\n').encode()
        tail = f'\r\n--{boundary}--\r\n'.encode()
        body = _Body(head, file, tail)
        request = urllib.request.Request(self.url, data=body, method='POST', headers={
            'Content-Type': f'multipart/form-data; boundary={boundary}', 'Content-Length': str(len(body))})
        self._read(request, 'upload_multipart')

    def _read(self, request, function):
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as answer:
                text = answer.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as exc:
            raise ResourceSpaceError(f'{function}: HTTP {exc.code} {exc.read()[:300]!r}') from exc
        except OSError as exc:
            raise ResourceSpaceError(f'{function}: {exc}') from exc
        if not text.strip():
            return None  # upload_multipart answers 204 with no body
        try:
            return json.loads(text)
        except ValueError:
            raise ResourceSpaceError(f'{function}: unexpected answer {text[:300]!r}') from None


class _Body:
    """A multipart body that streams the video file instead of reading it into memory."""

    def __init__(self, head, file, tail):
        self.parts, self.file = (head, tail), file
        self.size = len(head) + file.stat().st_size + len(tail)

    def __len__(self):
        return self.size

    def __iter__(self):
        yield self.parts[0]
        with self.file.open('rb') as stream:
            while chunk := stream.read(1 << 20):
                yield chunk
        yield self.parts[1]


def load_settings(folder=None):
    file = Path(folder or CACHE) / SETTINGS
    try:
        settings = json.loads(file.read_text(encoding='utf8'))
    except OSError:
        raise ResourceSpaceError(f'No ResourceSpace settings yet. Create {file} (see resourcespace.py).') from None
    missing = [k for k in ('url', 'user', 'key', 'resource_type', 'fields') if not settings.get(k)]
    if missing:
        raise ResourceSpaceError(f'{file} is missing: {", ".join(missing)}')
    return settings


def field_values(row, tape, fields):
    """ResourceSpace field number -> text for one metadata.csv row."""
    values = {name: row.get(name, '').strip() for name in FIELDS}
    if values['Date']:
        try:
            values['Date'] = iso_date(values['Date'])
        except ValueError:
            pass  # keep what the user typed; the server decides
    values['Favorite'] = 'Yes' if values['Favorite'].casefold() == 'yes' else ''
    values['Tape'] = tape
    values['Event'] = row.get('Event title', '').strip()
    return {str(fields[name]): value for name, value in values.items() if name in fields and value}


def tape_name(folder):
    """'VHS 2 - 20261225-101734' -> 'VHS 2'."""
    return folder.name.rsplit(' - ', 1)[0]


def plan(folder):
    """The clips of an export folder, as (video file, metadata.csv row), in file order."""
    folder = Path(folder)
    table = folder / 'metadata.csv'
    if not table.exists():
        raise ResourceSpaceError(f'{folder} has no metadata.csv. Export the tape again with TapeCut.')
    with table.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    clips = []
    for row in rows:
        name = row.get('File', '')
        if Path(name).name != name or not name:
            raise ResourceSpaceError(f'Unexpected file name in metadata.csv: {name!r}')
        file = folder / name
        if file.exists():
            clips.append((file, row))
    return clips


def send(folder, client=None, settings=None, record_folder=None, progress=print, dry_run=False):
    """Upload every clip in an export folder that is not on the server yet.

    Clips sent before have only their changed fields updated. Returns a summary.
    """
    folder = Path(folder)
    settings = settings or load_settings(record_folder)
    client = client or Client(settings['url'], settings['user'], settings['key'])
    fields = settings['fields']
    record_file = Path(record_folder or CACHE) / RECORD
    record = json.loads(record_file.read_text(encoding='utf8')) if record_file.exists() else {}

    def remember():
        tmp = record_file.with_suffix('.tmp')
        tmp.write_text(json.dumps(record, indent=2), encoding='utf8')
        tmp.replace(record_file)

    tape = tape_name(folder)
    skip = {' '.join(t.split()).casefold() for t in settings.get('skip_titles', SKIP_TITLES)}
    clips = []
    skipped = 0
    for file, row in plan(folder):
        if ' '.join(row.get('Title', '').split()).casefold() in skip:
            skipped += 1
        else:
            clips.append((file, row))
    collection = record.get('collections', {}).get(str(folder))
    sent = updated = same = 0
    for number, (file, row) in enumerate(clips, 1):
        values = field_values(row, tape, fields)
        stat = file.stat()
        key = str(file.resolve()).casefold()
        earlier = record.get('clips', {}).get(key)
        label = f'{number}/{len(clips)}  {file.name}'
        if dry_run:
            progress(f'{label}: would {"update" if earlier else "upload"} {values}')
            continue
        if earlier and earlier['size'] == stat.st_size:
            changed = {f: v for f, v in values.items() if earlier['values'].get(f) != v}
            changed.update({f: '' for f in earlier['values'] if f not in values})
            for field, value in changed.items():
                client.call('update_field', ('resource', earlier['ref']), ('field', field), ('value', value))
            if changed:
                earlier['values'] = values
                remember()
                updated += 1
                progress(f'{label}: updated {len(changed)} fields of resource {earlier["ref"]}')
            else:
                same += 1
            continue
        if collection is None:
            collection = client.call('create_collection', ('name', tape))
            if not isinstance(collection, int):
                raise ResourceSpaceError(f'create_collection: unexpected answer {collection!r}')
            record.setdefault('collections', {})[str(folder)] = collection
            remember()
        progress(f'{label}: uploading {stat.st_size / 1e6:.0f} MB')
        if earlier:
            # An earlier run made the resource but the upload did not finish (or the
            # clip was exported again): send the file into the same resource.
            ref = earlier['ref']
            for field, value in values.items():
                client.call('update_field', ('resource', ref), ('field', field), ('value', value))
            earlier['values'] = values
        else:
            ref = client.call('create_resource', ('resource_type', settings['resource_type']), ('archive', ACTIVE),
                              ('url', ''), ('no_exif', 1), ('revert', ''), ('autorotate', 0),
                              ('metadata', json.dumps(values)))
            if not isinstance(ref, int):
                raise ResourceSpaceError(f'create_resource: unexpected answer {ref!r}')
            # Remember the resource before the slow upload, so a failure never makes a second one.
            record.setdefault('clips', {})[key] = dict(ref=ref, size=None, values=values, file=str(file))
        remember()
        client.upload(ref, file)
        client.call('add_resource_to_collection', ('resource', ref), ('collection', collection))
        record['clips'][key]['size'] = stat.st_size
        remember()
        sent += 1
    return (f'{tape}: {sent} uploaded, {updated} updated, {same} unchanged'
            + (f', {skipped} skipped by title.' if skipped else '.'))


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print('Usage: py -3.12 tools/resourcespace.py EXPORT_FOLDER [--dry-run]')
        sys.exit(2)
    try:
        print(send(sys.argv[1], dry_run='--dry-run' in sys.argv,
                   settings={'url': 'x', 'user': 'x', 'key': 'x', 'resource_type': 3,
                             'fields': {f: f for f in (*FIELDS, 'Tape', 'Event')}} if '--dry-run' in sys.argv else None))
    except ResourceSpaceError as exc:
        print(exc)
        sys.exit(1)
