FROM python:3.12-slim

RUN useradd --create-home --uid 10001 --shell /bin/bash appuser \
    && mkdir -p /datos/entrada /datos/salida \
    && chown -R appuser:appuser /datos

WORKDIR /app
COPY despachador/despachador.py /app/despachador.py
RUN chmod 755 /app/despachador.py

USER appuser

CMD ["python3", "/app/despachador.py"]
