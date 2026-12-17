"""Windows ownership of this engine and every process it starts.

The lab retains the only persistent job handle. The service joins before
loading models, so closing the owner also kills a stuck private runner.
"""
import ctypes
from ctypes import wintypes
import os
import re

PREFIX = "Local\\KadrLab-"


def kernel():
    api=ctypes.WinDLL("kernel32",use_last_error=True)
    api.CreateJobObjectW.argtypes=[ctypes.c_void_p,wintypes.LPCWSTR];api.CreateJobObjectW.restype=wintypes.HANDLE
    api.OpenJobObjectW.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.LPCWSTR];api.OpenJobObjectW.restype=wintypes.HANDLE
    api.SetInformationJobObject.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD];api.SetInformationJobObject.restype=wintypes.BOOL
    api.AssignProcessToJobObject.argtypes=[wintypes.HANDLE,wintypes.HANDLE];api.AssignProcessToJobObject.restype=wintypes.BOOL
    api.GetCurrentProcess.argtypes=[];api.GetCurrentProcess.restype=wintypes.HANDLE
    api.TerminateJobObject.argtypes=[wintypes.HANDLE,wintypes.UINT];api.TerminateJobObject.restype=wintypes.BOOL
    api.CloseHandle.argtypes=[wintypes.HANDLE];api.CloseHandle.restype=wintypes.BOOL
    return api


class BasicLimits(ctypes.Structure):
    _fields_=[("user",ctypes.c_longlong),("job_user",ctypes.c_longlong),("flags",wintypes.DWORD),
              ("min_working",ctypes.c_size_t),("max_working",ctypes.c_size_t),("active",wintypes.DWORD),
              ("affinity",ctypes.c_size_t),("priority",wintypes.DWORD),("scheduling",wintypes.DWORD)]


class IOCounters(ctypes.Structure):
    _fields_=[(name,ctypes.c_ulonglong) for name in
              ("read_operations","write_operations","other_operations","read_bytes","write_bytes","other_bytes")]


class ExtendedLimits(ctypes.Structure):
    _fields_=[("basic",BasicLimits),("io",IOCounters),("process_memory",ctypes.c_size_t),
              ("job_memory",ctypes.c_size_t),("peak_process",ctypes.c_size_t),("peak_job",ctypes.c_size_t)]


def valid_name(name):
    return isinstance(name,str) and name.startswith(PREFIX) and re.fullmatch("[a-f0-9]{32}",name[len(PREFIX):])


class ProcessGroup:
    def __init__(self,instance_id=None,*,name=None):
        self.name=name if name is not None else PREFIX+instance_id
        if not valid_name(self.name): raise ValueError("Неверный идентификатор процесса движка.")
        self.handle=None
        if os.name!="nt": return
        self.api=kernel()
        if name is not None:
            self.handle=self.api.OpenJobObjectW(0x0008|0x0004,False,self.name)
        else:
            self.handle=self.api.CreateJobObjectW(None,self.name)
        if not self.handle: raise ctypes.WinError(ctypes.get_last_error())
        if name is None:
            limits=ExtendedLimits()
            limits.basic.flags=0x2000
            if not self.api.SetInformationJobObject(self.handle,9,ctypes.byref(limits),ctypes.sizeof(limits)):
                error=ctypes.get_last_error()
                self.close()
                raise ctypes.WinError(error)

    def terminate(self):
        if self.handle and not self.api.TerminateJobObject(self.handle,1):
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle=None


def join_group(name):
    if os.name!="nt": return
    if not valid_name(name): raise ValueError("Неверная группа процессов движка.")
    api=kernel()
    handle=api.OpenJobObjectW(0x0001,False,name)
    if not handle: raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not api.AssignProcessToJobObject(handle,api.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())
    finally: api.CloseHandle(handle)
