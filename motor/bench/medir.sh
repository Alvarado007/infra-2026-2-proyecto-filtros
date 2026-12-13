#!/usr/bin/env bash
# Corre el arnés para 1, 2, 4 y 8 hilos sobre la imagen de medición y deja
# la tabla en mediciones/motor.csv.
#
#   bash bench/medir.sh imagen.ppm gris caja
set -euo pipefail

if [ $# -lt 2 ]; then
    echo "uso: bash bench/medir.sh <imagen.ppm> <filtro> [filtro...]" >&2
    exit 2
fi

imagen="$1"
shift
salida="../mediciones/motor.csv"
repeticiones=5

export OMP_DYNAMIC=false
gris_tmp=$(mktemp --suffix=.pgm)
trap 'rm -f "$gris_tmp"' EXIT
./motor gris "$imagen" "$gris_tmp"

echo "filtro,hilos,repeticion,milisegundos" > "$salida"
for filtro in "$@"; do
    entrada="$imagen"
    if [ "$filtro" = "sobel" ] || [ "$filtro" = "otsu" ] || [ "$filtro" = "otsu_atomico" ] || [ "$filtro" = "ecualizar" ]; then
        entrada="$gris_tmp"
    fi
    for hilos in 1 2 4 8; do
        OMP_NUM_THREADS="$hilos" ./arnes "$filtro" "$entrada" "$repeticiones" >> "$salida"
    done
done

echo "escrito $salida con $(( $(wc -l < "$salida") - 1 )) filas"
