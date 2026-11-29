#!/usr/bin/env python3
# Origem: ~/workspace/nx2a-sinemoraex/merge_dmsv.py (Sine Mora EX) — copiado
# verbatim para este repo, exceto esta nota. stdlib-only; o cheque T3
# (VUID 06924, stores para tipo opaco) e o merge ordenado por chave sao
# genericos (o host faz busca binaria nas entradas do DMSV).
"""Mescla dois bundles DMSV (v1) num so, sem retranslated nada.

Uso: merge_dmsv.py <bundle-antigo> <bundle-novo> <saida>

Regras (skill nx2android_delivery_and_diagnostics + formato DMSV):
- Cada entrada ORIGINAL entra com seus payloads (SPIR-V + refl)
  byte-identicos — nada do bundle antigo e retranslated.
- As entradas NOVAS entram em ordem de chave.
- O arquivo final tem TODAS as entradas ordenadas globalmente por
  chave: o host (gfx_vk_shader.c find()) faz BUSCA BINARIA nas
  entradas, entao um append sem ordenar (chaves novas intercaladas
  com as antigas) faria o lookup falhar silenciosamente. As 9 chaves
  novas da v3 se intercalam com as 37 da v2 (posicoes 10, 11, 16, 17,
  17, 18, 18, 23, 23) — append puro quebraria o bundle.
- Os offsets sao absolutos no arquivo e a tabela cresce com o count,
  entao os headers das entradas sao reescritos com os offsets novos;
  o que fica byte-identico sao os PAYLOADS (spv + refl). Verificado
  aqui por comparacao direta, chave a chave.
"""
import hashlib
import struct
import sys

SPV_MAGIC = 0x07230203
ENT_SZ = 32

# --- T3 (Black-Android M6 / VUID 06924): stores to an opaque type ---
# A translated SPIR-V must contain no OpStore whose pointer resolves to an
# opaque type (sampler / image / sampled image). Adreno tolerates such a
# store; Mali samples garbage through it (Black-Android: glslang passing
# a texture/sampler parameter through a function variable — the glow
# passes and shadow maps saturated/flickered, issues 4 and 20 — fixed
# by per-call-site copies of the helper reading the globals directly).
# SPIR-V opcodes (stable across versions): OpTypeImage 24, OpTypeSampler
# 25, OpTypeSampledImage 27, OpTypePointer 32, OpFunctionParameter 58,
# OpVariable 59, OpStore 62, OpAccessChain 65, OpInBoundsAccessChain 66,
# OpPtrAccessChain 67, OpCopyObject 83, OpTypeAccelerationStructureKHR
# 4472, OpTypeRayQueryKHR 4473.
_OPAQUE_TYPE_OPS = {24, 25, 27, 4472, 4473}
_PTR_TYPE_OP = 32
_ID_TYPE_OPS = {58, 59, 65, 66, 67, 83}   # first two operands: result type, result id
_OP_STORE = 62


def spv_opaque_stores(spv):
    """Lista de stores para tipo opaco num SPIR-V: [(indice, id do ponteiro, tipo)].

    Resolve o ponteiro do OpStore ate o tipo apontado (OpVariable /
    OpFunctionParameter / OpAccessChain / OpCopyObject -> OpTypePointer
    -> tipo apontado); sinaliza quando o tipo apontado e opaco
    (sampler / image / sampled image). Ponteiros sem resolucao (ex.
    vindos de OpSelect/OpPhi, que o tradutor nao emite como alvo de
    store) nao sao sinalizados — o cheque e preciso, sem falsos
    positivos. Retorna [] quando o modulo esta limpo.
    """
    words = struct.unpack('<%dI' % (len(spv) // 4), spv)
    if len(words) < 5:
        raise ValueError('SPIR-V truncado (sem header)')
    opaque = {}         # id de tipo opaco -> nome do tipo
    ptr_to = {}           # id do OpTypePointer -> id do tipo apontado
    id_type = {}          # id de variavel/parametro/ponteiro derivado -> id do tipo
    bad = []
    i = 5
    n = len(words)
    while i < n:
        # Palavra da instrucao SPIR-V: opcode nos 16 bits BAIXOS,
        # word count nos 16 bits ALTOS (nao o contrario).
        wc = words[i] >> 16
        op = words[i] & 0xFFFF
        if wc == 0 or i + wc > n:
            raise ValueError('SPIR-V malformado na instrucao %d (opcode %d, wc %d)' % (i, op, wc))
        ops = words[i + 1:i + wc]
        if op in _OPAQUE_TYPE_OPS:
            if ops:
                opaque[ops[0]] = {24: 'image', 25: 'sampler', 27: 'sampled image',
                                  4472: 'acceleration structure', 4473: 'ray query'}[op]
        elif op == _PTR_TYPE_OP:
            if len(ops) >= 3:
                ptr_to[ops[0]] = ops[2]
        elif op in _ID_TYPE_OPS:
            if len(ops) >= 2:
                id_type[ops[1]] = ops[0]
        elif op == _OP_STORE:
            if len(ops) >= 2:
                t = id_type.get(ops[0])
                pointee = ptr_to.get(t) if t is not None else None
                if pointee is not None and pointee in opaque:
                    bad.append((i, ops[0], opaque[pointee]))
        i += wc
    return bad


def parse(path):
    d = open(path, 'rb').read()
    if d[:4] != b'DMSV':
        raise ValueError('%s: sem magic DMSV' % path)
    ver, n = struct.unpack_from('<II', d, 4)
    if ver != 1:
        raise ValueError('%s: versao DMSV %d' % (path, ver))
    entries = {}
    for i in range(n):
        key, st, so, sl, ro, rl, pad = struct.unpack_from('<QIIIIII', d, 12 + ENT_SZ * i)
        spv = d[so:so + sl]
        refl = d[ro:ro + rl]
        if len(spv) != sl or len(refl) != rl:
            raise ValueError('%s: entrada %016x truncada' % (path, key))
        if struct.unpack_from('<I', spv, 0)[0] != SPV_MAGIC:
            raise ValueError('%s: entrada %016x sem magic SPIR-V' % (path, key))
        bad = spv_opaque_stores(spv)
        if bad:
            raise ValueError('%s: entrada %016x com store para tipo opaco (VUID 06924): %s'
                             % (path, key, ', '.join('instr %d ptr %d (%s)' % b for b in bad)))
        entries[key] = (st, spv, refl)
    return entries


def check(path):
    """Verificacao do bundle (T3): magic, count, SPIR-V vazio/magic e
    stores para tipo opaco em todas as entradas. Levanta ValueError na
    primeira violacao; imprime o resumo quando esta limpo."""
    entries = parse(path)
    n = len(entries)
    print('check OK: %s: %d entradas, 0 SPIR-V vazio, 0 store para tipo opaco (VUID 06924)'
          % (path, n))
    return n


def merge(old_path, new_path, out_path):
    old = parse(old_path)
    new = parse(new_path)
    overlap = set(old) & set(new)
    if overlap:
        raise ValueError('chaves em ambos os bundles: %s'
                         % ', '.join('%016x' % k for k in sorted(overlap)))
    all_keys = sorted(set(old) | set(new))
    off = 12 + ENT_SZ * len(all_keys)
    table, blobs = [], []
    for key in all_keys:
        st, spv, refl = (old if key in old else new)[key]
        table.append(struct.pack('<QIIIIII', key, st, off, len(spv),
                                 off + len(spv), len(refl), 0))
        blobs += [spv, refl]
        off += len(spv) + len(refl)
    with open(out_path, 'wb') as f:
        f.write(struct.pack('<4sII', b'DMSV', 1, len(all_keys)))
        f.write(b''.join(table))
        for b in blobs:
            f.write(b)
    # --- verificacao do arquivo mesclado (releitura do disco) ---
    merged = parse(out_path)
    assert len(merged) == len(old) + len(new), 'count mesclado errado'
    assert sorted(merged) == all_keys, 'entradas fora de ordem'
    for key, (st, spv, refl) in old.items():
        mst, mspv, mrefl = merged[key]
        assert mst == st and mspv == spv and mrefl == refl, \
            'payload original alterado: %016x' % key
    for key, (st, spv, refl) in new.items():
        mst, mspv, mrefl = merged[key]
        assert mst == st and mspv == spv and mrefl == refl, \
            'payload novo alterado: %016x' % key
    print('merge OK: %d (antigo) + %d (novo) = %d entradas, %d bytes, sha=%s'
          % (len(old), len(new), len(merged), off,
             hashlib.sha256(open(out_path, 'rb').read()).hexdigest()))
    print('chaves novas: %s' % ' '.join('%016x' % k for k in sorted(new)))
    return len(merged)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'check':
        check(sys.argv[2])
    elif len(sys.argv) == 4:
        merge(sys.argv[1], sys.argv[2], sys.argv[3])
    else:
        print('uso: merge_dmsv.py <bundle-antigo> <bundle-novo> <saida> | merge_dmsv.py check <bundle>',
              file=sys.stderr)
        sys.exit(2)
