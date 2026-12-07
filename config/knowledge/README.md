# Carpeta de conocimiento

Dejá acá los documentos del negocio que el agente puede citar cuando responde: garantías,
trámites, preguntas frecuentes, procedimientos, manuales de uso y listas de precios de
referencia.

## Qué archivos podés dejar

| Formato | Cómo se lee |
|---|---|
| `.md`, `.txt` | Un bloque por título (`.md`) o por párrafo separado por línea en blanco (`.txt`) |
| `.pdf` | Un bloque por página; las páginas escaneadas (sin texto) se saltean con un aviso |
| `.docx` | Un bloque por título 1/2/3; las tablas se convierten en tablas Markdown |
| `.xlsx`, `.xlsm` | Un bloque por hoja; cada fila queda como `columna: valor; …` |
| `.csv`, `.tsv` | Igual que Excel: la primera fila son las columnas, el resto son filas |
| `.json`, `.jsonl` | Un bloque por objeto, con las claves anidadas como `padre.hijo` |

Los números se leen tal como están escritos: un precio `1999.99` sigue siendo `1999.99`.
Se leen hasta 500 filas por hoja o archivo. Los archivos rotos o de otro formato no rompen
nada: se saltean y aparecen en el informe. Podés organizar el contenido en subcarpetas.

## Cómo comprobar que se leyeron

```bash
uv run python -m agent_kit.adapters.kb config/knowledge
```

El comando lista los archivos leídos (con cuántos bloques aportó cada uno) y los salteados
con el motivo. Volvé a correrlo después de agregar o cambiar documentos.

Precios y stock en vivo van por el ERP, no acá; esta carpeta es para lo que se explica con
palabras. El `README.md` de la carpeta no se indexa: es esta guía, no conocimiento del negocio.
