"""Centralizar o corte 9:16 na pessoa (YOLOv8n via onnxruntime).

Só onnxruntime + numpy + PIL — sem torch, sem ultralytics (torch de
~800 MB é inviável no Termux). Tudo aqui é opcional: sem onnxruntime
ou sem modelo, as funções devolvem "sem detecção" e o render cai de
volta para o corte centralizado, sem erro.

Modelo: yolov8n.onnx (12,8 MB, pesos YOLOv8 — licença AGPL-3.0 da
Ultralytics). Já vai no repo em assets/models/yolov8n.onnx; se faltar,
baixa sozinho na primeira ativação.

Como funciona:
1. Amostra o vídeo a 1 fps e roda o YOLO em cada quadro.
2. Ganha a MAIOR caixa "person" (resolve dupla detecção) com
   confiança >= 0,5.
3. Converte o centro da pessoa em fração do deslocamento do corte:
   0 = corte todo à esquerda, 1 = todo à direita, 0,5 = centrado.
4. Suaviza com mediana móvel (janela 5) + EMA, para o corte não
   tremer; sem detecção, mantém o último valor (nunca pula p/ o
   centro do nada).
"""
from __future__ import annotations

import statistics
import subprocess
import urllib.request
from pathlib import Path

from .utils import ASSETS_DIR, TEMP_DIR, find_tool, probe_duration, probe_size

MODEL_URL = "https://huggingface.co/cabelo/yolov8/resolve/main/yolov8n.onnx"
MODEL_DIR = ASSETS_DIR / "models"
MODEL_PATH = MODEL_DIR / "yolov8n.onnx"
IMG = 640          # entrada do YOLOv8n (letterbox 640x640)
CONF_DEFAULT = 0.5
FPS_DEFAULT = 1.0


def yolo_available() -> bool:
    """True se onnxruntime (+ numpy/PIL) estiver instalado."""
    try:
        import onnxruntime  # noqa: F401
        import numpy  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:
        return False


def get_model_path(on_log=None) -> Path:
    """Caminho do yolov8n.onnx — baixa da 1ª vez se não existir."""
    if MODEL_PATH.exists():
        return MODEL_PATH
    log = on_log or (lambda m: None)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    log(f"Baixando o modelo YOLOv8n (12,8 MB, só na 1ª vez)…")
    tmp = MODEL_PATH.with_suffix(".onnx.tmp")
    try:
        urllib.request.urlretrieve(MODEL_URL, tmp)
        tmp.replace(MODEL_PATH)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise RuntimeError(
            "Não consegui baixar o yolov8n.onnx. Verifique a internet e "
            "tente de novo, ou desmarque 'Centralizar na pessoa (YOLO)'.")
    log(f"Modelo YOLO baixado: {MODEL_PATH.name}")
    return MODEL_PATH


def _detect_frame(sess, input_name, image, conf: float = CONF_DEFAULT) -> list[tuple[list[float], float]]:
    """Roda o YOLO num frame PIL e devolve [(caixa, confiança)] de 'person'.

    Caixa em coordenadas da imagem original do frame (x1, y1, x2, y2).
    """
    import numpy as np
    from PIL import Image

    W, H = image.size
    s = min(IMG / W, IMG / H)
    nw, nh = int(W * s), int(H * s)
    resized = image.resize((nw, nh))
    canvas = Image.new("RGB", (IMG, IMG), (114, 114, 114))
    dx, dy = (IMG - nw) // 2, (IMG - nh) // 2
    canvas.paste(resized, (dx, dy))
    x = np.asarray(canvas, dtype=np.float32).transpose(2, 0, 1)[None] / 255.0
    out = sess.run(None, {input_name: x})[0][0]  # 84 x 8400
    boxes, scores = [], []
    for i in range(out.shape[1]):
        cls = out[4:, i]
        c = int(np.argmax(cls))
        sc = float(cls[c])
        if c == 0 and sc >= conf:
            cx, cy, w, h = out[0, i], out[1, i], out[2, i], out[3, i]
            x1 = (cx - w / 2 - dx) / s
            y1 = (cy - h / 2 - dy) / s
            x2 = (cx + w / 2 - dx) / s
            y2 = (cy + h / 2 - dy) / s
            boxes.append([x1, y1, x2, y2])
            scores.append(sc)
    # NMS simples (IoU > 0,45 descarta a de menor confiança).
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    keep = []
    for i in order:
        ok = True
        for j in keep:
            a, b = boxes[i], boxes[j]
            ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
            ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
            inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
            union = ((a[2] - a[0]) * (a[3] - a[1])
                     + (b[2] - b[0]) * (b[3] - b[1]) - inter)
            if inter / max(union, 1e-6) > 0.45:
                ok = False
                break
        if ok:
            keep.append(i)
    return [(boxes[i], scores[i]) for i in keep]


def detect_person_centers(video_path: str | Path, fps: float = FPS_DEFAULT,
                          conf: float = CONF_DEFAULT,
                          on_log=None) -> list[tuple[float, float | None]]:
    """Amostra o vídeo e devolve [(tempo, fração_do_corte_ou_None)].

    fração: 0 = corte à esquerda, 0,5 = centrado, 1 = à direita.
    None = nenhuma pessoa detectada nesse segundo (o render mantém
    o último valor). Sem onnxruntime/modelo, devolve tudo None.
    """
    from PIL import Image

    import onnxruntime as ort

    log = on_log or (lambda m: None)
    video_path = Path(video_path)
    size = probe_size(video_path)
    duration = probe_duration(video_path) or 0.0
    if not size or duration <= 0:
        return []
    W, H = size
    crop_w = H * 9 / 16  # largura do recorte 9:16, em px do vídeo original
    if crop_w >= W:
        return [(round(t, 3), 0.5) for t in _sample_times(duration, fps)]
    try:
        model = get_model_path(on_log=log)
    except Exception as e:
        log(f"YOLO indisponível ({e}) — corte centralizado.")
        return [(round(t, 3), None) for t in _sample_times(duration, fps)]
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        return [(round(t, 3), None) for t in _sample_times(duration, fps)]

    frames_dir = TEMP_DIR / "yolo-frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("f*.jpg"):
        old.unlink(missing_ok=True)
    times = _sample_times(duration, fps)
    # Extrai os quadros já em 640 px de largura (o YOLO usa 640 mesmo).
    cmd = [ffmpeg, "-y", "-v", "error", "-i", str(video_path),
           "-vf", f"fps={fps},scale=640:-2", "-q:v", "4",
           str(frames_dir / "f%04d.jpg")]
    subprocess.run(cmd, check=False)
    frames = sorted(frames_dir.glob("f*.jpg"))
    if not frames:
        return [(round(t, 3), None) for t in times]

    sess = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    input_name = sess.get_inputs()[0].name
    # A detecção roda no quadro de 640 px; a fração é invariante à escala.
    w_small = 640
    h_small = int(H * 640 / W)
    crop_w_small = h_small * 9 / 16

    raw: list[tuple[float, float | None]] = []
    for i, frame_path in enumerate(frames):
        t = times[min(i, len(times) - 1)]
        try:
            persons = _detect_frame(sess, input_name,
                                    Image.open(frame_path).convert("RGB"),
                                    conf=conf)
        except Exception:
            persons = []
        if not persons:
            raw.append((round(t, 3), None))
            continue
        # Ganha a maior caixa (a pessoa principal, não um fundo).
        (x1, _y1, x2, _y2), _sc = max(
            persons, key=lambda p: (p[0][2] - p[0][0]) * (p[0][3] - p[0][1]))
        cx = (x1 + x2) / 2
        frac = (cx - crop_w_small / 2) / max(1.0, w_small - crop_w_small)
        raw.append((round(t, 3), min(1.0, max(0.0, frac))))
    for old in frames:
        old.unlink(missing_ok=True)
    # Conta a detecção BRUTA (antes da suavização): depois de suavizar,
    # os segundos sem detecção passam a valer o último corte — contar
    # neles inflaria o número.
    n_raw = sum(1 for _t, v in raw if v is not None)
    log(f"YOLO: pessoa detectada em {n_raw}/{len(raw)} segundos "
        "(o resto mantém o último corte).")
    return _smooth(raw)


def _sample_times(duration: float, fps: float) -> list[float]:
    n = max(1, int(duration * fps))
    return [i / fps for i in range(n)]


def _smooth(raw: list[tuple[float, float | None]],
            window: int = 5, ema_alpha: float = 0.4) -> list[tuple[float, float | None]]:
    """Mediana móvel + EMA sobre as frações detectadas.

    None não entra na mediana nem zera o EMA — o valor anterior é
    mantido (o corte fica parado onde a pessoa estava).
    """
    # Preenche os None com o último valor válido (p/ a mediana/EMA).
    filled: list[float | None] = []
    last: float | None = None
    for _t, v in raw:
        if v is not None:
            last = v
        filled.append(last)
    out: list[tuple[float, float | None]] = []
    ema: float | None = None
    for i, (t, v) in enumerate(raw):
        if v is None and ema is None:
            out.append((t, None))
            continue
        window_vals = [x for x in filled[max(0, i - window + 1):i + 1]
                       if x is not None]
        med = statistics.median(window_vals) if window_vals else ema
        if med is None:
            out.append((t, None))
            continue
        ema = med if ema is None else ema_alpha * med + (1 - ema_alpha) * ema
        out.append((t, round(min(1.0, max(0.0, ema)), 4)))
    return out


def crop_frac_at(t: float, centers: list[tuple[float, float | None]],
                 default: float = 0.5) -> float:
    """Fração do corte no instante `t`: última amostra <= t, ou o padrão."""
    frac = default
    for sample_t, v in centers:
        if sample_t > t:
            break
        if v is not None:
            frac = v
    return min(1.0, max(0.0, frac))
