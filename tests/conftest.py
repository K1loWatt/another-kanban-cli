import os
import tempfile

# Los tests no deben tocar ~/.akc (config ni log): AKC_HOME a una carpeta
# temporal antes de importar akc.
os.environ["AKC_HOME"] = tempfile.mkdtemp(prefix="akc-test-home-")
