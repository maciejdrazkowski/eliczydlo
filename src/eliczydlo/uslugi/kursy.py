"""Sklejka pobrania kursu NBP ze śladem w dzienniku (`uslugi/kursy.py`).

Pobranie kursu to polecenie użytkownika (CLI `kurs nbp`, przycisk w
formularzu importu usług, zadanie kolejki ze strony) i NICZEGO nie
zapisuje do dokumentów: wynik `kursy.nbp.WynikKursu` jest propozycją do
zatwierdzenia. Ślad w dzienniku zdarzeń (operacja `kurs_nbp_pobrano`)
dokumentuje, CO zaproponowano i KIEDY — to jedyne powiązanie między
późniejszym kursem przepisanym do faktury a źródłem, z którego go
przepisano. Kurs niezaakceptowany nie zostawia po sobie niczego poza tym
wpisem.
"""

from __future__ import annotations

import sqlite3
from datetime import date

import httpx

from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.kursy import nbp
from eliczydlo.uslugi.wejscie import operacja


def pobierz_kurs_nbp(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    waluta: str,
    na_dzien: date | None = None,
    *,
    kontekst: Kontekst,
    client: httpx.Client | None = None,
) -> nbp.WynikKursu:
    """Kurs średni NBP tabeli A z ostatniego dnia roboczego poprzedzającego
    `na_dzien` (bez podania — dziś; mówią o tym help CLI `kurs nbp` i
    komunikat wyniku), z numerem tabeli i datą publikacji —
    PROPOZYCJA do zatwierdzenia, nigdy zapis do dokumentu. Błąd sieci albo
    brak tabeli wraca w `wynik.blad`, nie wyjątkiem (jak
    `kontrahenci.bialalista`)."""
    # `cfg` jest tu dla jednolitej sygnatury usług (jak w
    # `uslugi.kontrahenci.sprawdz_i_zapisz_cache`, która też go nie czyta):
    # sieć do NBP nie potrzebuje configu, baza służy dziennikowi.
    with operacja(conn, kontekst), transakcja(conn):
        dzien = na_dzien or date.today()
        wynik = nbp.pobierz(waluta, dzien, client=client)
        if wynik.blad is None:
            assert wynik.tabela is not None
            assert wynik.data_publikacji is not None
            assert wynik.kurs is not None
            dziennik.zapisz(
                conn,
                operacja="kurs_nbp_pobrano",
                encja="kurs_nbp",
                dane_po={
                    "waluta": wynik.waluta,
                    "na_dzien": wynik.na_dzien.isoformat(),
                    "tabela": wynik.tabela,
                    "data_publikacji": wynik.data_publikacji.isoformat(),
                    "kurs": str(wynik.kurs),
                    "uwaga": "propozycja do zatwierdzenia; sam nie wchodzi do dokumentów",
                },
            )
        return wynik
