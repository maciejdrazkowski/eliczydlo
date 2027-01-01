import importlib.util
import sys
from pathlib import Path

import pytest

# src/ na sys.path, żeby `import eliczydlo` działało bez instalacji —
# w praktyce pakiet jest zainstalowany editable (`pip install -e .`),
# ale to nie zaszkodzi w innych środowiskach uruchomieniowych.
sys.path.insert(0, str(Path(__file__).parent.parent))

from tests.uklad import czy_nowy  # noqa: E402


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Testy z markerem `windows` (prawdziwe DPAPI, `schtasks`) poza
    Windows są POMIJANE z jawnym powodem, a nie cicho odznaczane: licznik
    „skipped” w raporcie serwera ma pokazać, ile dowodu zostało na
    laptopie."""
    if sys.platform == "win32":
        return
    powod = pytest.mark.skip(
        reason=f"wymaga Windows (DPAPI/schtasks), a system to {sys.platform}"
    )
    for item in items:
        if "windows" in item.keywords:
            item.add_marker(powod)


def pytest_configure(config: pytest.Config) -> None:
    """Stara wtyczka (`tests.stare_fikstury`) i zapadka Qt ładują się tylko wtedy,
    gdy bieg obejmuje stare testy.

    Stary pakiet `eliczydlo` nie może wejść do procesu biegu nowych katalogów,
    więc wtyczka nie ładuje się dla nich wcale. Bieg bez argumentów bierze cały
    `tests/`, czyli obejmuje też stare testy."""
    cele = [config.invocation_params.dir / argument.split("::", 1)[0] for argument in config.args]
    if cele and all(czy_nowy(cel) for cel in cele):
        return
    config.pluginmanager.import_plugin("tests.stare_fikstury")
    # Serwer bez extras `gui` zbiera testy bez importu Qt, a każdy plik testów GUI
    # pomija się sam (`pytest.importorskip` + marker `gui`). Wtyczka Qt więc
    # ładuje się tylko z PySide6.
    if importlib.util.find_spec("PySide6") is not None:
        config.pluginmanager.import_plugin("tests.gui.fikstury_qt")
