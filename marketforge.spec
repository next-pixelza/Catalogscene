# PyInstaller spec: `pyinstaller marketforge.spec`
import sys
from PyInstaller.utils.hooks import collect_submodules, collect_all
datas = [("app/static", "app/static"), ("app/rules", "app/rules"), (".env.example", ".")]
hidden = collect_submodules("uvicorn") + collect_submodules("app") + ["multipart", "python_multipart"]
for pkg in ("anthropic", "openpyxl", "pypdf"):
    d, b, h = collect_all(pkg); datas += d; hidden += h
a = Analysis(["launcher.py"], datas=datas, hiddenimports=hidden, excludes=["psycopg2", "pkg_resources", "setuptools", "scipy", "numpy", "pandas", "matplotlib", "lxml", "IPython", "pytest", "PyQt5", "PyQt6", "PySide6", "docutils", "sphinx"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="MarketForge", console=False, strip=True,
          icon=("icon.ico" if sys.platform == "win32" else None))
coll = COLLECT(exe, a.binaries, a.datas, name="MarketForge")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="MarketForge.app", bundle_identifier="com.marketforge.app")
