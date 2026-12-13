#!/usr/bin/env python3
"""Despachador concurrente de lotes de imágenes hacia el servicio trabajador."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import http.client
import os
from pathlib import Path
import socket
import sys
import threading
import time
from urllib.parse import quote, urlparse

_rr_lock = threading.Lock()
_rr_idx = 0


def _elegir_destino(host: str, puerto: int) -> str:
    """Si DNS devuelve varias IPs (p. ej. Compose --scale), rota en round-robin."""
    global _rr_idx
    try:
        infos = socket.getaddrinfo(host, puerto, socket.AF_INET, socket.SOCK_STREAM)
        ips = sorted({info[4][0] for info in infos})
    except OSError:
        return host
    if len(ips) <= 1:
        return ips[0] if ips else host
    with _rr_lock:
        elegida = ips[_rr_idx % len(ips)]
        _rr_idx += 1
    return elegida


def leer_config():
    """Lee la configuración de ejecución desde variables de entorno."""
    return {
        "url": os.environ.get("URL_TRABAJADOR", "http://trabajador:8000").rstrip("/"),
        "concurrencia": max(1, int(os.environ.get("CONCURRENCIA", "8"))),
        "filtros": os.environ.get("FILTROS", "gris,gaussiano,sobel,otsu"),
        "dir_datos": Path(os.environ.get("DIR_DATOS", "/datos")),
        "entorno": os.environ.get("ENTORNO", "local"),
        "trabajadores": int(os.environ.get("TRABAJADORES", "1")),
        "archivo_csv": os.environ.get("ARCHIVO_CSV", "/datos/servicio.csv"),
    }


def esperar_trabajador(url_base: str, timeout_s: float = 30.0):
    """Espera a que /readyz responda 200 antes de iniciar el cronómetro del lote."""
    analizada = urlparse(url_base)
    host = analizada.hostname or "trabajador"
    puerto = analizada.port or (443 if analizada.scheme == "https" else 80)
    limite = time.perf_counter() + timeout_s
    ultimo_error = "sin respuesta"

    while time.perf_counter() < limite:
        conn = None
        try:
            cls = http.client.HTTPSConnection if analizada.scheme == "https" else http.client.HTTPConnection
            conn = cls(host, puerto, timeout=3.0)
            conn.request("GET", "/readyz", headers={"Connection": "close"})
            resp = conn.getresponse()
            resp.read()
            if resp.status == 200:
                return
            ultimo_error = f"HTTP {resp.status}"
        except OSError as exc:
            ultimo_error = str(exc)
        finally:
            if conn is not None:
                conn.close()
        time.sleep(0.5)

    raise RuntimeError(f"el trabajador no estuvo listo en {timeout_s}s: {ultimo_error}")


def procesar_imagen(ruta_entrada: Path, dir_salida: Path, url_base: str, filtros: str):
    """Envía una imagen PPM en crudo al trabajador y escribe el resultado en salida/."""
    analizada = urlparse(url_base)
    host = analizada.hostname or "trabajador"
    puerto = analizada.port or (443 if analizada.scheme == "https" else 80)
    destino = _elegir_destino(host, puerto)
    ruta_req = f"/procesar?filtros={quote(filtros, safe=',')}"
    datos = ruta_entrada.read_bytes()

    cls = http.client.HTTPSConnection if analizada.scheme == "https" else http.client.HTTPConnection
    # Se abre una conexión nueva por imagen para balancear entre réplicas.
    conn = cls(destino, puerto, timeout=120.0)
    try:
        conn.request(
            "POST",
            ruta_req,
            body=datos,
            headers={
                "Host": f"{host}:{puerto}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(datos)),
                "Connection": "close",
            },
        )
        resp = conn.getresponse()
        cuerpo = resp.read()
        if resp.status != 200:
            detalle = cuerpo.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"{ruta_entrada.name}: HTTP {resp.status} ({detalle})")
        tiempo_motor = resp.getheader("X-Tiempo-Ms", "?")
        hilos = resp.getheader("X-Hilos", "?")
    finally:
        conn.close()

    ext = ".pgm" if cuerpo[:2] == b"P5" else ".ppm"
    ruta_salida = dir_salida / f"{ruta_entrada.stem}{ext}"
    ruta_salida.write_bytes(cuerpo)
    return ruta_entrada.name, tiempo_motor, hilos


def registrar_csv(ruta_csv: Path, entorno: str, trabajadores: int, concurrencia: int,
                  imagenes: int, segundos: float):
    """Agrega una fila de medición al archivo CSV especificado."""
    ruta_csv.parent.mkdir(parents=True, exist_ok=True)
    escribir_encabezado = not ruta_csv.exists() or ruta_csv.stat().st_size == 0
    with ruta_csv.open("a", newline="", encoding="utf-8") as f:
        escritor = csv.writer(f, lineterminator="\n")
        if escribir_encabezado:
            escritor.writerow(["entorno", "trabajadores", "concurrencia", "imagenes", "segundos"])
        escritor.writerow([entorno, trabajadores, concurrencia, imagenes, f"{segundos:.4f}"])


def main():
    cfg = leer_config()
    dir_entrada = cfg["dir_datos"] / "entrada"
    dir_salida = cfg["dir_datos"] / "salida"

    if not dir_entrada.is_dir():
        print(f"error: no existe el directorio de entrada {dir_entrada}", file=sys.stderr)
        return 1

    dir_salida.mkdir(parents=True, exist_ok=True)
    imagenes = sorted(
        p for p in dir_entrada.iterdir()
        if p.is_file() and p.suffix.lower() in {".ppm", ".pgm"}
    )
    if not imagenes:
        print(f"error: no hay imágenes en {dir_entrada}", file=sys.stderr)
        return 1

    esperar_trabajador(cfg["url"])

    inicio = time.perf_counter()
    completadas = 0
    with ThreadPoolExecutor(max_workers=cfg["concurrencia"]) as pool:
        futuros = [
            pool.submit(procesar_imagen, img, dir_salida, cfg["url"], cfg["filtros"])
            for img in imagenes
        ]
        for fut in as_completed(futuros):
            fut.result()
            completadas += 1
    segundos = time.perf_counter() - inicio
    throughput = completadas / segundos if segundos > 0 else 0.0

    if cfg["archivo_csv"]:
        registrar_csv(
            Path(cfg["archivo_csv"]),
            cfg["entorno"],
            cfg["trabajadores"],
            cfg["concurrencia"],
            completadas,
            segundos,
        )

    print(
        f"lote completado: entorno={cfg['entorno']} trabajadores={cfg['trabajadores']} "
        f"concurrencia={cfg['concurrencia']} imagenes={completadas} "
        f"segundos={segundos:.4f} throughput={throughput:.2f} img/s",
        flush=True,
    )
    print(
        f"CSV: {cfg['entorno']},{cfg['trabajadores']},{cfg['concurrencia']},"
        f"{completadas},{segundos:.4f}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
