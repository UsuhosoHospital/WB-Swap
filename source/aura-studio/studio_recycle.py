"""Recycle only through Explorer. No permanent-delete fallback."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import site

# The development app runs without modifying the system Python installation.
_vendor = Path(__file__).resolve().parents[1] / 'resource-finder/deps/win-shell'
if _vendor.is_dir():
    site.addsitedir(str(_vendor))

import pythoncom
import winerror
from win32com.server.exception import COMException
from win32com.server.policy import DesignatedWrapPolicy
from win32com.shell import shell, shellcon

FOFX_RECYCLEONDELETE = 0x00080000
FOFX_ADDUNDORECORD = 0x20000000


class _RecycleOnly(DesignatedWrapPolicy):
    _com_interfaces_ = [shell.IID_IFileOperationProgressSink]
    _public_methods_ = ['PreDeleteItem', 'PostDeleteItem']

    def __init__(self):
        self._wrap_(self)
        self.recycled = []

    def PreDeleteItem(self, flags, item):
        if not flags & shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE:
            raise COMException(desc='휴지통을 사용할 수 없습니다.', scode=winerror.E_ABORT)

    def PostDeleteItem(self, flags, item, result, recycled):
        if result >= 0 and recycled is not None:
            self.recycled.append(recycled.GetDisplayName(shellcon.SHGDN_FORPARSING))


def recycle(paths):
    paths = list(paths)
    if not paths:
        return []
    # Never borrow or uninitialize the caller's apartment. The Shell operation
    # and its callback sink must be created, invoked and released on one STA.
    with ThreadPoolExecutor(1,thread_name_prefix='studio-recycle') as worker:
        return worker.submit(_in_sta,paths).result()


def _in_sta(paths):
    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    try:
        return _perform(paths)
    finally:
        pythoncom.CoUninitialize()


def _perform(paths):
    operation = pythoncom.CoCreateInstance(shell.CLSID_FileOperation, None,
                                          pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IFileOperation)
    operation.SetOperationFlags(FOFX_RECYCLEONDELETE | FOFX_ADDUNDORECORD |
                                shellcon.FOFX_EARLYFAILURE | shellcon.FOF_NOERRORUI |
                                shellcon.FOF_NOCONFIRMATION | shellcon.FOF_SILENT)
    progress = _RecycleOnly()
    sink = pythoncom.WrapObject(progress, shell.IID_IFileOperationProgressSink)
    for path in paths:
        item = shell.SHCreateItemFromParsingName(str(path), None, shell.IID_IShellItem)
        operation.DeleteItem(item, sink)
    operation.PerformOperations()
    if operation.GetAnyOperationsAborted() or len(progress.recycled) != len(paths):
        raise OSError('휴지통으로 이동하지 못했습니다.')
    return progress.recycled
