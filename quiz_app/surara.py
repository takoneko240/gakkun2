"""Chrome で「すらら」のタブが開いているかを調べる。

Chrome のウィンドウタイトルには選択中のタブ名しか出ないので、
アクセシビリティ (MSAA / IAccessible) でタブ一覧をたどってタブ名を読む。
追加ライブラリなしで動くよう、IAccessible は ctypes で直接呼び出す。
"""

import ctypes
import threading
import time
from ctypes import wintypes

from .applog import logger

CHROME_CLASS = "Chrome_WidgetWin_1"
OBJID_CLIENT = -4
CHILDID_SELF = 0
ROLE_SYSTEM_DOCUMENT = 0x0F
ROLE_SYSTEM_PAGETAB = 0x25
VT_I4 = 3
VT_DISPATCH = 9
MAX_DEPTH = 15

# IAccessible の vtable 番号（IUnknown 3 + IDispatch 4 のあと）
_RELEASE = 2
_QUERY_INTERFACE = 0
_GET_ACC_CHILD_COUNT = 8
_GET_ACC_NAME = 10
_GET_ACC_ROLE = 13

_user32 = ctypes.windll.user32
_oleacc = ctypes.oledll.oleacc
_oleaut32 = ctypes.windll.oleaut32
_ole32 = ctypes.windll.ole32


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text):
    g = GUID()
    _ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
    return g


IID_IACCESSIBLE = _guid("{618736E0-3C3D-11CF-810C-00AA00389B71}")


class _VariantValue(ctypes.Union):
    _fields_ = [
        ("lVal", ctypes.c_long),
        ("pdispVal", ctypes.c_void_p),
        ("_pad", ctypes.c_byte * 16),
    ]


class VARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("r1", ctypes.c_ushort),
        ("r2", ctypes.c_ushort),
        ("r3", ctypes.c_ushort),
        ("value", _VariantValue),
    ]


_oleaut32.VariantClear.argtypes = [ctypes.POINTER(VARIANT)]
_oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
_oleacc.AccessibleObjectFromWindow.argtypes = [
    wintypes.HWND, wintypes.DWORD, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p),
]
_oleacc.AccessibleChildren.argtypes = [
    ctypes.c_void_p, ctypes.c_long, ctypes.c_long, ctypes.POINTER(VARIANT), ctypes.POINTER(ctypes.c_long),
]


def _method(ptr, index, restype, *argtypes):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtable[index])


def _release(ptr):
    if ptr:
        _method(ptr, _RELEASE, ctypes.c_ulong)(ptr)


def _self_variant():
    v = VARIANT()
    v.vt = VT_I4
    v.value.lVal = CHILDID_SELF
    return v


def _child_count(acc):
    count = ctypes.c_long()
    hr = _method(acc, _GET_ACC_CHILD_COUNT, ctypes.c_long, ctypes.POINTER(ctypes.c_long))(
        acc, ctypes.byref(count),
    )
    return count.value if hr == 0 else 0


def _role(acc):
    result = VARIANT()
    hr = _method(acc, _GET_ACC_ROLE, ctypes.c_long, VARIANT, ctypes.POINTER(VARIANT))(
        acc, _self_variant(), ctypes.byref(result),
    )
    role = result.value.lVal if hr == 0 and result.vt == VT_I4 else None
    _oleaut32.VariantClear(ctypes.byref(result))
    return role


def _name(acc):
    bstr = ctypes.c_void_p()
    hr = _method(acc, _GET_ACC_NAME, ctypes.c_long, VARIANT, ctypes.POINTER(ctypes.c_void_p))(
        acc, _self_variant(), ctypes.byref(bstr),
    )
    if hr != 0 or not bstr.value:
        return ""
    text = ctypes.wstring_at(bstr.value)
    _oleaut32.SysFreeString(bstr)
    return text


def _query_accessible(dispatch):
    out = ctypes.c_void_p()
    hr = _method(dispatch, _QUERY_INTERFACE, ctypes.c_long, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(
        dispatch, ctypes.byref(IID_IACCESSIBLE), ctypes.byref(out),
    )
    return out.value if hr == 0 else None


def _children(acc):
    """子要素の IAccessible ポインタ一覧（呼び出し側で release する）。"""
    count = _child_count(acc)
    if count <= 0:
        return []
    array = (VARIANT * count)()
    obtained = ctypes.c_long()
    try:
        _oleacc.AccessibleChildren(acc, 0, count, array, ctypes.byref(obtained))
    except OSError:
        return []
    result = []
    for i in range(obtained.value):
        v = array[i]
        if v.vt == VT_DISPATCH and v.value.pdispVal:
            child = _query_accessible(v.value.pdispVal)
            if child:
                result.append(child)
        _oleaut32.VariantClear(ctypes.byref(v))
    return result


def _collect_tab_names(acc, depth, names):
    for child in _children(acc):
        try:
            if depth >= MAX_DEPTH:
                continue
            role = _role(child)
            if role == ROLE_SYSTEM_DOCUMENT:
                # ページの中身はたどらない（重いうえにタブ名とは関係ない）
                continue
            if role == ROLE_SYSTEM_PAGETAB:
                names.append(_name(child))
                continue
            _collect_tab_names(child, depth + 1, names)
        finally:
            _release(child)


def _chrome_windows():
    windows = []

    def callback(hwnd, _):
        class_name = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, class_name, 256)
        if class_name.value == CHROME_CLASS and _user32.IsWindowVisible(hwnd) \
                and _user32.GetWindowTextLengthW(hwnd) > 0:
            windows.append(hwnd)
        return True

    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.EnumWindows(proto(callback), 0)
    return windows


def _window_title(hwnd):
    length = _user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def chrome_tab_names():
    """起動中の Chrome の全ウィンドウのタブ名一覧。Chrome が無ければ空。

    呼び出すスレッドで COM を初期化しておくこと。
    """
    names = []
    for hwnd in _chrome_windows():
        acc = ctypes.c_void_p()
        try:
            _oleacc.AccessibleObjectFromWindow(
                hwnd, OBJID_CLIENT & 0xFFFFFFFF, ctypes.byref(IID_IACCESSIBLE), ctypes.byref(acc),
            )
        except OSError:
            continue
        try:
            window_names = []
            _collect_tab_names(acc.value, 0, window_names)
            if not window_names:
                # タブ一覧が読めなかったときは、選択中のタブ名が入るウィンドウタイトルで代用する
                window_names.append(_window_title(hwnd))
            names.extend(window_names)
        finally:
            _release(acc.value)
    return names


def is_tab_open(keyword):
    """keyword をタブ名に含む Chrome のタブがあれば True。調べられないときは False。"""
    if not keyword:
        return False
    try:
        return any(keyword in name for name in chrome_tab_names())
    except Exception:
        logger.exception("Chrome のタブ確認に失敗しました")
        return False


class TabWatcher:
    """keyword を含むタブがあるかを別スレッドで定期的に調べる。

    1回の確認に1秒以上かかることがあるので、Tk のメインスレッドでは調べず、
    結果を active に入れておく。

    タブを開きっぱなしにして出題を止め続けるさぼりを防ぐため、タブが続けて
    max_minutes 分以上開いていたら止めるのをやめる（should_pause が False になる）。
    タブを閉じると経過時間はリセットされる。
    """

    def __init__(self, keyword, interval_seconds, max_minutes=0, clock=time.monotonic):
        self.keyword = keyword
        self.interval_seconds = max(1, interval_seconds)
        self.max_seconds = max(0, max_minutes) * 60
        self.clock = clock
        # 最初の確認が終わるまでは「あり」とみなし、起動直後に出題してしまわないようにする。
        self.active = bool(keyword)
        self.active_since = clock()
        self._limit_logged = False

    def start(self):
        if not self.keyword:
            return
        threading.Thread(target=self._run, daemon=True).start()

    def should_pause(self):
        if not self.active:
            return False
        if self.max_seconds and self.clock() - self.active_since >= self.max_seconds:
            if not self._limit_logged:
                self._limit_logged = True
                logger.info(
                    "「%s」のタブが %d 分以上開いたままなので出題を再開します",
                    self.keyword, self.max_seconds // 60,
                )
            return False
        return True

    def update(self, active, first=False):
        if active and (first or not self.active):
            self.active_since = self.clock()
            self._limit_logged = False
        if active != self.active or (first and active):
            logger.info(
                "「%s」のタブ: %s", self.keyword,
                "あり（出題を止めます）" if active else "なし（出題を再開します）",
            )
        self.active = active

    def _run(self):
        _ole32.CoInitialize(None)
        first = True
        while True:
            self.update(is_tab_open(self.keyword), first)
            first = False
            time.sleep(self.interval_seconds)
