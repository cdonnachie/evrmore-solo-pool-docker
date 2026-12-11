"""Evrmore block and coinbase building for EvrProgPoW, Evrmore's ProgPoW variant (KAWPOW with
Evrmore's own keccak padding and a 12,000 block epoch).

A miner works on a header hash: double SHA-256 of the header without nonce and mix hash. It
returns a 64-bit nonce and the mix hash its DAG pass produced. The final hash, which is also the
block hash, follows from those three with two keccak-f800 rounds and no DAG, so shares are
checked here cheaply; the node checks the mix hash of a block in full when it is submitted."""
import hashlib
import struct

# Difficulty 1 target, the unit of share difficulty here and of the node's difficulty
DIFF1 = 0x00000000FFFF0000000000000000000000000000000000000000000000000000

EPOCH_LENGTH = 12000

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

# Base58 version bytes: P2PKH and P2SH
ADDRESS_VERSIONS = {
    "main": {33: "p2pkh", 92: "p2sh"},
    "test": {111: "p2pkh", 196: "p2sh"},
    "regtest": {111: "p2pkh", 196: "p2sh"},
}

# "EVRMORE-PROGPOW", one character per word: fills the keccak state after header and nonce
EVRMORE_PAD = [ord(ch) for ch in "EVRMORE-PROGPOW"]

_RC800 = [
    0x00000001, 0x00008082, 0x0000808A, 0x80008000, 0x0000808B, 0x80000001,
    0x80008081, 0x00008009, 0x0000008A, 0x00000088, 0x80008009, 0x8000000A,
    0x8000808B, 0x0000008B, 0x00008089, 0x00008003, 0x00008002, 0x00000080,
    0x0000800A, 0x8000000A, 0x80008081, 0x00008080,
]
_RC1600 = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
# Rotation offsets and lane order of rho and pi, in the order the lanes are visited
_ROTC = [1, 3, 6, 10, 15, 21, 28, 36, 45, 55, 2, 14, 27, 41, 56, 8, 25, 43, 62, 18, 39, 61, 20, 44]
_PILN = [10, 7, 11, 17, 18, 3, 5, 16, 8, 21, 24, 4, 15, 23, 19, 13, 12, 2, 20, 14, 22, 9, 6, 1]


def _keccakf(st: list, bits: int, rounds: list):
    mask = (1 << bits) - 1
    for rc in rounds:
        bc = [st[i] ^ st[i + 5] ^ st[i + 10] ^ st[i + 15] ^ st[i + 20] for i in range(5)]
        for i in range(5):
            b = bc[(i + 1) % 5]
            t = bc[(i + 4) % 5] ^ (((b << 1) | (b >> (bits - 1))) & mask)
            for j in range(0, 25, 5):
                st[j + i] ^= t
        t = st[1]
        for i in range(24):
            j = _PILN[i]
            r = _ROTC[i] % bits
            nxt = st[j]
            st[j] = ((t << r) | (t >> (bits - r))) & mask
            t = nxt
        for j in range(0, 25, 5):
            row = st[j:j + 5]
            for i in range(5):
                st[j + i] = row[i] ^ (~row[(i + 1) % 5] & row[(i + 2) % 5] & mask)
        st[0] ^= rc


def keccak_f800(st: list):
    """keccak-f[800] on 25 32-bit words, 22 rounds, as ethash_keccakf800 does."""
    _keccakf(st, 32, _RC800)


def keccak256(data: bytes) -> bytes:
    """Original Keccak-256 (0x01 padding, not SHA-3's 0x06), as ethash uses for epoch seeds."""
    rate = 136
    padded = bytearray(data) + b"\x01" + bytes((-len(data) - 1) % rate)
    padded[-1] |= 0x80
    st = [0] * 25
    for off in range(0, len(padded), rate):
        for i in range(rate // 8):
            st[i] ^= int.from_bytes(padded[off + 8 * i:off + 8 * i + 8], "little")
        _keccakf(st, 64, _RC1600)
    return b"".join(st[i].to_bytes(8, "little") for i in range(4))


def seed_hash(height: int) -> bytes:
    """The DAG seed for the epoch of this height, as miners are sent it."""
    seed = bytes(32)
    for _ in range(height // EPOCH_LENGTH):
        seed = keccak256(seed)
    return seed


def final_hash(header_hash: bytes, nonce: int, mix_hash: bytes) -> bytes:
    """EvrProgPoW's final hash, as the node computes it from a header's mix hash
    (progpow::hash_no_verify). header_hash and mix_hash are in the order miners send them, the
    result in the order the node shows block hashes."""
    st = list(struct.unpack("<8I", header_hash)) + [nonce & 0xFFFFFFFF, nonce >> 32] + EVRMORE_PAD
    keccak_f800(st)
    st = st[:8] + list(struct.unpack("<8I", mix_hash)) + EVRMORE_PAD[:9]
    keccak_f800(st)
    return struct.pack("<8I", *st[:8])


def dsha256(b: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def bits_to_target(bits_hex: str) -> int:
    bits = int(bits_hex, 16)
    exp, mant = bits >> 24, bits & 0xFFFFFF
    return mant >> (8 * (3 - exp)) if exp <= 3 else mant << (8 * (exp - 3))


def target_to_diff(target: int) -> float:
    return DIFF1 / target if target else float("inf")


def diff_to_target(diff: float) -> int:
    return min(int(DIFF1 / diff), (1 << 256) - 1)


def var_int(n: int) -> bytes:
    if n < 0xFD:
        return n.to_bytes(1, "little")
    if n <= 0xFFFF:
        return b"\xfd" + n.to_bytes(2, "little")
    if n <= 0xFFFFFFFF:
        return b"\xfe" + n.to_bytes(4, "little")
    return b"\xff" + n.to_bytes(8, "little")


def push_data(data: bytes) -> bytes:
    n = len(data)
    if n < 0x4C:
        return bytes([n]) + data
    if n <= 0xFF:
        return b"\x4c" + bytes([n]) + data
    return b"\x4d" + n.to_bytes(2, "little") + data


def script_height(height: int) -> bytes:
    """The height as the coinbase script starts it (BIP34): OP_0 or OP_1..OP_16 for small
    heights, otherwise a minimal script number push, as the node's CScript() << height does."""
    if height == 0:
        return b"\x00"
    if 1 <= height <= 16:
        return bytes([0x50 + height])
    num = bytearray()
    v = height
    while v:
        num.append(v & 0xFF)
        v >>= 8
    if num[-1] & 0x80:
        num.append(0)
    return push_data(bytes(num))


def b58decode_check(s: str) -> bytes:
    n = 0
    for ch in s:
        i = B58.find(ch)
        if i < 0:
            raise ValueError("not base58")
        n = n * 58 + i
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    raw = b"\x00" * (len(s) - len(s.lstrip("1"))) + raw
    if len(raw) < 5 or dsha256(raw[:-4])[:4] != raw[-4:]:
        raise ValueError("bad checksum")
    return raw[:-4]


def address_script(address: str, network: str) -> bytes:
    """Output script paying an Evrmore address: P2PKH or P2SH. Raises ValueError otherwise."""
    raw = b58decode_check(address)
    if len(raw) != 21:
        raise ValueError("wrong length")
    kind = ADDRESS_VERSIONS[network].get(raw[0])
    if kind == "p2pkh":
        return b"\x76\xa9\x14" + raw[1:] + b"\x88\xac"
    if kind == "p2sh":
        return b"\xa9\x14" + raw[1:] + b"\x87"
    raise ValueError(f"not a {network} address")


def coinbase(height: int, tag: bytes, extranonce: bytes, outputs: list, witness_commitment: bytes | None):
    """The coinbase paying `outputs` [(value, script)], and its txid. With a witness commitment
    the transaction carries the witness reserved value (32 zero bytes) BIP141 asks for; the txid
    leaves the witness out."""
    sig = script_height(height) + push_data(tag) + push_data(extranonce)
    if len(sig) > 100:
        raise ValueError("coinbase script longer than 100 bytes")
    if witness_commitment:
        outputs = [*outputs, (0, witness_commitment)]
    vin = b"\x01" + bytes(32) + b"\xff\xff\xff\xff" + var_int(len(sig)) + sig + b"\xff\xff\xff\xff"
    vout = var_int(len(outputs)) + b"".join(v.to_bytes(8, "little") + var_int(len(s)) + s for v, s in outputs)
    version, locktime = (1).to_bytes(4, "little"), bytes(4)
    stripped = version + vin + vout + locktime
    if witness_commitment:
        full = version + b"\x00\x01" + vin + vout + b"\x01\x20" + bytes(32) + locktime
    else:
        full = stripped
    return full, dsha256(stripped)


def merkle_root(txids_le: list) -> bytes:
    level = list(txids_le)
    while len(level) > 1:
        if len(level) & 1:
            level.append(level[-1])
        level = [dsha256(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


def header_input(version: int, prev_le: bytes, merkle_le: bytes, ntime: int, bits_hex: str, height: int) -> bytes:
    """The 80 bytes behind the header hash: the header without its nonce and mix hash."""
    return (
        version.to_bytes(4, "little")
        + prev_le
        + merkle_le
        + ntime.to_bytes(4, "little")
        + bytes.fromhex(bits_hex)[::-1]
        + height.to_bytes(4, "little")
    )


def header_hash(header80: bytes) -> bytes:
    """As miners are sent it: the double SHA-256 in the order the node shows hashes."""
    return dsha256(header80)[::-1]


def block_header(header80: bytes, nonce: int, mix_hash: bytes) -> bytes:
    """The full 120 byte header: the 80 bytes, the nonce and the mix hash as the node stores them."""
    return header80 + nonce.to_bytes(8, "little") + mix_hash[::-1]
