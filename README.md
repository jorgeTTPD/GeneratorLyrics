# GeneratorLyrics

Generador de lyric videos (letras sincronizadas) con un enfoque de **datos / presentación / motor** y un flujo **local draft → CI high quality**.

## Idea clave

- **Local (borrador / iteración rápida):** alinear y previsualizar en baja calidad para ajustar timing y estilo.
- **CI (calidad final):** el render en alta calidad se ejecuta en **GitHub Actions** (runner limpio, reproducible), y el MP4 se publica como artifact.

La letra se renderiza como **elemento visual de la composición** (widgets), no como subtítulo blando superpuesto. El timing se conserva como dato reusable (`timing.json`) para poder cambiar el tema sin re-alinear.

## Estructura

```text
.
├── .github/workflows/
│   └── render-high-quality.yml   # Render HQ en GitHub Actions (workflow_dispatch)
├── schemas/
│   ├── timing.schema.json        # Contrato: letra + timestamps (palabra/línea)
│   └── theme.schema.json         # Contrato: tema + widgets
├── themes/
│   └── minimal-karaoke.json      # Plantilla de ejemplo (4 widgets)
├── presets/
│   └── render-presets.json       # Presets draft (local) / high / master (CI)
├── projects/
│   └── demo/
│       ├── lyrics.txt            # Letra oficial (entrada)
│       ├── timing.json           # Timing alineado (generado/revisado)
│       └── out/                  # Salidas
└── README.md
```

## Flujo (local → CI)

### 1) Local: alinear y revisar en baja calidad

```bash
# Alinear letra provista contra el audio (alineación forzada: WhisperX/stable-ts)
lyric-mv align \
  --audio projects/demo/audio.mp3 \
  --lyrics projects/demo/lyrics.txt \
  --lang es \
  --out projects/demo/timing.json

# Audition / preview rápido (baja calidad)
lyric-mv render \
  --timing projects/demo/timing.json \
  --audio projects/demo/audio.mp3 \
  --theme themes/minimal-karaoke.json \
  --preset draft \
  --out projects/demo/out/demo-draft.mp4
```

Preset `draft` (local): resolución baja (ej. 960x540 / 540x960), `crf 28`, `preset veryfast`, fps 30. Objetivo: iterar timing/estilo en segundos.

### 2) CI: render final en alta calidad (GitHub Actions)

1. Sube el proyecto (lyrics + timing.json; el audio según convenga: LFS o artefacto externo).
2. Ejecuta el workflow **Render Lyric Video (High Quality)** desde la pestaña *Actions* (`workflow_dispatch`).
3. Descarga el MP4 (y sidecars) desde los artifacts del run.

Preset `high/master` (CI): 1080p/4k, `crf 18`, `preset slow`, fps 30/60. Reproducible.

## Contrato de datos

- `timing.json` es la **fuente de verdad** (palabras/líneas/secciones con `start/end/confidence`).
- El mismo `timing.json` se reutiliza con cualquier tema sin re-alinear.
- Exports derivados: `LRC`, `SRT/VTT`, `ASS` (opcional).

## Widgets (MVP)

Primitivas iniciales (componibles): `background`, `lyric-active` (fade/slide/karaoke-fill/typewriter), `lyric-context` (línea anterior/siguiente), `progress-bar`.

## Estado

Scaffold inicial: contratos (schemas/ejemplos) + workflow de render HQ. El CLI (`lyric-mv`) es el siguiente paso de implementación.
