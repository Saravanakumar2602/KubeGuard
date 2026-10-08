.PHONY: test cli-test helm-lint helm-template docker-build e2e-up e2e-test e2e-down

test:
	pytest prediction-service/tests/ -v

cli-test:
	pytest cli/kubeguard_cli/tests/ -v

helm-lint:
	helm lint helm/kubeguard

helm-template:
	helm template kubeguard helm/kubeguard --namespace kubeguard

docker-build:
	docker build -t kubeguard-prediction-service:0.1.6 -f prediction-service/Dockerfile .

e2e-up:
	python scripts/run_e2e.py --up-only

e2e-test:
	python scripts/run_e2e.py

e2e-down:
	python scripts/run_e2e.py --down-only
