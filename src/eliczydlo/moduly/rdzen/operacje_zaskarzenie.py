"""Operacje zaskarżenia uchwały wspólników i wpisu uchwały do księgi protokołów. Żadnych reguł i SQL."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.rdzen.dane_spolka import WynikRejestru
from eliczydlo.moduly.rdzen.dane_uchwaly import RodzajUchwaly, Uchwala
from eliczydlo.moduly.rdzen.dane_zaskarzenie import PodgladKsiegi, SprawdzZaskarzenie, WpiszDoKsiegi
from eliczydlo.moduly.rdzen.operacje_uchwaly import _NAZWY_RODZAJU
from eliczydlo.moduly.rdzen.usluga_spolka import dostepnosc
from eliczydlo.moduly.rdzen.usluga_zaskarzenie import podglad_wpisz_do_ksiegi, wpisz_do_ksiegi, zaskarzenie
from eliczydlo.operacje.deklaracja import KolumnaWyniku, KrokPotwierdzenia, Operacja, PoleWejscia, Skutek, WynikKarta

_NAZWA_RODZAJU: dict[RodzajUchwaly, str] = dict(_NAZWY_RODZAJU)

type OperacjaZaskarzenia = (
    Operacja[SprawdzZaskarzenie, WynikRejestru, Never, Never]
    | Operacja[WpiszDoKsiegi, Uchwala, Never, PodgladKsiegi]
)


def _pytanie_ksiegi(p: PodgladKsiegi) -> str:
    return f"Wpisać do księgi protokołów uchwałę: {_NAZWA_RODZAJU[p.rodzaj]}, dzień wpisu {p.dzien:%d.%m.%Y}?"


def _zdanie_ksiegi(w: Uchwala) -> str:
    return f"Uchwała z dnia {w.dzien:%d.%m.%Y} jest wpisana do księgi protokołów."


OPERACJE_ZASKARZENIA: tuple[OperacjaZaskarzenia, ...] = (
    Operacja(
        klucz="rdzen.uchwala_zaskarzenie",
        nazwa="Termin zaskarżenia uchwały",
        opis="Ostatni dzień na pozew o uchylenie uchwały: miesiąc od wiadomości, najpóźniej sześć miesięcy od uchwały.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzZaskarzenie,
        wykonaj=zaskarzenie,
        pola=(
            PoleWejscia(nazwa="uchwala_id", etykieta="Numer uchwały z listy"),
            PoleWejscia(nazwa="wiadomosc", etykieta="Dzień, w którym wspólnik dowiedział się o uchwale"),
        ),
        wynik=WynikKarta(zdanie=lambda w: w.zdanie),
    ),
    Operacja(
        klucz="rdzen.uchwala_do_ksiegi",
        nazwa="Wpis uchwały do księgi protokołów",
        opis="Dzień wpisu uchwały do księgi protokołów. Wpisu nie da się zmienić bez cofnięcia uchwały.",
        skutek=Skutek.ZAPIS,
        polecenie=WpiszDoKsiegi,
        wykonaj=wpisz_do_ksiegi,
        pola=(
            PoleWejscia(nazwa="uchwala_id", etykieta="Numer uchwały z listy"),
            PoleWejscia(nazwa="dzien", etykieta="Dzień wpisu do księgi"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_ksiegi),
        cofniecie="Błędny dzień poprawisz, cofając uchwałę i zapisując ją ponownie.",
        potwierdzenie=KrokPotwierdzenia(
            podglad=podglad_wpisz_do_ksiegi,
            pytanie=_pytanie_ksiegi,
            dane=(
                KolumnaWyniku(nazwa="rodzaj", naglowek="Rodzaj", nazwy=_NAZWY_RODZAJU),
                KolumnaWyniku(nazwa="dzien", naglowek="Dzień wpisu"),
            ),
            przycisk="Wpisz do księgi",
        ),
        dostepnosc=dostepnosc,
        dzien=lambda p: p.dzien,
    ),
)
