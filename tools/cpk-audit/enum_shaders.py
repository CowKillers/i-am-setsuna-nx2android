#!/usr/bin/env python3
"""READ-ONLY enumeration of Unity Shader objects in I am Setsuna RomFS.
Uses nx2android's unityfs.py (import only, no modification).
Escreve o inventario completo de subprogramas em setsuna_subs.json
(--out) e imprime o relatorio no stdout.

Uso:
  python3 tools/cpk-audit/enum_shaders.py --dump <RomFS>/Data \
      --main <main.patched.bin> --out <setsuna_subs.json> \
      [--unityfs-dir <nx2android>/nxnative/dm/gfx/tools]
Memoria: percorre o Data/ em streaming (um arquivo por vez, duas
passagens) — a versao original segurava todos os bytes serializados
em memoria (mesmo padrao de OOM do cpk_extract.py passo 7)."""
import argparse
import sys, os, hashlib, struct, json

_ap = argparse.ArgumentParser(description='Enumeracao READ-ONLY dos Shader objects do RomFS (loose).')
_ap.add_argument('--dump', required=True, help='pasta Data do RomFS extraido')
_ap.add_argument('--main', required=True, help='main.patched.bin (common strings do Unity)')
_ap.add_argument('--out', default='setsuna_subs.json', help='onde escrever o setsuna_subs.json')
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

with open(MAIN, 'rb') as f:
    main_bytes = f.read()
COMMON = unityfs.common_strings(main_bytes)
print('common strings:', len(COMMON))

# collect candidate files: serialized files under Data + UnityFS bundles under StreamingAssets
cands = []
for root, dirs, files in os.walk(BASE):
    for fn in files:
        p = os.path.join(root, fn)
        rel = os.path.relpath(p, BASE)
        cands.append((rel, p))
print('candidate files:', len(cands))

def iter_serialized():
    """-> gerador de (label, serialized_bytes), um arquivo por vez."""
    for rel, p in cands:
        with open(p, 'rb') as f:
            d = f.read()
        if d[:8] == b'UnityFS\0':
            try:
                for node, x in unityfs.bundle_files(d):
                    if unityfs.is_serialized(x):
                        yield (f'/Data/{rel}:{node}', x)
            except Exception as e:
                print('bundle err', rel, e)
        elif unityfs.is_serialized(d):
            yield (f'/Data/{rel}', d)

# pass 1: collect trees
trees = {}
n_sers = 0
for label, x in iter_serialized():
    n_sers += 1
    try:
        for cid, pid, o in unityfs.serialized_objects(x, COMMON, {unityfs.CLASS_SHADER}, trees):
            pass
    except unityfs.NoTree as e:
        print('NOTREE pass1', label, e)
    except Exception as e:
        print('err pass1', label, repr(e)[:200])
print('serialized files:', n_sers)

# pass 2: decode
per_file = {}
all_subs = []  # (label, name, plat, k, ver, ptype, kw, lkw, code_len, code_sha16, ctl_len)
char_detail = []
for label, x in iter_serialized():
    try:
        objs = list(unityfs.serialized_objects(x, COMMON, {unityfs.CLASS_SHADER}, trees))
    except Exception as e:
        print('err pass2', label, repr(e)[:200]); continue
    if not objs:
        continue
    per_file[label] = {'n_shader': len(objs), 'plats': {}, 'subs': 0, 'names': []}
    for cid, pid, o in objs:
        name = o.get('m_Name') or o.get('m_ParsedForm', {}).get('m_Name', '?')
        per_file[label]['names'].append(name)
        try:
            plats = list(o['platforms'])
        except Exception:
            plats = ['?']
        for pl in plats:
            per_file[label]['plats'][pl] = per_file[label]['plats'].get(pl, 0) + 1
        # subprograms
        try:
            subs = list(unityfs.shader_programs(o))
        except Exception as e:
            print('subprog err', label, name, repr(e)[:160]); continue
        per_file[label]['subs'] += len(subs)
        for plat, k, sp in subs:
            try:
                ver, ptype, kw, lkw, code, after = unityfs.subprogram(sp)
            except Exception as e:
                print('subparse err', label, name, plat, k, repr(e)[:160]); continue
            all_subs.append((label, name, plat, k, ver, ptype, tuple(kw), tuple(lkw), len(code),
                             hashlib.sha256(code).hexdigest()[:16]))
            if 'Setsuna/Character' in name:
                char_detail.append((label, name, plat, k, ptype, kw, lkw, len(code),
                                    code[:4].hex(), hashlib.sha256(code).hexdigest()[:16]))

print('\n=== per-file Shader objects ===')
for label, info in sorted(per_file.items()):
    print(f"{info['n_shader']:3d} objs  {info['subs']:4d} subprogs  plats={info['plats']}  {label}")
print('\n=== totals ===')
print('shader objects:', sum(i['n_shader'] for i in per_file.values()))
print('subprograms total:', len(all_subs))
from collections import Counter
print('platform counts:', Counter(s[2] for s in all_subs))
print('ptype counts:', Counter(s[5] for s in all_subs))
print('code magic first4:', Counter(s[8] for s in all_subs).most_common(5) if all_subs and len(all_subs[0])>8 else '')
print('\n=== Setsuna/Character objects ===')
seen = {}
for label, name, plat, k, ptype, kw, lkw, clen, magic, sha in char_detail:
    key = (label, name)
    seen.setdefault(key, []).append((plat, k, ptype, kw, lkw, clen, sha))
for (label, name), subs in sorted(seen.items()):
    print(f'{name} @ {label}: {len(subs)} subprograms')
    for plat, k, ptype, kw, lkw, clen, sha in subs:
        print(f'   plat={plat} k={k} ptype={ptype} codelen={clen} sha16={sha} kw={list(kw)} lkw={list(lkw)}')

# save full subprogram list for the byte-comparison step
with open(_a.out, 'w') as f:
    json.dump([{'label': s[0], 'name': s[1], 'plat': s[2], 'k': s[3], 'ver': s[4], 'ptype': s[5],
                'kw': list(s[6]), 'lkw': list(s[7]), 'codelen': s[8], 'code_sha16': s[9]} for s in all_subs], f)
print('\nsaved %s with %d entries' % (_a.out, len(all_subs)))
