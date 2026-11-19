#!/usr/bin/env pwsh
# Deploy script for bidar-app.ir
# Usage: .\deploy.ps1

Set-StrictMode -Version Latest

Write-Host "🚀 Deploying bidar-app.ir..." -ForegroundColor Green

# Pull latest changes
Write-Host "📦 Pulling latest changes..." -ForegroundColor Cyan
git pull origin master

# Build and deploy Docker containers
Write-Host "🏗️ Building and deploying containers..." -ForegroundColor Cyan
ssh root@87.107.110.202 "cd /var/www/wa-crm && docker compose up -d --build"

# Wait for services to be ready
Write-Host "⏳ Waiting for services to start..." -ForegroundColor Cyan
Start-Sleep -Seconds 5

# Check health endpoint
Write-Host "🌐 Checking health endpoint..." -ForegroundColor Cyan
try {
    $response = Invoke-WebRequest -Uri "https://bidar-app.ir/api/health" -UseBasicParsing
    Write-Host "✅ Deployment complete!" -ForegroundColor Green
    Write-Host ""
    Write-Host "Health check response:" -ForegroundColor Yellow
    $response.Content | ConvertFrom-Json | Format-List
} catch {
    Write-Host "⚠️  Health check failed: $_" -ForegroundColor Yellow
    Write-Host "✅ Code deployed. Check services manually." -ForegroundColor Yellow
}
