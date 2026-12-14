# Procesamiento de imágenes por lotes

Motor de filtros en C++17 con OpenMP, trabajador HTTP en Python y despachador concurrente para procesamiento de lotes en Docker Compose y Google Kubernetes Engine (GKE).

## Integrantes

| Nombre completo | Código | Correo institucional |
|---|---|---|
| Samuel Alvarado Acevedo | 202459469 | samuel.alvarado@correounivalle.edu.co |
| Samuel Agudelo Sosa | 202459419 | agudelo.samuel@correounivalle.edu.co |
| Santiago Arboleda Vargas | 202459463 | santiago.arboleda.vargas@correounivalle.edu.co |
| Juan Manuel Gómez Álvarez | 202459450 | juan.m.gomez.a@correounivalle.edu.co |

El informe completo del proyecto está en [`docs/README.md`](docs/README.md).

## Estructura del repositorio

```text
motor/            motor en C++17 con OpenMP (lectura/escritura PPM/PGM y filtros)
  src/            fuentes del motor y CLI
  tests/          pruebas de corrección y comparador byte a byte
  bench/          arnés de medición, generador de imágenes y graficador
trabajador/       servicio HTTP sobre el motor y Dockerfile multi-etapa
despachador/      cliente concurrente del lote y Dockerfile
mediciones/       tablas CSV de rendimiento del motor y del servicio
deploy/local/     orquestación local con Docker Compose
deploy/nube/      manifiestos de Kubernetes para GKE
docs/             informe técnico (índice y 4 documentos temáticos)
.github/          flujo de CI/CD con GitHub Actions
```

## Compilar y probar el motor

```console
make -C motor clean
make -C motor all
make -C motor test
```

Para ejecutar la cadena del lote (`gris,gaussiano,sobel,otsu`) sobre una imagen PPM:

```console
./motor/motor gris,gaussiano,sobel,otsu motor/tests/datos/entrada.ppm /tmp/salida.pgm
```

Para correr el benchmark de rendimiento sobre una imagen de $4096 \times 4096$:

```console
./motor/generar /tmp/medicion.ppm 4096 4096
cd motor && bash bench/medir.sh /tmp/medicion.ppm gris gaussiano sobel ecualizar otsu cadena
```

## Levantar el servicio local con Docker Compose

1. Generar el lote local de 64 imágenes PPM de $1024 \times 1024$ en `deploy/local/datos/entrada/`:

```console
mkdir -p deploy/local/datos/entrada deploy/local/datos/salida
chmod 777 deploy/local/datos deploy/local/datos/salida
./motor/generar /tmp/base_1024.ppm 1024 1024
for i in $(seq -w 1 64); do cp /tmp/base_1024.ppm "deploy/local/datos/entrada/img_${i}.ppm"; done
```

2. Ejecutar con 1 trabajador o escalado a 4 trabajadores:

```console
TRABAJADORES=1 docker compose -f deploy/local/docker-compose.yml up --build --scale trabajador=1 --abort-on-container-exit
rm -f deploy/local/datos/salida/*.pgm
TRABAJADORES=4 docker compose -f deploy/local/docker-compose.yml up --build --scale trabajador=4 --abort-on-container-exit
```
