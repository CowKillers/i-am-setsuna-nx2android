#!/usr/bin/env python3
"""READ-ONLY audit: CPK embedded-bundle intervals/overlaps/coverage, distinct CABs,
NoTree skips, per-Shader-name loose-vs-CPK subprogram counts, keyword sets of the
16 captured keys in CPK, parameter.cpk inventory strings.

Uso:
  python3 tools/cpk-audit/cpk_audit.py --dump <RomFS>/Data --main <main.patched.bin> \
      --out <cpk_audit.json> [--subs <setsuna_subs.json>] [--caps <dir> ...] \
      [--unityfs-dir <nx2android>/nxnative/dm/gfx/tools]
Saida: cpk_audit.json (bundles validos + chaves do CPK) — a referencia
que tools/cpk_extract.py verifica. O arquivo versionado em
tools/cpk-audit/cpk_audit.json e a saida da auditoria original (09/11/2026).
Nota: a leitura de setsuna_keys.json da versao original era codigo morto
(a variavel nunca era usada) e foi removida."""
import argparse
import sys, os, hashlib, struct, json

_ap = argparse.ArgumentParser(description='Auditoria READ-ONLY do assets.cpk (bundles embutidos + chaves).')
_ap.add_argument('--dump', required=True, help='pasta Data do RomFS extraido')
_ap.add_argument('--main', required=True, help='main.patched.bin (common strings do Unity)')
_ap.add_argument('--subs', default=None, help='setsuna_subs.json do enum_shaders.py (opcional)')
_ap.add_argument('--caps', nargs='*', default=[], help='pastas com .bin capturados (opcional)')
_ap.add_argument('--out', default='cpk_audit.json', help='onde escrever o cpk_audit.json')
_ap.add_argument('--unityfs-dir', default=None, help='pasta com unityfs.py do nx2android (ou UNITYFS_DIR / NX2ANDROID)')
_a = _ap.parse_args()
_unityfs_dir = (_a.unityfs_dir or os.environ.get('UNITYFS_DIR')
                or (os.path.join(os.environ['NX2ANDROID'], 'nxnative/dm/gfx/tools')
                    if 'NX2ANDROID' in os.environ else None))
if not _unityfs_dir or not os.path.isfile(os.path.join(_unityfs_dir, 'unityfs.py')):
    _ap.error('--unityfs-dir nao informado e unityfs.py nao achado (passe --unityfs-dir ou NX2ANDROID)')
sys.path.insert(0, _unityfs_dir)
import unityfs

BASE = _a.dump
MAIN = _a.main
CTL_MAGIC = bytes.fromhex('34127698')

def ctl_len(ctl):
    n = struct.unpack_from('<I', ctl, 0x20)[0]
    return n if 0x760 <= n < 0x880 else 0x880

def skey(ctl, code):
    return hashlib.sha256(ctl[:ctl_len(ctl)] + code).hexdigest()[:16]

def unity_program_stages(code):
    if len(code) >= 0x14 and code[0x10:0x14] == CTL_MAGIC:
        nctl, ncode = struct.unpack_from('<2i', code, 8)
        a = 0x10; end = a + nctl + ncode
        return [('?', code[a:a+nctl], code[a+nctl:end])]
    return []

def unity_stages(o):
    m = {}
    for sub in (o.get('m_ParsedForm') or {}).get('m_SubShaders', []):
        for p in sub.get('m_Passes', []):
            for field, st in (('progVertex', 'vs'), ('progFragment', 'ps'),
                              ('progGeometry', 'gs'), ('progHull', 'hs'), ('progDomain', 'ds')):
                for sp in (p.get(field) or {}).get('m_SubPrograms', []):
                    m.setdefault(sp.get('m_BlobIndex'), st)
    return m

with open(MAIN, 'rb') as f:
    COMMON = unityfs.common_strings(f.read())

cpk = open(os.path.join(BASE, 'StreamingAssets/NX/assets.cpk'), 'rb').read()
print('assets.cpk size:', len(cpk))
offs = []
i = cpk.find(b'UnityFS\x00')
while i >= 0:
    offs.append(i); i = cpk.find(b'UnityFS\x00', i + 1)
print('UnityFS occurrences:', len(offs), 'all 0x800-aligned:', all(o % 0x800 == 0 for o in offs))
valid = []
for o in offs:
    if o % 0x800: continue
    try:
        e1 = cpk.index(b'\x00', o + 12); e2 = cpk.index(b'\x00', e1 + 1)
        size, csz, usz, flags = struct.unpack_from('>qIII', cpk, e2 + 1)
        if size <= 0 or o + size > len(cpk): continue
        nodes = unityfs.bundle_files(cpk[o:o + size])
        valid.append((o, size, nodes))
    except Exception:
        continue
print('valid embedded bundles:', len(valid))
valid.sort()
# overlap / coverage
overlaps = 0
prev_end = 0
gaps = []
total = 0
for o, size, nodes in valid:
    total += size
    if o < prev_end: overlaps += 1
    if o > prev_end: gaps.append((prev_end, o, o - prev_end))
    prev_end = max(prev_end, o + size)
print('overlapping intervals:', overlaps)
print('sum(bundle sizes):', total, 'file size:', len(cpk), 'coverage:', round(total / len(cpk), 4))
print('gaps between intervals:', len(gaps), 'total gap bytes:', sum(g[2] for g in gaps))
print('first 10 gaps:', [(hex(a), hex(b), n) for a, b, n in gaps[:10]])
# sequential packing: next offset == align_up(prev offset+size, 0x800)?
seq = sum(1 for (o1, s1, _), (o2, _, _) in zip(valid, valid[1:]) if o2 == ((o1 + s1 + 0x7FF) & ~0x7FF))
print('sequential (next == align800(prev+size)):', seq, 'of', len(valid) - 1)
# distinct CAB names / node counts
cabs = set()
node_count = 0
for o, size, nodes in valid:
    for node, x in nodes:
        cabs.add(node); node_count += 1
print('distinct CAB node names:', len(cabs), 'total nodes:', node_count)
# decode with NoTree counting
trees = {}
notree = 0
decode_err = 0
shader_objs = []
for o, size, nodes in valid:
    for node, x in nodes:
        if not unityfs.is_serialized(x): continue
        try:
            for _ in unityfs.serialized_objects(x, COMMON, {unityfs.CLASS_SHADER}, trees): pass
        except unityfs.NoTree:
            notree += 1
        except Exception:
            decode_err += 1
print('NoTree skips (tree-collection pass):', notree, 'other decode errs:', decode_err)
# second pass: collect objects + stages + per-name subprogram counts
cpk_stages = []
cpk_by_name = {}   # shader name -> set of (stage, kw tuple) + count of subprograms
subparse_err = 0
for o, size, nodes in valid:
    for node, x in nodes:
        if not unityfs.is_serialized(x): continue
        try:
            objs = list(unityfs.serialized_objects(x, COMMON, {unityfs.CLASS_SHADER}, trees))
        except Exception:
            continue
        for cid, pid, ob in objs:
            nm = ob.get('m_Name') or ob.get('m_ParsedForm', {}).get('m_Name', '?')
            stg = unity_stages(ob)
            try: subs = list(unityfs.shader_programs(ob))
            except Exception: continue
            for plat, k, sp in subs:
                try: ver, ptype, kw, lkw, code, after = unityfs.subprogram(sp)
                except Exception:
                    subparse_err += 1; continue
                for st, ctl, cd in unity_program_stages(code):
                    st = stg.get(k, st)
                    cpk_stages.append((skey(ctl, cd), st, f'CPK@{o:#x}:{node}', nm, plat, k, len(ctl), len(cd), tuple(kw)))
                # record per-name variant signature (kw set) even if stage parse failed
                cpk_by_name.setdefault(nm, set()).add((plat, k, tuple(kw)))
print('CPK stages:', len(cpk_stages), 'subparse errs:', subparse_err)
cpk_keys = {}
for e in cpk_stages:
    cpk_keys.setdefault(e[0], []).append(e)
print('CPK distinct keys:', len(cpk_keys))
# loose per-name variant signatures (reuse enum data)
setsuna = json.load(open(_a.subs)) if _a.subs and os.path.exists(_a.subs) else None
print('setsuna_subs.json present:', setsuna is not None)
# keyword sets of the captured keys
cap_keys = set()
for d in _a.caps:
    if not os.path.isdir(d):
        continue
    for fn in sorted(os.listdir(d)):
        if fn.endswith('.bin'):
            cap_keys.add(fn[:-4])
print('captured keys:', len(cap_keys))
for k in sorted(cap_keys):
    hits = cpk_keys.get(k, [])
    sigs = sorted(set((e[1], e[8]) for e in hits))
    print(f'  {k}: {len(hits)} CPK occurrences; stage/kw: {sigs[:4]}')
json.dump({'valid_bundles': [[o, s] for o, s, _ in valid],
           'cpk_keys': sorted(cpk_keys)}, open(_a.out, 'w'))
print('saved %s' % _a.out)
