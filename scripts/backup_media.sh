#!/usr/bin/env bash
# =============================================================================
# Backup da mídia do e-gerenteservicos (anexos, fotos, logos)
#
# Uso manual:   ./backup_media.sh
# Uso agendado: 0 3 * * * /root/backup_media.sh >> /root/backups/backup_media.log 2>&1
#
# Ajuste MEDIA_DIR se o "Host Path" do volume no Coolify for diferente.
# =============================================================================
set -euo pipefail

MEDIA_DIR="/etc/coolify/data/e-gerenteservicos/media"
BACKUP_DIR="/root/backups"
KEEP_DAYS=30            # apaga backups com mais de N dias
STAMP="$(date +%Y%m%d_%H%M%S)"

if [ ! -d "$MEDIA_DIR" ]; then
  echo "[$(date '+%F %T')] ERRO: diretório de mídia não encontrado: $MEDIA_DIR" >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"

ARQUIVO="$BACKUP_DIR/media_${STAMP}.tar.gz"
tar -czf "$ARQUIVO" -C "$(dirname "$MEDIA_DIR")" "$(basename "$MEDIA_DIR")"

# Verificação básica: o backup precisa abrir e ter arquivos
QTD_BACKUP=$(tar -tzf "$ARQUIVO" | wc -l)
QTD_ORIGEM=$(find "$MEDIA_DIR" -type f | wc -l)

if [ "$QTD_BACKUP" -le 1 ]; then
  echo "[$(date '+%F %T')] ERRO: backup vazio ($ARQUIVO)" >&2
  rm -f "$ARQUIVO"
  exit 1
fi

# Limpeza dos backups antigos
find "$BACKUP_DIR" -name 'media_*.tar.gz' -mtime +"$KEEP_DAYS" -delete

echo "[$(date '+%F %T')] OK backup=$ARQUIVO tamanho=$(du -h "$ARQUIVO" | cut -f1) arquivos_origem=$QTD_ORIGEM itens_backup=$QTD_BACKUP"
