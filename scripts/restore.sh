#!/usr/bin/env bash
# Restaura um backup gerado por scripts/backup.sh.
#
# Uso: scripts/restore.sh <diretorio_do_backup> --confirm
# Variaveis: RESTORE_DATABASE_URL (usuario DONO; padrao MIGRATION_DATABASE_URL),
#            STORAGE_DIR (padrao: private_storage)
#
# ATENCAO: substitui os dados atuais do banco e dos arquivos.
# Depois de restaurar, rode `alembic upgrade head` e
# `python scripts/create_app_db_user.py` para reaplicar as permissoes.
set -euo pipefail

SOURCE="${1:-}"
DB_URL="${RESTORE_DATABASE_URL:-${MIGRATION_DATABASE_URL:-}}"
# pg_dump/pg_restore nao entendem o "+driver" do SQLAlchemy.
DB_URL="${DB_URL/+psycopg2/}"
STORAGE="${STORAGE_DIR:-private_storage}"

if [ -z "$SOURCE" ] || [ ! -d "$SOURCE" ] || [ "${2:-}" != "--confirm" ]; then
  echo "Uso: $0 <diretorio_do_backup> --confirm" >&2
  exit 1
fi
if [ -z "$DB_URL" ]; then
  echo "Defina RESTORE_DATABASE_URL (ou MIGRATION_DATABASE_URL)." >&2
  exit 1
fi

(cd "$SOURCE" && sha256sum --check --quiet SHA256SUMS)

for file in "$SOURCE"/*.gpg; do
  [ -e "$file" ] || continue
  gpg --batch --yes --decrypt --output "${file%.gpg}" "$file"
done

echo "Restaurando banco..."
pg_restore --clean --if-exists --no-owner --no-privileges --single-transaction \
  --dbname="$DB_URL" "$SOURCE/database.dump"

if [ -f "$SOURCE/storage.tar.gz" ]; then
  echo "Restaurando arquivos em $STORAGE..."
  rm -rf "$STORAGE.restoring"
  mkdir -p "$STORAGE.restoring"
  tar -xzf "$SOURCE/storage.tar.gz" -C "$STORAGE.restoring"
  rm -rf "$STORAGE.previous"
  [ -d "$STORAGE" ] && mv "$STORAGE" "$STORAGE.previous"
  mv "$STORAGE.restoring/$(basename "$STORAGE")" "$STORAGE"
  rm -rf "$STORAGE.restoring"
fi

echo "Restauração concluída. Rode: alembic upgrade head && python scripts/create_app_db_user.py"
