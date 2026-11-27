"""定位 P01 静态构建目录与入口 HTML。"""
from pathlib import Path


def static_dir() -> Path:
    return Path(__file__).resolve().parent / 'static'


def index_file() -> Path:
    return static_dir() / 'index.html'
