# Shader Lab — banco di prova shader GLSL ES 1.00 (Mali-400 / lima)

Anteprima effetti shader in tempo reale su sorgenti di prova (video test,
immagine o file video), con interfaccia web controllabile da qualsiasi browser
della rete.

## Architettura

Pipeline GStreamer single-pass (nessun `glvideomixer`, nessun feedback):

```
sorgente → glupload → glcolorconvert → glshader → glimagesink
```

- `glshader` compila un frammento GLSL ES 1.00 (`#version 100`, `mediump`).
- `glimagesink` apre una finestra X11 su `:0` (Mali-400 via lima/EGL/GLES2).
- `ui.html` parla all'app tramite HTTP (`/api/cmd`, `/api/state`) sulla porta
  `8090` (bind `0.0.0.0`); i thread HTTP accodano comandi, il loop GLib li esegue.
- FPS misurato con un pad probe su `glshader` src; CPU app/Xorg da
  `/proc/*/stat`; bus ERROR → auto-rollback all'ultimo shader buono; EOS →
  loop della sorgente.

## File

```
shader-lab/
├── shader_lab.py        # app Python + GStreamer + HTTP server
├── ui.html              # interfaccia web (slider, sorgenti, canvas, stats)
├── run.sh               # launcher (esporta EGL/GLES2/X11 e avvia)
├── shader-lab.desktop   # lanciatore desktop
├── shaders.json         # manifesto: id, nome, desc, file, uniformi
├── shaders/*.frag       # 12 effetti GLSL ES 1.00
│   ├── passthrough.frag
│   ├── crt_vhs.frag
│   ├── tunnel.frag
│   ├── droste.frag
│   ├── lens.frag
│   ├── datamosh.frag
│   ├── hexpixel.frag
│   ├── dither.frag
│   ├── thermal.frag
│   ├── edge_neon.frag
│   ├── kaleido_tiles.frag
│   └── waves.frag
├── tools/
│   └── make_testcard.py # genera media/testcard.png (puro Python)
└── media/               # testcard.png + testvideo.ogv (generati + tuoi file)
```

## Uniformi globali (disponibili in ogni shader)

`u_time`, `u_pulse` (beat da BPM slider, `exp(-phase*5)*pulse_amount`),
`u_aspect` (w/h), `u_height` (altezza canvas in px).

Helper mirror-repeat (CLAMP_TO_EDGE):

```glsl
vec2 tri(vec2 x) {
    return vec2(1.0) - abs(x - 2.0 * floor(x * 0.5) - vec2(1.0));
}
```

## Avvio sulla box (utente nicola, DISPLAY=:0)

```sh
sudo -u nicola env DISPLAY=:0 XAUTHORITY=/home/nicola/.Xauthority \
    XDG_RUNTIME_DIR=/tmp/runtime-nicola \
    nohup /home/nicola/shader-lab/run.sh >/tmp/shader-lab.log 2>&1 &
```

Apri `http://<box-ip>:8090` da un browser. Usa il pulsante **Chiudi app** per
fermare pulitamente (rimuove probe, imposta NULL, `gc.collect()`).

## Generare i file di prova

Test card (locale, poi scp):

```sh
python3 tools/make_testcard.py   # crea media/testcard.png
```

Test video (sulla box, ~5 s a 30 fps):

```sh
gst-launch-1.0 videotestsrc num-buffers=150 ! \
  video/x-raw,width=512,height=288,framerate=30/1 ! \
  theoraenc ! oggmux ! filesink location=/home/nicola/shader-lab/media/testvideo.ogv
```

## Aggiungere uno shader

1. Aggiungi `shaders/<id>.frag` (`#version 100`, `precision mediump float`,
   `varying mediump vec2 v_texcoord;`, `uniform sampler2D tex;`).
2. Aggiungi una voce in `shaders.json` con `id`, `name`, `desc`, `file`,
   `uniforms` (ognuno con `name`,`label`,`min`,`max`,`default`).
3. Premi **Ricarica shader** nell'UI (o riavvia l'app).

Nota: evita loop dinamici, bit-op e `textureLod` (non supportati in GLSL ES 1.00
su Mali-400); tieni gli hash sotto ~10k per evitare overflow fp16.
