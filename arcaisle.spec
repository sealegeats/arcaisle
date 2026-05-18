# PyInstaller spec for ArcAisle — an ArcReact Tools project.
#
# Build with:   python -m PyInstaller arcaisle.spec
# Output:       dist/ArcAisle.exe   (Windows)
#               dist/ArcAisle       (macOS / Linux)
#
# The tricky part of bundling this app is recipe-scrapers' dependency
# chain. recipe-scrapers imports a per-site module by name at runtime, and
# its dependency `extruct` in turn pulls in lxml, rdflib, html5lib, pyrdfa3
# and others — much of which PyInstaller's static analysis can't see. If
# any of it is missed, recipe fetching dies silently on a background thread
# and the app appears to hang at "Fetching...". So we explicitly collect
# *everything* — submodules AND data files AND hidden imports — for the
# whole chain, not just recipe_scrapers itself.

from PyInstaller.utils.hooks import (collect_submodules, collect_data_files,
                                     collect_all)

# Packages whose contents must be fully bundled. recipe_scrapers and extruct
# are the dynamic-import offenders; the rest are extruct's dependency tree,
# listed explicitly so a missed transitive import can't break fetching.
_BUNDLE = [
    "recipe_scrapers",
    "extruct",
    "lxml",
    "rdflib",
    "html5lib",
    "pyrdfa3",
    "mf2py",
    "w3lib",
    "html_text",
    "isodate",
    "jstyleson",
    "lxml_html_clean",
]

hidden = []
datas = []
binaries = []
for pkg in _BUNDLE:
    # collect_all returns (datas, binaries, hiddenimports) for a package —
    # the most thorough way to make sure nothing is left behind.
    try:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
        datas += pkg_datas
        binaries += pkg_binaries
        hidden += pkg_hidden
    except Exception:
        # If a package isn't present collect_all can raise; fall back to
        # just collecting submodules so the build still proceeds.
        hidden += collect_submodules(pkg)

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ArcAisle",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    # TEMPORARILY True so that if any import is still missing, the error
    # prints in a console window instead of the app hanging silently.
    # Once a built .exe fetches a recipe correctly, flip this back to
    # False and rebuild for the final, console-free version.
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # To give the .exe a custom icon, drop an icon.ico in the project root
    # and uncomment the next line:
    # icon="icon.ico",
)
