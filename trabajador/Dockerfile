# Etapa 1: compilación del motor C++17 con OpenMP
FROM python:3.12-slim AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    g++ \
    make \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY motor/ /build/motor/
RUN make -C /build/motor clean && make -C /build/motor motor

# Etapa 2: imagen final mínima sin herramientas de compilación ni usuario root
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --shell /bin/bash appuser

WORKDIR /app
COPY --from=builder /build/motor/motor /usr/local/bin/motor
COPY trabajador/app.py /app/app.py

RUN chmod 755 /usr/local/bin/motor /app/app.py

USER appuser
EXPOSE 8000

CMD ["python3", "/app/app.py"]
