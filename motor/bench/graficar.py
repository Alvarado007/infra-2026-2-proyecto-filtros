#!/usr/bin/env python3
"""Lee mediciones/motor.csv, calcula medianas/speedup/eficiencia y genera docs/img/speedup.png."""

import csv
import math
import statistics
import struct
import zlib
from collections import defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
CSV_PATH = RAIZ / "mediciones" / "motor.csv"
PNG_PATH = RAIZ / "docs" / "img" / "speedup.png"

# Fuente bitmap 5x7 para etiquetas y números del gráfico sin dependencias externas.
FONT = {
    " ": [0, 0, 0, 0, 0, 0, 0],
    ".": [0, 0, 0, 0, 0, 12, 12],
    ",": [0, 0, 0, 0, 0, 12, 8],
    "-": [0, 0, 0, 30, 0, 0, 0],
    "=": [0, 0, 30, 0, 30, 0, 0],
    "(": [4, 8, 16, 16, 16, 8, 4],
    ")": [16, 8, 4, 4, 4, 8, 16],
    ":": [0, 12, 12, 0, 12, 12, 0],
    "/": [2, 2, 4, 8, 16, 16, 0],
    "0": [14, 17, 19, 21, 25, 17, 14],
    "1": [4, 12, 4, 4, 4, 4, 14],
    "2": [14, 17, 1, 6, 8, 16, 31],
    "3": [30, 1, 1, 14, 1, 1, 30],
    "4": [2, 6, 10, 18, 31, 2, 2],
    "5": [31, 16, 30, 1, 1, 17, 14],
    "6": [6, 8, 16, 30, 17, 17, 14],
    "7": [31, 1, 2, 4, 8, 8, 8],
    "8": [14, 17, 17, 14, 17, 17, 14],
    "9": [14, 17, 17, 15, 1, 2, 12],
    "A": [14, 17, 17, 31, 17, 17, 17],
    "C": [14, 17, 16, 16, 16, 17, 14],
    "D": [30, 17, 17, 17, 17, 17, 30],
    "E": [31, 16, 16, 30, 16, 16, 31],
    "G": [14, 17, 16, 23, 17, 17, 15],
    "H": [17, 17, 17, 31, 17, 17, 17],
    "I": [14, 4, 4, 4, 4, 4, 14],
    "L": [16, 16, 16, 16, 16, 16, 31],
    "M": [17, 27, 21, 21, 17, 17, 17],
    "N": [17, 25, 21, 19, 17, 17, 17],
    "O": [14, 17, 17, 17, 17, 17, 14],
    "P": [30, 17, 17, 30, 16, 16, 16],
    "R": [30, 17, 17, 30, 20, 18, 17],
    "S": [15, 16, 16, 14, 1, 1, 30],
    "T": [31, 4, 4, 4, 4, 4, 4],
    "U": [17, 17, 17, 17, 17, 17, 14],
    "V": [17, 17, 17, 17, 17, 10, 4],
    "X": [17, 17, 10, 4, 10, 17, 17],
    "a": [0, 0, 14, 1, 15, 17, 15],
    "b": [16, 16, 22, 25, 17, 17, 30],
    "c": [0, 0, 14, 16, 16, 17, 14],
    "d": [1, 1, 13, 19, 17, 17, 15],
    "e": [0, 0, 14, 17, 31, 16, 14],
    "g": [0, 0, 15, 17, 15, 1, 14],
    "h": [16, 16, 22, 25, 17, 17, 17],
    "i": [4, 0, 12, 4, 4, 4, 14],
    "l": [12, 4, 4, 4, 4, 4, 14],
    "m": [0, 0, 26, 21, 21, 17, 17],
    "n": [0, 0, 22, 25, 17, 17, 17],
    "o": [0, 0, 14, 17, 17, 17, 14],
    "p": [0, 0, 30, 17, 30, 16, 16],
    "r": [0, 0, 22, 25, 16, 16, 16],
    "s": [0, 0, 15, 16, 14, 1, 30],
    "t": [8, 8, 28, 8, 8, 9, 6],
    "u": [0, 0, 17, 17, 17, 19, 13],
    "v": [0, 0, 17, 17, 17, 10, 4],
    "x": [0, 0, 17, 10, 4, 10, 17],
}


class Lienzo:
    def __init__(self, ancho, alto, fondo=(255, 255, 255)):
        self.w = ancho
        self.h = alto
        self.buf = bytearray(fondo * (ancho * alto))

    def punto(self, x, y, color, alpha=1.0):
        if not (0 <= x < self.w and 0 <= y < self.h):
            return
        idx = (y * self.w + x) * 3
        if alpha >= 1.0:
            self.buf[idx : idx + 3] = bytes(color)
        else:
            inv = 1.0 - alpha
            self.buf[idx] = int(self.buf[idx] * inv + color[0] * alpha)
            self.buf[idx + 1] = int(self.buf[idx + 1] * inv + color[1] * alpha)
            self.buf[idx + 2] = int(self.buf[idx + 2] * inv + color[2] * alpha)

    def linea(self, x0, y0, x1, y1, color, grosor=2, punteada=False):
        dx = x1 - x0
        dy = y1 - y0
        pasos = max(abs(dx), abs(dy), 1) * 2
        r = grosor / 2.0
        for s in range(pasos + 1):
            if punteada and (s // 14) % 2 == 1:
                continue
            cx = x0 + dx * (s / pasos)
            cy = y0 + dy * (s / pasos)
            for oy in range(-int(math.ceil(r)), int(math.ceil(r)) + 1):
                for ox in range(-int(math.ceil(r)), int(math.ceil(r)) + 1):
                    px, py = int(round(cx + ox)), int(round(cy + oy))
                    dist = math.hypot(px - cx, py - cy)
                    if dist <= r + 0.5:
                        alpha = max(0.0, min(1.0, r + 0.5 - dist))
                        self.punto(px, py, color, alpha)

    def circulo(self, cx, cy, radio, color):
        for oy in range(-radio - 1, radio + 2):
            for ox in range(-radio - 1, radio + 2):
                dist = math.hypot(ox, oy)
                if dist <= radio + 0.5:
                    alpha = max(0.0, min(1.0, radio + 0.5 - dist))
                    self.punto(int(round(cx + ox)), int(round(cy + oy)), color, alpha)

    def texto(self, x, y, cadena, color=(30, 30, 30), escala=2):
        cx = x
        for ch in cadena:
            glyph = FONT.get(ch, FONT[" "])
            for row_idx, row in enumerate(glyph):
                for col in range(5):
                    if (row >> (4 - col)) & 1:
                        for sy in range(escala):
                            for sx in range(escala):
                                self.punto(cx + col * escala + sx, y + row_idx * escala + sy, color)
            cx += 6 * escala

    def guardar_png(self, ruta):
        ruta.parent.mkdir(parents=True, exist_ok=True)
        raw = bytearray()
        stride = self.w * 3
        for y in range(self.h):
            raw.append(0)
            raw.extend(self.buf[y * stride : (y + 1) * stride])

        def chunk(tag, data):
            return (
                struct.pack("!I", len(data))
                + tag
                + data
                + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)
            )

        ihdr = struct.pack("!IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0)
        idat = zlib.compress(bytes(raw), 9)
        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
        ruta.write_bytes(png)


def cargar_medianas():
    datos = defaultdict(list)
    with CSV_PATH.open(newline="") as f:
        for fila in csv.DictReader(f):
            if int(fila["repeticion"]) == 1:
                continue  # descarta primera corrida (caché fría / creación de hilos)
            datos[(fila["filtro"], int(fila["hilos"]))].append(float(fila["milisegundos"]))
    return {k: statistics.median(v) for k, v in datos.items()}


def main():
    medianas = cargar_medianas()
    filtros = ["gris", "gaussiano", "sobel", "ecualizar", "otsu", "cadena"]
    hilos_lista = [1, 2, 4, 8]

    print("Resumen de mediciones (mediana de corridas 2..5):")
    print(f"{'Filtro':<12} {'p':>3} {'T(p) ms':>10} {'S(p)':>8} {'E(p) %':>8}")
    for flt in filtros:
        t1 = medianas[(flt, 1)]
        for p in hilos_lista:
            tp = medianas[(flt, p)]
            sp = t1 / tp
            ep = (sp / p) * 100.0
            print(f"{flt:<12} {p:>3} {tp:>10.3f} {sp:>8.3f} {ep:>7.1f}%")

    # Graficar las 4 curvas solicitadas + recta ideal S(p) = p
    w, h = 920, 620
    m_izq, m_der, m_sup, m_inf = 95, 45, 70, 85
    pw, ph = w - m_izq - m_der, h - m_sup - m_inf
    lienzo = Lienzo(w, h)

    # Cuadrícula
    for s in range(0, 9):
        py = m_sup + ph - int(round((s / 8.0) * ph))
        lienzo.linea(m_izq, py, m_izq + pw, py, (225, 228, 232), grosor=1)
        lienzo.texto(m_izq - 32, py - 7, str(s), (70, 70, 70), escala=2)

    for p in hilos_lista:
        px = m_izq + int(round(((p - 1) / 7.0) * pw))
        lienzo.linea(px, m_sup, px, m_sup + ph, (225, 228, 232), grosor=1)
        lienzo.texto(px - 6, m_sup + ph + 14, str(p), (70, 70, 70), escala=2)

    # Ejes
    lienzo.linea(m_izq, m_sup, m_izq, m_sup + ph, (50, 50, 50), grosor=2)
    lienzo.linea(m_izq, m_sup + ph, m_izq + pw, m_sup + ph, (50, 50, 50), grosor=2)

    # Títulos y etiquetas
    lienzo.texto(190, 22, "Speedup S(p) vs hilos OpenMP (4096x4096)", (20, 20, 20), escala=2)
    lienzo.texto(m_izq + pw // 2 - 90, h - 34, "Hilos (p)", (30, 30, 30), escala=2)
    lienzo.texto(16, m_sup - 26, "S(p)", (30, 30, 30), escala=2)

    def coords(p, s):
        px = m_izq + int(round(((p - 1) / 7.0) * pw))
        py = m_sup + ph - int(round((s / 8.0) * ph))
        return px, py

    # Recta ideal S(p) = p
    x0, y0 = coords(1, 1)
    x1, y1 = coords(8, 8)
    lienzo.linea(x0, y0, x1, y1, (140, 140, 140), grosor=2, punteada=True)

    series = [
        ("gaussiano", "Gaussiano", (220, 53, 69)),
        ("sobel", "Sobel", (13, 110, 253)),
        ("otsu", "Otsu", (25, 135, 84)),
        ("cadena", "Cadena", (111, 66, 193)),
    ]
    for flt, _, color in series:
        t1 = medianas[(flt, 1)]
        pts = [coords(p, t1 / medianas[(flt, p)]) for p in hilos_lista]
        for i in range(len(pts) - 1):
            lienzo.linea(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], color, grosor=3)
        for px, py in pts:
            lienzo.circulo(px, py, 5, color)

    # Leyenda
    lx, ly = m_izq + 24, m_sup + 20
    lienzo.linea(lx, ly + 7, lx + 28, ly + 7, (140, 140, 140), grosor=2, punteada=True)
    lienzo.texto(lx + 38, ly, "Ideal S(p)=p", (50, 50, 50), escala=2)
    for idx, (_, nombre, color) in enumerate(series, start=1):
        yy = ly + idx * 24
        lienzo.linea(lx, yy + 7, lx + 28, yy + 7, color, grosor=3)
        lienzo.circulo(lx + 14, yy + 7, 4, color)
        lienzo.texto(lx + 38, yy, nombre, (30, 30, 30), escala=2)

    lienzo.guardar_png(PNG_PATH)
    print(f"\nGrafica guardada en {PNG_PATH}")


if __name__ == "__main__":
    main()
