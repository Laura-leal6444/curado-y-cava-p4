# Curado & Cava — Proyecto 4: Tiendita 24/7

Tienda de charcutería fina (carnes frías, quesos, vinos, tablas y maridajes) hecha para Programación IV (Prof. Diego Ayala).
En este último proyecto la tienda aprende a manejar **millones de ventas históricas** sin ponerse lenta y sin dejar de vender.

## Cómo funciona (versión sencilla)

Hay tres archivos de datos:

| Archivo | Qué guarda |
|---|---|
| `productos.csv` | El inventario (productos, precios y stock). |
| `ventas.csv` | Solo las compras recientes del turno. Cada compra agrega una fila. |
| `ventas.parquet` | El historial de millones de ventas (archivo comprimido y muy rápido de leer). |

- Al **comprar**, se descuenta el stock en `productos.csv` y se agrega una fila a `ventas.csv`. El parquet no se toca.
- Al **abrir el dashboard**, la API junta en memoria el parquet y el csv (`pl.concat`) y calcula KPIs y gráficas con Polars. Así la compra nueva se ve de inmediato y nada se duplica.
- Cada cierto tiempo, el **Corte de Caja automático** (APScheduler) pasa las ventas de `ventas.csv` a `ventas.parquet` y deja `ventas.csv` solo con los encabezados.

## Qué se hizo en cada unidad

- **Unidad 1 — API y cliente web:** servidor REST con FastAPI (`main.py`) y cliente HTML/CSS/JS (`frontend/`) que usa `fetch()` para hablar con la API.
- **Unidad 2 — Concurrencia y fallas:** validación con Pydantic, errores HTTP (400, 404, 422, 500) y `asyncio.Lock()` para que dos compras a la vez no dejen el stock mal.
- **Unidad 3 — Persistencia y visualización:** inventario en `productos.csv`, ventas en `ventas.csv`, pandas para los datos pequeños (mermas y productos por surtir) y dashboard con Chart.js.
- **Unidad 4 — Big Data y 24/7:** `generar_parquet.py` crea 1.5 millones de ventas con NumPy y Polars; las consultas leen `ventas.parquet` + `ventas.csv` con Polars (`scan_parquet`, `scan_csv`, `concat`); APScheduler hace el Corte de Caja dentro del `lifespan` de FastAPI.

## Librerías

`fastapi`, `uvicorn`, `pandas`, `polars`, `numpy`, `apscheduler` (y `locust` solo para pruebas de carga). Están en `requirements.txt`.

## Cómo levantar la aplicación (paso a paso)

1. Instalar las librerías: `pip install -r requirements.txt`
2. **Generar el historial de ventas** (el parquet pesa varios MB y no se sube a GitHub): `python generar_parquet.py`
   (opcional: `python generar_parquet.py 2000000` para 2 millones de registros)
3. Iniciar el servidor, dentro de la carpeta del proyecto: `uvicorn main:app --reload`
4. Abrir la tienda del cliente: http://127.0.0.1:8000/tienda/
   y el panel de administración (inventario, dashboard y KPIs): http://127.0.0.1:8000/tienda/admin.html
5. Documentación interactiva de la API: http://127.0.0.1:8000/docs

> Importante: ejecutar `python generar_parquet.py` **antes** de `uvicorn`. Sin ese archivo la tienda funciona, pero solo con las ventas de `ventas.csv`.

## Corte de Caja

- Se ejecuta solo cada `CORTE_CADA_MINUTOS` minutos (en `main.py`; está en 1 para la demostración en clase; en una tienda real sería una vez al día con una expresión cron).
- También se puede lanzar a mano: `POST /api/corte-de-caja` (desde http://127.0.0.1:8000/docs).
- Corre dentro de `async with lock:`: nadie compra ni consulta justo a la mitad del corte.
- Después del corte, `ventas.csv` queda solo con los encabezados y `ventas.parquet` conserva todas las ventas archivadas.

## Dos pantallas

- **Cliente** (`/tienda/`): solo ve el catálogo y compra.
- **Administración** (`/tienda/admin.html`): inventario, surtir, agregar o eliminar productos y dashboard. Se actualiza solo cada 10 segundos para ver las compras de los clientes.
- Nota: la separación es visual. En un sistema real las rutas de administración se protegerían con login.

## Estructura

```
curado_y_cava/
├── main.py             API: endpoints, Polars, Lock y Corte de Caja
├── generar_parquet.py  Genera ventas.parquet (NumPy + Polars)
├── productos.csv       Catálogo e inventario
├── ventas.csv          Plantilla/compras recientes (id_venta, fecha, producto, precio, cantidad, monto_total)
├── mermas.csv          Productos perdidos (caducados, dañados)
├── requirements.txt
├── locustfile.py       Pruebas de carga (opcional)
└── frontend/
    ├── index.html      Tienda del cliente (catálogo, comprar, tablas y maridajes)
    ├── admin.html      Panel de la tienda (inventario, altas/bajas, dashboard con Chart.js)
    ├── comun.js        Funciones compartidas (fetch, mensajes)
    ├── tienda.js       Lógica de la tienda del cliente
    ├── admin.js        Lógica del panel de administración
    └── style.css
```

`ventas.csv` y `ventas.parquet` tienen exactamente las mismas columnas y tipos: `id_venta` (entero), `fecha` (texto ISO), `producto` (texto), `precio` (decimal), `cantidad` (entero) y `monto_total` (decimal).

## Endpoints principales

| Método | Ruta | Para qué sirve |
|---|---|---|
| GET | `/productos` | Lista el catálogo |
| POST | `/productos` | Registra un producto nuevo |
| POST | `/productos/{id}?cantidad=1` | Compra (con Lock): descuenta stock y agrega una fila a `ventas.csv` |
| DELETE | `/productos/{id}` | Elimina un producto |
| GET | `/api/analisis/kpis` | KPIs (parquet + csv con Polars) |
| GET | `/api/analisis/mas-vendidos` | Unidades e ingresos por producto |
| GET | `/api/analisis/ingresos-por-dia` | Ingresos y utilidad por día |
| GET | `/api/analisis/categorias` | Ingresos por categoría |
| GET | `/api/analisis/surtir` | Productos por surtir |
| POST | `/api/corte-de-caja` | Corte de caja manual |

Además: `/tablas`, `/maridajes`, `/productos/{id}/surtir` y `/productos/{id}/merma`.
