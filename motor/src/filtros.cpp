#include "filtros.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <vector>

Imagen gris_secuencial(const Imagen& e) {
    if (e.canales != 3) throw std::runtime_error("gris espera una imagen de tres canales");
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto);
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            const double v = 0.299 * e.en(x, y, 0) + 0.587 * e.en(x, y, 1) + 0.114 * e.en(x, y, 2);
            s.poner(x, y, 0, redondear(v));
        }
    }
    return s;
}

Imagen gris_paralelo(const Imagen& e) {
    if (e.canales != 3) throw std::runtime_error("gris espera una imagen de tres canales");
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto);
    // Cada fila es independiente de las demás: no hay nada que compartir
    // entre hilos ni dependencias entre iteraciones.
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            const double v = 0.299 * e.en(x, y, 0) + 0.587 * e.en(x, y, 1) + 0.114 * e.en(x, y, 2);
            s.poner(x, y, 0, redondear(v));
        }
    }
    return s;
}

namespace {

constexpr double KERNEL_GAUSS[5] = {1.0, 4.0, 6.0, 4.0, 1.0};

// El promedio de la vecindad de 3x3 de un canal, con las coordenadas
// recortadas al rectángulo de la imagen.
double promedio_vecindad(const Imagen& e, int x, int y, int c) {
    double suma = 0.0;
    for (int j = -1; j <= 1; ++j) {
        const int fila = recortar(y + j, e.alto);
        for (int i = -1; i <= 1; ++i) {
            suma += e.en(recortar(x + i, e.ancho), fila, c);
        }
    }
    return suma / 9.0;
}

// Calcula la magnitud del gradiente de Sobel en un único recorrido 3x3.
unsigned char sobel_pixel(const Imagen& e, int x, int y) {
    constexpr int kx[3][3] = {{-1, 0, 1}, {-2, 0, 2}, {-1, 0, 1}};
    constexpr int ky[3][3] = {{-1, -2, -1}, {0, 0, 0}, {1, 2, 1}};
    double gx = 0.0;
    double gy = 0.0;
    for (int j = -1; j <= 1; ++j) {
        const int fila = recortar(y + j, e.alto);
        for (int i = -1; i <= 1; ++i) {
            const double p = static_cast<double>(e.en(recortar(x + i, e.ancho), fila, 0));
            gx += kx[j + 1][i + 1] * p;
            gy += ky[j + 1][i + 1] * p;
        }
    }
    return redondear(std::sqrt(gx * gx + gy * gy));
}

// Procesa un bloque [by, y_end) x [bx, x_end) manteniendo el buffer intermedio en caché L1/L2.
void gaussiano_bloque(const Imagen& e, Imagen& s, int by, int y_end, int bx, int x_end,
                      std::vector<double>& inter) {
    const int alto_bloque = y_end - by;
    const int ancho_bloque = x_end - bx;
    const int filas_inter = alto_bloque + 4;
    const int canales = e.canales;
    inter.resize(static_cast<std::size_t>(filas_inter) * ancho_bloque * canales);

    // Pasada horizontal sobre las filas del bloque más el halo superior/inferior de 2 píxeles.
    for (int ly = 0; ly < filas_inter; ++ly) {
        const int src_y = recortar(by - 2 + ly, e.alto);
        double* dst_fila = &inter[static_cast<std::size_t>(ly) * ancho_bloque * canales];
        for (int lx = 0; lx < ancho_bloque; ++lx) {
            const int x = bx + lx;
            for (int c = 0; c < canales; ++c) {
                double suma = 0.0;
                for (int i = -2; i <= 2; ++i) {
                    suma += KERNEL_GAUSS[i + 2] * e.en(recortar(x + i, e.ancho), src_y, c);
                }
                dst_fila[static_cast<std::size_t>(lx) * canales + c] = suma / 16.0;
            }
        }
    }

    // Pasada vertical leyendo únicamente el buffer local caliente en caché.
    for (int y = by; y < y_end; ++y) {
        const int ly_base = y - by;
        for (int lx = 0; lx < ancho_bloque; ++lx) {
            const int x = bx + lx;
            for (int c = 0; c < canales; ++c) {
                double suma = 0.0;
                for (int j = 0; j < 5; ++j) {
                    const std::size_t idx =
                        (static_cast<std::size_t>(ly_base + j) * ancho_bloque + lx) * canales + c;
                    suma += KERNEL_GAUSS[j] * inter[idx];
                }
                s.poner(x, y, c, redondear(suma / 16.0));
            }
        }
    }
}

// Construye el histograma de frecuencias exacto de forma secuencial.
std::array<std::uint64_t, 256> histograma_secuencial(const Imagen& e) {
    std::array<std::uint64_t, 256> hist{};
    for (unsigned char v : e.datos) {
        ++hist[v];
    }
    return hist;
}

// Versión ingenua con acumulador compartido y atomic (para comparación).
std::array<std::uint64_t, 256> histograma_atomico(const Imagen& e) {
    std::array<std::uint64_t, 256> hist{};
    const std::ptrdiff_t n = static_cast<std::ptrdiff_t>(e.datos.size());
    #pragma omp parallel for schedule(static)
    for (std::ptrdiff_t i = 0; i < n; ++i) {
        const unsigned char v = e.datos[i];
        #pragma omp atomic
        ++hist[v];
    }
    return hist;
}

// Versión de producción con histogramas privados por hilo y reducción final.
std::array<std::uint64_t, 256> histograma_privado(const Imagen& e) {
    std::array<std::uint64_t, 256> hist{};
    const std::ptrdiff_t n = static_cast<std::ptrdiff_t>(e.datos.size());
    #pragma omp parallel
    {
        std::array<std::uint64_t, 256> local{};
        #pragma omp for schedule(static) nowait
        for (std::ptrdiff_t i = 0; i < n; ++i) {
            ++local[e.datos[i]];
        }
        #pragma omp critical
        {
            for (int v = 0; v < 256; ++v) {
                hist[v] += local[v];
            }
        }
    }
    return hist;
}

// Encuentra el umbral óptimo de Otsu maximizando la varianza entre clases.
int umbral_otsu(const std::array<std::uint64_t, 256>& hist, std::uint64_t total) {
    double suma_total = 0.0;
    for (int v = 0; v < 256; ++v) {
        suma_total += static_cast<double>(v) * static_cast<double>(hist[v]);
    }
    std::uint64_t w0 = 0;
    double suma0 = 0.0;
    double max_var = -1.0;
    int mejor_t = 0;
    for (int t = 0; t < 255; ++t) {
        w0 += hist[t];
        if (w0 == 0) continue;
        const std::uint64_t w1 = total - w0;
        if (w1 == 0) break;
        suma0 += static_cast<double>(t) * static_cast<double>(hist[t]);
        const double m0 = suma0 / static_cast<double>(w0);
        const double m1 = (suma_total - suma0) / static_cast<double>(w1);
        const double p0 = static_cast<double>(w0) / static_cast<double>(total);
        const double p1 = static_cast<double>(w1) / static_cast<double>(total);
        const double diff = m0 - m1;
        const double var = p0 * p1 * diff * diff;
        if (var > max_var) {
            max_var = var;
            mejor_t = t;
        }
    }
    return mejor_t;
}

// Aplica binarización por umbral de Otsu (secuencial o paralela en el Map).
Imagen binarizar_otsu(const Imagen& e, const std::array<std::uint64_t, 256>& hist, bool paralelo) {
    const std::uint64_t total = static_cast<std::uint64_t>(e.ancho) * e.alto;
    const int umbral = umbral_otsu(hist, total);
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(e.datos.size());
    const std::ptrdiff_t n = static_cast<std::ptrdiff_t>(e.datos.size());
    if (paralelo) {
        #pragma omp parallel for schedule(static)
        for (std::ptrdiff_t i = 0; i < n; ++i) {
            s.datos[i] = (e.datos[i] <= umbral) ? 0 : 255;
        }
    } else {
        for (std::ptrdiff_t i = 0; i < n; ++i) {
            s.datos[i] = (e.datos[i] <= umbral) ? 0 : 255;
        }
    }
    return s;
}

// Construye la tabla de mapeo para ecualización de histograma.
std::array<unsigned char, 256> lut_ecualizacion(const std::array<std::uint64_t, 256>& hist,
                                                std::uint64_t total) {
    std::array<std::uint64_t, 256> cdf{};
    std::uint64_t acum = 0;
    std::uint64_t c_min = 0;
    for (int v = 0; v < 256; ++v) {
        acum += hist[v];
        cdf[v] = acum;
        if (c_min == 0 && acum > 0) c_min = acum;
    }
    std::array<unsigned char, 256> lut{};
    if (total == c_min) {
        for (int v = 0; v < 256; ++v) lut[v] = static_cast<unsigned char>(v);
        return lut;
    }
    const double denom = static_cast<double>(total - c_min);
    for (int v = 0; v < 256; ++v) {
        if (cdf[v] < c_min) {
            lut[v] = 0;
        } else {
            lut[v] = redondear(static_cast<double>(cdf[v] - c_min) / denom * 255.0);
        }
    }
    return lut;
}

}  // namespace

Imagen caja_secuencial(const Imagen& e) {
    Imagen s = e;
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                s.poner(x, y, c, redondear(promedio_vecindad(e, x, y, c)));
            }
        }
    }
    return s;
}

Imagen caja_paralelo(const Imagen& e) {
    Imagen s = e;
    // El ciclo externo recorre filas y el interno columnas, que es el orden
    // en que la imagen está en memoria. Repartir por filas deja a cada hilo
    // con una banda contigua.
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                s.poner(x, y, c, redondear(promedio_vecindad(e, x, y, c)));
            }
        }
    }
    return s;
}

Imagen gaussiano_secuencial(const Imagen& e) {
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = e.canales;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto * e.canales);
    constexpr int TILE_Y = 64;
    constexpr int TILE_X = 64;
    std::vector<double> inter;
    for (int by = 0; by < e.alto; by += TILE_Y) {
        const int y_end = std::min(by + TILE_Y, e.alto);
        for (int bx = 0; bx < e.ancho; bx += TILE_X) {
            const int x_end = std::min(bx + TILE_X, e.ancho);
            gaussiano_bloque(e, s, by, y_end, bx, x_end, inter);
        }
    }
    return s;
}

Imagen gaussiano_directo_secuencial(const Imagen& e) {
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = e.canales;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto * e.canales);
    // Convolución 2D directa (25 multiplicaciones por píxel y canal).
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            for (int c = 0; c < e.canales; ++c) {
                double suma = 0.0;
                for (int j = -2; j <= 2; ++j) {
                    const int fy = recortar(y + j, e.alto);
                    for (int i = -2; i <= 2; ++i) {
                        const double w = KERNEL_GAUSS[j + 2] * KERNEL_GAUSS[i + 2];
                        suma += w * e.en(recortar(x + i, e.ancho), fy, c);
                    }
                }
                s.poner(x, y, c, redondear(suma / 256.0));
            }
        }
    }
    return s;
}

Imagen gaussiano_paralelo(const Imagen& e) {
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = e.canales;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto * e.canales);
    // Tiling 64x64 con buffer intermedio privado por hilo: elimina el buffer global
    // de 384 MB en DRAM y mantiene las pasadas horizontal y vertical en caché L1/L2.
    constexpr int TILE_Y = 64;
    constexpr int TILE_X = 64;
    #pragma omp parallel
    {
        std::vector<double> inter;
        #pragma omp for schedule(static)
        for (int by = 0; by < e.alto; by += TILE_Y) {
            const int y_end = std::min(by + TILE_Y, e.alto);
            for (int bx = 0; bx < e.ancho; bx += TILE_X) {
                const int x_end = std::min(bx + TILE_X, e.ancho);
                gaussiano_bloque(e, s, by, y_end, bx, x_end, inter);
            }
        }
    }
    return s;
}

Imagen sobel_secuencial(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("sobel espera una imagen de un canal");
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto);
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            s.poner(x, y, 0, sobel_pixel(e, x, y));
        }
    }
    return s;
}

Imagen sobel_paralelo(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("sobel espera una imagen de un canal");
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(static_cast<std::size_t>(e.ancho) * e.alto);
    #pragma omp parallel for schedule(static)
    for (int y = 0; y < e.alto; ++y) {
        for (int x = 0; x < e.ancho; ++x) {
            s.poner(x, y, 0, sobel_pixel(e, x, y));
        }
    }
    return s;
}

Imagen ecualizar_secuencial(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("ecualizar espera una imagen de un canal");
    const std::uint64_t total = static_cast<std::uint64_t>(e.ancho) * e.alto;
    const auto lut = lut_ecualizacion(histograma_secuencial(e), total);
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(e.datos.size());
    for (std::size_t i = 0; i < e.datos.size(); ++i) {
        s.datos[i] = lut[e.datos[i]];
    }
    return s;
}

Imagen ecualizar_paralelo(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("ecualizar espera una imagen de un canal");
    const std::uint64_t total = static_cast<std::uint64_t>(e.ancho) * e.alto;
    const auto lut = lut_ecualizacion(histograma_privado(e), total);
    Imagen s;
    s.ancho = e.ancho;
    s.alto = e.alto;
    s.canales = 1;
    s.datos.resize(e.datos.size());
    const std::ptrdiff_t n = static_cast<std::ptrdiff_t>(e.datos.size());
    #pragma omp parallel for schedule(static)
    for (std::ptrdiff_t i = 0; i < n; ++i) {
        s.datos[i] = lut[e.datos[i]];
    }
    return s;
}

Imagen otsu_secuencial(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("otsu espera una imagen de un canal");
    return binarizar_otsu(e, histograma_secuencial(e), false);
}

Imagen otsu_paralelo(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("otsu espera una imagen de un canal");
    return binarizar_otsu(e, histograma_privado(e), true);
}

Imagen otsu_atomico(const Imagen& e) {
    if (e.canales != 1) throw std::runtime_error("otsu espera una imagen de un canal");
    return binarizar_otsu(e, histograma_atomico(e), true);
}
