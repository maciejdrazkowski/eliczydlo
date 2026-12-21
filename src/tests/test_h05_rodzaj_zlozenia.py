"""Poprawka z recenzji H05 (C085#3): rodzaj złożenia zapisany z odstępem albo myślnikiem
(„JPK V7M”, „JPK-V7M”) liczy się jak „JPK_V7M” w terminie wysyłki dla korekt VAT i w nadpłacie.

Daty wpisane ręcznie: okres 2026-09, złożenie pierwotne 25.10.2026, korekta 20.11.2026.
Bez poprawki predykat `rodzaj = 'JPK_V7M'` nie widzi tych wierszy i oba testy są czerwone.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.uslugi import korekty_vat as uslugi_korekty_vat
from eliczydlo.uslugi import nadplaty as uslugi_nadplaty
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import oznacz_podmiot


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
    # Brak deklaracji po korekcie w `jpk_v7m_deklaracja`: program nie zgaduje kwoty.
    assert pozycja.kwota is None
    assert pozycja.termin is None
