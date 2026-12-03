"""Read only ZIP directory metadata and exact approved member byte ranges."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import struct
from urllib.parse import urljoin, urlsplit
import zlib

import requests

from acquire import MAX_SCAN_BYTES

DIRECTORY_LIMIT = 8_000_000
PAYLOAD_LIMIT = 64_000_000
LOCAL = struct.Struct("<4s5H3I2H")
CENTRAL = struct.Struct("<4s6H3I5H2I")
END = struct.Struct("<4s4H2IH")


class RangeUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Member:
    name: str
    offset: int
    compressed: int
    size: int
    crc32: int
    method: int
    end: int = 0


class RemoteZip:
    """Fail closed if the archive lacks strong HTTP range identity."""

    def __init__(self, source, url):
        self.source = source
        with self.request("HEAD", url, {}) as response:
            if response.status_code != 200:
                raise RangeUnavailable()
            self.address = response.url
            self.length = int(response.headers.get("Content-Length") or 0)
            self.etag = response.headers.get("ETag", "")
            if self.length < END.size or not re.fullmatch(r'"[^"]+"', self.etag):
                raise RangeUnavailable()

    def request(self, method, address, headers):
        for _ in range(4):
            host = urlsplit(address).hostname or ""
            if (urlsplit(address).scheme != "https"
                    or not (host == "archive.org" or host.endswith(".archive.org"))
                    or not self.source.reserve_request()):
                raise RangeUnavailable()
            response = self.source.session().request(
                method, address, headers=headers, stream=True, allow_redirects=False, timeout=(10, 40))
            if response.status_code in (403, 429):
                self.source.refusal = f"source_http_{response.status_code}"
                self.source.stopped.set()
                response.close()
                raise RangeUnavailable()
            if response.is_redirect:
                address = urljoin(address, response.headers["Location"])
                response.close()
                continue
            return response
        raise RangeUnavailable()

    def read(self, start, stop):
        if not 0 <= start < stop <= self.length or stop - start > PAYLOAD_LIMIT:
            raise RangeUnavailable()
        expected = f"bytes {start}-{stop - 1}/{self.length}"
        headers = {"Range": f"bytes={start}-{stop - 1}", "If-Match": self.etag,
                   "Accept-Encoding": "identity"}
        with self.request("GET", self.address, headers) as response:
            if (response.status_code != 206 or response.headers.get("Content-Range") != expected
                    or response.headers.get("ETag") != self.etag
                    or response.headers.get("Content-Encoding", "identity") != "identity"):
                raise RangeUnavailable()
            data = response.content
        if len(data) != stop - start:
            raise RangeUnavailable()
        return data

    def directory(self):
        end = self.length - END.size
        marker, disk, start_disk, disk_count, count, size, start, comment = END.unpack(self.read(end, self.length))
        if marker != b"PK\x05\x06" or disk or start_disk or disk_count != count or comment:
            raise RangeUnavailable()
        if count == 0xFFFF or size == 0xFFFFFFFF or start == 0xFFFFFFFF:
            signature, start_disk, zip64_at, disks = struct.unpack("<4sIQI", self.read(end - 20, end))
            if signature != b"PK\x06\x07" or start_disk or disks != 1:
                raise RangeUnavailable()
            parsed = struct.unpack("<4sQ2H2I4Q", self.read(zip64_at, zip64_at + 56))
            if parsed[0] != b"PK\x06\x06" or parsed[4] or parsed[5] or parsed[6] != parsed[7]:
                raise RangeUnavailable()
            count, size, start = parsed[7:10]
            end = zip64_at
        if not 0 < size <= DIRECTORY_LIMIT or start + size != end:
            raise RangeUnavailable()
        return parse_directory(self.read(start, end), start, count)


def zip64_values(extra, size, compressed, offset):
    at = 0
    while at + 4 <= len(extra):
        kind, length = struct.unpack_from("<HH", extra, at)
        at += 4
        if kind == 1:
            end = at + length
            values = []
            for value in (size, compressed, offset):
                if value == 0xFFFFFFFF:
                    if at + 8 > end:
                        raise RangeUnavailable()
                    value = struct.unpack_from("<Q", extra, at)[0]
                    at += 8
                values.append(value)
            return values
        at += length
    raise RangeUnavailable()


def parse_directory(data, start, count):
    members = []
    at = 0
    for _ in range(count):
        if at + CENTRAL.size > len(data):
            raise RangeUnavailable()
        fields = CENTRAL.unpack_from(data, at)
        signature, flags, method, crc, compressed, size = (
            fields[0], fields[3], fields[4], fields[7], fields[8], fields[9])
        name_len, extra_len, comment_len, disk, offset = fields[10:14] + (fields[-1],)
        pos = at + CENTRAL.size
        at = pos + name_len + extra_len + comment_len
        if signature != b"PK\x01\x02" or disk or at > len(data):
            raise RangeUnavailable()
        name = data[pos:pos + name_len].decode("utf-8" if flags & 0x800 else "cp437")
        if 0xFFFFFFFF in (size, compressed, offset):
            size, compressed, offset = zip64_values(
                data[pos + name_len:pos + name_len + extra_len], size, compressed, offset)
        members.append(Member(name, offset, compressed, size, crc, method if not flags & 1 else -1))
    if at != len(data) or len({m.name for m in members}) != count:
        raise RangeUnavailable()
    members.sort(key=lambda m: m.offset)
    result = []
    for current, end in zip(members, [*(m.offset for m in members[1:]), start], strict=True):
        if not 0 <= current.offset < end <= start or end - current.offset < LOCAL.size + current.compressed:
            raise RangeUnavailable()
        result.append(Member(current.name, current.offset, current.compressed, current.size,
                             current.crc32, current.method, end))
    return result


def approved_runs(directory, leaves):
    run = []
    for member in directory:
        if member.name not in leaves:
            if run:
                yield run
                run = []
            continue
        if run and member.end - run[0].offset > PAYLOAD_LIMIT:
            yield run
            run = []
        run.append(member)
    if run:
        yield run


def unpack_member(member, raw):
    marker, _, flags, method, _, _, _, _, _, name_len, extra_len = LOCAL.unpack_from(raw)
    if marker != b"PK\x03\x04" or flags & 1 or method != member.method:
        raise RangeUnavailable()
    name = raw[LOCAL.size:LOCAL.size + name_len].decode("utf-8" if flags & 0x800 else "cp437")
    start = LOCAL.size + name_len + extra_len
    end = start + member.compressed
    if name != member.name or member.size > MAX_SCAN_BYTES or end > len(raw):
        raise RangeUnavailable()
    payload = raw[start:end]
    if method == 8:
        decoder = zlib.decompressobj(-15)
        payload = decoder.decompress(payload, MAX_SCAN_BYTES + 1)
        if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise RangeUnavailable()
    elif method != 0:
        raise RangeUnavailable()
    if len(payload) != member.size or zlib.crc32(payload) != member.crc32:
        raise RangeUnavailable()
    return payload


def acquire_group(source, pages, output):
    """Use ranges only for consecutive approved entries. An unsupported server falls back to leaf GETs."""
    by_name = {}
    downloaded = set()
    for page in pages:
        archive, name = source.member(page["scan_url"])
        if archive is None or name in by_name:
            return [source.fetch(page, output) for page in pages]
        if not (output / f'{page["id"]}.jp2').exists():
            by_name[name] = page
    if len(by_name) >= 8:
        try:
            remote = RemoteZip(source, f"https://archive.org{archive}")
            directory = remote.directory()
            for run in approved_runs(directory, by_name):
                if len(run) < 2:
                    continue
                start = run[0].offset
                try:
                    buffer = remote.read(start, run[-1].end)
                except RangeUnavailable:
                    if source.stopped.is_set():
                        raise
                    continue
                for member in run:
                    item = by_name[member.name]
                    data = unpack_member(member, buffer[member.offset - start:member.end - start])
                    if hashlib.sha256(data).hexdigest() != item["scan_sha256"]:
                        raise RangeUnavailable()
                    destination = output / f'{item["id"]}.jp2'
                    if not destination.exists():
                        temporary = destination.with_suffix(".partial")
                        temporary.write_bytes(data)
                        temporary.replace(destination)
                        downloaded.add(item["id"])
        except (RangeUnavailable, requests.RequestException, UnicodeError, struct.error, zlib.error):
            pass
    if source.stopped.is_set():
        return [source.refusal or "source_stopped"] + ["source_stopped"] * (len(pages) - 1)
    return ["range_downloaded" if page["id"] in downloaded else source.fetch(page, output)
            for page in pages]
