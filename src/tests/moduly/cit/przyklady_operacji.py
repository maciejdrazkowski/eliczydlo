"""Przykłady operacji CIT dla wspólnego testu wejść: budynków, pożyczek i dokumentacji cen transferowych.

Wspólne wejścia budują firmę JDG, więc każdy przykład kończy się odmową o rejestrze spółki z o.o.
Wynik zapisu, listy i wycofania sprawdza test usługi na spółce z o.o.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit import usluga_dokumentacja_tp as usluga
from eliczydlo.moduly.cit.dane_dokumentacja_tp import (
    DodajTransakcjeTp,
    ListaTransakcjiTp,
    RodzajTransakcji,
    StronaTransakcji,
    TransakcjaTp,
)
from eliczydlo.silnik.kontekst import Kontekst
from tests.operacje.przyklad import PrzykladOperacji


def _bez_stanu(k: Kontekst) -> None:
    """Odmowa przychodzi przed zapisem, więc przykład nie przygotowuje stanu firmy."""


def _transakcja_do_cofniecia(k: Kontekst) -> None:
    """Jedna transakcja roku, którą przykład cofa. Bez niej cofnięcie odmówiłoby, że nie ma transakcji."""
    usluga.dodaj_transakcje_tp(
        k,
        DodajTransakcjeTp(
            od=date(2026, 1, 1),
            do=date(2026, 12, 31),
            nazwa="Usługa doradcza",
            rodzaj=RodzajTransakcji.USLUGOWA,
            strona=StronaTransakcji.KOSZTOWA,
            kwota=Decimal("1200.00"),
            waluta="PLN",
            dzien_operacji=date(2026, 6, 15),
            powiazany=False,
            raj=None,
            zwolnienie=False,
            podstawa_zwolnienia="",
        ),
    )


PRZYKLADY: tuple[PrzykladOperacji, ...] = (
    PrzykladOperacji(
        klucz="cit.budynki_odpowiedz",
        opis="JDG odpowiada o budynki w roku: podatek od przychodów z budynków jest tylko dla spółki z o.o.",
        przygotuj=_bez_stanu,
        teksty=(("rok", "2026-12-31"), ("sa_budynki", "tak")),
        wynik=None,
        kod_odmowy="cit.nie_podatnik",
    ),
    PrzykladOperacji(
        klucz="cit.budynki_zapisz",
        opis="JDG zapisuje budynki za marzec: podatek od przychodów z budynków jest tylko dla spółki z o.o.",
        przygotuj=_bez_stanu,
        teksty=(
            ("miesiac", "2026-03"),
            ("budynki.0.nazwa", "Hala"),
            ("budynki.0.wartosc_poczatkowa", "15000000"),
            ("budynki.0.powierzchnia", "100"),
            ("budynki.0.powierzchnia_oddana", "100"),
            ("budynki.0.powierzchnia_spoleczna", "0"),
            ("budynki.0.zwolniony_program", "nie"),
            ("przychody_powiazanych", "0"),
        ),
        wynik=None,
        kod_odmowy="cit.nie_podatnik",
    ),
    PrzykladOperacji(
        klucz="cit.budynki_pokaz",
        opis="JDG pyta o budynki za marzec: lista budynków jest tylko dla spółki z o.o.",
        przygotuj=_bez_stanu,
        teksty=(("miesiac", "2026-03"),),
        wynik=None,
        kod_odmowy="cit.nie_podatnik",
    ),
    PrzykladOperacji(
        klucz="cit.pozyczka_dodaj",
        opis="JDG pożycza wspólnikowi: rejestr pożyczek jest tylko dla spółki z o.o., więc zapis odmawia.",
        przygotuj=_bez_stanu,
        teksty=(
            ("kierunek", "DLA_WSPOLNIKA"),
            ("wspolnik_nazwa", "Jan Testowy"),
            ("data", "2026-11-10"),
            ("kwota", "5000.00"),
            ("oprocentowana", "tak"),
        ),
        wynik=None,
        kod_odmowy="cit.pozyczka_tylko_spolka",
    ),
    PrzykladOperacji(
        klucz="cit.pozyczki",
        opis="JDG pyta o pożyczki na 31.12.2026: lista pożyczek ze wspólnikiem jest tylko dla spółki z o.o.",
        przygotuj=_bez_stanu,
        teksty=(("na_dzien", "2026-12-31"),),
        wynik=None,
        kod_odmowy="cit.pozyczka_tylko_spolka",
    ),
    PrzykladOperacji(
        klucz="cit.pozyczka_wycofaj",
        opis="JDG wycofuje pożyczkę o numerze 999: odmowa o rejestrze przychodzi przed szukaniem numeru.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("powod", "Pomyłka przy wpisie.")),
        wynik=None,
        kod_odmowy="cit.pozyczka_tylko_spolka",
    ),
    PrzykladOperacji(
        klucz="cit.transakcje_tp",
        opis="W roku nie ma transakcji do dokumentacji: lista jest pusta, a strona pokazuje zdanie stanu pustego.",
        przygotuj=_bez_stanu,
        teksty=(("od", "2026-01-01"), ("do", "2026-12-31")),
        wynik=ListaTransakcjiTp(wiersze=()),
    ),
    PrzykladOperacji(
        klucz="cit.transakcja_tp_dodaj",
        opis="Usługa w PLN, zwolniona z dokumentacji: zapis dostaje numer 1 i kwotę bez przeliczenia kursem.",
        przygotuj=_bez_stanu,
        teksty=(
            ("od", "2026-01-01"),
            ("do", "2026-12-31"),
            ("nazwa", "Usługa doradcza"),
            ("rodzaj", "USLUGOWA"),
            ("strona", "KOSZTOWA"),
            ("kwota", "1200.00"),
            ("waluta", "PLN"),
            ("dzien_operacji", "2026-06-15"),
            ("powiazany", "nie"),
            ("zwolnienie", "tak"),
            ("podstawa_zwolnienia", "Przykładowa podstawa zwolnienia."),
        ),
        wynik=TransakcjaTp(
            id=1,
            rodzaj=RodzajTransakcji.USLUGOWA,
            strona=StronaTransakcji.KOSZTOWA,
            wartosc=Decimal("1200.00"),
            powiazany=False,
            raj=None,
            zwolnienie=True,
        ),
    ),
    PrzykladOperacji(
        klucz="cit.transakcja_tp_dodaj",
        opis="Kwota zero: transakcja się nie zapisuje, a odmowa wskazuje kwotę.",
        przygotuj=_bez_stanu,
        teksty=(
            ("od", "2026-01-01"),
            ("do", "2026-12-31"),
            ("nazwa", "Usługa doradcza"),
            ("rodzaj", "USLUGOWA"),
            ("strona", "KOSZTOWA"),
            ("kwota", "0.00"),
            ("waluta", "PLN"),
            ("dzien_operacji", "2026-06-15"),
            ("powiazany", "nie"),
            ("zwolnienie", "nie"),
        ),
        wynik=None,
        kod_odmowy="cit.tp_wartosc",
    ),
    PrzykladOperacji(
        klucz="cit.transakcja_tp_cofnij",
        opis="Cofnięcie transakcji numer 1: wpis wraca z dziennika, a zapis zostaje w dzienniku.",
        przygotuj=_transakcja_do_cofniecia,
        teksty=(("id", "1"), ("powod", "Pomyłka przy wpisie.")),
        wynik=TransakcjaTp(
            id=1,
            rodzaj=RodzajTransakcji.USLUGOWA,
            strona=StronaTransakcji.KOSZTOWA,
            wartosc=Decimal("1200.00"),
            powiazany=False,
            raj=None,
            zwolnienie=False,
        ),
    ),
    PrzykladOperacji(
        klucz="cit.transakcja_tp_cofnij",
        opis="Numer 999 nie ma czynnej transakcji: odmowa przychodzi przed zapisem cofnięcia.",
        przygotuj=_bez_stanu,
        teksty=(("id", "999"), ("powod", "Pomyłka przy wpisie.")),
        wynik=None,
        kod_odmowy="cit.tp_transakcja_nieznana",
    ),
    PrzykladOperacji(
        klucz="cit.dokumentacja_tp_dane",
        opis="Config firmy nie istnieje, więc odpowiedzi o grupie odmawiają przed zapisem.",
        przygotuj=_bez_stanu,
        teksty=(
            ("od", "2026-01-01"),
            ("do", "2026-12-31"),
            ("konsolidacja", "nie"),
            ("skonsolidowane_sprawozdanie", "nie"),
        ),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="cit.dokumentacja_tp_zadanie",
        opis="Config firmy nie istnieje, więc żądanie organu odmawia przed zapisem.",
        przygotuj=_bez_stanu,
        teksty=(("od", "2026-01-01"), ("do", "2026-12-31"), ("dzien_zadania", "2027-03-01")),
        wynik=None,
        kod_odmowy="operacje.brak_configu",
        bez_firmy=True,
    ),
    PrzykladOperacji(
        klucz="cit.uslugi_niskiej_wartosci",
        opis="JDG sprawdza usługę między podmiotami powiązanymi: warunki uproszczenia z art. 11f dotyczą spółki z o.o., więc odmowa.",
        przygotuj=_bez_stanu,
        teksty=(
            ("nabycie", "tak"),
            ("narzut", "0.05"),
            ("metoda_dopuszczalna", "tak"),
            ("uslugodawca_z_raju", "nie"),
            ("kalkulacja", "tak"),
            ("z_zalacznika_6", "tak"),
            ("wspomagajace", "tak"),
            ("glowna_dzialalnosc_grupy", "nie"),
            ("wartosc_dla_obcych", "100000.00"),
            ("wartosc_lacznie", "1000000.00"),
            ("odsprzedaz", "nie"),
            ("rok", "2026"),
        ),
        wynik=None,
        kod_odmowy="cit.nie_podatnik",
    ),
    PrzykladOperacji(
        klucz="cit.pozyczka_uproszczona",
        opis="JDG sprawdza pożyczkę między podmiotami powiązanymi: warunki uproszczenia z art. 11g dotyczą spółki z o.o., więc odmowa.",
        przygotuj=_bez_stanu,
        teksty=(
            ("poczatek_roku", "2026-01-01"),
            ("dzien_umowy", "2026-03-01"),
            ("dzien_splaty", "2030-12-31"),
            ("oprocentowanie_z_obwieszczenia", "tak"),
            ("inne_oplaty", "nie"),
            ("najwyzszy_poziom_w_roku", "500000.00"),
        ),
        wynik=None,
        kod_odmowy="cit.nie_podatnik",
    ),
    PrzykladOperacji(
        klucz="cit.profil_zapisz",
        opis="Status pozostały nie płaci zaliczek kwartalnych: podgląd odmawia przed zapisem.",
        przygotuj=_bez_stanu,
        teksty=(
            ("od", "2026-01-01"),
            ("status", "POZOSTALY"),
            ("zaliczki", "KWARTALNA"),
            ("podstawa", "Stan z księg."),
        ),
        wynik=None,
        kod_odmowy="cit.zaliczki_kwartalne_niedozwolone",
    ),
    PrzykladOperacji(
        klucz="cit.profil_popraw",
        opis="Poprawa ustawienia numer 999 na zaliczki kwartalne dla pozostałego podatnika: odmowa podglądu przed szukaniem numeru.",
        przygotuj=_bez_stanu,
        teksty=(
            ("profil_id", "999"),
            ("od", "2026-01-01"),
            ("status", "POZOSTALY"),
            ("zaliczki", "KWARTALNA"),
            ("podstawa", "Z księg."),
        ),
        wynik=None,
        kod_odmowy="cit.zaliczki_kwartalne_niedozwolone",
    ),
    PrzykladOperacji(
        klucz="cit.rok_pokaz",
        opis="Dzień 2025-06-30 nie ma roku obrotowego w księgach firmy: rok podatkowy nie istnieje.",
        przygotuj=_bez_stanu,
        teksty=(("dzien", "2025-06-30"),),
        wynik=None,
        kod_odmowy="cit.brak_roku_podatkowego",
    ),
    PrzykladOperacji(
        klucz="cit.rok_opisz",
        opis="Odpowiedzi o roku, który nie ma okresu obrotowego w księgach: zapis odmawia, bo roku podatkowego nie ma.",
        przygotuj=_bez_stanu,
        teksty=(
            ("rok", "2025-06-30"),
            ("rodzaj_roku", "ZWYKLY"),
            ("rodzaj_podatnika", "ZWYKLY"),
            ("dzien_rozpoczecia", "2026-01-01"),
            ("numer_roku", "1"),
        ),
        wynik=None,
        kod_odmowy="cit.brak_roku_podatkowego",
    ),
    PrzykladOperacji(
        klucz="cit.cbcr_sprawdz",
        opis="JDG pyta o informację o grupie podmiotów: obowiązek dotyczy spółki z o.o., więc odmowa.",
        przygotuj=_bez_stanu,
        teksty=(
            ("jednostka_dominujaca_w_polsce", "tak"),
            ("jednostki_w_roznych_panstwach", "tak"),
            ("waluta", "ZLOTY"),
            ("przychody_zl", "3250000001"),
            ("rozpoczete_miesiace", "12"),
            ("koniec_roku_sprawozdawczego", "2026-12-31"),
        ),
        wynik=None,
        kod_odmowy="cit.nie_podatnik",
    ),
    PrzykladOperacji(
        klucz="cit.mdr_termin",
        opis="Schemat bez żadnej daty zdarzenia: termin nie biegnie, więc program odmawia przed liczeniem.",
        przygotuj=_bez_stanu,
        teksty=(("rola", "PROMOTOR"), ("informacja_promotora", "BRAK")),
        wynik=None,
        kod_odmowy="cit.mdr_brak_zdarzenia",
    ),
)
