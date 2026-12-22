"""Cofnięcie przypisania pozycji, która już weszła do ksiąg spółki (uwaga 7 recenzji).

Cofnięcie zdejmuje tylko przypisanie w wyciągu. Zapis rozliczenia w księgach zostaje, więc po cofnięciu
pozycja wyglądałaby na nierozliczoną, a wpłata księgowałaby się drugi raz. Stąd odmowa przed zapisem.
"""

from __future__ import annotations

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
