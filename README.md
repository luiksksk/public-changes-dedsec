# VIctory Engine Deck · Multi-GPU (larp 8 GB Edition Zero-UMA, NVIDIA RTX v22 PGO, AMD RDNA2+, AMD RX 580 e Modo HD Turbo)

> **MARCO v2.9.0 (Onda 24 — `larp 8 GB Edition` v1.1.11 + Clancy + Xiaohu: CPU ≤ 75%, VRAM ≤ 4,8 GiB e FRAMETIME LISO EM TODAS AS CENAS!):**
> - **Fusão completa das melhorias de `gamingwithhomie/larp` v1.1.11 + `ka1qux/clancy-larp` + `larpxiaohu/victory-xiaohu` (commit `1d9d620`, Fat-LTO `x86-64-v3`, zero alteração em shaders — preserva 100% do cache `53k+` blobs) medida na RTX 3060 12 GB + Ryzen 5 5600GT (6C/12T) + `8 GB` RAM (`1080p DLSS Performance`, texturas 100%, sem RT, sem FrameGen):**
>   - **CPU derrubada em `-16 a -18 pp`:** afinidade physical-cores-first (`LARP_CPU_TARGET_PCT=75`, 6 núcleos físicos + 3 SMT = 9/12), `LARP_DSTORAGE_WORKERS=3` overlapped `BELOW_NORMAL`, `LARP_PRELOAD_THREADS=2`, `LARP_RAGE_SPIN_CAP=32`, reset de allocators off-thread e `WideSync` lock-free — processo em **`66,9%–71,8%` média (`<= 75,1%` máx)** contra `83,1% / 90,1%` na Onda 23!
>   - **VRAM derrubada em `-573 a -781 MiB` (bem abaixo da meta de `8 GB`):** `--card-budget 7680`, tile heaps dedicados (`LARP_TILE_HEAPS=1`), `texheaps` de `32 MiB`, `LARP_HEAP_MB=64`, `LARP_KEPT_MIPS_MB=384` (trim fora do lock), `LARP_MEMORY_ORPHANS=1` e `LARP_OWNERLESS_VIEWS=262144` — **Mundo Aberto `4.582 MiB` (`4,47 GiB`), Casa `v28` `4.661 MiB` (`4,55 GiB`), Prisão `4.847 MiB` (`4,73 GiB`)**!
>   - **Frametime liso em todas as cenas (zero trim-storm em 8 GB RAM):** `CompareRing`, reap de command lists overflow, high-res timer `timeBeginPeriod(1)`, `xmem` first-fit, detile pool, prewarm background não-bloqueante (`LARP_LAZY_PREWARM_DRAWN=1`, `LARP_MAX_DRAWN_KEEP=1024`) e watchdog de 8 GB corrigido (`1750 MiB` boot + piso urgente `< 1140 MiB / > 1650 MiB WS / 3s`):
>     - **Mundo Aberto (`exp84f` / `exp84m`):** **`19,0–21,1 FPS`**, `prep 5,6–7,0 ms`, `p99 63,4 ms` (era `77,2 ms`, `-13,8 ms`!), `0` erros, `parada_mem = None`!
>     - **Casa `v28` (`exp84i`):** **`19,7 FPS` estáveis**, `p99 66,6 ms`, `longest 75,2 ms`, `prep 6,2 ms`, `VRAM 4.661 MiB`, `CPU 71,8%`, `0` erros!
>     - **Prisão (`exp84l`):** **`19,9–21,4 FPS` estáveis**, `med 46,0 ms`, `p95 52,2 ms`, **`p99 58,3 ms`**, `prep 5,2–5,7 ms`, `VRAM 4.847 MiB`, `CPU 71,6%`, `0` erros, cabelo da Lúcia e iluminação intactos!
>
> **MARCO v2.8.0 (Onda 23 — `larp 8 GB Edition` Zero-UMA: BONITO COMPLETO A 20–22+ FPS NATIVOS EM 8 GB DE RAM!):**
> - **Quebra da barreira dos 20 FPS nativos em AMBAS as cenas com gráficos bonitos completos (`1080p DLSS Performance`, texturas 100%, cabelo/folhagem/oceano/céu intactos, SEM FrameGen, SEM RT) em um PC de apenas `8 GB` de RAM + Ryzen 5 5600GT (6 núcleos) + RTX 3060 12 GB:**
>   - **Mundo Aberto (Leonida Keys — `exp83h`, Fat-LTO `3422e6e`):** **`20,38 FPS`** sustentados em 60s / **`20,78 FPS`** em 30s (**pico `22,7 FPS`**, `prep 8,26 ms`, `copies 0,1 ms / 0,2 MB`, `med 47,0–49,8 ms`, `p95 61,6 ms`, `ram_min 1.369 MiB`, `parada_mem = None`)!
>   - **Prisão (Lucia — `exp83e`, Fat-LTO `3422e6e`):** **`21,20 FPS`** sustentados em 60s / **`21,58 FPS`** em 30s (**pico `22,3 FPS`**, `prep 5,03–5,22 ms`, `med 45,8–46,1 ms`, `p95 50,4–51,0 ms`, `ram_min 1.236 MiB`, **`0` erros**, zero artefato no cabelo)!
> - **O que há na `larp 8 GB Edition` (`3422e6e`, GPL-3.0-or-later sobre `gamingwithhomie/larp` v1.1.6):** arquitetura **Zero-UMA** (`copies ~0,1–0,2 ms`), watchdog nativo de 8 GB RAM (`250 ms`, piso de emergência `< 1220 MiB`), 35 patches in-memory RAGE 9 Bonito (`LARP_POTATO_EXTREME=bonito`, `LARP_NO_RT=1`, `LARP_RAGE_CPU_CULL=2`, `LARP_RAGE_SPIN_CAP=64`), VFS loose-file `LARP_CITIZEN_DIR`, `LARP_LEAVE_OUT` (7 hashes puros de sombra RT em [`perf-profiles/larp-rt-shadow-skip.txt`](perf-profiles/larp-rt-shadow-skip.txt)) e 28 ajustes RAGE 9 em [`perf-profiles/larp-bonito-settings.ini`](perf-profiles/larp-bonito-settings.ini), compilada com Fat-LTO `x86-64-v3`.
> - **Launcher v2.8:** o preset **`BONITO 20+ FPS`** agora roteia automaticamente para a **`larp 8 GB Edition`** (baixável com verificação SHA-256 pelo Mirror R2 em **DEPENDÊNCIAS**), com fallback limpo para o **VIctory v22 Wave 4.0** quando `larp.exe` não estiver presente, mantendo todos os presets `POTATO MÁXIMO` e multi-GPU intactos.
>
> **Novo em v2.5.0 (Fix RX 580 `0% GPU` + `SSD 100%` + Botão `IMPORTAR SAVES`):**
> - **Fix definitivo RX 580 (`0% GPU` / renderização fora da placa):** O runtime `bymsec/victory-rx580` seleciona a GPU pela variável **`VICTORY_D3D12_ADAPTER`** (e não `VICTORY_ADAPTER`) e rejeitava adaptadores abaixo de SM 6.6 no modo automático. O launcher agora enumera os adaptadores **DXGI reais (`dxgi.dll`)** sem WARP/iGPU e exporta **ambas** (`VICTORY_D3D12_ADAPTER` + `VICTORY_ADAPTER`) com o nome exato da placa (ex: `AMD Radeon RX 580 2048SP`), forçando 100% da renderização na RX 580.
> - **Fix RX 580 + 16 GB RAM (`SSD 100%` e fechamento repentino):** Atualizado o download automático para **`bymsec/victory-rx580 v0.2.4`** (que reduz RAM de `20,0 → 16,3 GB` e GPU Shared de `7,3 → 4,3 GB` via `VICTORY_ALLOCATOR_POOL=1`), ativado `VICTORY_SKIP_WC_LAND=1` + `VICTORY_SKIP_WC_COMPARE=1` (`+FPS` e `-2 GB VRAM`), `VICTORY_L0_MAX_MB=2048` em PCs de 16 GB RAM, `VICTORY_WS_TRIM_MB` e aviso de Memória Virtual (Pagefile) baixa, além de corrigir a URL das listas `skip_*` para a branch `main`.
> - **Botão `IMPORTAR SAVES` na barra lateral:** Importa saves de **`.zip`** ou **pasta** em qualquer estrutura (`7952987A/`, `saves/`, XUID, SCID ou slots `SARC0000~...`/`Player~...`), faz **backup `.zip` automático** dos saves atuais antes de alterar, limpa slots `v<N>` antigos conflitantes para o save importado carregar de primeira e preserva seu `settings.xml`.
>
> **Motor v21 PGO TURBO + Modo HD Turbo (`v2.4.0`):** Atualização completa do motor NVIDIA para **`VIctory-NVIDIA v2026.11.30.01`** (`c71899d9`, `stack9` + PRs `#3838` `UNIFIED_BACK`, `#3850` `MAP_ONCE`, `#3896`) + **PRs comunitários** (`#3476`, `#3500`, `#3501` Wave32 DXIL, `#3502`, `#3686` fix RTX 40/50 `0x887A0006`, `#3958`, `#3974`) + **todos os 11 controles in-memory da engine RAGE 9 (`VIctory-Hydra stage15`)** + **`CardCpu::Lazy`** + **PGO LLVM `x86-64-v3`** + **Modo HD Turbo** (leitura sequencial em slabs de `512 KiB` com singleflight e detecção automática HD/SSD sem precisar de administrador).
>
> **Medido na RTX 3060 12 GB + Ryzen 5 5600GT (6 núcleos, 1080p DLSS 4 Preset K, FrameGen OFF, HUD F3 ON):**
> - **Prisão (`~4.500 draws`, `Ultra K`):** atingiu **`20,8–21,7 FPS` sustentados (`23,1 NATIVE` no HUD, `43,3–48,4 ms/quadro`)** contra `18,94 FPS` na `v20` e `14,74 FPS` na `v19` (**`+47%` sobre a v19**), com `submit_worked` caindo de `50,55 → 38,75 ms` (`-23,3%`), `wait_flights` de `6,5 → 0,1 ms` (`-98,5%`) e iluminação/cabelo intactos (`mean=68,88 / p50=47,00`).
> - **Mundo Aberto (Leonida Keys, `~6.000–6.200 draws`):** mediana saltou de `15,15` (`v20`) para **`16,40 FPS` (`15,86 final12`, `17,7 pico`, `18,7 NATIVE` no HUD)** em `Ultra K` e **`15,95 FPS` média / `21,0 FPS` pico nativo** em `Perf K` (`Modo HD Turbo`), com `preparing final12` caindo de `56,95` (`v19`) → `43,46` (`v20`) → **`37,35 ms`** (`-34,4%`), `copying_back` caindo **`-23,4%`** (`16,45 → 12,60 ms`) e `0` erros. Em CPUs de 8+ núcleos / RTX 40–50 mantém **22–40+ FPS nativos** (e **32–44 FPS** na RTX 3060 / **60–180+ FPS** em RTX 40–50 com FrameGen opcional).
>
> Nenhum arquivo proprietário do jogo ou DLL de terceiros é hospedado neste repositório — o jogo vem da sua instalação local e os SDKs oficiais (Microsoft Direct3D 12 Agility SDK 1.620.2, NVIDIA Streamline/DLSS e AMD FidelityFX SDK v2.4.0) são baixados diretamente das fontes oficiais pelo botão **DEPENDÊNCIAS**.

## Início Rápido (VIctory Engine Deck)

1. Clone ou baixe este repositório (`git clone https://github.com/luiksksk/public-changes-dedsec.git`).
2. Abra **`Iniciar-Victory-Deck.cmd`** com dois cliques (baixa e instala **Python 3.12** e **Pillow** automaticamente se faltarem — ignora o atalho vazio da Microsoft Store).
3. Clique em **`DEPENDÊNCIAS`** (ou **`BAIXAR DEPS!`**) no topo do launcher e depois em **`BAIXAR TUDO FALTANDO`** para baixar automaticamente em 1 clique — **sem precisar de Rust nem Visual Studio**:
   - os runtimes pré-compilados oficiais **`victory.exe`** (NVIDIA RTX / AMD RDNA2+) e **`victory-rx580.exe`** (AMD RX 580 sem Mesh Shaders);
   - o **Direct3D 12 Agility SDK (`D3D12Core.dll`)** oficial da Microsoft;
   - **NVIDIA Streamline + DLSS 4** (para placas RTX) e **AMD FidelityFX SDK v2.4.0** (`FSR` + `FSR 3 Frame Gen 2x` para AMD e NVIDIA).
   *(Opcional: quem quiser compilar o motor **`v21`** completo com `stack9`, PRs de CPU, Wave32 DXIL, 11 patches Hydra RAGE 9, Modo HD Turbo e HUD F3 colorido direto do código-fonte pode rodar [`ferramentas/compilar-v19-e-rx580.ps1`](ferramentas/compilar-v19-e-rx580.ps1) `-Alvo v21`.)*
4. Clique em **`ALTERAR`**, aponte para a pasta do seu jogo (`game_scarlett_master.exe`), escolha o motor da sua placa, rode **`PRÉ-COMPILAR TUDO`** na primeira vez e clique em **`INICIAR JOGO`**.

### Evolução Medida na RTX 3060 12 GB + Ryzen 5 5600GT (1080p, FrameGen OFF)

| Versão | Prisão (Nativo) | Mundo Aberto (Nativo) | `preparing` (Mundo Aberto) | `submit_worked` | `wait_flights` | Erros |
| --- | --- | --- | --- | --- | --- | --- |
| `v19 PGO` | `14,74 FPS` | `12,77 FPS` | `56,95 ms` | `~66,0 ms` | — | `0` |
| `v20 PGO` (`Ultra K`) | `18,94 final12` / `19,5 pico` | `15,09 média` / `15,15 med` / `17,0 pico` | `43,46 ms` | `54,35 ms` | `4,15 ms` | `0` |
| **`v21 PGO` (`Ultra K`)** | **`20,8–21,7 sustentado` (`23,1 HUD`, `21,7 pico`)** | **`16,40 med` / `15,86 final12` / `17,7 pico` (`18,7 HUD`)** | **`37,35 ms` (`-34,4%`)** | **`44,40 ms` (`-18,3%`)** | **`0,10 ms` (`-98%`)** | **`0`** |
| **`v21 PGO` (`Perf K` + HD Turbo `512K`)** | — | **`15,95 média` / `21,0 pico`** | **`39,73 ms`** | **`45,00 ms`** | **`0,10 ms`** | **`0`** |

### Auditoria e Otimização para HD Mecânico (150 MB/s) — **Modo HD Turbo**

GTA VI foi projetado para o SSD NVMe do Xbox Series (2,4 GB/s e 0,1 ms de latência). Em um HD mecânico (150 MB/s sequencial, ~10 ms de *seek* por leitura aleatória), a auditoria do motor identificou **7 gargalos críticos** que causavam congelamentos e quedas para 4–6 MB/s efetivos:

1. **Amplificação de *seek* em leituras aleatórias de `4–256 KiB` nos `.rpf`**: cada leitura aleatória custa ~10 ms de braço mecânico (`~4–6 MB/s` reais mesmo num HD de 150 MB/s).
2. **Competição de leitura + escrita no mesmo prato (`DiskCache` + `VICTORY_CARD_CPU_FILE=1`)**: gravar `20 GB` de cache de streaming ou espelhos de CPU no mesmo HD onde o jogo está lendo trava a cabeça de leitura/escrita.
3. **4 threads concorrentes de I/O disputando 1 único braço mecânico** (`VICTORY_DSTORAGE_IO_CONCURRENCY=4`).
4. **Janela estreita do elevador C-SCAN (`16/4`)** reordenando poucos pedidos antes de mover o braço.
5. **Ausência de *readahead* sequencial alinhado** para agrupar leituras vizinhas dentro do mesmo arquivo `.rpf`.
6. **Paginação no HD em PCs com 16 GB de RAM**: se a RAM lotar, o Windows joga páginas no `pagefile.sys` do HD mecânico.
7. **PCs híbridos (SSD pequeno `C:\` + GTA VI instalado no HD `D:\`/`E:\`)** desperdiçando o SSD do sistema.

**O que o `Modo HD Turbo` (`v21` + Launcher `v2.4.0`) faz automaticamente:**
- **Detecção automática sem admin (`IOCTL_STORAGE_QUERY_PROPERTY`)**: identifica se o disco do GTA VI tem penalidade de *seek* (`SeekPenalty=1`), inclusive através da unidade virtual `G:\` do Xbox (`GetFinalPathNameByHandleW`), e exibe o selo **`HD · Modo HD Turbo`** no painel lateral.
- **`HddSlabCache` (`512 KiB` alinhados + deduplicação *singleflight*)**: transforma dezenas de leituras `.rpf` pequenas em leituras sequenciais alinhadas de `512 KiB` em cache LRU shardeado (`256/384/768 MiB` conforme RAM, com auto-trim se RAM livre `< 2 GiB`).
  - **Medido em HD físico real (`E:\`, `FILE_FLAG_NO_BUFFERING`, 128 leituras de 32 KiB espalhadas):** caiu de **`944,4 ms`** (`4,24 MB/s`) para **`316,8 ms`** (`12,63 MB/s`) — **`2,98×` mais rápido a frio**!
  - **Medido ao vivo dentro do GTA VI (`VICTORY_DSTORAGE_HDD=1`):** eliminou **`69,6%` dos *seeks* no boot** (`7.944` de `11.418`) e **`56,9%` na sessão completa** (`39.175` de `68.859` leituras `.rpf`) com **`0 MB` escritos no disco** e **`15,95 FPS` média / `21,0 FPS` pico nativo**!
- **Serialização de disco (`IO_CONCURRENCY=1`) + C-SCAN ampliado (`128/32`) + `FILE_FLAG_SEQUENTIAL_SCAN`**: apenas 1 leitura física no prato por vez enquanto todos os núcleos da CPU descompactam ZLIB/BCPack em paralelo.
- **Guarda Anti-Thrash & Modo Híbrido SSD+HD**: desativa automaticamente `VICTORY_CARD_CPU_FILE=0` (`CardCpu::Lazy`) e bloqueia o `DiskCache` em HD mecânico; se o PC tiver um SSD (ex: `C:\` com ≥ 25 GiB livres), o launcher roteia o `VICTORY_DSTORAGE_CACHE_DIR` (`20 GB`) automaticamente para o SSD — acelerando o streaming após a primeira passagem sem precisar mover os 110+ GB do jogo!
- **Dicas honestas para quem joga em HD puro:** desfragmente os arquivos `.rpf`, mantenha o arquivo de paginação e o cache de shaders no SSD se tiver um, feche navegador/Discord em PCs de 16 GB RAM e espere carregamentos iniciais mais longos (e possível *pop-in* em alta velocidade se não houver SSD híbrido).

### Recursos Principais do Launcher (`launcher/`)

| Recurso | Descrição |
| --- | --- |
| **Multi-GPU (3 Motores)** | **NVIDIA RTX (`v21 PGO` + `stack9` + Wave32 DXIL + 11 patches Hydra RAGE 9 + Modo HD Turbo + DLSS 2x–6x)**, **AMD RDNA2+** (`Wave64` nativo) e **AMD RX 580 / Sem Mesh Shaders** (`bymsec/victory-rx580`, `THIN=1`, listas `skip_*` anti-travamento, overflow 8 GB e patches de LOD/sombras). |
| **Configurações em 4 Abas** | Menu organizado em **Imagem**, **Tela e Controles**, **Luz e Efeitos (11 controles Hydra RAGE 9: Sombras, Volumetria, LOD, Small Cull, Vegetação/Tesselação)** e **Motor** (**Modo HD Mecânico 150 MB/s**, P-Cores, Placed Order, Pacote Turbo `v21`, Relay, Card Steps, Soft Views, `RO_BAR` ReBAR PCIe 4/5 e troca opcional de `.exe`). |
| **Patch `v21` Completo** | [`patches/VIctory-NVIDIA-v2026.11.30.01-rtx3060-v21.patch`](patches/VIctory-NVIDIA-v2026.11.30.01-rtx3060-v21.patch) sobre `VIctory-NVIDIA v2026.11.30.01` (`c71899d9`): PRs `#3476/#3500/#3501/#3502/#3686/#3958/#3974`, 11 patches Hydra RAGE 9, **Modo HD Turbo (`512 KiB` slabs)**, HUD F3 colorido e `CardCpu::Lazy`. |
| **Aquecimento de Cache** | Botões dedicados **`AQUECER SHADERS`**, **`AQUECER PIPELINES`** e **`PRÉ-COMPILAR TUDO`** com barra de progresso em tempo real, detecção da biblioteca `pipelines/adapters/*/host-pipelines.bin` (`v2026.11.30.01`) e aviso contra cache frio. |
| **Limpeza de RAM (40s)** | Aplica `EmptyWorkingSet` no processo do jogo sob pressão de RAM (`>= 78%` ou `< 5 GiB` livres) para conter vazamento sem causar stutter em PCs com 32 GB+ RAM. |
| **Atualizador pelo GitHub** | Botão **`ATUALIZAÇÕES`** verifica novos commits no repositório `luiksksk/public-changes-dedsec` automaticamente ao abrir e aplica a atualização em 1 clique (via `git pull --ff-only` ou ZIP oficial do GitHub com backup automático, preservando suas configurações, saves e caches). |
| **Gerenciador de Dependências** | Botão **`DEPENDÊNCIAS`** verifica e instala pacotes Python, Microsoft Agility SDK 1.620.2, NVIDIA Streamline + DLSS 4 (Python puro), AMD FidelityFX SDK v2.4.0 e os runtimes oficiais. |

### Prévia da Interface

| NVIDIA RTX (`v21 PGO TURBO`) | AMD RX 580 (`Sem Mesh Shaders`) |
| --- | --- |
| ![Deck NVIDIA](launcher/preview/deck-nvidia.png) | ![Deck RX 580](launcher/preview/deck-rx580.png) |

| Gerenciador de Dependências | Atualizador GitHub |
| --- | --- |
| ![Dependências](launcher/preview/deck-deps.png) | ![Atualizações](launcher/preview/deck-updates.png) |

### Compilação Manual dos Runtimes (Opcional)

Se preferir compilar o motor **`v21`** localmente pelo terminal (requer Git, Rustup e Visual Studio C++ Build Tools):

```powershell
# Compila victory.exe (v21 RTX/RDNA2+ com patch completo + Modo HD Turbo) e victory-rx580.exe (AMD RX 580 sem Mesh Shaders)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\ferramentas\compilar-v19-e-rx580.ps1 -Alvo ambos
```

---

## Histórico e Diagnóstico Técnico Anterior (RTX 3060)

O manual explica como compilar no Windows e iniciar com sua instalação completa do jogo. A variante experimental `CoresPlanas` mostrou parte da rua durante a abertura na RTX 3060. A primeira cutscene com texturas e iluminação completas continua em investigação. [Manual de instalação e uso](MANUAL.md) · [Medições da CPU e da GPU](docs/diagnostico-rtx3060.md)

Scripts para compilar o VIctory no Windows e iniciar a instalação local de GTA VI para Xbox. As variantes de execução e diagnóstico originais usam a revisão `015d45bf`. A sonda HDR usa a revisão `35b054ec`. O Cargo gera o executável na máquina de quem for usar. Os arquivos do jogo vêm da própria instalação. [Base de execução](https://github.com/Marvisak/VIctory/tree/015d45bfff4d82e7afad89afe10dd24e5a402ef8) · [Base da sonda](https://github.com/Marvisak/VIctory/tree/35b054ec038c11bc8a0de66b1eee764b1ad4f101)

## Até onde o jogo chegou

Quem está investigando texturas, iluminação, personagens ou uso da GPU já pode compilar a variante experimental `Materiais` e comparar o resultado com a rua em cores planas. [Guia técnico e medições](docs/materiais-rtx3060.md) · [Issue da equipe](https://github.com/luiksksk/gta6-victory-rtx3060/issues/2)

**Para ver a rua em 3D, use a variante experimental `CoresPlanas`.** Em modo Series X na RTX 3060, a janela mostrou a pista, postes, fios e a estrutura de um prédio com a câmera em movimento. Parte das superfícies continua preta. [Manual de cores planas](MANUAL.md#mostrar-a-rua-em-cores-planas)

Em modo Series X, a variante experimental `Geometria` mostrou na janela uma silhueta humana, cabos e partes da rua. Ela exibe um alvo de cor intermediário do jogo após a primeira submissão de malhas. A iluminação e grande parte do cenário continuam ausentes. Em um teste separado, os shaders locais 2400, 2401 e 2402 passaram pelo validador e pelo driver na integração #414. [Como experimentar](MANUAL.md#ver-a-geometria-da-cena) · [Resultados por shader](docs/geometria-e-wave64.md)

Com GTA VI para Xbox v1.0.2.1 e uma GeForce RTX 3060 de 12 GB, a correção eliminou a piscada periódica nas seis capturas afetadas durante a configuração. O jogo gravou o perfil, passou pela configuração na reinicialização e entrou na primeira missão. A janela mostrou os créditos de abertura sobre fundo preto, com áudio estéreo do jogo. O cenário, os personagens e suas texturas continuaram invisíveis. Movimento, câmera e cinco minutos de jogo no mundo aberto ainda precisam de validação visual.

| Variante | Resultado observado |
| --- | --- |
| `Execucao` | Corrige a tabela de descritores compartilhada pelos shaders. Foi a variante usada para registrar os créditos e o áudio da introdução. |
| `Diagnostico` | Adapta algumas operações Wave64, prepara pipelines observados e captura os primeiros quadros com malhas 3D. No teste isolado do catálogo, a RTX aceitou 25 dos 321 pipelines de compute que a variante padrão perdeu por exigir Wave64. Os 28 primeiros quadros 3D capturados em um ensaio anterior no modo Series X continuaram escuros. |
| `SondaHDR` | Variante de investigação sobre `35b054ec`. Mede as texturas HDR, os argumentos de compute e a composição nos quadros após o letreiro. [Instruções para reproduzir](docs/diagnostico-rtx3060.md#reproduzir-a-sonda) |

## Compilar

Use Windows 10 ou 11 x64, CPU com AVX2 e GPU Direct3D 12 com Shader Model 6.6 e suporte a mesh shaders. Instale o Git, o Rust via rustup para `x86_64-pc-windows-msvc` e as ferramentas de compilação do Visual Studio com a carga de trabalho **Desenvolvimento para desktop com C++** e o Windows SDK.

Abra o PowerShell para baixar e compilar o projeto.

```powershell
git clone https://github.com/luiksksk/gta6-victory-rtx3060.git
cd gta6-victory-rtx3060
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\VIctory.ps1 -Acao Compilar
```

O script busca o commit exato do VIctory, aplica o patch, confere a árvore Git e compila com Rust `1.98.1` e `Cargo.lock`. A opção `RemoteSigned` aplica-se ao processo de PowerShell desse comando. As fontes e a compilação ficam em `%LOCALAPPDATA%\VIctory-RTX3060-Publico`.

## Executar

Ao iniciar, o lançador aguarda a pré-compilação dos shaders identificáveis na instalação. O terminal mostra a porcentagem e quantos shaders o VIctory traduziu ou rejeitou. Na v1.0.2.1, a variante padrão traduziu 22.160 dos 25.985 shaders. O cache fica na máquina do usuário. [Como funciona a preparação](MANUAL.md#3-abra-o-jogo)

Nos 30 segundos após a legenda de localização, os erros e descartes da primeira missão citaram 239 shaders por hash. Para 76 deles, o relatório registrou chamadas descartadas por quadro. A investigação também identificou a que correspondem os números 2400, 2401 e 2402 nas duas contagens do arquivo. [Resultados na RTX 3060](docs/shaders-e-wave64.md) · [Lista dos 239 shaders](docs/shaders-eventos-30s.csv)

Dos 22.160 shaders traduzidos, 21.839 criaram pipeline em testes isolados na placa. Os 321 recusados exigiam Wave64. O validador do Windows SDK também encontrou erros em 179 shaders aceitos pelo driver. [Teste por estágio e por hash](docs/shaders-e-wave64.md#teste-de-todos-os-shaders-traduzidos)

Aponte o lançador para a pasta que contém `game_scarlett_master.exe`. O caminho abaixo é um exemplo.

```powershell
.\Iniciar-VIctory.cmd -PastaJogo "D:\Jogos\GTA VI"
```

Também é possível abrir `Iniciar-VIctory.cmd` com dois cliques e informar a pasta. Cada variante mantém seus próprios saves e configurações em `%LOCALAPPDATA%\VIctory-RTX3060-Publico\dados` e seus arquivos de cache em `cache`.

Para começar com uma cópia de um perfil do VIctory, informe a pasta que contém a subpasta do título `7952987A`. Na primeira execução, o lançador copia `saves` e `storage\settings` para o perfil da variante. Nas seguintes, use apenas `-PastaJogo`.

```powershell
.\Iniciar-VIctory.cmd -PastaJogo "D:\Jogos\GTA VI" -PerfilOrigem "D:\Perfis\VIctory\data"
```

## Investigar a tela preta

Compile a variante de diagnóstico e confira a configuração antes de abrir o jogo. O parâmetro `-Console series-s` permite repetir o ensaio nesse modo na mesma placa.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\VIctory.ps1 -Acao Compilar -Variante Diagnostico
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\VIctory.ps1 -Acao Config -Variante Diagnostico -PastaJogo "D:\Jogos\GTA VI"
```

Para registrar a imagem apresentada e os alvos de cor intermediários, execute os comandos abaixo em uma sessão do PowerShell.

```powershell
$capturas = Join-Path $env:LOCALAPPDATA ("VIctory-RTX3060-Publico\capturas\" + (Get-Date -Format yyyyMMdd-HHmmss))
New-Item -ItemType Directory -Path $capturas | Out-Null
$env:VICTORY_CAPTURE = $capturas
$env:VICTORY_CAPTURE_MESH_FRAMES = "16"
$env:VICTORY_DUMP_MESH_TARGETS = "1"
$env:VICTORY_QUEUE_TRACE = "1"
.\Iniciar-VIctory.cmd -Variante Diagnostico -Console series-s -PastaJogo "D:\Jogos\GTA VI"
```

Os arquivos `frame-N.png` registram os quadros apresentados. Os nomes com `mesh-rtv` identificam alvos de cor de uma etapa anterior. No ensaio em modo Series S, um desses alvos tinha pixels coloridos, e os 16 quadros apresentados continuaram escuros.

## Origem e licença

Os patches modificam o VIctory, de Marvisak e colaboradores. Os scripts e as modificações publicados aqui seguem a mesma licença, **GPL-3.0-or-later**. [Projeto VIctory](https://github.com/Marvisak/VIctory) · [Texto da licença](LICENSE)
