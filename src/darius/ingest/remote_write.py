"""Prometheus remote_write receiver: snappy-compressed protobuf WriteRequest.

The WriteRequest protobuf is decoded by hand (fields: 1 timeseries -> 1 labels
{1 name, 2 value}, 2 samples {1 value: double, 2 timestamp: int64 ms}), and snappy
uses `cramjam` when installed, otherwise a small pure-Python decoder.
"""

from __future__ import annotations

import struct
from collections import defaultdict

from .mapping import Mapper


# ---------------------------------------------------------------------------- snappy

def snappy_decompress(data: bytes) -> bytes:
    try:
        import cramjam
        return bytes(cramjam.snappy.decompress_raw(data))
    except ImportError:
        return _snappy_py(data)


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = result = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7


def _snappy_py(data: bytes) -> bytes:
    n, i = _varint(data, 0)
    out = bytearray()
    while i < len(data):
        tag = data[i]; i += 1
        kind = tag & 3
        if kind == 0:                                     # literal
            ln = tag >> 2
            if ln >= 60:
                nb = ln - 59
                ln = int.from_bytes(data[i:i + nb], "little"); i += nb
            ln += 1
            out += data[i:i + ln]; i += ln
            continue
        if kind == 1:
            ln = ((tag >> 2) & 7) + 4
            off = ((tag >> 5) << 8) | data[i]; i += 1
        elif kind == 2:
            ln = (tag >> 2) + 1
            off = int.from_bytes(data[i:i + 2], "little"); i += 2
        else:
            ln = (tag >> 2) + 1
            off = int.from_bytes(data[i:i + 4], "little"); i += 4
        start = len(out) - off
        for k in range(ln):                               # may overlap: copy byte by byte
            out.append(out[start + k])
    if len(out) != n:
        raise ValueError("snappy: length mismatch")
    return bytes(out)


def snappy_compress_literal(data: bytes) -> bytes:
    """Valid (uncompressed) snappy block, used by tests and the demo client."""
    out = bytearray()
    n = len(data)
    while True:
        b = n & 0x7F; n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            break
    i = 0
    while i < len(data):
        chunk = data[i:i + 65536]
        ln = len(chunk) - 1
        if ln < 60:
            out.append(ln << 2)
        else:
            out.append(61 << 2); out += ln.to_bytes(2, "little")
        out += chunk
        i += len(chunk)
    return bytes(out)


# ---------------------------------------------------------------------------- protobuf

def _fields(buf: bytes):
    i = 0
    while i < len(buf):
        key, i = _varint(buf, i)
        field, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(buf, i)
        elif wt == 1:
            v = buf[i:i + 8]; i += 8
        elif wt == 2:
            ln, i = _varint(buf, i)
            v = buf[i:i + ln]; i += ln
        elif wt == 5:
            v = buf[i:i + 4]; i += 4
        else:
            raise ValueError(f"unsupported wire type {wt}")
        yield field, wt, v


def decode_write_request(raw: bytes) -> list[tuple[dict, list[tuple[float, int]]]]:
    """-> [(labels, [(value, timestamp_ms)])]"""
    series = []
    for f, wt, ts_buf in _fields(raw):
        if f != 1 or wt != 2:
            continue
        labels, samples = {}, []
        for g, gwt, v in _fields(ts_buf):
            if g == 1 and gwt == 2:
                name = value = ""
                for h, _, x in _fields(v):
                    if h == 1:
                        name = x.decode()
                    elif h == 2:
                        value = x.decode()
                labels[name] = value
            elif g == 2 and gwt == 2:
                val, tms = 0.0, 0
                for h, hwt, x in _fields(v):
                    if h == 1 and hwt == 1:
                        val = struct.unpack("<d", x)[0]
                    elif h == 2 and hwt == 0:
                        tms = x if x < (1 << 63) else x - (1 << 64)
                samples.append((val, tms))
        series.append((labels, samples))
    return series


def encode_write_request(series: list[tuple[dict, list[tuple[float, int]]]]) -> bytes:
    """Minimal encoder (tests, demo client)."""
    def varint(n):
        out = bytearray()
        while True:
            b = n & 0x7F; n >>= 7
            out.append(b | (0x80 if n else 0))
            if not n:
                return bytes(out)

    def ld(field, payload):
        return varint((field << 3) | 2) + varint(len(payload)) + payload

    body = b""
    for labels, samples in series:
        ts = b""
        for k, v in labels.items():
            ts += ld(1, ld(1, k.encode()) + ld(2, str(v).encode()))
        for val, tms in samples:
            ts += ld(2, varint((1 << 3) | 1) + struct.pack("<d", val) + varint((2 << 3) | 0) + varint(tms))
        body += ld(1, ts)
    return body


# ---------------------------------------------------------------------------- mapping

def feed(series, mapper: Mapper) -> int:
    """Route decoded series into the mapper. Returns samples used."""
    used = 0
    buckets: dict[tuple, list[tuple[dict, float]]] = defaultdict(list)
    for labels, samples in series:
        name = labels.get("__name__", "")
        rules = mapper.by_metric.get(name)
        if not rules:
            continue
        kinds = {r.type for r in rules}
        for val, tms in samples:
            ts = tms / 1000.0
            if "histogram" in kinds and "le" in labels:
                key = (name, tuple(sorted((k, v) for k, v in labels.items() if k != "le")), tms)
                buckets[key].append((labels, val))
            if kinds & {"counter", "ratio"}:
                mapper.counter(name, labels, ts, val)
            if "gauge" in kinds:
                mapper.gauge(name, labels, ts, val)
            used += 1
    for (name, _, tms), pts in buckets.items():
        mapper.prom_histogram(name, pts, tms / 1000.0)
    return used
