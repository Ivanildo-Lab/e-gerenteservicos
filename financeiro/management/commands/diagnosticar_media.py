"""
Diagnóstico de arquivos de mídia (anexos, fotos, logos).

Uso (no servidor / container do Coolify):
    python manage.py diagnosticar_media
    python manage.py diagnosticar_media --limite 20

Causas que ele ajuda a identificar:
  1. Volume de mídia não montado no container (nenhum arquivo em disco);
  2. Arquivo existe, mas com nome em outra normalização Unicode (acentos NFC x NFD);
  3. Arquivo existe, mas com maiúsculas/minúsculas diferentes (Windows x Linux);
  4. Arquivo realmente ausente (transferência incompleta / caminho errado);
  5. Arquivo presente, mas sem permissão de leitura para o processo.
"""
import os
import re
import unicodedata

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db.models import FileField, ImageField


class Command(BaseCommand):
    help = ("Verifica se os arquivos referenciados no banco existem de fato no "
            "MEDIA_ROOT e diagnostica problemas comuns de migração: volume não "
            "montado, acentos (NFC/NFD), maiúsculas/minúsculas e permissões.")

    def add_arguments(self, parser):
        parser.add_argument('--limite', type=int, default=10,
                            help='Quantidade de exemplos exibidos por problema (padrão: 10)')
        parser.add_argument('--corrigir', action='store_true',
                            help='Renomeia os arquivos no disco para o nome exato usado no banco '
                                 '(corrigi acentuação NFC/NFD e maiúsculas/minúsculas). '
                                 'Nada é apagado e arquivos ausentes não são criados.')

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _caminhos_em_disco(root):
        """Indexa todos os arquivos sob MEDIA_ROOT -> {caminho_relativo: absoluto}."""
        encontrados = {}
        if not os.path.isdir(root):
            return encontrados
        for dirpath, _subdirs, arquivos in os.walk(root):
            for nome in arquivos:
                absoluto = os.path.join(dirpath, nome)
                relativo = os.path.relpath(absoluto, root).replace(os.sep, '/')
                encontrados[relativo] = absoluto
        return encontrados

    @staticmethod
    def _slug(valor):
        """Chave tolerante: sem acentos, sem caixa e sem separadores (espaços/traços/underlines)."""
        sem_acento = ''.join(
            c for c in unicodedata.normalize('NFD', str(valor))
            if not unicodedata.combining(c))
        return re.sub(r'[^a-z0-9]+', '', sem_acento.lower())

    def handle(self, *args, **options):
        # Saída UTF-8 (evita erro de encoding no Windows/cp1252 com emojis e acentos)
        if hasattr(self.stdout, 'reconfigure'):
            try:
                self.stdout.reconfigure(encoding='utf-8', errors='replace')
            except Exception:  # noqa: BLE001
                pass

        limite = options['limite']
        root = os.path.abspath(str(settings.MEDIA_ROOT))

        self.stdout.write(self.style.NOTICE('=== DIAGNÓSTICO DE MÍDIA ==='))
        self.stdout.write(f'MEDIA_URL   : {settings.MEDIA_URL}')
        self.stdout.write(f'MEDIA_ROOT  : {root}')
        self.stdout.write(f'Existe      : {os.path.isdir(root)}')

        if not os.path.isdir(root):
            self.stdout.write(self.style.ERROR(
                '\n❌ O diretório de mídia NÃO existe neste ambiente.\n'
                '   -> Crie/monte o volume apontando para este caminho.'
            ))
            return

        st = os.stat(root)
        legivel = os.access(root, os.R_OK)
        self.stdout.write(f'Permissão   : {oct(st.st_mode & 0o777)} (uid={st.st_uid}, gid={st.st_gid}) '
                          f'| legível: {legivel}')

        disco = self._caminhos_em_disco(root)
        self.stdout.write(f'Arquivos em disco: {len(disco)}')

        # --- índices para comparar com o banco -----------------------------
        por_nfc = {}
        por_lower = {}
        por_nome = {}
        por_slug = {}
        for rel in disco:
            por_nfc.setdefault(unicodedata.normalize('NFC', rel), rel)
            por_lower.setdefault(rel.lower(), rel)
            por_nome.setdefault(os.path.basename(rel).lower(), []).append(rel)
            por_slug.setdefault(self._slug(rel), rel)

        # --- varre todos os FileField/ImageField do projeto ----------------
        stats = {'ok': 0, 'nfc': 0, 'case': 0, 'ausente': 0}
        problemas = {'nfc': [], 'case': [], 'ausente': []}
        refs_exactas = set()
        total_refs = 0
        ilegiveis = []

        for model in apps.get_models():
            campos = [f for f in model._meta.fields if isinstance(f, (FileField, ImageField))]
            for campo in campos:
                rotulo = f'{model._meta.label}.{campo.name}'
                try:
                    linhas = (model._default_manager
                              .exclude(**{campo.attname: ''})
                              .exclude(**{campo.attname: None})
                              .values_list('pk', campo.attname))
                except Exception as erro:  # noqa: BLE001 - diagnóstico não pode quebrar
                    self.stdout.write(self.style.WARNING(
                        f'  (não foi possível ler {rotulo}: {erro})'))
                    continue

                for pk, valor in linhas:
                    if not valor:
                        continue
                    total_refs += 1
                    rel = str(valor).lstrip('/').replace('\\', '/')
                    refs_exactas.add(rel)

                    if rel in disco:
                        stats['ok'] += 1
                        if not os.access(disco[rel], os.R_OK):
                            ilegiveis.append((rotulo, pk, rel))
                        continue

                    igual_nfc = por_nfc.get(unicodedata.normalize('NFC', rel))
                    if igual_nfc:
                        stats['nfc'] += 1
                        problemas['nfc'].append((rotulo, pk, rel, igual_nfc))
                        continue

                    igual_lower = por_lower.get(rel.lower())
                    if igual_lower:
                        stats['case'] += 1
                        problemas['case'].append((rotulo, pk, rel, igual_lower))
                        continue

                    stats['ausente'] += 1
                    sugestao = por_nome.get(os.path.basename(rel).lower())
                    if not sugestao:
                        # tolera diferenças de espaços/traços/acentos no nome do arquivo
                        alternativo = por_slug.get(self._slug(rel))
                        if alternativo:
                            sugestao = [alternativo]
                    problemas['ausente'].append(
                        (rotulo, pk, rel, sugestao[0] if sugestao else None))

        # ------------------------------------------------ correção (opcional)
        if options['corrigir']:
            renomeios = {}
            candidatos = (problemas['nfc'] + problemas['case']
                          + [item for item in problemas['ausente'] if item[3]])
            for _rotulo, _pk, rel_db, rel_disco in candidatos:
                renomeios.setdefault(rel_disco, rel_db)

            if not renomeios:
                self.stdout.write(self.style.WARNING(
                    '\n--corrigir: nenhum arquivo de acentuação/maiúsculas para renomear.'))
            corrigidos = 0
            for origem_rel, destino_rel in renomeios.items():
                origem = os.path.join(root, origem_rel)
                destino = os.path.join(root, destino_rel)
                if origem_rel in refs_exactas:
                    # o arquivo é usado exatamente assim por outro registro: não mexer
                    self.stdout.write(self.style.WARNING(
                        f'  ⚠️  não renomeei "{origem_rel}": ele é referenciado '
                        'exatamente assim por outro registro.'))
                    continue
                if os.path.abspath(origem) == os.path.abspath(destino):
                    continue
                if os.path.exists(destino):
                    # No Windows o FS é case-insensitive: se "destino" aponta para o
                    # MESMO arquivo (só muda a grafia), o rename é apenas uma troca de caixa.
                    try:
                        mesmo_arquivo = os.path.samefile(origem, destino)
                    except OSError:
                        mesmo_arquivo = False
                    if not mesmo_arquivo:
                        self.stdout.write(self.style.WARNING(
                            f'  ⚠️  não renomeei "{origem_rel}": "{destino_rel}" já existe.'))
                        continue
                try:
                    os.replace(origem, destino)
                    corrigidos += 1
                    self.stdout.write(f'  🔧 renomeei: {origem_rel}  ->  {destino_rel}')
                except OSError as erro:
                    self.stdout.write(self.style.ERROR(
                        f'  ❌ falha ao renomear {origem_rel}: {erro}'))
            self.stdout.write(self.style.SUCCESS(
                f'\nArquivos renomeados: {corrigidos}. '
                'Rode o diagnóstico novamente para confirmar.'))

        # ---------------------------------------------------------- relatório
        self.stdout.write('')
        self.stdout.write(f'Referências no banco: {total_refs}')
        self.stdout.write(self.style.SUCCESS(f'  ✅ Arquivo exatamente como no banco : {stats["ok"]}'))
        if stats['nfc']:
            self.stdout.write(self.style.WARNING(
                f'  ⚠️  Acentuação (NFC x NFD)           : {stats["nfc"]}'))
        if stats['case']:
            self.stdout.write(self.style.WARNING(
                f'  ⚠️  Maiúsculas/minúsculas            : {stats["case"]}'))
        if stats['ausente']:
            self.stdout.write(self.style.ERROR(
                f'  ❌ Ausente no disco                  : {stats["ausente"]}'))
        if ilegiveis:
            self.stdout.write(self.style.ERROR(
                f'  🔒 Sem permissão de leitura          : {len(ilegiveis)}'))

        # Dica principal: volume não montado
        if total_refs and not disco:
            self.stdout.write(self.style.ERROR(
                '\n🔴 NENHUM arquivo em disco com referências no banco.\n'
                '   Isso indica que o volume de mídia NÃO está montado no container.\n'
                f'   Monte um volume persistente do Coolify em: {root}\n'
                '   (ex.: /etc/coolify/data/...:/app/media) com os arquivos copiados lá dentro.'
            ))
        elif stats['ok'] == total_refs and total_refs:
            self.stdout.write(self.style.SUCCESS(
                '\n🟢 Tudo certo: todos os arquivos referenciados existem e estão legíveis.\n'
                '   Se a URL ainda der 404, o problema está no acesso externo '
                '(proxy/rota), não no arquivo.'
            ))

        for chave, titulo in (('nfc', 'ACENTUAÇÃO (NFC x NFD)'),
                              ('case', 'MAIÚSCULAS/MINÚSCULAS'),
                              ('ausente', 'AUSENTES NO DISCO')):
            itens = problemas[chave]
            if not itens:
                continue
            self.stdout.write(self.style.WARNING(f'\n--- {titulo} (até {limite}) ---'))
            for rotulo, pk, rel, sugestao in itens[:limite]:
                linha = f'  [{rotulo} #{pk}] {rel}'
                if sugestao:
                    linha += f'\n        -> encontrado no disco como: {sugestao}'
                self.stdout.write(linha)

        if ilegiveis:
            self.stdout.write(self.style.WARNING(f'\n--- SEM PERMISSÃO DE LEITURA (até {limite}) ---'))
            for rotulo, pk, rel in ilegiveis[:limite]:
                self.stdout.write(f'  [{rotulo} #{pk}] {rel}')

        self.stdout.write('')
