"""产地快打 — 应用路径解析。"""

import os
import shutil
import sys


PACKAGED_DATA_DIR = r"C:\moshidadan"
DATA_DIR_ENV = "MOSHIDADAN_DATA_DIR"
MIGRATION_MARKER = ".migration_v1_completed"
LEGACY_RUNTIME_FILES = (
    "config.json",
    "config.json.corrupted",
    "collected_data.json",
    "admin_data.json",
)


def is_frozen() -> bool:
    """是否运行在 PyInstaller 打包后的可执行文件中。"""
    return bool(getattr(sys, "frozen", False))


def app_dir() -> str:
    """返回程序目录，仅用于只读资源和旧版文件迁移来源。"""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def data_dir() -> str:
    """返回统一可写数据目录，不存在时自动创建。

    打包后默认使用 C:\\moshidadan。源码运行和测试默认仍使用项目目录，
    可通过 MOSHIDADAN_DATA_DIR 显式覆盖。
    """
    override = str(os.environ.get(DATA_DIR_ENV, "") or "").strip()
    if override:
        target = os.path.abspath(os.path.expanduser(override))
    elif is_frozen():
        target = PACKAGED_DATA_DIR
    else:
        target = app_dir()
    os.makedirs(target, exist_ok=True)
    return target


def migrate_legacy_data_files(target_dir=None, legacy_dir=None) -> list:
    """首次运行将旧版运行文件复制到统一目录，保留源文件。"""
    target = os.path.abspath(target_dir or data_dir())
    legacy = os.path.abspath(legacy_dir or app_dir())
    if os.path.normcase(target) == os.path.normcase(legacy):
        return []

    os.makedirs(target, exist_ok=True)
    marker = os.path.join(target, MIGRATION_MARKER)
    if os.path.exists(marker):
        return []

    copied = []
    for name in LEGACY_RUNTIME_FILES:
        source = os.path.join(legacy, name)
        destination = os.path.join(target, name)
        if not os.path.isfile(source) or os.path.exists(destination):
            continue
        try:
            shutil.copy2(source, destination)
            copied.append(name)
        except OSError:
            continue

    try:
        with open(marker, "w", encoding="utf-8") as f:
            f.write("迁移完成\n")
            for name in copied:
                f.write(name + "\n")
    except OSError:
        pass
    return copied


def resource_path(relative: str) -> str:
    """返回打包内只读资源路径。"""
    if is_frozen():
        base = getattr(sys, "_MEIPASS", app_dir())
        return os.path.join(base, relative)
    return os.path.join(app_dir(), relative)
