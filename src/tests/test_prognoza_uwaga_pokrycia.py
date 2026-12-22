"""Należność z uwagą o pokryciu stoi poza sumą okna prognozy (uwaga 9 recenzji W53).

Uwaga o pokryciu znaczy, że bank nie wie, ile wpłata pokryła w walucie faktury, więc brutto to pełna należność
i nie wolno jej dodać do wpływów jak pewnej kwoty.

Liczby: dwie należności PLN w oknie 30 dni, 500,00 zł bez uwagi i 300,00 zł z uwagą. Wpływy okna: 500,00 zł
(nie 800,00 zł). Uzupełnienia wymieniają należność z uwagą z numerem i kwotą 300,00 zł.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza


def test_naleznosc_z_uwaga_o_pokryciu_stoi_poza_suma_okna():
    na_dzien = date(2026, 12, 7)
    termin = date(2026, 12, 20)
    czysta = uslugi_prognoza.NaleznoscPrognozy(
        numer="FV/1",
        kontrahent="Kontrahent A",
        brutto=Decimal("500.00"),
        brutto_tekst="500,00 zł",
        waluta="PLN",
        termin=termin,
        okno="30",
        powod_bez_terminu=None,
    )
    z_uwaga = uslugi_prognoza.NaleznoscPrognozy(
        numer="FV/2",
        kontrahent="Kontrahent B",
        brutto=Decimal("300.00"),
        brutto_tekst="300,00 zł",
        waluta="PLN",
        termin=termin,
        okno="30",
        powod_bez_terminu=None,
        uwaga_pokrycia="zapłata z rachunku w złotych (pozycja 7) bez kwoty w walucie faktury",
    )

    okno = uslugi_prognoza._okno(
        "30 dni",
        na_dzien,
        na_dzien + timedelta(days=30),
        Decimal("1000.00"),
        (),
        (czysta, z_uwaga),
        (),
        (),
        (),
    )

    assert okno.wplywy == Decimal("500.00")
    assert any(
        "należności z uwagą o pokryciu w oknie (1, 300,00 zł)" in u and "FV/2: zapłata z rachunku" in u
        for u in okno.uzupelnienia
    )
