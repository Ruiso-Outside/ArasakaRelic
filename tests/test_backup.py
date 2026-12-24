"""Backup, hardlinks, limite de fotos e restauracao numa pasta pessoal de teste.   python tests/test_backup.py"""
import os
import sys
import tempfile
import time
from pathlib import Path

T = Path(tempfile.mkdtemp())
home, dest = T / "home", T / "dest"
(home / "Documentos" / "sub").mkdir(parents=True)
(home / ".config" / "arasaka-holo").mkdir(parents=True)
dest.mkdir()
(home / "Documentos" / "a.txt").write_text("um")
(home / "Documentos" / "sub" / "b.txt").write_text("dois")
(home / ".config" / "arasaka-holo" / "identity.key").write_text("chave")
(home / ".config" / "user-dirs.dirs").write_text('XDG_DOCUMENTS_DIR="$HOME/Documentos"\n')
os.environ.update(HOME=str(home), ARASAKA_RELIC_HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                  XDG_DATA_HOME=str(home / ".local/share"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from arasaka_relic import core as C  # noqa: E402

cfg = C.Config()
cfg["dest"], cfg["keep"] = str(dest), 2
s1 = C.run_backup(cfg)
time.sleep(1.1)
(home / "Documentos" / "a.txt").write_text("mudou")
s2 = C.run_backup(cfg)
assert s1.status == s2.status == "ok"
same = lambda p: os.stat(s1.path / p).st_ino == os.stat(s2.path / p).st_ino  # noqa: E731
assert same("Documentos/sub/b.txt"), "arquivo igual devia ser hardlink"
assert not same("Documentos/a.txt"), "arquivo mudado devia ser copia nova"
assert (s2.path / ".config/arasaka-holo/identity.key").read_text() == "chave"
time.sleep(1.1)
C.run_backup(cfg)
assert len(C.list_snapshots(cfg["dest"])) == 2, "limite de fotos"
(home / "Documentos" / "sub" / "b.txt").unlink()
last = C.list_snapshots(cfg["dest"])[0]
C.restore(last.path, last.path / "Documentos/sub/b.txt")
assert (home / "Documentos" / "sub" / "b.txt").read_text() == "dois"

# copia em Python (a do Windows, sem rsync): a mesma foto com hardlinks, exclusoes e restauracao
os.environ["ARASAKA_RELIC_NO_RSYNC"] = "1"
dest2 = T / "dest2"
dest2.mkdir()
(home / "Documentos" / "lixo.tmp").write_text("x")
cfg["dest"] = str(dest2)
p1 = C.run_backup(cfg)
time.sleep(1.1)
(home / "Documentos" / "a.txt").write_text("de novo")
p2 = C.run_backup(cfg)
assert p1.status == p2.status == "ok"
same2 = lambda p: os.stat(p1.path / p).st_ino == os.stat(p2.path / p).st_ino  # noqa: E731
assert same2("Documentos/sub/b.txt"), "copia em Python: arquivo igual devia ser hardlink"
assert not same2("Documentos/a.txt") and (p2.path / "Documentos/a.txt").read_text() == "de novo"
assert not (p2.path / "Documentos/lixo.tmp").exists(), "*.tmp fica fora"
(home / "Documentos" / "sub" / "b.txt").unlink()
C.restore(p2.path, p2.path / "Documentos/sub")
assert (home / "Documentos" / "sub" / "b.txt").read_text() == "dois"

# arquivo preso todo dia: a parcial aproveita a anterior (hardlinks) e nao se acumula para sempre
real, fail = C.shutil.copy2, {"on": True}


def stuck(a, b, **k):
    if fail["on"] and Path(a).name == "preso.db":
        raise PermissionError(a)
    return real(a, b, **k)


C.shutil.copy2 = stuck
(home / "Documentos" / "preso.db").write_text("x")
old = dest2 / "ArasakaRelic" / C.machine_name() / ".parcial-2020-01-01_000000"
old.mkdir()
parts = []
for _ in range(4):
    time.sleep(1.1)
    parts.append(C.run_backup(cfg))
assert all(p.status == "parcial" for p in parts)
ino = lambda p: os.stat(p.path / "Documentos/sub/b.txt").st_ino  # noqa: E731
assert ino(parts[-1]) == ino(parts[-2]), "parcial devia aproveitar a foto anterior"
snaps = C.list_snapshots(cfg["dest"])
assert [s.status for s in snaps] == ["parcial", "parcial", "ok", "ok"], "no maximo 2 parciais e as 2 completas ficam"
assert not old.exists(), "resto de backup interrompido devia sair"
fail["on"] = False
time.sleep(1.1)
C.run_backup(cfg)
assert [s.status for s in C.list_snapshots(cfg["dest"])] == ["ok", "ok"], "com uma completa nova, as parciais saem"
# nome muito longo (mais de 260 letras no Windows) e arquivo so de leitura, como os do .git: copia, aproveita e apaga
deep = home / "Documentos" / ("n" * 60) / ("o" * 60) / ("p" * 60) / ("q" * 60)
C.long_path(deep).mkdir(parents=True)
C.long_path(deep / "fundo.txt").write_text("fundo")
os.chmod(C.long_path(deep / "fundo.txt"), 0o444)
time.sleep(1.1)
z = C.run_backup(cfg)
assert z.status == "ok" and C.long_path(z.path / deep.relative_to(home) / "fundo.txt").read_text() == "fundo"
C.delete_snapshot(z)
assert not z.path.exists()
print("OK: backup, hardlinks, limite de fotos e restauracao (rsync e copia em Python)")
