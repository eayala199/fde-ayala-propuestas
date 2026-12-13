"""Los tests escriben el log del RAG en una carpeta temporal, nunca en logs/ del repositorio.

Va acá porque rag.py configura el archivo de log al importarse, antes que cualquier fixture.
"""

import os
import tempfile

os.environ.setdefault("CARPETA_LOGS", tempfile.mkdtemp(prefix="logs_rag_"))
