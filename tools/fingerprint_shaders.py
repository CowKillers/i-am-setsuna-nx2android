#!/usr/bin/env python3
"""Fingerprint do bundle de shaders de I am Setsuna, exatamente como
porter/pipeline.py shaders() calcula (nsp.fingerprint com os mesmos
argumentos), para escrever 0100849000BDA000_build/android/shaders.dmsv.key
depois de um rebuild do bundle via shader_vk.py direto (v5/v11/v12).

Uso:
  fingerprint_shaders.py --nx2android <checkout> --build <0100849000BDA000_build> \
      <capture-dir> [--note "866 of 866 shaders, 6 MB"] [--dotnet <dotnet>]
  fingerprint_shaders.py --nx2android <checkout> --build <0100849000BDA000_build> \
      --check-v5   # reconstroi os inputs da v5
      (8 capturas) e compara com o hash registrado no PORT-NOTES
      (1ea65904...); valida que a formula aqui reproduz a do pipeline.

OPCIONAL: a .key e so uma dica de cache do porter (ele retranslated
uma vez se o hash divergir). O bundle shaders.dmsv nao depende dela.
Os caminhos do nx2android / build / dotnet vem dos argumentos
(--nx2android, --build, --dotnet); nada aqui aponta para /home/hatch.

A chave do tradutor (xkey): o pipeline a tira de translator(), que
constroi o dmsh_xlate a partir do fonte; aqui ela e calculada do MESMO
jeito (fingerprint sobre os arquivos-fonte + `dotnet --version`), sem
buildar nada. O tradutor USADO na traducao continua sendo o prebuilt
dmsh_xlate_bin (o mesmo da v5/v11, para o SPIR-V dos 722 nao mudar);
o xkey so entra no fingerprint, como na v5.

NOTA (v12): o hash da v5 (1ea65904...) NAO foi reproduzivel a partir
dos inputs atuais — testadas 5 variantes de xkey (fonte, dll+dotnet,
dll so, sha do dll, vazio), nenhuma bate. Todos os outros inputs foram
conferidos inalterados desde a v5 por mtime (pkg 07/11 03:33, os 8
.bin 07/11 15:03, game.py/ios_metal.py/lock 01/11, perfil sem arquivo
mais novo que a v5) — a divergencia esta provavelmente num xkey/env
diferente na computacao da v5, que nao da para reconstruir. O hash
escrito agora e a formula do pipeline aplicada aos inputs atuais
(o que um `porter port` futuro calcularia); no pior caso ele so faz
o porter retranslated uma vez. O que importa no .key e a linha da
nota ("866 of 866 shaders"), que passa a estar certa.
"""
import argparse
import os
import sys
import types
from pathlib import Path

GAME = '0100849000BDA000'
V5_HASH = '1ea65904573c197862956091b3c5db1c217533a87410321df33ea800dae2a240'
V5_KEYS = ['498d033763c62b00', '89218e6bc0a06e90', 'aaec7849812bd6a9',
           'b93ec4802e8f76b2', 'c968bae3741a3a8b', 'ca3f781ff1ec7823',
           'e5800eecadd5494b', 'f1ef0da787bc76ea']
# Caminhos (nx2android, build, dotnet) e o modulo nsp (porter): definidos
# por main() a partir dos argumentos. As funcoes abaixo usam esses
# globais depois de main() inicializa-los.


def translator_key(env):
    """A mesma chave que pipeline.translator() calcula (sem buildar)."""
    src = DM / 'gfx/tools/dmsh_xlate'
    ryu = DM / 'third_party/ryujinx'
    files = sorted([*src.glob('*.cs'), *src.glob('*.csproj'), *ryu.glob('*.props')]
                   + [p for p in (ryu / 'src').rglob('*')
                      if p.suffix in ('.cs', '.csproj', '.props')
                      and not {'bin', 'obj'} & set(p.relative_to(ryu).parts)])
    return nsp.fingerprint(('files', files),
                           ('cmd', [str(DOTNET), '--version']), env=env)


def shader_fingerprint(cap_dir, env, xkey):
    g = types.SimpleNamespace(dir=PROFILE)
    return nsp.fingerprint(
        nsp.package_key(PKG),
        ('files', [DM / 'android/tools/shader_vk.py'] + nsp.tool_files(NXNATIVE)),
        ('files', nsp.profile_files(g)),
        xkey,
        ('files', sorted(Path(cap_dir).glob('*.bin'))))


def main():
    global nsp, DM, PKG, PROFILE, DOTNET
    ap = argparse.ArgumentParser(description='Fingerprint do bundle de shaders (mesma formula do porter).')
    ap.add_argument('--nx2android', required=True, help='checkout do nx2android (raiz, com porter/)')
    ap.add_argument('--build', required=True, help='pasta do build (0100849000BDA000_build): shader/pkg + profile/ + android/captured_shaders')
    ap.add_argument('--dotnet', default='dotnet', help='dotnet (padrao: dotnet no PATH)')
    ap.add_argument('cap_dir', nargs='?', default=None, help='pasta com os .bin capturados')
    ap.add_argument('--note', default=None, help='nota a imprimir junto com o hash')
    ap.add_argument('--check-v5', action='store_true', help='reconstroi os inputs da v5 e compara com o hash registrado')
    a = ap.parse_args()
    REPO = Path(a.nx2android)
    NXNATIVE = REPO / 'nxnative'
    DM = NXNATIVE / 'dm'
    sys.path.insert(0, str(REPO))
    from porter.upstream import nsp
    BUILD = Path(a.build)
    PKG = BUILD / 'shader/pkg'
    PROFILE = BUILD / 'profile' / GAME
    DOTNET = Path(a.dotnet)
    env = dict(os.environ)
    if a.check_v5:
        import tempfile
        cap = BUILD / 'android/captured_shaders'
        with tempfile.TemporaryDirectory() as td:
            for k in V5_KEYS:
                src = cap / (k + '.bin')
                (Path(td) / (k + '.bin')).write_bytes(src.read_bytes())
            xk = translator_key(env)
            got = shader_fingerprint(td, env, xk)
        print('v5 fingerprint calculado: %s' % got)
        print('v5 fingerprint registrado: %s' % V5_HASH)
        print('MATCH' if got == V5_HASH else 'DIVERGE (a formula nao reproduz a da v5)')
        return 0 if got == V5_HASH else 1
    if not a.cap_dir:
        ap.error('informe <capture-dir> ou --check-v5')
    xk = translator_key(env)
    key = shader_fingerprint(a.cap_dir, env, xk)
    print(key)
    if a.note:
        print(a.note)
    return 0


if __name__ == '__main__':
    sys.exit(main())
