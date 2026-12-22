# Mosquitto broker health on Kubernetes: $SYS exporter, Prometheus, Grafana

Observability for the MQTT broker that your IoT devices depend on. Mosquitto runs on k3s/Kubernetes with password auth and ACLs, a small Python exporter turns the broker's `$SYS` statistics into Prometheus metrics, and kube-prometheus-stack scrapes them through a ServiceMonitor, evaluates alert rules and shows a provisioned Grafana dashboard.

> **Not tested on hardware or on a live cluster** in the environment where this was written. Review and test on your own bench.

## Parts

- A Kubernetes cluster (k3s, kind, minikube) with `kubectl`, `helm` and `docker`
- kube-prometheus-stack already installed (release name assumed `kube-prometheus-stack`)
- Optional: any ESP32/Arduino/Raspberry Pi publisher; a built-in load generator is included

## Layout

| Path | Purpose |
|---|---|
| `exporter/` | Python exporter (paho-mqtt 2.x + prometheus_client) and Dockerfile |
| `k8s/` | Namespace, Mosquitto, exporter, load generator, ServiceMonitor, PrometheusRule, dashboard |
| `scripts/make-secrets.sh` | Creates random credentials as Kubernetes Secrets (nothing written to disk in the repo) |
| `scripts/publish-test.sh` | Publishes one test message as the `device` user |

## "Wiring" (network flow)

| From | To | Port | Auth |
|---|---|---|---|
| Devices / load generator | Service `mosquitto` | 1883 | user `device`, ACL `devices/#` only |
| Exporter | Service `mosquitto` | 1883 | user `exporter`, ACL read `$SYS/#` only |
| Prometheus | Service `mosquitto-sys-exporter` | 9344 | in-cluster only |

## Run it

```bash
# 1. Build the exporter image and make it available to the cluster
docker build -t mosquitto-sys-exporter:1.0.0 exporter/
# k3s:
docker save mosquitto-sys-exporter:1.0.0 | sudo k3s ctr images import -
# kind:
# kind load docker-image mosquitto-sys-exporter:1.0.0
# minikube:
# minikube image load mosquitto-sys-exporter:1.0.0

# 2. Namespace and credentials
kubectl apply -f k8s/00-namespace.yaml
bash scripts/make-secrets.sh

# 3. Broker, exporter, load generator
kubectl apply -f k8s/10-mosquitto.yaml -f k8s/20-exporter.yaml -f k8s/30-loadgen.yaml

# 4. Monitoring objects
kubectl apply -f k8s/40-servicemonitor.yaml -f k8s/50-prometheusrule.yaml -f k8s/60-grafana-dashboard.yaml
```

If your Helm release is not named `kube-prometheus-stack`, change the `release:` label in the ServiceMonitor and PrometheusRule (`kubectl -n monitoring get prometheus -o yaml | grep -A3 serviceMonitorSelector`).

Only one of the image-import options applies: use the one that matches your cluster.

## Verify

```bash
kubectl -n iot-broker get pods                     # mosquitto, exporter, loadgen Running
kubectl -n iot-broker port-forward svc/mosquitto-sys-exporter 9344:9344 &
curl -s localhost:9344/metrics | grep -E '^mosquitto_(clients_connected|messages_received_total|uptime_seconds)'
bash scripts/publish-test.sh                       # prints "published"
kubectl -n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80
```

Open Grafana (http://localhost:3000), dashboard **Mosquitto broker health**. You should see 2 connected clients (exporter + load generator) and a message rate near 1/s. In Prometheus, check Status > Targets for `mosquitto-sys-exporter` and Alerts for `mosquitto.rules`.
To exercise an alert: `kubectl -n iot-broker scale deploy/mosquitto --replicas=0` and wait about 1 to 2 minutes for `MosquittoBrokerUnreachable`.

Useful PromQL:

```promql
rate(mosquitto_messages_received_total[1m])
rate(mosquitto_bytes_sent_total[5m])
mosquitto_clients_connected - 1          # devices only (minus the exporter)
increase(mosquitto_publish_messages_dropped_total[5m])
```

## Security notes

- No credentials in the repo: `make-secrets.sh` generates random passwords and stores them only as Kubernetes Secrets; `.gitignore` blocks password files and keys.
- `allow_anonymous false`, hashed password file, per-user ACLs. The exporter cannot publish; devices cannot read `$SYS`.
- Pods drop all capabilities and use read-only root filesystems.
- Traffic inside the cluster is plain MQTT. For devices outside the cluster, terminate TLS (see extension) and never expose port 1883 directly.

## Extension idea

Add a TLS listener (8883) using cert-manager certificates mounted into the Mosquitto pod, expose it with an Ingress/LoadBalancer for your ESP32 fleet, and add a per-client-ID metric using the `$SYS/broker/clients/...` plus a dynamic-security plugin to alert on a specific device going silent.

## Mosquitto metrics notes

`$SYS` topics differ slightly between Mosquitto versions; metrics whose topic your broker does not publish are simply omitted. `sys_interval 10` controls the refresh period.
