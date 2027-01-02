"""Ekrany ulg firmy: dziesięć formularzy zgłoszeń i lista zgłoszeń z odsyłaczami do nich.

Formularz bierze pola z operacji, którą wykonuje zapis, więc ekran nie ma własnej listy pól. Pole zależne od wyboru
znika z formularza i przez to nie jest wysyłane. Wyjątek to pola tak/nie terminala, których reguła w danym tytule
nie czyta: dostają wartość „nie”, bo bez niej zapis nie przejdzie.

Lista czyta zgłoszenia z usługi `pokaz_zgloszenia`. Ekran niczego nie liczy, tylko składa wynik usługi w tabelę.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from eliczydlo.moduly.pit import usluga_ulgi_firmy
from eliczydlo.moduly.pit.dane_ulgi_firmy import ListaZgloszen, PokazZgloszenia
from eliczydlo.moduly.pit.operacje_ulgi_firmy import NAZWY_RODZAJU_ULGI, NAZWY_RODZAJU_ZGLOSZENIA, OPERACJA_LISTY_ZGLOSZEN
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.strona.dzialy import adres_operacji
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import Czynnosc, Komorka, Kolumna, Pusto, RodzajCzynnosci, Sekcja, Tabela, TabelaPol, Wiersz

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu
    from eliczydlo.strona.widok import Formularz, Komunikat, Pole, WierszPol

_NIE = "nie"
# Udział zmienił się w roku liczy się tylko w spółce cywilnej, więc poza nią te pola znikają z ekranu
_UDZIAL = frozenset({"udzial_licznik", "udzial_mianownik"})
_SEKCJA_UDZIALU = "Udział zmienił się w roku"
_PUSTO_ZGLOSZEN = "Nie ma zgłoszonych ulg."
_KOLUMNY_ZGLOSZEN = (
    Kolumna(klucz="ulga", naglowek="Ulga"),
    Kolumna(klucz="rodzaj", naglowek="Rodzaj"),
    Kolumna(klucz="wspolnik", naglowek="Wspólnik"),
    Kolumna(klucz="dzien_wpisu", naglowek="Dzień wpisu"),
)

type WidocznePola = Callable[[Mapping[str, str]], frozenset[str]]


@dataclass(frozen=True, slots=True)
class EkranUlgi:
    # Dane szablonu `ulgi_formularz.html`: formularz zgłoszenia albo lista z tabelą i odsyłaczami
    tytul: str
    zdanie: str
    formularz: Formularz | None = None
    tabela: Tabela | None = None
    odsylacze: tuple[Czynnosc, ...] = ()
    komunikat: Komunikat | None = None


def _bez_pol(_: Mapping[str, str]) -> frozenset[str]:
    return frozenset()


def _wiersz_termo(w: Mapping[str, str]) -> frozenset[str]:
    # Dzień zakończenia wpisuje się dopiero wtedy, gdy prace już się skończyły
    return frozenset({"dzien_zakonczenia"}) if w.get("prace_trwaja") == _NIE else frozenset()


def _wiersz_zabytki(w: Mapping[str, str]) -> frozenset[str]:
    # Pozwolenie i zaświadczenie dotyczą prac przy zabytku, a fundusz remontowy ich nie ma
    return frozenset({"pozwolenie", "dzien_zaswiadczenia"}) if w.get("rodzaj") == "PRACE" else frozenset()


def _wiersz_sponsoring(w: Mapping[str, str]) -> frozenset[str]:
    # Umowę z uczelnią podaje się tylko przy nauce, przy pozostałych celach zostaje pusta
    return frozenset({"umowa_z_uczelnia"}) if w.get("cel") == "NAUKA" else frozenset()


def _wiersz_asi(w: Mapping[str, str]) -> frozenset[str]:
    # Udział ASI i dzień progu dotyczą spółki, w której ASI ma udziały, a nie alternatywnej spółki inwestycyjnej
    return frozenset({"udzial_asi", "dzien_osiagniecia_progu"}) if w.get("cel") == "SPOLKA_KAPITALOWA" else frozenset()


def _terminal(w: Mapping[str, str]) -> frozenset[str]:
    if w.get("tytul") == "ZWROT_VAT":
        return frozenset({"maly_podatnik", "rozliczenie_vat", "okresy_zwrotu"})
    widoczne = {"dzien_poczatku", "zwolniony_z_kasy"}
    if w.get("tytul") == "ROZPOCZECIE":
        widoczne.add("terminal_w_12_miesiacach")
    return frozenset(widoczne)


@dataclass(frozen=True, slots=True)
class _Zasady:
    # `warunkowe` i `widoczne` dotyczą pól na poziomie formularza, `warunkowe_wiersza` i `widoczne_wiersza` pól wiersza
    # tabeli pozycji. Wiersz widzi tylko swoje wartości, bez prefiksu `pozycje.<nr>.`.
    warunkowe: frozenset[str] = frozenset()
    widoczne: WidocznePola = _bez_pol
    warunkowe_wiersza: frozenset[str] = frozenset()
    widoczne_wiersza: WidocznePola = _bez_pol
    # Zmiana pola sterującego odświeża formularz, bo od niego zależą pozostałe pola
    sterujace: frozenset[str] = frozenset()
    # Pola tak/nie, które ekran ukrywa, dostają wartość „nie”
    tak_nie_ukryte: tuple[str, ...] = ()


def _nazwa(klucz: str) -> str:
    # Pole w tabeli ma klucz `pozycje.0.cel`, a jego nazwa to ostatni człon
    return klucz.rsplit(".", 1)[-1]


def _pole(pole: Pole, sterujace: frozenset[str]) -> Pole:
    return dataclasses.replace(pole, odswieza=True) if _nazwa(pole.klucz) in sterujace else pole


def _przytnij_tabele(tabela: TabelaPol, wartosci: Mapping[str, str], z: _Zasady) -> TabelaPol:
    wiersze: list[WierszPol] = []
    for wiersz in tabela.wiersze:
        numer = int(wiersz.pola[0].klucz.split(".")[-2])
        prefiks = f"{tabela.klucz}.{numer}."
        wartosci_wiersza = {klucz[len(prefiks) :]: wartosc for klucz, wartosc in wartosci.items() if klucz.startswith(prefiks)}
        ukryte = z.warunkowe_wiersza - z.widoczne_wiersza(wartosci_wiersza)
        pola = tuple(_pole(p, z.sterujace) for p in wiersz.pola if _nazwa(p.klucz) not in ukryte)
        wiersze.append(dataclasses.replace(wiersz, pola=pola))
    return dataclasses.replace(tabela, wiersze=tuple(wiersze))


def _przytnij(formularz: Formularz, wartosci: Mapping[str, str], z: _Zasady, ukryte: frozenset[str]) -> Formularz:
    czesci: list[Sekcja | TabelaPol] = []
    udzial: list[Pole] = []
    for czesc in formularz.czesci:
        if isinstance(czesc, TabelaPol):
            czesci.append(_przytnij_tabele(czesc, wartosci, z))
            continue
        pola = tuple(_pole(p, z.sterujace) for p in czesc.pola if p.klucz not in ukryte and p.klucz not in _UDZIAL)
        udzial.extend(_pole(p, z.sterujace) for p in czesc.pola if p.klucz in _UDZIAL and p.klucz not in ukryte)
        if pola:
            czesci.append(dataclasses.replace(czesc, pola=pola))
    if udzial:
        czesci.append(Sekcja(tytul=_SEKCJA_UDZIALU, pola=tuple(udzial)))
    return dataclasses.replace(formularz, czesci=tuple(czesci))


def _tak_nie(formularz: Formularz, ukryte: frozenset[str], z: _Zasady) -> Formularz:
    # Ukryte pole tak/nie idzie do zapisu jako „nie”, bo reguła tego tytułu go nie czyta
    dodatkowe = tuple((nazwa, _NIE) for nazwa in z.tak_nie_ukryte if nazwa in ukryte)
    if not dodatkowe:
        return formularz
    zapis = dataclasses.replace(formularz.zapis, pola=formularz.zapis.pola + dodatkowe)
    return dataclasses.replace(formularz, zapis=zapis)


def _widok(k: Kontekst, stan: StanEkranu, klucz: str, z: _Zasady) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.operacje import dzien_formularza, formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(klucz)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    wartosci = dict(stan.wartosci)
    spolka = k.firma.na_dzien(dzien_formularza(k, op, wartosci)).opodatkowanie is Opodatkowanie.U_WSPOLNIKOW
    ukryte = (z.warunkowe - z.widoczne(wartosci)) | (frozenset() if spolka else _UDZIAL)
    formularz = _tak_nie(_przytnij(formularz, wartosci, z, ukryte), ukryte, z)
    return WidokEkranu(
        szablon="ulgi_formularz.html",
        dane=EkranUlgi(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


def _ekran(adres: str, nazwa: str, klucz: str, z: _Zasady) -> Ekran:
    return Ekran(adres=adres, nazwa=nazwa, operacje=(klucz,), widok=lambda k, s: _widok(k, s, klucz, z))


# Adres, nazwa, operacja zapisu i zasady widoczności każdego z dziesięciu ekranów zgłoszeń
_EKRANY_ZGLOSZEN: tuple[tuple[str, str, str, _Zasady], ...] = (
    ("/ulgi/termomodernizacja", "Termomodernizacja", "pit.ulga_termo_zglos", _Zasady()),
    (
        "/ulgi/termomodernizacja/rozliczenie",
        "Doliczenie termomodernizacji",
        "pit.doliczenie_termo_zglos",
        _Zasady(
            warunkowe_wiersza=frozenset({"dzien_zakonczenia"}),
            widoczne_wiersza=_wiersz_termo,
            sterujace=frozenset({"prace_trwaja"}),
        ),
    ),
    (
        "/ulgi/zabytki",
        "Ulga na zabytki",
        "pit.ulga_zabytki_zglos",
        _Zasady(
            warunkowe_wiersza=frozenset({"pozwolenie", "dzien_zaswiadczenia"}),
            widoczne_wiersza=_wiersz_zabytki,
            sterujace=frozenset({"rodzaj"}),
        ),
    ),
    ("/ulgi/zabytki/zwrot", "Doliczenie z zabytków", "pit.doliczenie_zabytki_zglos", _Zasady()),
    (
        "/ulgi/sponsoring",
        "Ulga na sponsoring",
        "pit.ulga_sponsoring_zglos",
        _Zasady(
            warunkowe_wiersza=frozenset({"umowa_z_uczelnia"}),
            widoczne_wiersza=_wiersz_sponsoring,
            sterujace=frozenset({"cel"}),
        ),
    ),
    (
        "/ulgi/asi",
        "Ulga na udziały w ASI",
        "pit.ulga_asi_zglos",
        _Zasady(
            warunkowe_wiersza=frozenset({"udzial_asi", "dzien_osiagniecia_progu"}),
            widoczne_wiersza=_wiersz_asi,
            sterujace=frozenset({"cel"}),
        ),
    ),
    ("/ulgi/asi/sprzedaz", "Zbycie udziałów ASI", "pit.doliczenie_asi_zglos", _Zasady()),
    (
        "/ulgi/terminal",
        "Ulga na terminal płatniczy",
        "pit.ulga_terminal_zglos",
        _Zasady(
            warunkowe=frozenset(
                {
                    "maly_podatnik",
                    "rozliczenie_vat",
                    "okresy_zwrotu",
                    "dzien_poczatku",
                    "zwolniony_z_kasy",
                    "terminal_w_12_miesiacach",
                }
            ),
            widoczne=_terminal,
            sterujace=frozenset({"tytul"}),
            tak_nie_ukryte=("maly_podatnik", "zwolniony_z_kasy", "terminal_w_12_miesiacach"),
        ),
    ),
    ("/ulgi/zolnierze", "Ulga na żołnierzy WOT", "pit.ulga_wot_zglos", _Zasady()),
    ("/ulgi/robot-sprzedaz", "Zbycie robota", "pit.doliczenie_robotyzacja_zglos", _Zasady()),
)


def _odsylacze() -> tuple[Czynnosc, ...]:
    return tuple(
        Czynnosc(etykieta=nazwa, adres=adres, rodzaj=RodzajCzynnosci.ODSYLACZ) for adres, nazwa, _, _ in _EKRANY_ZGLOSZEN
    )


def _rok(stan: StanEkranu) -> int | None:
    surowy = (dict(stan.parametry) | dict(stan.wartosci)).get("rok", "")
    return int(surowy) if surowy.isdigit() else None


def _data(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _tabela(lista: ListaZgloszen, rok: int) -> Tabela:
    ulgi = dict(NAZWY_RODZAJU_ULGI)
    rodzaje = dict(NAZWY_RODZAJU_ZGLOSZENIA)
    # Cofnięcie wiersza to odsyłacz do operacji cofnięcia z identyfikatorem zgłoszenia
    cofnij = adres_operacji("pit.ulga_zgloszenie_cofnij")
    return Tabela(
        id="zgloszenia",
        podpis=f"Zgłoszone ulgi za rok {rok}",
        kolumny=_KOLUMNY_ZGLOSZEN,
        wiersze=tuple(
            Wiersz(
                id=str(w.id),
                adres=f"{cofnij}?{urlencode({'id': w.id})}",
                komorki=(
                    Komorka(tekst=ulgi[w.ulga]),
                    Komorka(tekst=rodzaje[w.rodzaj]),
                    Komorka(tekst=w.wspolnik or "właściciel firmy"),
                    Komorka(tekst=_data(w.dzien_wpisu)),
                ),
            )
            for w in lista.wiersze
        ),
        pusto=Pusto(zdanie=_PUSTO_ZGLOSZEN),
    )


def _widok_listy(k: Kontekst, stan: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy z tego samego powodu co w `_widok`
    from eliczydlo.strona.operacje import formularz_operacji
    from eliczydlo.strona.przeklad import formularz_z_odmowa

    op = stan.rejestr.operacja(OPERACJA_LISTY_ZGLOSZEN.klucz)
    formularz = formularz_operacji(k, op, stan)
    komunikat = stan.komunikat
    if stan.odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, stan.odmowy)
    rok = _rok(stan)
    tabela = None if rok is None else _tabela(usluga_ulgi_firmy.pokaz_zgloszenia(k, PokazZgloszenia(rok=rok)), rok)
    return WidokEkranu(
        szablon="ulgi_formularz.html",
        dane=EkranUlgi(
            tytul=op.nazwa,
            zdanie=op.opis,
            formularz=formularz,
            tabela=tabela,
            odsylacze=_odsylacze(),
            komunikat=komunikat,
        ),
    )


EKRAN_LISTY_ZGLOSZEN = Ekran(
    adres="/ulgi",
    nazwa="Ulgi",
    operacje=(OPERACJA_LISTY_ZGLOSZEN.klucz,),
    widok=_widok_listy,
    menu=Menu("PIT", 61),
)

EKRANY_ULGI: tuple[Ekran, ...] = (
    *(_ekran(adres, nazwa, klucz, z) for adres, nazwa, klucz, z in _EKRANY_ZGLOSZEN),
    EKRAN_LISTY_ZGLOSZEN,
)
