# tools/ — utilitários do port (sem arquivos do jogo)

Tudo aqui é código-fonte e referências de auditoria (hashes). Nenhum
arquivo do jogo, nenhum APK, nenhum keystore, nenhuma chave Pix.

## cpk_extract.py — o passo que fecha os 866 shaders

Extrai os shaders do `StreamingAssets/NX/assets.cpk` (210 chaves
distintas) e escreve os DMSC no formato que o tradutor aceita.

    python3 tools/cpk_extract.py --dump <RomFS>/Data --main <main.patched.bin> \
        --map <profile>/0100849000BDA000/shader_map.tsv \
        --out <pasta-de-saida> [--capture <captured_shaders>] \
        [--unityfs-dir <nx2android>/nxnative/dm/gfx/tools]

- `--dump`: a pasta `Data` do RomFS extraído do seu dump.
- `--main`: o `main.patched.bin` do port (common strings do Unity).
- `--map`: o `shader_map.tsv` do perfil.
- `--audit`: pasta com `cpk_audit.json` + `setsuna_keys.json`
  (padrão: `tools/cpk-audit/`, ao lado do script). São as referências
  da auditoria original — o script verifica contra elas e falha se
  as 210 chaves do CPK ou a união 866 não baterem.
- `--out`: recebe `cpk_shaders/` (210 `.bin`), `cpk_shaders.json`
  e `cpk_shaders_fase1.log`.
- `--capture`: pasta com os `.bin` capturados em runtime (opcional).
  Sem ela, a verificação de byte-identidade é pulada (não falha).
- `--unityfs-dir`: pasta com o `unityfs.py` do nx2android (ou as
  variáveis `UNITYFS_DIR` / `NX2ANDROID`).

Reprodução provada: re-rodada 29/11/2026 contra o CPK local, os 210
DMSC saíram byte-idênticos aos da primeira execução (09/11/2026).
O passo 7 (recontagem do loose) roda em streaming — a versão original
segurava todos os bytes serializados em memória e morria por OOM num
sandbox de 6 GB.

## cpk-audit/ — a auditoria que descobriu os 160 do CPK

- `cpk_audit.py` — auditoria READ-ONLY do `assets.cpk` (bundles
  embutidos, intervalos/sobreposições, chaves distintas). Gera o
  `cpk_audit.json` que o `cpk_extract.py` usa como referência:
  `python3 tools/cpk-audit/cpk_audit.py --dump <RomFS>/Data --main <main.patched.bin> --out <cpk_audit.json> [--subs <setsuna_subs.json>] [--caps <dir> ...]`
- `enum_shaders.py` — enumeração READ-ONLY dos Shader objects soltos
  do RomFS; gera o `setsuna_subs.json` (inventário de subprogramas):
  `python3 tools/cpk-audit/enum_shaders.py --dump <RomFS>/Data --main <main.patched.bin> --out <setsuna_subs.json>`
- `cpk_audit.json` — saída da auditoria original (09/11/2026):
  2686 bundles válidos + as 210 chaves do CPK.
- `setsuna_keys.json` — as 706 chaves soltas + as chaves do mapa.
- `setsuna_subs.json` NÃO está versionado (1,8 MB) — é regenerado
  pelo `enum_shaders.py` quando precisar.

## merge_dmsv.py — mesclar bundles DMSV sem retranslated

    python3 tools/merge_dmsv.py <bundle-antigo> <bundle-novo> <saida>
    python3 tools/merge_dmsv.py check <bundle>

Entradas novas entram em ordem de chave (o host faz busca binária);
os payloads originais entram byte-idênticos. O `check` valida magic,
count, SPIR-V vazio e o T3 (VUID 06924: nenhum store para tipo opaco).
Origem: Sine Mora EX (`~/workspace/nx2a-sinemoraex/merge_dmsv.py`).

## fingerprint_shaders.py — fingerprint do bundle (OPCIONAL)

Reproduz a fórmula do porter (`nsp.fingerprint`) para escrever o
`shaders.dmsv.key` depois de um rebuild do bundle via `shader_vk.py`
direto. A `.key` é só uma dica de cache do porter — no pior caso ele
retranslated uma vez; o bundle não depende dela.

    python3 tools/fingerprint_shaders.py --nx2android <checkout> \
        --build <0100849000BDA000_build> <capture-dir> [--note "..."]
    python3 tools/fingerprint_shaders.py --nx2android <checkout> \
        --build <0100849000BDA000_build> --check-v5

Nota (v12): o hash da v5 (`1ea65904...`) não foi reproduzível a partir
dos inputs atuais — a divergência está provavelmente num xkey/env
diferente na computação da v5. O hash escrito agora é a fórmula do
pipeline aplicada aos inputs atuais.

## Fluxo completo do bundle (866)

    # 1. porter split -> shader/pkg (706 DMSC soltos)
    python3 -m porter port <pasta-do-dump> -k <prod.keys> -o <pasta-do-jogo> \
        --vulkan-driver <turnip-8g2.so> --jobs 4
    # 2. CPK -> 210 DMSC (160 novos)
    python3 tools/cpk_extract.py --dump <RomFS>/Data --main <main.patched.bin> \
        --map <profile>/0100849000BDA000/shader_map.tsv --out <saida>
    # 3. copiar os 160 novos para captured_shaders/ e traduzir
    DM_GAME=0100849000BDA000 DM_GAMES_DIR=<profile> shader_vk.py <pkg> <out> \
        --jobs 4 --dotnet ~/dotnet/dotnet --xlate dmsh_xlate.dll \
        --capture <captured_shaders>
    # 4. verificar o bundle
    python3 tools/merge_dmsv.py check <shaders.dmsv>   # esperado: 866 entradas
