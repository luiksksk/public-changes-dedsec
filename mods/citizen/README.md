# VIctory `mods/citizen/` (FiveM-Style Loose-File Mod Loader)

Coloque arquivos soltos aqui seguindo os pontos de montagem virtuais da RAGE 9 — **sem alterar nenhum `.rpf` do jogo**:

- `mods/citizen/common/...` -> sobrescreve `common:/...` e `commoncrc:/...`
- `mods/citizen/platform/...` -> sobrescreve `platform:/...` e `platformcrc:/...`
- `mods/citizen/update/...` -> sobrescreve `update:/...`

## Citizen FPS Pack v1 + v2

- **v1 (`common/data/visualsettings.xbs.dat`)**: desativa Airy Bloom, Motion Blur, SSDO reflection occlusion, reflexos/ondas de poças, heat haze, sombras de farol, reduz probes de GI (`256 -> 16`), partículas de chuva (`16384 -> 128`), tesselação de água e alcance de LOD/distant lights usando 55 chaves verificadas no GTA VI `1.0.2.1`.
- **v2 (`build_pack_v2.py`)**: gera localmente os 28 overrides XML validados sobre o dump somente-leitura do seu próprio jogo (sem redistribuir XMLs originais no repositório):
  - `common/data/timecycle/w_*.xml` (25 climas): sombras direcionais (`1` cascata, distância `0.1`), zero ray-budget de reflexo/RTGI/SSR/probe, `water_disable_sim=1`, `hair_quality=0`, multiplicadores de LOD otimizados da própria Rockstar.
  - `common/data/ai/densityscoringconfigs.meta`: zera spawns em grupo (`AmbientPair/Threes/Fours=0`) e limita pedestres próximos (`0..2`).
  - `common/data/watertune.xml` e `water_tessellation.xml`: desliga godrays/espuma de água e reduz orçamento de tesselação de água em `4x`.
  - Resultado medido em Mundo Aberto (`exp53f`, RTX 3060): **`-148 draws/frame` (`-8,3%`), `-11,6 MB/frame` de cópias (`-18,5%`), `-2,5 ms/frame` em `preparing`, HUD `18,4–19,5 FPS` com visual limpo**.

## Como gerar o Pack v2 localmente

```powershell
# 1. Execute o jogo uma vez com dump somente-leitura das configs originais:
$env:VICTORY_CITIZEN_DUMP="C:\temp\citizen_dump"
$env:VICTORY_CITIZEN_DUMP_FILTER="timecycle/w_,densityscoringconfigs.meta,watertune.xml,water_tessellation.xml"
# (feche após o carregamento)

# 2. Gere os overrides validados diretamente em mods/citizen/:
python build_pack_v2.py --dump-dir C:\temp\citizen_dump --out-dir .
```

## Como ativar

- Pelo Launcher: marque **"Citizen FPS Pack (mods/citizen)"** (habilitado por padrão no perfil **POTATO MÁXIMO**).
- Manualmente via variável de ambiente:
  `VICTORY_CITIZEN_DIR=<caminho>\mods\citizen`
- Diagnóstico para criadores de mods:
  - `VICTORY_CITIZEN_LOG=1` (todos os caminhos virtuais) ou `VICTORY_CITIZEN_LOG=data` (apenas `.xml/.meta/.dat/.ymt/.pso/.cfg`).
  - `VICTORY_CITIZEN_DUMP=<dir>` + `VICTORY_CITIZEN_DUMP_FILTER=<csv>`: extrai cópia somente-leitura dos fluxos abertos pela RAGE 9.
