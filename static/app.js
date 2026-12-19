// Lyric Video Maker — frontend (sem framework, só fetch).
const $ = (id) => document.getElementById(id);
let subs = [];
let statusTimer = null;
let previewLine = 0;      // linha de legenda mostrada no preview
let beatsData = [];       // beats da última análise (canvas do dock)
let applyingPreset = false;
let currentPreset = "";
let lastPlan = null;
let planTimer = null;

// Abas (também abre direto por #audio, #media, #subs, #render)
// Animação Apple: thumb do segmented escorrega e o conteúdo entra
// deslizando na direção da aba (direita = avançando no fluxo).
const TAB_ORDER = ["audio", "media", "subs", "render"];
let currentTab = "audio";
function moveThumb() {
  // Só transform (compositor): largura é fixa no CSS e o deslocamento
  // é múltiplo dela — nada de medir offsetWidth (layout) a cada troca.
  const i = Math.max(0, TAB_ORDER.indexOf(currentTab));
  const thumb = document.querySelector(".tabs .thumb");
  if (thumb) thumb.style.transform = `translateX(calc(${i * 100}% + ${i * 2}px))`;
}
function showTab(name) {
  const fromLeft = TAB_ORDER.indexOf(name) < TAB_ORDER.indexOf(currentTab);
  currentTab = name;
  document.querySelectorAll(".tabs button").forEach((x) =>
    x.classList.toggle("active", x.dataset.tab === name));
  document.querySelectorAll("section.tab").forEach((x) => {
    const on = x.id === "tab-" + name;
    x.classList.toggle("active", on);
    x.classList.toggle("from-left", on && fromLeft);
  });
  moveThumb();
  try { layoutPreview(); updatePreviewCaption(); } catch (e) { /* preview ainda carregando */ }
  if (name === "render") schedulePlan();
}
requestAnimationFrame(moveThumb);

// Seções expansíveis: abertura com fade+subida (transform/opacity,
// compositor) em vez de animar height, que relayouta a página inteira
// a cada frame e é o que fazia a interface parecer lerda no celular.
document.querySelectorAll("details.group").forEach((d) => {
  const summary = d.querySelector("summary");
  if (!summary) return;
  summary.addEventListener("click", (e) => {
    if (d.open || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    e.preventDefault();
    d.open = true;
    [...d.children].forEach((el, i) => {
      if (el === summary) return;
      el.animate(
        [{ opacity: 0, transform: "translateY(10px)" }, { opacity: 1, transform: "none" }],
        { duration: 320, delay: Math.min(i, 4) * 35, easing: "cubic-bezier(.22,1,.36,1)", fill: "backwards" });
    });
  });
});

// Header grande compacta ao rolar, igual título grande do iOS.
let scrollQueued = false, wasScrolled = false;
addEventListener("scroll", () => {
  if (scrollQueued) return;
  scrollQueued = true;
  requestAnimationFrame(() => {
    scrollQueued = false;
    const on = scrollY > 90;
    if (on !== wasScrolled) { wasScrolled = on; document.body.classList.toggle("scrolled", on); }
  });
}, { passive: true });
document.querySelectorAll(".tabs button").forEach((b) => {
  b.addEventListener("click", () => { showTab(b.dataset.tab); history.replaceState(null, "", "#" + b.dataset.tab); });
});
if (["audio", "media", "subs", "render"].includes(location.hash.slice(1))) {
  // #media casa com o input de mídia: sem tirar o hash antes, o navegador
  // pula a página até ele. replaceState não dispara esse pulo.
  const tab = location.hash.slice(1);
  history.replaceState(null, "", location.pathname + location.search);
  showTab(tab);
  history.replaceState(null, "", "#" + tab);
  scrollTo(0, 0);
}

async function refreshTools() {
  const r = await fetch("/api/status").then((x) => x.json());
  const t = r;
  $("tools").textContent =
    `ffmpeg: ${t.ffmpeg ? "ok" : "FALTANDO — instale o ffmpeg"} · ` +
    `Whisper: ${t.whisper || "não instalado"} · Batida: ${t.beat_engine} · ` +
    `YouTube: ${t.youtube ? "ok" : "yt-dlp faltando"}`;
  if (!t.ffmpeg_ok) $("tools").style.color = "#ff6b6b";
}
refreshTools();

async function upload(kind, file) {
  const fd = new FormData();
  fd.append("kind", kind);
  fd.append("file", file);
  const r = await fetch("/api/upload", { method: "POST", body: fd }).then((x) => x.json());
  return r;
}
$("mix").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  if (f) { const a = $("previewAudio"); a.src = URL.createObjectURL(f); a.hidden = false; }
  await upload("mix", f); refreshTools(); schedulePlan();
});
$("vocal").addEventListener("change", async (e) => { await upload("vocal", e.target.files[0]); });
$("overlay").addEventListener("change", async (e) => {
  overlayFile = e.target.files[0] || null;
  if (overlayFile) {
    const ov = $("previewOverlay");
    ov.onload = layoutPreview;
    ov.src = URL.createObjectURL(overlayFile);
    $("showOverlayPreview").checked = true;
  }
  layoutPreview();
  await upload("overlay", e.target.files[0]);
});
$("fontUpload").addEventListener("change", async (e) => { await upload("font", e.target.files[0]); loadSubs(); });
$("mediaFiles").addEventListener("change", async (e) => {
  previewFiles = [...e.target.files];
  const sel = $("previewMediaSel");
  sel.innerHTML = previewFiles.length ? "" : '<option value="">(nenhuma ainda)</option>';
  previewFiles.forEach((f, i) => {
    const o = document.createElement("option");
    o.value = i; o.textContent = f.name; sel.appendChild(o);
  });
  if (previewFiles.length) setPreviewMedia(0);
  for (const f of e.target.files) await upload("media", f);
  schedulePlan();
  $("mediaList").textContent = [...e.target.files].map((f) => "• " + f.name).join("\n");
});
// ===== Importar do YouTube por URL (áudio = mix, vídeo = fundo) =====
function rebuildPreviewSel(selected) {
  const sel = $("previewMediaSel");
  sel.innerHTML = previewFiles.length ? "" : '<option value="">(nenhuma ainda)</option>';
  previewFiles.forEach((f, i) => {
    const o = document.createElement("option");
    o.value = i; o.textContent = f.name; sel.appendChild(o);
  });
  if (previewFiles.length) sel.value = String(selected ?? previewFiles.length - 1);
  try { syncIosSelects(); } catch (e) { /* picker ainda não montado */ }
}
function renderMediaList(names) {
  $("mediaList").textContent = (names || []).map((n) => "• " + n).join("\n");
}
let ytPolling = false;
async function pollYoutube(kind) {
  const msg = $(kind === "audio" ? "ytAudioMsg" : "ytMediaMsg");
  for (let i = 0; i < 900; i++) {  // até ~15 min consultando o status
    const st = await fetch("/api/youtube/status").then((x) => x.json())
      .catch(() => null);
    if (!st) { msg.textContent = "Perdi contato com o app — confira se ele continua aberto."; return; }
    if (st.status === "downloading") {
      msg.textContent = "⬇ " + (st.message || "Baixando do YouTube…") +
        (st.progress != null ? ` ${st.progress}%` : "");
      await new Promise((r) => setTimeout(r, 1000));
      continue;
    }
    if (st.status === "error") {
      msg.textContent = "⚠ " + (st.error || "Não consegui importar esse link.");
      return;
    }
    if (st.status === "done") {
      if (kind === "audio") {
        const a = $("previewAudio");
        a.src = "/api/mix/file?t=" + Date.now(); a.hidden = false;
        beatsData = []; drawBeatCanvas();
        if (st.duration) setSnippetFields(0, st.duration, st.duration);
        msg.textContent = `✓ "${st.title || st.name}" virou o mix` +
          (st.duration ? ` (${st.duration.toFixed(1)}s)` : "") +
          ". Próximo passo: toque em Analisar batida + transcrever.";
      } else {
        if (st.name && !previewFiles.some((f) => f.name === st.name)) {
          previewFiles.push({ name: st.name, type: "video/mp4",
            url: "/api/media/file/" + encodeURIComponent(st.name) });
        }
        const idx = Math.max(0, previewFiles.findIndex((f) => f.name === st.name));
        rebuildPreviewSel(idx);
        if (previewFiles.length) setPreviewMedia(idx);
        renderMediaList(st.media);
        msg.textContent = `✓ "${st.title || st.name}" entrou nas mídias de fundo e já está no preview.`;
      }
      refreshTools(); schedulePlan();
      return;
    }
    return;  // idle: nada a fazer
  }
  msg.textContent = "O download está demorando muito — confira a internet e tente de novo.";
}
async function importYoutube(kind) {
  if (ytPolling) return;
  const input = $(kind === "audio" ? "ytAudioUrl" : "ytMediaUrl");
  const msg = $(kind === "audio" ? "ytAudioMsg" : "ytMediaMsg");
  const url = input.value.trim();
  if (!url) { msg.textContent = "Cole o link do YouTube primeiro."; input.focus(); return; }
  ytPolling = true;
  $("ytAudioBtn").disabled = true; $("ytMediaBtn").disabled = true;
  msg.textContent = "⬇ Baixando do YouTube…";
  try {
    const r = await fetch("/api/youtube/import", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind, url }) }).then((x) => x.json());
    if (!r.ok) { msg.textContent = "⚠ " + (r.error || "Não consegui importar esse link."); return; }
    await pollYoutube(kind);
  } catch (e) {
    msg.textContent = "⚠ Falha de conexão com o app. Tente de novo.";
  } finally {
    ytPolling = false;
    $("ytAudioBtn").disabled = false; $("ytMediaBtn").disabled = false;
  }
}
$("ytAudioBtn").addEventListener("click", () => importYoutube("audio"));
$("ytMediaBtn").addEventListener("click", () => importYoutube("media"));
$("ytAudioUrl").addEventListener("keydown", (e) => { if (e.key === "Enter") importYoutube("audio"); });
$("ytMediaUrl").addEventListener("keydown", (e) => { if (e.key === "Enter") importYoutube("media"); });
// Se a página recarregar no meio de um download, retoma o acompanhamento.
setTimeout(async () => {
  try {
    const st = await fetch("/api/youtube/status").then((x) => x.json());
    if (st.status === "downloading" && !ytPolling) {
      ytPolling = true;
      $("ytAudioBtn").disabled = true; $("ytMediaBtn").disabled = true;
      await pollYoutube(st.kind || "audio");
      ytPolling = false;
      $("ytAudioBtn").disabled = false; $("ytMediaBtn").disabled = false;
    }
  } catch (e) { /* app ainda subindo */ }
}, 0);
$("sensitivity").addEventListener("input", (e) => { $("sensVal").textContent = (+e.target.value).toFixed(2); });

let audioDuration = 0;
function updateSnippetSummary() {
  const s = +$("snippetStart").value || 0;
  const e = $("snippetEnd").value ? +$("snippetEnd").value : audioDuration;
  const el = $("snippetSummary");
  if (el) el.textContent = audioDuration
    ? `Trecho a renderizar: ${s.toFixed(1)}s – ${e.toFixed(1)}s (${Math.max(0, e - s).toFixed(1)}s de ${audioDuration.toFixed(1)}s)`
    : "Trecho a renderizar: música inteira (analise o áudio para recortar).";
}
function setSnippetFields(start, end, duration) {
  audioDuration = duration || audioDuration;
  $("snippetStart").value = start;
  $("snippetEnd").value = end;
  $("audioDuration").textContent = audioDuration
    ? `Duração do áudio: ${audioDuration.toFixed(1)}s — trecho atual: ${start.toFixed(1)}s – ${end.toFixed(1)}s`
    : "Analise o áudio primeiro para ver a duração.";
  updateSnippetSummary();
  try { drawBeatCanvas(); } catch (e) { /* canvas ainda não */ }
}

// Trecho: presets 15/30/60s a partir do início atual, ou música inteira.
document.querySelectorAll("[data-snippet]").forEach((b) => {
  b.addEventListener("click", async () => {
    if (!audioDuration) { $("snippetMsg").textContent = "Analise o áudio primeiro."; return; }
    const start = +$("snippetStart").value || 0;
    if (b.dataset.snippet === "full") {
      $("snippetStart").value = 0; $("snippetEnd").value = audioDuration;
    } else {
      const d = +b.dataset.snippet;
      const s = Math.min(start, Math.max(0, audioDuration - d));
      $("snippetStart").value = s; $("snippetEnd").value = Math.min(audioDuration, s + d);
    }
    await saveSnippet();
  });
});
async function saveSnippet() {
  const r = await fetch("/api/snippet", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ start: +$("snippetStart").value || 0,
      end: $("snippetEnd").value ? +$("snippetEnd").value : audioDuration }) }).then((x) => x.json());
  if (!r.ok) { $("snippetMsg").textContent = "Erro: " + (r.error || "falha"); return false; }
  setSnippetFields(r.snippet_start, r.snippet_end, audioDuration);
  $("snippetMsg").textContent =
    `Trecho salvo: ${r.snippet_start.toFixed(1)}s – ${r.snippet_end.toFixed(1)}s ` +
    `(${r.duration.toFixed(1)}s, ${r.beats_in_snippet} beats, ${r.subtitles_in_snippet} linhas de legenda)`;
  return true;
}
$("saveSnippet").addEventListener("click", saveSnippet);
$("snippetStart").addEventListener("change", updateSnippetSummary);
$("snippetEnd").addEventListener("change", updateSnippetSummary);

$("analyze").addEventListener("click", async () => {
  const fd = new FormData();
  fd.append("sensitivity", $("sensitivity").value);
  fd.append("model", $("model").value);
  fd.append("separate_vocal", $("separateVocal").checked ? "true" : "false");
  $("beatResult").textContent = "Analisando batida e transcrevendo… (pode demorar no 1º uso, o modelo baixa uma vez)";
  const r = await fetch("/api/analyze", { method: "POST", body: fd }).then((x) => x.json());
  if (!r.ok) { $("beatResult").textContent = "Erro: " + (r.error || "falha"); return; }
  subs = r.subtitles || [];
  beatsData = (r.beats && r.beats.beats) || [];
  drawBeatCanvas(); schedulePlan();
  $("beatResult").textContent =
    `BPM: ${r.beats.bpm} · beats: ${r.beats.beats.length} · motor: ${r.beats.engine}\n` +
    `Duração: ${(r.duration || 0).toFixed(1)}s · ` +
    `Transcrição: ${r.transcription_source === "vocal" ? "vocal isolado ✓" : r.transcription_source === "vocal-ia" ? "vocal isolado por IA ✓" : "mix (sem vocal)"} · ${subs.length} segmentos` +
    (r.warning ? "\n⚠ " + r.warning : "");
  if (r.duration) setSnippetFields(r.snippet_start || 0, r.snippet_end || r.duration, r.duration);
  renderSubsTable();
});

function renderSubsTable() {
  const tb = document.querySelector("#subsTable tbody");
  tb.innerHTML = "";
  subs.forEach((s, i) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td><input type="number" step="0.01" value="${s.start}"></td>
      <td><input type="number" step="0.01" value="${s.end}"></td>
      <td><input type="text" value="${s.text.replace(/"/g, "&quot;")}"></td>
      <td><button data-act="split">÷ Dividir</button><button data-act="merge">⤨ Mesclar</button><button data-act="del">✕</button></td>`;
    const [st, en, tx] = tr.querySelectorAll("input");
    st.oninput = () => { subs[i].start = +st.value; };
    en.oninput = () => { subs[i].end = +en.value; };
    // Texto muda na hora no preview — sem renderizar nada.
    tx.oninput = () => { subs[i].text = tx.value; previewLine = i; layoutPreview(); schedulePlan(); };
    tr.onclick = () => { previewLine = i; layoutPreview(); };
    tr.querySelector("[data-act=split]").onclick = async () => {
      const mid = (subs[i].start + subs[i].end) / 2;
      const fd = new FormData(); fd.append("index", i); fd.append("at", mid);
      subs = (await fetch("/api/subtitles/split", { method: "POST", body: fd }).then((x) => x.json())).subtitles;
      renderSubsTable();
    };
    tr.querySelector("[data-act=merge]").onclick = async () => {
      const fd = new FormData(); fd.append("index", i);
      const r = await fetch("/api/subtitles/merge", { method: "POST", body: fd }).then((x) => x.json());
      if (r.subtitles) { subs = r.subtitles; renderSubsTable(); }
    };
    tr.querySelector("[data-act=del]").onclick = async () => {
      const fd = new FormData(); fd.append("index", i);
      subs = (await fetch("/api/subtitles/remove", { method: "POST", body: fd }).then((x) => x.json())).subtitles;
      renderSubsTable();
    };
    tb.appendChild(tr);
  });
}

async function loadSubs() {
  const r = await fetch("/api/subtitles").then((x) => x.json());
  subs = r.subtitles || [];
  const sel = $("fontName");
  sel.innerHTML = "";
  (r.fonts || []).forEach((f) => { const o = document.createElement("option"); o.value = f.name; o.textContent = `${f.name} (${f.source})`; sel.appendChild(o); });
  if (r.style) {
    $("fontSize").value = r.style.font_size; $("fontColor").value = r.style.color;
    $("outline").value = r.style.outline; $("shadow").value = r.style.shadow;
    $("position").value = r.style.position; $("marginV").value = r.style.margin_v;
    $("scaleX").value = r.style.scale_x ?? 100; $("scaleY").value = r.style.scale_y ?? 100;
    if (r.style.font_name) sel.value = r.style.font_name;
  }
  renderSubsTable();
  loadFontForPreview($("fontName").value);
  layoutPreview(); updateCapabilities(); schedulePlan();
}
$("loadSubs").addEventListener("click", loadSubs);
$("addLine").addEventListener("click", async () => {
  const fd = new FormData(); fd.append("start", 0); fd.append("end", 2); fd.append("text", "Nova legenda");
  subs = (await fetch("/api/subtitles/add", { method: "POST", body: fd }).then((x) => x.json())).subtitles;
  renderSubsTable();
});
$("importSubs").addEventListener("change", async (e) => {
  const fd = new FormData(); fd.append("file", e.target.files[0]);
  const r = await fetch("/api/subtitles/import", { method: "POST", body: fd }).then((x) => x.json());
  subs = r.subtitles || []; renderSubsTable();
  $("subsMsg").textContent = `Importadas ${r.count} linhas.`;
});
// Letra pronta: cola a letra (ou arquivo .txt/.srt/.lrc) e o
// Whisper sincroniza os tempos — o texto é o do usuário.
$("lyricsFile").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  if (!f) return;
  $("lyricsText").value = await f.text();
  $("lyricsMsg").textContent = `Letra carregada de ${f.name} — agora sincronize.`;
});
$("syncLyrics").addEventListener("click", async () => {
  const lyrics = $("lyricsText").value.trim();
  if (!lyrics) { $("lyricsMsg").textContent = "Cole a letra primeiro (uma linha por verso)."; return; }
  $("syncLyrics").disabled = true;
  $("lyricsMsg").textContent = "Whisper ouvindo e sincronizando a letra… (pode demorar no 1º uso)";
  try {
    const r = await fetch("/api/lyrics/sync", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lyrics, model: $("model").value,
        language: $("lyricsLang").value }) }).then((x) => x.json());
    if (!r.ok) { $("lyricsMsg").textContent = "Erro: " + (r.error || "falha"); return; }
    subs = r.subtitles || [];
    renderSubsTable();
    $("lyricsMsg").textContent =
      `Sincronizado: ${r.count} linhas na tabela (${r.matched}/${r.total} palavras casadas, ${r.coverage}%). ` +
      "Confira os tempos, ajuste se precisar e exporte o .srt ou renderize direto.";
  } finally {
    $("syncLyrics").disabled = false;
  }
});
$("exportSrt").addEventListener("click", () => { window.open("/api/subtitles/export?fmt=srt"); });
$("exportJson").addEventListener("click", () => { window.open("/api/subtitles/export?fmt=json"); });
$("saveSubs").addEventListener("click", async () => {
  const style = { font_name: $("fontName").value, font_size: +$("fontSize").value,
    color: $("fontColor").value, outline: +$("outline").value, shadow: +$("shadow").value,
    position: $("position").value, margin_v: +$("marginV").value,
    scale_x: +$("scaleX").value || 100, scale_y: +$("scaleY").value || 100,
    kinetic: $("kineticLyric").checked,
    kinetic_colors: $("kineticColors").checked,
    kinetic_emoji: $("kineticEmoji").checked };
  await fetch("/api/subtitles", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ subtitles: subs, style }) });
  $("subsMsg").textContent = `Salvo: ${subs.length} linhas, fonte ${style.font_name}.`;
});

async function loadPreset(name) {
  applyingPreset = true;
  const p = await fetch(`/api/presets/${name}`).then((x) => x.json());
  if (p.resolution) $("resolution").value = p.resolution;
  if (p.cut_mode) $("cutMode").value = p.cut_mode;
  if (p.min_cut != null) $("minCut").value = p.min_cut;
  if (p.squash) $("squash").value = p.squash;
  if (p.squash_intensity != null) $("squashInt").value = p.squash_intensity;
  if (p.overlay) { $("ovTitle").value = p.overlay.title || ""; $("ovArtist").value = p.overlay.artist || ""; }
  await loadSubs();
  // Aplica o estilo de legenda DEPOIS do loadSubs, senão o estilo
  // salvo no servidor sobrescreve os campos do preset.
  const s = p.subtitle_style || {};
  if (s.font_name) $("fontName").value = s.font_name;
  if (s.font_size != null) $("fontSize").value = s.font_size;
  if (s.color) $("fontColor").value = s.color;
  if (s.outline != null) $("outline").value = s.outline;
  if (s.shadow != null) $("shadow").value = s.shadow;
  if (s.position) $("position").value = s.position;
  if (s.margin_v != null) $("marginV").value = s.margin_v;
  if (s.scale_x != null) $("scaleX").value = s.scale_x;
  if (s.scale_y != null) $("scaleY").value = s.scale_y;
  const fx = p.effects || {};
  $("kineticLyric").checked = !!(fx.kinetic_lyric ?? s.kinetic);
  $("kineticColors").checked = !!(fx.kinetic_colors ?? s.kinetic_colors);
  $("kineticEmoji").checked = (fx.kinetic_emoji ?? s.kinetic_emoji) !== false;
  $("beatBoom").checked = !!fx.beat_boom;
  if (fx.boom_intensity != null) $("boomInt").value = fx.boom_intensity;
  if (fx.pixelate != null) $("pixelate").value = fx.pixelate;
  if (fx.fps != null) $("fps").value = String(fx.fps);
  if (fx.flash_beat != null) $("flashBeat").checked = !!fx.flash_beat;
  if (fx.flash_intensity != null) $("flashInt").value = fx.flash_intensity;
  if (fx.jump_cut != null) $("jumpCut").checked = !!fx.jump_cut;
  if (fx.jump_factor != null) $("jumpFactor").value = fx.jump_factor;
  if (fx.sharpness != null) $("sharpness").value = fx.sharpness;
  if (fx.noise != null) $("noise").value = fx.noise;
  if (p.shake != null) $("shake").checked = !!p.shake;
  if (p.zoom != null) $("zoom").checked = !!p.zoom;
  currentPreset = name;
  $("presetSel").value = name;
  const opt = $("presetSel").selectedOptions[0];
  $("presetDesc").textContent = (opt && opt.dataset.desc) || p.description || "";
  applyingPreset = false;
  loadFontForPreview($("fontName").value);
  layoutPreview(); updateCapabilities(); schedulePlan();
}
$("loadRosario").addEventListener("click", () => loadPreset("rosario"));
$("loadDefault").addEventListener("click", () => loadPreset("default"));
$("loadAcoguibo").addEventListener("click", () => loadPreset("acoguibo"));
$("loadIWont").addEventListener("click", () => loadPreset("i-wont"));

// ===== Preview: automático × manual, item por item =====
// frame guarda o enquadramento manual do preview. A conta é a MESMA
// do render.py: escala p/ cobrir × zoom, estica vertical, e a
// posição é fração fx/fy do que sobra/falta (0=esquerda/topo,
// 0,5=meio, 1=direita/embaixo). Legenda e imagem acompanham.
const frame = { fx: 0.5, fy: 0.5, zoom: 1, stretchY: 1, subY: 0.5, ovX: 0.5, ovY: 0.5 };
let previewFiles = [];
let overlayFile = null;
let previewEl = null;
let previewNat = { w: 0, h: 0 };
const clamp01 = (v) => Math.min(1, Math.max(0, v));

function setPreviewMedia(i) {
  const f = previewFiles[i];
  const box = $("previewMedia");
  box.innerHTML = ""; previewEl = null; previewNat = { w: 0, h: 0 };
  if (!f) { layoutPreview(); return; }
  const url = f.url || URL.createObjectURL(f);
  if ((f.type || "").startsWith("image/")) {
    previewEl = document.createElement("img");
    previewEl.onload = () => { previewNat = { w: previewEl.naturalWidth, h: previewEl.naturalHeight }; layoutPreview(); };
  } else {
    previewEl = document.createElement("video");
    previewEl.muted = true; previewEl.loop = true; previewEl.autoplay = true; previewEl.playsInline = true;
    previewEl.onloadedmetadata = () => { previewNat = { w: previewEl.videoWidth, h: previewEl.videoHeight }; layoutPreview(); };
  }
  previewEl.src = url;
  box.appendChild(previewEl);
  layoutPreview();
}
$("previewMediaSel").addEventListener("change", (e) => setPreviewMedia(+e.target.value || 0));

// layoutPreview é chamado em rajada (slider, arrastar, digitar):
// coalesce tudo num frame só — 1 layout por vsync, não 1 por evento.
let layoutQueued = false;
function layoutPreview() {
  if (layoutQueued) return;
  layoutQueued = true;
  requestAnimationFrame(() => {
    layoutQueued = false;
    layoutPreviewNow();
    try { syncIosSelects(); } catch (e) { /* picker ainda não montado */ }
  });
}

function coverBox(natW, natH, W, H, zoom, stretchY, fx, fy) {
  const s = Math.max(W / natW, H / natH) * zoom;
  const dw = natW * s, dh = natH * s * stretchY;
  return { dw, dh, left: (W - dw) * fx, top: (H - dh) * fy };
}

function layoutPreviewNow() {
  const pv = $("preview");
  if (!pv) return;
  const res = $("resolution").value;
  pv.className = "preview" + (res === "16:9" ? " wide" : res === "1:1" ? " square" : res === "4:5" ? " portrait45" : "");
  pv.dataset.frameManual = $("frameMode").value === "manual" ? "1" : "0";
  pv.dataset.stretchManual = $("stretchMode").value === "manual" ? "1" : "0";
  pv.dataset.subManual = $("subMode").value === "manual" ? "1" : "0";
  pv.dataset.overlayManual = $("overlayMode").value === "manual" ? "1" : "0";
  const W = pv.clientWidth, H = pv.clientHeight;
  if (!W || !H) return;
  const frameManual = pv.dataset.frameManual === "1";
  const stretchManual = pv.dataset.stretchManual === "1";
  // Automático: centro (YOLO decide no render) e squash do select.
  const fx = frameManual ? frame.fx : 0.5;
  const fy = frameManual ? frame.fy : 0.5;
  const zoom = frameManual ? frame.zoom : 1;
  let stretchY = 1;
  if (stretchManual) stretchY = frame.stretchY;
  else if ($("squash").value === "compress_h") stretchY = 1 + (+$("squashInt").value || 0);
  else if ($("squash").value === "stretch_h") stretchY = 1 - (+$("squashInt").value || 0);
  if (previewEl && previewNat.w) {
    const b = coverBox(previewNat.w, previewNat.h, W, H, zoom, stretchY, fx, fy);
    Object.assign(previewEl.style, { width: b.dw + "px", height: b.dh + "px", left: b.left + "px", top: b.top + "px" });
    $("previewEmpty").style.display = "none";
  } else {
    $("previewEmpty").style.display = "flex";
  }
  // Imagem/card acompanhando: tela cheia, posição manual ou centro.
  const ov = $("previewOverlay");
  const showOv = overlayFile && ($("showOverlayPreview").checked || pv.dataset.overlayManual === "1");
  ov.hidden = !showOv;
  if (showOv && ov.naturalWidth) {
    const b = coverBox(ov.naturalWidth, ov.naturalHeight, W, H, 1, 1,
      pv.dataset.overlayManual === "1" ? frame.ovX : 0.5,
      pv.dataset.overlayManual === "1" ? frame.ovY : 0.5);
    Object.assign(ov.style, { width: b.dw + "px", height: b.dh + "px", left: b.left + "px", top: b.top + "px" });
  }
  // Legenda acompanhando: grande e centrada; manual = altura arrastada.
  const sub = $("previewSub");
  const autoY = { bottom: 0.88, middle: 0.5, top: 0.12 }[$("position").value] ?? 0.5;
  sub.style.top = ((pv.dataset.subManual === "1" ? frame.subY : autoY) * H) + "px";
  sub.style.fontSize = Math.max(12, (+$("fontSize").value || 64) / 1080 * W * ((+$("scaleY").value || 100) / 100)) + "px";
  const kinetic = $("kineticLyric").checked;
  sub.classList.toggle("kinetic", kinetic);
  sub.style.color = kinetic && $("kineticColors").checked ? "#ffd60a" : ($("fontColor").value || "#fff");
  sub.style.transform = `translate(-50%,-50%) scaleX(${ (+$("scaleX").value || 100) / 100 })`;
  const line = subs[Math.min(previewLine, Math.max(0, subs.length - 1))];
  if (line && line.text) {
    sub.textContent = line.text + (kinetic && $("kineticEmoji").checked ? emojiFor(line.text) : "");
  }
  if (previewEl) {
    const px = +$("pixelate").value || 1;
    previewEl.style.imageRendering = px > 1 ? "pixelated" : "";
    const sharp = +$("sharpness").value || 0;
    previewEl.style.filter = sharp > 0 ? `contrast(${1 + sharp * 0.18}) saturate(${1 + sharp * 0.1})` : "";
  }
  // Sincroniza sliders sem disparar loop.
  $("manualCrop").value = Math.round(frame.fx * 100);
  $("manualCropVal").textContent = `${Math.round(frame.fx * 100)}% (${frame.fx < 0.25 ? "esquerda" : frame.fx > 0.75 ? "direita" : "meio"})`;
  $("manualZoom").value = Math.round(frame.zoom * 100);
  $("manualZoomVal").textContent = frame.zoom.toFixed(2).replace(".", ",") + "×";
  $("manualStretchY").value = Math.round(frame.stretchY * 100);
  $("manualStretchYVal").textContent = frame.stretchY.toFixed(2).replace(".", ",") + "×";
  $("frameReadout").textContent =
    `Enquadramento ${frameManual ? `manual x ${Math.round(frame.fx * 100)}% · y ${Math.round(frame.fy * 100)}% · zoom ${frame.zoom.toFixed(2).replace(".", ",")}×` : "automático"} · ` +
    `esticar ${stretchManual ? "manual " + frame.stretchY.toFixed(2).replace(".", ",") + "×" : "automático"} · ` +
    `legenda ${pv.dataset.subManual === "1" ? "manual " + Math.round(frame.subY * 100) + "%" : "automática"} · ` +
    `imagem ${pv.dataset.overlayManual === "1" ? "manual" : "automática"}. ` +
    "Arraste o vídeo p/ enquadrar, as bordas roxas esticam, a legenda e a imagem arrastam quando em manual.";
}

// Arrastar no preview (mouse e toque, via pointer events).
(function () {
  const pv = $("preview");
  let drag = null;
  pv.addEventListener("pointerdown", (e) => {
    const W = pv.clientWidth, H = pv.clientHeight;
    let kind = null;
    if (e.target.classList.contains("stretchHandle") && $("stretchMode").value === "manual") kind = e.target.id === "stretchTop" ? "stretchTop" : "stretchBottom";
    else if (e.target.id === "previewSub" && $("subMode").value === "manual") kind = "sub";
    else if (e.target.id === "previewOverlay" && $("overlayMode").value === "manual") kind = "overlay";
    else if ($("frameMode").value === "manual" && previewNat.w) kind = "frame";
    if (!kind) return;
    drag = { kind, x: e.clientX, y: e.clientY, start: { ...frame }, W, H };
    pv.setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  pv.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (drag.kind === "frame") {
      const b = coverBox(previewNat.w, previewNat.h, drag.W, drag.H, frame.zoom,
        $("stretchMode").value === "manual" ? frame.stretchY : 1, drag.start.fx, drag.start.fy);
      if (Math.abs(drag.W - b.dw) > 1) frame.fx = clamp01(drag.start.fx + dx / (drag.W - b.dw));
      if (Math.abs(drag.H - b.dh) > 1) frame.fy = clamp01(drag.start.fy + dy / (drag.H - b.dh));
    } else if (drag.kind === "stretchBottom") {
      frame.stretchY = Math.min(2.5, Math.max(0.4, drag.start.stretchY + dy / (drag.H * 0.5)));
    } else if (drag.kind === "stretchTop") {
      frame.stretchY = Math.min(2.5, Math.max(0.4, drag.start.stretchY - dy / (drag.H * 0.5)));
    } else if (drag.kind === "sub") {
      frame.subY = clamp01(drag.start.subY + dy / drag.H);
    } else if (drag.kind === "overlay") {
      const ov = $("previewOverlay");
      if (ov.naturalWidth) {
        const b = coverBox(ov.naturalWidth, ov.naturalHeight, drag.W, drag.H, 1, 1, drag.start.ovX, drag.start.ovY);
        if (Math.abs(drag.W - b.dw) > 1) frame.ovX = clamp01(drag.start.ovX + dx / (drag.W - b.dw));
        if (Math.abs(drag.H - b.dh) > 1) frame.ovY = clamp01(drag.start.ovY + dy / (drag.H - b.dh));
      }
    }
    layoutPreview();
  });
  const end = () => { drag = null; };
  pv.addEventListener("pointerup", end);
  pv.addEventListener("pointercancel", end);
  pv.addEventListener("wheel", (e) => {
    if ($("frameMode").value !== "manual") return;
    e.preventDefault();
    frame.zoom = Math.min(3, Math.max(0.5, frame.zoom * (e.deltaY < 0 ? 1.05 : 0.95)));
    layoutPreview();
  }, { passive: false });
})();
["frameMode", "stretchMode", "subMode", "overlayMode", "showOverlayPreview",
 "resolution", "squash", "squashInt", "position", "fontSize", "fontColor", "scaleY",
].forEach((id) => $(id).addEventListener("input", layoutPreview));
$("manualZoom").addEventListener("input", (e) => { frame.zoom = (+e.target.value || 100) / 100; layoutPreview(); });
$("manualStretchY").addEventListener("input", (e) => { frame.stretchY = (+e.target.value || 100) / 100; layoutPreview(); });
$("frameReset").addEventListener("click", () => {
  Object.assign(frame, { fx: 0.5, fy: 0.5, zoom: 1, stretchY: 1, subY: 0.5, ovX: 0.5, ovY: 0.5 });
  layoutPreview();
});
window.addEventListener("resize", layoutPreview, { passive: true });

function buildPayload() {
  return {
    cut_mode: $("cutMode").value, min_cut: +$("minCut").value,
    squash: $("squash").value, squash_intensity: +$("squashInt").value,
    zoom: $("zoom").checked, shake: $("shake").checked,
    yolo_center: $("yoloCenter").checked,
    manual_crop: frame.fx,
    // Automático × manual por item (preview).
    frame_mode: $("frameMode").value, manual_crop_y: frame.fy, manual_zoom: frame.zoom,
    stretch_mode: $("stretchMode").value, manual_stretch_y: frame.stretchY,
    overlay_mode: $("overlayMode").value,
    manual_overlay_x: frame.ovX, manual_overlay_y: frame.ovY,
    subtitles: subs,
    force_render: $("forceRender").checked,
    style: { manual_sub_y: $("subMode").value === "manual" ? frame.subY : null,
             font_name: $("fontName").value, font_size: +$("fontSize").value,
             color: $("fontColor").value, outline: +$("outline").value,
             shadow: +$("shadow").value, position: $("position").value,
             margin_v: +$("marginV").value,
             scale_x: +$("scaleX").value || 100, scale_y: +$("scaleY").value || 100,
             kinetic: $("kineticLyric").checked,
             kinetic_colors: $("kineticColors").checked,
             kinetic_emoji: $("kineticEmoji").checked },
    sharpness: +$("sharpness").value || 0, noise: +$("noise").value || 0,
    flash_beat: $("flashBeat").checked, flash_intensity: +$("flashInt").value || 0.25,
    jump_cut: $("jumpCut").checked, jump_factor: +$("jumpFactor").value || 2,
    fps: +$("fps").value || 30, pixelate: +$("pixelate").value || 1,
    beat_boom: $("beatBoom").checked, boom_intensity: +$("boomInt").value || 0.06,
    resolution: $("resolution").value,
    custom_w: +$("customW").value || null, custom_h: +$("customH").value || null,
    overlay_title: $("ovTitle").value, overlay_artist: $("ovArtist").value,
    overlay_start: $("ovStart").value ? +$("ovStart").value : null,
    overlay_end: $("ovEnd").value ? +$("ovEnd").value : null,
    font_name: $("fontName").value,
    snippet_start: +$("snippetStart").value || 0,
    snippet_end: $("snippetEnd").value ? +$("snippetEnd").value : null,
  };
}

// Rótulos dos sliders de efeitos.
$("manualCrop").addEventListener("input", (e) => {
  frame.fx = (+e.target.value || 50) / 100;
  layoutPreview();
});
$("sharpness").addEventListener("input", (e) => {
  $("sharpVal").textContent = (+e.target.value) ? (+e.target.value).toFixed(1) : "0 (desligado)";
});
$("noise").addEventListener("input", (e) => {
  $("noiseVal").textContent = (+e.target.value) ? (+e.target.value) : "0 (desligado)";
});
$("flashInt").addEventListener("input", (e) => { $("flashVal").textContent = (+e.target.value).toFixed(2); });
$("boomInt").addEventListener("input", (e) => { $("boomVal").textContent = (+e.target.value).toFixed(2); });
$("pixelate").addEventListener("input", (e) => {
  const v = +e.target.value;
  $("pixelateVal").textContent = v > 1 ? `${v}× serrilhado` : "1× (desligado)";
});
$("jumpFactor").addEventListener("input", (e) => {
  const v = +e.target.value;
  $("jumpVal").textContent = `${v}× (mostra 1 trecho, pula ${v - 1})`;
});

$("renderBtn").addEventListener("click", async () => {
  // Salva legendas/estilo antes de renderizar.
  await $("saveSubs").click();
  if (!(await saveSnippet())) return;
  const payload = buildPayload();
  const r = await fetch("/api/render", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload) }).then((x) => x.json());
  if (!r.ok) { $("renderMsg").textContent = "Erro: " + (r.error || "falha"); return; }
  $("renderMsg").textContent = "Renderizando… acompanhe a barra e os logs.";
  $("download").classList.add("hidden");
  if (statusTimer) clearInterval(statusTimer);
  statusTimer = setInterval(async () => {
    const s = await fetch("/api/status").then((x) => x.json());
    const st = s.state;
    $("bar").style.transform = `scaleX(${Math.min(100, st.progress || 0) / 100})`;
    $("pct").textContent = st.progress + "% — " + st.status;
    const logTxt = (st.logs || []).join("\n");
    if ($("logs").textContent !== logTxt) $("logs").textContent = logTxt;
    if (st.status === "done") { clearInterval(statusTimer); $("download").classList.remove("hidden"); $("renderMsg").textContent = "Pronto! Baixe o vídeo abaixo."; $("previewFinal").hidden = false; schedulePlan(); }
    if (st.status === "error") { clearInterval(statusTimer); $("renderMsg").textContent = "Erro: " + (st.error || "verifique os logs"); }
  }, 2000);
});

let batchTimer = null;
function renderBatchList(batch) {
  const el = $("batchList");
  if (!batch || !batch.length) { el.innerHTML = ""; return; }
  el.innerHTML = batch.map((b) => {
    const dl = b.status === "done" && b.file
      ? ` <a href="/api/download/batch/${encodeURIComponent(b.file)}" download>⬇ Baixar</a>`
      : "";
    const err = b.status === "error" ? ` — erro: ${b.error || "verifique os logs"}` : "";
    const desc = b.label ? ` — ${b.label}` : "";
    return `<div>• <b>${b.name}</b> — ${b.status}${b.progress ? ` ${b.progress}%` : ""}${desc}${dl}${err}</div>`;
  }).join("");
}
async function startBatch() {
  await $("saveSubs").click();
  if (!(await saveSnippet())) return;
  const payload = buildPayload();
  payload.batch_count = +$("batchCount").value || 3;
  $("batchMsg").textContent = "Gerando lote… (um vídeo por vez, acompanhe abaixo)";
  const r = await fetch("/api/render/batch", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload) }).then((x) => x.json());
  if (!r.ok) { $("batchMsg").textContent = "Erro: " + (r.error || "falha"); return; }
  if (batchTimer) clearInterval(batchTimer);
  batchTimer = setInterval(async () => {
    const b = await fetch("/api/batch").then((x) => x.json());
    renderBatchList(b.batch);
    if (b.batch_status === "done") {
      clearInterval(batchTimer);
      const ok = b.batch.filter((x) => x.status === "done").length;
      $("batchMsg").textContent = `Lote pronto: ${ok}/${b.batch.length} variações. Baixe cada uma abaixo.`;
    }
    if (b.batch_status === "error") {
      clearInterval(batchTimer);
      $("batchMsg").textContent = "Erro no lote: " + (b.error || "verifique os logs");
    }
  }, 2000);
}
$("batchBtn").addEventListener("click", startBatch);
$("regenBtn").addEventListener("click", startBatch);
loadSubs().then(layoutPreview);
updateSnippetSummary();
layoutPreview();

// ===== Preview em todas as telas, preset e plano de cache =====
// Trocar fonte/texto/cor reflete na hora no dock — nada renderiza.
// O plano (backend) diz o que um render custaria AGORA: nada (cache
// total), só composição (legenda/card sobre fundo pronto) ou fundo
// novo. Assim o usuário decide antes de gastar recurso.
const EMOJI_MAP = { noite: " 🌙", lua: " 🌙", estrada: " 🛣️", rua: " 🛣️",
  coração: " ❤️", amor: " ❤️", fogo: " 🔥", correndo: " 🏃", chuva: " 🌧️",
  estrela: " ⭐", sonho: " 💭", você: " 💜" };
function emojiFor(text) {
  const w = text.toLowerCase().replace(/[^\p{L}\s]/gu, "").split(/\s+/);
  for (const t of w) if (EMOJI_MAP[t]) return EMOJI_MAP[t];
  return "";
}

const loadedPreviewFonts = new Set();
async function loadFontForPreview(name) {
  if (!name) return;
  const family = "Preview-" + name.replace(/[^\w-]/g, "_");
  $("previewSub").style.fontFamily = `"${family}", sans-serif`;
  if (loadedPreviewFonts.has(family)) return;
  loadedPreviewFonts.add(family);
  try {
    const face = new FontFace(family,
      `url(/api/fonts/${encodeURIComponent(name)}/file)`);
    await face.load();
    document.fonts.add(face);
    layoutPreview();
  } catch (e) { /* fonte do sistema: preview usa fallback */ }
}
$("fontName").addEventListener("change", (e) => {
  loadFontForPreview(e.target.value); layoutPreview(); schedulePlan();
});

function updatePreviewCaption() {
  const cap = $("previewCaption");
  if (!cap) return;
  const preset = currentPreset
    ? ($("presetSel").selectedOptions[0]?.textContent || currentPreset)
    : "Personalizado";
  const msgs = {
    audio: beatsData.length
      ? `${beatsData.length} beats detectados — a faixa azul é o trecho. O preview já mostra como fica.`
      : "Envie a mixagem e analise: beats e trecho aparecem aqui, com o preview do vídeo ao lado.",
    media: "Arraste no preview p/ enquadrar (modo manual). Efeitos de fundo aparecem aproximados; o render usa os valores exatos.",
    subs: "Clique numa linha da tabela ou edite o texto: a legenda muda aqui na hora, com a fonte de verdade. Sem renderizar.",
    render: lastPlan ? lastPlan.message : "Confira o plano de cache antes de renderizar.",
  };
  cap.textContent = `Preset: ${preset}. ` + (msgs[currentTab] || "");
}

function drawBeatCanvas() {
  const cv = $("beatCanvas");
  if (!cv || !beatsData.length || !audioDuration) { if (cv) cv.hidden = true; return; }
  cv.hidden = false;
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  ctx.clearRect(0, 0, W, H);
  const s = +$("snippetStart").value || 0;
  const e = $("snippetEnd").value ? +$("snippetEnd").value : audioDuration;
  ctx.fillStyle = "rgba(0,122,255,.25)";
  ctx.fillRect(W * s / audioDuration, 0, W * (e - s) / audioDuration, H);
  ctx.fillStyle = "#007aff";
  beatsData.forEach((b, i) => {
    const x = W * b / audioDuration;
    const h = i % 4 === 0 ? H * 0.9 : H * 0.5;
    ctx.fillRect(x, (H - h) / 2, 2, h);
  });
}

function updateCapabilitiesNow() {
  const el = $("capList");
  if (!el) return;
  const on = (id) => $(id).checked;
  const feats = [];
  feats.push(`${$("cutMode").selectedOptions[0]?.textContent || ""} · mín. ${$("minCut").value}s`);
  feats.push(`Saída ${$("resolution").value} · ${$("fps").value} fps`);
  if (on("kineticLyric")) feats.push(`Lyric kinetic palavra por palavra${on("kineticColors") ? " colorido" : " branco"}${on("kineticEmoji") ? " + emojis" : ""}`);
  if (on("beatBoom")) feats.push(`Boom no grave (${$("boomInt").value})`);
  if (on("flashBeat")) feats.push("Flash na batida");
  if (on("jumpCut")) feats.push(`Cortes de salto ${$("jumpFactor").value}×`);
  if ((+$("pixelate").value || 1) > 1) feats.push(`Fundo serrilhado ${$("pixelate").value}×`);
  if ((+$("sharpness").value || 0) > 0) feats.push(`Nitidez ${$("sharpness").value} antes do grão`);
  if ((+$("noise").value || 0) > 0) feats.push(`Grão/ruído ${$("noise").value}`);
  if ($("squash").value !== "none") feats.push("Squash & stretch");
  if (on("shake")) feats.push("Shake na batida");
  if (on("zoom")) feats.push("Zoom progressivo");
  if (on("yoloCenter")) feats.push("YOLO centralizando a pessoa");
  if ($("frameMode").value === "manual") feats.push("Enquadramento manual do preview");
  feats.push(`Legenda ${$("fontName").value || "fonte padrão"} ${$("fontSize").value}px · ${$("position").selectedOptions[0]?.textContent || ""}`);
  if ($("ovTitle").value) feats.push(`Card “${$("ovTitle").value}”`);
  const capHtml =
    feats.map((f) => `<li>${f}</li>`).join("") +
    `<li><span class="capFree">Sem renderizar:</span> fonte, texto, cor, posição da legenda (preview na hora)</li>` +
    `<li><span class="capCompose">Composição rápida:</span> legenda/card/áudio sobre o fundo em cache</li>` +
    `<li><span class="capFull">Fundo novo:</span> mídia, corte, efeito, resolução, trecho</li>`;
  if (el._capHtml !== capHtml) { el._capHtml = capHtml; el.innerHTML = capHtml; }
  updatePreviewCaption();
}

let capQueued = false;
function updateCapabilities() {
  if (capQueued) return;
  capQueued = true;
  requestAnimationFrame(() => { capQueued = false; updateCapabilitiesNow(); });
}
function schedulePlan() {
  clearTimeout(planTimer);
  planTimer = setTimeout(refreshPlan, 500);
}
async function refreshPlan() {
  try {
    const r = await fetch("/api/render/plan", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(buildPayload()) }).then((x) => x.json());
    lastPlan = r;
    const badge = $("planBadge");
    badge.className = "planBadge " + (r.plan === "cached" ? "cached"
      : r.plan === "compose" ? "compose" : r.plan === "full" ? "full" : "");
    badge.textContent = { cached: "pronto no cache", compose: "só legenda/card",
      full: "render completo", unavailable: "sem renderizar" }[r.plan] || "preview";
    $("planMsg").textContent = r.message || "";
    $("renderBtn").textContent = r.plan === "cached"
      ? "⬇ Baixar do cache (sem renderizar)"
      : r.plan === "compose" ? "▶ Renderizar só legenda/card (fundo em cache)"
      : "▶ Renderizar vídeo (.mp4)";
    if (r.cache) {
      const mb = (r.cache.bytes / 1048576).toFixed(0);
      $("cacheInfo").textContent =
        `Cache: ${r.cache.backgrounds} fundo(s) + ${r.cache.finals} final(is) · ${mb} MB`;
    }
    updatePreviewCaption();
  } catch (e) { /* backend fora: preview continua */ }
}
$("forceRender").addEventListener("change", schedulePlan);
$("clearCache").addEventListener("click", async () => {
  const r = await fetch("/api/cache/clear", { method: "POST" }).then((x) => x.json());
  $("planMsg").textContent = `Cache limpo: ${r.removed} arquivo(s). O próximo render é completo.`;
  schedulePlan();
});
$("previewFinal").addEventListener("click", () => {
  const box = $("previewMedia");
  box.innerHTML = "";
  const v = document.createElement("video");
  v.controls = true; v.playsInline = true;
  v.style.cssText = "position:absolute;inset:0;width:100%;height:100%;object-fit:cover";
  v.src = "/api/download?t=" + Date.now();
  box.appendChild(v);
  previewEl = null;
  $("previewEmpty").style.display = "none";
  v.play().catch(() => {});
});

// Seletor de preset: escolheu, a lista do que dá pra fazer atualiza.
// Mexeu em qualquer controle na mão, vira "Personalizado".
async function loadPresetList() {
  try {
    const r = await fetch("/api/presets").then((x) => x.json());
    const sel = $("presetSel");
    (r.presets || []).forEach((p) => {
      const o = document.createElement("option");
      o.value = p.id; o.textContent = p.name; o.dataset.desc = p.description || "";
      sel.appendChild(o);
    });
  } catch (e) { /* sem backend: seletor fica só com Personalizado */ }
}
$("presetSel").addEventListener("change", (e) => {
  const id = e.target.value;
  if (!id) {
    currentPreset = "";
    $("presetDesc").textContent = "Ajustes manuais — a lista abaixo mostra o que está ligado.";
    updateCapabilities(); schedulePlan();
    return;
  }
  loadPreset(id);
});
const PRESET_CONTROLS = ["resolution", "cutMode", "minCut", "squash", "squashInt",
  "zoom", "shake", "kineticLyric", "kineticColors", "kineticEmoji", "beatBoom",
  "boomInt", "pixelate", "fps", "flashBeat", "flashInt", "jumpCut", "jumpFactor",
  "sharpness", "noise", "fontName", "fontSize", "fontColor", "outline", "shadow",
  "position", "marginV", "scaleX", "scaleY", "ovTitle", "ovArtist", "yoloCenter",
  "frameMode", "stretchMode", "subMode", "overlayMode"];
PRESET_CONTROLS.forEach((id) => {
  const el = $(id);
  if (!el) return;
  el.addEventListener("input", () => {
    if (!applyingPreset && currentPreset) {
      const base = $("presetSel").selectedOptions[0]?.textContent || currentPreset;
      currentPreset = "";
      $("presetSel").value = "";
      $("presetDesc").textContent = `Personalizado (base: ${base}).`;
    }
    layoutPreview(); updateCapabilities(); schedulePlan();
  });
});
loadPresetList().then(() => { updateCapabilities(); schedulePlan(); });

// Configurações: tema/cor/movimento salvos neste aparelho.
const UI_KEY = "bebezao-ui";
function uiPrefs() { try { return JSON.parse(localStorage.getItem(UI_KEY) || "{}"); } catch (e) { return {}; } }
function saveUi(patch) {
  const next = { ...uiPrefs(), ...patch };
  localStorage.setItem(UI_KEY, JSON.stringify(next));
  applyUi(next);
}
function applyUi(p = uiPrefs()) {
  const q = new URLSearchParams(location.search);
  document.documentElement.dataset.theme = q.get("theme") || p.theme || "ios-modern";
  document.documentElement.dataset.anim = p.anim === false ? "off" : "on";
  document.documentElement.dataset.density = p.compact ? "compact" : "normal";
  if (p.accent) document.documentElement.style.setProperty("--user-accent", p.accent);
  else document.documentElement.style.removeProperty("--user-accent");
  document.querySelectorAll("[data-theme-choice]").forEach((b) =>
    b.classList.toggle("selected", b.dataset.themeChoice === document.documentElement.dataset.theme));
  document.querySelectorAll("[data-accent]").forEach((b) =>
    b.classList.toggle("selected", (b.dataset.accent || "") === (p.accent || "")));
  $("cfgAnim").checked = p.anim !== false;
  $("cfgCompact").checked = !!p.compact;
  if (p.accent) $("accentCustom").value = p.accent;
}
$("configBtn").addEventListener("click", () => { applyUi(); $("configDialog").showModal(); });
document.querySelectorAll("[data-theme-choice]").forEach((b) =>
  b.addEventListener("click", () => saveUi({ theme: b.dataset.themeChoice })));
document.querySelectorAll("[data-accent]").forEach((b) =>
  b.addEventListener("click", () => saveUi({ accent: b.dataset.accent || "" })));
$("accentCustom").addEventListener("input", (e) => saveUi({ accent: e.target.value }));
$("cfgAnim").addEventListener("change", (e) => saveUi({ anim: e.target.checked }));
$("cfgCompact").addEventListener("change", (e) => saveUi({ compact: e.target.checked }));
$("cfgReset").addEventListener("click", () => { localStorage.removeItem(UI_KEY); applyUi({}); });
applyUi();
if (new URLSearchParams(location.search).get("config") === "1") $("configDialog").showModal();

// Celular: "O que dá pra fazer" nasce fechado — o preview fica compacto
// e rola junto com a página em vez de ficar na frente do conteúdo.
if (matchMedia("(max-width: 900px)").matches)
  document.querySelector(".capGroup")?.removeAttribute("open");


// ===== Select estilo iOS: botão pull-down + sheet de baixo =====
// Substitui o diálogo nativo do Android (aquele rosa) em TODOS os
// selects. O <select> continua no DOM escondido: valor, eventos e
// payload não mudam. Sheet com grabber (arrasta p/ fechar), checkmark
// na opção atual, Cancelar separado e alvos >=54px — padrão iOS.
const iosSelectBtns = new Map();
let iosSheetSel = null;
function iosSelectTitle(sel) {
  const label = sel.closest("label");
  if (label) {
    const clone = label.cloneNode(true);
    clone.querySelectorAll("select,button,input,span").forEach((n) => n.remove());
    const t = clone.textContent.trim().replace(/\s+/g, " ");
    if (t) return t;
  }
  return sel.getAttribute("aria-label") || "Escolher";
}
function syncIosSelects() {
  iosSelectBtns.forEach((btn, sel) => {
    const opt = sel.selectedOptions[0];
    const txt = opt ? opt.textContent.trim() : "—";
    const val = btn.querySelector(".iosSelectVal");
    if (val.textContent !== txt) val.textContent = txt;
    btn.setAttribute("aria-label", `${iosSelectTitle(sel)}: ${txt}`);
  });
}
function closeIosSheet() {
  const sheet = $("iosSheet"), back = $("iosSheetBackdrop");
  if (sheet.hidden) return;
  sheet.classList.remove("show");
  back.classList.remove("show");
  sheet.style.transform = "";
  setTimeout(() => { sheet.hidden = true; back.hidden = true; }, 340);
  iosSheetSel = null;
}
function openIosSheet(sel) {
  iosSheetSel = sel;
  const sheet = $("iosSheet"), back = $("iosSheetBackdrop"), list = $("iosSheetList");
  $("iosSheetTitle").textContent = iosSelectTitle(sel);
  list.innerHTML = "";
  [...sel.options].forEach((opt) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "iosSheetOpt" + (opt.selected ? " selected" : "");
    b.setAttribute("role", "option");
    b.setAttribute("aria-selected", opt.selected ? "true" : "false");
    const span = document.createElement("span");
    span.textContent = opt.textContent.trim();
    const check = document.createElement("span");
    check.className = "check"; check.textContent = "✓";
    b.append(span, check);
    b.addEventListener("click", () => {
      if (sel.value !== opt.value) {
        sel.value = opt.value;
        sel.dispatchEvent(new Event("input", { bubbles: true }));
        sel.dispatchEvent(new Event("change", { bubbles: true }));
      }
      syncIosSelects();
      closeIosSheet();
    });
    list.appendChild(b);
  });
  sheet.hidden = false; back.hidden = false;
  sheet.style.transform = "";
  requestAnimationFrame(() => requestAnimationFrame(() => {
    sheet.classList.add("show"); back.classList.add("show");
    list.querySelector(".iosSheetOpt.selected")?.scrollIntoView({ block: "center" });
  }));
}
function initIosSelects() {
  document.querySelectorAll("select").forEach((sel) => {
    if (iosSelectBtns.has(sel)) return;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "iosSelectBtn";
    btn.setAttribute("aria-haspopup", "listbox");
    btn.innerHTML = '<span class="iosSelectVal"></span>' +
      '<svg width="11" height="16" viewBox="0 0 11 16" fill="none" aria-hidden="true">' +
      '<path d="M2 5.5 5.5 2 9 5.5M2 10.5 5.5 14 9 10.5" stroke="currentColor" ' +
      'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    sel.classList.add("nativeHidden");
    sel.setAttribute("aria-hidden", "true");
    sel.tabIndex = -1;
    sel.after(btn);
    iosSelectBtns.set(sel, btn);
    btn.addEventListener("click", (e) => { e.preventDefault(); openIosSheet(sel); });
    // Opções chegam async (presets, fontes, mídias): ressincroniza.
    new MutationObserver(syncIosSelects).observe(sel, { childList: true });
  });
  syncIosSelects();
}
initIosSelects();
$("iosSheetBackdrop").addEventListener("click", closeIosSheet);
$("iosSheetCancel").addEventListener("click", closeIosSheet);
addEventListener("keydown", (e) => { if (e.key === "Escape") closeIosSheet(); });
// Arrastar o grabber p/ baixo fecha a sheet (gesto iOS), só transform.
(function () {
  const sheet = $("iosSheet"), grab = $("iosSheetGrab");
  let startY = null, dy = 0;
  grab.addEventListener("pointerdown", (e) => {
    startY = e.clientY; dy = 0;
    sheet.style.transition = "none";
    grab.setPointerCapture(e.pointerId);
  });
  grab.addEventListener("pointermove", (e) => {
    if (startY == null) return;
    dy = Math.max(0, e.clientY - startY);
    sheet.style.transform = `translateY(${dy}px)`;
  });
  const end = () => {
    if (startY == null) return;
    sheet.style.transition = "";
    sheet.style.transform = "";
    if (dy > 70) closeIosSheet();
    startY = null; dy = 0;
  };
  grab.addEventListener("pointerup", end);
  grab.addEventListener("pointercancel", end);
})();
