// Autora: Laura Leal; Proyecto 4, tienda para el cliente de "Curado & Cava" (catálogo, compras, tablas y maridajes)

// Después de cualquier compra se actualiza lo que ve el cliente (el stock cambia)
async function refrescarTodo() {
  await Promise.all([cargarCatalogo(), cargarTablas(), cargarMaridajes()]);
}

// Muestra el mensaje de una compra y actualiza la página
function compraRealizada(datos) {
  mostrarMensaje(`${datos.concepto}: ${peso(datos.total)} (venta #${datos.id_venta})`, false);
  refrescarTodo();
}


// ---------- Catálogo ----------

async function cargarCatalogo() {
  const productos = await pedir("/productos");
  if (!productos) return;
  document.getElementById("tabla-catalogo").innerHTML = productos.map(p => `
    <tr>
      <td>${p.nombre}</td><td>${p.categoria}</td><td>${peso(p.precio)}</td><td>${p.cantidad}</td>
      <td>
        <button onclick="comprarProducto(${p.id})">Comprar</button>
      </td>
    </tr>`).join("");

  // Casillas del armador de tablas (solo carnes, quesos y acompañamientos); se conserva lo ya marcado
  const marcados = new Set([...document.querySelectorAll("#ingredientes input:checked")].map(c => c.value));
  const grupos = { carne: "Carnes frías", queso: "Quesos", acompanamiento: "Acompañamientos" };
  document.getElementById("ingredientes").innerHTML = Object.entries(grupos).map(([cat, titulo]) => `
    <div class="grupo"><strong>${titulo}</strong><br>` +
    productos.filter(p => p.categoria === cat).map(p =>
      `<label><input type="checkbox" value="${p.id}" ${marcados.has(String(p.id)) ? "checked" : ""}> ${p.nombre} (${peso(p.precio)})</label><br>`).join("") +
    `</div>`).join("");
}

async function comprarProducto(id) {
  const datos = await pedir(`/productos/${id}`, { method: "POST" });
  if (datos) compraRealizada(datos);
}



async function cargarTablas() {
  const tablas = await pedir("/tablas");
  if (!tablas) return;
  document.getElementById("lista-tablas").innerHTML = tablas.map(t => t.motivo ? `
    <div class="tarjeta"><h3>${t.nombre}</h3><p class="aviso">No disponible: ${t.motivo}</p></div>` : `
    <div class="tarjeta">
      <h3>${t.nombre}</h3>
      <p>Para ${t.tamano_personas} personas · ${t.porciones_totales} porciones</p>
      <p>${t.ingredientes.map(i => `${i.nombre} x${i.porciones}`).join(", ")}</p>
      <p class="precio">${peso(t.precio)} ${t.hay_stock ? "" : "(sin stock)"}</p>
      <button onclick="comprarTabla('${t.codigo}')">Comprar</button>
    </div>`).join("");
}

async function comprarTabla(codigo) {
  const datos = await pedir(`/tablas/${codigo}/comprar`, { method: "POST" });
  if (datos) compraRealizada(datos);
}

async function cargarMaridajes() {
  const maridajes = await pedir("/maridajes");
  if (!maridajes) return;
  document.getElementById("lista-maridajes").innerHTML = maridajes.map(m => m.motivo ? `
    <div class="tarjeta"><h3>${m.nombre}</h3><p class="aviso">No disponible: ${m.motivo}</p></div>` : `
    <div class="tarjeta">
      <h3>${m.nombre}</h3>
      <p><em>Ideal con: ${m.tabla_ideal}</em></p>
      <p>${m.contenido.map(c => `${c.producto} x${c.cantidad}`).join(", ")}</p>
      <p>${m.por_que}</p>
      <p class="precio">${peso(m.precio)}</p>
      <button onclick="comprarMaridaje(${m.id})">Comprar</button>
    </div>`).join("");
}

async function comprarMaridaje(id) {
  const datos = await pedir(`/maridajes/${id}/comprar`, { method: "POST" });
  if (datos) compraRealizada(datos);
}

// Lee el tamaño y los ingredientes marcados en la página
function tablaElegida() {
  const ingredientes = [...document.querySelectorAll("#ingredientes input:checked")].map(c => Number(c.value));
  return { tamano: document.getElementById("tamano").value, ingredientes };
}

async function cotizar() {
  const datos = await pedir("/tablas/personalizada/cotizar", opcionesPost(tablaElegida()));
  if (!datos) return;
  document.getElementById("cotizacion").textContent =
    datos.ingredientes.map(i => `${i.nombre}: ${i.porciones} porc. = ${peso(i.subtotal)}`).join("\n") +
    `\nServicio de armado: ${peso(datos.servicio_de_armado)}\nTOTAL: ${peso(datos.precio)}` +
    (datos.hay_stock ? "" : "\n(Falta stock de algún ingrediente)");
}

async function comprarPersonalizada() {
  const datos = await pedir("/tablas/personalizada", opcionesPost(tablaElegida()));
  if (datos) compraRealizada(datos);
}


// ---------- Dashboard (KPIs y gráficas con Chart.js) ----------


refrescarTodo();
