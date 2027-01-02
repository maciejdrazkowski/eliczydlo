"""Ekran „Sprawy urzędowe”: lista z filtrami stanu i rodzaju, panel wybranej sprawy z odsyłaczami do czynności.

Ekran nic nie liczy. Liczby, stany i czynności przychodzą z usługi `ordynacja.usluga_sprawy_urzedowe`, a filtry
tylko składają je w adresy. Czynność zablokowana pokazuje powód zamiast odsyłacza.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from eliczydlo.moduly.ordynacja import usluga_sprawy_urzedowe
from eliczydlo.moduly.ordynacja.dane_sprawy_urzedowe import (
    CzynnoscSprawy,
    PokazSprawyUrzedowe,
    RodzajSprawy,
    SprawaUrzedowa,
    StanSprawy,
    WynikSprawUrzedowych,
)
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import Czynnosc, Komorka, Komunikat, Kolumna, Para, Pusto, RodzajKolumny, Tabela, Ton, Wiersz

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

ADRES = "/sprawy"
_STAN_WSZYSTKIE = "wszystkie"
_NAZWY_RODZAJU: dict[RodzajSprawy, str] = {
    RodzajSprawy.PISMO: "Pisma",
    RodzajSprawy.KONTROLA: "Kontrole i postępowania",
    RodzajSprawy.DECYZJA: "Decyzje o ratach",
    RodzajSprawy.INTERPRETACJA: "Interpretacje",
    RodzajSprawy.SCHEMAT: "Schematy",
    RodzajSprawy.PELNOMOCNICTWO: "Pełnomocnictwa",
}
_NAZWY_STANU: dict[StanSprawy, str] = {
    StanSprawy.DO_UZUPELNIENIA: "Do uzupełnienia",
    StanSprawy.PO_TERMINIE: "Po terminie",
    StanSprawy.OTWARTA: "Otwarta",
    StanSprawy.ZAKONCZONA: "Zakończona",
}
_PILNE = (StanSprawy.DO_UZUPELNIENIA, StanSprawy.PO_TERMINIE)
_RODZAJE_Z_ADRESU: dict[str, RodzajSprawy] = {rodzaj.name.lower(): rodzaj for rodzaj in RodzajSprawy}
# Przyciski „Dodaj” w kolejności rodzajów; każdy otwiera operację zapisu tej sprawy.
_DODAJ: tuple[tuple[str, str], ...] = (
    ("Dodaj pismo", "ordynacja.pismo_zapisz"),
    ("Dodaj kontrolę albo postępowanie", "ordynacja.postepowanie_dodaj"),
    ("Dodaj decyzję", "ordynacja.decyzja_dodaj"),
    ("Dodaj interpretację", "ordynacja.interpretacja_dodaj"),
    ("Dodaj schemat", "ordynacja.mdr_dodaj"),
    ("Dodaj pełnomocnictwo", "ordynacja.pelnomocnictwo_dodaj"),
)


@dataclass(frozen=True, slots=True)
class FiltrSprawy:
    etykieta: str
    adres: str
    aktywny: bool = False


@dataclass(frozen=True, slots=True)
class WybranaSprawa:
    tytul: str
    dane: tuple[Para, ...]
    czynnosci: tuple[Czynnosc, ...]


@dataclass(frozen=True, slots=True)
class DaneEkranuSprawy:
    # Dane szablonu `ekrany/ordynacja_sprawy.html`; `baza.html` czyta `komunikat`
    komunikat: Komunikat | None
    zdanie: str
    filtry: tuple[FiltrSprawy, ...]
    dodaj: tuple[Czynnosc, ...]
    tabela: Tabela
    pokaz_wszystkie: str
    wybrana: WybranaSprawa | None
    uwagi: tuple[str, ...]
    adres_listy: str


def _parametry(s: StanEkranu) -> tuple[RodzajSprawy | None, bool, int | None]:
    parametry = dict(s.parametry)
    rodzaj = _RODZAJE_Z_ADRESU.get(parametry.get("rodzaj", ""))
    # Bez parametru stanu włączony jest filtr „Otwarte”.
    wszystkie = parametry.get("stan") == _STAN_WSZYSTKIE
    wiersz = int(parametry["wiersz"]) if parametry.get("wiersz", "").isdecimal() else None
    return rodzaj, wszystkie, wiersz


def _adres(rodzaj: RodzajSprawy | None, wszystkie: bool, wiersz: int | None = None) -> str:
    pary: list[tuple[str, str]] = []
    if rodzaj is not None:
        pary.append(("rodzaj", rodzaj.name.lower()))
    if wszystkie:
        pary.append(("stan", _STAN_WSZYSTKIE))
    if wiersz is not None:
        pary.append(("wiersz", str(wiersz)))
    return f"{ADRES}?{urlencode(pary)}" if pary else ADRES


def _adres_operacji(klucz: str, pole: str = "", wpis_id: int | None = None) -> str:
    # Klucz `ordynacja.pismo_odbierz` to adres `/op/ordynacja/pismo_odbierz`; numer wpisu idzie w polu polecenia.
    modul, _, nazwa = klucz.partition(".")
    adres = f"/op/{modul}/{nazwa}"
    if pole and wpis_id is not None:
        adres = f"{adres}?{urlencode({pole: wpis_id})}"
    return adres


def _data(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _etykieta_rodzaju(wynik: WynikSprawUrzedowych, rodzaj: RodzajSprawy, wszystkie: bool) -> str:
    nazwa = _NAZWY_RODZAJU[rodzaj]
    # Rodzaj, który odmówił, nie ma liczby, bo program nie wie, ile tu jest spraw.
    if any(odmowa.rodzaj is rodzaj for odmowa in wynik.niesprawdzone):
        return f"{nazwa} (?)"
    liczba = next(liczba for liczba in wynik.liczby if liczba.rodzaj is rodzaj)
    return f"{nazwa} ({liczba.wszystkie if wszystkie else liczba.otwarte})"


def _filtry(wynik: WynikSprawUrzedowych, rodzaj: RodzajSprawy | None, wszystkie: bool) -> tuple[FiltrSprawy, ...]:
    stan = (
        FiltrSprawy(
            etykieta=f"Otwarte ({sum(1 for w in wynik.wiersze if w.otwarta)})",
            adres=_adres(rodzaj, False),
            aktywny=not wszystkie,
        ),
        FiltrSprawy(
            etykieta=f"Wszystkie ({len(wynik.wiersze)})",
            adres=_adres(rodzaj, True),
            aktywny=wszystkie,
        ),
    )
    rodzaje = (
        FiltrSprawy(etykieta="Wszystkie rodzaje", adres=_adres(None, wszystkie), aktywny=rodzaj is None),
        *(
            FiltrSprawy(
                etykieta=_etykieta_rodzaju(wynik, rodzaj_filtra, wszystkie),
                adres=_adres(rodzaj_filtra, wszystkie),
                aktywny=rodzaj is rodzaj_filtra,
            )
            for rodzaj_filtra in RodzajSprawy
        ),
    )
    return stan + rodzaje


def _komorki(sprawa: SprawaUrzedowa) -> tuple[Komorka, ...]:
    return (
        Komorka(tekst=sprawa.opis),
        Komorka(tekst=sprawa.organ),
        Komorka(tekst=sprawa.znak),
        Komorka(
            tekst=_NAZWY_STANU[sprawa.stan],
            ton=Ton.UWAGA if sprawa.stan in _PILNE else Ton.ZWYKLY,
        ),
        Komorka(tekst=_data(sprawa.termin) if sprawa.termin is not None else "bez terminu"),
    )


def _wiersz(sprawa: SprawaUrzedowa, rodzaj: RodzajSprawy | None, wszystkie: bool, wybrany: int | None) -> Wiersz:
    return Wiersz(
        id=str(sprawa.id),
        adres=_adres(rodzaj, wszystkie, sprawa.id),
        komorki=_komorki(sprawa),
        wybrany=sprawa.id == wybrany,
    )


def _czynnosc(czynnosc: CzynnoscSprawy, wpis_id: int) -> Czynnosc:
    # Zablokowana czynność nie ma odsyłacza, tylko powód; operacja i tak sprawdzi warunek ponownie.
    if czynnosc.blokada:
        return Czynnosc(etykieta=czynnosc.nazwa, adres="", powod=czynnosc.blokada)
    return Czynnosc(etykieta=czynnosc.nazwa, adres=_adres_operacji(czynnosc.operacja, czynnosc.pole, wpis_id))


def _wybrana(sprawa: SprawaUrzedowa) -> WybranaSprawa:
    dane = [Para(etykieta="Stan", wartosc=_NAZWY_STANU[sprawa.stan])]
    if sprawa.organ:
        dane.append(Para(etykieta="Organ", wartosc=sprawa.organ))
    if sprawa.znak:
        dane.append(Para(etykieta="Znak", wartosc=sprawa.znak))
    dane.append(Para(etykieta="Termin", wartosc=_data(sprawa.termin) if sprawa.termin is not None else "bez terminu"))
    return WybranaSprawa(
        tytul=sprawa.opis,
        dane=tuple(dane),
        czynnosci=tuple(_czynnosc(czynnosc, sprawa.wpis_id) for czynnosc in sprawa.czynnosci),
    )


def _tabela(wiersze: tuple[SprawaUrzedowa, ...], rodzaj: RodzajSprawy | None, wszystkie: bool, wybrany: int | None) -> Tabela:
    return Tabela(
        id="sprawy",
        podpis="Sprawy urzędowe",
        kolumny=(
            Kolumna(klucz="opis", naglowek="Sprawa"),
            Kolumna(klucz="organ", naglowek="Organ"),
            Kolumna(klucz="znak", naglowek="Znak"),
            Kolumna(klucz="stan", naglowek="Stan", rodzaj=RodzajKolumny.STAN),
            Kolumna(klucz="termin", naglowek="Termin", rodzaj=RodzajKolumny.DATA),
        ),
        wiersze=tuple(_wiersz(sprawa, rodzaj, wszystkie, wybrany) for sprawa in wiersze),
        pusto=Pusto(zdanie="Nie ma zapisanych spraw." if wszystkie else "Nie ma otwartych spraw."),
        panel=True,
    )


def widok(k: Kontekst, s: StanEkranu) -> WidokEkranu:
    rodzaj, wszystkie, wybrany = _parametry(s)
    wynik = usluga_sprawy_urzedowe.sprawy_urzedowe(k, PokazSprawyUrzedowe())
    widoczne = tuple(
        sprawa
        for sprawa in wynik.wiersze
        if (rodzaj is None or sprawa.rodzaj is rodzaj) and (wszystkie or sprawa.otwarta)
    )
    wybrana = next((sprawa for sprawa in wynik.wiersze if sprawa.id == wybrany), None)
    otwarte = sum(1 for sprawa in wynik.wiersze if sprawa.otwarta)
    return WidokEkranu(
        szablon="ekrany/ordynacja_sprawy.html",
        dane=DaneEkranuSprawy(
            komunikat=s.komunikat,
            zdanie=f"Otwartych spraw: {otwarte} z {len(wynik.wiersze)}.",
            filtry=_filtry(wynik, rodzaj, wszystkie),
            dodaj=tuple(Czynnosc(etykieta=etykieta, adres=_adres_operacji(klucz)) for etykieta, klucz in _DODAJ),
            tabela=_tabela(widoczne, rodzaj, wszystkie, wybrany.id if wybrana is not None else None),
            pokaz_wszystkie=_adres(rodzaj, True) if not wszystkie and not widoczne else "",
            wybrana=_wybrana(wybrana) if wybrana is not None else None,
            uwagi=wynik.uwagi,
            adres_listy=_adres(rodzaj, wszystkie),
        ),
    )


EKRAN = Ekran(
    adres=ADRES,
    nazwa="Sprawy urzędowe",
    operacje=("ordynacja.sprawy",),
    widok=widok,
    menu=Menu("Urząd", 5),
)
