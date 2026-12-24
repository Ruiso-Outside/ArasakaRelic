# Backup

Backups para **Zorin OS e Ubuntu**. Guarda os seus documentos e os dados dos apps
da Central (inclusive a chave do Salas) num HD externo, pendrive ou outra pasta, e restaura o que você precisar.

## Como funciona

Cada backup é uma **foto da data** (`DESTINO/ArasakaRelic/<pc>/2026-11-19_083000`) que parece uma cópia
completa: dá para abrir no gerenciador de arquivos e copiar de volta sem o Backup. Os arquivos que não mudaram
desde o backup anterior são **hardlinks** para ele, então só o que mudou ocupa espaço novo.

Por baixo, é o **rsync**, a ferramenta de cópia mais usada no Linux. Nada sai do seu PC.

## Abas

| Aba | O que tem |
|---|---|
| **Backups** | Último backup, espaço livre no destino, **fazer backup agora** com progresso, lista das fotos, **restaurar** (no lugar original ou em outra pasta), abrir a pasta e excluir |
| **O que salvar** | Documentos, Imagens, Músicas, Vídeos, Área de Trabalho, a chave do Salas, as configurações dos apps da Central, os dados dos módulos da Central, chaves SSH e Git. Opcionais: Downloads, programas do Apps do Windows e as VMs do Máquinas virtuais. Mais pastas suas e o que **não** salvar (`*.iso`, `node_modules/`...) |
| **Destino e agenda** | Onde guardar, quantos backups manter (os mais antigos são apagados) e o **backup diário** automático |

## Backup diário

Usa um *timer* do systemd do seu usuário (sem senha de administrador). Se o PC estiver desligado no
horário, o backup é feito quando ele ligar. Se o HD do destino não estiver conectado, o Backup avisa e tenta
no dia seguinte. Pela linha de comando:

```bash
arasaka-relic --run
```

## Instalar

Pela **Central** (Loja → Apps), ou:

```bash
./install.sh
```

Rode **sem sudo**; ele pede a senha só para instalar o rsync, se faltar. Para remover: `./uninstall.sh`
(os backups que você fez continuam no destino).

### Windows 10/11

Pela **Central** (Loja → Apps), ou extraia o `ArasakaRelic-vX.Y.Z-windows.zip` e dê dois cliques em **`install.bat`**. O instalador instala o Python 3.12 pelo winget (se ainda não houver), cria os atalhos no Menu Iniciar e na Área de Trabalho e o comando `arasaka-relic`. Não precisa de administrador. No Windows o Backup não precisa do rsync: a cópia é feita pelo próprio app, com os mesmos hardlinks (num HD com NTFS; em pendrive FAT/exFAT cada foto é uma cópia inteira), e o backup diário fica no Agendador de Tarefas.
Para remover: `powershell -ExecutionPolicy Bypass -File uninstall.ps1` (os seus dados são mantidos).

## Restaurar sem o Backup

Os backups são pastas normais. Num sistema novo, abra a foto mais recente no gerenciador de arquivos e copie
o que quiser de volta para a pasta pessoal. A chave do Salas fica em `.config/arasaka-holo/identity.key`.

