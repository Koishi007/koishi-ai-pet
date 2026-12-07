"""粘贴与拖入共用同一个入口：剪贴板里的文件按路径走，位图先落成临时文件。"""

import os
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import pet.ui.pet_window as pet_window_module
from pet.ui.pet_window import PetWindow


@pytest.fixture
def qt_app():
    return QApplication.instance() or QApplication([])


class _Mime:
    def __init__(self, paths):
        self._paths = paths

    def hasUrls(self):
        return bool(self._paths)

    def urls(self):
        return [SimpleNamespace(isLocalFile=lambda path=path: True,
                                toLocalFile=lambda path=path: path)
                for path in self._paths]


class _Clipboard:
    def __init__(self, mime=None, image=None):
        self._mime = mime
        self._image = image

    def mimeData(self):
        return self._mime

    def image(self):
        return self._image


def _window(monkeypatch, clipboard):
    """只装配粘贴路径需要的部分：功能开关、鼠标穿透与文件入口。"""
    monkeypatch.setattr(pet_window_module, "QApplication",
                        SimpleNamespace(clipboard=lambda: clipboard))
    dropped = []
    window = SimpleNamespace(
        _mouse_penetration=False,
        _paste_path="",
        _file_drop=SimpleNamespace(handle_drop=dropped.append),
    )
    window._file_drop_state = lambda: (True, False)
    window._save_pasted_image = lambda image: PetWindow._save_pasted_image(window, image)
    return window, dropped


def test_paste_files_goes_through_the_drop_entry(qt_app, monkeypatch):
    clipboard = _Clipboard(mime=_Mime([os.path.normpath("C:/tmp/note.txt")]))
    window, dropped = _window(monkeypatch, clipboard)

    PetWindow._paste_files(window)

    assert dropped == [[os.path.normpath("C:/tmp/note.txt")]]


def test_paste_bitmap_is_saved_then_dropped(qt_app, monkeypatch):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    clipboard = _Clipboard(mime=_Mime([]), image=image)
    window, dropped = _window(monkeypatch, clipboard)

    PetWindow._paste_files(window)

    assert len(dropped) == 1
    path = dropped[0][0]
    assert path.endswith(".png") and os.path.exists(path)
    os.remove(path)


def test_paste_ignores_empty_clipboard(qt_app, monkeypatch):
    window, dropped = _window(monkeypatch, _Clipboard())
    PetWindow._paste_files(window)
    assert dropped == []