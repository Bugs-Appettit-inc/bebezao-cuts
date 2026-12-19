"""Legendas: modelo interno, SRT / JSON / ASS.

Modelo interno (o que a GUI edita): lista de dicts
    {"start": float, "end": float, "text": str}
Funções de edição (dividir / mesclar / adicionar / remover) são puras,
para a GUI poder chamá-las via API sem tocar em arquivo.
"""
from __future__ import annotations

import difflib
import json
import random
import re
import unicodedata
from pathlib import Path


def _fmt_srt(t: float) -> str:
    h, r = divmod(max(0.0, t), 3600)
    m, s = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int((s % 1) * 1000):03d}"


def _parse_srt_time(s: str) -> float:
    m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", s.strip())
    if not m:
        raise ValueError(f"Tempo SRT inválido: {s!r}")
    h, mi, sec, ms = map(int, m.groups())
    return h * 3600 + mi * 60 + sec + ms / 1000.0


def to_srt(subs: list[dict]) -> str:
    out = []
    for i, s in enumerate(subs, 1):
        out.append(f"{i}\n{_fmt_srt(s['start'])} --> {_fmt_srt(s['end'])}\n{s['text'].strip()}\n")
    return "\n".join(out)


def from_srt(text: str) -> list[dict]:
    subs, blocks = [], re.split(r"\n\s*\n", text.strip())
    for b in blocks:
        lines = [l for l in b.strip().splitlines() if l.strip()]
        if len(lines) < 2:
            continue
        # linha 0 pode ser o índice; a linha de tempo tem "-->"
        time_line = next((l for l in lines if "-->" in l), None)
        if not time_line:
            continue
        a, b_ = time_line.split("-->")
        txt = "\n".join(lines[lines.index(time_line) + 1:])
        subs.append({"start": _parse_srt_time(a), "end": _parse_srt_time(b_),
                     "text": txt.strip()})
    return sorted(subs, key=lambda s: s["start"])


def parse_lyrics_input(text: str) -> list[str]:
    """Letra colada pelo usuário -> lista de linhas (1 linha = 1 legenda).

    Aceita letra pura (uma linha por verso), .srt colado (os tempos
    são ignorados — quem manda é a sincronização nova) e .lrc
    (carimbos [mm:ss] removidos). Linhas só de seção, tipo
    [Refrão] / (verso), e linhas vazias são descartadas.
    """
    text = (text or "").strip()
    if not text:
        return []
    if "-->" in text:  # SRT: fica só o texto de cada bloco
        return [s["text"].replace("\n", " ").strip()
                for s in from_srt(text) if s["text"].strip()]
    lines = []
    for raw in text.splitlines():
        line = re.sub(r"\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\]", "", raw).strip()
        if not line:
            continue
        if re.fullmatch(r"[\[\(].*[\]\)]", line):  # [Refrão], (intro)…
            continue
        lines.append(line)
    return lines


def _norm_token(word: str) -> str:
    w = unicodedata.normalize("NFKD", word.lower())
    w = "".join(c for c in w if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", w)


def align_lyrics(lines: list[str], words: list[dict]) -> tuple[list[dict], dict]:
    """Casa a letra pronta com os tempos palavra-a-palavra do Whisper.

    O texto final é o da letra do usuário (não o que o Whisper
    entendeu): o Whisper só fornece ONDE cada palavra cai no áudio.
    Palavras iguais viram âncoras; entre âncoras, os tempos são
    interpolados na ordem. Devolve (legendas, {matched, total}).
    """
    lyric_tokens: list[tuple[int, str]] = []  # (linha, token normalizado)
    for li, line in enumerate(lines):
        for tok in line.split():
            lyric_tokens.append((li, _norm_token(tok)))
    heard = [(_norm_token(w["text"]), float(w["start"]), float(w["end"]))
             for w in words if _norm_token(w["text"])]
    if not lyric_tokens:
        raise ValueError("Cole a letra primeiro (uma linha por verso).")
    if not heard:
        raise ValueError("O Whisper não achou palavras no áudio — confira o vocal/mix.")

    a = [t for _, t in lyric_tokens]
    b = [t for t, _, _ in heard]
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    anchors: dict[int, int] = {}  # índice na letra -> índice no ouvido
    for block in matcher.get_matching_blocks():
        for k in range(block.size):
            anchors[block.a + k] = block.b + k
    matched = len(anchors)

    # Tempo (start, end) de cada token da letra.
    times: list[tuple[float, float] | None] = [None] * len(a)
    for li_idx, wi in anchors.items():
        times[li_idx] = (heard[wi][1], heard[wi][2])

    anchor_idx = sorted(anchors)
    avg_dur = 0.35
    if anchor_idx:
        durs = [heard[anchors[i]][2] - heard[anchors[i]][1] for i in anchor_idx]
        avg_dur = max(0.12, sum(durs) / len(durs))
    # Preenche os buracos interpolando entre âncoras vizinhas;
    # antes da 1ª / depois da última, anda avg_dur por palavra.
    for i in range(len(a)):
        if times[i] is not None:
            continue
        prev = max((j for j in anchor_idx if j < i), default=None)
        nxt = min((j for j in anchor_idx if j > i), default=None)
        if prev is not None and nxt is not None:
            t0, t1 = times[prev][1], times[nxt][0]
            frac = (i - prev) / (nxt - prev)
            start = t0 + (t1 - t0) * frac
            times[i] = (start, start + max(0.12, (t1 - t0) / (nxt - prev)))
        elif prev is not None:
            start = times[prev][1] + avg_dur * (i - prev - 1)
            times[i] = (start, start + avg_dur)
        elif nxt is not None:
            end = max(0.0, times[nxt][0] - avg_dur * (nxt - i - 1))
            times[i] = (max(0.0, end - avg_dur), end)
        else:  # nenhuma âncora: espalha pela duração ouvida
            t0, t1 = heard[0][1], heard[-1][2]
            start = t0 + (t1 - t0) * i / len(a)
            times[i] = (start, start + max(0.12, (t1 - t0) / len(a)))

    subs: list[dict] = []
    for li, line in enumerate(lines):
        idx = [i for i, (l, _) in enumerate(lyric_tokens) if l == li]
        if not idx:
            continue
        start = times[idx[0]][0]
        end = times[idx[-1]][1] + 0.15
        subs.append({"start": round(max(0.0, start), 3),
                     "end": round(max(end, start + 0.3), 3),
                     "text": line.strip()})
    # Sem sobreposição: o fim de uma não passa do início da próxima.
    for i in range(len(subs) - 1):
        if subs[i]["end"] > subs[i + 1]["start"]:
            subs[i]["end"] = round(max(subs[i]["start"] + 0.2,
                                       subs[i + 1]["start"]), 3)
    return subs, {"matched": matched, "total": len(a)}


def to_json(subs: list[dict]) -> str:
    return json.dumps(subs, ensure_ascii=False, indent=2)


def from_json(text: str) -> list[dict]:
    data = json.loads(text)
    if isinstance(data, dict):
        data = data.get("segments", data.get("subtitles", []))
    return [{"start": float(s["start"]), "end": float(s["end"]),
             "text": str(s["text"])} for s in data]


def _ass_time(t: float) -> str:
    h, r = divmod(max(0.0, t), 3600)
    m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{int(s):02d}.{int((s % 1) * 100):02d}"


def _ass_color(hexcolor: str) -> str:
    """#RRGGBB -> &HBBGGRR& (formato ASS, com alfa 00 = opaco)."""
    h = hexcolor.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H00{b}{g}{r}".upper()


def to_ass(subs: list[dict], style: dict, font_path: str | None = None) -> str:
    """Gera .ass com o estilo configurado na GUI (fonte, tamanho, contorno...)."""
    from .fonts import font_family_name
    font = style.get("font_name", "Oswald")
    if font_path:
        font = font_family_name(font_path)
    size = style.get("font_size", 64)
    # Esticar a letra: ScaleX/ScaleY do ASS, em % (100 = normal).
    try:
        scale_x = max(50, min(200, int(style.get("scale_x", 100))))
    except (TypeError, ValueError):
        scale_x = 100
    try:
        scale_y = max(50, min(200, int(style.get("scale_y", 100))))
    except (TypeError, ValueError):
        scale_y = 100
    primary = _ass_color(style.get("color", "#FFFFFF"))
    outline_c = _ass_color(style.get("outline_color", "#000000"))
    shadow_c = _ass_color(style.get("shadow_color", "#000000"))
    outline = style.get("outline", 3)
    shadow = style.get("shadow", 2)
    # Posição vertical (Alignment ASS): 2=baixo-centro, 5=meio-centro, 8=topo-centro.
    align = { "bottom": 2, "middle": 5, "top": 8 }.get(style.get("position", "bottom"), 2)
    margin_v = style.get("margin_v", 60)
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n"
        "WrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, "
        "SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
        "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font},{size},{primary},&H000000FF,{outline_c},{shadow_c},"
        f"1,0,0,0,{scale_x},{scale_y},0,0,1,{outline},{shadow},{align},20,20,{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, "
        "MarginV, Effect, Text\n"
    )
    # Legenda manual (arrastada no preview): posição vertical livre,
    # fração 0..1 da altura (0 = topo, 0,5 = meio, 1 = embaixo),
    # sempre centrada na horizontal. Sem manual_sub_y, vale a
    # posição automática (bottom/middle/top) do estilo.
    manual_y = style.get("manual_sub_y")
    pos_tag = ""
    if manual_y is not None:
        try:
            fy = min(1.0, max(0.0, float(manual_y)))
            pos_tag = "{\\an5\\pos(540," + str(int(round(fy * 1920))) + ")}"
        except (TypeError, ValueError):
            pos_tag = ""
    if style.get("kinetic"):
        return header + _kinetic_events(subs, size, bool(style.get("kinetic_colors", False)), bool(style.get("kinetic_emoji", True)))
    events = "".join(
        f"Dialogue: 0,{_ass_time(s['start'])},{_ass_time(s['end'])},Default,,0,0,0,,"
        f"{pos_tag}{s['text'].strip().replace(chr(10), chr(92) + 'N')}\n" for s in subs)
    return header + events


# Preset "I won't": lyric kinetic — cada palavra entra pulando num
# ponto diferente da tela (posição/tamanho/cor/rotação), construindo
# a linha em vez de legenda estática. Determinístico (seed fixa):
# mesmo render, mesmo resultado.
_KINETIC_SLOTS = [
    (300, 780), (760, 840), (540, 960), (280, 1080), (780, 1140),
    (540, 760), (300, 960), (780, 980), (540, 1160), (430, 860),
]
_KINETIC_COLOURS = ["&H00FFFFFF", "&H0000E5FF", "&H00FFD94D",
                    "&H00FF7AD9", "&H009DFF6E"]

# Emoji só quando a palavra combina (nada de emoji aleatório):
# mapa palavra normalizada (sem acento/pontuação) -> emoji.
_KINETIC_EMOJI = {
    "noite": "🌙", "lua": "🌙", "estrela": "⭐", "estrelas": "⭐",
    "ceu": "☁️", "sonho": "💭", "sonhos": "💭", "amor": "❤️",
    "coracao": "❤️", "fogo": "🔥", "estrada": "🛣️", "rua": "🛣️",
    "correndo": "🏃", "corre": "🏃", "velocidade": "💨", "carro": "🚗",
    "chuva": "🌧️", "sol": "☀️", "mar": "🌊", "dinheiro": "💸",
    "musica": "🎵", "danca": "💃", "festa": "🎉", "casa": "🏠",
    "cidade": "🌆", "morte": "💀", "vida": "🌱", "olhos": "👀",
    "beijo": "💋", "lagrima": "💧", "lagrimas": "💧", "sangue": "🩸",
    "night": "🌙", "moon": "🌙", "star": "⭐", "love": "❤️",
    "heart": "❤️", "fire": "🔥", "road": "🛣️", "run": "🏃",
    "running": "🏃", "rain": "🌧️", "sun": "☀️", "dream": "💭",
}


def _emoji_for(word: str) -> str:
    key = unicodedata.normalize("NFKD", word.lower())
    key = "".join(c for c in key if not unicodedata.combining(c))
    key = re.sub(r"[^a-z]", "", key)
    return _KINETIC_EMOJI.get(key, "")


def _kinetic_events(subs: list[dict], base_size: int,
                    colors: bool = False, emoji: bool = True) -> str:
    rng = random.Random(42)
    out = []
    for line_i, s in enumerate(subs):
        words = s["text"].split()
        if not words or s["end"] <= s["start"]:
            continue
        # Tempo de cada palavra proporcional ao tamanho dela na linha.
        weights = [len(w) + 2 for w in words]
        total = sum(weights)
        slots = _KINETIC_SLOTS[:]
        rng.shuffle(slots)
        t = float(s["start"])
        for i, (word, weight) in enumerate(zip(words, weights)):
            dur = (s["end"] - s["start"]) * weight / total
            w_start, w_end = t, float(s["end"]) + 0.12
            t += dur
            x, y = slots[i % len(slots)]
            # Não deixar palavra longa vazar da tela.
            half = 90 + len(word) * 34
            x = min(max(x, half), 1080 - half)
            # Palavra curta = soco grande; longa = menor p/ caber.
            rel = 1.36 if len(word) <= 3 else 1.14 if len(word) <= 5 else 0.89
            size = int(base_size * rel * rng.uniform(0.9, 1.15))
            angle = rng.choice([-7, -4, -2, 0, 2, 4, 7])
            # Menos cor por padrão: branco; cores só com o toggle ligado.
            colour = (_KINETIC_COLOURS[(line_i + i) % len(_KINETIC_COLOURS)]
                      if colors and i % 3 == 2 else "&H00FFFFFF")
            dx = rng.choice([-36, -18, 0, 18, 36])
            dy = rng.choice([-24, 0, 24])
            esc = word.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")
            if emoji and _emoji_for(word):
                esc += " " + _emoji_for(word)
            effect = (
                rf"{{\an5\pos({x},{y})\fs{size}\frz{angle}\c{colour}"
                rf"\fscx0\fscy0\t(0,110,\fscx118\fscy118)"
                rf"\t(110,190,\fscx100\fscy100)"
                rf"\move({x},{y},{x + dx},{y + dy},190,"
                rf"{max(300, int((w_end - w_start) * 1000))})\fad(0,140)}}")
            out.append(
                f"Dialogue: 0,{_ass_time(w_start)},{_ass_time(w_end)},"
                f"Default,,0,0,0,,{effect}{esc}\n")
    return "".join(out)


def clip_subtitles(subs: list[dict], start: float, end: float) -> list[dict]:
    """Recorta as legendas para o trecho [start, end) e desloca p/ 0.

    Mantém só as linhas que cruzam o trecho, aparando início/fim
    nas bordas do trecho. Linhas fora do trecho somem.
    """
    out = []
    for s in subs:
        if s["end"] <= start or s["start"] >= end:
            continue
        out.append({
            "start": round(max(s["start"], start) - start, 3),
            "end": round(min(s["end"], end) - start, 3),
            "text": s["text"],
        })
    return [s for s in out if s["end"] > s["start"]]


# --- Edição manual (usada pela aba Legendas) ---
def split_line(subs: list[dict], index: int, at: float) -> list[dict]:
    s = subs[index]
    if not (s["start"] < at < s["end"]):
        raise ValueError("O ponto de divisão deve estar dentro da linha.")
    words = s["text"].split()
    half = max(1, len(words) // 2)
    a = {"start": s["start"], "end": round(at, 3), "text": " ".join(words[:half])}
    b = {"start": round(at, 3), "end": s["end"], "text": " ".join(words[half:]) or s["text"]}
    return subs[:index] + [a, b] + subs[index + 1:]


def merge_lines(subs: list[dict], index: int) -> list[dict]:
    if index < 0 or index + 1 >= len(subs):
        raise ValueError("Não há próxima linha para mesclar.")
    a, b = subs[index], subs[index + 1]
    merged = {"start": a["start"], "end": b["end"],
              "text": f"{a['text'].strip()} {b['text'].strip()}".strip()}
    return subs[:index] + [merged] + subs[index + 2:]


def add_line(subs: list[dict], start: float, end: float, text: str) -> list[dict]:
    out = sorted(subs + [{"start": float(start), "end": float(end), "text": text}],
                 key=lambda s: s["start"])
    return out


def remove_line(subs: list[dict], index: int) -> list[dict]:
    return subs[:index] + subs[index + 1:]
