"""
Backup: nucleo: backups com rsync em "fotos" (snapshots) com hardlinks.

Cada backup e uma pasta com a data (DESTINO/ArasakaRelic/<pc>/2026-11-19_083000) que parece uma copia completa,
mas os arquivos que nao mudaram desde o anterior sao hardlinks: so o que mudou ocupa espaco novo.
Restaurar e copiar de volta. Nada sai do PC: o destino e uma pasta ou um HD/pendrive.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import stat
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

APP_ID = "arasaka-relic"
APP_NAME = "Backup"
VERSION = "1.1.1"

HOME = Path(os.environ.get("ARASAKA_RELIC_HOME") or Path.home())


def _config_home() -> Path:
    """Configuracoes: %APPDATA% no Windows, ~/.config (XDG) no Linux. Com a pasta pessoal trocada (testes), fica nela."""
    if sys.platform == "win32" and HOME == Path.home():
        return Path(os.environ.get("APPDATA") or HOME)
    return Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config"))


def _data_home() -> Path:
    """Dados: %LOCALAPPDATA% no Windows, ~/.local/share (XDG) no Linux."""
    if sys.platform == "win32" and HOME == Path.home():
        return Path(os.environ.get("LOCALAPPDATA") or HOME)
    return Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share"))


DATA = _data_home() / APP_ID
CONFIG_DIR = _config_home() / APP_ID
ASSETS = Path(__file__).resolve().parent / "assets"
LOG_DIR = DATA / "logs"
STAMP = "%Y-%m-%d_%H%M%S"
SNAP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}$")


# ================================================================ pastas do usuario
WIN = sys.platform == "win32"
WIN_DIRS = {"DOCUMENTS": "Personal", "PICTURES": "My Pictures", "MUSIC": "My Music", "VIDEOS": "My Video",
            "DESKTOP": "Desktop", "DOWNLOAD": "{374DE290-123F-4565-9164-39C4925E467B}"}


def user_dir(key: str, fallback: str) -> Path:
    """Pastas do usuario (Documentos, Imagens...): no Windows pelo registro do Explorer (seguem a pasta movida
    para outro disco); no Linux pelo xdg-user-dirs, no idioma do sistema."""
    if WIN and HOME == Path.home():
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                return Path(os.path.expandvars(winreg.QueryValueEx(k, WIN_DIRS[key])[0]))
        except Exception:  # noqa: BLE001
            pass
    try:
        txt = (_config_home() / "user-dirs.dirs").read_text(encoding="utf-8")
        m = re.search(rf'^XDG_{key}_DIR="?([^"\n]+)"?', txt, re.M)
        if m:
            return Path(m.group(1).replace("$HOME", str(HOME)))
    except OSError:
        pass
    return HOME / fallback


@dataclass
class Source:
    key: str
    title: str
    paths: list[Path]
    default: bool
    note: str = ""


def presets() -> list[Source]:
    cfg = _config_home()
    share = _data_home()
    arasaka_cfg = sorted(p for p in cfg.glob("arasaka*") if p.is_dir() and p.name != APP_ID)
    return [
        Source("documents", "Documentos", [user_dir("DOCUMENTS", "Documents")], True),
        Source("pictures", "Imagens", [user_dir("PICTURES", "Pictures")], True),
        Source("music", "Músicas", [user_dir("MUSIC", "Music")], True),
        Source("videos", "Vídeos", [user_dir("VIDEOS", "Videos")], True),
        Source("desktop", "Área de Trabalho", [user_dir("DESKTOP", "Desktop")], True),
        Source("downloads", "Downloads", [user_dir("DOWNLOAD", "Downloads")], False, "costuma ser grande e fácil de baixar de novo"),
        Source("holo", "Chave e conversas fixadas do Salas", [cfg / "arasaka-holo"], True, "sem a chave, você perde o nick"),
        Source("arasaka", "Configurações dos apps da Central", arasaka_cfg, True, "Código, Apps do Windows, Máquinas virtuais..."),
        Source("central", "Dados dos módulos da Central", [cfg / "Arasaka Central" / "module-data"], True, "finanças, jogos, músicas..."),
        Source("macros", "Macros e ajustes da IA local", [cfg / "Piphin Macro", cfg / "LLM Local"], True, "os modelos e as conversas da IA ficam na pasta que você escolheu"),
        Source("bridge", "Programas Windows do Apps do Windows", [share / "arasaka-bridge" / "containers"], False, "pode ter vários GB"),
        Source("vms", "Máquinas virtuais do Máquinas virtuais", [share / "arasaka-blackwall" / "machines"], False, "discos de dezenas de GB"),
        Source("ssh", "Chaves SSH e Git", [HOME / ".ssh", HOME / ".gitconfig"], True),
    ]


DEFAULT_EXCLUDES = ["*.tmp", "*.part", "*.crdownload", "node_modules/", "__pycache__/", ".cache/", "Cache/",
                    "CachedData/", "GPUCache/", ".venv/", "venv/", "*.iso", "Trash/", ".Trash-*/"]
if sys.platform == "win32":
    DEFAULT_EXCLUDES += ["desktop.ini", "Thumbs.db", "$RECYCLE.BIN/", "~$*"]


# ================================================================ configuracao
class Config:
    def __init__(self):
        self.path = CONFIG_DIR / "config.json"
        self.data = {"dest": "", "keep": 14, "schedule": False, "sources": [s.key for s in presets() if s.default],
                     "custom": [], "excludes": list(DEFAULT_EXCLUDES), "last": None}
        try:
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
        except Exception:
            pass

    def __getitem__(self, k):
        return self.data.get(k)

    def __setitem__(self, k, v):
        self.data[k] = v
        self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def selected_paths(self) -> list[Path]:
        out: list[Path] = []
        for s in presets():
            if s.key in self.data["sources"]:
                out += s.paths
        out += [Path(p).expanduser() for p in self.data.get("custom", [])]
        seen, uniq = set(), []
        for p in out:
            if p.exists() and str(p) not in seen:
                seen.add(str(p))
                uniq.append(p)
        return uniq


def machine_name() -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", socket.gethostname()) or "pc"


def repo_dir(dest: str | Path) -> Path:
    return Path(dest).expanduser() / "ArasakaRelic" / machine_name()


# ================================================================ snapshots
@dataclass
class Snapshot:
    path: Path
    when: float
    status: str = "ok"
    size: int = 0
    files: int = 0
    sources: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def label(self) -> str:
        return time.strftime("%d/%m/%Y  %H:%M", time.localtime(self.when))


def list_snapshots(dest: str | Path) -> list[Snapshot]:
    root = repo_dir(dest)
    out = []
    try:
        names = sorted((p for p in root.iterdir() if p.is_dir() and SNAP_RE.match(p.name)), reverse=True)
    except OSError:
        return []
    for p in names:
        try:
            when = time.mktime(time.strptime(p.name, STAMP))
        except ValueError:
            continue
        m = {}
        try:
            m = json.loads((p / "relic.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        out.append(Snapshot(p, when, m.get("status", "ok"), int(m.get("size", 0)), int(m.get("files", 0)), m.get("sources", [])))
    return out


def rel_in_snapshot(src: Path) -> str:
    """Caminho dentro da foto: relativo a pasta pessoal (ou 'raiz/...' para fora dela)."""
    src = src.resolve() if src.exists() else src
    home = HOME.resolve() if HOME.exists() else HOME   # Windows: nome curto (RUNNER~1) e longo sao a mesma pasta
    try:
        return str(src.relative_to(home))
    except ValueError:
        if WIN:   # C:\Dados\x -> raiz/C/Dados/x
            return str(Path("raiz", src.drive.rstrip(":\\/") or "unc", *src.parts[1:]))
        return "raiz" + str(src)


def original_path(snapshot: Path, inside: Path) -> Path:
    """Caminho original de algo que esta dentro da foto."""
    rel = inside.relative_to(snapshot)
    parts = rel.parts
    if parts and parts[0] == "raiz":
        if WIN and len(parts) > 1:
            return Path(parts[1] + ":\\", *parts[2:])
        return Path("/", *parts[1:])
    return HOME / rel


def rsync_ok() -> bool:
    return shutil.which("rsync") is not None and not os.environ.get("ARASAKA_RELIC_NO_RSYNC")


def _excluded(name: str, is_dir: bool, excludes: list[str]) -> bool:
    for e in excludes:
        if e.endswith("/"):
            if is_dir and fnmatch.fnmatch(name, e[:-1]):
                return True
        elif fnmatch.fnmatch(name, e):
            return True
    return False


def long_path(p: Path) -> Path:
    """No Windows, caminho com mais de 260 letras so abre com o prefixo \\\\?\\ (e a pasta do backup deixa todos mais longos)."""
    s = str(p)
    if not WIN or s.startswith("\\\\?\\"):
        return p
    s = os.path.abspath(s)
    return Path("\\\\?\\UNC\\" + s[2:] if s.startswith("\\\\") else "\\\\?\\" + s)


def remove_tree(p: Path):
    """Apaga uma pasta inteira, inclusive arquivos so de leitura (os do .git sao assim) e caminhos longos no Windows."""
    def again(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass
    if WIN:
        shutil.rmtree(long_path(p), **{"onexc" if sys.version_info >= (3, 12) else "onerror": again})
    else:
        shutil.rmtree(p, ignore_errors=True)


def py_sync(src: Path, target: Path, link_dest: Path | None, excludes: list[str], on_file=None) -> int:
    """Copia src para target (pasta nova) como o rsync -a --link-dest: o arquivo igual ao da foto anterior
    (mesmo tamanho e data) vira hardlink dela; o resto e copiado com as datas. Disco sem hardlink (FAT/exFAT): copia.
    Devolve o numero de erros."""
    errors = 0
    src, target = long_path(src), long_path(target)
    link_dest = long_path(link_dest) if link_dest else None

    def one(a: Path, b: Path, prev: Path | None):
        nonlocal errors
        try:
            st = a.stat()
            if prev is not None:
                try:
                    ps = prev.stat()
                    if ps.st_size == st.st_size and int(ps.st_mtime) == int(st.st_mtime):
                        os.link(prev, b)
                        return
                except OSError:
                    pass
            shutil.copy2(a, b)
        except OSError:
            errors += 1
        if on_file:
            on_file(a)

    if src.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        one(src, target, link_dest if link_dest and link_dest.is_file() else None)
        return errors
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if not _excluded(d, True, excludes) and not os.path.islink(os.path.join(root, d))]
        rel = Path(root).relative_to(src)
        out = target / rel
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError:                     # uma pasta que nao da para criar nao derruba o backup todo
            errors += 1
            dirs[:] = []
            continue
        for f in files:
            if _excluded(f, False, excludes):
                continue
            prev = (link_dest / rel / f) if link_dest else None
            one(Path(root) / f, out / f, prev)
    return errors


def count_files(src: Path, excludes: list[str]) -> int:
    if src.is_file():
        return 1
    n = 0
    for _root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if not _excluded(d, True, excludes)]
        n += sum(1 for f in files if not _excluded(f, False, excludes))
    return n


def dest_status(dest: str) -> tuple[bool, str]:
    """(pode gravar?, explicacao)"""
    if not dest:
        return False, "escolha onde guardar os backups"
    d = Path(dest).expanduser()
    if not d.exists():
        return False, "destino não encontrado (o HD ou pendrive está conectado?)"
    if not os.access(d, os.W_OK):
        return False, "sem permissão para gravar no destino"
    du = shutil.disk_usage(d)
    return True, f"{human(du.free)} livres de {human(du.total)}"


def human(n: float) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u in ("B", "KB") else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def folder_size(p: Path, excludes: list[str] | None = None, limit_s: float = 8.0) -> int:
    """Tamanho aproximado (para a tela); para depois de alguns segundos em pastas enormes."""
    total, t0 = 0, time.time()
    if p.is_file():
        return p.stat().st_size
    for root, dirs, files in os.walk(p):
        if excludes:
            dirs[:] = [d for d in dirs if not any(fnmatch.fnmatch(d + "/", e) for e in excludes)]
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
        if time.time() - t0 > limit_s:
            break
    return total


def run_backup(cfg: Config, on_progress=None, on_line=None) -> Snapshot:
    """Faz uma foto nova. on_progress(pct, texto); on_line(linha do log)."""
    ok, why = dest_status(cfg["dest"])
    if not ok:
        raise RuntimeError(why)
    use_rsync = rsync_ok()
    if not use_rsync and not WIN and not os.environ.get("ARASAKA_RELIC_NO_RSYNC"):
        raise RuntimeError("o rsync não está instalado (sudo apt install rsync)")
    sources = cfg.selected_paths()
    if not sources:
        raise RuntimeError("nada selecionado para salvar")
    root = repo_dir(cfg["dest"])
    root.mkdir(parents=True, exist_ok=True)
    clean_leftovers(root)
    # a mais nova, mesmo parcial: o que falta nela e copiado. So com as completas, um arquivo preso todo dia faria cada
    # backup sair inteiro de novo e encher o disco.
    prev = next(iter(list_snapshots(cfg["dest"])), None)
    name = time.strftime(STAMP)
    work = root / f".parcial-{name}"
    final = root / name
    if work.exists():
        remove_tree(work)
    work.mkdir()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = open(LOG_DIR / f"relic-{name}.log", "w", encoding="utf-8")
    say = lambda t: (log.write(t + "\n"), log.flush(), on_line and on_line(t))  # noqa: E731
    errors = 0
    say(f"Backup {VERSION} · backup {name} · {len(sources)} origem(ns) · destino {root}")
    for i, src in enumerate(sources):
        rel = rel_in_snapshot(src)
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        args = ["rsync", "-a", "--delete", "--info=progress2", "--no-inc-recursive", "--human-readable"]
        for e in cfg["excludes"] or []:
            args += ["--exclude", e]
        if prev and (prev.path / rel).exists():   # o que nao mudou vira hardlink da foto anterior
            args.append(f"--link-dest={(prev.path / rel).parent if src.is_file() else prev.path / rel}")
        args += [str(src) + ("/" if src.is_dir() else ""), str(target) + ("/" if src.is_dir() else "")]
        say(f"> {src}")
        base = i / len(sources)
        if not use_rsync:   # Windows: a mesma foto com hardlinks, copiada em Python
            prev_rel = (prev.path / rel) if prev and (prev.path / rel).exists() else None
            total = max(1, count_files(src, cfg["excludes"] or []))
            done = [0]

            def tick(_f, base=base, total=total, done=done, name=src.name):
                done[0] += 1
                if on_progress and done[0] % 25 == 0:
                    on_progress(min(base + done[0] / total / len(sources), 0.999), f"{name}: {done[0]}/{total}")
            bad = py_sync(src, target, prev_rel, cfg["excludes"] or [], tick)
            if bad:
                errors += 1
                say(f"!! {bad} arquivo(s) não copiado(s) em {src} (em uso ou sem permissão)")
            continue
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        buf = ""
        while True:
            ch = p.stdout.read(1)
            if not ch:
                break
            if ch in "\r\n":
                line = buf.strip()
                buf = ""
                m = re.search(r"(\d+)%", line)
                if m and "/s" in line:            # linha de progresso do --info=progress2
                    if on_progress:
                        pct = base + int(m.group(1)) / 100 / len(sources)
                        on_progress(min(pct, 0.999), f"{src.name}: {line.split()[0]}")
                elif line:
                    say("  " + line)
            else:
                buf += ch
        code = p.wait()
        if code not in (0, 24):          # 24 = arquivos que sumiram durante a copia (normal)
            errors += 1
            say(f"!! rsync terminou com código {code} em {src}")
    size, files = 0, 0
    for r, _d, fs in os.walk(work):
        for f in fs:
            files += 1
            try:
                st = os.lstat(os.path.join(r, f))
                if st.st_nlink == 1:      # so o que e novo nesta foto
                    size += st.st_size
            except OSError:
                pass
    status = "ok" if errors == 0 else "parcial"
    (work / "relic.json").write_text(json.dumps({"version": VERSION, "status": status, "size": size, "files": files,
                                                  "sources": [str(s) for s in sources], "when": name}, indent=1),
                                     encoding="utf-8")
    work.rename(final)
    say(f"■ backup {status}: {files} arquivos, {human(size)} novos")
    log.close()
    cfg["last"] = {"when": name, "status": status, "size": size}
    prune(cfg)
    if on_progress:
        on_progress(1.0, "pronto")
    return Snapshot(final, time.mktime(time.strptime(name, STAMP)), status, size, files, [str(s) for s in sources])


def prune(cfg: Config):
    """Mantem as N fotos completas mais novas e, das parciais, as que sao mais novas que a ultima completa (no maximo N)."""
    keep = max(1, int(cfg["keep"] or 14))
    snaps = list_snapshots(cfg["dest"])
    good = [s for s in snaps if s.status == "ok"]
    partial = [s for s in snaps if s.status != "ok"]
    newer = [s for s in partial if not good or s.when > good[0].when]
    for s in good[keep:] + newer[keep:] + [s for s in partial if s not in newer]:
        remove_tree(s.path)


def clean_leftovers(root: Path):
    """Apaga pastas .parcial-* de backups interrompidos (PC desligado no meio) ha mais de um dia."""
    for p in root.glob(".parcial-*"):
        try:
            when = time.mktime(time.strptime(p.name[len(".parcial-"):], STAMP))
        except ValueError:
            continue
        if time.time() - when > 86400:
            remove_tree(p)


def delete_snapshot(s: Snapshot):
    remove_tree(s.path)
    if s.path.exists():
        raise RuntimeError(f"não deu para apagar tudo em {s.path}")


def restore(snapshot: Path, inside: Path, target: Path | None = None, on_line=None) -> Path:
    """Copia de volta. Sem target: para o lugar original (sobrescreve o que mudou, nao apaga nada a mais)."""
    dst = target or original_path(snapshot, inside)
    if target and inside.is_dir():
        dst = target / inside.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    shown = dst
    if not rsync_ok():
        if not WIN and not os.environ.get("ARASAKA_RELIC_NO_RSYNC"):
            raise RuntimeError("o rsync não está instalado")
        inside, dst = long_path(inside), long_path(dst)
        if inside.is_dir():
            shutil.copytree(inside, dst, dirs_exist_ok=True, copy_function=shutil.copy2)
        else:
            shutil.copy2(inside, dst)
        if on_line:
            on_line(f"■ restaurado: {shown}")
        return shown
    args = ["rsync", "-a", str(inside) + ("/" if inside.is_dir() else ""), str(dst) + ("/" if inside.is_dir() else "")]
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode not in (0, 24):
        raise RuntimeError(r.stderr.strip()[-300:] or f"rsync terminou com código {r.returncode}")
    if on_line:
        on_line(f"■ restaurado: {dst}")
    return dst


# ================================================================ agenda (systemd --user)
UNIT_DIR = _config_home() / "systemd" / "user"


def set_schedule(on: bool) -> str:
    """Liga/desliga o backup diario. Devolve uma mensagem."""
    if WIN:
        return _schedule_windows(on)
    svc, tmr = UNIT_DIR / f"{APP_ID}.service", UNIT_DIR / f"{APP_ID}.timer"
    if not shutil.which("systemctl"):
        return "este sistema não tem o systemd: a agenda não funciona aqui"
    if on:
        UNIT_DIR.mkdir(parents=True, exist_ok=True)
        exe = HOME / ".local" / "bin" / APP_ID
        svc.write_text(f"[Unit]\nDescription=Backup: backup\n\n[Service]\nType=oneshot\nExecStart={exe} --run\nNice=10\n"
                       "IOSchedulingClass=idle\n", encoding="utf-8")
        tmr.write_text("[Unit]\nDescription=Backup: backup diario\n\n[Timer]\nOnCalendar=daily\nPersistent=true\n"
                       "RandomizedDelaySec=15min\n\n[Install]\nWantedBy=timers.target\n", encoding="utf-8")
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
        r = subprocess.run(["systemctl", "--user", "enable", "--now", f"{APP_ID}.timer"], capture_output=True, text=True)
        return "backup diário ligado" if r.returncode == 0 else f"falha ao ligar a agenda: {r.stderr.strip()[:160]}"
    subprocess.run(["systemctl", "--user", "disable", "--now", f"{APP_ID}.timer"], capture_output=True)
    for f in (svc, tmr):
        f.unlink(missing_ok=True)
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
    return "backup diário desligado"


TASK = "Arasaka Relic"


def _schedule_windows(on: bool) -> str:
    """Backup diario pelo Agendador de Tarefas (sem administrador). Roda depois, se o PC estava desligado na hora."""
    def ps(cmd: str) -> subprocess.CompletedProcess:
        return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not on:
        ps(f"Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false -ErrorAction SilentlyContinue")
        return "backup diário desligado"
    data = Path(os.environ.get("LOCALAPPDATA") or HOME) / APP_ID
    pyw, launch = data / "venv" / "Scripts" / "pythonw.exe", data / "launch.pyw"
    if not pyw.is_file() or not launch.is_file():
        return "instale o Backup pelo install.bat (ou pela Central) para usar a agenda"
    r = ps(f"$a = New-ScheduledTaskAction -Execute '{pyw}' -Argument '\"{launch}\" --run'; "
           "$t = New-ScheduledTaskTrigger -Daily -At 12:00; "
           "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries; "
           f"Register-ScheduledTask -TaskName '{TASK}' -Description 'Backup: backup diário' -Action $a -Trigger $t "
           "-Settings $s -Force | Out-Null")
    return "backup diário ligado (12:00, ou assim que o PC ligar)" if r.returncode == 0 else \
        f"falha ao ligar a agenda: {(r.stderr or r.stdout).strip()[:160]}"


def _notify_windows(title: str, body: str):
    """Notificacao do Windows pelo PowerShell (o texto vai por variavel de ambiente, nunca dentro do comando)."""
    cmd = ("$m = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime];"
           "$x = $m::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02); $t = $x.GetElementsByTagName('text');"
           "[void]$t.Item(0).AppendChild($x.CreateTextNode($env:RELIC_TITLE)); [void]$t.Item(1).AppendChild($x.CreateTextNode($env:RELIC_BODY));"
           "$m::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe')"
           ".Show([Windows.UI.Notifications.ToastNotification]::new($x))")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, timeout=30,
                       env={**os.environ, "RELIC_TITLE": title, "RELIC_BODY": body},
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass


def notify(title: str, body: str):
    if WIN:
        return _notify_windows(title, body)
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "-a", "Backup", "-i", APP_ID, title, body], capture_output=True)


def run_cli() -> int:
    """arasaka-relic --run (usado pela agenda): faz o backup sem janela."""
    cfg = Config()
    ok, why = dest_status(cfg["dest"])
    if not ok:
        notify("Backup não feito", why)
        print(why, file=sys.stderr)
        return 2
    try:
        s = run_backup(cfg, on_line=print)
    except Exception as e:  # noqa: BLE001
        notify("Backup falhou", str(e))
        print(e, file=sys.stderr)
        return 1
    notify("Backup feito" if s.status == "ok" else "Backup com avisos", f"{s.files} arquivos · {human(s.size)} novos")
    return 0 if s.status == "ok" else 1
