# ci-hello

A minimal FastAPI service used as the target of agent-driven deploys.

## Endpoints

| Method | Path       | Purpose          |
| ------ | ---------- | ---------------- |
| GET    | `/`        | Hello message    |
| GET    | `/healthz` | Liveness probe   |

## Manual build & run

```bash
docker build -t ci-hello:v1 .
docker run -d --name ci-hello -p 8000:8000 ci-hello:v1
curl http://localhost:8000/healthz
```

## Used by

- `tools/docker.py` — agent calls `docker_build` / `docker_run`
- `tools/kubectl.py` — agent calls `kubectl_apply` with `k8s/*.yaml`
- `tools/http.py` — agent calls `health_check http://localhost:8000/healthz`
