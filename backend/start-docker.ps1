#!/usr/bin/env pwsh
# Stop, rebuild, and start Docker Compose services

Write-Host "Stopping existing containers..."
docker-compose down

Write-Host "`nRebuilding Docker images..."
docker-compose build

Write-Host "`nStarting Docker Compose services..."
docker-compose up -d

Start-Sleep -Seconds 15

Write-Host "`nChecking container status..."
docker ps

Write-Host "`nFetching logs from API service..."
docker-compose logs --tail=60 api
