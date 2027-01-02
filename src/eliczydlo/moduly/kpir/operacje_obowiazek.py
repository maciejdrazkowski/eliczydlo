"""Operacje obowiązku przesłania księgi: karty odczytu. Bez reguł, SQL i sieci."""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.kpir import usluga_obowiazek
from eliczydlo.moduly.kpir.dane_obowiazek import (
    KartaObowiazku,
    SprawdzBledy,
    SprawdzObowiazek,
    WynikBledow,
    WynikObowiazku,
)
from eliczydlo.operacje.deklaracja import Menu, Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.wybor import Dostepnosc, Stan

type _Polecenie = SprawdzObowiazek | SprawdzBledy


def _dzien(p: _Polecenie) -> date:
    # Bez kontekstu nie znamy ostatniego dnia KPiR, więc dzień to koniec roku, a `_dostepnosc_roku` go sprawdza.
    return date(p.rok, 12, 31)


def _dostepnosc_roku(k: Kontekst, dzien: date) -> Dostepnosc:
    # Firma, która skończyła KPiR w ciągu roku, nadal ma wynik za ten rok, więc liczy się od ostatniego dnia KPiR.
    try:
        koniec = usluga_obowiazek.ostatni_dzien_kpir(k, dzien.year)
    except Odmowa as odmowa:
        return Dostepnosc(Stan.NIE_DOTYCZY, odmowa.opis())
    return usluga_obowiazek.dostepnosc_ksiegi(k, koniec)


def _obowiazek(k: Kontekst, p: SprawdzObowiazek) -> KartaObowiazku:
    return KartaObowiazku(rok=p.rok, wynik=usluga_obowiazek.obowiazek_jpk(k, p))


def _dzien_tekst(dzien: date) -> str:
    return f"{dzien:%d.%m.%Y}"


def _termin(wynik: WynikObowiazku) -> str:
    if wynik.termin is None:
        raise ValueError("Wynik obowiązku z przesłaniem bez terminu, to błąd usługi.")
    return _dzien_tekst(wynik.termin)


def _zdanie_obowiazku(w: KartaObowiazku) -> str:
    wynik = w.wynik
    if wynik.obowiazek is False:
        return f"Księgi za {w.rok} nie trzeba przesyłać."
    if wynik.obowiazek is True:
        return f"Księgę za {w.rok} trzeba przesłać do {_termin(wynik)}."
    zdanie = f"Jeżeli w {w.rok} był JPK_V7M, księgę trzeba przesłać do {_termin(wynik)}."
    return zdanie if wynik.uwaga is None else f"{zdanie} {wynik.uwaga}"


def _zdanie_bledow(w: WynikBledow) -> str:
    return "Błędy mieszczą się w granicy." if w.w_granicy else "Błędy przekraczają granicę."


type OperacjaKpir = Operacja[SprawdzObowiazek, KartaObowiazku, Never, Never] | Operacja[
    SprawdzBledy, WynikBledow, Never, Never
]

OPERACJE: tuple[OperacjaKpir, ...] = (
    Operacja(
        klucz="kpir.obowiazek_przeslania",
        nazwa="Przesłanie księgi za rok",
        opis="Czy księgę za rok trzeba przesłać i do kiedy",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzObowiazek,
        wykonaj=_obowiazek,
        pola=(PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),),
        wynik=WynikKarta(zdanie=_zdanie_obowiazku),
        dzien=_dzien,
        dostepnosc=_dostepnosc_roku,
        menu=Menu("Księga", 80),
    ),
    Operacja(
        klucz="kpir.sprawdz_bledy",
        nazwa="Błędy w księdze",
        opis="Czy niewpisane lub błędne przychody mieszczą się w granicy 0,5 % przychodu",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzBledy,
        wykonaj=usluga_obowiazek.bledy_przychodu,
        pola=(
            PoleWejscia(nazwa="rok", etykieta="Rok podatkowy"),
            PoleWejscia(nazwa="przychod_ksiegi", etykieta="Przychód wykazany w księdze za rok"),
            PoleWejscia(nazwa="bledy", etykieta="Suma niewpisanych lub błędnych przychodów"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_bledow),
        dzien=_dzien,
        dostepnosc=_dostepnosc_roku,
        menu=Menu("Księga", 82),
    ),
)
