#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wbtool.py —— Shadowverse: Worlds Beyond  资源包（Persistent/dat）还原工具
=========================================================================
目标：把被改造过的 UnityFS AssetBundle 还原成 AssetRipper 能直接解析的标准 bundle。

已知格式结论（见 分析报告.md 的证据链）：
  1. 文件是标准 UnityFS v8 FileStream bundle，header + blocksInfo 完全明文；
  2. 绝对偏移 [0x00, 0x100) 为明文，[0x100, EOF) 被流式 XOR；
  3. keystream 结构（与 wbunpacker 的 AssetBundleDecryptor 一致）：
         ks[i] = base[i >> 3] ^ key[i & 7]
     其中 i = 绝对文件偏移 % (8*len(base))，key 是每个资源的 i64 密钥
     （来自 CDN manifest 的 ManifestAsset.key 字段），base 是全局基础密钥；
  4. dat 文件名 == manifest 的 hash 字段（26 字符 base32），可靠映射。

用法
----
  # 1) 盘点 + 结构检查（不需要密钥，随时可跑）
  python wbtool.py scan  --dat-dir "<...>/Persistent/dat"

  # 2) 自检（验证 keystream/边界实现与 wbunpacker 一致）
  python wbtool.py selftest

  # 3) 校验一组 base 密钥是否可用（拿几个包做 LZ4 全块校验）
  python wbtool.py verify --dat-dir "<...>/Persistent/dat" --base <base64|hex>

  # 4) 批量还原（产出可直接喂给 AssetRipper 的目录）
  python wbtool.py decrypt --dat-dir "<...>/Persistent/dat" --base <...> --out ./restored

  # 5) 从运行中的游戏进程里抓取 base（需要管理员 + 游戏已加载资源）
  python wbtool.py keygrab --dat-dir "<...>/Persistent/dat"
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import struct
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed

try:
    import lz4.block as lz4b
except ImportError:
    lz4b = None

HEADER_SKIP = 0x100
MAGIC = b'UnityFS\x00'


# ---------------------------------------------------------------- 基础结构
class Reader:
    __slots__ = ('d', 'p')

    def __init__(self, d: bytes):
        self.d = d
        self.p = 0

    def u32(self):
        v = struct.unpack_from('>I', self.d, self.p)[0]
        self.p += 4
        return v

    def i32(self):
        v = struct.unpack_from('>i', self.d, self.p)[0]
        self.p += 4
        return v

    def i64(self):
        v = struct.unpack_from('>q', self.d, self.p)[0]
        self.p += 8
        return v

    def u16(self):
        v = struct.unpack_from('>H', self.d, self.p)[0]
        self.p += 2
        return v

    def raw(self, n):
        v = self.d[self.p:self.p + n]
        self.p += n
        return v

    def cstr(self):
        e = self.d.index(b'\x00', self.p)
        s = self.d[self.p:e].decode('utf-8', 'replace')
        self.p = e + 1
        return s

    def align(self, n=16):
        while self.p % n:
            self.p += 1


def lz4_dec(buf: bytes, out_size: int):
    """Unity bundle 内是 LZ4 block 格式（无 frame 头）。兼容带/不带 4 字节长度前缀的实现。"""
    if lz4b is None:
        raise RuntimeError('需要 pip install lz4')
    for cand in (buf, buf[4:], buf[:-4]):
        if not cand:
            continue
        try:
            out = lz4b.decompress(cand, uncompressed_size=out_size)
            if len(out) == out_size:
                return out
        except Exception:
            pass
    raise ValueError('LZ4 解压失败')


def parse_bundle(path: str, read_data: bool = False, base: bytes = None,
                 key: int = None):
    """解析 UnityFS 结构。返回 dict；失败抛异常。

    注意 blocksInfo 可能跨越 0x100 加密边界（ci 较大时），
    此时 [0x100, bi_off+ci) 这一段也是密文，必须先解再 LZ4。
    传入 base+key 才会做这一步；不传则只能处理 blocksInfo 全在明文区的包。
    """
    with open(path, 'rb') as f:
        head = f.read(0x10000)
        if not head.startswith(MAGIC):
            raise ValueError('不是 UnityFS')
        r = Reader(head)
        r.p = 8
        version = r.u32()
        unity_ver = r.cstr()
        unity_rev = r.cstr()
        size = r.i64() if version >= 7 else r.u32()
        ci = r.u32()
        ui = r.u32()
        flags = r.u32()
        if flags & 0x200:
            r.align(16)
        bi_off = r.p
        if flags & 0x80:
            f.seek(0, 2)
            bi_off = f.tell() - ci
        f.seek(bi_off)
        comp = f.read(ci)
        bi_cross = (bi_off + ci > HEADER_SKIP and bi_off < HEADER_SKIP)
        if bi_cross and base is not None and key is not None:
            comp = decrypt_range(comp, base, key, bi_off, len(comp))
        ct = flags & 0x3F
        if ct == 0:
            bi = comp
        elif ct in (2, 3):
            try:
                bi = lz4_dec(comp, ui)
            except ValueError:
                if bi_cross and (base is None or key is None):
                    raise ValueError('blocksInfo 跨越 0x100 加密边界，需要 base+key 才能解')
                raise
        else:
            raise ValueError(f'不支持的 blocksInfo 压缩类型 {ct}')

        br = Reader(bi)
        br.raw(16)
        nblk = br.i32()
        blocks = []
        for _ in range(nblk):
            u = br.u32()
            c = br.u32()
            fl = br.u16() if version >= 7 else br.u32()
            blocks.append((u, c, fl))
        nnode = br.i32()
        nodes = []
        for _ in range(nnode):
            off = br.i64()
            sz = br.i64()
            fl = br.u32()
            nodes.append((off, sz, fl, br.cstr()))
        data_start = bi_off + ci
        data_start = (data_start + 15) & ~15

    info = {
        'path': path, 'version': version, 'unity_version': unity_ver,
        'unity_revision': unity_rev, 'declared_size': size,
        'flags': flags, 'compression': flags & 0x3F,
        'blocks': blocks, 'nodes': nodes, 'data_start': data_start,
        'file_size': os.path.getsize(path),
    }
    total_c = sum(b[1] for b in blocks)
    info['layout_ok'] = (data_start + total_c == info['file_size']) if not (flags & 0x80) else None
    if read_data:
        with open(path, 'rb') as f:
            info['data'] = f.read()
    return info


# ---------------------------------------------------------------- keystream
def build_keystream(base: bytes, key: int) -> bytes:
    """ks[i] = base[i>>3] ^ key_le_bytes[i&7]  —— 与 wbunpacker 完全一致"""
    kb = key.to_bytes(8, 'little', signed=True)
    ks = bytearray(len(base) * 8)
    for i, b in enumerate(base):
        o = i * 8
        for j in range(8):
            ks[o + j] = b ^ kb[j]
    return bytes(ks)


def xor_decrypt(buf: bytearray, ks: bytes) -> bytearray:
    """只解密绝对偏移 >= 0x100 的部分；keystream 下标 = 绝对偏移 % len(ks)。"""
    n = len(ks)
    if not n:
        raise ValueError('keystream 为空')
    # 把 0x100 处的相位卷进来，得到从 body 起点开始的周期
    pattern = bytes(ks[(HEADER_SKIP + i) % n] for i in range(n))
    body = bytes(buf[HEADER_SKIP:])
    m = len(body)
    if not m:
        return buf
    blk = 1 << 22                     # 4 MiB，走 int XOR，纯 C 速度
    out = bytearray(m)
    for s in range(0, m, blk):
        e = min(s + blk, m)
        seg = body[s:e]
        # 该段的 mask
        reps = (e - s) // n + 2
        mask = (pattern * reps)[(s % n):(s % n) + (e - s)]
        x = int.from_bytes(seg, 'little') ^ int.from_bytes(mask, 'little')
        out[s:e] = x.to_bytes(e - s, 'little')
    buf[HEADER_SKIP:] = out
    return buf


def decrypt_bytes(data: bytes, base: bytes, key: int) -> bytes:
    buf = bytearray(data)
    xor_decrypt(buf, build_keystream(base, key))
    return bytes(buf)


# ------------------------------------------------------- 无 manifest key 时反推 key
# keystream: ks[i] = base[i>>3] ^ key[i&7]，周期 L = 8*len(base)。
# base 已知时，任意 8 个连续位置（余数 0..7 各一次）配合已知明文即可解出 8 字节 key。
def ks_byte(base: bytes, key_int: int, pos: int) -> int:
    n = 8 * len(base)
    i = pos % n
    return base[i >> 3] ^ key_int.to_bytes(8, 'little', signed=True)[i & 7]


def decrypt_range(data: bytes, base: bytes, key: int, start: int, length: int) -> bytes:
    """data 是「从绝对偏移 start 开始」的切片；逐字节按绝对偏移算 keystream。"""
    out = bytearray(length)
    for k in range(length):
        p = start + k
        out[k] = data[k] ^ ks_byte(base, key, p) if p >= HEADER_SKIP else data[k]
    return bytes(out)


def recover_key(path: str, base: bytes, templates) -> int | None:
    """用「首段 LZ4 明文模板」反推该文件的 i64 key。"""
    info = parse_bundle(path)
    ds = info['data_start']
    b0 = info['blocks'][0]
    with open(path, 'rb') as f:
        f.seek(ds)
        enc = f.read(12)
    if len(enc) < 8:
        return None
    for tpl in templates:
        if len(tpl) < 8:
            continue
        K = bytearray(8)
        for t in range(8):
            pos = ds + t
            K[pos & 7] = enc[t] ^ base[(pos % (8 * len(base))) >> 3] ^ tpl[t]
        key = int.from_bytes(bytes(K), 'little', signed=True)
        with open(path, 'rb') as f:
            f.seek(ds)
            blob = f.read(b0[1])
        plain = decrypt_range(blob, base, key, ds, b0[1])
        try:
            lz4_dec(plain, b0[0])
            return key
        except Exception:
            continue
    return None


DEFAULT_TEMPLATES = [
    bytes.fromhex('1600010016160b00'),
    bytes.fromhex('1600010015160a00'),
    bytes.fromhex('1600010016160800'),
    bytes.fromhex('1600010015160900'),
]


# ---------------------------------------------------------------- 校验
def verify_bundle(path: str, base: bytes, key: int) -> dict:
    info = parse_bundle(path, base=base, key=key)
    with open(path, 'rb') as f:
        data = f.read()
    plain = decrypt_bytes(data, base, key)
    out = {'path': path, 'ok': True, 'error': None,
           'blocks': len(info['blocks']), 'data_start': info['data_start']}
    off = info['data_start']
    try:
        for i, (u, c, fl) in enumerate(info['blocks']):
            chunk = plain[off:off + c]
            off += c
            if fl in (2, 3):
                lz4_dec(chunk, u)
            elif fl == 1:
                raise ValueError('LZMA 块，未实现校验')
    except Exception as e:
        out['ok'] = False
        out['error'] = f'{type(e).__name__}: {e}'
    return out


def first_bytes_ok(path: str, base: bytes, key: int, n=64) -> bool:
    """快速探针：解出 block0 的前 n 字节，看是否像 SerializedFile 头。"""
    info = parse_bundle(path)
    with open(path, 'rb') as f:
        f.seek(info['data_start'])
        head = f.read(min(n, info['blocks'][0][1]))
    plain = decrypt_bytes(head, base, key)
    return plain[:11] == b'\x00' * 11 or b'2022.' in plain or b'0.0.0' in plain


# ---------------------------------------------------------------- manifest
