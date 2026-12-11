#!/bin/sh
# Update the live site to the latest code on main. Run on the server from the repository folder:
#   deploy/deploy.sh
# Migrations run when the web container starts. Take a backup first if the release changes the database:
#   docker compose -f docker-compose.prod.yml exec backup /deploy/backup.sh now
set -eu
cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.prod.yml"

git pull --ff-only
$COMPOSE build
$COMPOSE run --rm --no-deps web python manage.py check --deploy
$COMPOSE up -d --remove-orphans
sleep 5
$COMPOSE ps
$COMPOSE logs --tail 20 web
