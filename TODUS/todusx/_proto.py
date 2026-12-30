# todusx/_proto.py
"""Helpers protobuf (wire-level) para auth REST."""
import struct


def varint(v: int) -> bytes:
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def enc_str(field: int, value: str) -> bytes:
    if not value:
        return b""
    raw = value.encode("utf-8")
    return varint((field << 3) | 2) + varint(len(raw)) + raw


def _read_varint(data, pos):
    result, shift = 0, 0
    while True:
        b = data[pos]; pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7


def dec_proto(data: bytes) -> dict:
    fields, pos = {}, 0
    while pos < len(data):
        tag, pos = _read_varint(data, pos)
        field, wire = tag >> 3, tag & 0x7
        if wire == 0:
            val, pos = _read_varint(data, pos)
            fields[field] = val
        elif wire == 2:
            length, pos = _read_varint(data, pos)
            fields[field] = data[pos:pos + length]
            pos += length
        elif wire == 5:
            fields[field] = struct.unpack("<I", data[pos:pos + 4])[0]
            pos += 4
        elif wire == 1:
            fields[field] = struct.unpack("<Q", data[pos:pos + 8])[0]
            pos += 8
        else:
            raise ValueError(f"wire type no soportado: {wire}")
    return fields


def dec_str(fields: dict, n: int) -> str:
    v = fields.get(n, b"")
    return v.decode("utf-8", errors="replace") if isinstance(v, (bytes, bytearray)) else ""