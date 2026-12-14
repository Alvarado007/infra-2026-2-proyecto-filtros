# Arquitectura del servicio

El sistema desacopla el cómputo intensivo en C++/OpenMP del almacenamiento de archivos y la distribución concurrente del lote mediante tres componentes con responsabilidades separadas.

## Componentes

1. **Almacenamiento del lote (`/datos`):**
   Contiene los subdirectorios `entrada/` (imágenes PPM de entrada) y `salida/` (imágenes PGM procesadas) además del registro `servicio.csv`. En local corresponde a un *bind mount* (`./datos:/datos`) y en Kubernetes a un `PersistentVolumeClaim` (`ReadWriteOnce`, 5 GiB). **Solo el despachador monta este volumen**; los trabajadores no tienen acceso al sistema de archivos compartido.
2. **Despachador (`despachador/despachador.py`):**
   Cliente HTTP concurrente en Python 3 (`ThreadPoolExecutor` con `CONCURRENCIA=8` por defecto). Antes de iniciar el cronómetro, consulta `GET /readyz` hasta que el servicio esté listo; luego lee cada imagen de `entrada/`, la envía en crudo por HTTP (`POST /procesar`) abriendo una conexión TCP nueva por imagen (con rotación *round-robin* cuando DNS devuelve múltiples IPs en Docker Compose y balanceo `ClusterIP` en Kubernetes) y escribe la respuesta en `salida/`.
3. **Trabajador (`trabajador/app.py` + binario `/usr/local/bin/motor`):**
   Servicio HTTP/1.1 multihilo (`ThreadingHTTPServer` en `0.0.0.0:8000`) sin estado (*stateless*). Valida los parámetros de la cadena de filtros, materializa temporalmente el cuerpo recibido en un directorio privado temporal, invoca el binario C++ compilado con `-fopenmp` respetando `OMP_NUM_THREADS` y devuelve los bytes resultantes junto con `X-Tiempo-Ms` y `X-Hilos`.

## Flujo del sistema

```mermaid
flowchart LR
    PVC["Almacenamiento (/datos: entrada/ y salida/)"]
    DISP["Despachador Python (ThreadPoolExecutor)"]
    SVC["DNS Compose / Service ClusterIP (:8000)"]
    W1["Trabajador 1 (HTTP + motor OpenMP)"]
    W2["Trabajador 2 (HTTP + motor OpenMP)"]
    W3["Trabajador N (HTTP + motor OpenMP)"]

    PVC -->|"Lee PPM en crudo"| DISP
    DISP -->|"POST /procesar?filtros=... (application/octet-stream)"| SVC
    SVC --> W1
    SVC --> W2
    SVC --> W3
    W1 -->|"200 OK (PGM crudo + X-Tiempo-Ms, X-Hilos)"| DISP
    W2 -->|"200 OK"| DISP
    W3 -->|"200 OK"| DISP
    DISP -->|"Escribe PGM y servicio.csv"| PVC
```

## Contrato HTTP del trabajador

| Ruta | Método | Descripción | Códigos de respuesta |
|---|---|---|---|
| `/healthz` | `GET` | Sonda de vida (*liveness*): confirma que el servidor HTTP responde. | `200 OK` |
| `/readyz` | `GET` | Sonda de disponibilidad (*readiness*): verifica que `/usr/local/bin/motor` exista y sea ejecutable. | `200 OK`, `503 Service Unavailable` |
| `/procesar?filtros=...` | `POST` | Recibe bytes PPM/PGM crudos (`Content-Type: application/octet-stream`), valida filtros conocidos (`gris`, `caja`, `gaussiano`, `sobel`, `ecualizar`, `otsu`) y compatibilidad de canales en cadena, ejecuta el motor y responde con los bytes resultantes, `X-Tiempo-Ms` y `X-Hilos`. | `200 OK`, `400 Bad Request` |

## Decisiones de diseño

- **Imágenes en crudo (`application/octet-stream`) frente a Base64:**
  Codificar un PPM binario de $1024\times 1024$ ($\approx 3.0\text{ MiB}$) en Base64 incrementa el tamaño del payload en un $\approx 33\%$ ($\approx 4.0\text{ MiB}$) y agrega sobrecosto de CPU en Python para codificar/decodificar cada petición. Enviar bytes PNM crudos evita copias innecesarias y mantiene el tráfico de red mínimo.
- **Concurrencia I/O-bound en Python con `ThreadPoolExecutor`:**
  El despachador pasa la mayor parte del tiempo esperando respuestas HTTP de red; `http.client` libera el GIL durante las operaciones de socket, por lo que 8 hilos en `ThreadPoolExecutor` mantienen 8 peticiones en vuelo simultáneamente sin sobrecosto de procesos adicionales.
- **Almacenamiento exclusivo en el despachador:**
  Montar el volumen únicamente en el despachador mantiene a los trabajadores completamente *stateless*, permite escalar réplicas horizontalmente en Kubernetes sin conflictos de bloqueo de un `PersistentVolumeClaim` en modo `ReadWriteOnce` y evita depender de almacenamiento compartido en red (como NFS/Filestore).
