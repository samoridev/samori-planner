#!/bin/sh
# Update the app on the VPS to the newest commit on main, then rebuild and restart it.
#   ssh MyVPS /opt/samori-app/src/deploy/deploy.sh
# The deploy key is read-only: the server can read the repository, never write to it.
set -eu

ROOT=/opt/samori-app
export GIT_SSH_COMMAND="ssh -i $ROOT/deploy_key -o IdentitiesOnly=yes -o UserKnownHostsFile=$ROOT/github_known_hosts -o StrictHostKeyChecking=yes"

cd "$ROOT/src"
git fetch -q origin main
git reset -q --hard origin/main

APP_VERSION=$(git rev-parse --short HEAD)
export APP_VERSION

docker compose -f "$ROOT/src/deploy/docker-compose.yml" --project-directory "$ROOT" up -d --build
docker image prune -f >/dev/null

# Wait for the health check to pass, then report.
i=0
until [ "$(docker inspect -f '{{.State.Health.Status}}' samori-app-app-1 2>/dev/null)" = "healthy" ]; do
  i=$((i + 1))
  if [ "$i" -gt 30 ]; then
    echo "App did not become healthy. Logs:"
    docker logs --tail 40 samori-app-app-1
    exit 1
  fi
  sleep 2
done
echo "Deployed $APP_VERSION"
