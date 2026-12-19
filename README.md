# Bebezão Cuts — Lyric Video Maker, 100% local

Gerador de **lyric videos** com batida, legendas do Whisper e efeitos,
com interface web em `localhost`. Roda no PC (Linux/Windows) e no
celular — com o backend rodando no **Termux** (Android) ou no PC.
Estilo "Ready": escolha um trecho da música e gere um lote de
variações para postar no Reels/TikTok/Shorts.

Nada vai para a nuvem: áudio, vídeo e legendas ficam na sua máquina.
Sem GPU: o modelo Whisper padrão é o `tiny`, e o processamento é em
stream/chunks pelo ffmpeg.

## O que ele faz

1. **Áudio & Batida** — upload da mixagem final + vocal isolado
   (opcional, prioritário para o Whisper). Detecta BPM, beats e picos
   de energia (librosa, com fallback numpy — funciona sem librosa).
2. **Trecho** — recorte o trecho da música (15 s / 30 s / 60 s ou
   início/fim livre). O render usa só esse trecho: áudio, batidas,
   legendas e card de encerramento são recortados juntos.
3. **Mídia & Efeitos** — vídeos/imagens de base cortados na batida,
   squash & stretch (comprimir/esticar), zoom progressivo, shake na
   batida, card de encerramento com imagem + título/artista, saída
   9:16 / 16:9 / 1:1 / 4:5 / personalizada. E ainda: **YOLO**
   centralizando a pessoa no corte 9:16 (ou posição manual do
   corte), **nitidez + ruído/grão**, **flash na batida** e **cortes
   de salto na batida** (ver abaixo).
4. **Legendas & Fontes** — transcrição do Whisper editável linha a
   linha (texto, tempos, dividir/mesclar, adicionar/remover),
   importar/exportar `.srt` / `.json`, fonte condensada padrão
   (estilo Bebas/Oswald) branca com contorno/sombra, upload de
   `.ttf`/`.otf` e presets de estilo.
5. **Renderizar & Baixar** — renderização real com ffmpeg
   (`filter_complex`, ASS queimado nas legendas), barra de progresso
   e logs, `.mp4` final em `output/` com botão de download.
6. **Lote** — gera 2–4 variações do mesmo trecho de uma vez
   (uma por vez, para não pesar no Termux). A variação 1 é sempre a
   sua configuração; as outras mudam corte, squash, shake, zoom,
   intervalo mínimo e a ordem das mídias. **Regenerar** sorteia
   outras alternativas, cada uma com seu botão de download.

## Importar do YouTube por URL

Nas abas **Áudio** e **Mídia** dá p/ colar um link do YouTube em vez
de enviar arquivo (usa o `yt-dlp`, já nos requirements e no APK):

- **Áudio → "Baixar como mix"**: baixa o melhor áudio, converte p/
  MP3 com o ffmpeg do app e já deixa como mixagem — depois é só
  **Analisar batida + transcrever** (duração e trecho já vêm certos).
- **Mídia → "Baixar fundo"**: baixa MP4 até **720p** (preferindo
  h264/aac p/ não pesar no celular; o ffmpeg junta vídeo+áudio
  quando precisa) e o vídeo entra na lista de mídias e no preview.

Limites: só links `youtube.com` / `youtu.be` / `music.youtube.com`,
**um vídeo por vez** (playlist é recusada; link de vídeo dentro de
playlist baixa só aquele vídeo), até **30 min** (áudio até 100 MB,
fundo até 300 MB). Vídeo privado, com restrição de idade/login ou
indisponível dá erro claro na tela, sem travar o app. Baixe só
conteúdo que você tem direito de usar — o arquivo fica local, igual
aos uploads. Se o `yt-dlp` não estiver instalado, a GUI avisa na
hora de importar (`pip install yt-dlp`) e o resto segue normal.

## Estrutura

```
acocuts/
├── run.py / run.sh / run.bat   # entrar: python run.py
├── src/                        # app.py (FastAPI), audio, beat, whisper_client,
│                               # subtitles, render, effects, fonts, utils, yolo_center
├── requirements-optional.txt   # opcionais: Whisper, YOLO, separação de vocal
├── static/                     # index.html, app.js, style.css (GUI)
├── presets/                    # default.json, rosario.json, acoguibo.json
├── assets/fonts/               # suas fontes .ttf/.otf (ver abaixo)
├── assets/models/              # yolov8n.onnx (YOLO, 12,8 MB)
├── output/                     # vídeos finais
└── temp/                       # uploads e intermediários
```

## Instalação

### Pré-requisito em todos os sistemas: ffmpeg + ffprobe

| Sistema | Comando |
|---|---|
| Linux (Debian/Ubuntu) | `sudo apt install ffmpeg python3 python3-venv` |
| Termux (Android) | `pkg install python ffmpeg` |
| Windows | Baixe o ffmpeg em https://www.gyan.dev/ffmpeg/builds/ e coloque a pasta `bin` no PATH (ou defina `FFMPEG_BIN`) |

### Linux / Termux

```bash
bash setup_linux.sh        # ou: bash setup_termux.sh   (no Termux)
python3 run.py             # abre http://127.0.0.1:8000
```

### Windows

```bat
setup_windows.bat
python run.py
```

Depois abra **http://127.0.0.1:8000** no navegador.
No celular, com o backend no Termux: abra o mesmo endereço no
navegador do celular. Se quiser acessar do PC na mesma rede, rode
com `python run.py --host 0.0.0.0` (só em rede confiável).

### Python recomendado: 3.12 ou 3.13

O app precisa de Python 3.10+. Mas **recomendado: 3.12 ou 3.13**.
No **Python 3.15** o `onnxruntime` ainda não tem wheel (dez/2026):
o `pip install` dos opcionais falha com `ResolutionImpossible`
(`onnxruntime: no matching distributions available for your
environment`) — e, na versão antiga, isso travava a instalação
inteira, porque o Whisper estava no `requirements.txt`. Agora o
núcleo instala separado e o app abre mesmo sem os opcionais:
**Whisper, separação de vocal e YOLO ficam indisponíveis** (a GUI
avisa o que falta) e a batida usa o motor numpy. Para ter tudo,
instale o Python 3.13 e rode o setup de novo.

## Pacotes Python

```bash
pip install -r requirements.txt          # núcleo (GUI + batida com librosa)
pip install -r requirements-optional.txt # opcionais (Whisper + YOLO + separação de vocal)
pip install -r requirements-lite.txt     # leve (só a GUI; sem librosa)
```

Os setups já fazem isso nessa ordem: instalam o núcleo primeiro
(se falhar, abortam com erro claro) e depois tentam os opcionais
com tolerância a falha — se o opcional não instalar, o app abre
mesmo assim.

- **Sem faster-whisper**: a GUI avisa e você pode importar legendas
  `.srt`/`.json` manualmente na aba Legendas.

## Letra pronta + Whisper sincroniza (gera o SRT)

Na aba **Legendas**, em "Letra pronta — o Whisper sincroniza e gera
o SRT": cole a letra (uma linha por verso) ou carregue um arquivo
`.txt`/`.srt`/`.lrc`, escolha o idioma e clique em **Sincronizar
letra com o Whisper**. O Whisper ouve o áudio (vocal isolado, se
houver; senão o mix) só para achar o tempo de cada linha — o texto
das legendas é o da letra colada, ele não reescreve nada. A própria
letra vai como dica (`initial_prompt`) para o Whisper reconhecer voz
cantada/autotune. O resultado cai na tabela de legendas com a
porcentagem de palavras casadas; dá para ajustar os tempos na mão,
exportar o `.srt` ou renderizar direto. Modelo `small` ou maior
sincroniza bem melhor que o `tiny`. Se você já tem um `.srt` com os
tempos certos e quer usar os tempos como estão, use "Importar
.srt/.json" — colar o `.srt` na caixa da letra ignora os tempos dele
e sincroniza de novo pelo áudio.
- **Sem librosa**: a análise de batida usa o fallback numpy/scipy
  (a GUI mostra qual motor foi usado).

## Fontes

O estilo padrão é uma fonte **condensada alta** (estilo Bebas/Oswald),
branca com contorno e sombra escuros, centralizada embaixo.

Fontes já embutidas em `assets/fonts/` (todas gratuitas, licença OFL):
Oswald, **Rubik Glitch, Nosifer, Creepster, Pirata One, Rubik Spray Paint,
New Rocker, Eater, Sedgwick Ave Display** (underground) e **Liberation Sans**
— que é a equivalente livre da **Arial** (mesmas medidas, mesmo visual).
A Arial de verdade é da Microsoft e não pode ser redistribuída; se quiser
ela mesma, suba o próprio `.ttf` pela aba Legendas & Fontes.

Como a Bebas Neue / Oswald são gratuitas (licença OFL) mas não vão
embutidas no projeto, baixe uma e coloque em `assets/fonts/`:

- Bebas Neue: https://fonts.google.com/specimen/Bebas+Neue
- Oswald: https://fonts.google.com/specimen/Oswald

Ou faça upload de qualquer `.ttf`/`.otf` pela aba Legendas & Fontes.
Sem fonte instalada, o projeto usa a melhor fonte condensada do
sistema (ou DejaVu Sans como último recurso).

**Esticar a letra:** na aba Legendas & Fontes há "Esticar letra —
largura %" e "altura %" (ScaleX/ScaleY do ASS, 100 = normal). O preset
**Açoguibo** usa 90 × 135: letra alta e estreita, como no print do
TikTok do açoguibo.

## Centralizar na pessoa (YOLO) + efeitos estilo Juliano

Na aba **Mídia & Efeitos**, tudo desligado por padrão:

- **Centralizar na pessoa (YOLO)** — o corte 9:16 acompanha a
  pessoa no vídeo, em vez de ficar travado no centro (o corte
  centralizado descarta 68% da largura e corta quem não está no
  meio). Usa YOLOv8n via **onnxruntime** (sem torch/ultralytics):
  `pip install -r requirements-optional.txt`. O modelo
  `yolov8n.onnx` (12,8 MB) já vai no repo em `assets/models/` —
  se faltar, baixa sozinho na primeira ativação.
  Amostragem de 1 fps, maior caixa, confiança ≥ 0,5, mediana móvel
  + EMA contra tremor; sem detecção, mantém o último corte; sem
  onnxruntime/modelo, cai silenciosamente para o corte centralizado.
  Pesos YOLOv8: licença **AGPL-3.0** (Ultralytics).
  **Limitação real:** no vídeo noturno a detecção é ruidosa (caixas
  largas, quadros sem detecção) — por isso a suavização e o fallback
  existem. O wheel onnxruntime aarch64 no Termux **não foi testado**:
  até testar no celular, trate como recurso opcional de PC.
- **Posição manual do corte** — slider 0–100% (0 = esquerda,
  50 = meio, 100 = direita). Vale quando o YOLO está desligado.
- **Preview — automático × manual, item por item** (pedido do
  Juliano/Açoguibo) — na aba Mídia & Efeitos, um preview 9:16
  (acompanha a resolução escolhida) mostra o vídeo/imagem, a
  legenda e a imagem/card. Cada item tem seu seletor
  **Automático/Manual**: enquadramento (manual = arrastar o vídeo
  no preview + zoom), esticar verticalmente (manual = arrastar as
  bordas roxas de cima/baixo ou o slider), legenda (manual =
  arrastar a legenda p/ altura que quiser, sempre centrada) e
  imagem/card (manual = arrastar a imagem). O que ficar automático
  continua como antes — dá p/ misturar (ex.: enquadrar manual com
  legenda automática, ou esticar manual com YOLO). Preview e
  render usam a mesma conta, então o que você enquadra é o que sai.
- **Áudio de entrada** — mixagem e vocal aceitam **.wav** e
  **.mp3** (e .m4a/.aac/.ogg/.opus/.flac); formato fora disso é
  recusado no upload com erro claro.
- **Nitidez + ruído/grão** — filtros ffmpeg `unsharp` e `noise`,
  sempre **nessa ordem** (primeiro a nitidez, depois o ruído),
  com intensidade ajustável (0 = desligado). É o efeito do vídeo
  do Juliano (27 s, grão pesado + nitidez). Aplicado no vídeo todo
  **antes** das legendas, para a letra continuar limpa por cima.
- **Flash na batida** — o brilho dispara brevemente a cada beat
  (decai em ~0,12 s), com intensidade ajustável.
- **Cortes de salto na batida** — a cada beat o vídeo de fundo
  salta pra frente no tempo (mostra 1 trecho, pula N), então a
  imagem vai mudando sem parar; ao chegar no fim do vídeo, ele
  recomeça do início. O fator de salto (1–4×) controla quanto pula.

Com o YOLO ou o salto ligados, o vídeo de fundo passa a avançar no
tempo junto com a música (antes, cada segmento recomeçava do início
do vídeo). Com tudo desligado, o comportamento é exatamente o de
antes.

## Isolar o vocal com IA (opcional)

Na aba Áudio & Batida, o checkbox **"Isolar vocal com IA antes do
Whisper"** separa o vocal do mix com MDX-Net (`audio-separator`,
modelo UVR-MDX-NET-Voc_FT) e o Whisper transcreve só o vocal limpo.
Vocal enviado manualmente continua tendo prioridade; sem o checkbox,
o Whisper usa o mix como antes.

Custo real medido (música de 100 s, nesta VM, CPU): separação
**3m41s no total (3m27s só a inferência), pico de ~3,2 GB de RAM**,
modelo de 64 MB baixado uma vez. Não é barato: no celular, só vale
a pena com bastante RAM livre — se falhar, o app avisa e usa o mix.
O pacote `audio-separator` importa torch (só p/ importar; a inferência
MDX é convertida p/ torch CPU), então o torch CPU precisa estar
instalado (`pip install torch --index-url https://download.pytorch.org/whl/cpu`).
Por isso ele vai **só no `requirements-optional.txt`**, nunca no
`requirements.txt` nem no `requirements-lite.txt`. No Termux pode não haver wheel de torch p/
ARM — nesse caso a separação fica indisponível e o app segue no mix.

## Fluxo de uso (resumo)

1. Aba 1: envie a mixagem (+ vocal isolado, se tiver) → **Analisar
   batida + transcrever** → escolha o **trecho** (15/30/60 s ou livre).
2. Aba 2: envie vídeos/imagens, ajuste efeitos, resolução e o card
   de encerramento (o preset **Rosário** já traz o exemplo
   “Rosário — Acoguibo” com squash + shake).
3. Aba 3: revise as legendas, edite texto/tempos, escolha a fonte.
4. Aba 4: **Renderizar** → acompanhe a barra/logs → **Baixar .mp4** —
   ou **Gerar lote** (2–4 variações) e baixar cada uma; **Regenerar lote**
   para outras alternativas do mesmo trecho.

## Solução de problemas

- **"ResolutionImpossible ... onnxruntime: no matching distributions" (Python 3.15)**: o onnxruntime ainda não tem wheel para o Python 3.15 (dez/2026). Na versão antiga o `requirements.txt` incluía o Whisper (que depende de onnxruntime) e a instalação inteira travava. Corrigido: o núcleo não inclui mais os opcionais — baixe o projeto de novo (ou `git pull`) e rode o setup. Para ter Whisper/YOLO/separação de vocal, use o Python 3.13.
- **“Installing pip is forbidden, this will break the python-pip package” (Termux)**: era o `setup_termux.sh` tentando `pip install --upgrade pip` — o pip do Termux é gerenciado pelo `pkg` e não pode ser atualizado por ele mesmo. Corrigido: o script novo não atualiza o pip. Se você já baixou o zip antigo, não precisa baixar de novo — rode só isto na pasta do projeto:
  ```bash
  pip install -r requirements-lite.txt
  python run.py
  ```
  Se o pip reclamar de ambiente gerenciado, use `pip install --break-system-packages -r requirements-lite.txt`.
- **“ffmpeg não encontrado”**: instale o ffmpeg (tabela acima) e
  reabra o terminal. A GUI mostra o erro e não finge que renderizou.
- **Whisper lento no Termux**: use o modelo `tiny` (padrão). O
  primeiro uso baixa o modelo uma vez (~40 MB).
- **Vídeo sem legendas**: confira se há linhas na aba Legendas antes
  de renderizar; legendas vazias = vídeo sem ASS.
- **Sem som no final**: confira se a mixagem enviada é o áudio final
  (é ela que vira a trilha do `.mp4`).

## Licença

GPLv3 — ver `LICENSE`. Quem mexer e distribuir tem que abrir o código também.


## Preset “I won't” — lyric kinetic pixel + beat

Botão **Carregar preset “I won't”** (aba Mídia & Efeitos), arquivo
`presets/i-wont.json`: letra pixelada VT323 palavra por palavra
pulando de posição/tamanho/rotação (kinetic, determinístico),
branco por padrão — **cores nas palavras** é toggle opcional
(`kinetic_colors`, desligado no preset) — e **emojis quando a
palavra combina** (`kinetic_emoji`, ligado: noite 🌙, estrada 🛣️,
coração ❤️…; mapa em `src/subtitles.py`, sem emoji aleatório),
fundo serrilhado (`pixelate` 4×, neighbor), cortes no beat
(`min_cut` 0,28 s) com salto 2×, flash na batida, **boom** no grave
(punch-zoom que decai em ~0,09 s a cada segmento/beat), nitidez
antes do grão e saída a **60 fps**. Tudo também dá pra ligar na mão
no fieldset do preset. A fonte VT323 (OFL) vai em `assets/fonts/`.

## Fonte da interface

A interface usa **InterVariable 4.1** embutida em `static/fonts/`
(normal + itálica), alternativa livre de desenho parecido com a
Apple San Francisco — a SF Pro é proprietária da Apple e não pode
ser redistribuída com o Bebezão Cuts. Em aparelho Apple, a pilha CSS usa
`-apple-system` primeiro, ou seja, a SF Pro real do sistema; nos
outros, cai na Inter local, sem depender de internet. Licença:
**SIL Open Font License 1.1**, texto completo em
`static/fonts/Inter-LICENSE.txt` (uso, incorporação e redistribuição
com o software permitidos; não vender a fonte sozinha).

## Animações e composição (estilo Apple)

A interface segue a composição do iOS: título grande que compacta ao
rolar, segmented control grudado no topo com material translúcido
(blur + saturação) e thumb que escorrega entre as abas, cartões
agrupados squircle e seções avançadas fechadas até tocar. O movimento
usa as curvas da Apple — spring do "sheet"
(`cubic-bezier(.32,.72,0,1)`) e desaceleração longa
(`cubic-bezier(.22,1,.36,1)`): troca de aba desliza na direção do
fluxo com os cartões em cascata, seções expansíveis abrem com altura
animada, botão encolhe ao apertar e volta com spring, switch estica
o thumb ao apertar, slider tem thumb branco que cresce ao arrastar e
a barra de progresso do render desliza com brilho. Quem ativa
"reduzir movimento" no sistema (`prefers-reduced-motion`) recebe a
interface praticamente sem animação.

## Preview em todas as telas, preset e cache de render

O painel **Preview** fica fixo ao lado do conteúdo (no celular,
grudado sob as abas em versão compacta) e acompanha as quatro abas:
na Áudio mostra os beats e o trecho, na Mídia é o palco de
enquadramento, nas Legendas a linha atual com a **fonte de verdade**
(carregada no navegador) e no Renderizar o plano de cache. Trocar
fonte, texto, cor ou posição da legenda muda **na hora no preview,
sem renderizar nada**; clicar numa linha da tabela mostra ela no
preview e editar o texto já reflete.

No painel também fica o **seletor de preset**: escolheu o preset,
aparece a descrição e a lista **"O que dá pra fazer"** com tudo que
está ligado (corte, kinetic, boom, serrilhado, legenda…) e o custo
de cada mudança. Mexer em qualquer controle na mão vira
"Personalizado (base: …)".

**Cache em duas camadas** — só renderiza o que é totalmente
necessário. O render é dividido em *fundo* (o pesado: segmentos no
beat, YOLO, zoompan, squash, pixelate, nitidez, grão, boom/flash) e
*composição final* (o leve: card, legenda queimada, fade e áudio
sobre o fundo pronto), guardados em `cache/`:

- **Nada mudou** → o vídeo final vem do cache, nada renderiza.
- **Só fonte/texto/cor/posição da legenda, card ou áudio** → fundo
  reaproveitado, só a composição roda (segundos).
- **Mídia, corte, efeito de fundo, resolução, fps ou trecho** → aí
  sim o fundo renderiza de novo (e fica guardado).

Antes de renderizar, o selo no preview e a aba Renderizar dizem o
plano ("pronto no cache" / "só legenda/card" / "render completo"),
o botão muda de nome conforme o custo, e dá p/ **limpar o cache**
ou marcar **"Renderizar do zero"** p/ ignorar. A chave é um hash da
configuração + impressão digital dos arquivos (tamanho/mtime), então
trocar o arquivo de mídia/áudio/fonte invalida sozinho.

## Executável Linux/Windows e APK Android (GitHub Actions)

`.github/workflows/build-executables.yml` gera os três prontos p/
usar, sem instalar Python nem ffmpeg:

| Sistema | Arquivo | Como |
|---|---|---|
| Linux x64 | `bebezao-cuts-linux-x64` | executável único (PyInstaller), ffmpeg estático embutido; clique duplo abre o navegador na interface |
| Windows x64 | `bebezao-cuts-windows-x64.exe` | idem, ffmpeg gyan.dev embutido |
| Android arm64 | `bebezao-cuts-android-arm64.apk` | app com Python embutido (Chaquopy) + WebView; servidor local dentro do app, ffmpeg estático arm64 dentro do APK |

Rode em **Actions → Build executáveis → Run workflow** e baixe os
artifacts, ou empurre uma tag `vX.Y.Z` p/ publicar os três numa
Release. Os três levam a base leve (`requirements-lite.txt`): GUI
completa, preview, cache e batida pelo motor numpy — **sem Whisper,
YOLO e librosa** (sincronizar letra e centralizar na pessoa seguem
no uso via código-fonte/Termux com os opcionais). Dados do usuário
(output/temp/cache) vão p/ a pasta de dados do sistema
(`~/.local/share/BebezaoCuts`, `%LOCALAPPDATA%\BebezaoCuts`, ou o
armazenamento privado do app no Android), nunca p/ dentro do
executável. Build local do desktop:
`pip install -r requirements-lite.txt pyinstaller` e
`pyinstaller packaging/bebezao-cuts.spec`.

O APK é assinado sempre com a **mesma chave** (secrets
`BEBEZAO_KEYSTORE_*`/`BEBEZAO_KEY_*` do Actions; fingerprint
SHA-256 do certificado
`20:7C:33:EC:D7:CA:EF:FE:7C:62:E0:AF:E6:33:B1:69:A5:41:C5:77:EA:41:7A:3B:4B:CC:C7:98:73:2E:A6:98`),
p/ o Android aceitar atualizar por cima da versão instalada.
APKs antigos (até a v1.2) foram assinados com chave debug gerada
em cada build do CI: p/ sair deles p/ a v1.4+, desinstale o app
uma vez e instale o APK novo — daí em diante, atualiza por cima.

## Personalização e temas

O botão **⚙ Configurações** abre a personalização da interface: tema,
cor de destaque, animações ligadas/desligadas e interface compacta.
Tudo fica salvo no aparelho (localStorage), sem conta e sem servidor.

Temas: **iOS moderno**, **iOS skeuomorphic** (a época das coisas de
verdade: brilho, textura e botões-objeto), **macOS Aqua**, **BeOS**
(aba amarela e bevel) e **GNOME/Adwaita**. As referências de época
foram estudadas nos guias de interface preservados pelo
[Aresluna](https://aresluna.org/ui-style-guides/); o visual aqui é
recriação própria em CSS, sem copiar PDFs, assets ou código de lá.

## Selects estilo iOS e performance no celular

Nenhum select abre mais o diálogo nativo do Android: todos viraram
botão pull-down estilo iOS (valor + chevrons) que abre uma sheet de
baixo p/ cima, com grabber (arrastar p/ baixo fecha), checkmark na
opção atual, Cancelar separado e alvos de toque grandes. Por baixo,
o `<select>` continua no DOM escondido — valor e eventos não mudam.

Performance (meta 60fps no celular): animações só com
`transform`/`opacity` (compositor, sem layout/paint por frame) —
thumb das abas, switch, sheet e barra de progresso incluídos;
`backdrop-filter` desligado no mobile (material sólido, o blur era o
maior custo no WebView); preview e lista de capacidades coalescidos
por `requestAnimationFrame`; scroll com throttle por frame; no
Android, WebView com aceleração de hardware e pré-raster.
