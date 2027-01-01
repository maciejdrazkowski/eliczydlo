"""Poprawka z recenzji H05 (C085#3): rodzaj złożenia zapisany z odstępem albo myślnikiem
(„JPK V7M”, „JPK-V7M”) liczy się jak „JPK_V7M” w terminie wysyłki dla korekt VAT i w nadpłacie.

Daty wpisane ręcznie: okres 2026-09, złożenie pierwotne 25.10.2026, korekta 20.11.2026.
Bez poprawki predykat `rodzaj = 'JPK_V7M'` nie widzi tych wierszy i oba testy są czerwone.
To samo dla CelZlozenia w pliku JPK_V7M i JPK_V7K (`jpk.dane`) oraz dla okresu rocznego
w `zlozenia.model._sprawdz_okres_roczny`.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.uslugi import korekty_vat as uslugi_korekty_vat
from eliczydlo.uslugi import nadplaty as uslugi_nadplaty
from eliczydlo.zlozenia import model as zlozenia_model
from tests.stare_fikstury import oznacz_podmiot, oznacz_profil_vat


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def test_termin_wysylki_jpk_widzi_rodzaj_z_odstepem(conn):
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="JPK V7M",
        zlozono="2026-10-25 09:00",
        status="przyjete",
        okres="2026-09",
    )

    assert uslugi_korekty_vat._data_wyslania_jpk(conn, "2026-09") == date(2026, 10, 25)


def test_nadplata_widzi_korekte_z_rodzajem_z_myslnikiem(conn):
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="JPK V7M",
        zlozono="2026-10-25",
        status="przyjete",
        okres="2026-09",
    )
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="JPK-V7M",
        zlozono="2026-11-20",
        status="przyjete",
        okres="2026-09",
    )

    (pozycja,) = uslugi_nadplaty.pozycje(conn)

    assert pozycja.okres == "2026-09"
    assert pozycja.pierwotna_zlozona == date(2026, 10, 25)
    assert pozycja.korekta_zlozona == date(2026, 11, 20)
    # Korekta odnotowana bez kwoty P_51: program nie zgaduje kwoty z deklaracji.
    assert pozycja.kwota is None
    assert pozycja.termin is None


def test_cel_zlozenia_jpk_v7m_liczy_rodzaj_z_odstepem(conn):
    """Złożenie za 2026-09 odnotowane jako „JPK V7M” jest złożeniem przyjętym: korekta idzie z CelZlozenia 2."""
    oznacz_profil_vat(conn)
    assert jpk_dane.zbierz(conn, "2026-09").cel_zlozenia == 1

    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="JPK V7M",
        zlozono="2026-10-25",
        status="przyjete",
        okres="2026-09",
    )

    assert jpk_dane.zbierz(conn, "2026-09").cel_zlozenia == 2


def test_cel_zlozenia_jpk_v7k_liczy_rodzaj_z_odstepem(conn):
    oznacz_profil_vat(conn)
    assert jpk_dane.zbierz_kwartal(conn, "2026-09").cel_zlozenia == 1

    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="JPK V7K",
        zlozono="2026-10-25",
        status="przyjete",
        okres="2026-09",
    )

    assert jpk_dane.zbierz_kwartal(conn, "2026-09").cel_zlozenia == 2


def test_rodzaj_roczny_z_podkreslnikiem_wymaga_roku(conn):
    """`PIT_36L` po normalizacji to PIT-36L: okres miesiąca zostaje odrzucony, tak jak przy `PIT-36L`."""
    with pytest.raises(NieprawidloweDaneError, match="PIT-36L wymaga okresu RRRR"):
        zlozenia_model.zapisz(
            conn,
            kanal="inny",
            rodzaj="PIT_36L",
            zlozono="2026-10-25",
            status="przyjete",
            okres="2026-09",
        )
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
