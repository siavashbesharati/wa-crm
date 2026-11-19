#!/bin/bash
# Deploy script for bidar-app.ir
# Usage: ./deploy.sh

set -e

echo "🚀 Deploying bidar-app.ir..."

# Pull latest changes
echo "📦 Pulling latest changes..."
git pull origin master

# Build and deploy Docker containers
echo "🏗️ Building and deploying containers..."
docker compose up -d --build

echo "✅ Deployment complete!"
echo "🌐 Checking health endpoint..."
sleep 2
curl -sS https://bidar-app.ir/api/health | jq .
