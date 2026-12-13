#!/usr/bin/env python3
"""Servicio HTTP del trabajador que envuelve el binario C++ del motor de filtros."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlparse

PUERTO = int(os.environ.get("PORT", "8000"))
BINARIO_MOTOR = os.environ.get("BINARIO_MOTOR", "/usr/local/bin/motor")
FILTROS_VALIDOS = {"gris", "caja", "gaussiano", "sobel", "ecualizar", "otsu"}
TIPO_TEXTO = "text/plain; charset=utf-8"


def obtener_hilos() -> str:
    """Devuelve el número de hilos configurado para OpenMP."""
    valor = os.environ.get("OMP_NUM_THREADS", "").strip()
    if valor.isdigit() and int(valor) > 0:
        return valor
    return str(os.cpu_count() or 1)


def validar_filtros(cadena: str):
    """Valida la lista separada por comas de filtros solicitados."""
    piezas = [p.strip() for p in cadena.split(",") if p.strip()]
    if not piezas:
        return None, "el parámetro filtros es obligatorio"
    for filtro in piezas:
        if filtro not in FILTROS_VALIDOS:
            return None, f"filtro desconocido: {filtro}"
    return ",".join(piezas), None


class ManejadorTrabajador(BaseHTTPRequestHandler):
    """Manejador HTTP/1.1 multihilo para /healthz, /readyz y /procesar."""

    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Silencia el log por petición para no saturar stdout en cargas altas.
        return

    def _responder(self, codigo: int, cuerpo: bytes, tipo: str, cabeceras=None):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        if cabeceras:
            for clave, valor in cabeceras.items():
                self.send_header(clave, str(valor))
        self.end_headers()
        self.wfile.write(cuerpo)

    def _responder_texto(self, codigo: int, mensaje: str):
        self._responder(codigo, (mensaje + "\n").encode("utf-8"), TIPO_TEXTO)

    def do_GET(self):
        ruta = urlparse(self.path).path
        if ruta == "/healthz":
            self._responder_texto(200, "ok")
            return
        if ruta == "/readyz":
            listo = os.path.isfile(BINARIO_MOTOR) and os.access(BINARIO_MOTOR, os.X_OK)
            if listo:
                self._responder_texto(200, "listo")
            else:
                self._responder_texto(503, "motor no disponible")
            return
        self._responder_texto(404, "ruta no encontrada")

    def do_POST(self):
        analizada = urlparse(self.path)
        if analizada.path != "/procesar":
            self._responder_texto(404, "ruta no encontrada")
            return

        params = parse_qs(analizada.query)
        filtros_raw = params.get("filtros", [""])[0]
        filtros, error_filtros = validar_filtros(filtros_raw)
        if error_filtros:
            self._responder_texto(400, error_filtros)
            return

        try:
            tamano = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._responder_texto(400, "Content-Length invalido")
            return
        if tamano <= 0:
            self._responder_texto(400, "cuerpo vacio")
            return

        datos_entrada = self.rfile.read(tamano)
        hilos = obtener_hilos()

        with tempfile.TemporaryDirectory() as tmpdir:
            ruta_in = os.path.join(tmpdir, "entrada.pnm")
            ruta_out = os.path.join(tmpdir, "salida.pnm")
            with open(ruta_in, "wb") as f_in:
                f_in.write(datos_entrada)

            env = os.environ.copy()
            env["OMP_NUM_THREADS"] = hilos

            inicio = time.perf_counter()
            proc = subprocess.run(
                [BINARIO_MOTOR, filtros, ruta_in, ruta_out],
                env=env,
                capture_output=True,
                check=False,
            )
            tiempo_ms = (time.perf_counter() - inicio) * 1000.0

            if proc.returncode != 0:
                msg = proc.stderr.decode("utf-8", errors="replace").strip() or "error en motor"
                self._responder_texto(400, msg)
                return

            with open(ruta_out, "rb") as f_out:
                datos_salida = f_out.read()

        self._responder(
            200,
            datos_salida,
            "application/octet-stream",
            cabeceras={
                "X-Tiempo-Ms": f"{tiempo_ms:.3f}",
                "X-Hilos": hilos,
            },
        )


def main():
    servidor = ThreadingHTTPServer(("0.0.0.0", PUERTO), ManejadorTrabajador)
    servidor.daemon_threads = True

    def detener(_signum, _frame):
        sys.exit(0)

    signal.signal(signal.SIGTERM, detener)
    signal.signal(signal.SIGINT, detener)
    print(f"trabajador escuchando en 0.0.0.0:{PUERTO} (hilos={obtener_hilos()})", flush=True)
    servidor.serve_forever()


if __name__ == "__main__":
    main()
