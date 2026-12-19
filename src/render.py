"""Renderização real com ffmpeg (filter_complex), em chunks, com logs.

Pipeline (tudo local, sem GPU):
1. Cada mídia base (vídeo ou imagem) vira um segmento cobrindo um
   trecho entre batidas (corte seco) ou um trecho fixo (troca de cena).
2. Aplica-se scale/crop/pad p/ a resolução de saída, squash & stretch
   (setdar + scale), zoom progressivo (zoompan p/ imagens; scale
   animado p/ vídeo), shake leve na batida e fade de entrada/saída.
3. Concatena-se tudo, sobrepõe-se o card de encerramento (overlay +
   drawtext) no intervalo configurado e queimam-se as legendas via
   filtro `ass` (arquivo .ass gerado por subtitles.py).
4. O áudio da mixagem final entra como trilha, com `-shortest`.

Se o ffmpeg não existir, render_job() levanta RuntimeError ANTES de
qualquer coisa — a GUI mostra o erro e NÃO finge que renderizou.
Progresso: a função aceita um callback on_log/on_progress e o app.py
expõe isso em /api/status.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from .effects import squash_stretch_params
from .subtitles import clip_subtitles, to_ass
from .utils import (CACHE_DIR, FONTS_DIR, TEMP_DIR, USER_FONTS_DIR,
                    find_tool, probe_duration, probe_size)

RESOLUTIONS = {
    "9:16": (1080, 1920),
    "16:9": (1920, 1080),
    "1:1": (1080, 1080),
    "4:5": (1080, 1350),
}


def resolve_resolution(name: str, custom: tuple[int, int] | None = None) -> tuple[int, int]:
    if name == "custom" and custom:
        w, h = custom
        return (int(w) // 2 * 2, int(h) // 2 * 2)  # H.264 exige pares
    return RESOLUTIONS.get(name, RESOLUTIONS["9:16"])


def _is_image(path: str | Path) -> bool:
    return Path(path).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


# ------------------------------------------------------------------
# Cache em duas camadas (pedido do Mateus: "só renderiza caso seja
# totalmente necessário").
#
# O render é dividido em FUNDO (o pesado: segmentos cortados no
# beat, YOLO, zoompan, squash, pixelate, nitidez, grão, boom/flash)
# e COMPOSIÇÃO FINAL (o leve: card, legenda ASS queimada, fade e
# áudio por cima do fundo pronto).
#
# - Trocou só a fonte, o texto/tempo da legenda, a cor, a posição,
#   o card ou o áudio? O fundo vem do cache e só a composição final
#   roda — segundos, não minutos.
# - Nada mudou? O vídeo final vem do cache e NADA renderiza.
# - Mudou mídia, corte, efeito de fundo, resolução, fps ou trecho?
#   Aí sim o fundo renderiza de novo (e fica guardado p/ próxima).
#
# A chave é um hash de tudo que influencia aquela camada + impressão
# digital dos arquivos (caminho, tamanho, mtime). Arquivos ficam em
# cache/ (bg-*.mp4 e final-*.mp4); a GUI mostra o tamanho e deixa
# limpar. "Renderizar do zero" (force_render) ignora e regrava.
# ------------------------------------------------------------------

def _fingerprint(path) -> list | None:
    if not path:
        return None
    p = Path(path)
    try:
        st = p.stat()
        return [str(p), st.st_size, st.st_mtime_ns]
    except OSError:
        return [str(p), None, None]


def _hash(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                     default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _effective(job: dict) -> dict:
    """Parâmetros de fundo já com os clamps que o render aplica."""
    return {
        "fps": min(60, max(24, int(job.get("fps", 30) or 30))),
        "pixelate": min(8, max(1, int(job.get("pixelate", 1) or 1))),
        "boom": round(min(0.15, max(0.0, float(job.get("boom_intensity", 0.06))))
                      if job.get("beat_boom") else 0.0, 4),
        "flash": round(min(0.5, max(0.0, float(job.get("flash_intensity", 0.25))))
                       if job.get("flash_beat") else 0.0, 4),
        "sharp": round(min(2.0, max(0.0, float(job.get("sharpness", 0) or 0))), 3),
        "noise": round(min(50.0, max(0.0, float(job.get("noise", 0) or 0))), 1),
        "shake": bool(job.get("shake")) and job.get("cut_mode") in ("shake", "beat"),
    }


def background_key(job: dict, w: int, h: int, snippet_start: float,
                   duration: float) -> str:
    """Hash de tudo que muda o FUNDO (legenda/fonte/card/áudio fora)."""
    return _hash({
        "v": 1, "w": w, "h": h,
        "snippet_start": round(snippet_start, 3),
        "duration": round(duration, 3),
        "media": [_fingerprint(m) for m in job.get("media", [])],
        "beats": [round(float(b), 3) for b in job.get("beats", [])],
        "min_cut": float(job.get("min_cut", 0.5)),
        "squash": job.get("squash", "none"),
        "squash_intensity": float(job.get("squash_intensity", 0.25)),
        "zoom": bool(job.get("zoom", True)),
        "yolo_center": bool(job.get("yolo_center")),
        "frame_mode": job.get("frame_mode", "auto"),
        "manual_crop": float(job.get("manual_crop", 0.5)),
        "manual_crop_y": float(job.get("manual_crop_y", 0.5)),
        "manual_zoom": float(job.get("manual_zoom", 1.0)),
        "stretch_mode": job.get("stretch_mode", "auto"),
        "manual_stretch_y": float(job.get("manual_stretch_y", 1.0)),
        "jump_cut": bool(job.get("jump_cut")),
        "jump_factor": float(job.get("jump_factor", 2.0)),
        **_effective(job),
    })


def final_key(job: dict, bg_key: str, w: int, h: int,
              snippet_start: float, duration: float) -> str:
    """Hash da composição final: fundo + legenda/estilo/fonte/card/áudio."""
    overlay = job.get("overlay") or {}
    return _hash({
        "v": 1, "bg": bg_key, "w": w, "h": h,
        "snippet_start": round(snippet_start, 3),
        "duration": round(duration, 3),
        "fps": _effective(job)["fps"],
        "mix": _fingerprint(job.get("mix")),
        "subtitles": job.get("subtitles") or [],
        "style": job.get("style") or {},
        "font": _fingerprint(job.get("font_path")),
        "overlay": {
            "image": _fingerprint(overlay.get("image")),
            "title": overlay.get("title", ""), "artist": overlay.get("artist", ""),
            "start": overlay.get("start"), "end": overlay.get("end"),
            "manual_x": overlay.get("manual_x", 0.5),
            "manual_y": overlay.get("manual_y", 0.5),
        },
    })


def cache_paths(job: dict) -> dict:
    """Chaves/caminhos de cache deste job + o que já existe em disco.

    É o que a GUI consulta ANTES de renderizar p/ dizer a verdade:
    "já está pronto", "só a legenda/card" ou "render completo".
    """
    mix = Path(job["mix"])
    full = probe_duration(mix) or 0.0
    start = float(job.get("snippet_start") or 0.0)
    dur = float(job["snippet_duration"]) if job.get("snippet_duration") else full - start
    w, h = resolve_resolution(job.get("resolution", "9:16"),
                              (job.get("custom_w"), job.get("custom_h"))
                              if job.get("resolution") == "custom" else None)
    bgk = background_key(job, w, h, start, dur)
    fk = final_key(job, bgk, w, h, start, dur)
    bg = CACHE_DIR / f"bg-{bgk}.mp4"
    fin = CACHE_DIR / f"final-{fk}.mp4"
    return {"bg_key": bgk, "final_key": fk, "bg_path": bg, "final_path": fin,
            "bg_hit": bg.exists(), "final_hit": fin.exists(),
            "w": w, "h": h, "duration": dur, "snippet_start": start}


def cache_stats() -> dict:
    files = list(CACHE_DIR.glob("*.mp4")) if CACHE_DIR.exists() else []
    return {"files": len(files),
            "backgrounds": sum(1 for f in files if f.name.startswith("bg-")),
            "finals": sum(1 for f in files if f.name.startswith("final-")),
            "bytes": sum(f.stat().st_size for f in files),
            "dir": str(CACHE_DIR)}


def clear_cache() -> dict:
    removed = 0
    for f in CACHE_DIR.glob("*.mp4"):
        try:
            f.unlink()
            removed += 1
        except OSError:
            pass
    return {"removed": removed, **cache_stats()}


def _run_ffmpeg(cmd: list, duration: float, log, progress,
                lo: int, hi: int) -> None:
    """Roda o ffmpeg estimando progresso entre lo% e hi%."""
    progress(lo)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)
    for line in proc.stdout or []:
        if "time=" in line:
            try:
                t = line.split("time=")[1].split()[0]
                hh, mm, ss = t.split(":")
                done = int(hh) * 3600 + int(mm) * 60 + float(ss)
                progress(min(hi, lo + int((hi - lo) * done / max(duration, 1))))
            except Exception:
                pass
        if "error" in line.lower() or "invalid" in line.lower():
            log(line.strip()[:300])
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg falhou (código {proc.returncode}). Verifique os logs.")


def _segment_filter(idx: int, path: str | Path, seg_dur: float,
                    w: int, h: int, squash: str, intensity: float,
                    zoom: bool, shake: bool, video_start: float = 0.0,
                    crop_frac: float | None = None,
                    flash: float = 0.0,
                    framing: dict | None = None,
                    fps: int = 30, boom: float = 0.0) -> str:
    """Filtro de um segmento: [i:v] -> [v{i}] já no tamanho de saída.

    video_start: de onde o vídeo de fundo começa neste segmento (0 =
    sempre do início, como antes; > 0 = salto no tempo — YOLO e
    cortes de salto). crop_frac: posição horizontal do corte 9:16,
    0 = esquerda, 0,5 = centro, 1 = direita (None = centrado, como
    antes). flash: brilho extra no início do segmento (piscar na
    batida — cada segmento começa numa batida), 0 = desligado.
    framing: enquadramento manual do preview (pedido do Juliano/
    Açoguibo) — {fx, fy, zoom, scale_x, scale_y}: fx/fy = posição do
    corte (0..1, arrastado no preview), zoom = aproximação manual,
    scale_y = esticar vertical manual (>1 estica, <1 achata).
    Com framing, o preview e o render usam a MESMA conta: escala p/
    cobrir × zoom, estica, completa com preto se sobrar tela e corta
    w×h na fração fx/fy. Sem framing, caminho automático de sempre.
    """
    if framing is not None:
        fx = min(1.0, max(0.0, float(framing.get("fx", 0.5))))
        fy = min(1.0, max(0.0, float(framing.get("fy", 0.5))))
        zm = min(3.0, max(0.5, float(framing.get("zoom", 1.0))))
        scx = min(2.5, max(0.4, float(framing.get("scale_x", 1.0))))
        scy = min(2.5, max(0.4, float(framing.get("scale_y", 1.0))))
        vs = round(float(video_start), 3)
        parts = [
            f"trim={vs}:{vs + seg_dur},setpts=PTS-STARTPTS,"
            f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"scale='trunc(iw*{zm * scx:.4f}/2)*2':'trunc(ih*{zm * scy:.4f}/2)*2',"
            f"pad=w='max(in_w,{w})':h='max(in_h,{h})':x='(out_w-in_w)*{fx:.4f}':y='(out_h-in_h)*{fy:.4f}':color=black,"
            f"crop={w}:{h}:x='(iw-{w})*{fx:.4f}':y='(ih-{h})*{fy:.4f}',setsar=1"
        ]
        if flash > 0:
            parts.append(f"eq=brightness='{float(flash):.3f}*exp(-t/0.12)':eval=frame")
        if boom > 0:
            # Boom no grave: punch-zoom no início do segmento (beat),
            # decaindo em ~0,09 s, cortado de volta p/ w x h.
            parts.append(
                f"scale='trunc(iw*(1+{float(boom):.3f}*exp(-t/0.09))/2)*2':"
                f"'trunc(ih*(1+{float(boom):.3f}*exp(-t/0.09))/2)*2':eval=frame,"
                f"crop={w}:{h}")
        if shake:
            parts.append("crop=w='iw-8':h='ih-8':x='4+4*sin(t*40)':y='4+4*cos(t*33)'")
            parts.append(f"pad={w}:{h}:4:4:black")
        parts.append(f"fps={fps},format=yuv420p")
        return ",".join(parts)
    sx, sy = squash_stretch_params(squash, intensity)
    # scale p/ cobrir a tela, crop central, depois squash (setdar+scale).
    tw, th = int(w * sx), int(h * sy)
    parts = []
    if _is_image(path):
        # zoompan: zoom progressivo 1.0 -> 1.12 ao longo do segmento.
        frames = max(1, int(seg_dur * fps))
        parts.append(
            f"scale={tw * 2}:{th * 2},zoompan=z='min(zoom+0.0012,1.12)':"
            f"d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={tw}x{th},"
            f"trim=0:{seg_dur},setpts=PTS-STARTPTS")
    else:
        # O vídeo de fundo pode começar em video_start (salto no tempo)
        # em vez de sempre do início.
        vs = round(float(video_start), 3)
        if crop_frac is None:
            crop = f"crop={tw}:{th}"
        else:
            crop = (f"crop={tw}:{th}:x='(iw-{tw})*{float(crop_frac):.4f}':y=0")
        parts.append(
            f"trim={vs}:{vs + seg_dur},setpts=PTS-STARTPTS,"
            f"scale={tw}:{th}:force_original_aspect_ratio=increase,"
            f"{crop},setsar=1")
        if zoom:
            parts.append(f"scale={int(tw * 1.12)}:{int(th * 1.12)},crop={tw}:{th}")
    if flash > 0:
        # Pisca no início do segmento e apaga em ~0,12 s.
        # ATENÇÃO: o eq avalia a expressão só no init por padrão —
        # sem :eval=frame o brilho ficava travado em +0,3 o vídeo
        # inteiro (quadros pretos viravam cinza).
        parts.append(f"eq=brightness='{float(flash):.3f}*exp(-t/0.12)':eval=frame")
    if boom > 0:
        parts.append(
            f"scale='trunc(iw*(1+{float(boom):.3f}*exp(-t/0.09))/2)*2':"
            f"'trunc(ih*(1+{float(boom):.3f}*exp(-t/0.09))/2)*2':eval=frame,"
            f"crop={tw}:{th}")
    if shake:
        # Tremor leve via crop deslocado senoidal (eq. simples, sem depender de tempo absoluto).
        parts.append("crop=w='iw-8':h='ih-8':x='4+4*sin(t*40)':y='4+4*cos(t*33)'")
        parts.append(f"pad={tw}:{th}:4:4:black")
    # O squash comprime/estica o CONTEÚDO, mas a saída continua w x h:
    # se o conteúdo deformado for maior que o canvas, corta o centro;
    # se for menor, completa com bordas pretas.
    pw, ph = max(w, tw), max(h, th)
    parts.append(f"pad={pw}:{ph}:({pw}-iw)/2:({ph}-ih)/2:black")
    if pw != w or ph != h:
        parts.append(f"crop={w}:{h}:({pw}-{w})/2:({ph}-{h})/2")
    parts.append(f"fps={fps},format=yuv420p")
    return ",".join(parts)


def render_job(job: dict, on_log=None, on_progress=None) -> Path:
    """Executa a renderização. `job` vem do app.py (ver presets/default.json).

    Campos usados: mix, media[], beats, cut_mode, min_cut, squash,
    squash_intensity, zoom, shake, resolution, custom_w/h, subtitles,
    style, font_path, overlay {image, title, artist, start, end,
    manual_x, manual_y}, output, snippet_start, snippet_duration,
    yolo_center, manual_crop, sharpness, noise, flash_beat,
    flash_intensity, jump_cut, jump_factor, fps, pixelate,
    beat_boom, boom_intensity (preset I won't).
    Automático × manual por item (preview da GUI): frame_mode
    ("auto" = YOLO/centro/slider, "manual" = arrastado no preview,
    com manual_crop/manual_crop_y/manual_zoom), stretch_mode
    ("auto" = squash, "manual" = manual_stretch_y), legenda manual
    via style["manual_sub_y"] e card manual via overlay manual_x/y.
    Cada item decide sozinho: dá p/ enquadrar manual com legenda
    automática, esticar manual com YOLO, etc.

    Trecho (snippet): quando snippet_start/snippet_duration estão
    presentes, só esse trecho do áudio é renderizado: o áudio é
    cortado com -ss/-t, os beats são filtrados e deslocados p/ 0,
    as legendas são recortadas (clip_subtitles) e o card de
    encerramento é deslocado junto. Sem eles, renderiza a música
    inteira, como antes.
    """
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg não encontrado. Instale o ffmpeg (ver README) e tente de novo.")
    log = on_log or (lambda m: None)
    progress = on_progress or (lambda p: None)

    mix = Path(job["mix"])
    full_duration = probe_duration(mix) or 0.0
    if full_duration <= 0:
        raise RuntimeError("Não consegui ler a duração do áudio da mixagem.")
    snippet_start = float(job.get("snippet_start") or 0.0)
    if snippet_start < 0 or snippet_start >= full_duration:
        raise RuntimeError(f"Início do trecho inválido: {snippet_start}s (áudio tem {full_duration:.1f}s).")
    snippet_duration = job.get("snippet_duration")
    duration = float(snippet_duration) if snippet_duration else full_duration - snippet_start
    if duration <= 0 or snippet_start + duration > full_duration + 0.01:
        raise RuntimeError(f"Trecho inválido: {snippet_start}s + {duration}s passa do fim do áudio ({full_duration:.1f}s).")
    snippet_end = snippet_start + duration
    if snippet_start or snippet_duration:
        log(f"Trecho: {snippet_start:.1f}s – {snippet_end:.1f}s ({duration:.1f}s de {full_duration:.1f}s)")
    w, h = resolve_resolution(job.get("resolution", "9:16"),
                              (job.get("custom_w"), job.get("custom_h"))
                              if job.get("resolution") == "custom" else None)
    log(f"Saída {w}x{h}, duração {duration:.1f}s")

    media = [Path(m) for m in job.get("media", [])]
    if not media:
        raise RuntimeError("Envie ao menos um vídeo ou imagem de base.")
    subs = clip_subtitles(job.get("subtitles") or [], snippet_start, snippet_end)
    overlay = job.get("overlay") or {}
    out = Path(job["output"])
    out.parent.mkdir(parents=True, exist_ok=True)

    # --- Cache: nada mudou = nada renderiza; só legenda/card/fonte
    # mudou = fundo vem do cache e só a composição final roda. ---
    plan = cache_paths(job)
    fps = _effective(job)["fps"]
    force = bool(job.get("force_render"))
    if plan["final_hit"] and not force:
        shutil.copyfile(plan["final_path"], out)
        progress(100)
        log("Cache: esse vídeo exato já foi renderizado — nada a renderizar. "
            f"Pronto: {out} ({out.stat().st_size // 1024} KB)")
        return out
    bg_hit = plan["bg_hit"] and not force
    if bg_hit:
        log("Cache: fundo reaproveitado — só legenda/card/áudio por cima "
            "(fonte/texto novo não renderiza o fundo de novo).")
        progress(75)
    elif force:
        log("Renderizando do zero (cache ignorado a pedido).")

    # Legendas -> .ass (se houver; `subs` já está recortada p/ o trecho)
    ass_path = None
    if subs:
        ass_path = TEMP_DIR / f"ass-{plan['final_key']}.ass"
        ass_path.write_text(
            to_ass(subs, job.get("style", {}), job.get("font_path")),
            encoding="utf-8")
        log(f"Legendas: {len(subs)} linhas -> {ass_path.name}")

    if not bg_hit:
        # Beats do trecho, deslocados p/ 0; legendas recortadas p/ o trecho.
        beats = [round(float(b) - snippet_start, 3) for b in job.get("beats", [])
                 if snippet_start <= float(b) < snippet_end]
        subs = clip_subtitles(job.get("subtitles") or [], snippet_start, snippet_end)
        from .beat import cut_points
        cuts = cut_points(beats, min_interval=float(job.get("min_cut", 0.5)), duration=duration)
        # Segmentos: cada mídia cobre um trecho entre cortes, em rodízio.
        bounds = [0.0] + cuts
        segments = []
        for i in range(len(bounds) - 1):
            a, b = bounds[i], bounds[i + 1]
            if b - a < 0.05:
                continue
            segments.append((media[i % len(media)], a, b - a))
        if not segments:
            segments = [(media[0], 0.0, duration)]
        log(f"{len(segments)} segmentos, modo de corte: {job.get('cut_mode', 'beat')}")

        # --- Centralizar na pessoa (YOLO) / posição manual / salto ---
        # Tudo desligado por padrão: sem essas opções, o vídeo de fundo
        # recomeça do início a cada segmento e o corte fica centralizado,
        # exatamente como antes.
        frame_manual = job.get("frame_mode") == "manual"
        stretch_manual = job.get("stretch_mode") == "manual"
        # Enquadramento manual manda no corte: YOLO nem roda.
        yolo_on = bool(job.get("yolo_center")) and not frame_manual
        manual_crop = min(1.0, max(0.0, float(job.get("manual_crop", 0.5))))
        manual_crop_y = min(1.0, max(0.0, float(job.get("manual_crop_y", 0.5))))
        manual_zoom = min(3.0, max(0.5, float(job.get("manual_zoom", 1.0))))
        manual_stretch_y = min(2.5, max(0.4, float(job.get("manual_stretch_y", 1.0))))
        if frame_manual or stretch_manual:
            log(f"Enquadramento {'manual (preview)' if frame_manual else 'automático'} · "
                f"esticar {'manual ' + format(manual_stretch_y, '.2f') + '×' if stretch_manual else 'automático (squash)'}")
        jump_on = bool(job.get("jump_cut"))
        jump_factor = min(4.0, max(1.0, float(job.get("jump_factor", 2.0))))
        flash = float(job.get("flash_intensity", 0.25)) if job.get("flash_beat") else 0.0
        flash = min(0.5, max(0.0, flash))
        fps = min(60, max(24, int(job.get("fps", 30) or 30)))
        boom = float(job.get("boom_intensity", 0.06)) if job.get("beat_boom") else 0.0
        boom = min(0.15, max(0.0, boom))
        pixelate = min(8, max(1, int(job.get("pixelate", 1) or 1)))
        vid_dur: dict[str, float] = {}
        for m in set(media):
            if not _is_image(m):
                vid_dur[str(m)] = probe_duration(m) or 0.0
        yolo_centers: dict[str, list] = {}
        if yolo_on:
            try:
                from .yolo_center import (crop_frac_at, detect_person_centers,
                                          yolo_available)
                if not yolo_available():
                    log("YOLO: onnxruntime não instalado — corte centralizado. "
                        "(pip install -r requirements-optional.txt)")
                else:
                    for m in set(media):
                        if _is_image(m):
                            continue
                        log(f"YOLO: detectando a pessoa em {Path(m).name}… "
                            "(1 fps, pode demorar)")
                        centers = detect_person_centers(m, on_log=log)
                        yolo_centers[str(m)] = centers
            except Exception as e:
                log(f"YOLO falhou ({e}) — corte centralizado.")
                yolo_centers = {}
        # De onde cada segmento tira o vídeo de fundo + posição do corte.
        # Relógio do salto: cada mídia tem o seu (o vídeo avança e, ao
        # chegar no fim, recomeça do início).
        jump_clock: dict[str, float] = {}
        seg_params: list[tuple[float, float | None, dict | None]] = []
        # Escala do esticar: manual = só vertical; automático = squash.
        if stretch_manual:
            frame_sx, frame_sy = 1.0, manual_stretch_y
        else:
            frame_sx, frame_sy = squash_stretch_params(
                job.get("squash", "none"), float(job.get("squash_intensity", 0.25)))
        for (m, a, seg_dur) in segments:
            key = str(m)
            if _is_image(m):
                framing = None
                if frame_manual or stretch_manual:
                    framing = {"fx": manual_crop, "fy": manual_crop_y,
                               "zoom": manual_zoom if frame_manual else 1.0,
                               "scale_x": frame_sx, "scale_y": frame_sy}
                seg_params.append((0.0, None, framing))
                continue
            dur = vid_dur.get(key, 0.0)
            if jump_on and dur > 0:
                vs = jump_clock.get(key, 0.0) % dur
                if vs + seg_dur > dur:
                    vs = 0.0
                jump_clock[key] = vs + seg_dur * jump_factor
            elif yolo_on and dur > 0:
                # O vídeo acompanha a música (tempo absoluto da música).
                vs = (snippet_start + a) % dur
                if vs + seg_dur > dur:
                    vs = 0.0
            else:
                vs = 0.0
            centers = yolo_centers.get(key)
            if centers:
                frac = crop_frac_at(vs + seg_dur / 2, centers, default=manual_crop)
            else:
                frac = manual_crop
            framing = None
            if frame_manual or stretch_manual:
                framing = {"fx": frac, "fy": manual_crop_y if frame_manual else 0.5,
                           "zoom": manual_zoom if frame_manual else 1.0,
                           "scale_x": frame_sx, "scale_y": frame_sy}
            seg_params.append((vs, frac, framing))

        # Monta o filter_complex.
        inputs, filters = [], []
        for i, (m, _a, seg_dur) in enumerate(segments):
            inputs += ["-i", str(m)]
            vs, frac, framing = seg_params[i]
            # Imagens precisam de -loop 1; vídeos usam -ss/-t via trim no filtro.
            f = _segment_filter(i, m, seg_dur, w, h,
                                job.get("squash", "none"),
                                float(job.get("squash_intensity", 0.25)),
                                bool(job.get("zoom", True)),
                                bool(job.get("shake", False)) and job.get("cut_mode") in ("shake", "beat"),
                                video_start=vs, crop_frac=frac, flash=flash,
                                framing=framing, fps=fps, boom=boom)
            filters.append(f"[v{i}]")
            # O filtro acima já foi escrito como cadeia completa? Reescreve com rótulo:
            filters[-1] = f"[{i}:v]{f}[v{i}]"
        # Imagens: garantir duração via -loop 1 no input (adicionado no comando).
        n = len(segments)
        concat_inputs = "".join(f"[v{i}]" for i in range(n))
        filters.append(f"{concat_inputs}concat=n={n}:v=1:a=0,fps={fps},format=yuv420p[vcat]")
        last = "[vcat]"
        # Nitidez + ruído (nessa ordem: primeiro o sharpness, depois o
        # ruído — é o efeito do vídeo do Juliano). Aplicado no vídeo todo,
        # ANTES das legendas, para a letra continuar limpa por cima.
        if pixelate > 1:
            # Serrilhado PSX: reduz e amplia com neighbor (pixel blocado),
            # antes de nitidez/grão e das legendas (letra continua limpa).
            filters.append(
                f"{last}scale={w // pixelate}:{h // pixelate}:flags=neighbor,"
                f"scale={w}:{h}:flags=neighbor[vpix]")
            last = "[vpix]"
            log(f"Pixelate serrilhado: {pixelate}x")
        sharp = min(2.0, max(0.0, float(job.get("sharpness", 0) or 0)))
        noise = min(50.0, max(0.0, float(job.get("noise", 0) or 0)))
        if sharp > 0:
            filters.append(f"{last}unsharp=5:5:{sharp:.2f}:5:5:0.0[vsh]")
            last = "[vsh]"
            log(f"Nitidez (unsharp): {sharp:.1f}")
        if noise > 0:
            filters.append(f"{last}noise=alls={noise:.0f}:allf=t+u[vno]")
            last = "[vno]"
            log(f"Ruído/grão: {noise:.0f}")
        # Fecha o grafo do FUNDO e guarda no cache (sem áudio, sem
        # legenda, sem card — isso é a composição final, que é leve).
        # CRF 16: o fundo é intermediário, guarda qualidade p/ a
        # composição final não degradar em cima de degradado.
        filters.append(f"{last}format=yuv420p[vbgout]")
        cmd_inputs: list[str] = []
        for i, (m, _a, seg_dur) in enumerate(segments):
            if _is_image(m):
                cmd_inputs += ["-loop", "1", "-t", str(seg_dur), "-i", str(m)]
            else:
                cmd_inputs += ["-i", str(m)]
        bg_tmp = CACHE_DIR / f".bg-{plan['bg_key']}-{job['id']}.tmp.mp4"
        log("Renderizando o fundo (parte pesada)…")
        _run_ffmpeg([ffmpeg, "-y", "-v", "info"] + cmd_inputs + [
            "-filter_complex", ";".join(filters),
            "-map", "[vbgout]", "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
            "-pix_fmt", "yuv420p", "-r", str(fps),
            "-t", str(round(duration, 3)), "-movflags", "+faststart",
            str(bg_tmp)], duration, log, progress, 5, 75)
        os.replace(bg_tmp, plan["bg_path"])
        log(f"Fundo guardado no cache ({plan['bg_path'].stat().st_size // 1024} KB) — "
            "trocar fonte/legenda/card agora não renderiza o fundo de novo.")
    # --- Composição final (leve): fundo do cache + card + legenda
    # ASS + fade + áudio. É só isso que roda quando a fonte muda. ---
    filters = []
    last = "[0:v]"
    if overlay.get("image") and Path(overlay["image"]).exists():
        ov_idx = 1
        # Tempos do card chegam em tempo absoluto da música; desloca p/ o trecho.
        # (O padrão, sem start/end, é os últimos 8 s do trecho.)
        o_start = max(0.0, min(duration - 0.5,
                                float(overlay.get("start", max(0.0, snippet_end - 8))) - snippet_start))
        o_end = max(o_start + 0.5, min(duration,
                                        float(overlay.get("end", snippet_end)) - snippet_start))
        # Card manual: posição arrastada no preview (fração do corte);
        # automático = corte centralizado, como antes.
        ov_fx = min(1.0, max(0.0, float(overlay.get("manual_x", 0.5))))
        ov_fy = min(1.0, max(0.0, float(overlay.get("manual_y", 0.5))))
        filters.append(
            f"[{ov_idx}:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}:x='(iw-{w})*{ov_fx:.4f}':y='(ih-{h})*{ov_fy:.4f}',"
            f"format=yuva420p,fade=t=in:st={o_start}:d=0.5:"
            f"alpha=1,fade=t=out:st={o_end - 0.5}:d=0.5:alpha=1[ov]")
        filters.append(f"{last}[ov]overlay=0:0:enable='between(t,{o_start},{o_end})'[vov]")
        last = "[vov]"
        title = (overlay.get("title") or "").replace("'", "")
        artist = (overlay.get("artist") or "").replace("'", "")
        if title:
            font = job.get("font_path") or ""
            font_opt = f":fontfile='{font}'" if font else ""
            filters.append(
                f"{last}drawtext=text='{title}'{font_opt}:fontsize=72:fontcolor=white:"
                f"borderw=2:bordercolor=black:x=(w-text_w)/2:"
                f"y=h-260:enable='between(t,{o_start},{o_end})'[vtxt]")
            last = "[vtxt]"
        if artist:
            font = job.get("font_path") or ""
            font_opt = f":fontfile='{font}'" if font else ""
            filters.append(
                f"{last}drawtext=text='{artist}'{font_opt}:fontsize=44:fontcolor=white:"
                f"borderw=2:bordercolor=black:x=(w-text_w)/2:"
                f"y=h-180:enable='between(t,{o_start},{o_end})'[vfin]")
            last = "[vfin]"
    # Legendas ASS por cima de tudo.
    if ass_path:
        ass_esc = str(ass_path).replace("'", "'\\''")
        font_dir = (Path(job["font_path"]).parent if job.get("font_path")
                    else FONTS_DIR)
        fonts_esc = str(font_dir).replace("'", "'\\''")
        # fontsdir: sem isso o libass não acha as fontes de assets/fonts
        # (ex.: VT323 do preset I won't caía numa fonte qualquer).
        filters.append(f"{last}ass='{ass_esc}':fontsdir='{fonts_esc}'[vsub]")
        last = "[vsub]"
    # Fade de abertura/fechamento do vídeo.
    filters.append(f"{last}fade=t=in:st=0:d=0.5,fade=t=out:st={duration - 0.5}:d=0.5[vout]")

    # Inputs da composição: [0]=fundo (cache), [1]=card se houver,
    # último = áudio da mixagem cortado no trecho.
    cmd_inputs = ["-i", str(plan["bg_path"])]
    if overlay.get("image") and Path(overlay["image"]).exists():
        cmd_inputs += ["-i", str(overlay["image"])]
    audio_inputs: list[str] = []
    if snippet_start or snippet_duration:
        audio_inputs = ["-ss", str(round(snippet_start, 3)),
                        "-t", str(round(duration, 3))]
    mix_idx = 1 + (1 if overlay.get("image") and Path(overlay["image"]).exists() else 0)
    final_tmp = CACHE_DIR / f".final-{plan['final_key']}-{job['id']}.tmp.mp4"
    log("Composição final: legenda/card/fade/áudio sobre o fundo…")
    _run_ffmpeg([ffmpeg, "-y", "-v", "info"] + cmd_inputs + audio_inputs + [
        "-i", str(mix),
        "-filter_complex", ";".join(filters),
        "-map", "[vout]", "-map", f"{mix_idx}:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-r", str(fps),
        "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
        str(final_tmp)], duration, log, progress, 75, 98)
    os.replace(final_tmp, plan["final_path"])
    shutil.copyfile(plan["final_path"], out)
    progress(100)
    log(f"Pronto: {out} ({out.stat().st_size // 1024} KB) — "
        "guardado no cache; renderizar igual de novo não custa nada.")
    return out
