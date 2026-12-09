#!/usr/bin/env bash
# Aktualizacja aplikacji na serwerze jedną komendą:  bash deploy/aktualizuj.sh
#
# 1. kopia zapasowa bazy i zapis działających wersji bibliotek,
# 2. pobranie zmian z GitHuba i instalacja bibliotek,
# 3. testy — jeśli nie przejdą, wszystko wraca do poprzedniej wersji, a strona działa dalej,
# 4. migracje, pliki statyczne, restart i sprawdzenie, czy strona odpowiada.
set -euo pipefail

APP_DIR="${APP_DIR:-/var/www/library_app}"
SERVICE="${SERVICE:-libraryapp}"
SOCKET="${SOCKET:-$APP_DIR/libraryapp.sock}"
BRANCH="${BRANCH:-main}"

cd "$APP_DIR"
# shellcheck disable=SC1091
source venv/bin/activate

info()  { printf '\n\033[1;34m▶ %s\033[0m\n' "$*"; }
ok()    { printf '\033[1;32m✔ %s\033[0m\n' "$*"; }
fail()  { printf '\033[1;31m✘ %s\033[0m\n' "$*"; }

notify() {  # powiadomienie WhatsApp (jeśli skonfigurowane w .env)
  python - "$1" <<'PY' >/dev/null 2>&1 || true
import os, sys, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()
from core.notify import send_whatsapp
send_whatsapp(sys.argv[1])
PY
}

OLD_COMMIT="$(git rev-parse HEAD)"
mkdir -p backups deploy
STAMP="$(date +%Y%m%d_%H%M%S)"

info "Kopia bazy i lista działających bibliotek"
if [ -f db.sqlite3 ]; then
  cp db.sqlite3 "backups/db_przed_aktualizacja_$STAMP.sqlite3"
  ls -1t backups/db_przed_aktualizacja_*.sqlite3 2>/dev/null | tail -n +6 | xargs -r rm -f   # zostaw 5 ostatnich
fi
pip freeze > deploy/dzialajace-wersje.txt
ok "Zapisano (powrót: git checkout $OLD_COMMIT && pip install -r deploy/dzialajace-wersje.txt)"

info "Pobieranie zmian ($BRANCH)"
git fetch --quiet origin "$BRANCH"
if [ "$(git rev-parse HEAD)" = "$(git rev-parse "origin/$BRANCH")" ]; then
  ok "Brak nowych zmian — aplikacja jest aktualna."
  exit 0
fi
git log --oneline "HEAD..origin/$BRANCH" | sed 's/^/   /'
git merge --ff-only --quiet "origin/$BRANCH"

rollback() {
  fail "$1 — przywracam poprzednią wersję ($OLD_COMMIT)."
  git reset --keep --quiet "$OLD_COMMIT" || git checkout --quiet "$OLD_COMMIT" -- .
  pip install --quiet -r deploy/dzialajace-wersje.txt
  sudo systemctl restart "$SERVICE" || true
  notify "Aktualizacja przerwana: $1. Strona działa na poprzedniej wersji."
  exit 1
}

info "Biblioteki"
pip install --quiet -r requirements.txt || rollback "instalacja bibliotek się nie udała"
ok "Zainstalowane"

info "Sprawdzenie konfiguracji i testy"
python manage.py check --deploy --fail-level ERROR >/dev/null || rollback "manage.py check zgłosił błędy"
python manage.py test library portfolio --noinput -v 0 || rollback "testy nie przeszły"
ok "Testy przeszły"

info "Migracje i pliki statyczne"
python manage.py migrate --noinput || rollback "migracja się nie udała (kopia bazy: backups/db_przed_aktualizacja_$STAMP.sqlite3)"
python manage.py collectstatic --noinput -v 0

info "Restart"
sudo systemctl restart "$SERVICE"
sleep 2
HOST="$(python -c "import os,django;os.environ.setdefault('DJANGO_SETTINGS_MODULE','core.settings');django.setup();from django.conf import settings as s;h=[x for x in s.ALLOWED_HOSTS if x!='*' and not x.startswith('.')];print(h[0] if h else 'localhost')" 2>/dev/null || echo localhost)"
CODE="$(curl -s -o /dev/null -w '%{http_code}' --unix-socket "$SOCKET" -H "Host: $HOST" -H 'X-Forwarded-Proto: https' http://localhost/logowanie/ || echo 000)"
if [ "$CODE" != "200" ]; then
  fail "Strona po restarcie odpowiada kodem $CODE — sprawdź: journalctl -u $SERVICE -n 50"
  notify "Po aktualizacji strona odpowiada kodem $CODE — sprawdź serwer."
  exit 1
fi
pip freeze > deploy/dzialajace-wersje.txt
ok "Gotowe — strona działa ($(git log -1 --format='%h %s'))."
