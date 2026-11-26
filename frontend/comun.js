// Autora: Laura Leal; funciones que usan tanto la tienda (cliente) como el panel de administración

// Si se abre con doble clic (file://) usa la API en el puerto 8000; si se abre desde /tienda/ usa la misma dirección
const API = location.protocol === "file:" ? "http://127.0.0.1:8000" : "";

// ---------- Utilidades ----------

// Muestra un mensaje arriba de la página (verde si salió bien, rojo si hubo error)
function mostrarMensaje(texto, esError) {
  const caja = document.getElementById("mensaje");
  caja.textContent = texto;
  caja.className = esError ? "error" : "ok";
  setTimeout(() => { caja.className = ""; }, 5000);
}

// Hace la petición, avisa si hubo error y regresa los datos (o null si falló)
async function pedir(ruta, opciones) {
  try {
    const respuesta = await fetch(API + ruta, opciones);
    const datos = await respuesta.json();
    if (!respuesta.ok) {
      // FastAPI manda el error en "detail" (texto en 400/404; lista en 422)
      const detalle = typeof datos.detail === "string" ? datos.detail : JSON.stringify(datos.detail);
      mostrarMensaje(detalle, true);
      return null;
    }
    return datos;
  } catch (error) {
    mostrarMensaje("No se pudo conectar con la API. ¿Está corriendo Uvicorn?", true);
    return null;
  }
}

function peso(n) { return "$" + Number(n).toLocaleString("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }

function opcionesPost(cuerpo) {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cuerpo) };
}
