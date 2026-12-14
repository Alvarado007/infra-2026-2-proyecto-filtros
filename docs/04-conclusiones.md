# Conclusiones

## Lectura crítica: paralelismo intra-nodo vs escalado horizontal

- **Paralelismo intra-nodo (OpenMP):** funciona muy bien hasta agotar los núcleos físicos reales disponibles y el ancho de banda de memoria. En el procesador de pruebas (6 núcleos físicos / 12 hilos lógicos), pasar de 1 a 4 hilos en la cadena `gris,gaussiano,sobel,otsu` sobre $4096\times 4096$ redujo el tiempo de $663.89\text{ ms}$ a $239.99\text{ ms}$ ($S(4)=2.766$, eficiencia $69.2\%$); sin embargo, subir a 8 hilos solo bajó a $203.80\text{ ms}$ ($E(8)=40.7\%$) porque los hilos adicionales compiten por las mismas unidades de ejecución físicas (SMT) y por el controlador de memoria.
- **Escalado horizontal local vs nube (Docker Compose vs GKE):**
  - En una misma máquina sin cuotas estrictas de CPU (`docker-compose.yml`), 1 solo trabajador atendiendo 8 peticiones concurrentes ya saturó los 6 núcleos físicos ($0.7448\text{ s}$, $85.93\text{ img/s}$), de modo que escalar a 4 trabajadores locales en el mismo host degradó levemente a $0.8066\text{ s}$ ($79.34\text{ img/s}$) por sobrecosto de red y cambio de contexto.
  - En **GKE**, donde cada pod de `trabajador` tiene su límite aislado (`limits.cpu: 1000m`) distribuido sobre 2 nodos `e2-standard-2`, pasar de **1 réplica** ($12.7480\text{ s}$, $5.02\text{ img/s}$) a **3 réplicas** ($6.1297\text{ s}$, $10.44\text{ img/s}$) entregó una aceleración real de **$2.08\times$** en throughput. La diferencia respecto al $3\times$ ideal se debe a la compartición de los 2 nodos (4 vCPU totales menos pods del sistema de GKE), la latencia de red del `Service` `ClusterIP` y las lecturas/escrituras sobre el PVC `standard-rwo`.
- **Cuándo conviene más hilos vs más réplicas:** conviene aumentar `OMP_NUM_THREADS` cuando llegan pocas imágenes muy grandes (p. ej. $4096\times 4096$) y se busca reducir la latencia de cada petición individual; conviene aumentar réplicas con pocos hilos por réplica (`OMP_NUM_THREADS=2`) cuando se procesan lotes de muchas imágenes medianas ($1024\times 1024$) en paralelo, maximizando el throughput agregado del clúster y la tolerancia a fallos.

## Qué se intentó y límites encontrados

1. **Cuello de botella de memoria en Gaussiano separable:** la primera versión paralela reservaba un arreglo intermedio global `inter` de $384\text{ MiB}$ en DRAM (48 veces mayor que L3 de $8\text{ MiB}$), estancando el speedup en $3.01\times$ con 8 hilos. Reemplazarlo por bloques $64\times 64$ con buffer local en caché L1/L2 redujo los fallos de último nivel (`LLd`) en $85.4\%$ y el tiempo en 8 hilos en $29.2\%$.
2. **Contención en reducciones atómicas:** el histograma con `#pragma omp atomic` sobre 8 hilos fue $12.1\times$ más lento que el esquema de histogramas privados por hilo (`72.13 ms` vs `5.97 ms`), demostrando que la sincronización por píxel destruye el escalado paralelo.
3. **Restricción de `perf` en el entorno local:** el parámetro del kernel `perf_event_paranoid=3` impidió leer contadores hardware con `perf stat`, por lo que se utilizó `valgrind --tool=cachegrind --cache-sim=yes` para medir con exactitud los fallos de caché D1 y LLd antes y después de la optimización.
4. **Políticas organizacionales y permisos en GKE:** la restricción `constraints/compute.vmExternalIpAccess` impidió crear nodos con IP pública; fue necesario configurar nodos privados (`--enable-private-nodes`), Private Google Access, Cloud NAT y otorgar explícitamente `roles/artifactregistry.reader` a la cuenta de servicio de los nodos para poder descargar las imágenes.

## Qué se haría distinto con más tiempo

- **Vectorización explícita (AVX2) y reutilización de procesos en el trabajador:** actualmente el trabajador invoca el binario C++ por cada petición (`subprocess.run`). Usar un proceso persistente o librería compartida vía `ctypes`/`cffi` eliminaría el costo de creación de procesos y de apertura del equipo OpenMP en imágenes pequeñas.
- **Pruebas de integración HTTP automáticas en CI:** además de las pruebas byte a byte del motor C++, agregar en GitHub Actions una prueba de humo levantando el contenedor `trabajador` y verificando `/healthz`, `/readyz` y `POST /procesar` antes de publicar las imágenes.
- **Análisis C++ integrado en SonarQube:** exportar reportes de `cppcheck` o `clang-tidy` en CI para cubrir estáticamente tanto C++17 como Python dentro de SonarQube Community Edition.
