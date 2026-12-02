"""Test dymny dla `scripts/_zrzuty_stany.py`.

`zrzuty_gui.py` sam NIE ma testu i nie może go łatwo dostać: jego własny
docstring mówi wprost, że przy samym IMPORCIE zasila piaskownicę kopią
`dane/eliczydlo.db` i uruchamia `QApplication.exec` — nie da się go
zaimportować w `pytest` bez odpalenia całego, blokującego biegu ze
zrzutami. Dlatego wydzieliła zasiew wariantów stanu 3 i stanu 6
do osobnego modułu (`_zrzuty_stany.py`) BEZ efektów ubocznych przy
imporcie — ten plik testuje TEN moduł, nie fotografuje niczego i nie
dotyka Qt.
"""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path
from types import ModuleType

import httpx
import pytest

#: `scripts/` celowo NIE jest pakietem (ten sam powód i ten sam wzorzec co
#: `test_scripts_sprawdz_makiety.py`) — ładowanie po ścieżce, nie `import`.
SCIEZKA_MODULU = Path(__file__).resolve().parent.parent / "scripts" / "_zrzuty_stany.py"


def _zaladuj_modul() -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location("_zrzuty_stany", SCIEZKA_MODULU)
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    specyfikacja.loader.exec_module(modul)
    return modul


zrzuty_stany = _zaladuj_modul()


# --- utworz_baze_pusta (stan 3, pusty pierwotny) ---


def test_utworz_baze_pusta_tworzy_plik(tmp_path: Path) -> None:
    sciezka = tmp_path / "dane" / "pusta.db"
    zrzuty_stany.utworz_baze_pusta(sciezka)
    assert sciezka.exists()


def test_utworz_baze_pusta_jest_zmigrowana(tmp_path: Path) -> None:
    sciezka = tmp_path / "pusta.db"
    zrzuty_stany.utworz_baze_pusta(sciezka)

    conn = sqlite3.connect(sciezka)
    try:
        liczba_migracji = conn.execute(
            "SELECT COUNT(*) FROM schema_migrations"
        ).fetchone()[0]
    finally:
        conn.close()
    assert liczba_migracji > 0, "baza ma być zmigrowana do ostatniej wersji"


def test_utworz_baze_pusta_bez_ani_jednego_wiersza_zasiewu(tmp_path: Path) -> None:
    """Stan 3 (pusty pierwotny, 
    rozdz. 3) różni się od stanu 2 WYŁĄCZNIE brakiem danych — tabele,
    które prawdziwy `_zasiej` w `zrzuty_gui.py` wypełnia przykładami
    `DEMO —`, mają tu zostać puste."""
    sciezka = tmp_path / "pusta.db"
    zrzuty_stany.utworz_baze_pusta(sciezka)

    conn = sqlite3.connect(sciezka)
    try:
        for tabela in ("faktura_zakupu", "faktura_sprzedazy", "kontrahenci_cache"):
            liczba = conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]
            assert liczba == 0, f"{tabela} ma być pusta na starcie stanu 3"
    finally:
        conn.close()


def test_utworz_baze_pusta_jest_idempotentna(tmp_path: Path) -> None:
    """Migracje są idempotentne (`db.migruj` pomija wersje już
    zastosowane) — drugie wywołanie na tej samej ścieżce ma się powieść,
    nie wywrócić `sqlite3.OperationalError`."""
    sciezka = tmp_path / "pusta.db"
    zrzuty_stany.utworz_baze_pusta(sciezka)
    zrzuty_stany.utworz_baze_pusta(sciezka)  # nie ma rzucić


# --- pull_ksef_zerwany (stan 6, usługa zewnętrzna niedostępna) ---


def test_pull_ksef_zerwany_rzuca_transport_error() -> None:
    """`screens/faktury_zakup.py::_blad` odróżnia stan 6 od stanu 5 przez
    `isinstance(wyjatek, httpx.TransportError)` — podmiennik ma rzucać
    DOKŁADNIE tę rodzinę, inaczej zrzut wylądowałby na oknie błędu
    domenowego zamiast na zdaniu o niedostępnej usłudze."""
    with pytest.raises(httpx.TransportError):
        zrzuty_stany.pull_ksef_zerwany()


def test_pull_ksef_zerwany_jest_connect_error(tmp_path: Path) -> None:
    del tmp_path  # nieużywane — sygnatura testu spójna z resztą pliku
    with pytest.raises(httpx.ConnectError):
        zrzuty_stany.pull_ksef_zerwany()


def test_pull_ksef_zerwany_ignoruje_argumenty_watku_bazy() -> None:
    """`WatekBazy.run` (`gui/watek_bazy.py`) woła KAŻDE polecenie jako
    `polecenie(cfg, conn, *args, kontekst=..., **kwargs)` — podmiennik ma
    się wywrócić WYŁĄCZNIE zamierzonym `httpx.ConnectError`, nigdy
    `TypeError` o niespodziewanym argumencie zaplecza."""
    with pytest.raises(httpx.ConnectError):
        zrzuty_stany.pull_ksef_zerwany(
            "cfg-placeholder",
            "conn-placeholder",
            "dodatkowy-argument",
            kontekst="kontekst-placeholder",
            opis="DEMO",
            srodowisko="test",
        )
