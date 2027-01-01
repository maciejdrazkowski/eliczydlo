"""Ślad odtworzenia w kopii przy uszkodzonej nowej bazie.

Kopia, która niesie ślad tego samego polecenia z tymi samymi danymi, przenosi go razem z plikiem. Kopia ze
śladem innych danych odmawia przed odsunięciem uszkodzonej nowej bazy, bo to odsunięcie jest nieodwracalne.
Dane są fikcyjne, a fixture firmy jest taka sama jak w `test_przeniesienie_powtorka`.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from eliczydlo.operacje.deklaracja import StanWykonania
from eliczydlo.przeniesienie import operacje as przeniesienie_operacje
from eliczydlo.silnik.baza import kopia, otworz, wykonanie
from tests.atrapy.gotowosc import podmien_gotowe
from tests.przeniesienie.test_przeniesienie_powtorka import (
    ID_ODTWORZENIA,
    KOPIA_1,
    Firma,
    _migawka,
    _srodowisko,
)

KOPIA_3 = "ksiegi-kopia-2026-12-31T10-00-00-000000Z.sqlite"


@pytest.fixture
def firma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Firma]:
    podmien_gotowe(monkeypatch)
    f = Firma(_srodowisko(tmp_path), tmp_path / "firma")
    f.uszkodz_nowa()
    yield f


def _katalog_kopii(firma: Firma) -> Path:
    return firma.katalog / kopia.KATALOG_KOPII


def _slad(nowa: Path) -> wykonanie.Wiersz | None:
    with closing(otworz(nowa, tylko_odczyt=True)) as conn:
        return wykonanie.czytaj(conn, ID_ODTWORZENIA)


def test_kopia_ze_sladem_innych_danych_odmawia_przed_odsunieciem_nowej_bazy(firma: Firma) -> None:
    skrot = firma.skrot_podgladu(KOPIA_1)
    assert firma.zlec(ID_ODTWORZENIA, KOPIA_1, skrot).stan is StanWykonania.WYKONANE
    # Kopia powstała z odtworzonej bazy, więc niesie ślad ze swoimi danymi: nazwę KOPIA_1, a nie KOPIA_3.
    shutil.copyfile(firma.nowa, _katalog_kopii(firma) / KOPIA_3)
    firma.uszkodz_nowa()
    skrot_trzeciej = firma.skrot_podgladu(KOPIA_3)
    pliki = _migawka(firma.katalog)

    zlecenie = firma.zlec(ID_ODTWORZENIA, KOPIA_3, skrot_trzeciej)

    assert zlecenie.stan is StanWykonania.ODMOWA
    assert zlecenie.odmowa is not None
    assert zlecenie.odmowa.kod == "operacje.inne_dane"
    # Uszkodzona baza zostaje na miejscu, bo odmowa przyszła przed odsunięciem.
    assert firma.nowa.read_bytes() == b"uszkodzona baza " * 400
    assert _migawka(firma.katalog) == pliki


def test_kopia_ze_sladem_tego_samego_polecenia_przenosi_slad_bez_dopisywania(firma: Firma) -> None:
    # Kopia bez śladu, na której odtworzenie z tym id zapisuje ślad z danymi tej kopii.
    shutil.copyfile(_katalog_kopii(firma) / KOPIA_1, _katalog_kopii(firma) / KOPIA_3)
    skrot_pierwszy = firma.skrot_podgladu(KOPIA_3)
    assert firma.zlec(ID_ODTWORZENIA, KOPIA_3, skrot_pierwszy).stan is StanWykonania.WYKONANE
    # Ta sama kopia po odtworzeniu niesie ślad z tym samym id i tymi samymi danymi, więc to zwykła kopia ze śladem.
    shutil.copyfile(firma.nowa, _katalog_kopii(firma) / KOPIA_3)
    firma.uszkodz_nowa()
    skrot_drugi = firma.skrot_podgladu(KOPIA_3)

    zlecenie = firma.zlec(ID_ODTWORZENIA, KOPIA_3, skrot_drugi)

    assert zlecenie.stan is StanWykonania.WYKONANE
    assert zlecenie.odmowa is None
    # Ślad przyszedł z kopią. Nowy wiersz z tym id by się nie dał wstawić, więc brak śladu znaczyłby błąd.
    slad = _slad(firma.nowa)
    assert slad is not None
    assert slad.operacja == przeniesienie_operacje.ODTWORZ_KOPIE.klucz
