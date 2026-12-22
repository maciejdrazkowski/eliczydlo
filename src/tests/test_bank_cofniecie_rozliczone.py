"""Cofnięcie przypisania pozycji, która już weszła do ksiąg spółki (uwaga 7 recenzji).

Cofnięcie zdejmuje tylko przypisanie w wyciągu. Zapis rozliczenia w księgach zostaje, więc po cofnięciu
pozycja wyglądałaby na nierozliczoną, a wpłata księgowałaby się drugi raz. Stąd odmowa przed zapisem.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.bank import dopasowanie as dop
from eliczydlo.bledy import BankError
from eliczydlo.uslugi import ksiegi_dokumenty
from tests.conftest import kontekst_testowy
from tests.test_uslugi_ksiegi_dokumenty import (  # noqa: F401 (fikstura spolka)
    _TERMIN,
    _wstaw_fakture_sprzedazy,
    _wstaw_pozycje_wyciagu,
    spolka,
)


def test_cofniecie_odmawia_pozycji_rozliczonej_w_ksiegach(spolka):
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)
    ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domkni\u0119cie z wyci\u0105gu"))
    rozliczen_przed = conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0]

    with pytest.raises(BankError) as blad:
        dop.cofnij_przypisanie(conn, pozycja_id)

    assert blad.value.kod == "bank.cofniecie_rozliczone"
    assert "ksiegi rozrachunki cofnij --rozliczenie" in str(blad.value)
    assert conn.execute("SELECT faktura_sprzedazy_id FROM wyciag_pozycja WHERE id = ?", (pozycja_id,)).fetchone()[0] == (
        faktura_id
    )
    assert conn.execute("SELECT COUNT(*) FROM rozliczenie_rozrachunku").fetchone()[0] == rozliczen_przed


def test_rozdzial_wplaty_odmawia_pozycji_rozliczonej_w_ksiegach(spolka):
    """Rozdział to druga droga, która mogłaby zapisać tę samą wpłatę drugi raz: zdejmuje dług z wyciągu, a księgi już
    go zdjęły rozliczeniem. Pozycja z rozliczeniem nie może przejść przez `rozdziel_wplate`."""
    cfg, conn = spolka
    faktura_id = _wstaw_fakture_sprzedazy(conn)
    ksiegi_dokumenty.zadekretuj_fakture_sprzedazy(
        cfg, conn, kontekst=kontekst_testowy(), faktura_id=faktura_id, termin=_TERMIN
    )
    pozycja_id = _wstaw_pozycje_wyciagu(conn, faktura_id=faktura_id)
    ksiegi_dokumenty.domknij_rozrachunki_z_wyciagu(cfg, conn, kontekst=kontekst_testowy("domknięcie z wyciągu"))
    # Domknięcie zapisało rozliczenie na tej pozycji i zostawiło FK. Zdejmujemy FK wprost, żeby odmowa była tą z
    # rozdziału (rozliczenie), a nie „pozycja już przypisana”.
    conn.execute(
        "UPDATE wyciag_pozycja SET faktura_sprzedazy_id = NULL, pewnosc_dopasowania = 'niepewne' WHERE id = ?",
        (pozycja_id,),
    )
    conn.commit()

    with pytest.raises(BankError) as blad:
        dop.rozdziel_wplate(conn, pozycja_id, przydzialy=[(faktura_id, Decimal("1230.00"))])

    assert blad.value.kod == "bank.rozdzial_rozliczona"
    assert conn.execute("SELECT COUNT(*) FROM wyciag_pozycja_przypisanie").fetchone()[0] == 0
