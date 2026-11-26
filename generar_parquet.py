### Autora: Laura Leal; genera el historial de millones de ventas simuladas en ventas.parquet (NumPy + Polars)
# Uso: python generar_parquet.py            (1,500,000 registros)
#      python generar_parquet.py 2000000    (otra cantidad)

import csv
import os
import sys
import time

import numpy as np
import polars as pl

CARPETA = os.path.dirname(os.path.abspath(__file__))
RUTA_PRODUCTOS = os.path.join(CARPETA, "productos.csv")
RUTA_PARQUET = os.path.join(CARPETA, "ventas.parquet")
CANTIDAD_REGISTROS = int(sys.argv[1]) if len(sys.argv) > 1 else 1_500_000
DIAS_DE_HISTORIAL = 730

# Mismo esquema que ventas.csv (tipos incluidos)
ESQUEMA_VENTAS = {
    "id_venta": pl.Int64, "fecha": pl.String, "producto": pl.String,
    "precio": pl.Float64, "cantidad": pl.Int64, "monto_total": pl.Float64,
}


# Lee los productos y precios reales de la tienda (productos.csv)
def leer_catalogo():
    with open(RUTA_PRODUCTOS, newline="", encoding="utf-8-sig") as archivo:
        filas = list(csv.DictReader(archivo))
    return [f["nombre"] for f in filas], np.array([float(f["precio"]) for f in filas])


def main():
    inicio = time.time()
    nombres, precios = leer_catalogo()
    n = CANTIDAD_REGISTROS
    azar = np.random.default_rng(seed=42)

    # Unos productos se venden más que otros: cada producto tiene un peso distinto
    pesos = azar.random(len(nombres)) + 0.3
    producto = azar.choice(len(nombres), size=n, p=pesos / pesos.sum())
    # Casi siempre se compra 1 o 2 piezas; pocas veces más
    cantidad = azar.choice([1, 2, 3, 4, 5], size=n, p=[0.55, 0.25, 0.1, 0.06, 0.04])

    # Fechas al azar entre hace DIAS_DE_HISTORIAL días y ayer (ordenadas, para que el id vaya en orden de tiempo)
    hoy = np.datetime64("today", "s")
    primer_segundo = (hoy - np.timedelta64(DIAS_DE_HISTORIAL, "D")).astype(np.int64)
    segundos = np.sort(azar.integers(primer_segundo, hoy.astype(np.int64), size=n))
    fecha = (segundos * 1_000_000).astype("datetime64[us]")

    precio = precios[producto]
    ventas = pl.DataFrame({
        "id_venta": np.arange(1, n + 1, dtype=np.int64),
        "fecha": pl.Series(fecha).dt.strftime("%Y-%m-%dT%H:%M:%S"),
        "producto": pl.Series(nombres).gather(producto),
        "precio": precio,
        "cantidad": cantidad.astype(np.int64),
        "monto_total": np.round(precio * cantidad, 2),
    })
    assert dict(ventas.schema) == ESQUEMA_VENTAS, "El esquema no coincide con ventas.csv"

    ventas.write_parquet(RUTA_PARQUET, compression="zstd")
    mb = os.path.getsize(RUTA_PARQUET) / 1_000_000
    print(f"Listo: {n:,} ventas guardadas en ventas.parquet ({mb:.1f} MB) en {time.time() - inicio:.1f} segundos")


if __name__ == "__main__":
    main()
