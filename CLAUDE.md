# Presupuesto de Obra — contexto del proyecto

App de **escritorio para Windows** que abre un plano (DXF / DWG / IFC), permite
**medir de forma asistida**, busca precios de materiales en internet y produce un
**presupuesto completo** exportable a CSV.

**Estado: planificación cerrada y verificada. La etapa 0 no empezó.** Todavía no
hay código de la aplicación: lo que hay es el plan, el catálogo base y cinco
herramientas de verificación que ya corrieron contra datos reales.

`PLAN.md` es el documento maestro (17 secciones). Este archivo es el resumen
operativo: leé esto antes de tocar nada.

---

## Reglas que NO se deben romper

Cada una costó encontrarla midiendo, y varias fallan **en silencio**. El número
entre paréntesis es el error medido si se ignora la regla.

### IFC

- **El cómputo usa la GEOMETRÍA, nunca `BaseQuantities`** (+730 %). Revit parte
  los elementos y reparte el Qto de forma inconsistente: en `IfcWall` lo repite
  en cada pedazo, en `IfcWallStandardCase` lo divide, y los dos casos se ven
  idénticos en el archivo. El Qto se muestra solo como control informativo.
- **No intentar "arreglar" el Qto deduplicando.** Agrupar por `Tag` arregla los
  muros (+5,7 %) y rompe los pilares (−76 %). No hay heurística válida.
- **Pedir la representación `Body` explícitamente.** `create_shape(s, elem)` sin
  representación falla en todos los muros de Revit, porque intenta procesar el
  `Axis` (un `Curve2D`). Y `geom.iterator` es peor: devuelve geometría **parcial
  sin lanzar excepción** (3,72 m³ contra 1,54 reales).
- **Aplicar `shape.transformation.matrix`.** `geometry.verts` viene en
  coordenadas **locales**. Sin la matriz todo se apila en el origen. **El bug no
  afecta los volúmenes** —son invariantes a la posición— así que el cómputo puede
  estar perfecto y la planta completamente mal.
- **Área de revoque = `2 × get_max_side_area`.** Nunca `get_side_area`, que
  depende de la orientación (11x de error en un muro girado 90°), ni `get_area`,
  que son las 6 caras (2,25x). `get_footprint_perimeter` no es confiable.
- **Retener el objeto `file` de ifcopenshell** mientras se usen sus entidades, o
  el kernel C++ lee memoria liberada y el proceso muere con **SIGSEGV**, sin
  excepción atrapable. Por eso la geometría IFC debe correr **en subproceso**.
- **No usar `ifcopenshell.draw`** (0.9.0): contra un modelo real muere sin traza
  o lanza `TypeError`/`AttributeError` según el filtro. La planta se construye
  con shapely en `tools/planta_ifc.py`.
- Al leer el Qto para el control, aceptar **`NetVolume` o `GrossVolume`**: faltan
  265 `NetVolume` de 1.383 pilares.

### DXF

Medido sobre un plano real (`julian_sol.dxf`, AutoCAD 2018, 345 entidades):

- **No confiar en `$INSUNITS`.** Declaraba `4` (milímetros) en un dibujo que está
  en **metros**: la extensión es 15,90 × 25,81 y las cotas leen 1,80 / 0,80 /
  3,10. Las **cotas (`DIMENSION`) son la fuente de verdad** para resolver
  unidades: `get_measurement()` devuelve el valor geométrico, y una puerta de
  0,80 lo confirma.
- **Puede no haber convención de capas.** En ese plano las 345 entidades están
  en la capa `0`. La asignación capa→ítem **no sirve sola**: hace falta una
  segunda vía de clasificación.
- **La firma geométrica NO clasifica nada.** Lo probé: deduje que cuatro
  polilíneas cerradas de 0,40 × 0,40 eran pilares, y el autor del plano confirmó
  que son **accesorios** (mesas de luz). Un cuadrado de 0,40 puede ser un pilar o
  un velador: el tamaño no dice nada. **No usar la geometría como clasificador.**
- **Casi todo lo que la detección automática encuentra es mobiliario.** De
  7 elementos detectados en un plano real, el autor identificó 5 como muebles
  (2 camas, 1 bacha, 4 accesorios) y solo **1 era presupuestable**: un hatch de
  13,14 m² de piso.
- **El punto de inserción de un bloque MIENTE sobre dónde está dibujado.** Un
  `INSERT` guarda un punto, pero la geometría del bloque puede estar dibujada
  lejos de su propio origen: en el plano de prueba, los 12 bloques `puerta 2`
  declaran un `insert` a **315 unidades** del dibujo y su geometría cae
  **adentro**, a 6 m del centro. Leer `e.dxf.insert` y descartar por distancia
  tiraba **17 bloques reales, las 12 puertas incluidas**. La posición se
  pregunta siempre con `ezdxf.bbox.extents([e])`, que resuelve base point,
  rotación y escala. (Esta regla reemplaza a la anterior, que decía que esos
  bloques eran basura fuera del plano: era falsa, y la medición está en
  `tools/prueba_geometria.py`.)
- **`$EXTMIN`/`$EXTMAX` no se lee igual.** Calcular la extensión recorriendo la
  geometría con `ezdxf.bbox.extents()`. En este plano coincide con el header,
  pero sólo porque nada estaba realmente afuera.
- **La basura fuera del dibujo existe, pero se marca, no se descarta**, y la
  distancia se mide **sobre la geometría real**, nunca sobre un atributo.
- **Emparejar caras: lo que se reserva es el TRAMO, no la línea.** Una cara larga
  es cara de varios muros a lo largo de su recorrido. Y el emparejamiento
  **mutuo** (A es el mejor de B y B el de A) pierde muros reales: medido, 28 de
  53 líneas largas sin pareja tenían candidato válido con espesor 0,20 y solape
  completo. Hay que hacer asignación **global** por calidad.
- **Autocalibrar el espesor por frecuencia.** Si se ordena solo por solape, un
  par espurio de 0,30 m con 5,16 m le gana a un muro real de 0,20 m con 5,00 m y
  el muro real se pierde. El dibujo dice cuál es un espesor de obra: el que se
  repite. Ponderar por frecuencia antes de asignar.
- **Los DXF traen líneas duplicadas.** 9 en el plano de prueba, en las mismas
  coordenadas. Empatan el emparejamiento. Deduplicar antes.
- **Cuidado con los tramos colineales de una misma cara.** Dos líneas al mismo
  offset y del mismo lado no son dos muros: son dos pedazos de la misma cara, y
  emparejar el segundo **duplica metros** (verificado: 5 m de perímetro).
- **Un espesor que aparece menos de 3 veces es falso positivo.** Acertó 9 de 9
  contra el autor del plano: un placard, el borde de una pileta. Se **marca**, no
  se descarta. **El largo no discrimina**: el muro más largo (25,61 m) es real.
- **El detector es un borrador, no una autoridad.** Cuatro iteraciones de
  heurísticas no alcanzaron: faltan muros y sobra el borde de una pileta. Cada
  vez que la heurística y el usuario no coincidieron, tenía razón el usuario. No
  seguir afinando a ciegas: lo cierra el configurador (§3 del plan).
- **El área de un HATCH no se calcula a mano.** La fórmula del zapato sobre
  `path.vertices` devolvió **cero en 8 de 24 hatches** del plano real —uno de
  ellos de 11,44 m²— porque los hatches de borde curvo son `EdgePath` y no
  tienen `vertices`; y suma las islas en vez de restarlas. Se usa
  `ezdxf.path.from_hatch()` para aplanar cualquier borde y shapely para restar
  los agujeros: **58,66 m² a mano contra 71,71 m² bien, un 22 % de diferencia**.
  La API `paths.external_paths()[0].area` de ezdxf **devolvió 0,00 en los 24**.
- **Para cerrar recintos sirve shapely, no `edgeminer`.** `ezdxf.edgeminer`
  conecta aristas **sólo por sus extremos** —su documentación dice que las
  intersecciones "no se conocen y no se pueden calcular"— y en un plano donde
  las caras de muro se cruzan en las esquinas encontró 29 ciclos por 40,72 m².
  `shapely.node()` + `polygonize()` nodifica primero y dio **15 recintos,
  57,68 m²**, con los ambientes principales bien. Los dos corren en milisegundos.
- **Recinto o pedazo de muro se distingue con `2·área/perímetro`, no con
  `minimum_width`**, que se calcula sobre la envolvente convexa: el contorno
  perimetral del plano da `minimum_width` **14,46 m** —parece un ambiente
  enorme— y `2A/P` da **0,199**, que es su espesor de muro real. Para *medir* el
  espesor de un pedazo convexo, al revés, `minimum_width` es más preciso.
- **No alcanza con leer `LINE`.** `ezdxf.path.make_path()` aplana polilíneas,
  arcos, elipses y splines a segmentos, y `edgesmith.is_closed_entity()` separa
  los contornos cerrados —que son áreas directas— de los abiertos. En el plano
  de prueba aparecen así 7 contornos cerrados (8,04 m²) que antes no se veían.
- **Los muros son `LINE` sueltas, no polilíneas.** 255 líneas, mediana 0,80, y la
  detección automática **no encontró ni un muro**. Medir longitud exige
  **emparejar las dos caras** de cada muro. Es la pieza más importante del lector
  DXF, y el plan la había subestimado.

### Precios

- **Neto = `Price / (1 + IVA)`, siempre y para toda fuente.** NO usar
  `price_wo_taxes` de VTEX: se deriva de `ListPrice`, así que en un producto en
  oferta sobrevalúa el neto hasta **43 %**. Sirve solo para confirmar la alícuota.
- **El campo `Tax` de VTEX no sirve para nada**: devuelve `0.0` con el IVA
  incluido. Leerlo como "sin IVA" es un error del 21 %.
- **WooCommerce devuelve el precio en unidades mínimas**: `"price": "729979"` con
  `currency_minor_unit: 2` es $7.299,79. Dividir por `10**minor_unit`.
- **Normalizar ANTES de comparar**, y **nunca descartar atípicos**: un valor raro
  casi siempre es otra unidad de venta, y el "atípico de 72x" resultó ser el
  pallet, un 10 % más barato que la mediana.
- La banda de consenso se calcula **por zona**: Córdoba cotiza ~13 % arriba de
  AMBA. Y **debajo** del vínculo insumo↔SKU confirmado, nunca arriba.
- `html.unescape()` al ingestar nombres: WooCommerce manda `&#8211;`.

### Cómputo y presupuesto

- **Desperdicio por insumo**, no global, en `apu_detalle`. Sin él el presupuesto
  sale corto siempre.
- **Redondeo a unidad de compra**: no se compran 37,4 bolsas de cemento. El
  informe lleva tres cantidades: neta, con desperdicio, y a comprar.
- **La `medicion` guarda el contenedor** (layout en DXF, nivel en IFC), o se mide
  dos veces el mismo muro en la planta y en el corte.
- **El presupuesto congela los precios que usó.** Si leyera el histórico vivo, un
  presupuesto de marzo mostraría precios de octubre. Re-valorizar crea una
  versión nueva.
- **Las alícuotas viven en `proyecto.db`**, no en la base global: cambian por obra
  y quedan congeladas con el presupuesto.
- **CSV para Excel es-AR**: separador `;` y UTF-8 **con BOM**. Google Sheets
  quiere lo contrario, así que hay dos presets.

---

## Decisiones tomadas (no re-litigar)

| | |
|---|---|
| Plataforma | Escritorio, **solo Windows**. PyInstaller + Inno Setup |
| Stack | Python 3.12 + **PySide6**. `ezdxf` 1.4.x, `ifcopenshell` 0.9.0, `shapely`, SQLite |
| Entrada | DXF e **IFC son los dos de primera clase**. DWG pide exportar a DXF |
| Medición | **Configurador**: la app propone un borrador y el usuario agrega, quita y etiqueta sobre el plano. La métrica es **cuántas correcciones cuesta**, no cuánto detecta |
| Precios | Scraping/API, con **tres niveles de fuente**: AUTOMÁTICA, HTML, LINK |
| Organización | **Una carpeta por obra**, visible en el explorador |
| Moneda | Pesos, con total en USD al **oficial** (`dolarapi.com`) |
| Alcance | Materiales + mano de obra + equipos + gastos generales |
| Salida | **CSV** (PDF más adelante) |
| Zona | **Córdoba** por defecto |

Regla de oro de arquitectura: **`measure/`, `pricing/` y `budget/` son Python puro
y testeable.** Si para probar un cómputo hace falta abrir una ventana, el diseño
está mal. Solo `ui/` necesita Qt.

---

## Dónde está cada cosa

```
PLAN.md                 documento maestro, 17 secciones. §17 es la errata
CLAUDE.md               este archivo
configurador.py         LA APP: un solo archivo, el cómputo asistido sobre DXF
seed/                   catálogo base: 14 rubros, 15 ítems, 34 insumos, 67 APU
tools/                  herramientas de verificación, solo stdlib + libs del stack
ejemplos/villa-giardino/ modelo real de Revit + sus salidas = test de regresión
ejemplos/julian-sol/    plano real de AutoCAD = test de regresión del lado DXF
```

## Cómo correr las herramientas

```bash
python tools/relevar_fuentes.py                        # plataforma de cada corralón
python tools/comparar_precios.py                       # canasta comparada, con atípicos
python tools/verificar_fuente.py merlinosrl.com.ar     # nivel de UNA fuente
python tools/prueba_cadena.py                          # cómputo -> APU -> desperdicio -> precio
python tools/prueba_ifc.py                             # 4 casos de IFC, debe decir TODO OK
python tools/analizar_ifc.py <archivo.ifc> --geom      # analiza un IFC real
python tools/planta_ifc.py <archivo.ifc> "Nivel 0"     # planta en SVG
python tools/prueba_geometria.py [plano.dxf]           # recintos, hatches, bloques
```

```bash
python configurador.py [plano.dxf]                     # la app: computo asistido
```

Los valores esperados están en `ejemplos/villa-giardino/README.md` y en
`ejemplos/julian-sol/README.md`.

## Qué NO commitear

- **`Presupuestos/`** — las carpetas de obra que genera la app, con datos de
  clientes reales. Está en `.gitignore`.
- Cualquier `.ifc` o `.dxf` de un comitente que no sea caso de prueba acordado.

## Fuentes de precios verificadas

**Con API pública (nivel AUTOMÁTICA):** `easy.com.ar` y `colorshop.com.ar` (VTEX),
`merlinosrl.com.ar` (VTEX, Córdoba), y cinco en WooCommerce Store API:
`laeconomica.com.ar`, `latejamateriales.com`, `centralmaterialesya.com`,
`germatsrl.com`, `grupocanarias.com.ar`.

**Nivel HTML (selectores por sitio, no por plataforma):** `casamanrique.com.ar`,
`ferrocons.com.ar`, `terralon.com.ar` — los tres de Córdoba.

**Nivel LINK:** `edificor.com` (es VTEX pero con la API de catálogo en 404).

Un endpoint VTEX responde **HTTP 206** al paginar, no 200: exigir 200 descarta
fuentes que funcionan.

## Próximo paso

**Que Marcelo abra `configurador.py` con un plano suyo y diga qué está mal.**
Es lo único que no se puede verificar acá: si los recintos que la app cierra
son los ambientes que él ve. Todo lo demás —61 muros, 157,94 m, las áreas, los
vanos— está medido contra `ejemplos/julian-sol/`.

Después, por orden: el alto de los vanos por tipo de carpintería editable en la
app (hoy son constantes en `VANOS`), y recién entonces las etapas 0 y 0b del
plan —esqueleto y "proyecto = carpeta"— para que el configurador deje de ser un
archivo suelto y pase a ser la app.
