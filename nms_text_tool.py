#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""No Man's Sky - Slovensky lokalizacny nastroj (Extrakcia / Import / Fonty / Balicek).

Dvoufazovy system v priecinku hry (bez nutnosti instalovat HGPAKtool ani MBINCompiler):
  [1. SPUSTENIE] Ak chyba ORIGINAL.TXT alebo PREKLAD.TXT:
    - Zalohuje povodne subory z GAMEDATA/PCBANKS/ do PREKLAD_DATA/backup_pcbanks/.
    - Skontroluje vsetky herne fonty v NMSARC.fonts.pak na podporu 40 SK+CZ znakov
      a vygeneruje nahlad opravenych fontov PREKLAD_DATA/font_preview_sk.png.
    - Extrahuje vsetky unikatne prelozitelne texty z anglickych .MBIN suborov
      do ORIGINAL.TXT a PREKLAD.TXT (UTF-8 bez BOM, 1 zaznam na riadok).

  [2.+ SPUSTENIE] Ak existuju ORIGINAL.TXT aj PREKLAD.TXT:
    - Skontroluje zhodu poctu riadkov a zachovanie hernych tagov (<...>, %...%).
    - Prekompiluje vsetkych 18 anglickych .MBIN suborov (GB aj US) s prelozenymi textami.
    - Opravi vsetkych 5 TTF fontov v NMSARC.fonts.pak o chybajuce SK+CZ znaky (40/40).
    - Prebali NMSARC.MetadataEtc.pak a NMSARC.fonts.pak (HGPAK v2 + ZSTD).
    - Aktualizuje velkosti archivov v BankSignatures.bin (XXTEA) bez varovania hry.
    - Vytvori dva komunitne balicky v DIST/:
        1. DIST/NoMansSky_SK_Preklad.zip (PCBANKS + 1-klikovy INSTALACIA_SK.bat)
        2. DIST/NoMansSky_SK_Preklad_MOD.zip (GAMEDATA/MODS volne MBIN + TTF subory)
"""

from __future__ import annotations

import argparse
import copy
import ctypes
import datetime
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import stat
import struct
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from compression import zstd as _stdlib_zstd  # Python 3.14+

    def zstd_compress(data: bytes, level: int = 3) -> bytes:
        return _stdlib_zstd.compress(data, level=level)

    def zstd_decompress(data: bytes) -> bytes:
        return _stdlib_zstd.decompress(data)
except ImportError:
    try:
        import zstandard as _zstd_pkg

        def zstd_compress(data: bytes, level: int = 3) -> bytes:
            return _zstd_pkg.ZstdCompressor(level=level).compress(data)

        def zstd_decompress(data: bytes) -> bytes:
            return _zstd_pkg.ZstdDecompressor().decompress(data)
    except ImportError as exc:
        raise RuntimeError(
            "Chyba podpora ZSTD kompresie. Pouzite Python 3.14+ alebo nainstalujte 'zstandard'."
        ) from exc

try:
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent, GlyphCoordinates
except ImportError:
    TTFont = None  # type: ignore
    Glyph = None  # type: ignore
    GlyphComponent = None  # type: ignore
    GlyphCoordinates = None  # type: ignore

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore
    ImageFont = None  # type: ignore


# ---------------------------------------------------------------------------
# Konstanty
# ---------------------------------------------------------------------------

SK_CHARS = "áäčďéíĺľňóôŕšťúýžÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ"
CZ_CHARS = "ěĚřŘůŮ"
ALL_SK_CZ_CHARS = SK_CHARS + CZ_CHARS  # 40 znakov

CHUNK_SIZE = 0x10000  # 65 536 B (HGPAK v2)
HGPAK_MAGIC = b"HGPAK\x00\x00\x00"
BANK_SIG_KEY = b"ds8r5fV80hbtbDCXXHXPT0dAKMgndVl1"[:16]

ENGLISH_BASES = (
    "nms_loc1",
    "nms_update3",
    "nms_loc4",
    "nms_loc5",
    "nms_loc6",
    "nms_loc7",
    "nms_loc8",
    "nms_loc9",
    "nms_loc10",
)

GB_LOC_FILES = tuple(f"language/{base}_english.mbin" for base in ENGLISH_BASES)
US_LOC_FILES = tuple(f"language/{base}_usenglish.mbin" for base in ENGLISH_BASES)

FONTS_TO_REPAIR = (
    "fonts/game/consolefont2.ttf",
    "fonts/game/dragon-serial-lightregular.ttf",
    "fonts/install/geosanslightnmsv3-regular.ttf",
    "fonts/gadugi.ttf",
    "fonts/gadugib.ttf",
)

AUDIT_GAME_FONTS = (
    "fonts/game/gamefont.ttf",
    "fonts/game/gamefontvr.ttf",
    "fonts/game/gamefont2.ttf",
    "fonts/game/gamefont2vr.ttf",
    "fonts/game/boldgamefont.ttf",
    "fonts/game/consolefont.ttf",
    "fonts/game/consolefontvr.ttf",
    "fonts/game/consolefont2.ttf",
    "fonts/game/dragon-serial-lightregular.ttf",
    "fonts/install/geosanslightnmsv3-regular.ttf",
    "fonts/gadugi.ttf",
    "fonts/gadugib.ttf",
    "fonts/debug/editorfont.ttf",
    "fonts/debug/editorfontmono.ttf",
)

BACKUP_FILES = (
    "NMSARC.MetadataEtc.pak",
    "NMSARC.fonts.pak",
    "BankSignatures.bin",
)

GAME_TAG_RE = re.compile(r"<[A-Z0-9_/]*>")
GAME_VAR_RE = re.compile(r"%[A-Z0-9_]+%")
QA_TOKEN_RE = re.compile(r"<[A-Z0-9_/]*>|%[A-Z0-9_]+%")


# ---------------------------------------------------------------------------
# Pomocne funkcie
# ---------------------------------------------------------------------------

def align16(n: int) -> int:
    return (n + 15) & ~15


def is_translatable(text: str) -> bool:
    """Vrati True, ak retazec obsahuje ludsky citatelny text mimo tagov a premennych."""
    if not text.strip():
        return False
    stripped = GAME_TAG_RE.sub("", text)
    stripped = GAME_VAR_RE.sub("", stripped)
    return any(ch.isalpha() for ch in stripped)


def encode_line(text: str) -> str:
    """Skoduje novy riadok LF na literal '\\n' pre 1-riadkovy format TXT."""
    return text.replace("\n", "\\n")


def decode_line(line: str) -> str:
    """Obnovi literal '\\n' spat na skutocny znak noveho riadku LF."""
    return line.replace("\\n", "\n")


def ensure_writable(path: pathlib.Path) -> None:
    if path.exists():
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass


def write_atomic_bytes(dst: pathlib.Path, data: bytes) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    ensure_writable(dst)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=str(dst.parent))
    tmp_path = pathlib.Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_path, dst)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def write_atomic_text(dst: pathlib.Path, text: str) -> None:
    write_atomic_bytes(dst, text.encode("utf-8"))


# ---------------------------------------------------------------------------
# HGPAK v2 Reader & Streaming Rebuilder
# ---------------------------------------------------------------------------

class HgpakArchive:
    """Citatel nativnych archivov No Man's Sky HGPAK v2 (ZSTD po 64 KiB blokoch)."""

    def __init__(self, path: pathlib.Path) -> None:
        self.path = pathlib.Path(path)
        self._fh = open(self.path, "rb")
        header = self._fh.read(48)
        if len(header) != 48:
            raise ValueError(f"Neplatny HGPAK subor (kratka hlavicka): {self.path}")
        (
            self.magic,
            self.version,
            self.file_count,
            self.chunk_count,
            self.is_compressed,
            self.data_offset,
        ) = struct.unpack("<8sQQQQQ", header)
        if self.magic != HGPAK_MAGIC or self.version != 2:
            raise ValueError(
                f"Nepodporovana verzia HGPAK ({self.magic!r}, v{self.version}) v {self.path}"
            )

        self.entries: List[Tuple[bytes, int, int]] = []
        raw_entries = self._fh.read(self.file_count * 32)
        for i in range(self.file_count):
            off = i * 32
            h = raw_entries[off : off + 16]
            start_off, dec_sz = struct.unpack_from("<QQ", raw_entries, off + 16)
            self.entries.append((h, start_off, dec_sz))

        raw_csizes = self._fh.read(self.chunk_count * 8)
        self.chunk_sizes = struct.unpack(f"<{self.chunk_count}Q", raw_csizes)

        self.chunk_offsets: List[int] = []
        pos = self.data_offset
        for csz in self.chunk_sizes:
            self.chunk_offsets.append(pos)
            pos = align16(pos + csz)

        self._chunk_cache: Dict[int, bytes] = {}
        self._cache_order: List[int] = []

        self.manifest_bytes = self.read_entry(0)
        self.filenames = [
            ln.strip() for ln in self.manifest_bytes.decode("utf-8").splitlines() if ln.strip()
        ]
        self.name_to_idx: Dict[str, int] = {
            name: idx + 1 for idx, name in enumerate(self.filenames)
        }
        if len(self.filenames) + 1 != self.file_count:
            raise ValueError(
                f"Manifest nesedi s poctom zaznamov v {self.path}: "
                f"{len(self.filenames)} vs {self.file_count - 1}"
            )

    def __enter__(self) -> "HgpakArchive":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()
        self._chunk_cache.clear()
        self._cache_order.clear()

    def _read_chunk(self, idx: int) -> bytes:
        cached = self._chunk_cache.get(idx)
        if cached is not None:
            return cached
        self._fh.seek(self.chunk_offsets[idx])
        raw = self._fh.read(self.chunk_sizes[idx])
        if self.is_compressed and raw[:4] == b"\x28\xb5\x2f\xfd":
            dec = zstd_decompress(raw)
        else:
            dec = raw
        if len(self._cache_order) >= 256:
            evict = self._cache_order.pop(0)
            self._chunk_cache.pop(evict, None)
        self._chunk_cache[idx] = dec
        self._cache_order.append(idx)
        return dec

    def read_entry(self, idx: int) -> bytes:
        _, off, sz = self.entries[idx]
        if sz == 0:
            return b""
        rel = off - self.data_offset
        out = bytearray()
        rem = sz
        cur = rel
        while rem > 0:
            ci, co = divmod(cur, CHUNK_SIZE)
            chunk = self._read_chunk(ci)
            take = min(rem, len(chunk) - co)
            out.extend(chunk[co : co + take])
            cur += take
            rem -= take
        return bytes(out)

    def read_file(self, name: str) -> bytes:
        key = name.replace("\\", "/").lower()
        if key not in self.name_to_idx:
            raise KeyError(f"Subor '{name}' sa nenachadza v {self.path.name}")
        return self.read_entry(self.name_to_idx[key])


def rebuild_hgpak(
    src_pak: pathlib.Path,
    dst_pak: pathlib.Path,
    replacements: Dict[str, bytes],
    zstd_level: int = 3,
) -> int:
    """Prebali HGPAK v2 archiv s nahradenymi subormi v presnom poradi manifestu.

    Streamuje nekomprimovane 64 KiB bloky do docasneho suboru bez drziania
    celeho rozbaleneho archivu v RAM. Vrati vyslednu velkost .pak suboru v bajtoch.
    """
    norm_repl = {k.replace("\\", "/").lower(): v for k, v in replacements.items()}
    dst_pak.parent.mkdir(parents=True, exist_ok=True)
    ensure_writable(dst_pak)

    fd_out, tmp_out_name = tempfile.mkstemp(
        prefix=f".{dst_pak.name}.", suffix=".tmp", dir=str(dst_pak.parent)
    )
    tmp_out = pathlib.Path(tmp_out_name)

    try:
        with HgpakArchive(src_pak) as src:
            unknown = set(norm_repl.keys()) - set(src.name_to_idx.keys())
            if unknown:
                raise KeyError(f"Nezname subory na nahradu v {src_pak.name}: {sorted(unknown)}")

            file_count = src.file_count
            entry_hashes: List[bytes] = [src.entries[0][0]]
            entry_rel_offsets: List[int] = []
            entry_sizes: List[int] = []

            # Pre-compute entry metadata & rel_offsets in uncompressed stream
            cur_rel = 0
            for idx in range(file_count):
                if idx == 0:
                    sz = len(src.manifest_bytes)
                else:
                    fname = src.filenames[idx - 1]
                    if fname in norm_repl:
                        sz = len(norm_repl[fname])
                    else:
                        sz = src.entries[idx][2]
                    entry_hashes.append(hashlib.md5(fname.encode("utf-8")).digest())
                entry_rel_offsets.append(cur_rel)
                entry_sizes.append(sz)
                cur_rel = align16(cur_rel + sz)

            total_uncomp_stream = cur_rel
            chunk_count = max(1, (total_uncomp_stream + CHUNK_SIZE - 1) // CHUNK_SIZE)
            data_offset = align16(48 + file_count * 32 + chunk_count * 8)

            # First pass: stream data into chunks, compress, and write chunks to temp file
            # at exact data_offset (since data_offset is already known!).
            chunk_sizes: List[int] = []
            buf = bytearray()

            with os.fdopen(fd_out, "wb") as out_fh:
                out_fh.seek(data_offset)

                def flush_full_chunks() -> None:
                    nonlocal buf
                    while len(buf) >= CHUNK_SIZE:
                        raw_chunk = bytes(buf[:CHUNK_SIZE])
                        del buf[:CHUNK_SIZE]
                        comp = zstd_compress(raw_chunk, level=zstd_level)
                        stored = comp if len(comp) < len(raw_chunk) else raw_chunk
                        out_fh.write(stored)
                        pad = align16(len(stored)) - len(stored)
                        if pad:
                            out_fh.write(b"\x00" * pad)
                        chunk_sizes.append(len(stored))

                for idx in range(file_count):
                    if idx == 0:
                        data = src.manifest_bytes
                    else:
                        fname = src.filenames[idx - 1]
                        if fname in norm_repl:
                            data = norm_repl[fname]
                        else:
                            data = src.read_entry(idx)
                    buf.extend(data)
                    pad_entry = align16(len(data)) - len(data)
                    if pad_entry:
                        buf.extend(b"\x00" * pad_entry)
                    flush_full_chunks()

                if buf or not chunk_sizes:
                    tail_pad = CHUNK_SIZE - len(buf)
                    if tail_pad > 0:
                        buf.extend(b"\x00" * tail_pad)
                    raw_chunk = bytes(buf)
                    buf.clear()
                    comp = zstd_compress(raw_chunk, level=zstd_level)
                    stored = comp if len(comp) < len(raw_chunk) else raw_chunk
                    out_fh.write(stored)
                    pad = align16(len(stored)) - len(stored)
                    if pad:
                        out_fh.write(b"\x00" * pad)
                    chunk_sizes.append(len(stored))

                if len(chunk_sizes) != chunk_count:
                    raise RuntimeError(
                        f"Chyba poctu blokov pri baleni {dst_pak.name}: "
                        f"{len(chunk_sizes)} vs {chunk_count}"
                    )

                end_pos = out_fh.tell()

                # Write header, entry table, chunk_sizes, and alignment padding up to data_offset
                out_fh.seek(0)
                out_fh.write(
                    struct.pack(
                        "<8sQQQQQ",
                        HGPAK_MAGIC,
                        2,
                        file_count,
                        chunk_count,
                        1,
                        data_offset,
                    )
                )
                entry_blob = bytearray(file_count * 32)
                for idx in range(file_count):
                    eoff = idx * 32
                    entry_blob[eoff : eoff + 16] = entry_hashes[idx]
                    struct.pack_into(
                        "<QQ",
                        entry_blob,
                        eoff + 16,
                        data_offset + entry_rel_offsets[idx],
                        entry_sizes[idx],
                    )
                out_fh.write(entry_blob)
                out_fh.write(struct.pack(f"<{chunk_count}Q", *chunk_sizes))
                hdr_end = out_fh.tell()
                if hdr_end < data_offset:
                    out_fh.write(b"\x00" * (data_offset - hdr_end))

            os.replace(tmp_out, dst_pak)
            return end_pos
    except Exception:
        try:
            tmp_out.unlink(missing_ok=True)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# MBIN TkLocalisationTable Parser & Rebuilder
# ---------------------------------------------------------------------------

@dataclass
class LocSlot:
    active: bool
    text: Optional[str]
    raw_rel: int
    raw_len: int
    raw_flag: int


@dataclass
class LocEntry:
    id_raw: bytes  # presne 32 bajtov
    slots: List[LocSlot]  # 17 jazykovych slotov


@dataclass
class LocMbinData:
    header: bytes
    arr_rel: int
    arr_flag: int
    entries: List[LocEntry]
    active_slot: int


def parse_loc_mbin(raw: bytes) -> LocMbinData:
    if len(raw) < 0x30:
        raise ValueError("Neplatny MBIN subor (prilis kratky).")
    arr_rel, arr_cnt, arr_flag = struct.unpack_from("<qII", raw, 0x20)
    arr_start = 0x20 + arr_rel
    header = raw[:arr_start]
    entries: List[LocEntry] = []
    slot_counts: Dict[int, int] = {}

    for i in range(arr_cnt):
        eoff = arr_start + i * 0x130
        id_raw = raw[eoff : eoff + 0x20]
        slots: List[LocSlot] = []
        for s in range(17):
            soff = eoff + 0x20 + s * 0x10
            rel, slen, sflag = struct.unpack_from("<qII", raw, soff)
            if slen > 0:
                abs_pos = soff + rel
                sbytes = raw[abs_pos : abs_pos + slen]
                if not sbytes.endswith(b"\x00"):
                    raise ValueError(f"Chybajuci NUL terminator v MBIN zazname {i}, slot {s}")
                txt = sbytes[:-1].decode("utf-8")
                slots.append(LocSlot(True, txt, rel, slen, sflag))
                slot_counts[s] = slot_counts.get(s, 0) + 1
            else:
                slots.append(LocSlot(False, None, rel, slen, sflag))
        entries.append(LocEntry(id_raw=id_raw, slots=slots))

    active_slot = max(slot_counts, key=lambda k: slot_counts[k]) if slot_counts else 2
    return LocMbinData(
        header=header,
        arr_rel=arr_rel,
        arr_flag=arr_flag,
        entries=entries,
        active_slot=active_slot,
    )


def rebuild_loc_mbin(
    parsed: LocMbinData,
    new_texts_by_index: Dict[int, str],
    target_slot: Optional[int] = None,
) -> bytes:
    """Zostavi binarne identicky TkLocalisationTable .MBIN s aktualizovanym slotom."""
    slot_to_edit = parsed.active_slot if target_slot is None else target_slot
    arr_cnt = len(parsed.entries)
    arr_start = len(parsed.header)
    pool_base = arr_start + arr_cnt * 0x130

    out_hdr = bytearray(parsed.header)
    struct.pack_into("<qII", out_hdr, 0x20, parsed.arr_rel, arr_cnt, parsed.arr_flag)

    out_arr = bytearray(arr_cnt * 0x130)
    out_pool = bytearray()

    for i, entry in enumerate(parsed.entries):
        ebase = i * 0x130
        out_arr[ebase : ebase + 0x20] = entry.id_raw
        for s in range(17):
            slot = entry.slots[s]
            a_soff = ebase + 0x20 + s * 0x10
            if slot.active:
                txt = new_texts_by_index.get(i, slot.text) if s == slot_to_edit else slot.text
                if txt is None:
                    txt = ""
                sbytes = txt.encode("utf-8") + b"\x00"
                new_abs = pool_base + len(out_pool)
                new_rel = new_abs - (arr_start + a_soff)
                out_pool.extend(sbytes)
                struct.pack_into("<qII", out_arr, a_soff, new_rel, len(sbytes), slot.raw_flag)
            else:
                struct.pack_into("<qII", out_arr, a_soff, slot.raw_rel, slot.raw_len, slot.raw_flag)

    return bytes(out_hdr) + bytes(out_arr) + bytes(out_pool)


# ---------------------------------------------------------------------------
# BankSignatures.bin XXTEA Codec & Updater
# ---------------------------------------------------------------------------

def xxtea_decrypt(data: bytes, key_bytes: bytes = BANK_SIG_KEY) -> bytes:
    if len(data) % 4 != 0 or len(data) < 8:
        raise ValueError("Neplatna dlzka dat pre XXTEA dekryptovanie.")
    n = len(data) // 4
    v = list(struct.unpack(f"<{n}I", data))
    k = list(struct.unpack("<4I", key_bytes[:16]))
    delta = 0x9E3779B9
    rounds = 6 + 52 // n
    summ = (rounds * delta) & 0xFFFFFFFF
    y = v[0]
    for _ in range(rounds):
        e = (summ >> 2) & 3
        for p in range(n - 1, 0, -1):
            z = v[p - 1]
            mx = (
                ((z >> 5 ^ y << 2) + (y >> 3 ^ z << 4))
                ^ ((summ ^ y) + (k[(p & 3) ^ e] ^ z))
            ) & 0xFFFFFFFF
            v[p] = (v[p] - mx) & 0xFFFFFFFF
            y = v[p]
        z = v[n - 1]
        mx = (
            ((z >> 5 ^ y << 2) + (y >> 3 ^ z << 4))
            ^ ((summ ^ y) + (k[(0 & 3) ^ e] ^ z))
        ) & 0xFFFFFFFF
        v[0] = (v[0] - mx) & 0xFFFFFFFF
        y = v[0]
        summ = (summ - delta) & 0xFFFFFFFF
    return struct.pack(f"<{n}I", *v)


def xxtea_encrypt(data: bytes, key_bytes: bytes = BANK_SIG_KEY) -> bytes:
    if len(data) % 4 != 0 or len(data) < 8:
        raise ValueError("Neplatna dlzka dat pre XXTEA sifrovanie.")
    n = len(data) // 4
    v = list(struct.unpack(f"<{n}I", data))
    k = list(struct.unpack("<4I", key_bytes[:16]))
    delta = 0x9E3779B9
    rounds = 6 + 52 // n
    summ = 0
    z = v[n - 1]
    for _ in range(rounds):
        summ = (summ + delta) & 0xFFFFFFFF
        e = (summ >> 2) & 3
        for p in range(n - 1):
            y = v[p + 1]
            mx = (
                ((z >> 5 ^ y << 2) + (y >> 3 ^ z << 4))
                ^ ((summ ^ y) + (k[(p & 3) ^ e] ^ z))
            ) & 0xFFFFFFFF
            v[p] = (v[p] + mx) & 0xFFFFFFFF
            z = v[p]
        y = v[0]
        mx = (
            ((z >> 5 ^ y << 2) + (y >> 3 ^ z << 4))
            ^ ((summ ^ y) + (k[((n - 1) & 3) ^ e] ^ z))
        ) & 0xFFFFFFFF
        v[n - 1] = (v[n - 1] + mx) & 0xFFFFFFFF
        z = v[n - 1]
    return struct.pack(f"<{n}I", *v)


def decode_bank_signatures(raw: bytes) -> str:
    dec = xxtea_decrypt(raw)
    csv_len = struct.unpack_from("<I", dec, len(dec) - 4)[0]
    if csv_len > len(dec) - 4:
        raise ValueError("Poskodeny subor BankSignatures.bin (neplatna dlzka).")
    return dec[:csv_len].decode("utf-8")


def update_bank_signatures(orig_raw: bytes, updated_sizes: Dict[str, int]) -> bytes:
    csv_text = decode_bank_signatures(orig_raw)
    norm_updates = {k.upper(): v for k, v in updated_sizes.items()}
    ends_crlf = csv_text.endswith("\r\n")
    lines = csv_text.splitlines()
    new_lines: List[str] = []
    seen = set()
    for ln in lines:
        if not ln.strip():
            continue
        name, _, size_str = ln.partition(",")
        uname = name.strip().upper()
        if uname in norm_updates:
            new_lines.append(f"{uname},{norm_updates[uname]}")
            seen.add(uname)
        else:
            new_lines.append(f"{name},{size_str}")
    for uname, sz in norm_updates.items():
        if uname not in seen:
            new_lines.append(f"{uname},{sz}")
    sep = "\r\n"
    rebuilt_csv = sep.join(new_lines) + (sep if ends_crlf else "")
    csv_bytes = rebuilt_csv.encode("utf-8")
    pad_len = (4 - (len(csv_bytes) % 4)) % 4
    padded = csv_bytes + (b"\x00" * pad_len) + struct.pack("<I", len(csv_bytes))
    return xxtea_encrypt(padded)


# ---------------------------------------------------------------------------
# Audit a oprava TTF fontov (SK + CZ 40/40)
# ---------------------------------------------------------------------------

# (codepoint, base_char, accent_kind)
# accent_kind: 'acute', 'caron', 'ring', 'apos_L', 'apos_side', 'acute_L'
SYNTH_SPECS: Dict[str, Tuple[str, str]] = {
    "á": ("a", "acute"),
    "Á": ("A", "acute"),
    "ä": ("a", "dieresis"),
    "Ä": ("A", "dieresis"),
    "č": ("c", "caron"),
    "Č": ("C", "caron"),
    "ď": ("d", "apos_side"),
    "Ď": ("D", "caron"),
    "é": ("e", "acute"),
    "É": ("E", "acute"),
    "ě": ("e", "caron"),
    "Ě": ("E", "caron"),
    "í": ("i", "acute"),
    "Í": ("I", "acute"),
    "ĺ": ("l", "acute"),
    "Ĺ": ("L", "acute_L"),
    "ľ": ("l", "apos_side"),
    "Ľ": ("L", "apos_L"),
    "ň": ("n", "caron"),
    "Ň": ("N", "caron"),
    "ó": ("o", "acute"),
    "Ó": ("O", "acute"),
    "ô": ("o", "circumflex"),
    "Ô": ("O", "circumflex"),
    "ŕ": ("r", "acute"),
    "Ŕ": ("R", "acute"),
    "ř": ("r", "caron"),
    "Ř": ("R", "caron"),
    "š": ("s", "caron"),
    "Š": ("S", "caron"),
    "ť": ("t", "apos_side"),
    "Ť": ("T", "caron"),
    "ú": ("u", "acute"),
    "Ú": ("U", "acute"),
    "ů": ("u", "ring"),
    "Ů": ("U", "ring"),
    "ý": ("y", "acute"),
    "Ý": ("Y", "acute"),
    "ž": ("z", "caron"),
    "Ž": ("Z", "caron"),
}


@dataclass
class FontAuditItem:
    path: str
    family_name: str
    in_fonttable: bool
    needs_repair: bool
    missing_sk: str
    missing_cz: str


def _font_display_name(tt: "TTFont", fallback: str) -> str:
    if "name" not in tt:
        return fallback
    for nid in (4, 1):
        for rec in tt["name"].names:
            if rec.nameID == nid:
                try:
                    val = rec.toUnicode().strip()
                    if val:
                        return val
                except Exception:
                    pass
    return fallback


def audit_fonts(fonts_pak: HgpakArchive) -> List[FontAuditItem]:
    if TTFont is None:
        raise RuntimeError("Chyba kniznica fontTools. Nainstalujte ju: pip install fonttools")
    ft_raw = fonts_pak.read_file("fonts/fonttable.mbin").decode("ascii", errors="ignore").lower()
    results: List[FontAuditItem] = []
    for fname in AUDIT_GAME_FONTS:
        if fname not in fonts_pak.name_to_idx:
            continue
        data = fonts_pak.read_file(fname)
        tt = TTFont(io.BytesIO(data))
        cmap = tt.getBestCmap() or {}
        glyf = tt.get("glyf")

        def has_char(ch: str) -> bool:
            cp = ord(ch)
            if cp not in cmap:
                return False
            if glyf is not None:
                g = glyf[cmap[cp]]
                return g.numberOfContours != 0
            return True

        miss_sk = "".join(c for c in SK_CHARS if not has_char(c))
        miss_cz = "".join(c for c in CZ_CHARS if not has_char(c))
        disp = _font_display_name(tt, fname)
        tt.close()
        results.append(
            FontAuditItem(
                path=fname,
                family_name=disp,
                in_fonttable=(fname.lower() in ft_raw),
                needs_repair=(fname in FONTS_TO_REPAIR),
                missing_sk=miss_sk,
                missing_cz=miss_cz,
            )
        )
    return results


def _glyph_bbox(glyf_table, gname: str) -> Tuple[int, int, int, int]:
    g = glyf_table[gname]
    g.recalcBounds(glyf_table)
    if getattr(g, "numberOfContours", 0) == 0:
        return 0, 0, 0, 0
    return int(g.xMin), int(g.yMin), int(g.xMax), int(g.yMax)


def _ensure_caron_from_circumflex(tt: "TTFont", cmap: Dict[int, str]) -> str:
    """Ak font nema caron (napr. GeosansLight-NMSv3), vytvori ho zrkadlenim circumflexu."""
    if 0x02C7 in cmap:
        return cmap[0x02C7]
    glyf = tt["glyf"]
    hmtx = tt["hmtx"]
    src_gname = None
    for cp in (0x02C6, 0x005E):
        if cp in cmap:
            src_gname = cmap[cp]
            break
    if src_gname is None:
        raise ValueError("Font nema caron ani circumflex na syntezu makcena.")
    src_glyph = glyf[src_gname]
    src_glyph.recalcBounds(glyf)
    if src_glyph.isComposite():
        raise ValueError("Zdrojovy circumflex je kompozitny glyf.")
    new_glyph = copy.deepcopy(src_glyph)
    y_sum = int(src_glyph.yMin) + int(src_glyph.yMax)
    coords = GlyphCoordinates([(x, y_sum - y) for (x, y) in new_glyph.coordinates])
    new_glyph.coordinates = coords
    # Reverse contour winding after vertical reflection
    if new_glyph.endPtsOfContours:
        reordered_pts: List[Tuple[int, int]] = []
        reordered_flags = bytearray()
        start = 0
        for end in new_glyph.endPtsOfContours:
            pts = list(new_glyph.coordinates[start : end + 1])
            flgs = list(new_glyph.flags[start : end + 1])
            pts = [pts[0]] + list(reversed(pts[1:]))
            flgs = [flgs[0]] + list(reversed(flgs[1:]))
            reordered_pts.extend(pts)
            reordered_flags.extend(flgs)
            start = end + 1
        new_glyph.coordinates = GlyphCoordinates(reordered_pts)
        new_glyph.flags = reordered_flags
    new_glyph.recalcBounds(glyf)

    gname = "caron.sk"
    glyf[gname] = new_glyph
    hmtx[gname] = hmtx[src_gname]
    order = list(tt.getGlyphOrder())
    if gname not in order:
        order.append(gname)
        tt.setGlyphOrder(order)
    glyf.glyphOrder = tt.getGlyphOrder()
    for sub in tt["cmap"].tables:
        if sub.isUnicode() and sub.format in (4, 12):
            sub.cmap[0x02C7] = gname
    cmap[0x02C7] = gname
    return gname


def _calibrate_vertical_gap(tt: "TTFont", cmap: Dict[int, str], upm: int) -> Tuple[int, int]:
    """Zmeria existujucu medzeru medzi zakladnym znakom a diakritikou pre male/velke pismena."""
    glyf = tt["glyf"]

    def measure(pairs: Sequence[Tuple[int, int, int]]) -> Optional[int]:
        gaps: List[int] = []
        for comp_cp, base_cp, mark_cp in pairs:
            if comp_cp in cmap and base_cp in cmap and mark_cp in cmap:
                _, _, _, comp_ymax = _glyph_bbox(glyf, cmap[comp_cp])
                _, _, _, base_ymax = _glyph_bbox(glyf, cmap[base_cp])
                _, mark_ymin, _, mark_ymax = _glyph_bbox(glyf, cmap[mark_cp])
                mark_h = mark_ymax - mark_ymin
                if mark_h > 0:
                    gap = comp_ymax - mark_h - base_ymax
                    if int(0.015 * upm) <= gap <= int(0.16 * upm):
                        gaps.append(gap)
        return round(sum(gaps) / len(gaps)) if gaps else None

    low_gap = measure([
        (0x00E1, ord("a"), 0x00B4),
        (0x00E9, ord("e"), 0x00B4),
        (0x0161, ord("s"), 0x02C7),
        (0x017E, ord("z"), 0x02C7),
        (0x00F4, ord("o"), 0x02C6),
    ])
    cap_gap = measure([
        (0x00C1, ord("A"), 0x00B4),
        (0x00C9, ord("E"), 0x00B4),
        (0x0160, ord("S"), 0x02C7),
        (0x017D, ord("Z"), 0x02C7),
        (0x00D4, ord("O"), 0x02C6),
    ])
    default_low = round(0.055 * upm)
    default_cap = round(0.045 * upm)
    return (low_gap if low_gap is not None else default_low,
            cap_gap if cap_gap is not None else (low_gap if low_gap is not None else default_cap))


def repair_ttf_bytes(ttf_bytes: bytes, font_label: str = "") -> Tuple[bytes, int]:
    """Doplni chybajuce SK + CZ znaky (40/40) do TTF fontu ako kompozitne glyfy.

    Vrati (opravene_ttf_bytes, pocet_doplnenych_znakov).
    """
    if TTFont is None:
        raise RuntimeError("Chyba kniznica fontTools.")
    tt = TTFont(io.BytesIO(ttf_bytes))
    cmap = dict(tt.getBestCmap() or {})
    glyf = tt["glyf"]
    hmtx = tt["hmtx"]
    upm = int(tt["head"].unitsPerEm)

    # Zabezpec potrebne akcentove glyfy
    mark_glyphs: Dict[str, str] = {}
    if 0x00B4 in cmap:
        mark_glyphs["acute"] = cmap[0x00B4]
    elif 0x02CA in cmap:
        mark_glyphs["acute"] = cmap[0x02CA]

    mark_glyphs["caron"] = _ensure_caron_from_circumflex(tt, cmap)

    if 0x02DA in cmap:
        mark_glyphs["ring"] = cmap[0x02DA]
    elif 0x00B0 in cmap:
        mark_glyphs["ring"] = cmap[0x00B0]

    if 0x2019 in cmap:
        mark_glyphs["apos"] = cmap[0x2019]
    elif 0x0027 in cmap:
        mark_glyphs["apos"] = cmap[0x0027]

    if 0x02C6 in cmap:
        mark_glyphs["circumflex"] = cmap[0x02C6]
    if 0x00A8 in cmap:
        mark_glyphs["dieresis"] = cmap[0x00A8]

    low_gap, cap_gap = _calibrate_vertical_gap(tt, cmap, upm)
    side_gap = max(round(0.025 * upm), 16)
    added = 0
    max_new_ymax = -10**9

    def register_glyph(ch: str, new_g: "Glyph", adv_w: int, lsb: int) -> None:
        nonlocal added, max_new_ymax
        cp = ord(ch)
        gname = f"uni{cp:04X}.sk"
        while gname in glyf:
            gname += "_"
        glyf[gname] = new_g
        hmtx[gname] = (int(adv_w), int(lsb))
        cur_order = list(tt.getGlyphOrder())
        if gname not in cur_order:
            cur_order.append(gname)
            tt.setGlyphOrder(cur_order)
        glyf.glyphOrder = tt.getGlyphOrder()
        new_g.recalcBounds(glyf)
        if getattr(new_g, "yMax", 0) > max_new_ymax:
            max_new_ymax = int(new_g.yMax)
        for sub in tt["cmap"].tables:
            if sub.isUnicode() and sub.format in (4, 12):
                sub.cmap[cp] = gname
        cmap[cp] = gname
        added += 1

    for ch in ALL_SK_CZ_CHARS:
        cp = ord(ch)
        base_ch, kind = SYNTH_SPECS[ch]
        existing_ok = cp in cmap and glyf[cmap[cp]].numberOfContours != 0
        if existing_ok:
            gn = cmap[cp]
            suspicious_name = not gn.lower().startswith(base_ch.lower())
            broken_geosans_y = ("geosanslightnmsv3" in font_label.lower() and ch == "ý")
            if not suspicious_name and not broken_geosans_y:
                continue
        base_cp = ord(base_ch)
        if base_cp not in cmap:
            raise ValueError(f"Font {font_label} nema zakladny znak '{base_ch}' pre '{ch}'.")
        base_gname = cmap[base_cp]
        bx0, by0, bx1, by1 = _glyph_bbox(glyf, base_gname)
        base_adv, base_lsb = hmtx[base_gname]
        base_w = max(1, bx1 - bx0)
        is_upper = base_ch.isupper()
        vgap = cap_gap if is_upper else low_gap

        if kind in ("acute", "caron", "ring", "circumflex", "dieresis"):
            mname = mark_glyphs[kind]
            mx0, my0, mx1, my1 = _glyph_bbox(glyf, mname)
            base_cx = (bx0 + bx1) / 2.0
            mark_cx = (mx0 + mx1) / 2.0
            dx = round(base_cx - mark_cx)
            dy = round(by1 + vgap - my0)
            new_adv = base_adv
            new_lsb = base_lsb
        elif kind == "acute_L":
            mname = mark_glyphs["acute"]
            mx0, my0, mx1, my1 = _glyph_bbox(glyf, mname)
            stem_cx = bx0 + 0.28 * base_w
            mark_cx = (mx0 + mx1) / 2.0
            dx = round(stem_cx - mark_cx)
            dy = round(by1 + vgap - my0)
            new_adv = base_adv
            new_lsb = base_lsb
        elif kind == "apos_L":
            mname = mark_glyphs["apos"]
            mx0, my0, mx1, my1 = _glyph_bbox(glyf, mname)
            mark_h = my1 - my0
            # Vloz apostrof do horneho praveho vyrezu pismena L
            dx = round(bx0 + 0.48 * base_w - mx0)
            dy = round(by1 - 0.90 * mark_h - my0)
            placed_rx = dx + mx1
            rsb = max(round(0.03 * upm), base_adv - bx1)
            new_adv = max(base_adv, placed_rx + rsb)
            new_lsb = base_lsb
        elif kind == "apos_side":
            mname = mark_glyphs["apos"]
            mx0, my0, mx1, my1 = _glyph_bbox(glyf, mname)
            mark_h = my1 - my0
            # Vysoke 'd', 'l', 't' s apostrofom vpravo hore
            dx = round(bx1 + side_gap - mx0)
            dy = round(by1 - 0.85 * mark_h - my0)
            if base_ch == "t":
                # Pre 't' zarovnaj vrch apostrofu zhruba nad priecnu ciaru / hornu vysku
                dy = round(max(by1 - 0.65 * mark_h, 0.55 * by1) - my0)
            placed_rx = dx + mx1
            rsb = max(round(0.04 * upm), base_adv - bx1)
            new_adv = max(base_adv, placed_rx + rsb)
            new_lsb = base_lsb
        else:
            raise ValueError(f"Neznamy typ akcentu: {kind}")

        comp_glyph = Glyph()
        comp_glyph.numberOfContours = -1
        c1 = GlyphComponent()
        c1.glyphName = base_gname
        c1.x = 0
        c1.y = 0
        c1.flags = 0x0002 | 0x0004  # ARGS_ARE_XY_VALUES | ROUND_XY_TO_GRID
        c2 = GlyphComponent()
        c2.glyphName = mname
        c2.x = int(dx)
        c2.y = int(dy)
        c2.flags = 0x0002 | 0x0004
        comp_glyph.components = [c1, c2]
        register_glyph(ch, comp_glyph, new_adv, new_lsb)

    # Rozsir vertikalne metriky ak horne akcenty presahuju povodny ascent
    if added > 0 and max_new_ymax > -10**9:
        if "OS/2" in tt:
            if tt["OS/2"].usWinAscent < max_new_ymax:
                tt["OS/2"].usWinAscent = max_new_ymax
        if "hhea" in tt:
            if tt["hhea"].ascent < max_new_ymax:
                tt["hhea"].ascent = max_new_ymax

    out_buf = io.BytesIO()
    tt.save(out_buf)
    tt.close()
    return out_buf.getvalue(), added


def render_font_preview(
    font_entries: Sequence[Tuple[str, bytes]],
    out_png: pathlib.Path,
) -> None:
    """Vyrenderuje nahladovy obrazok fontov so vsetkymi SK+CZ znakmi."""
    if Image is None or ImageDraw is None or ImageFont is None:
        return
    width = 1480
    row_h = 108
    pad_top = 84
    height = pad_top + len(font_entries) * row_h + 24

    img = Image.new("RGB", (width, height), (18, 22, 30))
    draw = ImageDraw.Draw(img)

    ui_font_title = None
    ui_font_label = None
    for candidate in (r"C:\Windows\Fonts\arial.ttf", "arial.ttf"):
        try:
            ui_font_title = ImageFont.truetype(candidate, 24)
            ui_font_label = ImageFont.truetype(candidate, 16)
            break
        except Exception:
            pass
    if ui_font_title is None and font_entries:
        try:
            ui_font_title = ImageFont.truetype(io.BytesIO(font_entries[0][1]), 24)
            ui_font_label = ImageFont.truetype(io.BytesIO(font_entries[0][1]), 16)
        except Exception:
            pass
    if ui_font_title is None or ui_font_label is None:
        ui_font_title = ImageFont.load_default()
        ui_font_label = ImageFont.load_default()

    draw.text(
        (28, 20),
        "No Man's Sky - Slovenske a ceske fonty (40/40 SK+CZ) | Autor: Flego",
        fill=(110, 215, 255),
        font=ui_font_title,
    )
    draw.text(
        (28, 52),
        "Kontrola diakritiky: aacdeillnoorstuyz | d/D l/L r/R t/T c/C s/S z/Z | CZ: e/E r/R u/U",
        fill=(155, 168, 190),
        font=ui_font_label,
    )

    sample_1 = "áäčďéíĺľňóôŕšťúýž ÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ  |  ěĚřŘůŮ"
    sample_2 = "Kŕdeľ ďatľov učí koňa žrať kôru — Ľúbostný príbeh z hviezd (Ďakujem!)"

    y = pad_top
    for label, ttf_bytes in font_entries:
        draw.rectangle([(20, y), (width - 20, y + row_h - 10)], fill=(27, 33, 45), outline=(48, 58, 76))
        draw.text((34, y + 8), label, fill=(255, 200, 95), font=ui_font_label)
        try:
            fnt = ImageFont.truetype(io.BytesIO(ttf_bytes), 24)
            draw.text((34, y + 32), sample_1, fill=(240, 244, 250), font=fnt)
            draw.text((34, y + 64), sample_2, fill=(180, 225, 195), font=fnt)
        except Exception as exc:
            draw.text((34, y + 40), f"[Nahlad zlyhal: {exc}]", fill=(255, 110, 110), font=ui_font_label)
        y += row_h

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)


# ---------------------------------------------------------------------------
# Zalohy a pomocnici na cesty
# ---------------------------------------------------------------------------

def get_pcbanks_dir(game_dir: pathlib.Path) -> pathlib.Path:
    pcbanks = game_dir / "GAMEDATA" / "PCBANKS"
    if not pcbanks.is_dir():
        raise FileNotFoundError(
            f"Nenajdeny priecinok PCBANKS: {pcbanks}. Spustite nastroj z hlavneho priecinka hry."
        )
    return pcbanks


def ensure_backups(game_dir: pathlib.Path, out_dir: pathlib.Path) -> pathlib.Path:
    pcbanks = get_pcbanks_dir(game_dir)
    backup_dir = out_dir / "PREKLAD_DATA" / "backup_pcbanks"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for name in BACKUP_FILES:
        src = pcbanks / name
        dst = backup_dir / name
        if not dst.exists():
            if not src.exists():
                raise FileNotFoundError(f"Chyba zdrojovy subor hry pre zalohu: {src}")
            print(f"[ZALOHA] Ukladam original {name} -> {dst}")
            shutil.copy2(src, dst)
    return backup_dir


def restore_originals(game_dir: pathlib.Path, out_dir: pathlib.Path) -> None:
    pcbanks = get_pcbanks_dir(game_dir)
    backup_dir = out_dir / "PREKLAD_DATA" / "backup_pcbanks"
    if not backup_dir.is_dir():
        raise FileNotFoundError(f"Nenajdeny priecinok so zalohami: {backup_dir}")
    for name in BACKUP_FILES:
        src = backup_dir / name
        dst = pcbanks / name
        if not src.exists():
            raise FileNotFoundError(f"V zalohe chyba subor: {src}")
        ensure_writable(dst)
        shutil.copy2(src, dst)
        print(f"[OBNOVA] Obnoveny original: {dst}")
    print("\n[OK] Vsetky povodne subory hry boli uspesne obnovene.")


# ---------------------------------------------------------------------------
# Faza 1: Extrakcia + kontrola fontov
# ---------------------------------------------------------------------------

def run_font_check_and_preview(backup_dir: pathlib.Path, out_dir: pathlib.Path) -> List[FontAuditItem]:
    fonts_pak_path = backup_dir / "NMSARC.fonts.pak"
    with HgpakArchive(fonts_pak_path) as fpak:
        audit = audit_fonts(fpak)
        print("\n=== KONTROLA FONTOV (SK 34 + CZ 6 znakov) ===")
        for item in audit:
            status = "OK (40/40)" if not (item.missing_sk or item.missing_cz) else (
                f"CHYBA SK({len(item.missing_sk)}): {item.missing_sk or '-'} | "
                f"CZ({len(item.missing_cz)}): {item.missing_cz or '-'}"
            )
            tag = "[OPRAVI SA]" if item.needs_repair else "[OK/INFO]  "
            print(f"  {tag} {item.path:44s} ({item.family_name}) -> {status}")

        preview_samples: List[Tuple[str, bytes]] = []
        for fname in ("fonts/game/gamefont.ttf", "fonts/game/gamefont2.ttf"):
            if fname in fpak.name_to_idx:
                preview_samples.append((f"{fname} (Original - uz 40/40 OK)", fpak.read_file(fname)))
        for fname in FONTS_TO_REPAIR:
            if fname in fpak.name_to_idx:
                repaired, added = repair_ttf_bytes(fpak.read_file(fname), fname)
                preview_samples.append((f"{fname} (Opraveny +{added} znakov -> 40/40)", repaired))

    preview_path = out_dir / "PREKLAD_DATA" / "font_preview_sk.png"
    render_font_preview(preview_samples, preview_path)
    if preview_path.exists():
        print(f"[FONT] Vygenerovany nahlad opravenych fontov: {preview_path}")
    return audit


def run_extract(game_dir: pathlib.Path, out_dir: pathlib.Path) -> None:
    t0 = time.perf_counter()
    backup_dir = ensure_backups(game_dir, out_dir)
    audit = run_font_check_and_preview(backup_dir, out_dir)

    meta_pak_path = backup_dir / "NMSARC.MetadataEtc.pak"
    unique_lines: List[str] = []
    seen: set[str] = set()
    total_entries = 0
    translatable_entries = 0
    file_stats: List[Dict[str, object]] = []

    print("\n=== EXTRAKCIA TEXTOV Z NMSARC.MetadataEtc.pak ===")
    with HgpakArchive(meta_pak_path) as mpak:
        for fn in GB_LOC_FILES:
            raw = mpak.read_file(fn)
            parsed = parse_loc_mbin(raw)
            f_trans = 0
            f_new = 0
            for entry in parsed.entries:
                total_entries += 1
                txt = entry.slots[parsed.active_slot].text
                if txt is None or not is_translatable(txt):
                    continue
                translatable_entries += 1
                f_trans += 1
                enc = encode_line(txt)
                if enc not in seen:
                    seen.add(enc)
                    unique_lines.append(enc)
                    f_new += 1
            file_stats.append({
                "file": fn,
                "entries": len(parsed.entries),
                "translatable": f_trans,
                "new_unique": f_new,
            })
            print(f"  {fn:36s} | zaznamov={len(parsed.entries):5d} | prelozitelnych={f_trans:5d} | novych={f_new:5d}")

    out_text = "\n".join(unique_lines) + "\n"
    orig_path = out_dir / "ORIGINAL.TXT"
    trans_path = out_dir / "PREKLAD.TXT"
    write_atomic_text(orig_path, out_text)
    write_atomic_text(trans_path, out_text)

    report_path = out_dir / "PREKLAD_DATA" / "extract_report.json"
    report = {
        "tool_author": "Flego",
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "total_entries": total_entries,
        "translatable_entries": translatable_entries,
        "unique_lines": len(unique_lines),
        "files": file_stats,
        "fonts_needing_repair": [a.path for a in audit if a.needs_repair],
    }
    write_atomic_text(report_path, json.dumps(report, ensure_ascii=False, indent=2))

    dt = time.perf_counter() - t0
    print(f"\n[OK] Extrakcia dokoncena za {dt:.2f} s.")
    print(f"     Celkom zaznamov:       {total_entries}")
    print(f"     Prelozitelnych:        {translatable_entries}")
    print(f"     Unikatnych riadkov:    {len(unique_lines)}")
    print(f"     Vytvorene subory:      {orig_path}")
    print(f"                            {trans_path}")
    print("\nDalsi krok: Prelozte subor PREKLAD.TXT (kodovanie UTF-8, nemenit pocet riadkov),")
    print("           a nasledne spustite nastroj znova pre import a vytvorenie komunitneho balicka.")


# ---------------------------------------------------------------------------
# Faza 2: Import + oprava fontov + BankSignatures + komunitne balicky
# ---------------------------------------------------------------------------

def _build_community_texts(
    unique_count: int,
    translated_count: int,
    repaired_fonts_count: int,
) -> Tuple[str, str, str, str]:
    now_str = datetime.datetime.now().strftime("%d.%m.%Y")
    install_bat = f"""@echo off
chcp 65001 >nul
setlocal EnableExtensions
title No Man's Sky - Instalacia slovenciny (Autor nastroja: Flego)

set "ROOT=%~dp0"
if exist "%ROOT%GAMEDATA\\PCBANKS\\NMSARC.MetadataEtc.pak" goto :found_game
echo [CHYBA] Tieto subory musite rozbalit priamo do hlavneho priecinka hry No Man's Sky
echo         (tam, kde sa nachadza priecinok GAMEDATA a Binaries).
pause
exit /b 1

:found_game
if not exist "%~dp0PCBANKS_PREKLAD\\NMSARC.MetadataEtc.pak" (
    echo [CHYBA] Chybaju subory prekladu v priecinku PCBANKS_PREKLAD.
    pause
    exit /b 1
)

if not exist "%ROOT%_ZALOHA_ORIGINAL_SK" (
    mkdir "%ROOT%_ZALOHA_ORIGINAL_SK"
    echo [1/3] Zalohujem povodne subory hry do _ZALOHA_ORIGINAL_SK ...
    copy /Y "%ROOT%GAMEDATA\\PCBANKS\\NMSARC.MetadataEtc.pak" "%ROOT%_ZALOHA_ORIGINAL_SK\\" >nul
    copy /Y "%ROOT%GAMEDATA\\PCBANKS\\NMSARC.fonts.pak" "%ROOT%_ZALOHA_ORIGINAL_SK\\" >nul
    copy /Y "%ROOT%GAMEDATA\\PCBANKS\\BankSignatures.bin" "%ROOT%_ZALOHA_ORIGINAL_SK\\" >nul
) else (
    echo [1/3] Zaloha originalnych suborov uz existuje, ponechavam povodnu.
)

echo [2/3] Kopirujem slovensky preklad a opravene SK fonty do GAMEDATA\\PCBANKS ...
copy /Y "%~dp0PCBANKS_PREKLAD\\NMSARC.MetadataEtc.pak" "%ROOT%GAMEDATA\\PCBANKS\\" >nul
copy /Y "%~dp0PCBANKS_PREKLAD\\NMSARC.fonts.pak" "%ROOT%GAMEDATA\\PCBANKS\\" >nul
copy /Y "%~dp0PCBANKS_PREKLAD\\BankSignatures.bin" "%ROOT%GAMEDATA\\PCBANKS\\" >nul

echo [3/3] Hotovo! Preklad ({translated_count}/{unique_count} retazcov, {repaired_fonts_count} opravenych fontov) je aktivny.
echo       Autor lokalizacneho nastroja: Flego
echo       V hre majte nastavenu anglictinu (English / US English).
echo       Ak chcete preklad odstranit, spustite ODINSTALACIA_SK.bat.
pause
"""

    uninstall_bat = """@echo off
chcp 65001 >nul
setlocal EnableExtensions
title No Man's Sky - Odinstalacia slovenciny

set "ROOT=%~dp0"
if not exist "%ROOT%_ZALOHA_ORIGINAL_SK\\NMSARC.MetadataEtc.pak" (
    echo [CHYBA] Nenajdena zaloha v priecinku _ZALOHA_ORIGINAL_SK.
    echo         Použite Steam/GOG overenie integrity suborov hry.
    pause
    exit /b 1
)

echo Obnovujem povodne herne subory zo zalohy ...
copy /Y "%ROOT%_ZALOHA_ORIGINAL_SK\\NMSARC.MetadataEtc.pak" "%ROOT%GAMEDATA\\PCBANKS\\" >nul
copy /Y "%ROOT%_ZALOHA_ORIGINAL_SK\\NMSARC.fonts.pak" "%ROOT%GAMEDATA\\PCBANKS\\" >nul
copy /Y "%ROOT%_ZALOHA_ORIGINAL_SK\\BankSignatures.bin" "%ROOT%GAMEDATA\\PCBANKS\\" >nul

echo [OK] Slovensky preklad bol odinstalovany a hra je v povodnom stave.
pause
"""

    readme_main = f"""No Man's Sky - Slovensky preklad (Komunitny balicek)
Autor lokalizacneho nastroja: Flego
Datum vytvorenia: {now_str}
Stav prekladu: {translated_count} / {unique_count} unikatnych textov
Fonty: {repaired_fonts_count} fontov doplnenych o kompletnu slovensku a cesku diakritiku (40/40)

========================================================================
INSTALACIA (1 klik, bez potreby Pythonu ani inych nastrojov):
========================================================================
1. Rozbalte cely obsah tohto ZIP archivu do hlavneho priecinka hry
   No Man's Sky (vedla priecinkov GAMEDATA a Binaries).
2. Spustite subor INSTALACIA_SK.bat.
   - Skript automaticky vytvori zalohu originalnych suborov v
     _ZALOHA_ORIGINAL_SK\\ a nakopiruje preklad + aktualizovany
     BankSignatures.bin (bez varovnej obrazovky pri starte hry).
3. Spustite hru (jazyk hry ponechajte nastaveny na English).

ODINSTALACIA:
- Spustite ODINSTALACIA_SK.bat (obnovi originalne subory zo zalohy).
"""

    readme_mod = f"""No Man's Sky - Slovensky preklad (MOD verzia pre GAMEDATA\\MODS)
Autor lokalizacneho nastroja: Flego
Datum vytvorenia: {now_str}
Stav prekladu: {translated_count} / {unique_count} unikatnych textov

INSTALACIA:
1. Skopirujte priecinok 'NoMansSky_SK_Preklad' z tohto ZIP archivu do:
   ...\\No Man's Sky\\GAMEDATA\\MODS\\NoMansSky_SK_Preklad
2. Uistite sa, ze v ...\\No Man's Sky\\Binaries\\SETTINGS\\GCMODSETTINGS.MXML
   nie je DisableAllMods nastavene na "true".
3. Spustite hru (jazyk hry: English / US English).
"""
    return install_bat, uninstall_bat, readme_main, readme_mod


def run_import(game_dir: pathlib.Path, out_dir: pathlib.Path) -> None:
    t0 = time.perf_counter()
    orig_path = out_dir / "ORIGINAL.TXT"
    trans_path = out_dir / "PREKLAD.TXT"
    if not orig_path.exists() or not trans_path.exists():
        raise FileNotFoundError(
            f"Pre import musia existovat oba subory: {orig_path} a {trans_path}"
        )

    backup_dir = ensure_backups(game_dir, out_dir)

    orig_lines = [ln.rstrip("\r\n") for ln in orig_path.read_text(encoding="utf-8-sig").splitlines()]
    trans_lines = [ln.rstrip("\r\n") for ln in trans_path.read_text(encoding="utf-8-sig").splitlines()]

    while len(orig_lines) > 0 and len(trans_lines) > len(orig_lines) and trans_lines[-1] == "":
        trans_lines.pop()

    if len(orig_lines) != len(trans_lines):
        raise ValueError(
            f"Pocet riadkov nesedi! ORIGINAL.TXT={len(orig_lines)}, PREKLAD.TXT={len(trans_lines)}.\n"
            "Pocas prekladu sa nesmu pridavat ani mazat riadky (nove riadky piste ako \\n)."
        )

    trans_map: Dict[str, str] = {}
    translated_count = 0
    qa_warnings: List[str] = []

    for idx, (o_ln, t_ln) in enumerate(zip(orig_lines, trans_lines), start=1):
        trans_map[o_ln] = t_ln
        if t_ln != o_ln:
            translated_count += 1
            o_toks = sorted(QA_TOKEN_RE.findall(o_ln))
            t_toks = sorted(QA_TOKEN_RE.findall(t_ln))
            if o_toks != t_toks:
                qa_warnings.append(
                    f"Riadok {idx}: zmenene herne tagy/premenne {o_toks} -> {t_toks}"
                )

    print(f"\n=== IMPORT PREKLADU ({translated_count}/{len(orig_lines)} prelozenych riadkov) ===")
    if qa_warnings:
        qa_path = out_dir / "PREKLAD_DATA" / "qa_warnings.txt"
        write_atomic_text(qa_path, "\n".join(qa_warnings) + "\n")
        print(f"[VAROVANIE] Najdenych {len(qa_warnings)} riadkov so zmenenymi <TAG>/%VAR% znackami (ulozene v {qa_path}):")
        for w in qa_warnings[:10]:
            print(f"  {w}")
        if len(qa_warnings) > 10:
            print(f"  ... a dalsich {len(qa_warnings) - 10} varovani.")

    # Cielovy priecinok PCBANKS: ak je out_dir == game_dir, zapis priamo do hry; inak do out_dir/GAMEDATA/PCBANKS
    target_pcbanks = (
        get_pcbanks_dir(game_dir)
        if out_dir.resolve() == game_dir.resolve()
        else (out_dir / "GAMEDATA" / "PCBANKS")
    )
    target_pcbanks.mkdir(parents=True, exist_ok=True)

    # 1. Rekompilacia vsetkych 18 anglickych MBIN suborov (GB slot 2 + US slot 16)
    mbin_replacements: Dict[str, bytes] = {}
    replaced_gb = 0
    replaced_us = 0

    with HgpakArchive(backup_dir / "NMSARC.MetadataEtc.pak") as mpak:
        for base in ENGLISH_BASES:
            gb_name = f"language/{base}_english.mbin"
            us_name = f"language/{base}_usenglish.mbin"
            gb_parsed = parse_loc_mbin(mpak.read_file(gb_name))
            us_parsed = parse_loc_mbin(mpak.read_file(us_name))

            if len(gb_parsed.entries) != len(us_parsed.entries):
                raise RuntimeError(f"Nesuhlasi pocet zaznamov GB vs US v {base}")

            gb_updates: Dict[int, str] = {}
            us_updates: Dict[int, str] = {}
            for i, gb_entry in enumerate(gb_parsed.entries):
                gb_txt = gb_entry.slots[gb_parsed.active_slot].text
                if gb_txt is None or not is_translatable(gb_txt):
                    continue
                enc_orig = encode_line(gb_txt)
                enc_trans = trans_map.get(enc_orig)
                if enc_trans is not None and enc_trans != enc_orig:
                    dec_trans = decode_line(enc_trans)
                    gb_updates[i] = dec_trans
                    us_updates[i] = dec_trans

            replaced_gb += len(gb_updates)
            replaced_us += len(us_updates)
            mbin_replacements[gb_name] = rebuild_loc_mbin(gb_parsed, gb_updates, gb_parsed.active_slot)
            mbin_replacements[us_name] = rebuild_loc_mbin(us_parsed, us_updates, us_parsed.active_slot)
            print(f"  [MBIN] {base:12s} | nahradenych GB={len(gb_updates):5d}, US={len(us_updates):5d}")

    # 2. Oprava 5 TTF fontov + nahlad + zabalenie NMSARC.fonts.pak
    font_replacements: Dict[str, bytes] = {}
    preview_samples: List[Tuple[str, bytes]] = []
    with HgpakArchive(backup_dir / "NMSARC.fonts.pak") as fpak:
        for fname in ("fonts/game/gamefont.ttf", "fonts/game/gamefont2.ttf"):
            if fname in fpak.name_to_idx:
                preview_samples.append((f"{fname} (Original - 40/40 OK)", fpak.read_file(fname)))
        for fname in FONTS_TO_REPAIR:
            if fname in fpak.name_to_idx:
                repaired, added = repair_ttf_bytes(fpak.read_file(fname), fname)
                font_replacements[fname] = repaired
                preview_samples.append((f"{fname} (Opraveny +{added} znakov -> 40/40)", repaired))
                print(f"  [FONT] {fname:44s} -> doplnenych {added} SK+CZ znakov (40/40)")

    render_font_preview(preview_samples, out_dir / "PREKLAD_DATA" / "font_preview_sk.png")

    print("\n[HGPAK] Balim NMSARC.fonts.pak ...")
    dst_fonts_pak = target_pcbanks / "NMSARC.fonts.pak"
    fonts_pak_size = rebuild_hgpak(backup_dir / "NMSARC.fonts.pak", dst_fonts_pak, font_replacements)
    print(f"[OK]    {dst_fonts_pak} ({fonts_pak_size / (1024 * 1024):.2f} MB)")

    print("[HGPAK] Balim NMSARC.MetadataEtc.pak ...")
    dst_meta_pak = target_pcbanks / "NMSARC.MetadataEtc.pak"
    meta_pak_size = rebuild_hgpak(backup_dir / "NMSARC.MetadataEtc.pak", dst_meta_pak, mbin_replacements)
    print(f"[OK]    {dst_meta_pak} ({meta_pak_size / (1024 * 1024):.2f} MB)")

    # 3. Aktualizacia BankSignatures.bin
    orig_sig = (backup_dir / "BankSignatures.bin").read_bytes()
    new_sig = update_bank_signatures(
        orig_sig,
        {
            "NMSARC.METADATAETC.PAK": meta_pak_size,
            "NMSARC.FONTS.PAK": fonts_pak_size,
        },
    )
    dst_sig = target_pcbanks / "BankSignatures.bin"
    write_atomic_bytes(dst_sig, new_sig)
    print(f"[OK]    Aktualizovany {dst_sig}")

    # 4. Vytvorenie komunitnych balickov v DIST/
    dist_dir = out_dir / "DIST"
    dist_dir.mkdir(parents=True, exist_ok=True)
    install_bat, uninstall_bat, readme_main, readme_mod = _build_community_texts(
        len(orig_lines), translated_count, len(font_replacements)
    )

    main_zip_path = dist_dir / "NoMansSky_SK_Preklad.zip"
    with zipfile.ZipFile(main_zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as dzf:
        dzf.write(dst_meta_pak, arcname="PCBANKS_PREKLAD/NMSARC.MetadataEtc.pak")
        dzf.write(dst_fonts_pak, arcname="PCBANKS_PREKLAD/NMSARC.fonts.pak")
        dzf.write(dst_sig, arcname="PCBANKS_PREKLAD/BankSignatures.bin")
        dzf.writestr("INSTALACIA_SK.bat", install_bat.replace("\n", "\r\n").encode("utf-8"))
        dzf.writestr("ODINSTALACIA_SK.bat", uninstall_bat.replace("\n", "\r\n").encode("utf-8"))
        dzf.writestr("PRECITAJ_MA_SK.txt", readme_main.replace("\n", "\r\n").encode("utf-8"))

    mod_zip_path = dist_dir / "NoMansSky_SK_Preklad_MOD.zip"
    with zipfile.ZipFile(mod_zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as mzf:
        for rel_name, blob in mbin_replacements.items():
            # NMS mod system pouziva velke pismena pre LANGUAGE/*.MBIN
            mzf.writestr(f"NoMansSky_SK_Preklad/{rel_name.upper()}", blob)
        for rel_name, blob in font_replacements.items():
            mzf.writestr(f"NoMansSky_SK_Preklad/{rel_name.upper()}", blob)
        mzf.writestr("PRECITAJ_MA_MOD_SK.txt", readme_mod.replace("\n", "\r\n").encode("utf-8"))

    dt = time.perf_counter() - t0
    print(f"\n[OK] Import a balenie dokoncene za {dt:.2f} s.")
    print(f"     Nahradenych vyskytov: GB={replaced_gb}, US={replaced_us}")
    print(f"     Balicek PCBANKS:      {main_zip_path} ({main_zip_path.stat().st_size / (1024 * 1024):.2f} MB)")
    print(f"     Balicek MODS:         {mod_zip_path} ({mod_zip_path.stat().st_size / (1024 * 1024):.2f} MB)")


# ---------------------------------------------------------------------------
# Self-Test (nedestruktivne overenie vsetkych formatov)
# ---------------------------------------------------------------------------

def run_self_test(game_dir: pathlib.Path) -> None:
    pcbanks = get_pcbanks_dir(game_dir)
    print("\n=== SELF-TEST BINARNYCH FORMATOV ===")

    # 1. BankSignatures.bin round-trip
    sig_raw = (pcbanks / "BankSignatures.bin").read_bytes()
    csv_text = decode_bank_signatures(sig_raw)
    re_enc = update_bank_signatures(sig_raw, {})
    assert re_enc == sig_raw, "BankSignatures XXTEA round-trip zlyhal!"
    print(f"[PASS] BankSignatures.bin XXTEA round-trip ({len(csv_text.splitlines())} riadkov)")

    # 2. Vsetkych 18 English MBIN files exact round-trip
    with HgpakArchive(pcbanks / "NMSARC.MetadataEtc.pak") as mpak:
        for fn in GB_LOC_FILES + US_LOC_FILES:
            raw = mpak.read_file(fn)
            parsed = parse_loc_mbin(raw)
            rebuilt = rebuild_loc_mbin(parsed, {}, parsed.active_slot)
            if rebuilt != raw:
                raise AssertionError(f"MBIN round-trip zlyhal pre {fn}")
    print(f"[PASS] 18/18 anglickych .MBIN suborov (presna byte-for-byte zhoda)")

    # 3. HGPAK v2 pack/read round-trip na NMSARC.fonts.pak
    with tempfile.TemporaryDirectory(prefix="nms_selftest_") as td:
        td_path = pathlib.Path(td)
        test_pak = td_path / "test_fonts.pak"
        src_fonts_pak = pcbanks / "NMSARC.fonts.pak"
        rebuild_hgpak(src_fonts_pak, test_pak, {})

        with HgpakArchive(src_fonts_pak) as orig_fp, HgpakArchive(test_pak) as new_fp:
            assert orig_fp.filenames == new_fp.filenames, "Zoznam suborov v HGPAK nesedi!"
            for fn in orig_fp.filenames:
                h1 = hashlib.sha256(orig_fp.read_file(fn)).digest()
                h2 = hashlib.sha256(new_fp.read_file(fn)).digest()
                if h1 != h2:
                    raise AssertionError(f"HGPAK hash nesedi pre {fn}")
        print(f"[PASS] HGPAK v2 pack/read SHA-256 zhoda ({len(orig_fp.filenames)}/33 suborov)")

    # 4. Oprava vsetkych 5 TTF fontov na 40/40 SK+CZ znakov
    with HgpakArchive(pcbanks / "NMSARC.fonts.pak") as fpak:
        for fn in FONTS_TO_REPAIR:
            repaired, added = repair_ttf_bytes(fpak.read_file(fn), fn)
            tt = TTFont(io.BytesIO(repaired))
            cmap = tt.getBestCmap() or {}
            glyf = tt["glyf"]
            missing = [
                c for c in ALL_SK_CZ_CHARS
                if ord(c) not in cmap or glyf[cmap[ord(c)]].numberOfContours == 0
            ]
            tt.close()
            if missing:
                raise AssertionError(f"Font {fn} stale nema znaky: {''.join(missing)}")
            print(f"[PASS] Font {fn:44s} (+{added:2d} -> 40/40 SK+CZ OK)")

    print("\n[OK] Vsetky self-testy presli na 100%.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def get_app_dir() -> pathlib.Path:
    """Vrati priecinok, v ktorom sa nachadza .exe (PyInstaller) alebo .py skript."""
    if getattr(sys, "frozen", False):
        return pathlib.Path(sys.executable).resolve().parent
    return pathlib.Path(__file__).resolve().parent


def setup_windows_console() -> None:
    """Nastavi UTF-8 konzolu a titulok okna vo Windows."""
    if os.name == "nt":
        try:
            k32 = ctypes.windll.kernel32
            k32.SetConsoleOutputCP(65001)
            k32.SetConsoleCP(65001)
            k32.SetConsoleTitleW("No Man's Sky - TEXT TOOL | Autor: Flego")
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def maybe_pause(no_pause: bool = False) -> None:
    """Pozastavi okno po dokonceni pri spusteni samostatneho .exe dvojklikom."""
    if getattr(sys, "frozen", False) and not no_pause:
        try:
            if sys.stdin is not None and sys.stdin.isatty():
                print("\nStlacte Enter pre ukoncenie...", flush=True)
                input()
        except (EOFError, KeyboardInterrupt):
            pass


def main() -> int:
    setup_windows_console()

    default_dir = get_app_dir()
    parser = argparse.ArgumentParser(
        description="No Man's Sky - Slovensky lokalizacny nastroj | Autor: Flego"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--extract", action="store_true", help="Vynutit extrakciu ORIGINAL.TXT a PREKLAD.TXT")
    mode.add_argument("--import", dest="do_import", action="store_true", help="Vynutit import PREKLAD.TXT a vytvorenie balickov")
    mode.add_argument("--check-fonts", action="store_true", help="Skontrolovat slovenske znaky vo fontoch a vygenerovat nahlad")
    mode.add_argument("--restore", action="store_true", help="Obnovit povodne subory hry zo zalohy")
    mode.add_argument("--self-test", action="store_true", help="Spustit nedestruktivny test binarnych formatov a fontov")
    parser.add_argument("--game-dir", type=pathlib.Path, default=default_dir, help="Priecinok hry No Man's Sky")
    parser.add_argument("--out-dir", type=pathlib.Path, default=None, help="Pracovny/vystupny priecinok (predvolene priecinok hry)")
    parser.add_argument("--no-pause", action="store_true", help="Nepozastavovat konzolove okno po dokonceni")
    args = parser.parse_args()

    game_dir = args.game_dir.resolve()
    out_dir = (args.out_dir or game_dir).resolve()

    print("=================================================================")
    print("  No Man's Sky - Slovensky lokalizacny nastroj (TEXT TOOL)")
    print("  Autor nastroja: Flego")
    print("=================================================================")
    print(f"Priecinok hry:      {game_dir}")
    if out_dir != game_dir:
        print(f"Vystupny priecinok: {out_dir}")

    if args.self_test:
        run_self_test(game_dir)
        return 0

    if args.restore:
        restore_originals(game_dir, out_dir)
        return 0

    if args.check_fonts:
        backup_dir = ensure_backups(game_dir, out_dir)
        run_font_check_and_preview(backup_dir, out_dir)
        return 0

    if args.extract:
        run_extract(game_dir, out_dir)
        return 0

    if args.do_import:
        run_import(game_dir, out_dir)
        return 0

    # Automaticky dvojfazovy rezim:
    orig_exists = (out_dir / "ORIGINAL.TXT").exists()
    trans_exists = (out_dir / "PREKLAD.TXT").exists()
    if orig_exists and trans_exists:
        print("[REZIM 2] Najdene ORIGINAL.TXT aj PREKLAD.TXT -> Import prekladu, oprava fontov a tvorba balickov...")
        run_import(game_dir, out_dir)
    else:
        print("[REZIM 1] ORIGINAL.TXT alebo PREKLAD.TXT chyba -> Prve spustenie (Zaloha, kontrola fontov, extrakcia)...")
        run_extract(game_dir, out_dir)
    return 0


if __name__ == "__main__":
    _no_pause = "--no-pause" in sys.argv
    try:
        _rc = main()
        maybe_pause(_no_pause)
        sys.exit(_rc)
    except Exception as exc:
        msg = str(exc) or type(exc).__name__
        print(f"\n[CHYBA] {msg}", file=sys.stderr)
        maybe_pause(_no_pause)
        sys.exit(1)
