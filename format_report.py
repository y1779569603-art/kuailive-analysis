"""Run the bundled XLSX formatter with a Windows-only POSIX-mode compatibility shim."""
import os
import runpy
import sys

if os.name=='nt' and not hasattr(os,'fchmod'):
    # Windows has no POSIX file modes; the helper's Unix mode-copy step is irrelevant.
    os.fchmod=lambda fd, mode: None
sys.argv=sys.argv[1:]
# The bundled print helper settles scoped Print_Area/Print_Titles order on pass two.
for _ in range(2):
    runpy.run_path(sys.argv[0],run_name='__main__')
