# e-financeiro — Estrutura do projeto

---

## 📁 Mídia persistente no Coolify (anexos, fotos e logos)

Os arquivos de mídia **não vão para a imagem Docker**: o `.dockerignore` exclui `media/`
e o `Dockerfile` só cria a pasta vazia. Sem um volume, tudo que é enviado pela interface
gravava na pasta **efêmera** do container e **sumia no próximo redeploy**.

### 1. Criar o diretório de mídia no host e copiar os arquivos

```bash
mkdir -p /etc/coolify/data/e-gerenteservicos/media
# (se for a primeira vez, copie de onde os arquivos estão hoje)
cp -a <origem>/. /etc/coolify/data/e-gerenteservicos/media/
```

A estrutura precisa bater com os caminhos do banco (`MEDIA_URL = /media/`):

```
/etc/coolify/data/e-gerenteservicos/media/
├── financeiro/contas/...
├── empresas/logos/...
├── empresas/banners/...
├── funcionarios/fotos/...
└── fotos_cadastros/...
```

### 2. Montar o volume no Coolify

> App → aba **Storage** → **Add Mount** → **Directory mount**

| Campo | Valor |
|---|---|
| Host Path | `/etc/coolify/data/e-gerenteservicos/media` |
| Mount Path | **`/app/media`** |

Depois: **Rebuild/Deploy** (o mount só vale quando o container é recriado).

### 3. Conferir se está tudo certo

```bash
docker exec <CONTAINER> find /app/media -type f | wc -l
docker exec <CONTAINER> python manage.py diagnosticar_media
```

O comando `diagnosticar_media` compara **todo** campo de arquivo do banco (anexos, fotos,
logos, documentos) com o disco e aponta:

- `❌ Ausente no disco` → arquivo que não existe mais (reenviar pela interface)
- `⚠️ Acentuação (NFC x NFD)` ou `⚠️ Maiúsculas` → nome diferente só na grafia
- `🔒 Sem permissão de leitura` → permissão errada no volume
- `🔴 Nenhum arquivo em disco` → volume não montado

Para corrigir automaticamente os problemas de **nome** (renomeia para o nome exato do
banco, nunca apaga nada):

```bash
docker exec <CONTAINER> python manage.py diagnosticar_media --corrigir
```

### 4. Backup automático

```bash
# na VPS
cp scripts/backup_media.sh /root/backup_media.sh
chmod +x /root/backup_media.sh

crontab -e
# backup diário às 3h (mantém 30 dias)
0 3 * * * /root/backup_media.sh >> /root/backups/backup_media.log 2>&1
```

O script compacta a pasta inteira em `/root/backups/media_AAAAMMDD_HHMMSS.tar.gz`,
verifica se o backup não saiu vazio e apaga os com mais de 30 dias.

**Restaurar** (ex.: em outra VPS):

```bash
mkdir -p /etc/coolify/data/e-gerenteservicos
tar -xzf /root/backups/media_20261211_030000.tar.gz \
    -C /etc/coolify/data/e-gerenteservicos
# em seguida, refaça o passo 2 (Directory mount -> /app/media)
```

> ⚠️ O banco (MySQL) tem backup próprio — esse procedimento cobre só os **arquivos**.
