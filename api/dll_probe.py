# backend/api/dll_probe.py
import ctypes
import ctypes.util
from pathlib import Path
import sys

def _try_load(name: str):
    try:
        lib = ctypes.CDLL(name)
        return lib._name
    except Exception as e:
        return f"FAIL: {e}"

def probe():
    print("Python:", sys.executable)
    print("cudnn64_9.dll ->", _try_load("cudnn64_9.dll"))
    print("cublas64_12.dll ->", _try_load("cublas64_12.dll"))
    print("cudart64_12.dll ->", _try_load("cudart64_12.dll"))
