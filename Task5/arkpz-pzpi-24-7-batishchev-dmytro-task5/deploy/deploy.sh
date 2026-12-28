#!/usr/bin/env sh
# Розгортання DeskPick однією командою (Linux/macOS).
#   ./deploy.sh            – створити .env (за потреби), зібрати образи й запустити систему
#   ./deploy.sh --test     – те саме + перевірка розгорнутої системи
#   ./deploy.sh --reset    – видалити всі дані й сертифікати та розгорнути заново
set -eu
cd "$(dirname "$0")"

RESET=0; TEST=0
for arg in "$@"; do
  case "$arg" in
    --reset) RESET=1 ;;
    --test) TEST=1 ;;
    *) echo "невідомий параметр: $arg"; exit 2 ;;
  esac
done

docker info >/dev/null 2>&1 || { echo "Docker не запущено"; exit 1; }

if [ "$RESET" = 1 ]; then
  docker compose --profile test down -v --remove-orphans
  rm -rf certs
fi

secret() { python3 -c "import secrets; print(secrets.token_urlsafe($1))" 2>/dev/null \
  || head -c "$1" /dev/urandom | base64 | tr -d '/+=\n' | cut -c1-"$1"; }

if [ ! -f .env ]; then
  sed -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(secret 24)|" \
      -e "s|^JWT_SECRET=.*|JWT_SECRET=$(secret 48)|" \
      -e "s|^ADMIN_PASSWORD=.*|ADMIN_PASSWORD=Dp-$(secret 12)|" .env.example > .env
  chmod 600 .env
  echo "Створено .env з випадковими паролями"
fi

docker compose up -d --build
docker compose logs --no-log-prefix provision

. ./.env
echo
echo "DeskPick розгорнуто:"
echo "  Swagger UI:      https://localhost:${HTTPS_PORT:-443}/docs"
echo "  Адміністратор:   ${ADMIN_EMAIL} / ${ADMIN_PASSWORD}"
echo "  Сертифікат CA:   $(pwd)/certs/ca.crt (імпортуйте в довірені, щоб браузер не попереджав)"
echo "  Журнал робота:   docker compose logs -f robot"
echo "  Локальний API:   docker compose exec robot deskpick-iot api get /status"
docker compose ps

if [ "$TEST" = 1 ]; then
  docker compose run --rm smoke
fi
