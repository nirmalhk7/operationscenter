# Makefile for operationscenter

.PHONY: setup init encrypt encrypt_all encrypt_newkey authelia-add-user backup_nginx backup_repo nginx-build nginx-logs terraform-clear terraform-reset terraform-apply-proxmox terraform-apply-discord terraform-apply ansible-install ansible-check ansible-run ansible-run-one nfs-resize flux-bootstrap kubernetes-clean onboard-agents-discord flux-suspend flux-resume sync

# --- Initialization ---
setup:
	@./install.sh
	@echo "=== Part 1: Terraform ==="
	$(MAKE) terraform-apply
	@echo "=== Part 2: Ansible ==="
	$(MAKE) ansible-run
	@echo "=== Setup Complete ==="

init: setup

# --- Sealed Secrets ---
encrypt:
	@set -e; \
	if [ -z "$(FILE)" ]; then \
		echo "Usage: make encrypt FILE=path/to/your/file.px.yaml"; \
	else \
		output="$(FILE)"; \
		output="$${output%.px.yaml}.yaml"; \
		staged=$$(mktemp "$$output.XXXXXXXX"); \
		trap 'rm -f -- "$$staged"' EXIT; \
		bash -o pipefail -c 'kubeseal --format=yaml --cert=pub-sealed-secrets.pem < "$$1" | sed "/creationTimestamp: null/d"' encrypt "$(FILE)" > "$$staged"; \
		test -s "$$staged"; \
		mv -f -- "$$staged" "$$output"; \
	fi

define fetch_sealing_certificate
set -e; \
staged=$$(mktemp pub-sealed-secrets.pem.XXXXXXXX); \
trap 'rm -f -- "$$staged"' EXIT; \
kubeseal --fetch-cert $(1) > "$$staged"; \
test -s "$$staged"; \
mv -f -- "$$staged" pub-sealed-secrets.pem
endef

encrypt_all:
	@$(call fetch_sealing_certificate)
	@find clusters -type f -name "*.px.yaml" -exec sh -c 'status=0; for input do "$(MAKE)" encrypt FILE="$$input" || status=1; done; exit "$$status"' encrypt {} +

encrypt_newkey:
	@$(call fetch_sealing_certificate,--controller-name=sealed-secrets-controller --controller-namespace=flux-system)

authelia-add-user:
	@/usr/bin/python3 scripts/authelia_add_user.py

# --- Backup ---
backup_nginx:
	mkdir -p nginx.bkp
	rsync -a nginx/ nginx.bkp/
	(cd nginx.bkp && zip -r ../nginx.bkp.zip .)
	rm -rf nginx.bkp

backup_repo:
	mkdir -p repo.bkp
	cp .env repo.bkp/ || true
	rsync -a --exclude='repo.bkp' --exclude='repo.bkp.zip' ./ repo.bkp/
	zip -r repo.bkp.zip repo.bkp
	rm -rf repo.bkp

# --- Nginx ---
nginx-build:
	cp -r ~/operationscenter/nginx/* /etc/nginx/
	rc-service nginx restart

nginx-logs:
	tail -f /var/log/nginx/error.log /var/log/nginx/access.log

# --- Terraform ---
terraform-clear:
	cd infrastructure/terra/proxmox && rm -rf .terraform .terraform.lock.hcl terraform.tfstate .terraform.tfstate.backup terraform.tfstate.backup && \
	terraform init -upgrade && \
	terraform import proxmox_virtual_environment_network_linux_bridge.wmnet milano:wmnet && \
	terraform import proxmox_virtual_environment_group.ug-mgd ug-mgd && \
	terraform import proxmox_virtual_environment_group.ug-dev ug-dev && \
	terraform import proxmox_virtual_environment_group.ug-bots ug-bots && \
	terraform import proxmox_virtual_environment_cluster_firewall_security_group.sg-dev sg-dev && \
	terraform import proxmox_virtual_environment_cluster_firewall_security_group.sg-managed sg-managed && \
	terraform import proxmox_virtual_environment_pool.pool-dev pool-dev && \
	terraform import proxmox_virtual_environment_pool.pool-mgd pool-mgd

terraform-reset:
	cd infrastructure/terra/proxmox && terraform state rm proxmox_lxc.testlxc || true
	cd infrastructure/terra/proxmox && terraform destroy -auto-approve

terraform-apply-proxmox:
	cd infrastructure/terra/proxmox && terraform init -upgrade && terraform plan && terraform apply -auto-approve

terraform-apply-discord:
	cd infrastructure/terra/discord && terraform init -upgrade && terraform plan && terraform apply -auto-approve

terraform-apply:
	$(MAKE) terraform-apply-proxmox
	$(MAKE) terraform-apply-discord

# --- Ansible ---
ansible-install:
	@if command -v ansible >/dev/null 2>&1; then \
	  echo "Ansible already installed."; \
	else \
	  pip install --user ansible; \
	fi
	ansible-galaxy collection install -r infrastructure/ansible/requirements.yaml

ansible-run: ansible-install
	@eval "$$(ssh-agent -s)" && ssh-add --apple-use-keychain ~/.ssh/id_ed25519_homelab && \
	cd infrastructure/ansible && \
	if [ -f .env ]; then \
		set -a; . .env; set +a; \
	fi; \
	echo "Running Operations Center site bootstrap #########################################"; \
	ansible-playbook -i inventory.ini site.ansible.yaml --skip-tags disabled,upgrade; \

ansible-check: ansible-install
	cd infrastructure/ansible && ansible-playbook -i inventory.ini site.ansible.yaml --syntax-check
	cd infrastructure/ansible && ansible-playbook -i inventory.ini playbooks/legacy-cleanup.ansible.yaml --syntax-check
	cd infrastructure/ansible && ansible-playbook -i inventory.ini nfs-resize.ansible.yaml --syntax-check


ansible-run-one: ansible-install
	@if [ -z "$(NOTEBOOK)" ]; then \
		echo "Usage: make ansible-run-one NOTEBOOK=path/to/playbook.ansible.yaml"; \
	else \
		cd infrastructure/ansible && \
		if [ -f .env ]; then \
			set -a; . .env; set +a; \
		fi; \
		ansible-playbook  -i inventory.ini "$(NOTEBOOK)" --skip-tags disabled,upgrade,skip,block; \
	fi

nfs-resize: ansible-install
	@if [ -z "$(SIZE)" ]; then \
		echo "Usage: make nfs-resize SIZE=64G"; \
		exit 1; \
	else \
		cd infrastructure/ansible && \
		if [ -f .env ]; then \
			set -a; . .env; set +a; \
		fi; \
		ansible-playbook -i inventory.ini nfs-resize.ansible.yaml --tags nfs-resize -e "nfs_target_size=$(SIZE)"; \
	fi

# --- Kubernetes / Flux ---
flux-bootstrap:
	@echo "Bootstrapping Flux from committed manifests only..."
	kubectl apply -k ./clusters/managed/flux-system/fluxcd
	kubectl -n flux-system rollout status deployment/source-controller --timeout=300s
	kubectl -n flux-system rollout status deployment/kustomize-controller --timeout=300s
	kubectl -n flux-system rollout status deployment/helm-controller --timeout=300s
	kubectl -n flux-system rollout status deployment/notification-controller --timeout=300s
	kubectl -n flux-system wait kustomization.kustomize.toolkit.fluxcd.io/flux-system --for=condition=Ready --timeout=600s


kubernetes-clean:
	kubectl delete -k clusters/managed || true
	for ns in $(kubectl get ns --no-headers | awk '{print $$1}' | grep -vE 'kube-system|kube-public|kube-node-lease'); do \
	  echo "Force deleting namespace: $$ns"; \
	  kubectl get namespace $$ns -o json | jq 'del(.spec.finalizers)' | kubectl replace --raw "/api/v1/namespaces/$$ns/finalize" -f -; \
	done


# --- Discord ---
onboard-agents-discord:
	@if [ -z "$(CLIENT_IDS)" ]; then \
		echo "Usage: make onboard-agents CLIENT_IDS=\"id1 id2 id3\""; \
	else \
		for id in $(CLIENT_IDS); do \
			echo "Onboarding agent with Client ID: $$id"; \
			open "https://discord.com/oauth2/authorize?client_id=$$id&permissions=0&integration_type=0&scope=bot"; \
			sleep 10; \
		done; \
	fi

# --- Flux ---
flux-suspend:
	@if [ -z "$(NS)" ]; then \
		echo "Usage: make flux-suspend NS=namespace (e.g., default, monitoring)"; \
	else \
		flux suspend kustomization mgd-$(NS); \
	fi

flux-resume:
	@if [ -z "$(NS)" ]; then \
		echo "Usage: make flux-resume NS=namespace"; \
	else \
		flux resume kustomization mgd-$(NS); \
	fi

sync:
	git add .
	git commit -m "chore: sync"
	git push
