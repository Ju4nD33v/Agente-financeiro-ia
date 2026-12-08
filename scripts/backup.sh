#!/usr/bin/env bash
# Backup do banco (pg_dump formato custom) e dos arquivos enviados.
#
# Uso: scripts/backup.sh [diretorio_destino]
# Variaveis:
#   BACKUP_DATABASE_URL  URL do banco com o usuario DONO (nao o da aplicacao);
#                        padrao: MIGRATION_DATABASE_URL
#   STORAGE_DIR          diretorio dos arquivos (padrao: private_storage)
#   BACKUP_RETENTION_DAYS  apaga backups mais antigos (padrao: 30)
#   BACKUP_GPG_RECIPIENT   se definido, cifra os arquivos com gpg
#
# Agende com cron, por exemplo: 0 3 * * * /app/scripts/backup.sh /backups
set -euo pipefail

DEST="${1:-backups}"
DB_URL="${BACKUP_DATABASE_URL:-${MIGRATION_DATABASE_URL:-}}"
# pg_dump/pg_restore nao entendem o "+driver" do SQLAlchemy.
DB_URL="${DB_URL/+psycopg2/}"
STORAGE="${STORAGE_DIR:-private_storage}"
RETENTION="${BACKUP_RETENTION_DAYS:-30}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TARGET="$DEST/$STAMP"

if [ -z "$DB_URL" ]; then
  echo "Defina BACKUP_DATABASE_URL (ou MIGRATION_DATABASE_URL)." >&2
  exit 1
fi

umask 077
mkdir -p "$TARGET"

echo "Banco -> $TARGET/database.dump"
pg_dump --format=custom --no-owner --no-privileges --dbname="$DB_URL" --file="$TARGET/database.dump"

if [ -d "$STORAGE" ]; then
  echo "Arquivos -> $TARGET/storage.tar.gz"
  tar -czf "$TARGET/storage.tar.gz" -C "$(dirname "$STORAGE")" "$(basename "$STORAGE")"
fi

if [ -n "${BACKUP_GPG_RECIPIENT:-}" ]; then
  for file in "$TARGET"/*; do
    gpg --batch --yes --encrypt --recipient "$BACKUP_GPG_RECIPIENT" --output "$file.gpg" "$file"
    rm -f "$file"
  done
fi

(cd "$TARGET" && sha256sum ./* > SHA256SUMS)
echo "Backup concluído: $TARGET"

# Retencao
find "$DEST" -mindepth 1 -maxdepth 1 -type d -mtime +"$RETENTION" -print -exec rm -rf {} +
