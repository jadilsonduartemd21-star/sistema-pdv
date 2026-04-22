"""
Rode este script UMA VEZ no Railway via console para restaurar o banco:
  python restore_db.py

Ele copia data/pdv.sqlite3 para o volume persistente (PDV_DATABASE).
"""
import os
import shutil
from pathlib import Path

src = Path(__file__).parent / "data" / "pdv.sqlite3"
dst = os.environ.get("PDV_DATABASE", "")

if not dst:
    print("PDV_DATABASE nao definida. Nada feito.")
elif not src.exists():
    print(f"Banco origem nao encontrado: {src}")
else:
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    print(f"Banco copiado: {src} -> {dst}")
