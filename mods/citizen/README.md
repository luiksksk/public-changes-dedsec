# VIctory `mods/citizen/` (FiveM-Style Loose-File Mod Loader)

Coloque arquivos soltos aqui seguindo os pontos de montagem virtuais da RAGE 9 — **sem alterar nenhum `.rpf` do jogo**:

- `mods/citizen/common/...` -> sobrescreve `common:/...` e `commoncrc:/...`
- `mods/citizen/platform/...` -> sobrescreve `platform:/...` e `platformcrc:/...`
- `mods/citizen/update/...` -> sobrescreve `update:/...`

## Citizen FPS Pack v1 incluído

- `common/data/visualsettings.xbs.dat`: desativa Airy Bloom, Motion Blur, SSDO reflection occlusion, reflexos/ondas de poças, heat haze, sombras de farol, reduz probes de GI (`256 -> 16`), partículas de chuva (`16384 -> 128`), tesselação de água e alcance de LOD/distant lights usando chaves verificadas diretamente no GTA VI `1.0.2.1`.

## Como ativar

- Pelo Launcher: marque **"Citizen FPS Pack (mods/citizen)"** (habilitado por padrão no perfil **POTATO MÁXIMO**).
- Manualmente via variável de ambiente:
  `VICTORY_CITIZEN_DIR=<caminho>\mods\citizen`
- Opcional para criadores de mods:
  `VICTORY_CITIZEN_LOG=1` registra no `console.log` todos os caminhos virtuais abertos pela RAGE 9 no boot.
