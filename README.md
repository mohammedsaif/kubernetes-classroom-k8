# Kubernetes classroom demo — 9 namespaces, simple FastAPI

**Goal:** One easy local lesson demonstrating kind, Docker, Pods, namespaces, Services, FastAPI, PostgreSQL, MongoDB, Redis, caching, load balancing, manual scaling and Pod recovery.

**Requirements:** Windows PowerShell, Docker Desktop running Linux containers, `kind`, `kubectl`, 8–12 GB Docker memory recommended. No separate Kubernetes toggle in Docker Desktop is needed. Commands below run in PowerShell from this folder. Docker Desktop must be running.

## Architecture

```text
Windows browser / PowerShell
          |
          | kubectl port-forward localhost:8000
          v
   gateway namespace: FastAPI Gateway (2 Pods)
          |                         \
          |                          \--> Redis Service (cache namespace)
          +--> Users API Service (users namespace, 2 Pods)
          |         |
          |         +--> PostgreSQL (users-db namespace)
          |
          +--> Orders API Service (orders namespace, 2 Pods)
                    |           \
                    |            \--> MongoDB (documents namespace)
                    +--> PostgreSQL (orders-db namespace)

Worker (worker namespace) -> Redis heartbeat counter
Monitoring API (monitoring namespace) -> checks Users and Orders API health

ALL inside one kind cluster (one control-plane Docker container + two worker Docker containers).
The placement of Pods on worker nodes is decided by Kubernetes.
```

**9 namespaces:** gateway, users, orders, users-db, orders-db, cache, documents, worker, monitoring.

**Important:** This is a teaching demo, not a production deployment. Demo database credentials are hardcoded, MongoDB has no authentication, Redis is not persistent, and databases are single instances. The monitoring API is a simple health checker, **not Prometheus**. The worker writes a heartbeat counter to Redis; it is **not** a production job queue. Do not expose these databases publicly. For real deployments use Secrets, authentication, network policies, proper backups and storage, and observability tools.

## Lesson 1 — Create the cluster (5 minutes)

```powershell
kind create cluster --name classroom --config kind-config.yaml
kubectl config current-context
kubectl get nodes -o wide
```

- `kind create cluster`: starts Kubernetes nodes as Docker containers on your PC.
- `--name classroom`: names your cluster.
- `--config`: uses our 1 control-plane + 2 workers configuration.
- `kubectl config current-context`: shows which cluster kubectl controls (expected `kind-classroom`).
- `kubectl get nodes -o wide`: shows all three Kubernetes nodes and their IPs.

## Lesson 2 — Build and load the Python image (3 minutes)

```powershell
docker build -t classroom-api:v1 .
kind load docker-image classroom-api:v1 --name classroom
```

- `docker build`: packages `app.py`, `worker.py` and Python libraries as an image.
- `-t`: sets the image name and tag.
- `kind load docker-image`: copies the image into the kind nodes' container runtimes so Kubernetes can start the Python containers without a registry.

## Lesson 3 — Deploy everything (5 minutes)

**Run in order** (namespaces must exist before namespaced workloads):

```powershell
kubectl apply -f k8s/01-namespaces.yaml
kubectl apply -f k8s/02-databases.yaml
kubectl apply -f k8s/03-apis.yaml
kubectl apply -f k8s/04-worker-monitoring.yaml
kubectl get namespaces
kubectl get pods -A -o wide
kubectl get svc -A
```

- `kubectl apply -f`: creates/updates resources described in a YAML file.
- `kubectl get namespaces`: shows the nine workspaces.
- `kubectl get pods -A -o wide`: shows all Pods, status, IPs and physical kind node names; `-A` means all namespaces.
- `kubectl get svc -A`: shows the stable Service names/ports. Services route to ready Pods.

Wait for API Pods and databases to be ready:

```powershell
kubectl -n users-db rollout status statefulset/postgres --timeout=180s
kubectl -n orders-db rollout status statefulset/postgres --timeout=180s
kubectl -n documents rollout status statefulset/mongo --timeout=180s
kubectl -n users rollout status deployment/users-api --timeout=180s
kubectl -n orders rollout status deployment/orders-api --timeout=180s
kubectl -n gateway rollout status deployment/gateway-api --timeout=180s
```

- `-n users`: select a namespace.
- `rollout status`: wait until the requested workload is ready.

## Lesson 4 — Open the Gateway (2 minutes)

**Open a SECOND PowerShell window**, leave it running:

```powershell
kubectl -n gateway port-forward svc/gateway-api 8000:8000
```

- `port-forward`: temporarily tunnels local port 8000 to one Pod behind the Gateway Service. This is **not** a LoadBalancer and does **not** balance the incoming localhost connection across Gateway Pods. Internal Gateway-to-Users/Orders requests *do* use Kubernetes Services.

In a browser visit **http://localhost:8000/docs** to show FastAPI's automatic documentation.

## Lesson 5 — Create and read PostgreSQL records (5 minutes)

In the FIRST PowerShell window:

```powershell
Invoke-RestMethod http://localhost:8000/call/users
Invoke-RestMethod http://localhost:8000/call/orders
```

To insert database records, open two **additional** PowerShell windows and leave them running:

```powershell
# Window 3 — Users API
kubectl -n users port-forward svc/users-api 8001:8000
```

```powershell
# Window 4 — Orders API
kubectl -n orders port-forward svc/orders-api 8002:8000
```

Back in Window 1:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8001/items -ContentType 'application/json' -Body '{"name":"Rahul"}'
Invoke-RestMethod -Method Post -Uri http://localhost:8002/items -ContentType 'application/json' -Body '{"name":"Laptop"}'
Invoke-RestMethod http://localhost:8001/items
Invoke-RestMethod http://localhost:8002/items
```

- POST `/items`: saves a row into the API's own PostgreSQL database.
- GET `/items`: reads rows back from PostgreSQL.
- `-Body`: sends JSON; `-ContentType`: declares JSON.
- `8001:8000`: Windows port 8001 forwards to the Users API's port 8000.

## Lesson 6 — Redis cache HIT / MISS (2 minutes)

```powershell
Invoke-RestMethod http://localhost:8000/aggregate
Invoke-RestMethod http://localhost:8000/aggregate
```

First call normally returns `cache: MISS` and fetches both APIs' PostgreSQL-backed item lists. The second call within **10 seconds** returns `cache: HIT`, reading the saved response from Redis. After 10 seconds the cached entry expires. Note that data written during the 10-second cache period may not show immediately.

## Lesson 7 — MongoDB documents (3 minutes)

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost:8002/documents -ContentType 'application/json' -Body '{"name":"Invoice-1001"}'
Invoke-RestMethod http://localhost:8002/documents
```

- POST stores a JSON-like document in MongoDB (not PostgreSQL).
- GET lists stored MongoDB document titles.

## Lesson 8 — See which Pod answered (3 minutes)

```powershell
1..15 | ForEach-Object { (Invoke-RestMethod http://localhost:8000/call/users).upstream.pod }
1..15 | ForEach-Object { (Invoke-RestMethod http://localhost:8000/call/orders).upstream.pod }
```

- `1..15`: repeat 15 times.
- `ForEach-Object`: run the command for each repetition.
- `.upstream.pod`: print which FastAPI Pod handled the internal request.
- Different Pod names demonstrate that Kubernetes Services can distribute connections; **not** guaranteed exact round-robin, and sometimes one Pod may be selected repeatedly.

## Lesson 9 — Scale API replicas up/down (3 minutes)

```powershell
kubectl -n users scale deployment/users-api --replicas=5
kubectl -n users get pods -o wide
kubectl -n users scale deployment/users-api --replicas=2
kubectl -n users get pods -w
```

- `scale`: changes desired number of Pods.
- `--replicas=5`: ask Kubernetes for five copies of the *same* Users API.
- `-w`: continuously watch changes; press Ctrl+C to stop.
- This is **manual scaling**, not automatic CPU HPA scaling.

## Lesson 10 — Self-healing (3 minutes)

```powershell
kubectl -n orders get pods
kubectl -n orders delete pod <ACTUAL_POD_NAME>
kubectl -n orders get pods -w
```

**Replace** `<ACTUAL_POD_NAME>` with the name from the previous command. The Deployment creates a replacement Pod automatically. Press Ctrl+C to exit watch mode.

## Lesson 11 — Worker and monitoring (2 minutes)

```powershell
kubectl -n worker logs deployment/worker --tail=10
kubectl -n monitoring port-forward svc/monitoring-api 8003:8000
```

The second command runs continuously: execute it in another terminal, then from the first terminal:

```powershell
Invoke-RestMethod http://localhost:8003/status
```

- `logs`: reads the worker's heartbeat messages. The worker increments a Redis counter every 10 seconds.
- `/status`: simple monitoring API checks Users and Orders API health via their Kubernetes Service names.

## Lesson 12 — Inspect the YAML and debug

```powershell
kubectl describe pod -n users <ACTUAL_POD_NAME>
kubectl logs -n users deployment/users-api --tail=20
kubectl get deployments -A
kubectl get statefulsets -A
kubectl get pvc -A
```

- `describe`: detailed Pod events, scheduling and readiness.
- `logs`: application console output.
- `deployments`: manages replaceable stateless API Pods.
- `statefulsets`: manages databases with stable identities and storage.
- `pvc`: PersistentVolumeClaims requesting storage for PostgreSQL and MongoDB.

## Clean up

```powershell
kind delete cluster --name classroom
```

This removes the kind cluster, its Pods, and its local cluster storage. Back up anything you need first.

## Files explained

| File | Meaning |
|---|---|
| `app.py` | One simple FastAPI program, selected by `ROLE=gateway/users/orders/monitoring` |
| `worker.py` | Tiny background worker that writes heartbeats to Redis |
| `requirements.txt` | Python dependencies |
| `Dockerfile` | Instructions to build the Python image |
| `kind-config.yaml` | One control-plane and two worker Kubernetes nodes |
| `k8s/01-namespaces.yaml` | Creates the nine namespaces |
| `k8s/02-databases.yaml` | Two PostgreSQL StatefulSets, MongoDB StatefulSet, Redis Deployment, and Services |
| `k8s/03-apis.yaml` | Gateway, Users API, Orders API Deployments and Services |
| `k8s/04-worker-monitoring.yaml` | Background worker and monitoring API |

## Important classroom distinction

- **Docker Desktop** runs Docker on your Windows computer.
- **kind** creates Kubernetes nodes **as Docker containers**.
- **Kubernetes** schedules the application Pods inside those nodes.
- **A Deployment** controls the number of API Pods.
- **A StatefulSet** is used for databases requiring stable storage/identity.
- **A Service** provides a stable address for Pods, even if Pod IPs change.
- **A namespace** is a logical workspace, not a physical machine.
- **A Pod** is a running unit containing one or more containers.
- **Port forwarding** provides convenient local access; it is not an external load balancer.

## Common problems

1. `ImagePullBackOff` for `classroom-api:v1`: run `kind load docker-image classroom-api:v1 --name classroom` again.
2. Database Pods `Pending`: check `kubectl get pvc -A` and `kubectl get storageclass`. A working default StorageClass is needed for PVC provisioning.
3. APIs not ready: check database readiness and `kubectl logs -n users deployment/users-api`.
4. `localhost:8000` fails: make sure the Gateway port-forward window is still open.
5. Redis cache always HIT: wait 10 seconds for expiry or try again later.
6. Only one upstream Pod shown: Service selection is not strict round-robin; run more requests and check both API Pods are Ready.
7. If you rebuild the Python image with the same tag, existing Pods will not automatically restart. For a clean class demo, rebuild, load, and restart the affected Deployment, or use a new image tag.
