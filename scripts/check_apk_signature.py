#!/usr/bin/env python3
"""Print the SHA-256 fingerprint of an APK's v2/v3 signing certificate."""
from __future__ import annotations

import hashlib
import struct
import sys
from pathlib import Path

MAGIC = b"APK Sig Block 42"
V2_ID = 0x7109871A
V3_ID = 0xF05368C0


def _length_prefixed(data: bytes, offset: int) -> tuple[bytes, int]:
    if offset + 4 > len(data):
        raise ValueError("truncated length-prefixed value")
    size = struct.unpack_from("<I", data, offset)[0]
    end = offset + 4 + size
    if end > len(data):
        raise ValueError("length-prefixed value extends past its container")
    return data[offset + 4:end], end


def signing_pairs(data: bytes) -> dict[int, bytes]:
    eocd = data.rfind(b"PK\x05\x06")
    if eocd < 0 or eocd + 20 > len(data):
        raise ValueError("APK has no ZIP end-of-central-directory record")
    central_directory = struct.unpack_from("<I", data, eocd + 16)[0]
    if central_directory < 24 or data[central_directory - 16:central_directory] != MAGIC:
        raise ValueError("APK has no APK Signing Block")
    size = struct.unpack_from("<Q", data, central_directory - 24)[0]
    start = central_directory - size - 8
    if start < 0 or struct.unpack_from("<Q", data, start)[0] != size:
        raise ValueError("APK Signing Block sizes do not match")
    pos, end, pairs = start + 8, central_directory - 24, {}
    while pos < end:
        if pos + 12 > end:
            raise ValueError("truncated APK Signing Block pair")
        length = struct.unpack_from("<Q", data, pos)[0]
        pos += 8
        if length < 4 or pos + length > end:
            raise ValueError("invalid APK Signing Block pair length")
        pair_id = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        pairs[pair_id] = data[pos:pos + length - 4]
        pos += length - 4
    return pairs


def signer_certificate(pairs: dict[int, bytes]) -> bytes:
    for pair_id in (V2_ID, V3_ID):
        block = pairs.get(pair_id)
        if block is None:
            continue
        signers, _ = _length_prefixed(block, 0)
        signer, _ = _length_prefixed(signers, 0)
        signed_data, _ = _length_prefixed(signer, 0)
        _, offset = _length_prefixed(signed_data, 0)       # digest list
        certificates, _ = _length_prefixed(signed_data, offset)
        certificate, _ = _length_prefixed(certificates, 0)
        return certificate
    raise ValueError("APK has no v2 or v3 signing certificate")


def fingerprint(path: Path) -> str:
    certificate = signer_certificate(signing_pairs(path.read_bytes()))
    return hashlib.sha256(certificate).hexdigest()


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(f"usage: {argv[0]} APK", file=sys.stderr)
        return 2
    try:
        print(fingerprint(Path(argv[1])))
    except (OSError, ValueError, struct.error) as error:
        print(f"cannot read the APK signing certificate: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
