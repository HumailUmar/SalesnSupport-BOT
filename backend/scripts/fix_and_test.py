import sys
from pathlib import Path
import subprocess

BASE_DIR = Path("src")

fixes = [
    ("services/agents/internal_tools/document_tools.py", "                from src.services.document_generation_service import DocumentGenerationService", "        from src.services.document_generation_service import DocumentGenerationService"),
]

for rel, old, new in fixes:
    fp = BASE_DIR / rel
    if fp.exists():
        content = fp.read_text(encoding="utf-8")
        if old in content:
            fp.write_text(content.replace(old, new), encoding="utf-8")
            print(f"Fixed {rel}")

files = [
    "services/agents/chat_service.py",
    "services/agents/context_file_processor.py",
    "services/agents/conversation_memory_service.py",
    "services/agents/creator_profile_service.py",
    "services/agents/internal_tools/document_tools.py",
    "services/agents/internal_tools/followup_tools.py",
    "services/agents/internal_tools/image_generation_tools.py",
    "services/agents/internal_tools/platform_tools.py",
    "services/agents/internal_tools/spawn_agent_tool.py",
    "services/agents/internal_tools/twitter_tools.py"
]

for f in files:
    r = subprocess.run([sys.executable, '-m', 'py_compile', str(BASE_DIR / f)], capture_output=True, text=True)
    if r.returncode == 0:
        print(f"OK: {f}")
    else:
        print(f"ERR {f}: {r.stderr.strip().split(chr(10))[-1]}")

