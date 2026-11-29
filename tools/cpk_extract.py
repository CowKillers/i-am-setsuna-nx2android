#!/usr/bin/env python3
"""Fase 1 — I am Setsuna: estender o split ao CPK e fechar o inventario.

Transforma o achado da auditoria (PLANO-SHADER-100-MALI.md §2) num passo
repetivel: le os 2686 AssetBundles embutidos em StreamingAssets/NX/assets.cpk
sequencialmente (mesmo unityfs.py + leitura por align800), extrai os
Shader objects e emite as chaves de stage do CPK com prova de cobertura.

Saidas (tudo versionado, nada em /tmp):
  0100849000BDA000_build/android/cpk_shaders/<key>.bin
      DMSC de cada chave distinta do CPK (210): "DMSC", u32 nctl,
      u32 ncode, control section (truncada por ctl_len, como o split),
      code area. Mesmo formato dos .bin capturados em runtime — o
      tradutor (shader_vk.py --capture) os aceita como entrada.
  0100849000BDA000_build/android/cpk_shaders.json
      Manifesto: por chave, stage (mapeado + SPH), fonte (offset do
      bundle + no CAB), nome do shader, ctl_len/code_len, ocorrencias;
      + contagens de cobertura (bundles validos, NoTree, erros) e os
      resultados das reconciliacoes (1476 vs 1451; 49/21 nomes;
      parameter.cpk).
  0100849000BDA000_build/android/cpk_shaders_fase1.log
      Log corrido desta execucao.

Verificacoes embutidas (falham com exit != 0):
  * 2686 bundles validos, 0 sobreposicoes, 2685/2685 sequenciais,
    NoTree=0, 0 erros de decode/subparse;
  * as 210 chaves do CPK batem com tools/cpk-audit/cpk_audit.json;
  * uniao com as 706 do split = 866 (== tools/cpk-audit/setsuna_keys.json);
  * as 16 chaves capturadas estao entre as 160 CPK-only;
  * os 16 DMSC gerados a partir do CPK sao byte-identicos aos .bin
    capturados em runtime em android/captured_shaders/;
  * nenhuma das 160 chaves tem o magic da control section dentro da
    code area (o captured() do tradutor rejeitaria);
  * parameter.cpk segue sem nenhuma ocorrencia de UnityFS.

Uso (a partir de qualquer pasta; nada aqui aponta para /home/hatch):
  python3 tools/cpk_extract.py --dump <RomFS>/Data --main <main.patched.bin> \
      --map <profile>/0100849000BDA000/shader_map.tsv \
      --out <pasta-de-saida> [--capture <captured_shaders>] \
      [--unityfs-dir <nx2android>/nxnative/dm/gfx/tools]
  --dump: a pasta Data do RomFS extraido do seu dump (tem
      StreamingAssets/NX/assets.cpk e parameter.cpk dentro).
  --main: o main.patched.bin do port (para as common strings do Unity).
  --map: o shader_map.tsv do perfil (tools/cpk-audit/setsuna_keys.json
      traz as 706 chaves soltas; o mapa e usado na reconciliacao).
  --audit: pasta com cpk_audit.json + setsuna_keys.json (padrao:
      tools/cpk-audit/, ao lado deste script). Sao as referencias da
      auditoria original — o script verifica contra elas.
  --out: pasta de saida; recebe cpk_shaders/ (210 .bin), cpk_shaders.json
      e cpk_shaders_fase1.log.
  --capture: pasta com os .bin capturados em runtime (opcional). Sem
      ela, a verificacao de byte-identidade dos 16 e pulada (nao falha).
  --unityfs-dir: pasta com o unityfs.py do nx2android (ou as variaveis
      UNITYFS_DIR / NX2ANDROID).

Memoria: o passo 7 (recontagem do loose) percorre o Data/ em streaming
(um arquivo por vez, duas passagens) — a versao original segurava todos
os bytes serializados em memoria e morria por OOM num sandbox de 6 GB.
Reproducao provada 29/11/2026: re-rodada contra o CPK local, os 210
DMSC sairam byte-identicos aos da primeira execucao (09/11/2026).
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
from collections import Counter, defaultdict

CTL_MAGIC = bytes.fromhex('34127698')
SPH_STAGE = {1: 'vs', 2: 'hs', 3: 'ds', 4: 'gs', 5: 'ps'}

log_lines = []


def log(s):
    print(s, flush=True)
    log_lines.append(s)


def ctl_len(ctl):
    n = struct.unpack_from('<I', ctl, 0x20)[0]
    return n if 0x760 <= n < 0x880 else 0x880


def skey(ctl, code):
    return hashlib.sha256(ctl[:ctl_len(ctl)] + code).hexdigest()[:16]


def sph_stage(code):
    if code[:4] == bytes.fromhex('79563412'):
        return 'cs'
    if code[:4] == bytes.fromhex('78563412') and len(code) > 0x80:
        return SPH_STAGE.get(struct.unpack_from('<I', code, 0x30)[0] >> 10 & 0xf)
    return None


def unity_program_stages(code):
    """(control, code) de um subprogram Unity Switch: o blob tem nctl/ncode
    em +8 e a control section (magic 34127698) em +0x10, seguida do code."""
    if len(code) >= 0x14 and code[0x10:0x14] == CTL_MAGIC:
        nctl, ncode = struct.unpack_from('<2i', code, 8)
        a = 0x10
        end = a + nctl + ncode
        return [(code[a:a + nctl], code[a + nctl:end])]
    return []


def unity_stages(o):
    m = {}
    for sub in (o.get('m_ParsedForm') or {}).get('m_SubShaders', []):
        for p in sub.get('m_Passes', []):
            for field, st in (('progVertex', 'vs'), ('progFragment', 'ps'),
                              ('progGeometry', 'gs'), ('progHull', 'hs'),
                              ('progDomain', 'ds')):
                for sp in (p.get(field) or {}).get('m_SubPrograms', []):
                    m.setdefault(sp.get('m_BlobIndex'), st)
    return m


def dmsc(ctl, code):
    ctl = ctl[:ctl_len(ctl)]
    return b'DMSC' + struct.pack('<2I', len(ctl), len(code)) + ctl + code


def main():
    ap = argparse.ArgumentParser(description='Fase 1 — estender o split ao CPK e fechar o inventario (866 shaders).')
    ap.add_argument('--dump', required=True, help='pasta Data do RomFS extraido (com StreamingAssets/NX/assets.cpk)')
    ap.add_argument('--main', required=True, help='main.patched.bin (common strings do Unity)')
    ap.add_argument('--map', required=True, help='shader_map.tsv do perfil')
    ap.add_argument('--audit', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cpk-audit'),
                    help='pasta com cpk_audit.json + setsuna_keys.json (padrao: tools/cpk-audit/)')
    ap.add_argument('--out', required=True, help='pasta de saida (cpk_shaders/, cpk_shaders.json, cpk_shaders_fase1.log)')
    ap.add_argument('--capture', default=None, help='pasta com .bin capturados em runtime (opcional)')
    ap.add_argument('--unityfs-dir', default=None, help='pasta com unityfs.py do nx2android (ou UNITYFS_DIR / NX2ANDROID)')
    a = ap.parse_args()
    unityfs_dir = (a.unityfs_dir or os.environ.get('UNITYFS_DIR')
                   or (os.path.join(os.environ['NX2ANDROID'], 'nxnative/dm/gfx/tools')
                       if 'NX2ANDROID' in os.environ else None))
    if not unityfs_dir or not os.path.isfile(os.path.join(unityfs_dir, 'unityfs.py')):
        ap.error('--unityfs-dir nao informado e unityfs.py nao achado (passe --unityfs-dir ou NX2ANDROID)')
    sys.path.insert(0, unityfs_dir)
    import unityfs
    BASE = a.dump
    MAIN = a.main
    CPK = os.path.join(BASE, 'StreamingAssets/NX/assets.cpk')
    PCPK = os.path.join(BASE, 'StreamingAssets/NX/parameter.cpk')
    MAP = a.map
    AUDIT = a.audit
    OUTDIR = os.path.join(a.out, 'cpk_shaders')
    MANIFEST = os.path.join(a.out, 'cpk_shaders.json')
    LOG = os.path.join(a.out, 'cpk_shaders_fase1.log')
    CAPDIR = a.capture
    fails = []
    with open(MAIN, 'rb') as f:
        COMMON = unityfs.common_strings(f.read())

    # ---- passo 1: CPK, bundles sequenciais -------------------------------
    cpk = open(CPK, 'rb').read()
    log('assets.cpk: %d bytes' % len(cpk))
    offs = []
    i = cpk.find(b'UnityFS\x00')
    while i >= 0:
        offs.append(i)
        i = cpk.find(b'UnityFS\x00', i + 1)
    log('UnityFS occurrences: %d, all 0x800-aligned: %s'
        % (len(offs), all(o % 0x800 == 0 for o in offs)))
    valid = []
    for o in offs:
        if o % 0x800:
            continue
        try:
            e1 = cpk.index(b'\x00', o + 12)
            e2 = cpk.index(b'\x00', e1 + 1)
            size, csz, usz, flags = struct.unpack_from('>qIII', cpk, e2 + 1)
            if size <= 0 or o + size > len(cpk):
                continue
            nodes = unityfs.bundle_files(cpk[o:o + size])
            valid.append((o, size, nodes))
        except Exception:
            continue
    valid.sort()
    log('valid embedded bundles: %d' % len(valid))
    overlaps = 0
    prev_end = 0
    total = 0
    for o, size, nodes in valid:
        total += size
        if o < prev_end:
            overlaps += 1
        prev_end = max(prev_end, o + size)
    seq = sum(1 for (o1, s1, _), (o2, _, _) in zip(valid, valid[1:])
              if o2 == ((o1 + s1 + 0x7FF) & ~0x7FF))
    log('overlapping intervals: %d; sequential: %d of %d; sum sizes: %d (%.2f%%)'
        % (overlaps, seq, len(valid) - 1, total, 100.0 * total / len(cpk)))
    if len(valid) != 2686 or overlaps != 0 or seq != len(valid) - 1:
        fails.append('cobertura de bundles do CPK divergente da auditoria')

    # ---- passo 2: Shader objects do CPK -> chaves + DMSC -----------------
    trees = {}
    notree = 0
    decode_err = 0
    subparse_err = 0
    cpk_keys = {}   # key -> {stage, stage_sph, ctl_len, code_len, sources, names, occ}
    for o, size, nodes in valid:
        for node, x in nodes:
            if not unityfs.is_serialized(x):
                continue
            try:
                objs = list(unityfs.serialized_objects(x, COMMON, {unityfs.CLASS_SHADER}, trees))
            except unityfs.NoTree:
                notree += 1
                continue
            except Exception:
                decode_err += 1
                continue
            for cid, pid, ob in objs:
                nm = ob.get('m_Name') or ob.get('m_ParsedForm', {}).get('m_Name', '?')
                stg = unity_stages(ob)
                try:
                    subs = list(unityfs.shader_programs(ob))
                except Exception:
                    continue
                for plat, k, sp in subs:
                    try:
                        ver, ptype, kw, lkw, code, after = unityfs.subprogram(sp)
                    except Exception:
                        subparse_err += 1
                        continue
                    for ctl_raw, cd in unity_program_stages(code):
                        ctl = ctl_raw[:ctl_len(ctl_raw)]
                        key = hashlib.sha256(ctl + cd).hexdigest()[:16]
                        st = stg.get(k)
                        sph = sph_stage(cd)
                        e = cpk_keys.setdefault(key, {
                            'stage': st, 'stage_sph': sph,
                            'ctl_len': len(ctl), 'code_len': len(cd),
                            'sources': [], 'names': [], 'occ': 0})
                        e['occ'] += 1
                        src = 'CPK@%#x:%s' % (o, node)
                        if src not in e['sources']:
                            e['sources'].append(src)
                        if nm not in e['names']:
                            e['names'].append(nm)
                        if e['stage'] != st and st is not None:
                            e.setdefault('stage_conflict', []).append(st)
                        if sph and e['stage_sph'] != sph and e['stage_sph'] is not None:
                            e.setdefault('sph_conflict', []).append(sph)
    log('CPK distinct keys: %d; NoTree: %d; decode errs: %d; subparse errs: %d'
        % (len(cpk_keys), notree, decode_err, subparse_err))
    if notree or decode_err or subparse_err:
        fails.append('erros na enumeracao do CPK (NoTree=%d decode=%d subparse=%d)'
                     % (notree, decode_err, subparse_err))
    stage_counter = Counter(e['stage'] or e['stage_sph'] or '?' for e in cpk_keys.values())
    log('CPK keys por stage: %s' % dict(stage_counter))
    sph_mismatch = [k for k, e in cpk_keys.items()
                    if e['stage'] and e['stage_sph'] and e['stage'] != e['stage_sph']]
    log('divergencias stage mapeado vs SPH: %d %s' % (len(sph_mismatch), sph_mismatch[:5]))
    if sph_mismatch:
        fails.append('stage mapeado diverge do SPH em %d chaves' % len(sph_mismatch))

    # ---- passo 3: verificar contra a auditoria ---------------------------
    audit = json.load(open(AUDIT + '/cpk_audit.json'))
    audit_keys = set(audit['cpk_keys'])
    ref = json.load(open(AUDIT + '/setsuna_keys.json'))
    loose_keys = set(ref['loose_keys'])
    map_keys = set(ref['map_keys'])
    log('auditoria: cpk %d keys; setsuna_keys: loose %d, map %d'
        % (len(audit_keys), len(loose_keys), len(map_keys)))
    if set(cpk_keys) != audit_keys:
        fails.append('chaves do CPK divergem da auditoria: +%s -%s'
                     % (sorted(set(cpk_keys) - audit_keys)[:5],
                        sorted(audit_keys - set(cpk_keys))[:5]))
    union = loose_keys | set(cpk_keys)
    log('uniao loose|cpk: %d (esperado 866); overlap: %d; cpk-only: %d'
        % (len(union), len(loose_keys & set(cpk_keys)), len(set(cpk_keys) - loose_keys)))
    if len(union) != 866:
        fails.append('uniao != 866 (%d)' % len(union))
    # 'dm_ctl_sha16' no map_keys e o nome da coluna do cabecalho do TSV,
    # nao uma chave: o mapa tem 706 chaves reais.
    map_real = {k for k in map_keys if re.fullmatch(r'[0-9a-f]{16}', k)}
    if map_real != loose_keys:
        fails.append('mapa (sem cabecalho) != loose: +%s -%s'
                     % (sorted(map_real - loose_keys)[:5], sorted(loose_keys - map_real)[:5]))
    log('mapa sem o artefato de cabecalho: %d chaves == loose 706: %s'
        % (len(map_real), map_real == loose_keys))

    # ---- passo 4: escrever os DMSC + byte-identidade dos 16 -------------
    os.makedirs(OUTDIR, exist_ok=True)
    # re-rodar a coleta guardando ctl/code para escrever os DMSC
    written = set()
    for o, size, nodes in valid:
        for node, x in nodes:
            if not unityfs.is_serialized(x):
                continue
            try:
                objs = list(unityfs.serialized_objects(x, COMMON, {unityfs.CLASS_SHADER}, trees))
            except Exception:
                continue
            for cid, pid, ob in objs:
                stg = unity_stages(ob)
                try:
                    subs = list(unityfs.shader_programs(ob))
                except Exception:
                    continue
                for plat, k, sp in subs:
                    try:
                        ver, ptype, kw, lkw, code, after = unityfs.subprogram(sp)
                    except Exception:
                        continue
                    for ctl_raw, cd in unity_program_stages(code):
                        ctl = ctl_raw[:ctl_len(ctl_raw)]
                        key = hashlib.sha256(ctl + cd).hexdigest()[:16]
                        p = os.path.join(OUTDIR, key + '.bin')
                        data = dmsc(ctl_raw, cd)
                        assert hashlib.sha256(data[12:12 + struct.unpack_from('<I', data, 4)[0]]
                                              + data[12 + struct.unpack_from('<I', data, 4)[0]:]).hexdigest()[:16] == key
                        with open(p, 'wb') as f:
                            f.write(data)
                        written.add(key)
    log('DMSC escritos em %s: %d arquivos' % (OUTDIR, len(written)))
    if written != set(cpk_keys):
        fails.append('DMSC escritos (%d) != chaves CPK (%d)' % (len(written), len(cpk_keys)))

    # Capturados: best-effort — noutro PC nao ha .bin capturados; nesse
    # caso a verificacao de byte-identidade e pulada (nao falha).
    caps = set()
    if CAPDIR and os.path.isdir(CAPDIR):
        caps = {fn[:-4] for fn in os.listdir(CAPDIR) if fn.endswith('.bin')}
    log('capturados no aparelho: %d; todos no CPK: %s; fora do loose: %s'
        % (len(caps), caps <= set(cpk_keys), caps.isdisjoint(loose_keys)))
    if not caps <= set(cpk_keys) or not caps.isdisjoint(loose_keys):
        fails.append('capturados fora do esperado')
    identical = None
    diff = []
    if caps:
        identical = 0
        for k in sorted(caps):
            a = open(os.path.join(CAPDIR, k + '.bin'), 'rb').read()
            b = open(os.path.join(OUTDIR, k + '.bin'), 'rb').read()
            if a == b:
                identical += 1
            else:
                diff.append(k)
        log('DMSC gerados byte-identicos aos capturados: %d/%d %s' % (identical, len(caps), diff))
        if identical != len(caps):
            fails.append('DMSC do CPK diverge do capturado em: %s' % diff)
    else:
        log('sem pasta de capturados (--capture): verificacao de byte-identidade pulada')

    # ---- passo 5: preflight do captured() do tradutor --------------------
    cpk_only = set(cpk_keys) - loose_keys
    magic_in_code = []
    for k in sorted(cpk_only):
        b = open(os.path.join(OUTDIR, k + '.bin'), 'rb').read()
        nctl, ncode = struct.unpack_from('<2I', b, 4)
        ctl, code = b[12:12 + nctl], b[12 + nctl:12 + nctl + ncode]
        rec = b'BTCDBTCD' + bytes(0x30)
        rec = bytearray(rec)
        struct.pack_into('<2I', rec, 0x28, len(ctl), len(code))
        rec += code + ctl
        if rec.find(CTL_MAGIC) != 0x38 + len(code):
            magic_in_code.append(k)
    log('CPK-only com magic da control dentro do code (tradutor rejeitaria): %d %s'
        % (len(magic_in_code), magic_in_code))
    if magic_in_code:
        fails.append('magic em code: %s' % magic_in_code)

    # ---- passo 6: parameter.cpk ------------------------------------------
    pcpk = open(PCPK, 'rb').read()
    n_unityfs = pcpk.count(b'UnityFS\x00')
    log('parameter.cpk: %d bytes, ocorrencias UnityFS: %d' % (len(pcpk), n_unityfs))
    if n_unityfs:
        fails.append('parameter.cpk tem UnityFS')
    strs = re.findall(rb'[ -~]{4,}', pcpk)
    exts = Counter()
    for s in strs:
        s = s.decode('ascii', 'ignore')
        m = re.search(r'\.([A-Za-z0-9]{2,5})$', s)
        if m:
            exts[m.group(1).lower()] += 1
    # O histograma de extensoes acima e quase todo ruido (o conteudo do
    # CPK e comprimido); o que importa sao os nomes com cara de caminho.
    paths = sorted({s.decode('ascii', 'ignore') for s in strs
                    if b'/' in s or s.decode('ascii', 'ignore').endswith(
                        ('.acb', '.awb', '.usm', '.hca', '.cpk', '.bin', '.dat'))})
    log('parameter.cpk: %d strings ASCII; nomes com cara de caminho: %d %s'
        % (len(strs), len(paths), paths[:12]))
    log('parameter.cpk: amostra de nomes: %s'
        % [s.decode('ascii', 'ignore') for s in strs[:8]])

    # ---- passo 7: reconciliacao do loose (1476 vs 1451; 49/21 nomes) -----
    # Streaming (um arquivo por vez, duas passagens): a versao original
    # segurava todos os bytes serializados em memoria (load_files() com
    # lista) e morria por OOM num sandbox de 6 GB. Aqui cada passagem
    # rele o Data/ do disco; so as type trees e os contadores ficam.
    def iter_serialized():
        for root, dirs, files in os.walk(BASE):
            for fn in files:
                p = os.path.join(root, fn)
                rel = os.path.relpath(p, BASE)
                with open(p, 'rb') as f:
                    d = f.read()
                if d[:8] == b'UnityFS\x00':
                    try:
                        for node, x in unityfs.bundle_files(d):
                            if unityfs.is_serialized(x):
                                yield (f'/Data/{rel}:{node}', x)
                    except Exception:
                        pass
                elif unityfs.is_serialized(d):
                    yield (f'/Data/{rel}', d)

    trees2 = {}
    # Passagem 1 (obrigatoria, como enum_shaders.py): coletar as type
    # trees. Os arquivos de topo (globalgamemanagers.assets etc.) NAO
    # trazem type tree embutida (tt=False) e pegam a da mesma classe+hash
    # emprestada de `trees` — sem esta passagem eles dao NoTree e somem
    # da contagem (foi o que aconteceu na 1a execucao: 1251 em vez de
    # 1476, com 0 objetos no topo).
    n_sers = 0
    for label, x in iter_serialized():
        n_sers += 1
        try:
            for _ in unityfs.serialized_objects(x, COMMON, {unityfs.CLASS_SHADER}, trees2):
                pass
        except Exception:
            pass
    log('arquivos serializados loose (walk completo de Data/): %d' % n_sers)
    per_file = Counter()
    loose_names = Counter()
    loose_keys_re = {}
    for label, x in iter_serialized():
        try:
            objs = list(unityfs.serialized_objects(x, COMMON, {unityfs.CLASS_SHADER}, trees2))
        except Exception:
            continue
        per_file[label] += len(objs)
        for cid, pid, ob in objs:
            nm = ob.get('m_Name') or ob.get('m_ParsedForm', {}).get('m_Name', '?')
            loose_names[nm] += 1
            stg = unity_stages(ob)
            try:
                subs = list(unityfs.shader_programs(ob))
            except Exception:
                continue
            for plat, k, sp in subs:
                try:
                    ver, ptype, kw, lkw, code, after = unityfs.subprogram(sp)
                except Exception:
                    continue
                for ctl_raw, cd in unity_program_stages(code):
                    ctl = ctl_raw[:ctl_len(ctl_raw)]
                    key = hashlib.sha256(ctl + cd).hexdigest()[:16]
                    loose_keys_re.setdefault(key, []).append((label, nm))
    total_objs = sum(per_file.values())
    log('Shader objects loose (recontagem): %d (inventario 1451, auditoria 1476)' % total_objs)
    top = Counter()
    for label, n in per_file.items():
        if '/StreamingAssets/NX/ma_' in label:
            top['ma_* bundles'] += n
        elif label.startswith('/Data/StreamingAssets'):
            top['outros StreamingAssets'] += n
        else:
            top['Data/ topo'] += n
    log('por origem: %s' % dict(top))
    log('arquivos com Shader objects fora de ma_* e do topo conhecido:')
    for label, n in sorted(per_file.items()):
        if '/StreamingAssets/NX/ma_' not in label and not label.startswith('/Data/globalgamemanagers') \
                and not label.startswith('/Data/resources.assets') \
                and not label.startswith('/Data/sharedassets5') \
                and not label.startswith('/Data/sharedassets10') \
                and not label.startswith('/Data/Resources/unity default resources'):
            log('   %3d  %s' % (n, label))
    if set(loose_keys_re) != loose_keys:
        fails.append('chaves loose recontadas divergem: +%s -%s'
                     % (sorted(set(loose_keys_re) - loose_keys)[:5],
                        sorted(loose_keys - set(loose_keys_re))[:5]))
    # nomes do mapa (coluna source: ...#Nome#varX.Y)
    map_names = set()
    for ln in open(MAP, encoding='utf-8'):
        if ln.startswith('#') or ln.startswith('package\t'):
            continue
        c = ln.rstrip('\n').split('\t')
        if len(c) > 4:
            m = re.search(r'#([^#]+)#var\d+\.\d+$', c[4])
            if m:
                map_names.add(m.group(1))
    log('nomes distintos no mapa: %d; nomes de Shader objects loose: %d'
        % (len(map_names), len(loose_names)))
    no_map = sorted(set(loose_names) - map_names)
    no_obj = sorted(map_names - set(loose_names))
    log('nomes loose sem linha no mapa: %d %s' % (len(no_map), no_map))
    log('nomes do mapa sem Shader object loose: %d %s' % (len(no_obj), no_obj))
    # os 49: as chaves deles estao no 866?
    uncovered_49 = {}
    for nm in no_map:
        keys = {k for k, v in loose_keys_re.items() if any(n == nm for _, n in v)}
        missing = keys - union
        if missing:
            uncovered_49[nm] = sorted(missing)
    log('nomes sem linha no mapa com chave fora do 866: %s' % uncovered_49)
    if uncovered_49:
        fails.append('nomes sem linha no mapa com chave fora do 866: %s' % uncovered_49)
    uncovered_21 = {}
    for nm in no_obj:
        keys = set()
        for ln in open(MAP, encoding='utf-8'):
            if ln.startswith('#') or ln.startswith('package\t'):
                continue
            c = ln.rstrip('\n').split('\t')
            if len(c) > 4 and ('#' + nm + '#') in c[4]:
                keys.add(c[3])
        missing = keys - loose_keys
        if missing:
            uncovered_21[nm] = sorted(missing)
    log('nomes do mapa sem objeto loose com chave fora do 706: %s' % uncovered_21)
    if uncovered_21:
        fails.append('nomes do mapa sem objeto loose com chave fora do 706: %s' % uncovered_21)

    manifest = {
        'cpk_keys': sorted(cpk_keys),
        'cpk_only': sorted(cpk_only),
        'new_to_translate': sorted(cpk_only - caps),
        'union_866': sorted(union),
        'stages': dict(stage_counter),
        'coverage': {'valid_bundles': len(valid), 'overlaps': overlaps,
                     'sequential': seq, 'notree': notree,
                     'decode_err': decode_err, 'subparse_err': subparse_err,
                     'sum_sizes': total, 'cpk_size': len(cpk)},
        'captured_identical_16': identical,
        'loose_objects_recount': total_objs,
        'loose_by_origin': dict(top),
        'names_no_map_line': no_map,
        'names_no_loose_object': no_obj,
        'parameter_cpk': {'size': len(pcpk), 'unityfs': n_unityfs,
                          'extensions': dict(exts.most_common(12)),
                          'path_like_names': paths[:50]},
        'key_detail': {k: {'stage': v['stage'], 'stage_sph': v['stage_sph'],
                           'ctl_len': v['ctl_len'], 'code_len': v['code_len'],
                           'names': v['names'], 'occ': v['occ'],
                           'sources': v['sources'][:3]} for k, v in sorted(cpk_keys.items())},
    }
    with open(MANIFEST, 'w') as f:
        json.dump(manifest, f, indent=1, sort_keys=True)
    with open(LOG, 'w') as f:
        f.write('\n'.join(log_lines) + '\n')
    log('manifesto: %s' % MANIFEST)
    if fails:
        log('FASE 1 FALHOU:')
        for x in fails:
            log('  - ' + x)
        return 1
    log('FASE 1 OK: 866 chaves reproduzidas, 144 novas a traduzir')
    return 0


if __name__ == '__main__':
    sys.exit(main())
