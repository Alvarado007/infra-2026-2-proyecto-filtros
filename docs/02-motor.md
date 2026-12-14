# El motor: filtros, paralelización y mediciones

## Especificaciones de la máquina de medición

- **Procesador:** AMD Ryzen 5 5500U with Radeon Graphics (`x86_64`, 6 núcleos físicos, 2 hilos por núcleo / 12 CPUs lógicas, frecuencia máxima 4056 MHz).
- **Jerarquía de caché:** L1d `192 KiB` (6 instancias, 32 KiB por núcleo), L1i `192 KiB` (6 instancias), L2 `3 MiB` (6 instancias, 512 KiB por núcleo), L3 `8 MiB` (2 instancias).
- **Memoria RAM:** `22 GiB`.
- **Compilador y banderas:** `g++ (Debian 14.2.0-19) 14.2.0`, compilado con `-std=c++17 -O2 -Wall -Wextra -fopenmp` (sin `-ffast-math` para preservar determinabilidad byte a byte).

## Implementación y estrategia OpenMP

Todos los filtros respetan las convenciones fijas del motor: bordes mediante *clamping* (`recortar`), acumulación en doble precisión (`double`), redondeo al entero más cercano con empates hacia arriba (`redondear`) y contadores enteros exactos (`std::uint64_t`) para histogramas.

1. **Desenfoque gaussiano separable $5\times 5$ (`gaussiano_paralelo`):**
   Utiliza el núcleo binomial $k = \frac{1}{16}[1, 4, 6, 4, 1]$ en dos pasadas (horizontal en `double` sin redondear y vertical con redondeo/saturación al final). Para evitar que el buffer intermedio global de $4096\times 4096\times 3\times 8\text{ B} = 384\text{ MiB}$ sature la memoria principal, se aplica *tiling* 2D en bloques de $64\times 64$ con un buffer intermedio privado por hilo dentro de `#pragma omp parallel` y `#pragma omp for schedule(static)`.
2. **Sobel y magnitud del gradiente (`sobel_paralelo`):**
   Calcula $g_x$ y $g_y$ en un único recorrido de la vecindad $3\times 3$ y produce $\min(255, \text{redondeo}(\sqrt{g_x^2 + g_y^2}))$. Al ser un patrón *stencil* puro sin dependencias entre filas de salida, el ciclo externo por filas (`y`) se reparte con `#pragma omp parallel for schedule(static)` manteniendo el recorrido interno por columnas (`x`) contiguo en memoria (*row-major*).
3. **Histograma, ecualización y umbral de Otsu (`ecualizar_paralelo`, `otsu_paralelo`):**
   - **Histograma:** la versión de producción (`histograma_privado`) asigna un arreglo local en la pila de cada hilo dentro de `#pragma omp parallel` (`#pragma omp for schedule(static) nowait`), evitando *false sharing* y contención, y consolida al final con `#pragma omp critical` sobre 256 entradas. Se implementó también `histograma_atomico` (`#pragma omp atomic` sobre arreglo compartido) para medir el costo de la contención.
   - **Reducción secuencial y Map:** la tabla acumulada de ecualización (`lut_ecualizacion`) y el barrido de los 255 umbrales de Otsu maximizando $\sigma_B^2(t) = \omega_0(t)\omega_1(t)(\mu_0(t) - \mu_1(t))^2$ (`umbral_otsu`) permanecen secuenciales por su tamaño fijo despreciable ($O(256)$). La binarización (`0` si $I(x,y) \le t^*$, `255` en caso contrario) y el mapeo de ecualización se paralelizan como Map con `#pragma omp parallel for schedule(static)`.
   - **Fracción secuencial y Ley de Amdahl:** la fracción secuencial algorítmica de los 255 umbrales es $<0.05\%$; sin embargo, por la Ley de Amdahl:
     $$S(p) = \frac{1}{f_s + \frac{1 - f_s}{p}}$$
     al despejar la fracción secuencial efectiva para `otsu` con $p = 8$ y $S(8) = 3.653$:
     $$f_s = \frac{\frac{1}{S(8)} - \frac{1}{8}}{1 - \frac{1}{8}} = \frac{\frac{1}{3.653} - 0.125}{0.875} \approx 0.170 \; (17.0\%)$$
     Este límite efectivo refleja la región paralela corta ($21.8\text{ ms}$ en 1 hilo), la saturación de ancho de banda de memoria y la compartición de 6 núcleos físicos entre 8 hilos lógicos (SMT).

## Comparaciones de diseño a 1 y varios hilos ($4096\times 4096$)

- **Gaussiano directo 2D ($5\times 5$, 25 multiplicaciones) vs separable (1 hilo):**
  - `gaussiano_directo` (1 hilo): `1877.51 ms`
  - `gaussiano` separable base (1 hilo): `760.87 ms` ($2.47\times$ más rápido)
  - `gaussiano` separable con *tiling* en caché (1 hilo): `547.42 ms` ($3.43\times$ más rápido)
- **Histograma compartido (`#pragma omp atomic`) vs privado por hilo (`otsu`, 1 canal):**
  - `otsu_atomico`: `82.42 ms` (1 hilo), `66.93 ms` (4 hilos), `72.13 ms` (8 hilos — degradado por contención en caché L1).
  - `otsu` (privado): `21.80 ms` (1 hilo), `7.83 ms` (4 hilos), `5.97 ms` (8 hilos — **$12.1\times$ más rápido** con 8 hilos).

## Mediciones de rendimiento, speedup y eficiencia

Siguiendo la metodología (`OMP_DYNAMIC=false`, 5 repeticiones sobre $4096\times 4096$, descartando la primera y tomando la mediana de las 4 restantes; datos completos en [`mediciones/motor.csv`](../mediciones/motor.csv)):

$$S(p) = \frac{T(1)}{T(p)}, \qquad E(p) = \frac{S(p)}{p}$$

| Filtro | $p$ | $T(p)\;(\text{ms})$ | $S(p)$ | $E(p)$ |
|---|---:|---:|---:|---:|
| `gris` | 1 | 49.579 | 1.000 | 100.0% |
| `gris` | 2 | 26.956 | 1.839 | 92.0% |
| `gris` | 4 | 16.823 | 2.947 | 73.7% |
| `gris` | 8 | 15.126 | 3.278 | 41.0% |
| `gaussiano` | 1 | 547.417 | 1.000 | 100.0% |
| `gaussiano` | 2 | 311.849 | 1.755 | 87.8% |
| `gaussiano` | 4 | 196.282 | 2.789 | 69.7% |
| `gaussiano` | 8 | 172.171 | 3.179 | 39.7% |
| `sobel` | 1 | 418.371 | 1.000 | 100.0% |
| `sobel` | 2 | 258.591 | 1.618 | 80.9% |
| `sobel` | 4 | 151.166 | 2.768 | 69.2% |
| `sobel` | 8 | 117.114 | 3.572 | 44.7% |
| `ecualizar` | 1 | 24.908 | 1.000 | 100.0% |
| `ecualizar` | 2 | 12.515 | 1.990 | 99.5% |
| `ecualizar` | 4 | 8.015 | 3.107 | 77.7% |
| `ecualizar` | 8 | 6.719 | 3.707 | 46.3% |
| `otsu` | 1 | 21.800 | 1.000 | 100.0% |
| `otsu` | 2 | 11.713 | 1.861 | 93.1% |
| `otsu` | 4 | 7.829 | 2.784 | 69.6% |
| `otsu` | 8 | 5.968 | 3.653 | 45.7% |
| `cadena` (`gris,gaussiano,sobel,otsu`) | 1 | 663.890 | 1.000 | 100.0% |
| `cadena` (`gris,gaussiano,sobel,otsu`) | 2 | 431.900 | 1.537 | 76.9% |
| `cadena` (`gris,gaussiano,sobel,otsu`) | 4 | 239.985 | 2.766 | 69.2% |
| `cadena` (`gris,gaussiano,sobel,otsu`) | 8 | 203.798 | 3.258 | 40.7% |

![Speedup OpenMP vs hilos](./img/speedup.png)

## Perfilado de caché y optimización de localidad

En la medición inicial, `gaussiano` fue el filtro más lento y el de peor escalado ($T(1)=730.96\text{ ms}$, $T(8)=243.12\text{ ms}$, $S(8)=3.01$, $E(8)=37.6\%$). Dado que `perf_event_paranoid=3` restringe `perf` en este entorno, se perfiló con `valgrind --tool=cachegrind --cache-sim=yes` sobre imagen $2048\times 2048$ (3 canales) antes y después de optimizar.

- **Diagnóstico inicial (`cachegrind` antes):**
  La pasada vertical recorría las 5 filas vecinas completas ($5 \times 48\text{ KiB} = 240\text{ KiB}$ en $2048\times 2048$, $480\text{ KiB}$ en $4096\times 4096$), desbordando la caché L1d (`32 KiB`) en cada fila y produciendo `7,863,815` fallos de lectura L1d solo en `gaussiano_fila_vertical` (97.3% de todos los `D1mr`), además de `5,520,968` fallos de último nivel (`LLd`) por el buffer global de `inter` en DRAM y su inicialización con `memset`.
- **Optimización aplicada:**
  Fusión de las pasadas horizontal y vertical por bloques de $64\times 64$ con un buffer local privado por hilo (`gaussiano_bloque`), manteniendo la ventana de $(64+4)\times 64\times 3\times 8\text{ B} \approx 102\text{ KiB}$ dentro de L2/L1 y eliminando la asignación global de $384\text{ MiB}$.

| Métrica (`cachegrind` $2048\times 2048$ / tiempos $4096\times 4096$) | Antes (buffer global) | Después (*tiling* $64\times 64$ en caché) | Cambio |
|---|---:|---:|---:|
| `I refs` | 2,827,524,607 | 2,205,195,698 | -22.0% |
| `D1 misses` | 11,820,364 (3.0%) | 4,306,783 (1.1%) | **-63.6%** |
| `D1mr` (fallos de lectura L1d) | 8,082,156 (2.3%) | 1,974,973 (0.6%) | **-75.6%** |
| `LLd misses` (tráfico L3/DRAM) | 5,520,968 (1.4%) | 807,404 (0.2%) | **-85.4%** (`6.84x` menos) |
| `gaussiano` $T(1)$ ($4096\times 4096$) | 730.960 ms | 547.417 ms | **-25.1%** |
| `gaussiano` $T(8)$ ($4096\times 4096$) | 243.122 ms | 172.171 ms | **-29.2%** |

## Verificación byte a byte

El conjunto automatizado `make -C motor test` ejecuta `./comparar` entre la salida secuencial (`--secuencial`) y la paralela con `OMP_NUM_THREADS=1` y `OMP_NUM_THREADS=8` sobre imagen $512\times 512$ para `gris`, `caja`, `gaussiano` (1 y 3 canales), `sobel`, `ecualizar`, `otsu` y la cadena completa `gris,gaussiano,sobel,otsu`, verificando 0 bytes de diferencia en todos los casos tras la optimización.
