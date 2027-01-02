"""Operacje rozliczeń w czasie: zapis raty z dekretu źródłowego i zapis rezerwy kosztu.

Żadnych reguł ani SQL tutaj. Formularz tylko zbiera pola, a usługa je sprawdza.
"""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ksiegi import usluga
from eliczydlo.moduly.ksiegi.dane_dekret import WynikDekretu
from eliczydlo.moduly.ksiegi.dane_rozliczenie import RodzajRozliczenia, ZapiszRate, ZapiszRezerweKosztu
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWY_RODZAJU = (
    (RodzajRozliczenia.KOSZT_PRZYSZLY, "Koszt dotyczący przyszłych okresów"),
    (RodzajRozliczenia.PRZYCHOD_PRZYSZLY, "Przychód dotyczący przyszłych okresów"),
    (RodzajRozliczenia.KOSZT_NIEPONIESIONY, "Koszt jeszcze nieponiesiony"),
)


def _zdanie_raty(w: WynikDekretu) -> str:
    return f"Zapisano ratę, dekret nr {w.numer}."


def _zdanie_rezerwy(w: WynikDekretu) -> str:
    return f"Zapisano rezerwę kosztu, dekret nr {w.numer}."


type OperacjaRozliczenia = (
    Operacja[ZapiszRate, WynikDekretu, Never, Never]
    | Operacja[ZapiszRezerweKosztu, WynikDekretu, Never, Never]
)

OPERACJE: tuple[OperacjaRozliczenia, ...] = (
    Operacja(
        klucz="ksiegi.rata_zapisz",
        nazwa="Zapisz ratę rozliczenia",
        opis="Rata kosztu albo przychodu przyszłego okresu z dekretu źródłowego. Próg z polityki decyduje, czy rozliczać",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszRate,
        wykonaj=usluga.zapisz_rate,
        pola=(
            PoleWejscia(nazwa="dekret_id", etykieta="Dekret źródłowy"),
            PoleWejscia(nazwa="rodzaj", etykieta="Rodzaj rozliczenia", nazwy=_NAZWY_RODZAJU),
            PoleWejscia(nazwa="okres_od", etykieta="Pierwszy miesiąc rozliczenia"),
            PoleWejscia(nazwa="okres_do", etykieta="Ostatni miesiąc rozliczenia"),
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc raty"),
            PoleWejscia(nazwa="konto_wynikowe", etykieta="Konto kosztów albo przychodów"),
            PoleWejscia(nazwa="osoba_odpowiedzialna", etykieta="Osoba odpowiedzialna"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_raty),
        cofniecie="Błędną ratę poprawisz stornem.",
    ),
    Operacja(
        klucz="ksiegi.rezerwa_kosztu_zapisz",
        nazwa="Rezerwa kosztu",
        opis="Rezerwa na koszt jeszcze nieponiesiony: konto kosztów po stronie Wn i konto 645 po stronie Ma",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszRezerweKosztu,
        wykonaj=usluga.zapisz_rezerwe_kosztu,
        pola=(
            PoleWejscia(nazwa="numer", etykieta="Numer rezerwy"),
            PoleWejscia(nazwa="kwota", etykieta="Kwota rezerwy w złotych"),
            PoleWejscia(nazwa="miesiac", etykieta="Miesiąc, za który zapisujesz rezerwę"),
            PoleWejscia(nazwa="konto_wynikowe", etykieta="Konto kosztów"),
            PoleWejscia(nazwa="osoba_odpowiedzialna", etykieta="Osoba odpowiedzialna"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_rezerwy),
        cofniecie="Błędną rezerwę poprawisz stornem.",
    ),
)
