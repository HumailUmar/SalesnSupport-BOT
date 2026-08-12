from pathlib import Path

f = Path("src/services/auth_service.py")
lines = f.read_text(encoding="utf-8").splitlines()
for i in range(415, 435):
    print(f"{i+1}: {repr(lines[i])}")
