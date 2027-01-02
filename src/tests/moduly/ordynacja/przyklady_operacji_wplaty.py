"""Przykłady operacji decyzji organu, rejestracji VAT wspólnika, długów handlowych, czynnego żalu i kar modułu ordynacji.

Dane są fikcyjne. Decyzja dostaje numer 1, bo przykład ma pustą kartotekę. Lista decyzji bez wpisów ma pusty wynik.
Odmowy wskazują numer, którego nie ma, albo kwotę, która nie może być ujemna.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_decyzja import WynikDecyzji, WynikZapisuDecyzji
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Zapis tworzy wpis sam, a odmowy szukają numeru, którego nie ma albo kwoty ujemnej."""


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="ordynacja.decyzje",
        opis="Firma bez decyzji organu: lista jest pusta, bez uwag.",
        przygotuj=_bez_stanu,
        teksty=(),
        wynik=WynikDecyzji(wiersze=(), uwagi=()),
    ),
    PrzykladOperacji(
        klucz="ordynacja.decyzja_dodaj",
        opis="Decyzja o jednej racie 3000 zł za VAT 03.2026 z terminem raty 25.06.2026: zapisana pod numerem 1.",
        przygotuj=_bez_stanu,
        teksty=(
            ("zobowiazanie", "VAT"),
            ("okres", "2026-03"),
            ("rodzaj", "PODATEK"),
            ("data_decyzji", "2026-04-10"),
            ("kwota", "3000.00"),
            ("termin_pierwotny", "2026-03-25"),
            ("raty.0.nr", "1"),
            ("raty.0.termin_podany", "2026-06-25"),
            ("raty.0.kwota", "3000.00"),
        ),
        wynik=WynikZapisuDecyzji(id=1, zdanie="Zapisano decyzję organu z 1 ratami."),
    ),
    PrzykladOperacji(
        klucz="ordynacja.decyzja_wycofaj",
        opis="Wycofanie decyzji o numerze 999, której nie ma: odmowa, nic nie zostaje zdjęte z listy.",
        przygotuj=_bez_stanu,
        teksty=(("decyzja_id", "999"), ("powod", "Pomyłka przy wpisie.")),
        wynik=None,
        kod_odmowy="ordynacja.decyzja_nieznana",
    ),
    PrzykladOperacji(
        klucz="ordynacja.wspolnik_vat_zapisz",
        opis="Rejestracja VAT wspólnika o numerze 999, którego nie ma w firmie: odmowa, wybierz wspólnika z listy.",
        przygotuj=_bez_stanu,
        teksty=(("wspolnik_id", "999"), ("od", "2026-01-01"), ("tak", "tak")),
        wynik=None,
        kod_odmowy="rdzen.wspolnika_nie_ma",
    ),
    PrzykladOperacji(
        klucz="ordynacja.dlug_handlowy",
        opis="Dług od firmy z zapłatą po terminie, lecz bez wzajemności stron: odmowa, nie jest to transakcja handlowa.",
        przygotuj=_bez_stanu,
        teksty=(
            ("swiadczenie", "1000.00"),
            ("wymagalne_od", "2026-03-01"),
            ("zaplacono", "2026-04-01"),
            ("dluznik", "NIEPUBLICZNY"),
            ("spelniono_swiadczenie", "tak"),
            ("obie_strony_objete", "nie"),
            ("upadlosc_lub_restrukturyzacja", "nie"),
            ("wyzsza_stopa_umowna", "nie"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.nie_transakcja_handlowa",
    ),
    PrzykladOperacji(
        klucz="ordynacja.czynny_zal",
        opis="Uszczuplenie minus 1 zł przy czynie z deklaracji: odmowa, kwota uszczuplenia nie może być ujemna.",
        przygotuj=_bez_stanu,
        teksty=(
            ("dzien", "2026-03-01"),
            ("czyn", "DEKLARACJA_LUB_KSIEGA"),
            ("zlozono_korekte", "tak"),
            ("korekta_prawnie_skuteczna", "tak"),
            ("wszczeto_postepowanie", "nie"),
            ("ujawniono_w_postepowaniu", "nie"),
            ("organ_wiedzial", "nie"),
            ("rozpoczeto_czynnosci", "nie"),
            ("czynnosci_bez_podstaw", "nie"),
            ("ujawnia_istotne_okolicznosci", "tak"),
            ("organ_finansowy", "nie"),
            ("uszczuplenie", "-1.00"),
            ("zaplacono_w_terminie_organu", "nie"),
            ("termin_organu_minal", "nie"),
            ("wylaczony_sprawca", "nie"),
        ),
        wynik=None,
        kod_odmowy="ordynacja.kwota_kks_ujemna",
    ),
    PrzykladOperacji(
        klucz="ordynacja.prog_wykroczenia",
        opis="Kwota czynu minus 1 zł: odmowa, kwota nie może być ujemna.",
        przygotuj=_bez_stanu,
        teksty=(("kwota", "-1.00"), ("dzien_czynu", "2026-03-01")),
        wynik=None,
        kod_odmowy="ordynacja.kwota_kks_ujemna",
    ),
    PrzykladOperacji(
        klucz="ordynacja.widelki_kary",
        opis="Czyn z 1.01.2000, przed założeniem firmy: odmowa, firma nie ma cech w tym dniu.",
        przygotuj=_bez_stanu,
        teksty=(("dzien_czynu", "2000-01-01"),),
        wynik=None,
        kod_odmowy="firma.brak_cech",
    ),
)
