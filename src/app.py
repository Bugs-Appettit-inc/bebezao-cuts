"""Servidor web local (FastAPI + Uvicorn) — GUI em localhost.

Roda em http://127.0.0.1:8000 por padrão. Sem nuvem, sem conta,
sem enviar nada para fora: uploads ficam em temp/ e o vídeo em output/.
No celular, rode o backend no Termux e abra o endereço no navegador
do próprio celular (ou do PC na mesma rede, com --host 0.0.0.0).
"""
from __future__ import annotations

import json
import random
import threading
import traceback
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .audio import pick_transcription_source, to_wav_16k_mono
from .beat import analyze_beats, cut_points
from .fonts import DEFAULT_STYLE, list_fonts, load_preset, resolve_font_path, save_preset
from .render import cache_paths, cache_stats, clear_cache, render_job
from .subtitles import (add_line, align_lyrics, from_json, from_srt,
                        merge_lines, parse_lyrics_input, remove_line,
                        split_line, to_json, to_srt)
from .utils import (BASE_DIR, OUTPUT_DIR, PRESETS_DIR, TEMP_DIR,
                    USER_FONTS_DIR, find_tool, new_job_id, probe_duration,
                    safe_filename, tools_status)
from .whisper_client import transcribe, whisper_available
from .youtube_import import (YoutubeImportError, download_youtube,
                             validate_youtube_url, youtube_available)

app = FastAPI(title="Bebezão Cuts (local)")

# Estado em memória (um projeto por vez — simples e suficiente p/ uso local).
STATE: dict = {
    "job_id": new_job_id(),
    "mix": None, "vocal": None, "vocal_ai": None, "media": [], "overlay_image": None,
    "beats": [], "bpm": 0.0, "beat_engine": None,
    "duration": 0.0, "snippet_start": 0.0, "snippet_end": None,
    "subtitles": [], "transcription_source": None,
    "style": dict(DEFAULT_STYLE),
    "status": "idle", "progress": 0, "logs": [], "output": None, "error": None,
    "batch": [], "batch_status": "idle", "batch_id": None, "batch_error": None,
    # Importação do YouTube (thread própria; um download por vez).
    "youtube": {"status": "idle", "kind": None, "progress": None,
                "message": "", "title": None, "name": None, "error": None,
                "duration": None, "media": []},
}
STATIC_DIR = BASE_DIR / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def no_cache_ui(request, call_next):
    """UI nunca em cache: sem isto a WebView do Android servia o
    CSS/JS da versão anterior do APK e o preview voltava a ficar
    sobreposto mesmo com o app atualizado (vídeo do Mateus)."""
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    return resp


def log(msg: str) -> None:
    STATE["logs"].append(msg)
    STATE["logs"] = STATE["logs"][-200:]


@app.get("/")
def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
def health():
    return {"ok": True, "ffmpeg_ok": bool(find_tool("ffmpeg"))}


@app.get("/api/status")
def status():
    return {**tools_status(), "state": {
        "job_id": STATE["job_id"], "status": STATE["status"],
        "progress": STATE["progress"], "logs": STATE["logs"][-30:],
        "output": STATE["output"], "error": STATE["error"],
        "bpm": STATE["bpm"], "beats": STATE["beats"][:200],
        "beat_engine": STATE["beat_engine"],
        "has_mix": bool(STATE["mix"]), "has_vocal": bool(STATE["vocal"]),
        "mix_name": Path(STATE["mix"]).name if STATE["mix"] else None,
        "youtube": STATE["youtube"],
        "media": [Path(m).name for m in STATE["media"]],
        "subtitles_count": len(STATE["subtitles"]),
        "transcription_source": STATE["transcription_source"],
        "duration": STATE["duration"],
        "snippet_start": STATE["snippet_start"],
        "snippet_end": STATE["snippet_end"],
        "batch_status": STATE["batch_status"],
        "batch": STATE["batch"],
    }}


# Áudio de entrada: .wav e .mp3 são os pedidos (Juliano/Açoguibo);
# os outros formatos comuns também entram — quem decodifica é o
# ffmpeg (batida, Whisper e render), então nada muda no pipeline.
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac"}


@app.post("/api/upload")
async def upload(kind: str = Form(...), file: UploadFile = File(...)):
    """kind: mix | vocal | media | overlay | font"""
    name = safe_filename(file.filename or "arquivo")
    if kind in ("mix", "vocal") and Path(name).suffix.lower() not in AUDIO_EXTS:
        return JSONResponse(
            {"ok": False,
             "error": f"Formato de áudio não aceito: {name}. Envie .wav ou .mp3 "
                      f"(também aceita .m4a, .aac, .ogg, .opus e .flac)."},
            status_code=400)
    if kind == "font":
        dst = USER_FONTS_DIR / name
    elif kind == "media":
        dst = TEMP_DIR / f"media-{new_job_id()}-{name}"
    elif kind == "overlay":
        dst = TEMP_DIR / f"overlay-{name}"
    else:
        dst = TEMP_DIR / f"{kind}-{name}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    data = await file.read()
    dst.write_bytes(data)
    if kind == "mix":
        STATE["mix"] = str(dst)
    elif kind == "vocal":
        STATE["vocal"] = str(dst)
    elif kind == "media":
        STATE["media"].append(str(dst))
    elif kind == "overlay":
        STATE["overlay_image"] = str(dst)
    log(f"Upload {kind}: {name} ({len(data) // 1024} KB)")
    return {"ok": True, "kind": kind, "name": name, "path": str(dst)}


# --- Importar do YouTube por URL -------------------------------------
# Áudio vira o mix; vídeo vira mídia de fundo (MP4 até 720p). Roda em
# thread p/ não travar a UI; a GUI consulta /api/youtube/status.
_YT_LOCK = threading.Lock()


def _run_youtube_import(kind: str, url: str, job_id: str) -> None:
    yt = STATE["youtube"]

    def on_progress(pct, message):
        yt["progress"] = pct
        yt["message"] = message

    try:
        result = download_youtube(kind, url, TEMP_DIR, job_id,
                                  on_progress=on_progress)
        if kind == "audio":
            STATE["mix"] = result["path"]
            # Áudio novo = análise antiga não vale mais: zera beats e
            # trecho p/ duração inteira (o próximo passo é Analisar).
            STATE["beats"], STATE["bpm"], STATE["beat_engine"] = [], 0.0, None
            STATE["duration"] = probe_duration(result["path"]) or \
                float(result.get("duration") or 0.0)
            STATE["snippet_start"] = 0.0
            STATE["snippet_end"] = STATE["duration"] or None
            STATE["transcription_source"] = None
            yt["duration"] = STATE["duration"]
            log(f"YouTube (áudio): '{result['title']}' virou o mix "
                f"({STATE['duration']:.1f}s) — agora toque em Analisar.")
        else:
            if result["path"] not in STATE["media"]:
                STATE["media"].append(result["path"])
            yt["duration"] = result.get("duration")
            log(f"YouTube (fundo): '{result['title']}' entrou nas mídias "
                f"({len(STATE['media'])} no total).")
        yt.update({"status": "done", "progress": 100,
                   "message": "Pronto!", "title": result["title"],
                   "name": result["name"], "error": None,
                   "media": [Path(m).name for m in STATE["media"]]})
    except YoutubeImportError as e:
        yt.update({"status": "error", "error": str(e),
                   "message": str(e), "progress": None})
        log(f"YouTube: importação falhou — {e}")
    except Exception as e:  # nunca derruba o app por causa do download
        yt.update({"status": "error", "progress": None,
                   "error": f"Falha inesperada ao importar: {e}",
                   "message": f"Falha inesperada ao importar: {e}"})
        log(f"YouTube: erro inesperado — {e}\n{traceback.format_exc(limit=3)}")
    finally:
        _YT_LOCK.release()


@app.post("/api/youtube/import")
def youtube_import(payload: dict):
    """{kind: 'audio'|'media', url}: baixa em thread, status consultável."""
    kind = str(payload.get("kind") or "")
    if kind not in ("audio", "media"):
        return JSONResponse({"ok": False, "error": "Tipo de importação inválido."},
                            status_code=400)
    try:
        canonical = validate_youtube_url(str(payload.get("url") or ""))
    except YoutubeImportError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    if not youtube_available():
        return JSONResponse(
            {"ok": False,
             "error": "O importador do YouTube (yt-dlp) não está instalado "
                      "nesta versão. Atualize o app ou rode: pip install yt-dlp"},
            status_code=503)
    if not find_tool("ffmpeg"):
        return JSONResponse(
            {"ok": False,
             "error": "ffmpeg não encontrado — ele é necessário p/ importar "
                      "do YouTube. Instale o ffmpeg (ver README)."},
            status_code=400)
    if not _YT_LOCK.acquire(blocking=False):
        return JSONResponse(
            {"ok": False,
             "error": "Já tem um download do YouTube em andamento — "
                      "espere ele terminar."},
            status_code=409)
    job_id = new_job_id()
    STATE["youtube"] = {"status": "downloading", "kind": kind,
                        "progress": None, "message": "Baixando do YouTube…",
                        "title": None, "name": None, "error": None,
                        "duration": None,
                        "media": [Path(m).name for m in STATE["media"]]}
    log(f"YouTube: importando {'áudio (mix)' if kind == 'audio' else 'fundo MP4'} de {canonical}")
    threading.Thread(target=_run_youtube_import,
                     args=(kind, canonical, job_id), daemon=True).start()
    return {"ok": True, "status": "downloading", "kind": kind}


@app.get("/api/youtube/status")
def youtube_status():
    return {"ok": True, **STATE["youtube"],
            "media": [Path(m).name for m in STATE["media"]],
            "mix_name": Path(STATE["mix"]).name if STATE["mix"] else None,
            "duration": STATE["duration"],
            "snippet_start": STATE["snippet_start"],
            "snippet_end": STATE["snippet_end"]}


@app.get("/api/mix/file")
def mix_file():
    """Mix atual p/ o preview de áudio da GUI (upload ou YouTube)."""
    if not STATE["mix"] or not Path(STATE["mix"]).exists():
        return JSONResponse({"ok": False, "error": "Nenhum mix ainda."},
                            status_code=404)
    return FileResponse(STATE["mix"], filename=Path(STATE["mix"]).name)


@app.get("/api/media/file/{filename}")
def media_file(filename: str):
    """Mídia de fundo pelo nome, p/ o preview (upload ou YouTube).

    Só serve arquivo que já está na lista de mídias do projeto —
    nada de caminho arbitrário do disco.
    """
    name = safe_filename(filename)
    for m in STATE["media"]:
        if Path(m).name == name and Path(m).exists():
            return FileResponse(m, filename=name)
    return JSONResponse({"ok": False, "error": "Mídia não encontrada."},
                        status_code=404)


@app.post("/api/analyze")
def analyze(sensitivity: float = Form(0.5), min_cut: float = Form(0.5),
            model: str = Form("tiny"), separate_vocal: bool = Form(False)):
    """Analisa batida + transcreve (Whisper no vocal, ou no mix)."""
    if not STATE["mix"]:
        return JSONResponse({"ok": False, "error": "Envie a mixagem final primeiro."}, status_code=400)
    try:
        result = analyze_beats(STATE["mix"], sensitivity=sensitivity, tmp_dir=TEMP_DIR)
        STATE["beats"], STATE["bpm"] = result["beats"], result["bpm"]
        STATE["beat_engine"] = result["engine"]
        STATE["duration"] = probe_duration(STATE["mix"]) or 0.0
        # Novo áudio = trecho inteiro por padrão; o usuário recorta depois.
        STATE["snippet_start"] = 0.0
        STATE["snippet_end"] = STATE["duration"] or None
        log(f"Batida: {result['bpm']} BPM, {len(result['beats'])} beats ({result['engine']}), duração {STATE['duration']:.1f}s")
        # Whisper (opcional: sem ele, a aba Legendas aceita importação manual).
        # Prioridade da fonte da transcrição: vocal enviado manualmente >
        # vocal isolado por IA (se o checkbox estiver marcado) > mix.
        if STATE["vocal"]:
            src, origin = Path(STATE["vocal"]), "vocal"
        elif separate_vocal:
            try:
                from .vocal import separate_vocal as do_separate
                log("Isolando o vocal com IA (MDX-Net)… pode demorar no 1º uso, o modelo baixa uma vez.")
                vocal_ai = do_separate(STATE["mix"], TEMP_DIR / "vocal-ai")
                STATE["vocal_ai"] = str(vocal_ai)
                src, origin = vocal_ai, "vocal-ia"
                log(f"Vocal isolado: {vocal_ai.name}")
            except Exception as e:
                log(f"Separação de vocal falhou ({e}) — Whisper vai usar o mix.")
                src, origin = Path(STATE["mix"]), "mix"
        else:
            src, origin = pick_transcription_source(STATE["mix"], STATE["vocal"])
        STATE["transcription_source"] = origin
        if whisper_available() is None:
            log("Whisper não instalado — importe legendas manualmente na aba Legendas.")
            return {"ok": True, "beats": result, "whisper": None,
                    "duration": STATE["duration"],
                    "snippet_start": STATE["snippet_start"],
                    "snippet_end": STATE["snippet_end"],
                    "warning": "Whisper não instalado. Rode: pip install faster-whisper"}
        wav = to_wav_16k_mono(src, TEMP_DIR / "transcribe.wav")
        segs = transcribe(wav, model=model)
        STATE["subtitles"] = [{"start": s["start"], "end": s["end"], "text": s["text"]}
                              for s in segs]
        log(f"Whisper ({origin}): {len(segs)} segmentos transcritos.")
        return {"ok": True, "beats": result, "subtitles": STATE["subtitles"],
                "transcription_source": origin,
                "duration": STATE["duration"],
                "snippet_start": STATE["snippet_start"],
                "snippet_end": STATE["snippet_end"]}
    except Exception as e:
        log(f"Erro na análise: {e}")
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.post("/api/snippet")
def set_snippet(payload: dict):
    """Escolhe o trecho da música a renderizar: {start, end} em segundos.

    Valida contra a duração do áudio. O trecho vale p/ o render
    único e p/ o lote, até o usuário trocar ou analisar outro áudio.
    """
    if not STATE["mix"] or not STATE["duration"]:
        return JSONResponse({"ok": False, "error": "Analise o áudio primeiro (aba Áudio & Batida)."}, status_code=400)
    try:
        start = float(payload.get("start", 0.0))
        end = float(payload.get("end", STATE["duration"]))
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "Início/fim do trecho inválidos."}, status_code=400)
    dur = STATE["duration"]
    if start < 0 or end > dur + 0.01 or end - start < 1.0:
        return JSONResponse(
            {"ok": False, "error": f"Trecho inválido: use início >= 0, fim <= {dur:.1f}s e pelo menos 1s de duração."},
            status_code=400)
    STATE["snippet_start"] = round(start, 3)
    STATE["snippet_end"] = round(min(end, dur), 3)
    beats_in = sum(1 for b in STATE["beats"] if start <= b < end)
    from .subtitles import clip_subtitles
    subs_in = clip_subtitles(STATE["subtitles"], start, end)
    log(f"Trecho: {start:.1f}s – {end:.1f}s ({end - start:.1f}s, {beats_in} beats, {len(subs_in)} linhas de legenda)")
    return {"ok": True, "snippet_start": STATE["snippet_start"],
            "snippet_end": STATE["snippet_end"],
            "duration": end - start, "beats_in_snippet": beats_in,
            "subtitles_in_snippet": len(subs_in)}


def _snippet_from_payload(payload: dict) -> tuple[float, float]:
    """Trecho efetivo: o do payload, ou o salvo em STATE, ou a música inteira."""
    dur = STATE["duration"] or probe_duration(STATE["mix"]) or 0.0
    start = float(payload.get("snippet_start", STATE["snippet_start"] or 0.0))
    end = payload.get("snippet_end", STATE["snippet_end"])
    end = float(end) if end is not None else dur
    if dur and not (0 <= start < end <= dur + 0.01 and end - start >= 1.0):
        raise ValueError(f"Trecho inválido: {start}s – {end}s (áudio tem {dur:.1f}s).")
    return round(start, 3), round(min(end, dur) if dur else end, 3)


def _build_job(payload: dict, variant: dict | None = None,
               output_name: str | None = None) -> dict:
    """Monta um job de render a partir do payload da GUI + variação do lote.

    `variant` (lote) sobrescreve corte/squash/shake/zoom/min_cut e a
    ordem das mídias. Sem variant, é exatamente a configuração da GUI.
    Os tempos do card de encerramento são relativos ao trecho na GUI
    e viram tempos absolutos aqui (o render.py desloca de volta).
    """
    v = variant or {}
    start, end = _snippet_from_payload(payload)
    snippet_dur = end - start
    media = list(STATE["media"])
    rotation = int(v.get("media_rotation", 0))
    if rotation and media:
        rotation %= len(media)
        media = media[rotation:] + media[:rotation]
    # Card: início/fim relativos ao trecho (vazio = últimos 8 s do trecho).
    ov_start_rel = payload.get("overlay_start")
    ov_end_rel = payload.get("overlay_end")
    ov_start = start + (float(ov_start_rel) if ov_start_rel not in (None, "") else max(0.0, snippet_dur - 8))
    ov_end = start + (float(ov_end_rel) if ov_end_rel not in (None, "") else snippet_dur)
    return {
        "id": new_job_id(), "mix": STATE["mix"],
        "media": media, "beats": STATE["beats"],
        "cut_mode": v.get("cut_mode", payload.get("cut_mode", "beat")),
        "min_cut": float(v.get("min_cut", payload.get("min_cut", 0.5))),
        "squash": v.get("squash", payload.get("squash", "none")),
        "squash_intensity": float(payload.get("squash_intensity", 0.25)),
        "zoom": bool(v.get("zoom", payload.get("zoom", True))),
        "shake": bool(v.get("shake", payload.get("shake", False))),
        "yolo_center": bool(payload.get("yolo_center", False)),
        "manual_crop": min(1.0, max(0.0, float(payload.get("manual_crop", 0.5)))),
        # Automático × manual por item (preview): cada um decide sozinho.
        "frame_mode": "manual" if payload.get("frame_mode") == "manual" else "auto",
        "manual_crop_y": min(1.0, max(0.0, float(payload.get("manual_crop_y", 0.5)))),
        "manual_zoom": min(3.0, max(0.5, float(payload.get("manual_zoom", 1.0)))),
        "stretch_mode": "manual" if payload.get("stretch_mode") == "manual" else "auto",
        "manual_stretch_y": min(2.5, max(0.4, float(payload.get("manual_stretch_y", 1.0)))),
        "sharpness": min(2.0, max(0.0, float(payload.get("sharpness", 0) or 0))),
        "noise": min(50.0, max(0.0, float(payload.get("noise", 0) or 0))),
        "flash_beat": bool(payload.get("flash_beat", False)),
        "flash_intensity": min(0.5, max(0.0, float(payload.get("flash_intensity", 0.25)))),
        "jump_cut": bool(payload.get("jump_cut", False)),
        "jump_factor": min(4.0, max(1.0, float(payload.get("jump_factor", 2.0)))),
        # Preset I won't: kinetic pixel + beat.
        "fps": min(60, max(24, int(payload.get("fps", 30) or 30))),
        "pixelate": min(8, max(1, int(payload.get("pixelate", 1) or 1))),
        "beat_boom": bool(payload.get("beat_boom", False)),
        "boom_intensity": min(0.15, max(0.0, float(payload.get("boom_intensity", 0.06)))),
        "resolution": payload.get("resolution", "9:16"),
        "custom_w": payload.get("custom_w"), "custom_h": payload.get("custom_h"),
        # A GUI manda as legendas atuais (editadas no preview/tabela);
        # sem elas, vale o que está salvo no servidor.
        "subtitles": payload.get("subtitles", STATE["subtitles"]),
        "force_render": bool(payload.get("force_render", False)),
        "style": {**STATE["style"], **payload.get("style", {})},
        "font_path": resolve_font_path(payload.get("font_name") or STATE["style"].get("font_name")),
        "overlay": {
            "image": STATE["overlay_image"],
            "title": payload.get("overlay_title", ""),
            "artist": payload.get("overlay_artist", ""),
            "start": ov_start, "end": ov_end,
            # Card manual: fração do corte arrastada no preview;
            # automático = 0,5/0,5 (centro), como antes.
            "manual_x": (min(1.0, max(0.0, float(payload.get("manual_overlay_x", 0.5))))
                         if payload.get("overlay_mode") == "manual" else 0.5),
            "manual_y": (min(1.0, max(0.0, float(payload.get("manual_overlay_y", 0.5))))
                         if payload.get("overlay_mode") == "manual" else 0.5),
        },
        "snippet_start": start, "snippet_duration": snippet_dur,
        "output": str(OUTPUT_DIR / (output_name or f"lyric-video-{STATE['job_id']}.mp4")),
    }


def _variation_params(index: int, seed: int, n_media: int) -> dict:
    """Parâmetros da variação nº `index` do lote.

    Variação 1 (index 0) é sempre a configuração da GUI, sem mudar
    nada — as outras são alternativas. `seed` muda a cada "Regenerar",
    então as alternativas sorteadas são outras.
    """
    if index == 0:
        return {"media_rotation": 0, "label": "Sua configuração"}
    rng = random.Random(seed * 1000 + index)
    cut_mode = rng.choice(["beat", "shake", "scene"])
    squash = rng.choice(["none", "compress_h", "stretch_h"])
    shake = rng.choice([True, False])
    zoom = rng.choice([True, False])
    min_cut = rng.choice([0.4, 0.5, 0.8])
    rotation = index % n_media if n_media > 1 else 0
    label = f"corte {cut_mode} · squash {squash}" + (" · shake" if shake else "") + (" · zoom" if zoom else "")
    return {"media_rotation": rotation, "cut_mode": cut_mode, "squash": squash,
            "shake": shake, "zoom": zoom, "min_cut": min_cut, "label": label}


def _run_batch(batch_id: str, payload: dict, count: int, seed: int):
    """Renderiza o lote em sequência (um ffmpeg por vez — Termux agradece)."""
    try:
        for i in range(count):
            item = STATE["batch"][i]
            variant = _variation_params(i, seed, len(STATE["media"]))
            job = _build_job(payload, variant=variant,
                             output_name=f"lyric-video-{batch_id}-v{i + 1}.mp4")
            item.update({"status": "rendering", "label": variant.get("label", ""),
                         "cut_mode": job["cut_mode"], "squash": job["squash"],
                         "shake": job["shake"], "zoom": job["zoom"],
                         "output": job["output"], "file": Path(job["output"]).name})
            log(f"Lote {i + 1}/{count}: {item['label'] or 'sua configuração'}")
            try:
                out = render_job(job, on_log=log,
                                 on_progress=lambda p, i=i: STATE["batch"][i].update(progress=p))
                item.update({"status": "done", "progress": 100, "output": str(out)})
                log(f"Lote {i + 1}/{count} pronto: {Path(out).name}")
            except Exception as e:
                item.update({"status": "error", "error": str(e)})
                log(f"Lote {i + 1}/{count} falhou: {e}")
        STATE["batch_status"] = "done"
        STATE["output"] = next((b["output"] for b in reversed(STATE["batch"])
                                if b["status"] == "done"), STATE["output"])
        log("Lote concluído.")
    except Exception as e:
        STATE["batch_status"] = "error"
        STATE["batch_error"] = str(e)
        log(f"ERRO no lote: {e}\n{traceback.format_exc(limit=3)}")


@app.post("/api/lyrics/sync")
def sync_lyrics(payload: dict):
    """Letra pronta + Whisper: o usuário cola a letra (ou um .srt/.lrc)
    e o Whisper ouve o áudio só p/ achar o tempo de cada linha.

    O texto das legendas é o da letra colada, palavra por palavra —
    o Whisper não reescreve nada, só sincroniza. O resultado cai na
    tabela de legendas e pode ser exportado como .srt.
    """
    lines = parse_lyrics_input(str(payload.get("lyrics", "")))
    if not lines:
        return JSONResponse({"ok": False, "error": "Cole a letra primeiro (uma linha por verso)."},
                            status_code=400)
    if not STATE["mix"] and not STATE["vocal"]:
        return JSONResponse({"ok": False, "error": "Envie o áudio primeiro (aba Áudio)."},
                            status_code=400)
    if whisper_available() is None:
        return JSONResponse({"ok": False, "error": "Whisper não instalado. Rode: pip install faster-whisper"},
                            status_code=400)
    try:
        if STATE["vocal"]:
            src, origin = Path(STATE["vocal"]), "vocal"
        elif STATE.get("vocal_ai"):
            src, origin = Path(STATE["vocal_ai"]), "vocal-ia"
        else:
            src, origin = Path(STATE["mix"]), "mix"
        wav = to_wav_16k_mono(src, TEMP_DIR / "transcribe-lyrics.wav")
        # A própria letra vai como dica pro Whisper reconhecer a voz
        # cantada (sem dica, autotune pode zerar a transcrição).
        prompt = " ".join(lines)[:240]
        lang = str(payload.get("language") or "pt")
        segs = transcribe(wav, model=str(payload.get("model") or "tiny"),
                          language=None if lang == "auto" else lang,
                          initial_prompt=prompt)
        words = [w for s in segs for w in s.get("words", [])]
        if not words:  # sem tempo por palavra: espalha o segmento
            for s in segs:
                toks = s["text"].split()
                if not toks:
                    continue
                step = (s["end"] - s["start"]) / len(toks)
                words += [{"start": s["start"] + i * step,
                           "end": s["start"] + (i + 1) * step, "text": t}
                          for i, t in enumerate(toks)]
        subs, stats = align_lyrics(lines, words)
        STATE["subtitles"] = subs
        STATE["transcription_source"] = origin
        coverage = round(100 * stats["matched"] / stats["total"]) if stats["total"] else 0
        log(f"Letra sincronizada ({origin}): {len(subs)} linhas, "
            f"{stats['matched']}/{stats['total']} palavras casadas ({coverage}%).")
        return {"ok": True, "count": len(subs), "subtitles": subs,
                "matched": stats["matched"], "total": stats["total"],
                "coverage": coverage, "source": origin, "srt": to_srt(subs)}
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    except Exception as e:
        log(f"Erro ao sincronizar letra: {e}")
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.get("/api/subtitles")
def get_subtitles():
    return {"subtitles": STATE["subtitles"], "style": STATE["style"],
            "fonts": list_fonts()}


@app.post("/api/subtitles")
def set_subtitles(payload: dict):
    subs = payload.get("subtitles", [])
    STATE["subtitles"] = [{"start": float(s["start"]), "end": float(s["end"]),
                           "text": str(s["text"])} for s in subs]
    if payload.get("style"):
        STATE["style"].update(payload["style"])
    return {"ok": True, "count": len(STATE["subtitles"])}


@app.post("/api/subtitles/import")
async def import_subtitles(file: UploadFile = File(...)):
    text = (await file.read()).decode("utf-8", errors="ignore")
    subs = from_srt(text) if file.filename.lower().endswith(".srt") else from_json(text)
    STATE["subtitles"] = subs
    return {"ok": True, "count": len(subs), "subtitles": subs}


@app.get("/api/subtitles/export")
def export_subtitles(fmt: str = "srt"):
    subs = STATE["subtitles"]
    if fmt == "json":
        return JSONResponse(json.loads(to_json(subs)))
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(to_srt(subs), media_type="text/plain")


@app.post("/api/subtitles/split")
def api_split(index: int = Form(...), at: float = Form(...)):
    STATE["subtitles"] = split_line(STATE["subtitles"], index, at)
    return {"ok": True, "subtitles": STATE["subtitles"]}


@app.post("/api/subtitles/merge")
def api_merge(index: int = Form(...)):
    STATE["subtitles"] = merge_lines(STATE["subtitles"], index)
    return {"ok": True, "subtitles": STATE["subtitles"]}


@app.post("/api/subtitles/add")
def api_add(start: float = Form(...), end: float = Form(...), text: str = Form(...)):
    STATE["subtitles"] = add_line(STATE["subtitles"], start, end, text)
    return {"ok": True, "subtitles": STATE["subtitles"]}


@app.post("/api/subtitles/remove")
def api_remove(index: int = Form(...)):
    STATE["subtitles"] = remove_line(STATE["subtitles"], index)
    return {"ok": True, "subtitles": STATE["subtitles"]}


@app.get("/api/presets/{name}")
def get_preset(name: str):
    return load_preset(name)


@app.post("/api/presets/{name}")
def save_preset_api(name: str, payload: dict):
    save_preset(name, payload)
    return {"ok": True}


@app.get("/api/presets")
def list_presets():
    """Presets disponíveis p/ o seletor da GUI (id + nome + descrição)."""
    out = []
    for f in sorted(PRESETS_DIR.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append({"id": f.stem, "name": data.get("name", f.stem),
                    "description": data.get("description", "")})
    return {"presets": out}


@app.get("/api/fonts/{name}/file")
def font_file(name: str):
    """Arquivo da fonte p/ o preview ao vivo usar a fonte de verdade
    (FontFace no navegador) — trocar a fonte reflete na hora, sem
    renderizar nada."""
    path = resolve_font_path(name)
    if not path or not Path(path).exists():
        return JSONResponse({"ok": False, "error": "Fonte não encontrada."},
                            status_code=404)
    return FileResponse(path)


@app.post("/api/render/plan")
def render_plan(payload: dict):
    """O que aconteceria se renderizar agora — sem renderizar nada.

    A GUI mostra isso no preview e na aba Renderizar: vídeo já
    pronto no cache, só composição (legenda/card/fonte), ou render
    completo do fundo. É a resposta p/ "preciso renderizar de novo?"
    antes de gastar recurso.
    """
    if not STATE["mix"]:
        return {"ok": True, "plan": "unavailable",
                "message": "Envie a mixagem na aba Áudio p/ liberar o render.",
                "cache": cache_stats()}
    if not STATE["media"]:
        return {"ok": True, "plan": "unavailable",
                "message": "Envie um vídeo/imagem de base na aba Mídia.",
                "cache": cache_stats()}
    try:
        job = _build_job(payload)
        plan = cache_paths(job)
    except Exception as e:
        return {"ok": True, "plan": "unavailable", "message": str(e),
                "cache": cache_stats()}
    if payload.get("force_render"):
        kind, msg = "full", "Renderizar do zero: fundo + composição, cache ignorado."
    elif plan["final_hit"]:
        kind, msg = "cached", "Esse vídeo exato já está no cache — baixar sem renderizar nada."
    elif plan["bg_hit"]:
        kind, msg = ("compose",
                     "Fundo em cache: só legenda/card/áudio por cima (rápido). "
                     "Trocar fonte ou texto não renderiza o fundo de novo.")
    else:
        kind, msg = ("full",
                     "Render completo: o fundo (cortes/efeitos) ainda não está "
                     "em cache p/ essa configuração.")
    return {"ok": True, "plan": kind, "message": msg,
            "bg_hit": plan["bg_hit"], "final_hit": plan["final_hit"],
            "cache": cache_stats()}


@app.get("/api/cache")
def get_cache():
    return {"ok": True, **cache_stats()}


@app.post("/api/cache/clear")
def post_clear_cache():
    result = clear_cache()
    log(f"Cache limpo: {result['removed']} arquivo(s) removido(s).")
    return {"ok": True, **result}


def _run_render(job: dict):
    try:
        STATE["status"] = "rendering"
        out = render_job(job, on_log=log,
                         on_progress=lambda p: STATE.update(progress=p))
        STATE["output"] = str(out)
        STATE["status"] = "done"
        log("Renderização concluída.")
    except Exception as e:
        STATE["status"] = "error"
        STATE["error"] = str(e)
        log(f"ERRO: {e}\n{traceback.format_exc(limit=3)}")


@app.post("/api/render")
def render(payload: dict):
    if not STATE["mix"]:
        return JSONResponse({"ok": False, "error": "Envie a mixagem final primeiro."}, status_code=400)
    if not find_tool("ffmpeg"):
        return JSONResponse({"ok": False, "error": "ffmpeg não encontrado. Instale o ffmpeg (ver README) e tente de novo."}, status_code=400)
    if not STATE["media"]:
        return JSONResponse({"ok": False, "error": "Envie ao menos um vídeo ou imagem de base."}, status_code=400)
    try:
        job = _build_job(payload)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    STATE["status"] = "rendering"; STATE["progress"] = 0; STATE["error"] = None
    threading.Thread(target=_run_render, args=(job,), daemon=True).start()
    return {"ok": True, "output": job["output"],
            "snippet_start": job["snippet_start"],
            "snippet_duration": job["snippet_duration"]}


@app.post("/api/render/batch")
def render_batch(payload: dict):
    """Gera um lote de variações do mesmo trecho, em sequência.

    Payload igual ao /api/render + `batch_count` (2–4, padrão 3).
    A variação 1 é sempre a sua configuração; as outras mudam corte,
    squash, shake, zoom, intervalo mínimo e a ordem das mídias.
    Chamar de novo = "Regenerar": sorteia outras alternativas.
    """
    if not STATE["mix"]:
        return JSONResponse({"ok": False, "error": "Envie a mixagem final primeiro."}, status_code=400)
    if not find_tool("ffmpeg"):
        return JSONResponse({"ok": False, "error": "ffmpeg não encontrado. Instale o ffmpeg (ver README) e tente de novo."}, status_code=400)
    if not STATE["media"]:
        return JSONResponse({"ok": False, "error": "Envie ao menos um vídeo ou imagem de base."}, status_code=400)
    if STATE["batch_status"] == "rendering":
        return JSONResponse({"ok": False, "error": "Já tem um lote renderizando. Espere terminar para gerar outro."}, status_code=409)
    try:
        start, end = _snippet_from_payload(payload)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    count = max(2, min(4, int(payload.get("batch_count", 3) or 3)))
    batch_id = new_job_id()
    seed = int(payload.get("seed") or random.randrange(1, 1_000_000))
    STATE["batch_id"] = batch_id
    STATE["batch_status"] = "rendering"
    STATE["batch_error"] = None
    STATE["batch"] = [
        {"index": i, "name": f"Variação {i + 1}", "label": "",
         "status": "waiting", "progress": 0, "output": None, "file": None,
         "cut_mode": None, "squash": None, "shake": None, "zoom": None, "error": None}
        for i in range(count)]
    log(f"Lote {batch_id}: {count} variações do trecho {start:.1f}s – {end:.1f}s")
    threading.Thread(target=_run_batch, args=(batch_id, payload, count, seed), daemon=True).start()
    return {"ok": True, "batch_id": batch_id, "count": count, "seed": seed,
            "snippet_start": start, "snippet_duration": round(end - start, 3)}


@app.get("/api/batch")
def get_batch():
    return {"batch_id": STATE["batch_id"], "batch_status": STATE["batch_status"],
            "batch": STATE["batch"], "error": STATE["batch_error"]}


@app.get("/api/download")
def download():
    if not STATE["output"] or not Path(STATE["output"]).exists():
        return JSONResponse({"ok": False, "error": "Nenhum vídeo renderizado ainda."}, status_code=404)
    return FileResponse(STATE["output"], media_type="video/mp4",
                        filename=Path(STATE["output"]).name)


@app.get("/api/download/batch/{filename}")
def download_batch(filename: str):
    """Baixa uma variação do lote pelo nome do arquivo."""
    name = safe_filename(filename)
    if name != filename or not name.endswith(".mp4"):
        return JSONResponse({"ok": False, "error": "Nome de arquivo inválido."}, status_code=400)
    path = OUTPUT_DIR / name
    if not path.exists():
        return JSONResponse({"ok": False, "error": "Variação não encontrada."}, status_code=404)
    return FileResponse(path, media_type="video/mp4", filename=name)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
