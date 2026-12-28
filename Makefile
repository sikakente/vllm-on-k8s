PROJECT_ID ?=
REGION     ?= europe-west4
ZONE       ?= europe-west4-a
CLUSTER    ?= vllm-bench
NAMESPACE  ?= llm
RELEASE    ?= vllm
VALUES     ?= charts/vllm/values.yaml
BASE_URL   ?= http://localhost:8000
MODEL      ?= Qwen/Qwen2.5-1.5B-Instruct
CONCURRENCY ?= 1,4,16,32,64,128,256
REQUESTS   ?= 64
GPU_HOURLY_USD ?=
TF_DIR     := infra/terraform

.PHONY: help deps cluster-up cluster-down creds addons deploy port-forward bench coldstart resources report lint test

help:
	@grep -E '^[a-z-]+:' Makefile | cut -d: -f1

deps:
	python3 -m pip install "httpx>=0.27"

cluster-up:
	@test -n "$(PROJECT_ID)" || (echo "PROJECT_ID is required" && exit 1)
	terraform -chdir=$(TF_DIR) init
	terraform -chdir=$(TF_DIR) apply -var project_id=$(PROJECT_ID) -var region=$(REGION) -var 'zones=["$(ZONE)"]' -var cluster_name=$(CLUSTER)
	$(MAKE) creds

creds:
	gcloud container clusters get-credentials $(CLUSTER) --region $(REGION) --project $(PROJECT_ID)

cluster-down:
	terraform -chdir=$(TF_DIR) destroy -var project_id=$(PROJECT_ID) -var region=$(REGION) -var 'zones=["$(ZONE)"]' -var cluster_name=$(CLUSTER)

addons:
	helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
	helm repo add kedacore https://kedacore.github.io/charts
	helm repo update
	helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
	  --namespace monitoring --create-namespace -f observability/kube-prometheus-stack-values.yaml
	kubectl -n monitoring create configmap vllm-dashboard \
	  --from-file=vllm.json=observability/grafana-dashboard.json --dry-run=client -o yaml \
	  | kubectl label --local -f - grafana_dashboard=1 -o yaml | kubectl apply -f -
	helm upgrade --install keda kedacore/keda --namespace keda --create-namespace

deploy:
	helm upgrade --install $(RELEASE) charts/vllm --namespace $(NAMESPACE) --create-namespace -f $(VALUES)
	kubectl -n $(NAMESPACE) rollout status deploy/$(RELEASE) --timeout=30m

port-forward:
	kubectl -n $(NAMESPACE) port-forward svc/$(RELEASE) 8000:8000

# Opens its own port-forward for the sweep and closes it again, because the
# cold-start step restarts the pod and opens one of its own.
bench:
	@kubectl -n $(NAMESPACE) port-forward svc/$(RELEASE) 8000:8000 >/dev/null 2>&1 & pf=$$!; \
	  trap "kill $$pf 2>/dev/null" EXIT INT TERM; sleep 3; \
	  kill -0 $$pf 2>/dev/null || { echo "port-forward failed: is port 8000 free and the server deployed?"; exit 1; }; \
	  python3 bench/loadtest.py --base-url $(BASE_URL) --model $(MODEL) \
	    --concurrency $(CONCURRENCY) --requests $(REQUESTS) --out results/sweep.json
	$(MAKE) coldstart
	$(MAKE) resources

coldstart:
	python3 bench/coldstart.py --namespace $(NAMESPACE) --deployment $(RELEASE) \
	  --base-url $(BASE_URL) --model $(MODEL) --out results/coldstart.json

resources:
	python3 bench/resources.py --namespace $(NAMESPACE) --selector app.kubernetes.io/instance=$(RELEASE) \
	  --out results/resources.json

report:
	@test -n "$(GPU_HOURLY_USD)" || (echo "GPU_HOURLY_USD is required: the hourly price of one GPU node" && exit 1)
	python3 bench/report.py --results results --gpu-hourly-usd $(GPU_HOURLY_USD) --readme README.md

lint:
	ruff check bench tests
	helm lint charts/vllm
	terraform -chdir=$(TF_DIR) fmt -check -recursive

test:
	pytest -q
