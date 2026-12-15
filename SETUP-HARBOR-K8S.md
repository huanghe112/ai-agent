# Optional registry and Kubernetes integration

Use a disposable development cluster and a registry you control. Never upload
an existing third-party image or use corporate credentials for this demo.

Copy .env.example to .env and set HARBOR_REGISTRY, HARBOR_PROJECT,
HARBOR_USERNAME, HARBOR_PASSWORD, and K8S_NAMESPACE_STAGING for your own
test environment. Create the namespace and configure the kubeconfig yourself.
Keep KUBECTL_MOCK=true until you are ready for real operations; false enables
real kubectl commands. The default deployment mode applies manifests.

    python deploy.py ci-hello --env staging

A mock result is not proof of a successful Kubernetes deployment. Verify a real
deployment independently using kubectl and HTTP probes. Do not expose the
operator UI beyond localhost.
