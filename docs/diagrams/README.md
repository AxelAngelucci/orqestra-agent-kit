# Diagramas e imágenes

Los archivos de esta carpeta son las **fuentes** de las imágenes que usa el README.
Cada uno es un HTML autocontenido: CSS embebido, SVG inline, sin imágenes externas salvo
el wordmark (`docs/img/orqestra-wordmark.png`, blanco sobre transparente, solo para
fondos oscuros) y la tipografía de Google Fonts (Geist y Geist Mono, con fallback al
sistema).

Las PNG no se editan a mano: se generan abriendo el HTML en un navegador con el viewport
exacto de la tabla y sacando una captura de página completa, sin zoom ni escalado. Así
el PNG queda con las mismas medidas que el `viewBox` y todo el texto cae en su lugar.

| Fuente | PNG de destino | Viewport (captura) |
|---|---|---|
| `bucle-agente.html` | `docs/img/bucle-agente.png` | 1600 × 1000 |
| `ciclo-chatwoot.html` | `docs/img/ciclo-chatwoot.png` | 1600 × 880 |
| `recorrido-mensaje.html` | `docs/img/recorrido-mensaje.png` | 1600 × 1120 |
| `despliegue.html` | `docs/img/despliegue.png` | 1600 × 1000 |
| `guardrails.html` | `docs/img/guardrails.png` | 1600 × 1000 |

Comando de referencia (Playwright, Chrome instalado, sin descargar navegadores):

```bash
python - <<'EOF'
from pathlib import Path
from playwright.sync_api import sync_playwright

jobs = [
    ("bucle-agente.html", "bucle-agente.png", 1600, 1000),
    ("ciclo-chatwoot.html", "ciclo-chatwoot.png", 1600, 880),
    ("recorrido-mensaje.html", "recorrido-mensaje.png", 1600, 1120),
    ("despliegue.html", "despliegue.png", 1600, 1000),
    ("guardrails.html", "guardrails.png", 1600, 1000),
]
base = Path("docs/diagrams")
out = Path("docs/img")
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path="/ruta/a/chrome")
    for src, dst, w, h in jobs:
        page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
        page.goto((base / src).resolve().as_uri())
        page.wait_for_timeout(2000)  # deja cargar las fuentes
        page.screenshot(path=str(out / dst))
        page.close()
    browser.close()
EOF
```

Si el navegador no tiene red, las fuentes caen al stack del sistema: los diagramas se
leen igual, pero los anchos de texto cambian un poco. Rasterizá con red para que queden
como se diseñaron.

## Paleta y tipografía

| Rol | Valor |
|---|---|
| Fondo | `#131209` con un glow verde suave |
| Acento | `#4CC38A` (claro `#6BD3A1`) |
| Texto | `#F4F3EE` (secundario `#A3A29C`) |
| Requiere una persona | `#E8A33D` (ámbar) |
| Bordes | `#2A2A20` sobre oscuro, `#E7E5DF` sobre papel claro |

Todas las imágenes llevan el wordmark arriba a la izquierda y un eyebrow mono chico.
Los iconos son glifos SVG escritos a mano (teléfono, sobre, mensaje, calendario, base de
datos, engranaje, bandeja, bot): no hay imágenes de terceros.
