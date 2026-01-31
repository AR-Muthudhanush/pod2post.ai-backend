# backend/api/dll_where.py
import ctypes
from ctypes import wintypes
import sys

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

GetModuleHandleW = kernel32.GetModuleHandleW
GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
GetModuleHandleW.restype  = wintypes.HMODULE

GetModuleFileNameW = kernel32.GetModuleFileNameW
GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
GetModuleFileNameW.restype  = wintypes.DWORD

def _module_path(dll_name: str) -> str:
    h = GetModuleHandleW(dll_name)
    if not h:
        return "NOT LOADED"
    buf = ctypes.create_unicode_buffer(32768)
    n = GetModuleFileNameW(h, buf, len(buf))
    if n == 0:
        return "UNKNOWN (GetModuleFileNameW failed)"
    return buf.value

def probe():
    print("Python:", sys.executable)
    for dll in ["cudnn64_9.dll", "cublas64_12.dll", "cudart64_12.dll"]:
        try:
            ctypes.WinDLL(dll)  # ensure loaded
        except Exception as e:
            print(f"{dll} -> FAIL load: {e}")
            continue
        print(f"{dll} -> { _module_path(dll) }")
