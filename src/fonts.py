"""Gerenciamento de fontes (upload .ttf/.otf + presets de estilo).

- Fonte padrão: estilo condensado alto (Bebas/Oswald/Impact). NÃO
  embutimos fonte proprietária: o projeto procura, nesta ordem,
  uma fonte enviada pelo usuário em assets/fonts/, uma fonte
  condensada do sistema (ex.: Oswald / DejaVu Sans Condensed) e,
  por último, a DejaVu Sans do sistema. O README explica como baixar
  a Bebas Neue / Oswald (licença livre, OFL) e colocar em assets/fonts/.
- Presets de estilo ficam em presets/*.json e são editáveis na GUI.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from .utils import FONTS_DIR, PRESETS_DIR, USER_FONTS_DIR

# Candidatos de fonte condensada no sistema (Linux/Termux/Windows).
SYSTEM_CANDIDATES = [
    "Oswald-Regular.ttf", "Oswald-Bold.ttf", "BebasNeue-Regular.ttf",
    "DejaVuSansCondensed-Bold.ttf", "DejaVuSansCondensed.ttf",
    "LiberationSansNarrow-Bold.ttf", "ArialNarrowBold.ttf",
    "DejaVuSans-Bold.ttf", "DejaVuSans.ttf",
]

DEFAULT_STYLE = {
    "font_name": "Oswald",
    "font_size": 64,
    "color": "#FFFFFF",
    "outline_color": "#000000",
    "shadow_color": "#000000",
    "outline": 3,
    "shadow": 2,
    "position": "bottom",      # bottom | middle | top
    "margin_v": 60,
    "alignment": "center",
    "max_chars_per_line": 32,
    # Esticar a letra: ScaleX/ScaleY do ASS, em % (100 = normal).
    # Ex.: 90 x 135 = alta e estreita, como no print do açoguibo.
    "scale_x": 100,
    "scale_y": 100,
}


def font_family_name(path: str | Path) -> str:
    """Nome de família real da fonte (o que o libass procura).

    Usa fc-scan quando disponível; sem ele, usa o nome do arquivo.
    Importante: "RubikGlitch-Regular.ttf" tem família "Rubik Glitch" —
    o ASS precisa do nome de família, não do nome do arquivo.
    """
    path = Path(path)
    try:
        out = subprocess.run(
            ["fc-scan", str(path)],
            capture_output=True, text=True, timeout=10)
        m = re.search(r'family:\s*"([^"]+)"', out.stdout or "")
        if m:
            return m.group(1)
    except Exception:
        pass
    return path.stem


def list_fonts() -> list[dict]:
    """Fontes disponíveis: enviadas + do sistema (se encontradas).

    O `name` é o nome de família real (ex.: "Rubik Glitch"), que é
    o que a GUI mostra e o que o ASS usa para achar a fonte.
    """
    out = []
    # Enviadas pelo usuário primeiro (pasta de dados); depois as que
    # vêm com o app. Do código-fonte as duas pastas são a mesma.
    seen_paths = set()
    for folder in (USER_FONTS_DIR, FONTS_DIR):
        for p in sorted(folder.glob("*.ttf")) + sorted(folder.glob("*.otf")):
            if str(p) in seen_paths:
                continue
            seen_paths.add(str(p))
            out.append({"name": font_family_name(p), "path": str(p), "source": "upload"})
    for name in SYSTEM_CANDIDATES:
        for base in (Path("/usr/share/fonts"), Path("/usr/share/fonts/truetype"),
                     Path.home() / ".fonts",
                     Path("C:/Windows/Fonts")):
            hit = next(base.rglob(name), None) if base.exists() else None
            if hit:
                out.append({"name": hit.stem, "path": str(hit), "source": "system"})
                break
    seen, uniq = set(), []
    for f in out:
        if f["name"] not in seen:
            seen.add(f["name"])
            uniq.append(f)
    return uniq


def resolve_font_path(font_name: str | None) -> str | None:
    """Resolve o caminho de uma fonte pelo nome (upload primeiro).

    Aceita o nome de família ("Rubik Glitch") ou o nome do arquivo
    ("RubikGlitch-Regular"), sem diferenciar maiúsculas/minúsculas.
    """
    if not font_name:
        return None
    want = font_name.lower()
    for f in list_fonts():
        if f["name"].lower() == want:
            return f["path"]
    for folder in (USER_FONTS_DIR, FONTS_DIR):
        for p in sorted(folder.glob("*.ttf")) + sorted(folder.glob("*.otf")):
            if p.stem.lower() == want:
                return str(p)
    return None


def load_preset(name: str) -> dict:
    p = PRESETS_DIR / f"{name}.json"
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        style = {**DEFAULT_STYLE, **data.get("subtitle_style", {})}
        return {**data, "subtitle_style": style}
    return {"subtitle_style": dict(DEFAULT_STYLE)}


def save_preset(name: str, data: dict) -> Path:
    p = PRESETS_DIR / f"{name}.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def save_uploaded_font(src_path: str | Path, filename: str) -> Path:
    dst = USER_FONTS_DIR / filename
    shutil.copyfile(src_path, dst)
    return dst
