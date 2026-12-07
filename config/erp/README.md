# El ERP: planillas y mapeos

El ERP es **opcional**. El agente atiende, califica y agenda igual; lo único que cambia es
de dónde saca el stock, los precios, el estado de los pedidos y los saldos.

| `ERP_ADAPTER` | De dónde lee | Qué hace falta |
| --- | --- | --- |
| `none` | de ningún lado | nada. El agente no contesta stock, precios, pedidos ni saldos: deriva el pedido a una persona con un resumen, sin inventar datos |
| `memory` | los datos de demo de `config/erp/memory.yaml` | nada (es el valor por defecto) |
| `excel` | un archivo `.xlsx` con las tres hojas, o un `.csv`/`.tsv` de productos | `ERP_FILE_PATH` |
| `sheets` | una planilla de Google compartida | `ERP_SHEETS_SPREADSHEET_ID` y la cuenta de servicio |
| `rest` | una API con el mapeo de `config/erp/rest.example.yaml` | `ERP_BASE_URL`, `ERP_API_KEY`, `ERP_CONFIG_PATH` |

## Layout de la planilla (Excel o Google Sheets)

Un libro `.xlsx` (o una planilla de Drive) tiene tres hojas con estos nombres y estas
columnas. Los nombres de hoja y de columna van **exactos**, en minúscula; la primera fila
es el encabezado y no se combinan celdas.

### Hoja `productos`

| `sku` | `nombre` | `stock` | `precio` | `moneda` |
| --- | --- | --- | --- | --- |
| sedan-comfort | Sedan Comfort 1.6 | 3 | 21500.00 | USD |
| suv-family | SUV Familiar 2.0 | 1 | 32900.00 | USD |

- `sku` (obligatoria): el id que usa el agente. Es lo que aparece en el stock y en el precio.
- `nombre`: cómo se llama el producto para el cliente. Si falta, se usa el `sku`.
- `stock`: unidades disponibles. Una celda vacía cuenta como `0`.
- `precio` (obligatoria): el precio de lista. Se copia tal cual está escrito, sin
  redondear ni reformatear, así el número que dice el agente es el de la planilla.
- `moneda`: opcional. Si está vacía se usa la primera moneda que aparezca en el archivo y,
  si no hay ninguna, `USD`.

### Hoja `pedidos`

| `id` | `cliente` | `estado` | `total` |
| --- | --- | --- | --- |
| order-1001 | cust-1001 | in_transit | 21500.00 |

- `id` (obligatoria): el número de pedido que el cliente menciona.
- `cliente`: el id del cliente en el sistema del negocio.
- `estado`: el texto que se le muestra al cliente (`en tránsito`, `entregado`, …).
  Si falta, el estado queda como `unknown` y el agente no inventa uno.
- `total`: el importe del pedido.

### Hoja `saldos`

| `cliente` | `saldo` | `moneda` |
| --- | --- | --- |
| cust-1001 | 1250.50 | USD |

- `cliente` (obligatoria): el id del cliente.
- `saldo` (obligatoria): lo que debe. Se copia tal cual está escrito.
- `moneda`: opcional, igual que en `productos`.

### Archivo CSV o TSV

Un `.csv`/`.tsv` es **una sola tabla**: la de productos, con el mismo encabezado.
`config/erp/productos.example.csv` es el ejemplo que se puede abrir con Excel.

```bash
ERP_ADAPTER=excel
ERP_FILE_PATH=config/erp/productos.example.csv
```

Un CSV exportado desde Excel suele venir separado por `;`: el lector detecta el separador
y también los acentos en Latin-1, así que se puede usar el archivo tal como sale de Excel.

## Google Sheets

1. Creá una cuenta de servicio en Google Cloud, habilitá la **Google Sheets API** y
   descargá la clave JSON (la misma cuenta que usa el calendario sirve).
2. Compartí la planilla con el correo de la cuenta de servicio (`client_email`), con
   permiso de **lectura**.
3. Copiá el id de la planilla: está en la dirección, entre `/d/` y `/edit`.
4. Configurá:

```bash
ERP_ADAPTER=sheets
ERP_SHEETS_SPREADSHEET_ID=1AbC...            # el id de la planilla
# ERP_SHEETS_CREDENTIALS_FILE=/srv/google.json   # por defecto usa GOOGLE_SERVICE_ACCOUNT_JSON_PATH
ERP_RELOAD_SECONDS=300
```

Si falta una hoja, el agente responde con un error que nombra la hoja que falta: no
adivina datos de otra tabla.

## Cuándo se vuelve a leer

`ERP_RELOAD_SECONDS` (por defecto `300`) es cada cuánto el adaptador de planilla revisa si
el archivo o la planilla cambiaron. Editar una celda alcanza: no hay que reiniciar ni
volver a desplegar. Con `0` se relee en cada consulta (útil mientras se está armando).

En `excel` el disparador es la fecha de modificación del archivo; en `sheets`, la ventana
de tiempo desde la última lectura. Las cotizaciones y los pedidos que el agente ya creó no
se pierden al releer.

## API propia (`rest`)

Si el negocio tiene un sistema con API, el mapeo va en un YAML: copiá
`config/erp/rest.example.yaml`, ajustá `base_url`, los paths y los campos de la respuesta,
y apuntá `ERP_CONFIG_PATH` al archivo. No hace falta tocar el código.
