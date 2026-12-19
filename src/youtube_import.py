"""Importar do YouTube por URL (áudio p/ mix ou MP4 de fundo).

Usa o yt-dlp como biblioteca Python — nunca shell com a URL do
usuário. Só aceita hosts do YouTube, um vídeo por vez (playlist é
recusada; link de vídeo dentro de playlist baixa só aquele vídeo),
com limites de duração/tamanho p/ não estourar o celular.

O download em si roda numa thread do app.py; aqui fica a validação
e a montagem das opções do yt-dlp, testável com um fake (sem baixar
nada de verdade nos testes).
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .utils import find_tool, safe_filename

ALLOWED_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com",
    "music.youtube.com", "youtu.be", "www.youtu.be",
}
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{6,20}$")

# Limites razoáveis p/ celular: música/clipe de fundo, não filme.
MAX_DURATION_S = 30 * 60          # 30 min
MAX_AUDIO_BYTES = 100 * 1024 * 1024   # 100 MB
MAX_VIDEO_BYTES = 300 * 1024 * 1024   # 300 MB (720p cabe folgado)


class YoutubeImportError(ValueError):
    """Erro de importação com mensagem pronta p/ mostrar na GUI (pt-BR)."""


def validate_youtube_url(url: str) -> str:
    """Valida a URL e devolve a forma canônica de um único vídeo.

    Recusa: host fora do YouTube, playlist, link sem id de vídeo,
    esquema que não seja http/https. Link `watch?v=…&list=…` vira só
    o vídeo (a playlist é ignorada, nunca baixada inteira).
    """
    raw = (url or "").strip()
    if not raw:
        raise YoutubeImportError("Cole o link do YouTube primeiro.")
    if len(raw) > 2048:
        raise YoutubeImportError("Link longo demais — cole só o link do vídeo.")
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        raise YoutubeImportError(
            "Link inválido: cole o endereço completo do vídeo no YouTube "
            "(começando com https://).")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        raise YoutubeImportError(
            "Só aceito link do YouTube (youtube.com, youtu.be ou "
            "music.youtube.com). Esse link é de outro site.")
    path = parsed.path or "/"
    if path.rstrip("/").endswith("/playlist") or path == "/playlist":
        raise YoutubeImportError(
            "Isso é uma playlist — playlist não entra. Abra o vídeo/música "
            "que você quer e cole o link dele.")
    video_id = None
    if host.endswith("youtu.be"):
        video_id = path.strip("/").split("/")[0] or None
    elif path == "/watch":
        video_id = (parse_qs(parsed.query).get("v") or [None])[0]
    else:
        parts = [p for p in path.split("/") if p]
        if len(parts) == 2 and parts[0] in ("shorts", "live", "embed", "v"):
            video_id = parts[1]
    if not video_id or not _VIDEO_ID.match(video_id):
        raise YoutubeImportError(
            "Não achei um vídeo nesse link. Abra o vídeo/música no YouTube, "
            "toque em Compartilhar e cole o link daqui.")
    return f"https://www.youtube.com/watch?v={video_id}"


def youtube_available() -> bool:
    """yt-dlp instalado? (sem importar pesado: só procura o módulo)"""
    import importlib.util
    return importlib.util.find_spec("yt_dlp") is not None


def _friendly_error(exc: Exception) -> str:
    msg = str(exc)
    low = msg.lower()
    if "private" in low:
        return "Esse vídeo é privado — não dá p/ importar."
    if "age" in low or "sign in" in low or "login" in low:
        return ("O YouTube pediu login/confirmação de idade p/ esse vídeo — "
                "não dá p/ importar por aqui.")
    if "unavailable" in low or "not available" in low or "removed" in low:
        return "Vídeo indisponível (removido ou bloqueado na sua região)."
    if "max-filesize" in low or "larger than" in low or "filesize" in low:
        return "Arquivo grande demais p/ o limite do app — tente um vídeo mais curto."
    if "duration" in low:
        return f"Vídeo longo demais — o limite é {MAX_DURATION_S // 60} minutos."
    # Detalhe técnico curto ajuda a diagnosticar, sem despejar traceback.
    detail = re.sub(r"\s+", " ", msg).strip()[:200]
    return f"Não consegui baixar do YouTube. {detail}" if detail else \
        "Não consegui baixar do YouTube. Confira o link e a internet e tente de novo."


def build_ydl_options(kind: str, dest_dir: Path, job_id: str,
                      on_progress=None) -> dict:
    """Opções do yt-dlp p/ `kind` = 'audio' (mp3 do mix) | 'media' (MP4 ≤720p)."""
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise YoutubeImportError(
            "ffmpeg não encontrado — ele é necessário p/ converter o áudio/"
            "juntar o vídeo. Instale o ffmpeg (ver README) e tente de novo.")
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    def hook(d: dict) -> None:
        if not on_progress:
            return
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            pct = round(100 * done / total) if total else None
            on_progress(pct, "Baixando do YouTube…")
        elif d.get("status") == "finished":
            on_progress(95, "Convertendo com o ffmpeg…")

    opts: dict = {
        # Um vídeo só, nunca a playlist; sem shell, sem arquivo de config
        # do usuário interferindo, com timeout p/ não travar p/ sempre.
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "ffmpeg_location": ffmpeg,
        "progress_hooks": [hook],
        "match_filter": _duration_filter,
        "outtmpl": str(dest_dir / f"youtube-{job_id}-%(title).80s.%(ext)s"),
        "restrictfilenames": True,
    }
    if kind == "audio":
        opts.update({
            "format": "bestaudio/best",
            "max_filesize": MAX_AUDIO_BYTES,
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }],
        })
    elif kind == "media":
        opts.update({
            # MP4 até 720p preferindo h264+aac (o celular toca/renderiza
            # sem esforço); se não houver, cai p/ o melhor ≤720p e o
            # ffmpeg do app junta vídeo+áudio no merge.
            "format": ("bestvideo[height<=720][ext=mp4][vcodec^=avc1]"
                       "+bestaudio[ext=m4a]"
                       "/bestvideo[height<=720]+bestaudio"
                       "/best[height<=720][ext=mp4]/best[height<=720]/best"),
            "merge_output_format": "mp4",
            "max_filesize": MAX_VIDEO_BYTES,
        })
    else:
        raise YoutubeImportError("Tipo de importação inválido.")
    return opts


def _duration_filter(info: dict, *, incomplete: bool = False):
    """match_filter do yt-dlp: recusa vídeo longo demais antes de baixar."""
    duration = info.get("duration")
    if duration and duration > MAX_DURATION_S:
        return (f"duration: vídeo de {int(duration // 60)} min passa do "
                f"limite de {MAX_DURATION_S // 60} min")
    if info.get("is_live"):
        return "duration: live em andamento não entra — espere virar vídeo."
    return None


def _final_path(info: dict, dest_dir: Path, job_id: str, kind: str) -> Path | None:
    """Arquivo final depois do pós-processamento (mp3/mp4)."""
    want = ".mp3" if kind == "audio" else ".mp4"
    for req in info.get("requested_downloads") or []:
        fp = req.get("filepath")
        if fp and Path(fp).exists():
            return Path(fp)
    candidates = sorted(Path(dest_dir).glob(f"youtube-{job_id}-*{want}"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    if candidates:
        return candidates[0]
    # Fallback: qualquer arquivo do job (o app valida a extensão).
    any_candidates = sorted(Path(dest_dir).glob(f"youtube-{job_id}-*"),
                            key=lambda p: p.stat().st_mtime, reverse=True)
    return any_candidates[0] if any_candidates else None


def download_youtube(kind: str, url: str, dest_dir: Path, job_id: str,
                     on_progress=None, ydl_factory=None) -> dict:
    """Baixa 1 vídeo do YouTube e devolve {path, name, title, duration}.

    `ydl_factory` é p/ teste (fake do yt_dlp.YoutubeDL); em produção,
    importa o yt_dlp de verdade — se ele não estiver instalado, erro
    claro em pt-BR sem derrubar o app.
    """
    canonical = validate_youtube_url(url)
    opts = build_ydl_options(kind, dest_dir, job_id, on_progress=on_progress)
    if ydl_factory is None:
        try:
            from yt_dlp import YoutubeDL
        except Exception:
            raise YoutubeImportError(
                "O importador do YouTube (yt-dlp) não está instalado nesta "
                "versão. Atualize o app ou rode: pip install yt-dlp")
        ydl_factory = YoutubeDL
    try:
        with ydl_factory(opts) as ydl:
            info = ydl.extract_info(canonical, download=True)
    except YoutubeImportError:
        raise
    except Exception as e:
        raise YoutubeImportError(_friendly_error(e)) from e
    if not info:
        raise YoutubeImportError("O YouTube não devolveu esse vídeo — confira o link.")
    # match_filter recusando devolve info sem download: sem arquivo, erro.
    path = _final_path(info, Path(dest_dir), job_id, kind)
    if path is None or not path.exists() or path.stat().st_size == 0:
        duration = info.get("duration")
        if duration and duration > MAX_DURATION_S:
            raise YoutubeImportError(
                f"Vídeo longo demais ({int(duration // 60)} min) — "
                f"o limite é {MAX_DURATION_S // 60} minutos.")
        raise YoutubeImportError(
            "O download terminou sem arquivo (grande/longo demais ou "
            "indisponível). Tente outro link.")
    # Nome final limpo e previsível, mantendo o título reconhecível.
    title = str(info.get("title") or path.stem)
    clean = safe_filename(f"{title}{path.suffix.lower()}")
    prefix = "mix-youtube-" if kind == "audio" else "media-youtube-"
    final = Path(dest_dir) / f"{prefix}{job_id}-{clean}"
    if path.resolve() != final.resolve():
        path.replace(final)
    return {"path": str(final), "name": final.name, "title": title,
            "duration": info.get("duration")}
