### Autora: Laura Leal; Proyecto 4: Tienda "Curado & Cava" (FastAPI, CSV, Parquet, Polars y APScheduler)

import asyncio
import csv
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal

import pandas as pd
import polars as pl
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# Lock: solo deja pasar una operación a la vez, así dos clientes (o una compra y el corte de caja) no se pisan los archivos
lock = asyncio.Lock()
# Espera que simula la consulta a una base de datos (segundos)
LATENCIA = 0.05

NOMBRE_TIENDA = "Curado & Cava"
LEMA = "Charcutería fina y maridajes para compartir"

# Cada cuántos minutos se hace el Corte de Caja automático (1 para la demostración; en la tienda real sería una vez al día)
CORTE_CADA_MINUTOS = 1


# ====================== ARCHIVOS (productos.csv, ventas.csv, ventas.parquet y mermas.csv) ======================
# productos.csv: inventario. ventas.csv: compras del turno (una fila nueva por compra).
# ventas.parquet: historial de millones de ventas (lo crea generar_parquet.py). mermas.csv: productos perdidos.

CARPETA = os.path.dirname(os.path.abspath(__file__))
RUTA_PRODUCTOS = os.path.join(CARPETA, "productos.csv")
RUTA_VENTAS = os.path.join(CARPETA, "ventas.csv")
RUTA_PARQUET = os.path.join(CARPETA, "ventas.parquet")
RUTA_MERMAS = os.path.join(CARPETA, "mermas.csv")
CAMPOS_PRODUCTOS = ["id", "categoria", "nombre", "unidad", "precio", "costo", "cantidad", "minimo"]
CAMPOS_MERMAS = ["fecha", "producto", "categoria", "cantidad", "costo_unitario", "total", "motivo"]
# utf-8-sig para que Excel muestre bien los acentos
CODIFICACION = "utf-8-sig"

# Esquema de las ventas: ventas.csv y ventas.parquet tienen exactamente estas columnas y estos tipos
ESQUEMA_VENTAS = {
    "id_venta": pl.Int64, "fecha": pl.String, "producto": pl.String,
    "precio": pl.Float64, "cantidad": pl.Int64, "monto_total": pl.Float64,
}
CAMPOS_VENTAS = list(ESQUEMA_VENTAS)


# Reescribe productos.csv completo con la lista que se le da
def escribir_productos(productos):
    with open(RUTA_PRODUCTOS, "w", newline="", encoding=CODIFICACION) as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=CAMPOS_PRODUCTOS)
        escritor.writeheader()
        escritor.writerows(productos)


# Lee productos.csv y regresa una lista de diccionarios con los tipos correctos (si no existe, lo crea vacío)
def leer_productos():
    if not os.path.exists(RUTA_PRODUCTOS):
        escribir_productos([])
    with open(RUTA_PRODUCTOS, newline="", encoding=CODIFICACION) as archivo:
        return [
            {
                "id": int(fila["id"]), "categoria": fila["categoria"], "nombre": fila["nombre"],
                "unidad": fila["unidad"], "precio": float(fila["precio"]), "costo": float(fila["costo"]),
                "cantidad": int(fila["cantidad"]), "minimo": int(fila["minimo"]),
            }
            for fila in csv.DictReader(archivo)
        ]


# Deja ventas.csv solo con la fila de encabezados (la "plantilla" lista para el siguiente turno)
def crear_ventas_vacio():
    with open(RUTA_VENTAS, "w", newline="", encoding="utf-8") as archivo:
        csv.writer(archivo).writerow(CAMPOS_VENTAS)


# Ventas de todo el historial como tabla "perezosa" de Polars: une ventas.parquet y ventas.csv en la consulta.
# scan_* no carga nada todavía: Polars arma un plan y al final (.collect) lo ejecuta con todos los núcleos.
# pl.concat junta las dos tablas en memoria RAM; los archivos no se tocan (por eso no hay duplicados)
def ventas_unidas():
    tablas = []
    if os.path.exists(RUTA_PARQUET):
        tablas.append(pl.scan_parquet(RUTA_PARQUET))
    if not os.path.exists(RUTA_VENTAS):
        crear_ventas_vacio()
    tablas.append(pl.scan_csv(RUTA_VENTAS, schema=ESQUEMA_VENTAS))
    return pl.concat(tablas)


# Siguiente id de venta: continúa después del más alto que haya entre el parquet y el csv
def siguiente_id_venta():
    maximo = ventas_unidas().select(pl.col("id_venta").max()).collect().item()
    return (maximo or 0) + 1


# Agrega UNA compra a ventas.csv: una fila por producto (nunca se toca ventas.parquet); regresa el id de la venta
def registrar_venta(lineas):
    id_venta = siguiente_id_venta()
    fecha = datetime.now().isoformat(timespec="seconds")
    with open(RUTA_VENTAS, "a", newline="", encoding="utf-8") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=CAMPOS_VENTAS)
        for linea in lineas:
            escritor.writerow({
                "id_venta": id_venta, "fecha": fecha, "producto": linea["producto"],
                "precio": linea["precio"], "cantidad": linea["cantidad"],
                "monto_total": round(linea["cantidad"] * linea["precio"], 2),
            })
    return id_venta


# Agrega una merma (producto perdido) a mermas.csv
def registrar_merma_csv(producto, cantidad, motivo):
    existe = os.path.exists(RUTA_MERMAS)
    with open(RUTA_MERMAS, "a", newline="", encoding=CODIFICACION) as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=CAMPOS_MERMAS)
        if not existe:
            escritor.writeheader()
        escritor.writerow({
            "fecha": datetime.now().isoformat(timespec="seconds"), "producto": producto["nombre"],
            "categoria": producto["categoria"], "cantidad": cantidad, "costo_unitario": producto["costo"],
            "total": round(cantidad * producto["costo"], 2), "motivo": motivo,
        })


# El id de un producto nuevo nunca se repite dentro del catálogo
def siguiente_id(productos):
    return max([p["id"] for p in productos] + [0]) + 1


# ====================== RECETAS DE TABLAS Y MARIDAJES ======================
# Esto no es inventario: solo dice qué productos (por id) lleva cada tabla y cada maridaje

# Solo carnes, quesos y acompañamientos van en una tabla (peso = lugar que ocupan; los acompañamientos, la mitad)
PESO_CATEGORIA = {"carne": 1.0, "queso": 1.0, "acompanamiento": 0.5}

# Tamaños de tabla: porciones totales (de 100 g), máximo de ingredientes distintos y precio del servicio de armado
TAMANOS = {
    "pareja": {"nombre": "Tabla para dos", "personas": 2, "porciones": 6, "max_ingredientes": 6, "armado": 90},
    "seis": {"nombre": "Tabla para seis", "personas": 6, "porciones": 18, "max_ingredientes": 10, "armado": 160},
    "doce": {"nombre": "Tabla para doce", "personas": 12, "porciones": 36, "max_ingredientes": 14, "armado": 260},
}
# El costo del armado es el 50 % de lo que se cobra
COSTO_ARMADO = 0.5

# Tablas que la tienda ya tiene armadas
TABLAS_DEFAULT = {
    "pareja": {"nombre": "Tabla Íntima", "tamano": "pareja", "ingredientes": [1, 6, 9, 10, 21, 19]},
    "seis": {"nombre": "Tabla Reunión", "tamano": "seis", "ingredientes": [1, 2, 5, 9, 10, 12, 21, 22]},
    "doce": {"nombre": "Tabla Celebración", "tamano": "doce",
             "ingredientes": [1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 21, 22, 20, 19]},
}

# Maridajes: vino + acompañamientos ({id de producto: cantidad}); se venden con 8 % de descuento
DESCUENTO_MARIDAJE = 0.08
MARIDAJES = [
    {"id": 1, "nombre": "Rosé de Terraza", "tabla_ideal": "pareja", "productos": {17: 1, 21: 2, 22: 1},
     "por_que": "El rosado es ligero y fresco, va bien con el brie y el salami; la fruta limpia el paladar."},
    {"id": 2, "nombre": "Burbujas y Miel", "tabla_ideal": "pareja", "productos": {18: 1, 20: 1, 19: 1},
     "por_que": "Las burbujas cortan la grasa del jamón y los quesos; la miel y el chocolate dan el toque dulce."},
    {"id": 3, "nombre": "Tinto Clásico", "tabla_ideal": "seis", "productos": {15: 2, 22: 2, 19: 1},
     "por_que": "El tinto tiene cuerpo para el serrano, el chorizo y el manchego; el pan equilibra y el chocolate cierra."},
    {"id": 4, "nombre": "Blanco Fresco", "tabla_ideal": "seis", "productos": {16: 2, 21: 3, 20: 1},
     "por_que": "El blanco es ácido y combina con quesos suaves y de cabra; la miel y la fruta suman frescura."},
    {"id": 5, "nombre": "Gran Celebración", "tabla_ideal": "doce", "productos": {18: 3, 19: 3, 21: 4, 20: 1},
     "por_que": "Tres espumosos para brindar con el queso azul y el trufado; fruta y chocolate para el postre."},
    {"id": 6, "nombre": "Selección Sommelier", "tabla_ideal": "doce", "productos": {15: 2, 16: 1, 18: 2, 19: 2, 20: 2, 22: 3},
     "por_que": "Un tinto, un blanco y un espumoso para probar todo: cada vino acompaña carnes, quesos y dulces distintos."},
]


# Reparte las porciones de una tabla entre sus ingredientes: carnes y quesos reciben el doble que
# los acompañamientos y cada ingrediente lleva al menos 1 porción (el resultado suma `total`)
def repartir_porciones(total, categorias):
    pesos = [PESO_CATEGORIA[c] for c in categorias]
    ideal = [total * p / sum(pesos) for p in pesos]
    porciones = [max(1, int(x)) for x in ideal]
    while sum(porciones) < total:
        i = max(range(len(porciones)), key=lambda k: ideal[k] - porciones[k])
        porciones[i] += 1
    while sum(porciones) > total:
        candidatos = [k for k in range(len(porciones)) if porciones[k] > 1]
        if not candidatos:
            break
        i = max(candidatos, key=lambda k: porciones[k] - ideal[k])
        porciones[i] -= 1
    return porciones


# ====================== ANÁLISIS CON POLARS (ventas.parquet + ventas.csv) ======================

# Pasa una tabla de Polars a lista de diccionarios (así viaja como JSON hacia Chart.js)
def a_lista(df):
    return df.to_dicts()


# Categoría y costo de cada producto vivo en el catálogo (para calcular utilidad y agrupar por categoría)
# El "Servicio de armado" y los productos ya eliminados no están en el catálogo: se les pone categoría y costo aparte
def catalogo_polars():
    productos = leer_productos()
    return pl.DataFrame(
        {"producto": [p["nombre"] for p in productos], "categoria": [p["categoria"] for p in productos],
         "costo": [p["costo"] for p in productos]},
        schema={"producto": pl.String, "categoria": pl.String, "costo": pl.Float64},
    )


# Agrupa las ventas por producto y le agrega categoría y costo total (columnas auxiliares para utilidad)
def ventas_con_costo(agrupadas):
    return (
        agrupadas.join(catalogo_polars(), on="producto", how="left")
        .with_columns(
            categoria=pl.when(pl.col("producto") == "Servicio de armado").then(pl.lit("servicio"))
            .otherwise(pl.col("categoria").fill_null("otros")),
            # El armado cuesta la mitad de lo que se cobra; un producto eliminado se estima con el 60 % del precio
            costo_total=pl.when(pl.col("producto") == "Servicio de armado").then(pl.col("ingresos") * COSTO_ARMADO)
            .when(pl.col("costo").is_null()).then(pl.col("ingresos") * 0.6)
            .otherwise(pl.col("costo") * pl.col("unidades")),
        )
    )


# KPIs para las tarjetas del dashboard
def calcular_kpis():
    ventas = ventas_unidas()
    # Las tres consultas se ejecutan juntas y en paralelo con collect_all
    resumen, por_producto = pl.collect_all([
        ventas.select(
            ingresos=pl.col("monto_total").sum(),
            transacciones=pl.col("id_venta").n_unique(),
            registros=pl.len(),
        ),
        ventas.filter(pl.col("producto") != "Servicio de armado").group_by("producto").agg(
            unidades=pl.col("cantidad").sum(), ingresos=pl.col("monto_total").sum()),
    ])
    kpis = {
        "ingresos_totales": 0, "total_transacciones": 0, "ticket_promedio": 0,
        "unidades_vendidas": 0, "producto_mas_comprado": None, "producto_mayor_ingreso": None,
        "registros_analizados": 0,
    }
    fila = resumen.row(0, named=True)
    if fila["registros"] == 0:
        return kpis

    mas_comprado = por_producto.sort("unidades", descending=True).row(0, named=True)
    mayor_ingreso = por_producto.sort("ingresos", descending=True).row(0, named=True)
    kpis["ingresos_totales"] = round(fila["ingresos"], 2)
    kpis["total_transacciones"] = fila["transacciones"]
    kpis["ticket_promedio"] = round(fila["ingresos"] / fila["transacciones"], 2)
    kpis["unidades_vendidas"] = int(por_producto["unidades"].sum())
    kpis["producto_mas_comprado"] = {"nombre": mas_comprado["producto"], "unidades": mas_comprado["unidades"]}
    kpis["producto_mayor_ingreso"] = {"nombre": mayor_ingreso["producto"], "ingresos": round(mayor_ingreso["ingresos"], 2)}
    kpis["registros_analizados"] = fila["registros"]
    return kpis


# Serie para gráfica de barras: unidades e ingresos de cada producto (de mayor a menor ingreso)
def calcular_mas_vendidos():
    tabla = (
        ventas_unidas().filter(pl.col("producto") != "Servicio de armado")
        .group_by("producto").agg(unidades=pl.col("cantidad").sum(), ingresos=pl.col("monto_total").sum())
        .sort("ingresos", descending=True).with_columns(pl.col("ingresos").round(2))
        .collect()
    )
    return a_lista(tabla)


# Serie para gráfica de líneas: ingresos, pérdidas y utilidad de cada día
def calcular_ingresos_por_dia():
    por_dia_producto = (
        ventas_unidas().with_columns(dia=pl.col("fecha").str.slice(0, 10))
        .group_by("dia", "producto").agg(
            unidades=pl.col("cantidad").sum(), ingresos=pl.col("monto_total").sum())
        .collect()
    )
    if por_dia_producto.is_empty():
        return []
    # Cuántas ventas distintas hubo cada día (una venta puede tener varios renglones)
    ventas_por_dia = (
        ventas_unidas().with_columns(dia=pl.col("fecha").str.slice(0, 10))
        .group_by("dia").agg(ventas=pl.col("id_venta").n_unique()).collect()
    )
    tabla = (
        ventas_con_costo(por_dia_producto).group_by("dia").agg(
            ingresos=pl.col("ingresos").sum(), costo=pl.col("costo_total").sum())
        .join(ventas_por_dia, on="dia").sort("dia")
    )
    # Las pérdidas (mermas) son pocas y viven en un CSV chico: ahí sí conviene pandas
    mermas = leer_mermas()
    perdidas = mermas.groupby("dia")["total"].sum() if not mermas.empty else pd.Series(dtype=float)
    tabla = tabla.with_columns(
        perdidas=pl.col("dia").map_elements(lambda d: float(perdidas.get(d, 0)), return_dtype=pl.Float64))
    tabla = tabla.with_columns(utilidad=pl.col("ingresos") - pl.col("costo") - pl.col("perdidas"))
    return a_lista(tabla.drop("costo").with_columns(pl.col(pl.Float64).round(2)))


# Serie para gráfica de pastel: qué categorías dejan más dinero y con qué margen
def calcular_por_categoria():
    por_producto = (
        ventas_unidas().group_by("producto").agg(
            unidades=pl.col("cantidad").sum(), ingresos=pl.col("monto_total").sum())
        .collect()
    )
    if por_producto.is_empty():
        return []
    tabla = (
        ventas_con_costo(por_producto).group_by("categoria").agg(
            unidades=pl.col("unidades").sum(), ingresos=pl.col("ingresos").sum(), costo=pl.col("costo_total").sum())
        .with_columns(utilidad=pl.col("ingresos") - pl.col("costo"))
        .with_columns(margen_pct=pl.col("utilidad") / pl.col("ingresos") * 100)
        .drop("costo").sort("ingresos", descending=True)
        .with_columns(pl.col(pl.Float64).round(2))
    )
    return a_lista(tabla)


# Las mermas son pocas: se leen con pandas (agrega la columna del día)
def leer_mermas():
    if not os.path.exists(RUTA_MERMAS):
        return pd.DataFrame(columns=CAMPOS_MERMAS + ["dia"])
    mermas = pd.read_csv(RUTA_MERMAS, encoding=CODIFICACION)
    mermas["dia"] = mermas["fecha"].str.slice(0, 10)
    return mermas


# Qué productos se pierden más (mermas)
def calcular_perdidas_por_producto():
    mermas = leer_mermas()
    if mermas.empty:
        return []
    tabla = mermas.groupby("producto").agg(unidades=("cantidad", "sum"), perdida=("total", "sum"))
    return tabla.sort_values("perdida", ascending=False).round(2).reset_index().to_dict(orient="records")


# Qué hay que surtir y cuánto pedir (el inventario es chico, por eso se usa pandas):
#   objetivo = el doble del stock mínimo; surtir = cuántas unidades faltan para llegar al objetivo
#   Se pide surtir cuando la cantidad es menor o igual al mínimo
def calcular_surtir():
    inv = pd.DataFrame(leer_productos(), columns=CAMPOS_PRODUCTOS)
    vacio = {"productos_a_surtir": [], "inversion_necesaria": 0, "valor_del_inventario_a_costo": 0,
             "valor_del_inventario_a_precio_de_venta": 0}
    if inv.empty:
        return vacio

    inv["objetivo"] = inv["minimo"] * 2
    inv["surtir"] = (inv["objetivo"] - inv["cantidad"]).clip(lower=0)
    inv["costo_estimado"] = inv["surtir"] * inv["costo"]

    pedido = inv[(inv["cantidad"] <= inv["minimo"]) & (inv["surtir"] > 0)].sort_values("cantidad")
    columnas = ["id", "nombre", "cantidad", "minimo", "surtir", "costo_estimado"]
    return {
        "productos_a_surtir": pedido[columnas].round(2).to_dict(orient="records"),
        "inversion_necesaria": round(float(pedido["costo_estimado"].sum()), 2),
        "valor_del_inventario_a_costo": round(float((inv["cantidad"] * inv["costo"]).sum()), 2),
        "valor_del_inventario_a_precio_de_venta": round(float((inv["cantidad"] * inv["precio"]).sum()), 2),
    }


# Ejecuta una consulta pesada de Polars SIN bloquear a los demás clientes (en otro hilo)
# y dentro del lock, para no leer los archivos justo a la mitad de un corte de caja (ahí saldrían duplicados)
async def consultar(funcion):
    async with lock:
        return await asyncio.to_thread(funcion)


# ====================== CORTE DE CAJA (APScheduler) ======================

# Pasa las ventas de ventas.csv a ventas.parquet y deja ventas.csv solo con encabezados (se llama dentro del lock)
def hacer_corte():
    nuevas = pl.read_csv(RUTA_VENTAS, schema=ESQUEMA_VENTAS)
    if nuevas.is_empty():
        return {"mensaje": "Sin ventas nuevas, no hay nada que cortar", "ventas_archivadas": 0}

    historico = [pl.read_parquet(RUTA_PARQUET)] if os.path.exists(RUTA_PARQUET) else []
    total = pl.concat(historico + [nuevas])
    # Se escribe en un archivo temporal y luego se reemplaza, así nunca queda un parquet a medias
    temporal = RUTA_PARQUET + ".tmp"
    total.write_parquet(temporal)
    os.replace(temporal, RUTA_PARQUET)
    crear_ventas_vacio()
    return {"mensaje": "Corte de caja realizado", "ventas_archivadas": nuevas.height, "registros_en_parquet": total.height}


# Tarea que APScheduler ejecuta sola cada cierto tiempo; la API sigue atendiendo clientes mientras tanto
async def corte_de_caja():
    async with lock:
        resultado = await asyncio.to_thread(hacer_corte)
    print(f"[Corte de caja {datetime.now():%H:%M:%S}] {resultado['mensaje']} ({resultado['ventas_archivadas']})")
    return resultado


# lifespan: lo que pasa al encender y apagar el servidor; aquí arranca y detiene el programador de tareas
@asynccontextmanager
async def lifespan(app: FastAPI):
    if not os.path.exists(RUTA_VENTAS):
        crear_ventas_vacio()
    scheduler = AsyncIOScheduler()
    scheduler.add_job(corte_de_caja, "interval", minutes=CORTE_CADA_MINUTOS, id="corte_de_caja",
                      max_instances=1, coalesce=True)
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="API Curado & Cava", lifespan=lifespan)


# ====================== LIMITADOR DE PETICIONES (middleware) ======================

# Apagado para poder hacer pruebas de carga con Locust; ponlo en True para activarlo (máximo 5 por segundo)
LIMITADOR_ACTIVO = False
LIMITE_PETICIONES = 5
VENTANA_SEGUNDOS = 1
tiempos_peticiones = deque()
candado_limitador = asyncio.Lock()


@app.middleware("http")
async def limitar_peticiones(request, call_next):
    if not LIMITADOR_ACTIVO:
        return await call_next(request)
    async with candado_limitador:
        ahora = time.monotonic()
        while tiempos_peticiones and ahora - tiempos_peticiones[0] >= VENTANA_SEGUNDOS:
            tiempos_peticiones.popleft()
        # Si ya hubo 5 peticiones en el último segundo, responde 429 (Too Many Requests)
        if len(tiempos_peticiones) >= LIMITE_PETICIONES:
            return JSONResponse(
                status_code=429,
                content={"detail": "Demasiadas peticiones, máximo 5 por segundo. Intenta de nuevo en un momento."},
                headers={"Retry-After": "1"},
            )
        tiempos_peticiones.append(ahora)
    return await call_next(request)


# CORS: permite que la página (index.html) le hable a esta API sin que el navegador la bloquee
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


# ====================== MODELOS DE PYDANTIC ======================

# Producto nuevo (si algo no cumple, FastAPI responde 422 solo)
class ProductoNuevo(BaseModel):
    categoria: Literal["carne", "queso", "vino", "acompanamiento", "canasta"]
    nombre: str = Field(min_length=2, description="Nombre del producto")
    unidad: str = "pieza"
    precio: float = Field(gt=0, description="Precio de venta")
    costo: float = Field(ge=0, description="Lo que nos cuesta a nosotros")
    cantidad: int = Field(ge=0)
    minimo: int = Field(default=0, ge=0, description="Stock mínimo antes de tener que surtir")


# Producto perdido: caducado, dañado, etc.
class Merma(BaseModel):
    cantidad: int = Field(ge=1)
    motivo: str = Field(min_length=3)


# Tabla armada por el cliente: tamaño + ids de los productos que eligió
class TablaPersonalizada(BaseModel):
    tamano: Literal["pareja", "seis", "doce"]
    ingredientes: list[int] = Field(min_length=3)


# ====================== FUNCIONES DE APOYO ======================

# Busca un producto por su id en la lista leída del CSV; si no existe responde 404
def buscar(productos, producto_id: int):
    for producto in productos:
        if producto["id"] == producto_id:
            return producto
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"El producto {producto_id} no existe")


# Arma el renglón que se guarda en ventas.csv (precio = lo que se cobró por unidad, con descuento si hay)
def linea_de(producto, cantidad, descuento=0):
    return {
        "producto": producto["nombre"],
        "cantidad": cantidad,
        "precio": round(producto["precio"] * (1 - descuento), 2),
    }


# Cobra: descuenta el stock, reescribe productos.csv y agrega la venta al final de ventas.csv
# productos = lista completa leída del CSV; items = lista de (producto, cantidad) tomados de esa lista
# armado = precio del servicio de armado (solo tablas). Se llama dentro de `async with lock`
def cobrar(productos, items, concepto, armado=None, descuento=0):
    try:
        # Primero se revisa todo el stock para no vender solo la mitad de una tabla
        for producto, cantidad in items:
            if producto["cantidad"] < cantidad:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    f"No hay stock suficiente de {producto['nombre']} "
                    f"(se necesitan {cantidad}, quedan {producto['cantidad']})",
                )

        lineas = []
        for producto, cantidad in items:
            producto["cantidad"] -= cantidad
            lineas.append(linea_de(producto, cantidad, descuento))
        if armado:
            lineas.append({"producto": "Servicio de armado", "cantidad": 1, "precio": armado})

        id_venta = registrar_venta(lineas)
        escribir_productos(productos)
        total = sum(l["cantidad"] * l["precio"] for l in lineas)
        return {
            "mensaje": "Compra realizada",
            "id_venta": id_venta,
            "concepto": concepto,
            "total": round(total, 2),
            "detalle": [
                {"producto": l["producto"], "cantidad": l["cantidad"],
                 "subtotal": round(l["cantidad"] * l["precio"], 2)}
                for l in lineas
            ],
        }
    except HTTPException:
        raise
    except Exception as error:
        # Cualquier error inesperado (por ejemplo, un CSV abierto en Excel) es un 500
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"Error interno: {str(error)}")


# Valida los ingredientes de una tabla y calcula porciones y precio (no cambia nada en los CSV)
def armar_tabla(productos, tamano, ids):
    config = TAMANOS[tamano]
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "Hay ingredientes repetidos")
    if len(ids) > config["max_ingredientes"]:
        raise HTTPException(
            400, f"La {config['nombre'].lower()} lleva máximo {config['max_ingredientes']} ingredientes distintos")

    elegidos = [buscar(productos, i) for i in ids]
    for producto in elegidos:
        if producto["categoria"] not in PESO_CATEGORIA:
            raise HTTPException(
                400, f"{producto['nombre']} no va dentro de la tabla (los vinos y canastas se venden aparte)")

    # Para que la tabla quede equilibrada necesita las tres categorías
    categorias = [p["categoria"] for p in elegidos]
    for categoria, etiqueta in (("carne", "una carne fría"), ("queso", "un queso"), ("acompanamiento", "un acompañamiento")):
        if categoria not in categorias:
            raise HTTPException(400, f"La tabla necesita al menos {etiqueta}")

    porciones = repartir_porciones(config["porciones"], categorias)
    items = list(zip(elegidos, porciones))
    subtotal = sum(p["precio"] * n for p, n in items)
    return items, config, round(subtotal + config["armado"], 2)


# Convierte una tabla armada en el diccionario que se muestra al cliente
def describir_tabla(items, config, precio):
    return {
        "tamano_personas": config["personas"],
        "porciones_totales": config["porciones"],
        "ingredientes": [
            {"id": p["id"], "nombre": p["nombre"], "porciones": n, "subtotal": round(p["precio"] * n, 2)}
            for p, n in items
        ],
        "servicio_de_armado": config["armado"],
        "precio": precio,
        "hay_stock": all(p["cantidad"] >= n for p, n in items),
    }


# Precio de un maridaje con el descuento aplicado
def precio_maridaje(productos, maridaje):
    total = sum(
        linea_de(buscar(productos, i), n, DESCUENTO_MARIDAJE)["precio"] * n
        for i, n in maridaje["productos"].items()
    )
    return round(total, 2)


# ====================== ENDPOINTS: PRODUCTOS (CRUD en productos.csv) ======================

@app.get("/")
async def inicio():
    return {"tienda": NOMBRE_TIENDA, "lema": LEMA, "productos": len(leer_productos()), "tienda_web": "/tienda/"}


# Lista el catálogo leyendo productos.csv (opcional: ?categoria=vino)
@app.get("/productos")
async def get_productos(categoria: str | None = None):
    await asyncio.sleep(LATENCIA)
    productos = leer_productos()
    if categoria:
        return [p for p in productos if p["categoria"] == categoria]
    return productos


@app.get("/productos/{producto_id}")
async def get_producto(producto_id: int):
    return buscar(leer_productos(), producto_id)


# Registra un producto nuevo agregando una fila a productos.csv; responde 201 (Created)
@app.post("/productos", status_code=status.HTTP_201_CREATED)
async def agregar_producto(producto: ProductoNuevo):
    async with lock:
        await asyncio.sleep(LATENCIA)
        productos = leer_productos()
        nuevo = {"id": siguiente_id(productos), **producto.model_dump()}
        nuevo = {campo: nuevo[campo] for campo in CAMPOS_PRODUCTOS}
        productos.append(nuevo)
        escribir_productos(productos)
        return nuevo


# Compra de un producto suelto: POST /productos/3?cantidad=2
# Valida el stock, lo descuenta en productos.csv y registra la venta en ventas.csv
@app.post("/productos/{producto_id}")
async def comprar_producto(producto_id: int, cantidad: int = Query(1, ge=1, le=100)):
    async with lock:  # Punto de control: solo una compra a la vez
        productos = leer_productos()
        producto = buscar(productos, producto_id)
        await asyncio.sleep(LATENCIA)
        return cobrar(productos, [(producto, cantidad)], f"Compra: {producto['nombre']}")


# Elimina un producto: reescribe productos.csv sin ese registro (el historial en ventas.csv se conserva)
@app.delete("/productos/{producto_id}")
async def eliminar_producto(producto_id: int):
    async with lock:
        productos = leer_productos()
        producto = buscar(productos, producto_id)
        await asyncio.sleep(LATENCIA)
        escribir_productos([p for p in productos if p["id"] != producto_id])
        return {"mensaje": "Producto eliminado", "producto": producto["nombre"]}


# Surtir: suma producto al inventario cuando llega mercancía
@app.post("/productos/{producto_id}/surtir")
async def surtir_producto(producto_id: int, cantidad: int = Query(..., ge=1, le=1000)):
    async with lock:
        productos = leer_productos()
        producto = buscar(productos, producto_id)
        producto["cantidad"] += cantidad
        escribir_productos(productos)
        return {"mensaje": "Producto surtido", "producto": producto["nombre"], "cantidad_actual": producto["cantidad"]}


# Merma: producto caducado, dañado o perdido; sale del inventario y cuenta como pérdida
@app.post("/productos/{producto_id}/merma")
async def registrar_merma(producto_id: int, merma: Merma):
    async with lock:
        productos = leer_productos()
        producto = buscar(productos, producto_id)
        if producto["cantidad"] < merma.cantidad:
            raise HTTPException(400, f"Solo quedan {producto['cantidad']} de {producto['nombre']}")
        producto["cantidad"] -= merma.cantidad
        registrar_merma_csv(producto, merma.cantidad, merma.motivo)
        escribir_productos(productos)
        return {"mensaje": "Merma registrada", "producto": producto["nombre"],
                "perdida": round(merma.cantidad * producto["costo"], 2)}


# ====================== ENDPOINTS: TABLAS ======================

# Las tablas que la tienda ya tiene armadas (si falta un ingrediente porque se eliminó, avisa el motivo)
@app.get("/tablas")
async def get_tablas():
    productos = leer_productos()
    respuesta = []
    for codigo, tabla in TABLAS_DEFAULT.items():
        try:
            items, config, precio = armar_tabla(productos, tabla["tamano"], tabla["ingredientes"])
            respuesta.append({"codigo": codigo, "nombre": tabla["nombre"], **describir_tabla(items, config, precio)})
        except HTTPException as error:
            respuesta.append({"codigo": codigo, "nombre": tabla["nombre"], "motivo": error.detail})
    return respuesta


# Muestra cómo quedaría la tabla del cliente y cuánto cuesta, sin comprarla
@app.post("/tablas/personalizada/cotizar")
async def cotizar_tabla(tabla: TablaPersonalizada):
    items, config, precio = armar_tabla(leer_productos(), tabla.tamano, tabla.ingredientes)
    return describir_tabla(items, config, precio)


@app.post("/tablas/personalizada")
async def comprar_tabla_personalizada(tabla: TablaPersonalizada):
    async with lock:
        productos = leer_productos()
        items, config, precio = armar_tabla(productos, tabla.tamano, tabla.ingredientes)
        await asyncio.sleep(LATENCIA)
        return cobrar(productos, items, f"Tabla personalizada para {config['personas']}", armado=config["armado"])


# Compra una de las tablas por defecto: pareja, seis o doce
@app.post("/tablas/{codigo}/comprar")
async def comprar_tabla(codigo: Literal["pareja", "seis", "doce"]):
    async with lock:
        productos = leer_productos()
        tabla = TABLAS_DEFAULT[codigo]
        items, config, precio = armar_tabla(productos, tabla["tamano"], tabla["ingredientes"])
        await asyncio.sleep(LATENCIA)
        return cobrar(productos, items, tabla["nombre"], armado=config["armado"])


# ====================== ENDPOINTS: MARIDAJES ======================

@app.get("/maridajes")
async def get_maridajes():
    productos = leer_productos()
    respuesta = []
    for m in MARIDAJES:
        datos = {"id": m["id"], "nombre": m["nombre"], "tabla_ideal": TABLAS_DEFAULT[m["tabla_ideal"]]["nombre"],
                 "por_que": m["por_que"]}
        try:
            datos["contenido"] = [{"producto": buscar(productos, i)["nombre"], "cantidad": n} for i, n in m["productos"].items()]
            datos["precio"] = precio_maridaje(productos, m)
        except HTTPException as error:
            datos["motivo"] = error.detail
        respuesta.append(datos)
    return respuesta


@app.post("/maridajes/{maridaje_id}/comprar")
async def comprar_maridaje(maridaje_id: int):
    async with lock:
        productos = leer_productos()
        for m in MARIDAJES:
            if m["id"] == maridaje_id:
                items = [(buscar(productos, i), n) for i, n in m["productos"].items()]
                await asyncio.sleep(LATENCIA)
                respuesta = cobrar(productos, items, f"Maridaje: {m['nombre']}", descuento=DESCUENTO_MARIDAJE)
                respuesta["descuento"] = f"{int(DESCUENTO_MARIDAJE * 100)} % por comprar el maridaje completo"
                return respuesta
        raise HTTPException(404, "Ese maridaje no existe")


# ====================== ENDPOINTS: ANALÍTICOS CON POLARS ======================
# Cada GET une ventas.parquet (historial) + ventas.csv (compras recientes) en memoria y responde JSON

# KPIs: producto más comprado, ingresos totales, transacciones y ticket promedio
@app.get("/api/analisis/kpis")
async def analisis_kpis():
    return await consultar(calcular_kpis)


# Serie: unidades e ingresos por producto (gráfica de barras)
@app.get("/api/analisis/mas-vendidos")
async def analisis_mas_vendidos():
    return await consultar(calcular_mas_vendidos)


# Serie: evolución de ingresos por fecha (gráfica de líneas)
@app.get("/api/analisis/ingresos-por-dia")
async def analisis_por_dia():
    return await consultar(calcular_ingresos_por_dia)


# Serie: ingresos por categoría (gráfica de pastel)
@app.get("/api/analisis/categorias")
async def analisis_categorias():
    return await consultar(calcular_por_categoria)


@app.get("/api/analisis/perdidas")
async def analisis_perdidas():
    return calcular_perdidas_por_producto()


# Qué productos hay que surtir y cuánto pedir
@app.get("/api/analisis/surtir")
async def analisis_surtir():
    return calcular_surtir()


# Corte de caja manual (para probarlo sin esperar al programador de tareas)
@app.post("/api/corte-de-caja")
async def corte_manual():
    return await corte_de_caja()


# ====================== PÁGINA WEB ======================

# Sirve la carpeta frontend en http://127.0.0.1:8000/tienda/ (también se puede abrir frontend/index.html directo)
app.mount("/tienda", StaticFiles(directory=os.path.join(CARPETA, "frontend"), html=True), name="tienda")
