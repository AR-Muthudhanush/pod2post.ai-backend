# backend/api/cuda_bootstrap.py
import os
import site
from pathlib import Path

def bootstrap_cuda_dll_search():
    # We want: <venv>\Lib\site-packages\torch\lib
    sp_list = site.getsitepackages()
    site_pkgs = None
    for p in sp_list:
        if p.lower().endswith("lib\\site-packages") or p.lower().endswith("lib/site-packages"):
            site_pkgs = Path(p)
            break

    if site_pkgs is None:
        # fallback: second entry usually is site-packages
        site_pkgs = Path(sp_list[-1])

    torch_lib = site_pkgs / "torch" / "lib"

    if torch_lib.exists():
        # best method on Windows
        try:
            os.add_dll_directory(str(torch_lib))
        except Exception:
            pass

        # also prepend PATH as fallback
        os.environ["PATH"] = str(torch_lib) + os.pathsep + os.environ.get("PATH", "")

        print("✅ Added DLL dir:", torch_lib)
    else:
        print("⚠️ torch lib not found:", torch_lib)
