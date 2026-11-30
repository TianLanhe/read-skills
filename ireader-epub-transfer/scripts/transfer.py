#!/usr/bin/env python3
"""Send selected EPUBs to a local iReader Wi-Fi transfer page."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import http.client
import ipaddress
import itertools
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from urllib.parse import urlsplit
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile


DEFAULT_ADDRESS = '192.168.3.5:10123'
UPLOAD_PATH = '/test.php?action=addBook'
EPUB_TYPE = b'application/epub+zip'
CONTAINER_NS = '{urn:oasis:names:tc:opendocument:xmlns:container}'
READ_TIMEOUT = 3
UPLOAD_TIMEOUT = 45
MAX_REPLY = 2 * 1024 * 1024
STATUS = {
    'pending', 'sending', 'accepted', 'uncertain', 'invalid_file', 'rejected', 'skipped',
}
LEGACY_STATUS = {'verified': 'accepted', 'same_name': 'skipped', 'listed_without_response': 'uncertain'}


class TransferError(Exception):
    pass


class InvalidFile(Exception):
    pass


def device_address(value):
    address = urlsplit(value if '://' in value else f'http://{value}')
    if (address.scheme != 'http' or address.username is not None or address.password is not None
            or address.path not in ('', '/') or address.query or address.fragment):
        raise ValueError('use the HTTP address printed on the iReader')
    host = ipaddress.ip_address(address.hostname or '')
    if not (host.is_private or host.is_link_local) or host.is_unspecified or host.is_multicast:
        raise ValueError('use a local IP address from the iReader screen')
    port = 10123 if address.port is None else address.port
    if not port:
        raise ValueError('the port must be greater than zero')
    label = f'[{host}]' if host.version == 6 else str(host)
    return str(host), port, f'http://{label}:{port}/'


class Reader:
    def __init__(self, address):
        self.host, self.port, self.url = device_address(address)

    def get(self, path):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=READ_TIMEOUT)
        try:
            headers = {'Referer': self.url, 'Connection': 'close'}
            connection.request('GET', path, headers=headers)
            with connection.getresponse() as response:
                if response.status != 200:
                    raise TransferError(f'{path.split("?")[0]} returned HTTP {response.status}')
                content = response.read(MAX_REPLY + 1)
                if len(content) > MAX_REPLY:
                    raise TransferError('device response is too large')
                if response.length not in (None, 0):
                    raise TransferError('device response ended before Content-Length')
                return content.decode('utf-8-sig')
        finally:
            connection.close()

    def check_page(self):
        page = self.get('/')
        title = re.search(r'<title[^>]*>\s*WiFi\s*传输\s*</title>', page, re.IGNORECASE)
        if not title or 'js/common_pc.js' not in page or not re.search(r'''id\s*=\s*["']click["']''', page):
            raise TransferError('the address did not return the iReader Wi-Fi transfer page')
        script = self.get('/js/common_pc.js')
        if UPLOAD_PATH.lstrip('/') not in script:
            raise TransferError('the transfer page does not expose the expected iReader upload interface')

    def upload(self, stream, size, name):
        # The device page sends this multipart envelope with an octet-stream
        # header. The first body line carries the boundary.
        marker = f'------WebKitFormBoundary{uuid4().hex[:16]}'
        filename = name.replace('"', '%22')
        start = (
            f'{marker}\r\nContent-Disposition: form-data; name="Filename"\r\n\r\n{name}\r\n'
            f'{marker}\r\nContent-Disposition: form-data; name="Filedata"; filename="{filename}"\r\n'
            'Content-Type: application/epub+zip\r\n\r\n'
        ).encode('utf-8')
        end = (
            f'\r\n{marker}\r\nContent-Disposition: form-data; name="Upload"\r\n\r\n'
            f'Submit Query\r\n{marker}--\r\n'
        ).encode('utf-8')

        def chunks():
            remaining = size
            while remaining:
                chunk = stream.read(min(128 * 1024, remaining))
                if not chunk:
                    raise OSError('file became shorter during transfer')
                remaining -= len(chunk)
                yield chunk

        connection = http.client.HTTPConnection(self.host, self.port, timeout=UPLOAD_TIMEOUT)
        try:
            headers = {
                'Content-Type': 'application/octet-stream',
                'Content-Length': str(len(start) + size + len(end)),
                'Referer': self.url,
                'Origin': self.url.rstrip('/'),
                'Connection': 'close',
            }
            connection.request('POST', UPLOAD_PATH, body=itertools.chain((start,), chunks(), (end,)), headers=headers)
            with connection.getresponse() as response:
                return response.status
        finally:
            connection.close()


@contextmanager
def exclusive_lock(key):
    lock_dir = Path(tempfile.gettempdir()) / f'ireader-epub-transfer-{os.getuid()}'
    lock_dir.mkdir(mode=0o700, exist_ok=True)
    info = lock_dir.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise TransferError('the local lock directory is not private')
    filename = hashlib.sha256(key.encode()).hexdigest()
    fd = os.open(lock_dir / filename, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise TransferError('a transfer is already active for this device or batch') from error
        yield
    finally:
        os.close(fd)


def save_state(path, batch, new=False):
    content = json.dumps(batch, ensure_ascii=False, indent=2) + '\n'
    if new:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            output.write(content)
        return
    output = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False)
    temp = Path(output.name)
    try:
        with output:
            output.write(content)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def file_info(info):
    return [info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino]


def inspect_epub(stream):
    try:
        with ZipFile(stream) as epub:
            if epub.getinfo('mimetype').file_size != len(EPUB_TYPE) or epub.read('mimetype') != EPUB_TYPE:
                raise ValueError('invalid EPUB mimetype')
            with epub.open('META-INF/container.xml') as container:
                metadata = container.read(128 * 1024 + 1)
            if len(metadata) > 128 * 1024:
                raise ValueError('EPUB container descriptor is too large')
            root = ElementTree.fromstring(metadata)
            packages = root.findall(f'{CONTAINER_NS}rootfiles/{CONTAINER_NS}rootfile')
            names = set(epub.namelist())
            if root.tag != f'{CONTAINER_NS}container' or not any(
                package.get('media-type') == 'application/oebps-package+xml'
                and package.get('full-path') in names and not package.get('full-path').endswith('/')
                for package in packages
            ):
                raise ValueError('EPUB container has no package document')
    except (BadZipFile, KeyError, NotImplementedError, RuntimeError, ElementTree.ParseError) as error:
        raise ValueError('invalid EPUB container') from error
    stream.seek(0)


def check_filename(path):
    if path.suffix.lower() != '.epub' or '\\' in path.name or any(ord(char) < 32 for char in path.name):
        raise ValueError('select a regular .epub file with a compatible filename')


def new_file(path):
    path = Path(os.path.abspath(path.expanduser()))
    item = {'path': str(path), 'name': path.name, 'status': 'pending'}
    try:
        check_filename(path)
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('the path is not a regular file')
        item['file_info'] = file_info(info)
    except (OSError, ValueError) as error:
        item.update(status='invalid_file', detail=str(error))
    return item


@contextmanager
def open_epub(item):
    path = Path(item['path'])
    stream = None
    try:
        check_filename(path)
        if not path.is_file():
            raise ValueError('the path is not a regular file')
        stream = path.open('rb')
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or file_info(info) != item['file_info']:
            raise ValueError('the local file changed after selection')
        inspect_epub(stream)
    except (OSError, ValueError) as error:
        if stream is not None:
            stream.close()
        raise InvalidFile(str(error)) from error
    with stream:
        yield stream, info.st_size


def load_batch(path):
    batch = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(batch, dict) or batch.get('version') != 1 or not isinstance(batch.get('files'), list):
        raise ValueError('unrecognized transfer state')
    if not isinstance(batch.get('address'), str) or not batch['files']:
        raise ValueError('missing transfer state data')
    for item in batch['files']:
        if (not isinstance(item, dict) or not isinstance(item.get('status'), str)
                or not isinstance(item.get('path'), str) or not Path(item['path']).is_absolute()
                or item.get('name') != Path(item['path']).name):
            raise ValueError('invalid file in transfer state')
        item['status'] = LEGACY_STATUS.get(item['status'], item['status'])
        if item['status'] not in STATUS:
            raise ValueError('invalid file status in transfer state')
        if item['status'] != 'invalid_file':
            info = item.get('file_info')
            if not isinstance(info, list) or len(info) != 4 or any(type(value) is not int for value in info):
                raise ValueError('invalid file identity in transfer state')
        if item['status'] == 'sending':
            item.update(status='uncertain', detail='the previous process stopped during this file')
    return batch


def send_one(reader, batch, path, item, stream, size):
    item['status'] = 'sending'
    save_state(path, batch)
    try:
        response = reader.upload(stream, size, item['name'])
    except (OSError, http.client.HTTPException) as error:
        item.update(status='uncertain', detail=str(error))
    else:
        item['http_status'] = response
        if response == 200:
            item['status'] = 'accepted'
        else:
            status = 'rejected' if 400 <= response < 500 else 'uncertain'
            item.update(status=status, detail=f'device returned HTTP {response}')
    save_state(path, batch)
    if item['status'] == 'uncertain':
        raise TransferError(f'could not confirm receipt of {item["name"]}')


def transfer(reader, batch, path):
    pending = [item for item in batch['files'] if item['status'] == 'pending']
    if not pending:
        return
    reader.check_page()
    for item in pending:
        try:
            with open_epub(item) as (stream, size):
                send_one(reader, batch, path, item, stream, size)
        except InvalidFile as error:
            item.update(status='invalid_file', detail=str(error))
            save_state(path, batch)


def run_batch(args):
    path = (args.resume or args.state).expanduser().resolve()
    with exclusive_lock(f'batch:{path}'):
        batch = load_batch(path) if args.resume else {
            'version': 1, 'files': [new_file(file) for file in args.files],
        }
        reader = Reader(args.address or batch.get('address') or DEFAULT_ADDRESS)
        batch.update(address=reader.url, status='running', detail='')
        with exclusive_lock(f'device:{reader.url}'):
            save_state(path, batch, new=not args.resume)
            try:
                transfer(reader, batch, path)
            except (TransferError, OSError, http.client.HTTPException, UnicodeError, KeyboardInterrupt) as error:
                for item in batch['files']:
                    if item['status'] == 'sending':
                        item['status'] = 'uncertain'
                batch.update(status='paused', detail=str(error) or 'transfer interrupted')
            else:
                needs_attention = any(item['status'] in ('uncertain', 'invalid_file', 'rejected') for item in batch['files'])
                batch['status'] = 'completed_with_issues' if needs_attention else 'completed'
            save_state(path, batch)
        print(json.dumps({**batch, 'state_path': str(path)}, ensure_ascii=False))
        return {'completed': 0, 'completed_with_issues': 1, 'paused': 3}[batch['status']]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', nargs='*', type=Path)
    parser.add_argument('--address', help=f'local IP or HTTP address (default {DEFAULT_ADDRESS})')
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument('--check', action='store_true', help='verify the transfer page without sending a file')
    actions.add_argument('--state', type=Path, help='new batch state path')
    actions.add_argument('--resume', type=Path, help='state path for an explicitly resumed batch')
    args = parser.parse_args()
    if args.state and not args.files:
        parser.error('--state requires at least one explicit EPUB path')
    if args.files and not args.state:
        parser.error('file paths require --state')
    try:
        if args.check:
            reader = Reader(args.address or DEFAULT_ADDRESS)
            reader.check_page()
            print(json.dumps({'status': 'ready', 'address': reader.url}))
            return 0
        return run_batch(args)
    except (TransferError, OSError, http.client.HTTPException, ValueError) as error:
        print(json.dumps({'status': 'error', 'detail': str(error)}, ensure_ascii=False))
        return 3 if args.check else 2


if __name__ == '__main__':
    raise SystemExit(main())
