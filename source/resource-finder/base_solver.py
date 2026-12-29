import collections,itertools,random,os
import bundle_support as w
NBYTES=6144
def kbytes(k):
    return k.to_bytes(8, 'little', signed=True)


def load_cache():
    if not os.path.exists(CACHE):
        sys.exit("找不到缓存文件：%s\n"
                 "这个脚本需要先跑一遍全目录扫描生成 cache_bundles.json。\n"
                 "如果手上有旧的分析缓存，用 SZB_CACHE=<路径> 指过来即可。" % CACHE)
    return json.load(open(CACHE, encoding='utf-8'))


def pick_pairs(rows, max_pairs=40):
    g = collections.defaultdict(list)
    for r in rows:
        if r.get('k') is None or 'err' in r:
            continue
        if not r.get('n0') or r['n0'][0] != 0:
            continue
        g[(r['pre'], r['n0'][1])].append(r)
    pairs = []
    for key, v in g.items():
        if len(v) < 2:
            continue
        byd = collections.defaultdict(list)
        for it in v:
            byd[it['ds']].append(it)
        dss = sorted(byd)
        if len(dss) < 2:
            continue
        for i in range(len(dss)):
            for j in range(len(dss)):
                if i == j:
                    continue
                for _ in range(2):
                    pairs.append((random.choice(byd[dss[i]]), random.choice(byd[dss[j]])))
        if len(pairs) >= max_pairs * 4:
            break
    random.shuffle(pairs)
    return pairs[:max_pairs]


def build_rows(pairs, L, nbytes=NBYTES, keep_ratio=1.0):
    Lb = L >> 3
    rows = []
    used = 0
    for A, B in pairs:
        dsa, dsb = A['ds'], B['ds']
        ka, kb_ = kbytes(A['k']), kbytes(B['k'])
        try:
            with open(A['p'], 'rb') as f:
                f.seek(dsa); ca = f.read(nbytes)
            with open(B['p'], 'rb') as f:
                f.seek(dsb); cb = f.read(nbytes)
        except OSError:
            continue
        n = min(len(ca), len(cb))
        if n < 400:
            continue
        got = 0
        j = 0
        while j + 7 < n:
            if dsa + j >= 0x100 and dsb + j >= 0x100:
                vals = [ca[j + t] ^ cb[j + t] ^ ka[(dsa + j + t) & 7] ^ kb_[(dsb + j + t) & 7]
                        for t in range(8)]
                if len(set(vals)) == 1:
                    R = vals[0]
                    ai = ((dsa + j) % L) >> 3
                    bi = ((dsb + j) % L) >> 3
                    for t in range(8):
                        bit = (R >> t) & 1
                        coeff = 0 if ai == bi else (1 << (ai * 8 + t)) | (1 << (bi * 8 + t))
                        rows.append((coeff, bit))
                        got += 1
            j += 8
        if got:
            used += 1
    return rows, used


def gauss(rows, nvars):
    mask = (1 << nvars) - 1
    piv = {}
    for c, r in rows:
        cur = c | (r << nvars)
        while cur & mask:
            hb = (cur & mask).bit_length() - 1
            if hb in piv:
                cur ^= piv[hb]
            else:
                piv[hb] = cur
                break
        else:
            if (cur >> nvars) & 1:
                return None, None, None, False
    sol = 0
    for hb in sorted(piv):
        row = piv[hb]
        others = row & mask & ~(1 << hb)
        rhs = (row >> nvars) & 1
        v = rhs ^ (bin(others & sol).count('1') & 1)
        if v:
            sol |= (1 << hb)
    free = [i for i in range(nvars) if i not in piv]
    null = []
    for fv in free:
        v = 1 << fv
        for hb in sorted(piv):
            row = piv[hb]
            others = row & mask & ~(1 << hb)
            if (others >> fv) & 1:
                v |= (1 << hb)
        null.append(v)
    return piv, sol, null, True


def verify(base, rows):
    """挑带 key 的包做真实 LZ4 校验"""
    tested = 0
    for r in rows:
        if r.get('k') is None or 'err' in r or not r.get('n0'):
            continue
        if r['n0'][0] != 0:
            continue
        try:
            res = w.verify_bundle(r['p'], base, r['k'])
        except Exception:
            continue
        tested += 1
        if not res['ok']:
            return False
        if tested >= 2:
            return True
    return False


