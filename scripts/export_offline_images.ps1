# Export Docker images into an offline bundle for air-gapped company servers
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path ".\offline_bundle" | Out-Null

docker compose -f docker-compose.prod.yml build
docker pull postgres:16-alpine
docker save -o .\offline_bundle\machinaiq_images.tar postgres:16-alpine machinaiq-backend:latest machinaiq-nginx:latest

Write-Host "Offline bundle saved to .\offline_bundle\machinaiq_images.tar"
Write-Host "On target server run: docker load -i machinaiq_images.tar"

