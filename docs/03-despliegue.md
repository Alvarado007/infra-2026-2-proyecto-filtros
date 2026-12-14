# Despliegue, calidad de código y automatización

## Contenedores y despliegue local

- **Trabajador ([`trabajador/Dockerfile`](../trabajador/Dockerfile)):** construcción multi-etapa con imagen base fija `python:3.12-slim`. La etapa `builder` instala `g++` y `make` y compila `/build/motor/motor` con `-std=c++17 -O2 -Wall -Wextra -fopenmp`; la imagen final instala únicamente `libgomp1`, copia el binario compilado y `app.py`, crea el usuario no privilegiado `appuser` (`UID 10001`) y arranca con forma `exec` (`CMD ["python3", "/app/app.py"]`) para recibir `SIGTERM` correctamente.
- **Despachador ([`despachador/Dockerfile`](../despachador/Dockerfile)):** imagen base fija `python:3.12-slim`, precrea `/datos/{entrada,salida}`, corre como `appuser` (`UID 10001`) y usa `CMD ["python3", "/app/despachador.py"]`.
- **Orquestación local ([`deploy/local/docker-compose.yml`](../deploy/local/docker-compose.yml)):** define `trabajador` (`OMP_NUM_THREADS=2`, `healthcheck` HTTP sobre `/readyz`) y `despachador` (`CONCURRENCIA=8`, `depends_on: condition: service_healthy`, volumen `./datos:/datos` montado únicamente en el despachador).

## Manifiestos de Kubernetes en `deploy/nube/`

| Manifiesto | Recurso | Propósito y justificación |
|---|---|---|
| [`01-configmap.yaml`](../deploy/nube/01-configmap.yaml) | `ConfigMap` | Centraliza `OMP_NUM_THREADS=2`, `FILTROS`, `CONCURRENCIA=8`, `URL_TRABAJADOR`, `DIR_DATOS` y `ENTORNO=gke`. |
| [`02-pvc.yaml`](../deploy/nube/02-pvc.yaml) | `PersistentVolumeClaim` | Reserva `5Gi` (`ReadWriteOnce`) para almacenar `entrada/`, `salida/` y `servicio.csv` del lote en GKE. |
| [`03-trabajador-deployment.yaml`](../deploy/nube/03-trabajador-deployment.yaml) | `Deployment` | Despliega 3 réplicas no root (`UID 10001`) con `livenessProbe` (`/healthz`), `readinessProbe` (`/readyz`), `requests: {cpu: 500m, memory: 256Mi}` y `limits: {cpu: 1000m, memory: 512Mi}`. Las cuotas permiten programar 3 réplicas sobre 2 nodos `e2-standard-2` (2 vCPU / 8 GiB RAM cada uno) evitando saturación de memoria al ejecutar peticiones concurrentes con 2 hilos OpenMP. |
| [`04-trabajador-service.yaml`](../deploy/nube/04-trabajador-service.yaml) | `ClusterIP` | Expone `trabajador:8000` dentro del clúster para balanceo automático vía `kube-proxy`. |
| [`05-despachador-job.yaml`](../deploy/nube/05-despachador-job.yaml) | `Job` | Ejecuta el lote único (`restartPolicy: Never`) con `fsGroup: 10001` montando el PVC en `/datos`, `requests: {cpu: 250m, memory: 256Mi}` y `limits: {cpu: 1000m, memory: 512Mi}`. |

## Automatización CI/CD en GitHub Actions

El flujo [`.github/workflows/desplegar.yml`](../.github/workflows/desplegar.yml) se dispara en `push` y `pull_request` hacia `main` con permisos `contents: read` e `id-token: write`:
1. **`ci-motor`:** instala `g++` y `make`, compila el motor con `-Wall -Wextra` y ejecuta `make -C motor test` (pruebas unitarias y comparación byte a byte con 1 y 8 hilos).
2. **`cd-desplegar`:** en `push` a `main` (con `vars.GKE_CLUSTER` definido), se autentica en Google Cloud mediante `google-github-actions/auth@v2` usando Workload Identity Federation (`secrets.WIF_PROVIDER` y `secrets.GCP_SA`), configura Docker para Artifact Registry, construye y publica `trabajador` y `despachador` con etiqueta inmutable `${{ github.sha }}`, obtiene credenciales del clúster GKE, aplica `deploy/nube/`, ejecuta `kubectl set image deployment/trabajador` y verifica `kubectl rollout status deployment/trabajador --timeout=300s`.
3. **Adaptación a políticas organizacionales en GKE:** dado que el proyecto universitario aplica la restricción `constraints/compute.vmExternalIpAccess`, el clúster se desplegó con nodos privados (`--enable-private-nodes` e IP alias) manteniendo el endpoint público del plano de control para GitHub Actions, junto con Private Google Access, Cloud NAT y el rol `roles/artifactregistry.reader` para la cuenta de servicio de los nodos.

## Análisis estático con SonarQube

Configurado en [`sonar-project.properties`](../sonar-project.properties) (`sonar.sources=motor/src,trabajador,despachador`, `sonar.exclusions=**/tests/**,**/bench/**`) y ejecutado localmente con `sonarqube:lts-community` (9.9.8) y `sonarsource/sonar-scanner-cli`.

### Hallazgos reales corregidos (antes y después)

1. **Code Smell `CRITICAL` (`python:S1192`) en `trabajador/app.py`:**
   - *Antes:* literal `"text/plain; charset=utf-8"` duplicado 9 veces (`code_smells=1`, deuda `18min`).
   - *Corrección:* se definió la constante `TIPO_TEXTO` y el método auxiliar `_responder_texto(codigo, mensaje)`.
   - *Después:* `code_smells=0` (0 issues abiertos).
2. **Security Hotspot (`python:S5443`) en `trabajador/app.py`:**
   - *Antes:* uso explícito de `tempfile.TemporaryDirectory(dir="/tmp")` sobre directorio escribible públicamente (`security_hotspots=2`).
   - *Corrección:* reemplazo por `tempfile.TemporaryDirectory()` (usa `TMPDIR` y crea directorio con permisos `0700`).
   - *Después:* `security_hotspots` bajó a `1` (el restante, `python:S5332`, corresponde al uso interno de `http://trabajador:8000` dentro de la red privada del servicio).

## Medición de throughput (lote de 64 imágenes $1024\times 1024$, `CONCURRENCIA=8`)

| Entorno | Trabajadores / Réplicas | Concurrencia | Imágenes | Tiempo (s) | Throughput (img/s) |
|---|---:|---:|---:|---:|---:|
| `local` | 1 | 8 | 64 | 0.7448 | 85.93 |
| `local` | 4 | 8 | 64 | 0.8066 | 79.34 |
| `gke` | 1 | 8 | 64 | 12.7480 | 5.02 |
| `gke` | 3 | 8 | 64 | 6.1297 | 10.44 |

## Evidencias del despliegue en GKE

- **Estado de pods, servicio y PVC (`kubectl get pods,svc,pvc` con 3 réplicas activas):**
  ```text
  NAME                              READY   STATUS    RESTARTS   AGE
  pod/trabajador-77bb7d9b75-pw5bk   1/1     Running   0          3h17m
  pod/trabajador-77bb7d9b75-tnh2k   1/1     Running   0          3h17m
  pod/trabajador-77bb7d9b75-w5kf7   1/1     Running   0          3h17m

  NAME                 TYPE        CLUSTER-IP       EXTERNAL-IP   PORT(S)    AGE
  service/kubernetes   ClusterIP   34.118.224.1     <none>        443/TCP    3h36m
  service/trabajador   ClusterIP   34.118.236.193   <none>        8000/TCP   3h27m

  NAME                                   STATUS   VOLUME                                     CAPACITY   ACCESS MODES   STORAGECLASS   AGE
  persistentvolumeclaim/datos-lote-pvc   Bound    pvc-7da311e8-0adc-4507-b245-3946fc6cdb6c   5Gi        RWO            standard-rwo   3h27m
  ```
- **Salidas del Job despachador en GKE (`kubectl logs job/despachador`):**
  ```text
  # Escenario A: 3 réplicas de trabajador
  lote completado: entorno=gke trabajadores=3 concurrencia=8 imagenes=64 segundos=6.1297 throughput=10.44 img/s
  CSV: gke,3,8,64,6.1297

  # Escenario B: 1 réplica de trabajador
  lote completado: entorno=gke trabajadores=1 concurrencia=8 imagenes=64 segundos=12.7480 throughput=5.02 img/s
  CSV: gke,1,8,64,12.7480
  ```
- **Ejecución y rollout de GitHub Actions:**
  El flujo [`.github/workflows/desplegar.yml`](../.github/workflows/desplegar.yml) en [`Alvarado007/infra-2026-2-proyecto-filtros/actions`](https://github.com/Alvarado007/infra-2026-2-proyecto-filtros/actions) ejecutó `ci-motor` (`make -C motor test`) y `cd-desplegar` sobre el proyecto `infra-2026-filtros-alva`, publicando las imágenes etiquetadas por SHA en `us-central1-docker.pkg.dev/infra-2026-filtros-alva/filtros-repo` y completando `kubectl rollout status deployment/trabajador` con las 3 réplicas en estado `1/1 Running`.
- **Recursos consumidos en GCP y control de crédito:**
  Durante la práctica se provisionaron únicamente 2 nodos `e2-standard-2` (disco de 30 GiB) en `us-central1-a` (`cluster-filtros`), un `PVC` `standard-rwo` de `5Gi` y un `Cloud Router` / `Cloud NAT` temporal (`nat-router` / `nat-config`), activos durante aproximadamente 3 horas y 45 minutos hasta finalizar las mediciones.
- **Eliminación obligatoria del clúster y red (`gcloud container clusters delete` + `gcloud container clusters list`):**
  ```text
  $ gcloud container clusters delete "$CLUSTER" --zone="$ZONE" --quiet
  Deleting cluster cluster-filtros...done.
  Deleted [https://container.googleapis.com/v1/projects/infra-2026-filtros-alva/zones/us-central1-a/clusters/cluster-filtros].

  $ gcloud compute routers nats delete nat-config --router=nat-router --region="$REGION" --quiet
  Updated [https://www.googleapis.com/compute/v1/projects/infra-2026-filtros-alva/regions/us-central1/routers/nat-router].

  $ gcloud compute routers delete nat-router --region="$REGION" --quiet
  Deleted [https://www.googleapis.com/compute/v1/projects/infra-2026-filtros-alva/regions/us-central1/routers/nat-router].

  $ gcloud container clusters list
  ```
  *(Salida vacía: sin clústeres activos tras la eliminación).*
