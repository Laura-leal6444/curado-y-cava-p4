// Autora: Laura Leal; Proyecto 4, panel de administración (inventario, altas y bajas, dashboard con KPIs y gráficas)

// Instancias de Chart.js (se guardan para destruirlas antes de volver a dibujar)
let graficaProductos = null;
let graficaCategorias = null;
let graficaFechas = null;

const COLORES = ["#5b1a2b", "#c9a24d", "#8a6a1f", "#a94b63", "#d9b97a", "#3a0f1b", "#b8860b", "#7a2a3f"];

// Actualiza el inventario y el dashboard
async function refrescarTodo() {
  await Promise.all([cargarInventario(), cargarDashboard()]);
}


// ---------- Inventario (CRUD) ----------

async function cargarInventario() {
  const productos = await pedir("/productos");
  if (!productos) return;
  document.getElementById("tabla-inventario").innerHTML = productos.map(p => `
    <tr class="${p.cantidad <= p.minimo ? "poco" : ""}">
      <td>${p.nombre}</td><td>${p.categoria}</td><td>${peso(p.precio)}</td><td>${peso(p.costo)}</td>
      <td>${p.cantidad}</td><td>${p.minimo}</td>
      <td>
        <button onclick="surtirProducto(${p.id}, '${p.nombre.replace(/'/g, "\\'")}')">Surtir</button>
        <button class="eliminar" onclick="eliminarProducto(${p.id}, '${p.nombre.replace(/'/g, "\\'")}')">Eliminar</button>
      </td>
    </tr>`).join("");
}

// Suma producto al inventario cuando llega mercancía
async function surtirProducto(id, nombre) {
  const cantidad = Number(prompt(`¿Cuántas piezas de "${nombre}" llegaron?`, "10"));
  if (!cantidad) return;
  const datos = await pedir(`/productos/${id}/surtir?cantidad=${cantidad}`, { method: "POST" });
  if (datos) {
    mostrarMensaje(`${datos.producto}: ahora hay ${datos.cantidad_actual}`, false);
    refrescarTodo();
  }
}

async function eliminarProducto(id, nombre) {
  if (!confirm(`¿Eliminar "${nombre}" del catálogo?`)) return;
  const datos = await pedir(`/productos/${id}`, { method: "DELETE" });
  if (datos) {
    mostrarMensaje(`${datos.producto}: eliminado del catálogo`, false);
    refrescarTodo();
  }
}

async function agregarProducto(evento) {
  evento.preventDefault();
  const cuerpo = {
    nombre: document.getElementById("nuevo-nombre").value,
    categoria: document.getElementById("nuevo-categoria").value,
    unidad: document.getElementById("nuevo-unidad").value || "pieza",
    precio: Number(document.getElementById("nuevo-precio").value),
    costo: Number(document.getElementById("nuevo-costo").value),
    cantidad: Number(document.getElementById("nuevo-cantidad").value),
    minimo: Number(document.getElementById("nuevo-minimo").value || 0),
  };
  const datos = await pedir("/productos", opcionesPost(cuerpo));
  if (datos) {
    mostrarMensaje(`${datos.nombre} agregado al catálogo`, false);
    document.getElementById("form-producto").reset();
    refrescarTodo();
  }
}




function dibujar(idCanvas, anterior, configuracion) {
  if (anterior) anterior.destroy();
  return new Chart(document.getElementById(idCanvas), configuracion);
}

function pintarKpis(k) {
  const estrella = k.producto_mas_comprado;
  document.getElementById("kpi-estrella").textContent = estrella ? estrella.nombre : "Sin ventas";
  document.getElementById("kpi-estrella-detalle").textContent = estrella ? `${estrella.unidades.toLocaleString("es-MX")} unidades vendidas` : "";
  document.getElementById("kpi-ingresos").textContent = peso(k.ingresos_totales);
  document.getElementById("kpi-ingresos-detalle").textContent =
    k.producto_mayor_ingreso ? `Más ingresos: ${k.producto_mayor_ingreso.nombre}` : "";
  document.getElementById("kpi-transacciones").textContent = k.total_transacciones.toLocaleString("es-MX");
  document.getElementById("kpi-unidades").textContent =
    `${k.unidades_vendidas.toLocaleString("es-MX")} unidades · ${k.registros_analizados.toLocaleString("es-MX")} registros`;
  document.getElementById("kpi-ticket").textContent = peso(k.ticket_promedio);
}

async function cargarDashboard() {
  const [kpis, porProducto, porDia, porCategoria, surtir] = await Promise.all([
    pedir("/api/analisis/kpis"),
    pedir("/api/analisis/mas-vendidos"),
    pedir("/api/analisis/ingresos-por-dia"),
    pedir("/api/analisis/categorias"),
    pedir("/api/analisis/surtir"),
  ]);

  if (kpis) pintarKpis(kpis);

  // Gráfica de barras: ingresos de los 8 productos que más venden
  if (porProducto) {
    const top = porProducto.slice(0, 8);
    graficaProductos = dibujar("grafica-productos", graficaProductos, {
      type: "bar",
      data: {
        labels: top.map(p => p.producto),
        datasets: [{ label: "Ingresos ($)", data: top.map(p => p.ingresos), backgroundColor: "#5b1a2b" }],
      },
      options: { indexAxis: "y", plugins: { legend: { display: false } } },
    });
  }

  // Gráfica de pastel: ingresos por categoría
  if (porCategoria) {
    graficaCategorias = dibujar("grafica-categorias", graficaCategorias, {
      type: "doughnut",
      data: {
        labels: porCategoria.map(c => c.categoria),
        datasets: [{ data: porCategoria.map(c => c.ingresos), backgroundColor: COLORES }],
      },
    });
  }

  // Gráfica de líneas: ingresos y utilidad por día
  if (porDia) {
    graficaFechas = dibujar("grafica-fechas", graficaFechas, {
      type: "line",
      data: {
        labels: porDia.slice(-60).map(d => d.dia),
        datasets: [
          { label: "Ingresos ($)", data: porDia.slice(-60).map(d => d.ingresos), borderColor: "#5b1a2b", backgroundColor: "rgba(91,26,43,0.12)", fill: true, tension: 0.3 },
          { label: "Utilidad ($)", data: porDia.slice(-60).map(d => d.utilidad), borderColor: "#c9a24d", tension: 0.3 },
        ],
      },
    });
  }

  // Tabla de productos por surtir
  if (surtir) {
    document.getElementById("surtir-resumen").textContent = surtir.productos_a_surtir.length
      ? `Inversión necesaria para surtir: ${peso(surtir.inversion_necesaria)}`
      : "Por ahora no hay productos urgentes por surtir.";
    document.getElementById("tabla-surtir").innerHTML = surtir.productos_a_surtir.map(p => `
      <tr><td>${p.nombre}</td><td>${p.cantidad}</td><td>${p.minimo}</td>
      <td>${p.surtir}</td></tr>`).join("");
  }
}

refrescarTodo();
// El panel se actualiza solo cada 10 segundos para ver las compras de los clientes
setInterval(refrescarTodo, 10000);
