"""Trasy operacji na stronie: formularz, wynik jako lista albo karta, zapis i odmowy.

Strona nic nie liczy. Zapis idzie przez `wykonaj`, odczyt przez `odczytaj`, a wejście
danych przez `z_tekstow`, czyli tymi funkcjami, które woła wiersz poleceń.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import re
import typing
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from enum import Enum
from types import UnionType
from typing import TYPE_CHECKING, cast
from urllib.parse import urlencode

from fastapi import FastAPI, Request, Response
from fastapi.responses import RedirectResponse
from starlette.datastructures import UploadFile

from eliczydlo.operacje.deklaracja import (
    Skutek,
    StanWykonania,
    WynikKarta,
    WynikLista,
    WynikPlik,
    Zakres,
    typy_pol,
    ukryte_zlozone,
    zagniezdzona_jednostkowa,
)
from eliczydlo.operacje.srodowisko import sesja
from eliczydlo.operacje.wejscie_danych import FormyDaty, PoleNiewpisane, czesciowe_z_tekstow, tekst_pola, z_tekstow
from eliczydlo.operacje.wykonanie import (
    Wykonanie,
    Zlecenie,
    ZlecenieGrupy,
    odczytaj,
    przygotuj,
    przygotuj_wiele,
    stan,
    wykonaj,
    wykonania_grupy,
    zlec,
    zlec_wiele,
)
from eliczydlo.silnik.kontekst import Kontekst, Wejscie, Wykonawca
from eliczydlo.silnik.kwoty import Jednostka, czy_kwota_dziesietna, czy_typ_kwoty_dziesietnej, wartosc_tekst
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.slad import Kwota
from eliczydlo.silnik.wybor import Gdy
from eliczydlo.strona import dodatki_potwierdzenia
from eliczydlo.strona.ekrany import Ekran, StanEkranu, WidokEkranu
from eliczydlo.strona.firmy import dostep, firmy
from eliczydlo.strona.menu import PROGRAM_TYLKO_LOKALNIE, adres_operacji
from eliczydlo.strona.odmowy import status_formularza
from eliczydlo.strona.pliki import nazwa_archiwum, odpowiedz_wyniku, wczytaj_plik
from eliczydlo.strona.przeklad import formularz_z_odmowa, komunikat_z_odmowy
from eliczydlo.strona.okres import dozwolony_powrot, miesiac_strony, miesiac_z_adresu, rok_rozliczany, z_miesiacem
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.straze import tozsamosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony
from eliczydlo.strona.widok import (
    CzescDanych,
    Czynnosc,
    Filtr,
    Formularz,
    Komorka,
    Komunikat,
    Kolumna,
    Odbiorca,
    Para,
    Pole,
    Potwierdzenie,
    Pusto,
    RodzajCzynnosci,
    RodzajKolumny,
    RodzajPola,
    Sekcja,
    StanWysylki,
    Szukanie,
    Tabela,
    TabelaPol,
    Ton,
    Wiersz,
    WierszPol,
    WynikWysylki,
    Zgoda,
)

if TYPE_CHECKING:
    from pathlib import Path

    from _typeshed import DataclassInstance
    from starlette.datastructures import FormData

    from eliczydlo.operacje.deklaracja import CofaOperacja, CzynnoscWiersza, KolumnaWyniku, PoleWejscia
    from eliczydlo.operacje.rejestr import OperacjaRejestru, Rejestr
    from eliczydlo.operacje.srodowisko import Srodowisko
    from eliczydlo.operacje.wykonanie import Przygotowane, PrzygotowaneGrupy

# Kod odmowy pola, którego nie ma w formularzu. W GET oznacza pusty formularz, a nie błąd.
_KOD_BRAK_POLA = "operacje.brak_pola"
# Pola formularza i parametry adresu, które nie są wejściem operacji
# Pola potwierdzenia (`dane`, podgląd, przepisanie i wybrane dokumenty) nie są wejściem operacji
_RESERWACJA = frozenset(
    {"csrf", "id_polecenia", "czynnosc", "miesiac", "wybrany", "filtr", "szukaj", "strona", "powrot", "dane", "skrot_podgladu", "przepisz", "wybrane"}
)
_ROZMIAR_STRONY = 100
_ID_POLECENIA = re.compile(r"[0-9a-f]{32}")
# Adres pliku z wyniku, `/pliki/<klucz>`; klucz nie ma ukośnika ani znaków adresu
_ADRES_PLIKU = re.compile(r"/pliki/([^/?#]+)")
# Przedrostek pola z zaznaczoną podpowiedzią; wartość zastępuje tekst pola o tej samej nazwie
_PODPOWIEDZ = "podpowiedz."
# Szablon rysuje pole miesiąca jako wybór `<pole>.miesiac` i wpis roku `<pole>.rok`
_KONCOWKA_MIESIAC = ".miesiac"
# Wartość wyboru miesiąca, która znaczy cały rok. Bez niej pusty miesiąc nie może być rokiem.
_CALY_ROK = "rok"
_KONCOWKA_ROK = ".rok"
# Pole roku w odczycie, które program wypełnia rokiem obrotowym z ramy, gdy użytkownik go nie wpisał
_POLE_ROKU = "rok"


@dataclass(frozen=True, slots=True)
class EkranOperacji:
    # Dane szablonów `operacja.html` i `odmowa.html`; pusta część się nie rysuje
    tytul: str = ""
    zdanie: str = ""
    czynnosc: Czynnosc | None = None
    komunikat: Komunikat | None = None
    formularz: Formularz | None = None
    tabela: Tabela | None = None
    karta: tuple[Para, ...] = ()
    panel_tytul: str = ""
    panel_pary: tuple[Para, ...] = ()
    zamknij: str = ""


@dataclass(frozen=True, slots=True)
class _Strona:
    ust: UstawieniaStrony
    sr: Srodowisko
    ekrany: tuple[Ekran, ...]


def _adres_z(klucz: str, pary: tuple[tuple[str, str], ...]) -> str:
    adres = adres_operacji(klucz)
    return f"{adres}?{urlencode(pary)}" if pary else adres


def _atrybut(obiekt: object, nazwa: str) -> object:
    return getattr(obiekt, nazwa)


def _rozpakuj(adnotacja: object) -> tuple[object, bool]:
    # `X | None` to pole nieobowiązkowe, a jego typem jest X
    if typing.get_origin(adnotacja) in (UnionType, typing.Union):
        argumenty = [arg for arg in typing.get_args(adnotacja) if arg is not type(None)]
        if len(argumenty) == 1:
            return argumenty[0], True
    return adnotacja, False


def _rodzaj_pola(typ: object) -> RodzajPola:
    if typ is str:
        return RodzajPola.TEKST
    if czy_typ_kwoty_dziesietnej(typ):
        return RodzajPola.KWOTA
    if typ is int:
        return RodzajPola.LICZBA
    if typ is date:
        return RodzajPola.DATA
    if typ is Okres:
        return RodzajPola.MIESIAC
    if typ is bool:
        return RodzajPola.TAK_NIE
    if typ is Plik:
        return RodzajPola.PLIK
    if isinstance(typ, type) and issubclass(typ, Enum):
        return RodzajPola.LISTA if len(typ.__members__) >= 6 else RodzajPola.WYBOR
    raise ValueError(f"Pole formularza nie obsługuje typu {typ!r}.")


def _rodzaj_kolumny(kolumna: KolumnaWyniku[object], wiersz: type) -> RodzajKolumny:
    if kolumna.rodzaj is not None:
        return kolumna.rodzaj
    typ, _ = _rozpakuj(_typ_pola_wiersza(wiersz, kolumna.nazwa))
    if czy_typ_kwoty_dziesietnej(typ) or typ is Kwota:
        return RodzajKolumny.KWOTA
    if typ is int:
        return RodzajKolumny.LICZBA
    if typ is date:
        return RodzajKolumny.DATA
    return RodzajKolumny.TEKST


def _tekst_komorki(kolumna: KolumnaWyniku[object], wartosc: object) -> str:
    if wartosc is None:
        return kolumna.brak
    if isinstance(wartosc, Enum):
        for czlonek, napis in kolumna.nazwy:
            if czlonek is wartosc:
                return napis
        return wartosc.name
    if isinstance(wartosc, bool):
        return "tak" if wartosc else "nie"
    if isinstance(wartosc, Kwota):
        return wartosc_tekst(wartosc.wartosc, wartosc.jednostka)
    if czy_kwota_dziesietna(wartosc):
        return wartosc_tekst(wartosc, Jednostka.ZL)
    if isinstance(wartosc, date):
        return f"{wartosc:%d.%m.%Y}"
    if isinstance(wartosc, Okres):
        # Pełny miesiąc pokazuje się jak dotychczas, dłuższy okres jako zakres, bo sam początek był mylący
        if wartosc == Okres.miesiac(wartosc.od.year, wartosc.od.month):
            return f"{wartosc.od:%m.%Y}"
        return f"{wartosc.od:%d.%m.%Y} do {wartosc.do:%d.%m.%Y}"
    return str(wartosc)


def _wiersze_pozycji(wartosci: Mapping[str, str], nazwa: str) -> tuple[int, ...]:
    # Wiersz istnieje, gdy jest w nim choć jedno pole `nazwa.<nr>.<pole>`
    prefiks = nazwa + "."
    numery: set[int] = set()
    for klucz in wartosci:
        if klucz.startswith(prefiks):
            numer = klucz[len(prefiks) :].partition(".")[0]
            if numer.isdigit():
                numery.add(int(numer))
    return tuple(sorted(numery))


def _pole_po_nazwie(pola: tuple[PoleWejscia, ...], nazwa: str) -> PoleWejscia | None:
    # Nazwa z kropkami wchodzi w pozycje zagnieżdżonych dataklas, np. `prawo.dzieci`
    glowa, kropka, reszta = nazwa.partition(".")
    pole = next((p for p in pola if p.nazwa == glowa), None)
    if pole is None or not kropka:
        return pole
    return _pole_po_nazwie(pole.pozycje, reszta)


def _podpola_pozycji(op: OperacjaRejestru, nazwa: str) -> tuple[str, ...]:
    pole = _pole_po_nazwie(op.pola, nazwa)
    if pole is None:
        raise ValueError(f"Operacja {op.klucz} nie ma pola pozycji {nazwa}.")
    return tuple(sub.nazwa for sub in pole.pozycje)


def _zastosuj_czynnosc(teksty: dict[str, str], czynnosc: str, op: OperacjaRejestru) -> dict[str, str]:
    # `dodaj:<pole>` dopisuje pusty wiersz, `usun:<pole>.<nr>` usuwa wiersz i przesuwa następne
    wynik = dict(teksty)
    if czynnosc.startswith("dodaj:"):
        nazwa = czynnosc.removeprefix("dodaj:")
        nastepny = (_wiersze_pozycji(wynik, nazwa) or (-1,))[-1] + 1
        for podpole in _podpola_pozycji(op, nazwa):
            wynik[f"{nazwa}.{nastepny}.{podpole}"] = ""
        return wynik
    if czynnosc.startswith("usun:"):
        nazwa, _, numer = czynnosc.removeprefix("usun:").rpartition(".")
        if not numer.isdigit():
            return wynik
        usuwany = int(numer)
        nowe: dict[str, str] = {}
        for klucz, wartosc in wynik.items():
            if klucz.startswith(nazwa + "."):
                indeks, _, podpole = klucz[len(nazwa) + 1 :].partition(".")
                if indeks.isdigit():
                    i = int(indeks)
                    if i == usuwany:
                        continue
                    if i > usuwany:
                        nowe[f"{nazwa}.{i - 1}.{podpole}"] = wartosc
                        continue
            nowe[klucz] = wartosc
        return nowe
    return wynik


def _klasa_wiersza(op: OperacjaRejestru) -> type:
    # Kolumny listy nazywają pola wiersza, a nie wyniku, więc klasę bierze się z elementu `wiersze`
    wynik = typing.get_type_hints(op.wykonaj).get("return")
    if not (isinstance(wynik, type) and dataclasses.is_dataclass(wynik)):
        raise ValueError(f"Operacja {op.klucz} ma wynik listy, a jej wykonaj nie zwraca dataklasy.")
    element, _ = _rozpakuj(typy_pol(wynik)["wiersze"])
    return cast("type", typing.get_args(element)[0])


def _typ_pola_wiersza(wiersz: type, nazwa: str) -> object:
    # Kolumna to pole dataklasy albo właściwość z adnotacją zwrotu, np. `Czynnosc.rodzaj`; inna nazwa to błąd deklaracji
    typy = typy_pol(wiersz)
    if nazwa in typy:
        return typy[nazwa]
    atrybut = inspect.getattr_static(wiersz, nazwa, None)
    if isinstance(atrybut, property) and atrybut.fget is not None:
        zwrot = typing.get_type_hints(atrybut.fget).get("return")
        if zwrot is None:
            raise ValueError(f"Właściwość {nazwa} wiersza {wiersz.__name__} nie ma adnotacji zwrotu.")
        return zwrot
    raise ValueError(f"Kolumna {nazwa} nie jest polem ani właściwością wiersza {wiersz.__name__}.")


def _dzien_i_blad(k: Kontekst, op: OperacjaRejestru, teksty: Mapping[str, str]) -> tuple[date, OpisOdmowy | None]:
    # Dzień to `op.dzien` z deklaracji, czytany z pól, które już mają wartość. Brak wpisu daje dzisiejszy dzień,
    # a zła wartość pola wychodzi jako odmowa, bo program nie zgaduje dnia.
    dzisiaj = k.zegar.dzis()
    if op.dzien is None:
        return dzisiaj, None
    polecenie = czesciowe_z_tekstow(op, _wejscie(op, teksty), FormyDaty.KALENDARZ)
    dzien = cast("Callable[[object], date]", op.dzien)
    try:
        return dzien(polecenie), None
    except PoleNiewpisane:
        return dzisiaj, None
    except Odmowa as blad:
        # Zła data nie zatrzymuje rysowania formularza: liczy się na dziś, a błąd wraca przy polu daty
        return dzisiaj, blad.opis()


def dzien_formularza(k: Kontekst, op: OperacjaRejestru, teksty: Mapping[str, str]) -> date:
    return _dzien_i_blad(k, op, teksty)[0]


def _odmowy_dnia(k: Kontekst, op: OperacjaRejestru, teksty: Mapping[str, str]) -> tuple[OpisOdmowy, ...]:
    # Zła data wpisana w formularzu wraca jako odmowa przy polu daty, z wpisanym tekstem zostawionym w polu
    blad = _dzien_i_blad(k, op, teksty)[1]
    return () if blad is None else (blad,)


def _wybory(pole: PoleWejscia, typ: object, k: Kontekst, dzien: date) -> tuple[tuple[str, str], ...]:
    if pole.wybory is not None:
        return pole.wybory(k, dzien)
    if pole.nazwy:
        return tuple((czlonek.name, napis) for czlonek, napis in pole.nazwy)
    if isinstance(typ, type) and issubclass(typ, Enum):
        return tuple((czlonek.name, czlonek.name) for czlonek in typ)
    return ()


def _pole_formularza(
    k: Kontekst, pole: PoleWejscia, typ: object, wartosci: Mapping[str, str], dzien: date, klucz: str
) -> Pole:
    base, opcjonalne = _rozpakuj(typ)
    wartosc = wartosci.get(klucz)
    if wartosc is None and pole.podstaw is not None:
        wartosc = pole.podstaw(k)
    if pole.podpowiedzi is not None:
        # Lista ma nazwy, w których jest wpisany tekst, bez względu na wielkość liter; inną wartość wolno wpisać
        szukany = (wartosc or "").casefold()
        nazwy = tuple((nazwa, nazwa) for nazwa in pole.podpowiedzi(k) if szukany in nazwa.casefold())
        return Pole(
            klucz=klucz,
            etykieta=pole.etykieta,
            rodzaj=RodzajPola.PODPOWIEDZ,
            wartosc=wartosc or "",
            podpowiedz=pole.podpowiedz,
            opcjonalne=pole.nieobowiazkowe or opcjonalne,
            wybory=nazwy,
            klucz_wyboru=f"{_PODPOWIEDZ}{klucz}",
        )
    wybory = _wybory(pole, base, k, dzien)
    rodzaj = pole.rodzaj if pole.rodzaj is not None else _rodzaj_pola(base)
    # Liczbowe pole z wyborem (np. numer osoby) pokazuje listę, a zapisuje wybrany napis, który `_zamien` zamienia na liczbę.
    if wybory and rodzaj in (RodzajPola.TEKST, RodzajPola.LICZBA):
        rodzaj = RodzajPola.WYBOR
    czesci_miesiaca = (klucz + _KONCOWKA_ROK, klucz + _KONCOWKA_MIESIAC)
    if rodzaj is RodzajPola.MIESIAC and any(czesc in wartosci for czesc in czesci_miesiaca):
        # Pole miesiąca wpisane przez użytkownika wraca z dwóch części, które formularz rysuje osobno
        wartosc = "-".join(wartosci.get(czesc, "") for czesc in czesci_miesiaca)
    return Pole(
        klucz=klucz,
        etykieta=pole.etykieta,
        rodzaj=rodzaj,
        wartosc=wartosc or "",
        podpowiedz=pole.podpowiedz,
        opcjonalne=pole.nieobowiazkowe or opcjonalne,
        wybory=wybory,
        wybrane=(wartosc or "") if wybory else "",
    )


def _tabela_pol(
    k: Kontekst, pole: PoleWejscia, typ: object, wartosci: Mapping[str, str], dzien: date, klucz: str
) -> TabelaPol:
    # `tuple[X, ...]` to tabela wierszy, a każde pole X to kolumna z jego `pozycje`. Klucz niesie pełną ścieżkę pola.
    element, _ = _rozpakuj(typ)
    argumenty = typing.get_args(element)
    typy_elementu = typy_pol(cast("type", argumenty[0]))
    numery = _wiersze_pozycji(wartosci, klucz) or (0,)
    wiersze = tuple(
        WierszPol(
            pola=tuple(
                _pole_formularza(k, sub, typy_elementu[sub.nazwa], wartosci, dzien, f"{klucz}.{numer}.{sub.nazwa}")
                for sub in pole.pozycje
            )
        )
        for numer in numery
    )
    return TabelaPol(klucz=klucz, tytul=pole.etykieta, wiersze=wiersze, dodaj="Dodaj wiersz")


def _czesci_jednostkowe(
    k: Kontekst, pole: PoleWejscia, typ: object, wartosci: Mapping[str, str], dzien: date, klucz: str
) -> tuple[Sekcja | TabelaPol, ...]:
    # Pojedyncza dataklasa (np. `prawo`) to sekcja o tytule pola. Jej tabele i zagnieżdżone dataklasy idą za sekcją.
    base, _ = _rozpakuj(typ)
    typy = typy_pol(cast("type", base))
    pola: list[Pole] = []
    reszta: list[Sekcja | TabelaPol] = []
    for sub in pole.pozycje:
        podklucz = f"{klucz}.{sub.nazwa}"
        typ_sub = typy[sub.nazwa]
        if not sub.pozycje:
            pola.append(_pole_formularza(k, sub, typ_sub, wartosci, dzien, podklucz))
        elif zagniezdzona_jednostkowa(sub, typ_sub):
            reszta.extend(_czesci_jednostkowe(k, sub, typ_sub, wartosci, dzien, podklucz))
        else:
            reszta.append(_tabela_pol(k, sub, typ_sub, wartosci, dzien, podklucz))
    sekcja: list[Sekcja | TabelaPol] = [Sekcja(tytul=pole.etykieta, pola=tuple(pola))] if pola else []
    return (*sekcja, *reszta)


def _wartosc_ukrytego(k: Kontekst, pole: PoleWejscia, wartosci: Mapping[str, str]) -> str:
    wartosc = wartosci.get(pole.nazwa)
    if wartosc is None and pole.podstaw is not None:
        wartosc = pole.podstaw(k)
    return wartosc or ""


def formularz_operacji(k: Kontekst, op: OperacjaRejestru, stan: StanEkranu) -> Formularz:
    wartosci = dict(stan.wartosci)
    dzien = dzien_formularza(k, op, wartosci)
    typy = typy_pol(op.polecenie)
    cechy = k.firma.na_dzien(dzien) if any(pole.gdy != Gdy() for pole in op.pola) else None
    czesci: list[tuple[str, list[Pole]] | Sekcja | TabelaPol] = []
    # Pole ukryte idzie w formularzu jako `<input type="hidden">`. Typ, którego formularz nie przenosi, zostaje poza nim.
    zlozone = ukryte_zlozone(op.polecenie, op.pola)
    ukryte: list[tuple[str, str]] = []
    for pole in op.pola:
        if pole.ukryte:
            if pole.nazwa not in zlozone:
                ukryte.append((pole.nazwa, _wartosc_ukrytego(k, pole, wartosci)))
            continue
        if cechy is not None and not pole.gdy.pasuje(cechy):
            continue
        if pole.pozycje and zagniezdzona_jednostkowa(pole, typy[pole.nazwa]):
            czesci.extend(_czesci_jednostkowe(k, pole, typy[pole.nazwa], wartosci, dzien, pole.nazwa))
            continue
        if pole.pozycje:
            czesci.append(_tabela_pol(k, pole, typy[pole.nazwa], wartosci, dzien, pole.nazwa))
            continue
        widoczne = _pole_formularza(k, pole, typy[pole.nazwa], wartosci, dzien, pole.nazwa)
        if czesci and isinstance(czesci[-1], tuple) and czesci[-1][0] == pole.sekcja:
            czesci[-1][1].append(widoczne)
        else:
            czesci.append((pole.sekcja, [widoczne]))
    adres = adres_operacji(op.klucz)
    identyfikator = "formularz-" + op.klucz.replace(".", "-")
    if op.skutek is Skutek.ODCZYT:
        zapis = Czynnosc(
            etykieta=op.nazwa, adres=adres, rodzaj=RodzajCzynnosci.ODCZYT, formularz=identyfikator, pola=tuple(ukryte)
        )
    else:
        zapis = Czynnosc(
            etykieta=op.nazwa,
            adres=adres,
            rodzaj=RodzajCzynnosci.ZAPIS,
            id_polecenia=stan.id_polecenia,
            formularz=identyfikator,
            pola=tuple(ukryte),
        )
    return Formularz(
        id=identyfikator,
        zapis=zapis,
        czesci=tuple(
            czesc if isinstance(czesc, Sekcja | TabelaPol) else Sekcja(tytul=czesc[0], pola=tuple(czesc[1]))
            for czesc in czesci
        ),
        przelicz=adres + "/formularz",
        wroc=dict(stan.parametry).get("powrot", ""),
    )


def _dane_formularza(form: FormData) -> dict[str, str]:
    # Pliki nie są tekstem, więc zostają poza wejściem tekstowym. Zaznaczona podpowiedź zastępuje tekst swojego pola.
    teksty = {
        klucz: wartosc
        for klucz, wartosc in form.multi_items()
        if isinstance(wartosc, str) and klucz not in _RESERWACJA and not klucz.startswith(_PODPOWIEDZ)
    }
    for klucz, wartosc in form.multi_items():
        if klucz.startswith(_PODPOWIEDZ) and isinstance(wartosc, str):
            teksty[klucz.removeprefix(_PODPOWIEDZ)] = wartosc
    return teksty


def _sciezki_miesiecy(op: OperacjaRejestru) -> frozenset[str]:
    # Wiersz pozycji ma numer, który przesuwa się przy dodaniu i usunięciu, więc w ścieżce stoi `*` zamiast numeru
    wynik: set[str] = set()
    _zbierz_miesiace(op.pola, typy_pol(op.polecenie), "", wynik)
    return frozenset(wynik)


def _zbierz_miesiace(pola: tuple[PoleWejscia, ...], typy: Mapping[str, object], prefiks: str, wynik: set[str]) -> None:
    for pole in pola:
        nazwa = prefiks + pole.nazwa
        if pole.pozycje:
            element, _ = _rozpakuj(typy[pole.nazwa])
            if typing.get_origin(element) is tuple:
                _zbierz_miesiace(pole.pozycje, typy_pol(cast("type", typing.get_args(element)[0])), nazwa + ".*.", wynik)
            else:
                # Pojedyncza dataklasa nie ma numeru wiersza, więc jej pola idą z prefiksem `nazwa.`
                _zbierz_miesiace(pole.pozycje, typy_pol(cast("type", element)), nazwa + ".", wynik)
        elif _rozpakuj(typy[pole.nazwa])[0] is Okres:
            wynik.add(nazwa)


def _wzorzec(nazwa: str) -> str:
    return ".".join("*" if czesc.isdigit() else czesc for czesc in nazwa.split("."))


def _zloz_miesiace(teksty: Mapping[str, str], sciezki: frozenset[str]) -> dict[str, str]:
    # Miesiąc wchodzi do `z_tekstow` jako jeden napis RRRR-MM, więc para kluczy się składa. Pusty rok albo miesiąc
    # daje pusty napis, czyli brak pola, a zły rok zostaje w napisie, więc odmowa wraca przy polu miesiąca.
    wynik = dict(teksty)
    nazwy = {klucz.removesuffix(_KONCOWKA_MIESIAC) for klucz in teksty if klucz.endswith(_KONCOWKA_MIESIAC)}
    nazwy |= {klucz.removesuffix(_KONCOWKA_ROK) for klucz in teksty if klucz.endswith(_KONCOWKA_ROK)}
    for nazwa in nazwy:
        if _wzorzec(nazwa) not in sciezki:
            continue
        rok = wynik.pop(nazwa + _KONCOWKA_ROK, "").strip()
        miesiac = wynik.pop(nazwa + _KONCOWKA_MIESIAC, "")
        # Wybór całego roku daje sam rok, bez miesiąca, więc brak miesiąca nigdy nie staje się rokiem.
        if miesiac == _CALY_ROK:
            wynik[nazwa] = rok
        else:
            wynik[nazwa] = f"{rok}-{miesiac}" if rok and miesiac else ""
    return wynik


def _numer_strony(tekst: str) -> int:
    if not tekst.isdigit() or int(tekst) < 1:
        raise Odmowa(
            kod="strona.zla_strona",
            komunikat="Numer strony musi być liczbą od 1.",
            co_dalej="Wejdź na listę jeszcze raz.",
        )
    return int(tekst)


def _kolumna(lista: WynikLista[object], nazwa: str) -> KolumnaWyniku[object]:
    for kolumna in lista.kolumny:
        if kolumna.nazwa == nazwa:
            return kolumna
    raise ValueError(f"Lista nie ma kolumny {nazwa}.")


def _dodaj_czynnosc(lista: WynikLista[object], rejestr: Rejestr) -> Czynnosc | None:
    if not lista.dodaj:
        return None
    op = rejestr.operacja(lista.dodaj)
    # Operacja z ekranem dodaje się przez ten ekran, bo tylko jego widok pokazuje pola wybranego rodzaju
    return Czynnosc(etykieta=op.nazwa, adres=op.ekran or adres_operacji(lista.dodaj))


def _adres_wiersza(
    op: OperacjaRejestru,
    lista: WynikLista[object],
    wiersz: object,
    parametry: tuple[tuple[str, str], ...],
    identyfikator: str,
) -> str:
    # Z panelem wiersz wybiera się kliknięciem, bez panelu prowadzi do pierwszej dostępnej czynności
    if lista.panel:
        return _adres_z(op.klucz, parametry + (("wybrany", identyfikator),))
    for czynnosc in lista.czynnosci:
        if czynnosc.blokada(wiersz) == "":
            pary = tuple((pole, tekst_pola(_atrybut(wiersz, pole_wiersza))) for pole, pole_wiersza in czynnosc.z_wiersza)
            return _adres_z(czynnosc.operacja, pary)
    return ""


def _wiersz_tabeli(
    op: OperacjaRejestru,
    lista: WynikLista[object],
    wiersz: object,
    parametry: tuple[tuple[str, str], ...],
    wybrany: str,
) -> Wiersz:
    identyfikator = str(_atrybut(wiersz, "id"))
    komorki = tuple(
        Komorka(
            tekst=_tekst_komorki(kolumna, _atrybut(wiersz, kolumna.nazwa)),
            adres=kolumna.adres(wiersz) if kolumna.adres is not None else "",
            ton=kolumna.ton(wiersz) if kolumna.ton is not None else Ton.ZWYKLY,
        )
        for kolumna in lista.kolumny
    )
    return Wiersz(
        id=identyfikator,
        adres=_adres_wiersza(op, lista, wiersz, parametry, identyfikator),
        komorki=komorki,
        zgoda=Zgoda.BRAK,
        wybrany=identyfikator == wybrany,
    )


def tabela_operacji(
    op: OperacjaRejestru,
    wynik: object,
    parametry: tuple[tuple[str, str], ...],
    rejestr: Rejestr,
) -> Tabela:
    # `rejestr` daje napis przycisku „Dodaj”, bo sama lista nie zna nazwy operacji dodania
    if not isinstance(op.wynik, WynikLista):
        raise ValueError(f"Operacja {op.klucz} nie ma wyniku jako lista.")
    lista = cast("WynikLista[object]", op.wynik)
    klasa_wiersza = _klasa_wiersza(op)
    bez_strony = tuple((a, b) for a, b in parametry if a not in ("filtr", "strona", "szukaj"))
    dane_adresu = dict(parametry)
    wszystkie: tuple[object, ...] = cast("tuple[object, ...]", _atrybut(wynik, "wiersze"))
    # Liczby przy każdym filtrze liczą się z całej listy, a aktywny filtr zawęża ją dopiero po pętli
    aktywny_klucz = dane_adresu.get("filtr", "")
    filtry: list[Filtr] = []
    for filtr in lista.filtry:
        aktywny = aktywny_klucz == filtr.klucz
        liczba = sum(1 for wiersz in wszystkie if filtr.warunek(wiersz))
        pary = bez_strony + (() if aktywny else (("filtr", filtr.klucz),))
        filtry.append(Filtr(etykieta=filtr.etykieta, liczba=liczba, adres=_adres_z(op.klucz, pary), aktywny=aktywny))
    wiersze = wszystkie
    for filtr in lista.filtry:
        if filtr.klucz == aktywny_klucz:
            wiersze = tuple(wiersz for wiersz in wszystkie if filtr.warunek(wiersz))
    szukany = dane_adresu.get("szukaj", "")
    if szukany and lista.szukaj:
        wzorzec = szukany.lower()
        wiersze = tuple(
            wiersz
            for wiersz in wiersze
            if any(
                wzorzec in _tekst_komorki(_kolumna(lista, nazwa), _atrybut(wiersz, nazwa)).lower() for nazwa in lista.szukaj
            )
        )
    strona = _numer_strony(dane_adresu.get("strona", "1"))
    koniec = strona * _ROZMIAR_STRONY
    nastepne = _adres_z(op.klucz, bez_strony + (("strona", str(strona + 1)),)) if len(wiersze) > koniec else ""
    wybrany = dane_adresu.get("wybrany", "")
    suma = {kolumna: str(_atrybut(wynik, pole)) for kolumna, pole in lista.suma}
    return Tabela(
        id="tabela-" + op.klucz.replace(".", "-"),
        podpis=op.nazwa,
        kolumny=tuple(
            Kolumna(
                klucz=kolumna.nazwa,
                naglowek=kolumna.naglowek,
                rodzaj=_rodzaj_kolumny(kolumna, klasa_wiersza),
                drugorzedna=kolumna.drugorzedna,
            )
            for kolumna in lista.kolumny
        ),
        wiersze=tuple(
            _wiersz_tabeli(op, lista, wiersz, bez_strony, wybrany) for wiersz in wiersze[koniec - _ROZMIAR_STRONY : koniec]
        ),
        pusto=Pusto(zdanie=lista.pusto, czynnosc=_dodaj_czynnosc(lista, rejestr)),
        filtry=tuple(filtry),
        szukanie=(
            Szukanie(
                adres=adres_operacji(op.klucz),
                etykieta="Szukaj",
                wartosc=szukany,
                pola=tuple((a, b) for a, b in bez_strony if a != "szukaj"),
            )
            if lista.szukaj
            else None
        ),
        nastepne=nastepne,
        suma=tuple(Komorka(tekst=suma.get(kolumna.nazwa, "")) for kolumna in lista.kolumny) if lista.suma else (),
        panel=bool(lista.panel),
    )


def _czynnosc_cofnij(cofa: CofaOperacja, wynik: object) -> Czynnosc:
    pary = ((cofa.pole_polecenia, tekst_pola(_atrybut(wynik, cofa.pole_wyniku))),) + tuple(
        (pole_polecenia, tekst_pola(_atrybut(wynik, pole_wyniku))) for pole_polecenia, pole_wyniku in cofa.dodatkowe
    )
    return Czynnosc(etykieta="Cofnij", adres=_adres_z(cofa.operacja, pary), rodzaj=RodzajCzynnosci.ODSYLACZ)


def _komunikat_z_wykonania(op: OperacjaRejestru, wykonanie: Wykonanie[object]) -> Komunikat:
    match wykonanie.stan:
        case StanWykonania.WYKONANE:
            zdanie = "Zapisano."
            if isinstance(op.wynik, WynikKarta) and wykonanie.wynik is not None:
                zdanie = cast("Callable[[object], str]", op.wynik.zdanie)(wykonanie.wynik)
            czynnosc = None
            if op.cofa_operacja is not None and wykonanie.wynik is not None:
                czynnosc = _czynnosc_cofnij(op.cofa_operacja, wykonanie.wynik)
            return Komunikat(
                ton=Ton.ZWYKLY,
                co_sie_stalo=" ".join((zdanie, *wykonanie.uwagi)),
                co_dalej="" if czynnosc is not None else op.cofniecie,
                czynnosc=czynnosc,
            )
        case StanWykonania.ODMOWA if wykonanie.odmowa is not None:
            return komunikat_z_odmowy(wykonanie.odmowa)
        case StanWykonania.BLAD:
            return Komunikat(
                ton=Ton.BLAD,
                co_sie_stalo="Zapis nie powiódł się z powodu błędu programu.",
                co_dalej="Zgłoś kod operacje.blad_programu.",
                kod="operacje.blad_programu",
            )
        case StanWykonania.ODMOWA:
            return Komunikat(ton=Ton.BLAD, co_sie_stalo="Zapis nie powiódł się.", co_dalej="Sprawdź dane i spróbuj ponownie.")
        case _:
            return Komunikat(
                ton=Ton.UWAGA,
                co_sie_stalo="Wynik zapisu nie jest jeszcze znany.",
                co_dalej="Nie wysyłaj ponownie. Wynik sprawdzi się w rejestrze wykonań.",
            )


def komunikat_wykonania(k: Kontekst, rejestr: Rejestr, id_polecenia: str) -> Komunikat:
    for op in rejestr.wszystkie():
        wykonanie = stan(k, op, id_polecenia)
        if wykonanie is not None:
            return _komunikat_z_wykonania(op, cast("Wykonanie[object]", wykonanie))
    raise KeyError(id_polecenia)


# Operacje zakresu PROGRAM, które strona prowadzi: założenie firmy, skróty i motyw mają miejsce na stronie, a aktualizacja
# bazy działa na otwartej firmie, bo jej config jest tym samym, którego używa wiersz poleceń z `--config`.
_PROGRAM_NA_STRONIE = frozenset({"rdzen.baza_aktualizuj", "rdzen.firma_zaloz", "rdzen.skroty_ustaw", "rdzen.motyw_ustaw"})


def _sprawdz_trybu(tryb: Tryb, op: OperacjaRejestru) -> None:
    if tryb is Tryb.SERWER and op.klucz in PROGRAM_TYLKO_LOKALNIE:
        raise Odmowa(
            kod="strona.operacja_programu",
            komunikat="Na serwerze nie zakłada się firmy, nie ustawia skrótów ani motywu.",
            co_dalej="Wykonaj tę operację w programie na komputerze, na którym pracujesz.",
        )


def _sprawdz_obslugi(op: OperacjaRejestru) -> None:
    # Te rodzaje operacji strona jeszcze nie prowadzi, więc odsyła do wiersza poleceń, który je ma
    if op.zakres is Zakres.PROGRAM and op.klucz not in _PROGRAM_NA_STRONIE:
        raise Odmowa(
            kod="strona.operacja_programu",
            komunikat="Ta operacja działa bez otwartej firmy, więc nie wykonuje się na stronie.",
            co_dalej="Uruchom ją w wierszu poleceń.",
        )
    typy = typy_pol(op.polecenie)
    # Plik wgrywa się na stronie bez potwierdzenia. Z potwierdzeniem bajty nie mają jeszcze drogi przez formularz
    plik = any(_rozpakuj(typy[pole.nazwa])[0] is Plik for pole in op.pola if not pole.pozycje)
    if plik and op.skutek is not Skutek.ODCZYT and op.potwierdzenie is not None:
        raise Odmowa(
            kod="strona.plik_w_konsoli",
            komunikat="Ta operacja pracuje z plikiem, a strona go jeszcze nie przyjmuje.",
            co_dalej="Uruchom ją w wierszu poleceń z opcją --zapisz-do albo --plik.",
        )


def _parametry(s: _Strona, request: Request) -> tuple[tuple[str, str], ...]:
    parametry = tuple((klucz, wartosc) for klucz, wartosc in request.query_params.multi_items())
    dane = dict(parametry)
    # Odsyłacz wraca tylko do miejsca w programie, nigdy na adres zewnętrzny
    if dane.get("powrot", "") and not dozwolony_powrot(dane["powrot"], s.sr.rejestr, s.ekrany):
        raise Odmowa(
            kod="strona.zly_powrot",
            komunikat="Adres powrotu musi wskazywać stronę tego programu.",
            co_dalej="Wejdź na ekran jeszcze raz.",
        )
    if dane.get("miesiac", ""):
        miesiac_z_adresu(dane["miesiac"], s.sr.zegar.dzis())
    return parametry


def _id_z_formularza(form: FormData) -> str:
    identyfikator = form.get("id_polecenia", "")
    if not isinstance(identyfikator, str) or _ID_POLECENIA.fullmatch(identyfikator) is None:
        raise Odmowa(
            kod="strona.zly_id_polecenia",
            komunikat="Formularz nie ma poprawnego identyfikatora zapisu.",
            co_dalej="Odśwież stronę i wyślij formularz jeszcze raz.",
        )
    return identyfikator


def _sprawdz_zapisu(op: OperacjaRejestru, tylko_odczyt: bool) -> None:
    if tylko_odczyt and op.skutek is not Skutek.ODCZYT:
        raise Odmowa(
            kod="strona.tylko_odczyt",
            komunikat="Ta firma jest tylko do odczytu. Nic nie zapisano.",
            co_dalej="Otwórz firmę do zapisu.",
        )


def _odpowiedz(s: _Strona, request: Request, widok: WidokEkranu, k: Kontekst, status: int = 200) -> Response:
    odpowiedz = renderuj(widok.szablon, status, zbuduj_rame(request, s.ust, k), tozsamosc(request).csrf, widok.dane)
    odpowiedz.headers["HX-Push-Url"] = "false"
    return odpowiedz


def _stan(
    s: _Strona,
    k: Kontekst,
    parametry: tuple[tuple[str, str], ...],
    wartosci: Mapping[str, str],
    *,
    id_polecenia: str,
    odmowy: tuple[OpisOdmowy, ...] = (),
    komunikat: Komunikat | None = None,
) -> StanEkranu:
    return StanEkranu(
        parametry=parametry,
        miesiac=miesiac_strony(k, parametry),
        wartosci=tuple(wartosci.items()),
        odmowy=odmowy,
        id_polecenia=id_polecenia,
        komunikat=komunikat,
        firmy=firmy(s.ust),
        rejestr=s.sr.rejestr,
        ekrany=s.ekrany,
    )


def _wejscie(op: OperacjaRejestru, teksty: Mapping[str, str]) -> dict[str, str]:
    # Pusty tekst z formularza to brak pola, a nie zła wartość. Para miesiąca składa się tutaj,
    # a nie przy wczytaniu, bo formularz po odmowie ma pokazać to, co wpisał użytkownik
    zlozone = _zloz_miesiace(teksty, _sciezki_miesiecy(op))
    return {klucz: wartosc for klucz, wartosc in zlozone.items() if wartosc != "" and klucz not in _RESERWACJA}


def _uzupelnij_miesiac(
    op: OperacjaRejestru, teksty: Mapping[str, str], miesiac: Okres, *, puste_tez: bool
) -> dict[str, str]:
    # Brak pola miesiąca przejmuje miesiąc z adresu albo z ramy. Pusta para przejmuje go tylko przy odczycie,
    # bo formularz po odmowie ma pokazywać to, co użytkownik wpisał
    typy = typy_pol(op.polecenie)
    wynik = dict(teksty)
    for pole in op.pola:
        nazwa = pole.nazwa
        # Rok odczytu bierze rok obrotowy z `_uzupelnij_okres`, a nie miesiąc z ramy
        if _rozpakuj(typy[nazwa])[0] is not Okres or (op.skutek is Skutek.ODCZYT and nazwa == _POLE_ROKU):
            continue
        czesci = (nazwa + _KONCOWKA_ROK, nazwa + _KONCOWKA_MIESIAC)
        ma_wpis = any(klucz in wynik for klucz in (nazwa, *czesci))
        pusty = not any(wynik.get(klucz, "") for klucz in (nazwa, *czesci))
        if not ma_wpis or (puste_tez and pusty):
            for klucz in czesci:
                wynik.pop(klucz, None)
            wynik[nazwa] = tekst_pola(miesiac)
    return wynik


def _uzupelnij_okres(
    op: OperacjaRejestru, teksty: Mapping[str, str], k: Kontekst, miesiac: Okres, *, puste_tez: bool
) -> tuple[dict[str, str], tuple[OpisOdmowy, ...]]:
    # Odczyt z pustym polem roku dostaje rok obrotowy z ramy; odmowa zostawia pole puste i wraca jako komunikat
    wynik = _uzupelnij_miesiac(op, teksty, miesiac, puste_tez=puste_tez)
    pole = next((p for p in op.pola if p.nazwa == _POLE_ROKU), None)
    if op.skutek is not Skutek.ODCZYT or pole is None:
        return wynik, ()
    czesci = (_POLE_ROKU, _POLE_ROKU + _KONCOWKA_ROK, _POLE_ROKU + _KONCOWKA_MIESIAC)
    ma_wpis = any(klucz in wynik for klucz in czesci)
    pusty = not any(wynik.get(klucz, "") for klucz in czesci)
    if ma_wpis and not (puste_tez and pusty):
        return wynik, ()
    try:
        okres = rok_rozliczany(k, miesiac)
    except Odmowa as odmowa:
        for klucz in czesci:
            wynik.pop(klucz, None)
        return wynik, (odmowa.opis(),)
    for klucz in czesci:
        wynik.pop(klucz, None)
    typy = typy_pol(op.polecenie)
    wynik[_POLE_ROKU] = tekst_pola(okres) if _rozpakuj(typy[_POLE_ROKU])[0] is Okres else str(okres.do.year)
    return wynik, ()


def _formularz(
    s: _Strona,
    parametry: tuple[tuple[str, str], ...],
    op: OperacjaRejestru,
    k: Kontekst,
    teksty: Mapping[str, str],
    *,
    id_polecenia: str,
) -> Formularz:
    wartosci, _ = _uzupelnij_okres(op, teksty, k, miesiac_strony(k, parametry), puste_tez=False)
    return formularz_operacji(k, op, _stan(s, k, parametry, wartosci, id_polecenia=id_polecenia))


def _widok_formularza(op: OperacjaRejestru, formularz: Formularz, komunikat: Komunikat | None = None) -> WidokEkranu:
    return WidokEkranu(
        szablon="operacja.html",
        dane=EkranOperacji(tytul=op.nazwa, zdanie=op.opis, formularz=formularz, komunikat=komunikat),
    )


def _pary_karty(pola: tuple[KolumnaWyniku[object], ...], wynik: object) -> tuple[Para, ...]:
    return tuple(
        Para(etykieta=kolumna.naglowek, wartosc=_tekst_komorki(kolumna, _atrybut(wynik, kolumna.nazwa)))
        for kolumna in pola
    )


def _widok_wyniku(
    s: _Strona, op: OperacjaRejestru, k: Kontekst, wynik: object, parametry: tuple[tuple[str, str], ...]
) -> WidokEkranu:
    dane: EkranOperacji
    match op.wynik:
        case WynikLista():
            lista = cast("WynikLista[object]", op.wynik)
            wybrany = dict(parametry).get("wybrany", "")
            panel: tuple[Para, ...] = ()
            if lista.panel and wybrany:
                panel = _pary_wybranego(lista, wynik, wybrany)
            dane = EkranOperacji(
                tytul=op.nazwa,
                zdanie=op.opis,
                czynnosc=_pobierz_z_wyniku(s.ust, op, wynik) or _dodaj_czynnosc(lista, s.sr.rejestr),
                tabela=tabela_operacji(op, wynik, parametry, s.sr.rejestr),
                panel_tytul="Szczegóły",
                panel_pary=panel,
                zamknij=_adres_z(op.klucz, tuple((a, b) for a, b in parametry if a != "wybrany")),
                komunikat=_uwagi_listy(wynik),
            )
        case WynikKarta():
            karta = cast("WynikKarta[object]", op.wynik)
            dane = EkranOperacji(
                tytul=op.nazwa,
                zdanie=karta.zdanie(wynik),
                czynnosc=_pobierz_z_wyniku(s.ust, op, wynik),
                karta=_pary_karty(karta.pola, wynik),
            )
        case _:
            raise ValueError(f"Operacja {op.klucz} ma wynik, którego strona nie pokazuje.")
    return WidokEkranu(szablon="operacja.html", dane=dane)


def _pary_wybranego(lista: WynikLista[object], wynik: object, wybrany: str) -> tuple[Para, ...]:
    for wiersz in cast("tuple[object, ...]", _atrybut(wynik, "wiersze")):
        if str(_atrybut(wiersz, "id")) == wybrany:
            return _pary_karty(lista.panel, wiersz)
    return ()


def _uwagi_listy(wynik: object) -> Komunikat | None:
    uwagi = cast("tuple[str, ...]", _atrybut(wynik, "uwagi"))
    if not uwagi:
        return None
    return Komunikat(ton=Ton.UWAGA, co_sie_stalo=" ".join(uwagi))


_NAGLOWEK_PLIKU = "Pobierz wszystkie"


def _pobierz_wszystkie(ust: UstawieniaStrony, adresy: tuple[str, ...]) -> Czynnosc | None:
    # Klucze plików bez powtórzeń, a czynność ma sens dopiero przy co najmniej dwóch plikach
    klucze: list[str] = []
    for adres in adresy:
        dopasowanie = _ADRES_PLIKU.fullmatch(adres)
        if dopasowanie is not None and dopasowanie.group(1) not in klucze:
            klucze.append(dopasowanie.group(1))
    if len(klucze) < 2:
        return None
    if ust.tryb is Tryb.SERWER:
        return Czynnosc(
            etykieta=_NAGLOWEK_PLIKU,
            adres="/pliki/wszystkie?" + urlencode([("klucz", klucz) for klucz in klucze]),
            rodzaj=RodzajCzynnosci.POBRANIE,
            nazwa_pobrania=nazwa_archiwum(ust.zegar.teraz()),
        )
    # Lokalnie plik leży na dysku tego komputera, więc program otwiera katalog zamiast oddawać archiwum
    return Czynnosc(
        etykieta=_NAGLOWEK_PLIKU, adres=f"/pliki/{klucze[0]}/pokaz", rodzaj=RodzajCzynnosci.POBRANIE
    )


def _pobierz_z_wyniku(ust: UstawieniaStrony, op: OperacjaRejestru, wynik: object) -> Czynnosc | None:
    # Lista z odczytu nie pokazuje pobrania, bo jej pliki zależą od wiersza; karta i wynik zapisu pokazują
    match op.wynik:
        case WynikLista() if op.skutek is not Skutek.ODCZYT:
            lista = cast("WynikLista[object]", op.wynik)
            wiersze = cast("tuple[object, ...]", _atrybut(wynik, "wiersze"))
            adresy = tuple(
                kolumna.adres(wiersz)
                for wiersz in wiersze
                for kolumna in lista.kolumny
                if kolumna.adres is not None
            )
            return _pobierz_wszystkie(ust, adresy)
        case WynikKarta():
            karta = cast("WynikKarta[object]", op.wynik)
            adresy = tuple(kolumna.adres(wynik) for kolumna in karta.pola if kolumna.adres is not None)
            return _pobierz_wszystkie(ust, adresy)
        case _:
            return None


def _adres_po_zapisie(
    s: _Strona, op: OperacjaRejestru, wejscie: object, id_polecenia: str, parametry: tuple[tuple[str, str], ...]
) -> str:
    # Po zapisie z dniem wróć do miesiąca, w którym zapis trafił, a nie do ramy, która może być inna
    dzien = cast("Callable[[object], date]", op.dzien)(wejscie)
    cel = dict(parametry).get("powrot", "")
    # Adres powrotu był sprawdzony przy wejściu; gdy już nie prowadzi do programu, wraca się na stronę wykonania
    if not cel or not dozwolony_powrot(cel, s.sr.rejestr, s.ekrany):
        cel = f"/wykonania/{id_polecenia}"
    return z_miesiacem(cel, Okres.miesiac(dzien.year, dzien.month))


async def _pliki_formularza(op: OperacjaRejestru, form: FormData) -> dict[str, Plik]:
    # Pusty wybór pliku przeglądarka wysyła bez nazwy, więc taki wpis to brak pliku
    typy = typy_pol(op.polecenie)
    pliki: dict[str, Plik] = {}
    for pole in op.pola:
        if _rozpakuj(typy[pole.nazwa])[0] is not Plik:
            continue
        wartosc = form.get(pole.nazwa)
        # `request.form()` oddaje klasę starlette; `fastapi.UploadFile` jest jej podklasą, więc tu nie pasuje
        if isinstance(wartosc, UploadFile) and wartosc.filename:
            if pole.limit_bajtow is None:
                raise ValueError(f"Operacja {op.klucz}: pole pliku {pole.nazwa} nie ma limit_bajtow.")
            pliki[pole.nazwa] = await wczytaj_plik(wartosc, pole.limit_bajtow)
    return pliki


async def _odczyt_formularza(
    s: _Strona,
    op: OperacjaRejestru,
    request: Request,
    config: Path,
    tylko_odczyt: bool,
    wykonawca: Wykonawca,
) -> Response:
    # Formularz odczytu idzie POST-em, a plik z niego tylko się czyta.
    # Nic nie trafia do tabel ani do katalogu plików, więc nie ma wiersza wykonania.
    form = await request.form()
    pliki = await _pliki_formularza(op, form)
    if pliki and tylko_odczyt:
        raise Odmowa(
            kod="strona.tylko_odczyt",
            komunikat="Ta firma jest tylko do odczytu. Plik nie został przyjęty.",
            co_dalej="Otwórz firmę do zapisu.",
        )
    parametry = _parametry(s, request)
    teksty = _dane_formularza(form)
    with sesja(s.sr, config, wykonawca, tylko_odczyt=True) as k:
        return await _odczyt(s, op, request, k, config, wykonawca, teksty, parametry, pliki)


async def _obsluz_get(s: _Strona, op: OperacjaRejestru, request: Request) -> Response:
    _sprawdz_obslugi(op)
    ta = tozsamosc(request)
    d = dostep(request)
    wykonawca = Wykonawca(osoba=ta.osoba, wejscie=Wejscie.STRONA)
    parametry = _parametry(s, request)
    teksty = {klucz: wartosc for klucz, wartosc in parametry if klucz not in _RESERWACJA}
    with sesja(s.sr, d.config, wykonawca, tylko_odczyt=True) as k:
        if op.skutek is Skutek.ODCZYT:
            # Wynik plikowy wychodzi dopiero z POST-u z tokenem CSRF, więc GET tylko rysuje formularz
            if isinstance(op.wynik, WynikPlik):
                formularz = _formularz(s, parametry, op, k, teksty, id_polecenia="")
                return _odpowiedz(s, request, _widok_formularza(op, formularz), k)
            return await _odczyt(s, op, request, k, d.config, wykonawca, teksty, parametry, {})
        widok = _widok_zapisu(s, op, k, parametry, teksty, id_polecenia=s.sr.nowe_id(), odmowy=_odmowy_dnia(k, op, teksty))
        return _odpowiedz(s, request, widok, k)


async def _odczyt(
    s: _Strona,
    op: OperacjaRejestru,
    request: Request,
    k: Kontekst,
    config: Path,
    wykonawca: Wykonawca,
    teksty: dict[str, str],
    parametry: tuple[tuple[str, str], ...],
    pliki: Mapping[str, Plik],
) -> Response:
    # Brak wymaganego pola daje formularz bez błędów, zła wartość formularz z błędem
    teksty, odmowy_okresu = _uzupelnij_okres(op, teksty, k, miesiac_strony(k, parametry), puste_tez=True)
    if odmowy_okresu:
        # Brak roku obrotowego to komunikat na formularzu, bo bez roku odczyt nie ma czego policzyć
        formularz, komunikat = formularz_z_odmowa(_formularz(s, parametry, op, k, teksty, id_polecenia=""), odmowy_okresu)
        return _odpowiedz(s, request, _widok_formularza(op, formularz, komunikat), k, status_formularza(odmowy_okresu))
    wejscie = z_tekstow(op, _wejscie(op, teksty), pliki, FormyDaty.KALENDARZ)
    if isinstance(wejscie, tuple):
        zle = tuple(opis for opis in wejscie if opis.kod != _KOD_BRAK_POLA)
        formularz = _formularz(s, parametry, op, k, teksty, id_polecenia="")
        if not zle:
            return _odpowiedz(s, request, _widok_formularza(op, formularz), k)
        formularz, komunikat = formularz_z_odmowa(formularz, zle)
        return _odpowiedz(s, request, _widok_formularza(op, formularz, komunikat), k, status_formularza(tuple(zle)))
    try:
        wynik = odczytaj(s.sr, config, wykonawca, op, wejscie)
    except Odmowa as odmowa:
        formularz, komunikat = formularz_z_odmowa(_formularz(s, parametry, op, k, teksty, id_polecenia=""), (odmowa.opis(),))
        return _odpowiedz(s, request, _widok_formularza(op, formularz, komunikat), k, status_formularza((odmowa.opis(),)))
    if isinstance(op.wynik, WynikPlik):
        return odpowiedz_wyniku(cast("Plik", wynik), op.wynik.limit_bajtow, k.zegar.teraz())
    return _odpowiedz(s, request, _widok_wyniku(s, op, k, wynik, parametry), k)


async def _zapis(s: _Strona, op: OperacjaRejestru, request: Request) -> Response:
    ta = tozsamosc(request)
    d = dostep(request)
    wykonawca = Wykonawca(osoba=ta.osoba, wejscie=Wejscie.STRONA)
    _sprawdz_obslugi(op)
    if op.skutek is Skutek.ODCZYT:
        return await _odczyt_formularza(s, op, request, d.config, d.tylko_odczyt, wykonawca)
    _sprawdz_zapisu(op, d.tylko_odczyt)
    form = await request.form()
    identyfikator = _id_z_formularza(form)
    parametry = _parametry(s, request)
    teksty = _dane_formularza(form)
    if op.potwierdzenie is not None:
        return await _podglad_zapisu(s, op, request, parametry, teksty, identyfikator, d.config, wykonawca)
    # Bez potwierdzenia plik z formularza wchodzi do zapisu tak jak w wierszu poleceń; bez niego brakuje pola
    pliki = await _pliki_formularza(op, form)
    wejscie = z_tekstow(op, _wejscie(op, teksty), pliki, FormyDaty.KALENDARZ)
    if isinstance(wejscie, tuple):
        return await _formularz_z_bledami(s, request, op, parametry, teksty, wejscie, d.config, wykonawca)
    wyk = wykonaj(s.sr, Zlecenie(config=d.config, wykonawca=wykonawca, op=op, dane=wejscie, id_polecenia=identyfikator))
    if wyk.stan is StanWykonania.ODMOWA and wyk.odmowa is not None:
        return await _formularz_z_bledami(s, request, op, parametry, teksty, (wyk.odmowa,), d.config, wykonawca)
    if wyk.stan is StanWykonania.BLAD or wyk.stan is StanWykonania.ODMOWA:
        raise Odmowa(
            kod="operacje.blad_programu",
            komunikat="Zapis nie powiódł się z powodu błędu programu.",
            co_dalej="Zgłoś kod operacje.blad_programu.",
        )
    if op.skutek is Skutek.ZAPIS and op.dzien is not None:
        return RedirectResponse(_adres_po_zapisie(s, op, wejscie, identyfikator, parametry), status_code=303)
    with sesja(s.sr, d.config, wykonawca, tylko_odczyt=True) as k:
        # Operacja programu nie trzyma wiersza w kolejce firmy, więc komunikat bierze się z wyniku zlecenia, a nie z odczytu wiersza
        komunikat = (
            _komunikat_z_wykonania(op, cast("Wykonanie[object]", wyk))
            if op.zakres is Zakres.PROGRAM
            else komunikat_wykonania(k, s.sr.rejestr, identyfikator)
        )
        widok = _widok_zapisu(s, op, k, parametry, {}, id_polecenia=s.sr.nowe_id(), komunikat=komunikat)
        return _odpowiedz(s, request, widok, k)


async def _formularz_z_bledami(
    s: _Strona,
    request: Request,
    op: OperacjaRejestru,
    parametry: tuple[tuple[str, str], ...],
    teksty: dict[str, str],
    odmowy: tuple[OpisOdmowy, ...],
    config: Path,
    wykonawca: Wykonawca,
) -> Response:
    with sesja(s.sr, config, wykonawca, tylko_odczyt=True) as k:
        widok = _widok_zapisu(s, op, k, parametry, teksty, id_polecenia=s.sr.nowe_id(), odmowy=odmowy)
        return _odpowiedz(s, request, widok, k, status_formularza(odmowy))


def _ekran_operacji(s: _Strona, op: OperacjaRejestru) -> Ekran | None:
    # Ekran prowadzi główna operacja, więc to jego widok pokazuje formularz tej operacji
    return next((ekran for ekran in s.ekrany if ekran.operacje[:1] == (op.klucz,)), None)


def _widok_zapisu(
    s: _Strona,
    op: OperacjaRejestru,
    k: Kontekst,
    parametry: tuple[tuple[str, str], ...],
    teksty: Mapping[str, str],
    *,
    id_polecenia: str,
    odmowy: tuple[OpisOdmowy, ...] = (),
    komunikat: Komunikat | None = None,
) -> WidokEkranu:
    # Po przeliczeniu i odmowie formularz układa widok ekranu, jeśli operacja go ma, bo tylko on zna jej zestaw pól
    ekran = _ekran_operacji(s, op)
    if ekran is not None:
        stan = _stan(s, k, parametry, teksty, id_polecenia=id_polecenia, odmowy=odmowy, komunikat=komunikat)
        return ekran.widok(k, stan)
    formularz = _formularz(s, parametry, op, k, teksty, id_polecenia=id_polecenia)
    if odmowy:
        formularz, komunikat = formularz_z_odmowa(formularz, odmowy)
    return _widok_formularza(op, formularz, komunikat)


async def _przelicz(s: _Strona, op: OperacjaRejestru, request: Request) -> Response:
    # Dodanie albo usunięcie wiersza tylko układa formularz od nowa, nic nie zapisuje; w KOPIA zapis dostaje 409 jak każdy POST
    _sprawdz_obslugi(op)
    ta = tozsamosc(request)
    d = dostep(request)
    _sprawdz_zapisu(op, d.tylko_odczyt)
    wykonawca = Wykonawca(osoba=ta.osoba, wejscie=Wejscie.STRONA)
    form = await request.form()
    czynnosc = form.get("czynnosc", "")
    # Zmień i Wróć z potwierdzenia wysyłają wszystkie teksty w `dane`, zwykły formularz wysyła pola
    surowe = _dane_z_potwierdzenia(_tekst_formularza(form, "dane")) if "dane" in form else _dane_formularza(form)
    teksty = _zastosuj_czynnosc(surowe, czynnosc if isinstance(czynnosc, str) else "", op)
    identyfikator = form.get("id_polecenia", "")
    if not isinstance(identyfikator, str) or _ID_POLECENIA.fullmatch(identyfikator) is None:
        identyfikator = s.sr.nowe_id()
    parametry = _parametry(s, request)
    with sesja(s.sr, d.config, wykonawca, tylko_odczyt=True) as k:
        odmowy = _odmowy_dnia(k, op, teksty)
        widok = _widok_zapisu(s, op, k, parametry, teksty, id_polecenia=identyfikator, odmowy=odmowy)
        return _odpowiedz(s, request, widok, k, status_formularza(odmowy) if odmowy else 200)


async def _ekran(s: _Strona, ekran: Ekran, request: Request) -> Response:
    ta = tozsamosc(request)
    d = dostep(request)
    wykonawca = Wykonawca(osoba=ta.osoba, wejscie=Wejscie.STRONA)
    parametry = _parametry(s, request)
    # Parametry adresu wypełniają pola tak samo jak na trasie operacji, np. `/pcc/czynnosc?rodzaj=…`
    teksty = {klucz: wartosc for klucz, wartosc in parametry if klucz not in _RESERWACJA}
    with sesja(s.sr, d.config, wykonawca, tylko_odczyt=True) as k:
        odmowy = _odmowy_dnia(k, s.sr.rejestr.operacja(ekran.operacje[0]), teksty) if ekran.operacje else ()
        widok = ekran.widok(k, _stan(s, k, parametry, teksty, id_polecenia=s.sr.nowe_id(), odmowy=odmowy))
        return _odpowiedz(s, request, widok, k)


@dataclass(frozen=True, slots=True)
class EkranPotwierdzenia:
    # Dane szablonu `potwierdzenie.html`; `baza.html` czyta `komunikat`
    tytul: str
    potwierdzenie: Potwierdzenie
    komunikat: Komunikat | None = None


@dataclass(frozen=True, slots=True)
class EkranWysylki:
    # Dane szablonu `wynik_wysylki.html`
    tytul: str
    wynik: WynikWysylki
    komunikat: Komunikat | None = None


@dataclass(frozen=True, slots=True)
class PrzekladWysylki:
    # Odpowiedź usługi nie niesie odbiorcy ani rzeczy wysłanej, więc daje je przekład operacji wysyłki
    odbiorca: Odbiorca
    co: str


# Klucz operacji wysyłki z potwierdzeniem -> przekład. Pusty, dopóki żadna wysyłka w rejestrze go nie ma.
PRZEKLADY_WYSYLEK: dict[str, PrzekladWysylki] = {}


def _wysylka_z_potwierdzeniem(op: OperacjaRejestru) -> bool:
    return op.skutek is Skutek.SIEC and op.potwierdzenie is not None


def _tekst_formularza(form: FormData, nazwa: str) -> str:
    wartosc = form.get(nazwa, "")
    return wartosc if isinstance(wartosc, str) else ""


def _zle_dane() -> Odmowa:
    return Odmowa(
        kod="strona.zle_dane",
        komunikat="Dane potwierdzenia nie dotarły w całości.",
        co_dalej="Wpisz dane jeszcze raz.",
    )


def _dane_z_potwierdzenia(tekst: str) -> dict[str, str]:
    # Teksty pól wracają w ukrytym polu jako JSON; inny kształt to zły formularz, a nie błąd programu
    try:
        dane: object = json.loads(tekst)
    except json.JSONDecodeError as blad:
        raise _zle_dane() from blad
    if not isinstance(dane, dict):
        raise _zle_dane()
    teksty: dict[str, str] = {}
    for klucz, wartosc in cast("dict[object, object]", dane).items():
        if not isinstance(klucz, str) or not isinstance(wartosc, str):
            raise _zle_dane()
        teksty[klucz] = wartosc
    return teksty


def _nieaktualne() -> Odmowa:
    return Odmowa(
        kod="potwierdzenie.nieaktualne",
        komunikat="Dane zmieniły się po podglądzie.",
        co_dalej="Pokaż nowy podgląd i potwierdź go ponownie.",
    )


def _blad_programu() -> Odmowa:
    return Odmowa(
        kod="operacje.blad_programu",
        komunikat="Operacja nie powiodła się z powodu błędu programu.",
        co_dalej="Zgłoś kod operacje.blad_programu.",
    )


def _bez_pola(opis: OpisOdmowy) -> Odmowa:
    # Odmowa wykonania wraca jako 409, bo wpisane pola już się nie wiążą z tym zapisem
    return Odmowa(kod=opis.kod, komunikat=opis.komunikat, co_dalej=opis.co_dalej, przepisy=opis.przepisy)


def _odmowa_wykonania(wyk: Wykonanie[object]) -> Odmowa | None:
    if wyk.stan is StanWykonania.ODMOWA:
        return _bez_pola(wyk.odmowa) if wyk.odmowa is not None else _blad_programu()
    if wyk.stan is StanWykonania.W_TOKU:
        if wyk.uwagi:
            # Uwaga wykonania mówi, że skutek może już dojść, więc „już trwa” byłoby nieprawdą
            return Odmowa(kod="operacje.w_toku", komunikat=" ".join(wyk.uwagi), co_dalej="Sprawdź wynik w rejestrze wykonań.")
        return Odmowa(
            kod="operacje.w_toku",
            komunikat="Ta wysyłka już trwa.",
            co_dalej="Poczekaj na wynik i sprawdź go w rejestrze wykonań.",
        )
    if wyk.stan is StanWykonania.BLAD:
        return _blad_programu()
    return None


def _numery_wybrane(form: FormData) -> tuple[int, ...]:
    numery: list[int] = []
    for tekst in form.getlist("wybrane"):
        if not isinstance(tekst, str) or not tekst.isdigit():
            raise Odmowa(
                kod="strona.zly_wybor",
                komunikat="Jeden z wybranych dokumentów nie ma numeru.",
                co_dalej="Zaznacz dokumenty jeszcze raz.",
            )
        numery.append(int(tekst))
    if not numery:
        raise Odmowa(
            kod="strona.brak_dokumentow",
            komunikat="Nie wybrano żadnego dokumentu.",
            co_dalej="Zaznacz dokumenty, które mają wejść do wysyłki.",
        )
    return tuple(numery)


def _dokumenty(op: OperacjaRejestru, numery: tuple[int, ...]) -> tuple[DataclassInstance, ...]:
    # Wiele dokumentów ma jedno pole liczbowe, które identyfikuje dokument
    nazwa = op.pola[0].nazwa
    return tuple(op.polecenie(**{nazwa: numer}) for numer in numery)


def _adres_wykonania(identyfikator: str) -> str:
    return f"/wykonania/{identyfikator}"


def _skutki(podglady: tuple[object, ...], zdania: tuple[str, ...]) -> tuple[str, ...]:
    # Skutki podglądów i dodatków bez powtórzeń, w kolejności pierwszego wystąpienia
    wszystkie = tuple(skutek for podglad in podglady for skutek in cast("tuple[str, ...]", _atrybut(podglad, "skutki")))
    return tuple(dict.fromkeys(wszystkie + zdania))


def _widok_potwierdzenia(
    op: OperacjaRejestru,
    k: Kontekst,
    polecenie: object,
    przyg: Przygotowane[object],
    teksty: Mapping[str, str],
    identyfikator: str,
) -> WidokEkranu:
    pot = op.potwierdzenie
    if pot is None:
        raise ValueError(f"Operacja {op.klucz} nie ma potwierdzenia.")
    dodatek = dodatki_potwierdzenia.dodatek_dla(op.klucz, k, polecenie)
    adres = adres_operacji(op.klucz)
    # Teksty wracają w polu `dane`, więc „Zmień” i „Wróć” przywracają wszystkie wartości
    dane = json.dumps(dict(sorted(teksty.items())), ensure_ascii=False)
    zmien = Czynnosc(etykieta="Zmień", adres=adres + "/formularz", rodzaj=RodzajCzynnosci.ODCZYT, pola=(("dane", dane),))
    wroc = Czynnosc(etykieta="Wróć", adres=adres + "/formularz", rodzaj=RodzajCzynnosci.ODCZYT, pola=(("dane", dane),))
    wykonaj_czynnosc = Czynnosc(
        etykieta=pot.przycisk,
        adres=adres + "/wykonaj",
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia=identyfikator,
        pola=(("dane", dane), ("skrot_podgladu", przyg.skrot)),
        formularz="potwierdzenie-" + op.klucz.replace(".", "-"),
    )
    potwierdzenie = Potwierdzenie(
        pytanie=pot.pytanie(przyg.podglad),
        czesci=(CzescDanych(tytul=op.nazwa, dane=_pary_karty(pot.dane, przyg.podglad), zmien=zmien),) + dodatek.czesci,
        skutki=_skutki((przyg.podglad,), dodatek.zdania),
        wykonaj=wykonaj_czynnosc,
        wroc=wroc,
        przepisz=przyg.przepisz,
    )
    return WidokEkranu(szablon="potwierdzenie.html", dane=EkranPotwierdzenia(tytul=op.nazwa, potwierdzenie=potwierdzenie))


def _widok_wiele(
    op: OperacjaRejestru,
    k: Kontekst,
    dane: tuple[object, ...],
    grupa: PrzygotowaneGrupy[object],
    numery: tuple[int, ...],
    identyfikator: str,
) -> WidokEkranu:
    pot = op.potwierdzenie
    wiele = pot.wiele if pot is not None else None
    if pot is None or wiele is None:
        raise ValueError(f"Operacja {op.klucz} nie ma wielu dokumentów.")
    dodatki = tuple(dodatki_potwierdzenia.dodatek_dla(op.klucz, k, polecenie) for polecenie in dane)
    wiersze: list[Wiersz] = []
    for numer, dokument in zip(numery, grupa.dokumenty, strict=True):
        etykieta, wartosc = wiele.wiersz(dokument.podglad)
        wiersze.append(Wiersz(id=str(numer), adres="", komorki=(Komorka(tekst=etykieta), Komorka(tekst=wartosc))))
    tabela = Tabela(
        id="dokumenty-" + op.klucz.replace(".", "-"),
        podpis=op.nazwa,
        kolumny=(Kolumna(klucz="dokument", naglowek="Dokument"), Kolumna(klucz="wartosc", naglowek="Wartość")),
        wiersze=tuple(wiersze),
        pusto=Pusto(zdanie="Nie wybrano dokumentów."),
    )
    zdania = grupa.zdania + tuple(zdanie for dodatek in dodatki for zdanie in dodatek.zdania)
    # Zdania z podsumowania idą nad listą, a zdania dodatków stoją przy skutkach
    uwagi = tuple(Para(etykieta="Uwaga", wartosc=zdanie) for zdanie in grupa.zdania)
    czesci = (CzescDanych(tytul=op.nazwa, dane=uwagi, tabela=tabela),) + tuple(
        czesc for dodatek in dodatki for czesc in dodatek.czesci
    )
    pola = tuple(("wybrane", str(numer)) for numer in numery) + (("skrot_podgladu", grupa.skrot),)
    wykonaj_czynnosc = Czynnosc(
        etykieta=wiele.przycisk(len(numery)),
        adres=adres_operacji(op.klucz) + "/wykonaj",
        rodzaj=RodzajCzynnosci.ZAPIS,
        id_polecenia=identyfikator,
        pola=pola,
        formularz="potwierdzenie-" + op.klucz.replace(".", "-"),
    )
    potwierdzenie = Potwierdzenie(
        pytanie=wiele.pytanie(len(numery)),
        czesci=czesci,
        skutki=_skutki(tuple(dokument.podglad for dokument in grupa.dokumenty), zdania),
        wykonaj=wykonaj_czynnosc,
        wroc=Czynnosc(etykieta="Wróć", adres=adres_operacji(op.klucz), rodzaj=RodzajCzynnosci.ODSYLACZ),
        przepisz=grupa.przepisz,
    )
    return WidokEkranu(szablon="potwierdzenie.html", dane=EkranPotwierdzenia(tytul=op.nazwa, potwierdzenie=potwierdzenie))


async def _podglad_zapisu(
    s: _Strona,
    op: OperacjaRejestru,
    request: Request,
    parametry: tuple[tuple[str, str], ...],
    teksty: dict[str, str],
    identyfikator: str,
    config: Path,
    wykonawca: Wykonawca,
) -> Response:
    # Zapis z potwierdzeniem najpierw pokazuje podgląd, a wykonuje go dopiero `…/wykonaj`
    if op.potwierdzenie is not None and op.potwierdzenie.wiele is not None:
        raise Odmowa(
            kod="strona.wiele_dokumentow",
            komunikat="Dokumenty wysyła się razem, a nie z jednego formularza.",
            co_dalej="Zaznacz dokumenty i wybierz wysyłkę zbiorczą.",
        )
    wejscie = z_tekstow(op, _wejscie(op, teksty), {}, FormyDaty.KALENDARZ)
    if isinstance(wejscie, tuple):
        return await _formularz_z_bledami(s, request, op, parametry, teksty, wejscie, config, wykonawca)
    przyg = przygotuj(s.sr, config, wykonawca, op, wejscie)
    with sesja(s.sr, config, wykonawca, tylko_odczyt=True) as k:
        return _odpowiedz(s, request, _widok_potwierdzenia(op, k, wejscie, przyg, teksty, identyfikator), k)


async def _podglad_wiele(s: _Strona, op: OperacjaRejestru, request: Request) -> Response:
    ta = tozsamosc(request)
    d = dostep(request)
    wykonawca = Wykonawca(osoba=ta.osoba, wejscie=Wejscie.STRONA)
    _sprawdz_obslugi(op)
    _sprawdz_zapisu(op, d.tylko_odczyt)
    form = await request.form()
    identyfikator = _id_z_formularza(form)
    numery = _numery_wybrane(form)
    dane = _dokumenty(op, numery)
    with sesja(s.sr, d.config, wykonawca, tylko_odczyt=True) as k:
        grupa = przygotuj_wiele(s.sr, d.config, wykonawca, op, dane)
        return _odpowiedz(s, request, _widok_wiele(op, k, dane, grupa, numery, identyfikator), k)


async def _wykonaj_jeden(
    s: _Strona,
    op: OperacjaRejestru,
    request: Request,
    form: FormData,
    identyfikator: str,
    config: Path,
    wykonawca: Wykonawca,
) -> Response:
    parametry = _parametry(s, request)
    jawne = _dane_z_potwierdzenia(_tekst_formularza(form, "dane"))
    # Pole poufne przychodzi tylko w tym żądaniu i nie wraca do formularza ani do odpowiedzi
    teksty = dict(jawne)
    for pole in op.pola:
        if pole.poufne:
            teksty[pole.nazwa] = _tekst_formularza(form, pole.nazwa)
    wejscie = z_tekstow(op, _wejscie(op, teksty), {}, FormyDaty.KALENDARZ)
    if isinstance(wejscie, tuple):
        return await _formularz_z_bledami(s, request, op, parametry, jawne, wejscie, config, wykonawca)
    skrot = _tekst_formularza(form, "skrot_podgladu")
    przepisane = _tekst_formularza(form, "przepisz")
    with sesja(s.sr, config, wykonawca, tylko_odczyt=True) as k:
        zapisany = stan(k, op, identyfikator)
    # Zapisany wynik oddaje się bez podglądu, bo po skutku podgląd może już nie przejść (np. rachunek jest domyślny)
    if zapisany is None:
        przyg = przygotuj(s.sr, config, wykonawca, op, wejscie)
        # Szybka odmowa przed zapisem: inny podgląd albo inne przepisanie niż pokazane
        if przyg.skrot != skrot:
            raise _nieaktualne()
        if przyg.przepisz and przepisane != przyg.przepisz:
            raise Odmowa(
                kod="potwierdzenie.przepisz_niezgodne",
                komunikat="Przepisana wartość nie zgadza się z podglądem.",
                co_dalej="Przepisz dokładnie to, co pokazał podgląd.",
            )
    zlecenie = Zlecenie(
        config=config,
        wykonawca=wykonawca,
        op=op,
        dane=wejscie,
        id_polecenia=identyfikator,
        skrot=skrot,
        przepisane=przepisane,
    )
    # Wysyłka bez pola poufnego idzie w tło, a reszta wykonuje się w tym żądaniu
    poufne = any(pole.poufne for pole in op.pola)
    # Operacja tylko lokalnie nie idzie w tło, a pole poufne wykonuje się w tym samym procesie
    wyk = (
        zlec(s.sr, zlecenie)
        if _wysylka_z_potwierdzeniem(op) and not poufne and not op.tylko_lokalnie
        else wykonaj(s.sr, zlecenie)
    )
    if (blad := _odmowa_wykonania(wyk)) is not None:
        raise blad
    return RedirectResponse(_adres_wykonania(identyfikator), status_code=303)


def _wykonaj_wiele_strona(
    s: _Strona,
    op: OperacjaRejestru,
    form: FormData,
    identyfikator: str,
    config: Path,
    wykonawca: Wykonawca,
) -> Response:
    numery = _numery_wybrane(form)
    zlecenie = ZlecenieGrupy(
        config=config,
        wykonawca=wykonawca,
        op=op,
        dane=_dokumenty(op, numery),
        id_polecenia=identyfikator,
        id_grupy=identyfikator,
        skrot=_tekst_formularza(form, "skrot_podgladu"),
        przepisane=_tekst_formularza(form, "przepisz"),
    )
    # Wiele dokumentów wymaga SIEC z potwierdzeniem (deklaracja), więc zawsze idzie przez kolejkę zleceń
    wyniki = zlec_wiele(s.sr, zlecenie)
    for wyk in wyniki:
        if (blad := _odmowa_wykonania(wyk)) is not None:
            raise blad
    return RedirectResponse(_adres_grupy(identyfikator), status_code=303)


async def _wykonaj_potwierdzenie(s: _Strona, op: OperacjaRejestru, request: Request) -> Response:
    ta = tozsamosc(request)
    d = dostep(request)
    wykonawca = Wykonawca(osoba=ta.osoba, wejscie=Wejscie.STRONA)
    _sprawdz_obslugi(op)
    _sprawdz_zapisu(op, d.tylko_odczyt)
    form = await request.form()
    identyfikator = _id_z_formularza(form)
    if op.potwierdzenie is not None and op.potwierdzenie.wiele is not None:
        return _wykonaj_wiele_strona(s, op, form, identyfikator, d.config, wykonawca)
    return await _wykonaj_jeden(s, op, request, form, identyfikator, d.config, wykonawca)


def _znajdz_wykonanie(
    k: Kontekst, rejestr: Rejestr, identyfikator: str
) -> tuple[OperacjaRejestru, Wykonanie[object]] | None:
    for op in rejestr.wszystkie():
        wykonanie = stan(k, op, identyfikator)
        if wykonanie is not None:
            return op, cast("Wykonanie[object]", wykonanie)
    return None


def _sprawdz_stan(op: OperacjaRejestru) -> Czynnosc:
    # Wynik nieznany wolno sprawdzić tylko przez operację sprawdzającą, nigdy ponowną wysyłką
    if not op.po_niepewnym:
        raise ValueError(f"Wysyłka {op.klucz} bez po_niepewnym nie ma sprawdzenia stanu.")
    return Czynnosc(etykieta="Sprawdź stan", adres=adres_operacji(op.po_niepewnym[0]))


def wynik_wysylki(k: Kontekst, op: OperacjaRejestru, wykonanie: Wykonanie[object]) -> WynikWysylki:
    # Każdy stan wykonania daje jeden stan wysyłki; odbiorca i rzecz wysłana idą z przekładu operacji
    przeklad = PRZEKLADY_WYSYLEK.get(op.klucz)
    if przeklad is None:
        raise ValueError(f"Wysyłka {op.klucz} nie ma przekładu odbiorcy i rzeczy.")
    odbiorca, co = przeklad.odbiorca, przeklad.co
    match wykonanie.stan:
        case StanWykonania.ZLECONE | StanWykonania.W_TOKU:
            return WynikWysylki(
                stan=StanWysylki.W_TOKU,
                odbiorca=odbiorca,
                co=co,
                odswiez=_adres_wykonania(wykonanie.id_polecenia),
            )
        case StanWykonania.WYKONANE:
            return WynikWysylki(stan=StanWysylki.PRZYJETE, odbiorca=odbiorca, co=co)
        case StanWykonania.NIEPEWNE:
            return WynikWysylki(stan=StanWysylki.NIEZNANE, odbiorca=odbiorca, co=co, sprawdz=_sprawdz_stan(op))
        case StanWykonania.ODMOWA if wykonanie.odmowa is not None:
            # Odrzucenie ma wynik usługi, a próba bez wyniku nie dotarła do odbiorcy
            stan = StanWysylki.ODRZUCONE if wykonanie.wynik is not None else StanWysylki.NIEWYSLANE
            return WynikWysylki(stan=stan, odbiorca=odbiorca, co=co, powod=wykonanie.odmowa)
        case StanWykonania.BLAD:
            return WynikWysylki(stan=StanWysylki.NIEWYSLANE, odbiorca=odbiorca, co=co, powod=_blad_programu().opis())
        case _:
            raise ValueError(f"Wykonanie {wykonanie.id_polecenia} w stanie {wykonanie.stan.name} nie ma wyniku wysyłki.")


def _ekran_zapisanego(
    s: _Strona, op: OperacjaRejestru, k: Kontekst, wykonanie: Wykonanie[object], parametry: tuple[tuple[str, str], ...]
) -> EkranOperacji:
    # Zapisany wynik pokazuje się tak jak wynik odczytu, więc „Pobierz wszystkie” i tabela są na tej samej stronie
    komunikat = _komunikat_z_wykonania(op, wykonanie)
    if wykonanie.stan is not StanWykonania.WYKONANE or wykonanie.wynik is None or not isinstance(op.wynik, (WynikLista, WynikKarta)):
        return EkranOperacji(tytul=op.nazwa, zdanie=op.opis, komunikat=komunikat)
    ekran = cast("EkranOperacji", _widok_wyniku(s, op, k, wykonanie.wynik, parametry).dane)
    # Uwagi listy wchodzą do komunikatu zapisu, żeby nie zniknęły przy podmianie komunikatu
    if ekran.komunikat is not None:
        komunikat = dataclasses.replace(komunikat, co_sie_stalo=" ".join((komunikat.co_sie_stalo, ekran.komunikat.co_sie_stalo)))
    return dataclasses.replace(ekran, komunikat=komunikat)


async def _wykonanie_strona(s: _Strona, request: Request, identyfikator: str) -> Response:
    if _ID_POLECENIA.fullmatch(identyfikator) is None:
        raise Odmowa(
            kod="operacje.zly_identyfikator",
            komunikat="Ten numer wykonania nie ma właściwej postaci.",
            co_dalej="Wejdź w rejestr wykonań i wybierz wykonanie jeszcze raz.",
        )
    ta = tozsamosc(request)
    d = dostep(request)
    wykonawca = Wykonawca(osoba=ta.osoba, wejscie=Wejscie.STRONA)
    with sesja(s.sr, d.config, wykonawca, tylko_odczyt=True) as k:
        znaleziono = _znajdz_wykonanie(k, s.sr.rejestr, identyfikator)
        if znaleziono is None:
            raise Odmowa(
                kod="operacje.brak_wykonania",
                komunikat="Nie ma wykonania o tym numerze.",
                co_dalej="Wejdź w rejestr wykonań i wybierz wykonanie jeszcze raz.",
            )
        op, wykonanie = znaleziono
        if _wysylka_z_potwierdzeniem(op):
            dane: EkranWysylki | EkranOperacji = EkranWysylki(tytul=op.nazwa, wynik=wynik_wysylki(k, op, wykonanie))
            szablon = "wynik_wysylki.html"
        else:
            dane = _ekran_zapisanego(s, op, k, wykonanie, _parametry(s, request))
            szablon = "operacja.html"
        return _odpowiedz(s, request, WidokEkranu(szablon=szablon, dane=dane), k)


_ETYKIETA_STANU: dict[StanWykonania, str] = {
    StanWykonania.ZLECONE: "Zlecone",
    StanWykonania.W_TOKU: "W toku",
    StanWykonania.WYKONANE: "Wykonane",
    StanWykonania.ODMOWA: "Odmowa",
    StanWykonania.NIEPEWNE: "Niepewne",
    StanWykonania.BLAD: "Błąd programu",
}


def _adres_grupy(identyfikator: str) -> str:
    # Lista wykonań jednej grupy: po wysłaniu wielu dokumentów strona wraca tu, a nie do jednego wykonania
    return f"/wykonania?grupa={identyfikator}"


async def _wykonania_grupy_strona(s: _Strona, request: Request) -> Response:
    identyfikator = request.query_params.get("grupa", "")
    ta = tozsamosc(request)
    d = dostep(request)
    wykonawca = Wykonawca(osoba=ta.osoba, wejscie=Wejscie.STRONA)
    with sesja(s.sr, d.config, wykonawca, tylko_odczyt=True) as k:
        # Zły albo pusty numer grupy nie ma wierszy, więc lista mówi to samo co pusta grupa
        wiersze = wykonania_grupy(k, identyfikator) if _ID_POLECENIA.fullmatch(identyfikator) else ()
        dane = EkranOperacji(
            tytul="Wykonania grupy",
            zdanie="Każdy dokument wysłanej grupy ma tu wiersz. Wiersz otwiera jego wykonanie.",
            tabela=_tabela_grupy(s.sr.rejestr, wiersze),
        )
        return _odpowiedz(s, request, WidokEkranu(szablon="operacja.html", dane=dane), k)


def _tabela_grupy(rejestr: Rejestr, wiersze: tuple[tuple[str, str, str], ...]) -> Tabela:
    return Tabela(
        id="wykonania-grupy",
        podpis="Wykonania grupy",
        kolumny=(Kolumna("operacja", "Operacja"), Kolumna("stan", "Stan")),
        wiersze=tuple(
            Wiersz(
                id=id_polecenia,
                adres=_adres_wykonania(id_polecenia),
                komorki=(
                    Komorka(tekst=_nazwa_operacji(rejestr, klucz)),
                    Komorka(tekst=_ETYKIETA_STANU[StanWykonania[stan.upper()]]),
                ),
            )
            for id_polecenia, klucz, stan in wiersze
        ),
        pusto=Pusto(
            zdanie="W tej firmie nie ma wykonań tej grupy. Wejdź w rejestr wykonań i wybierz wykonanie jeszcze raz."
        ),
    )


def _nazwa_operacji(rejestr: Rejestr, klucz: str) -> str:
    try:
        return rejestr.operacja(klucz).nazwa
    except KeyError:
        return klucz


def _ekrany_z_aplikacji(app: FastAPI) -> tuple[Ekran, ...]:
    # Ekrany stoją w stanie aplikacji obok rejestru, z którego czyta je rama i menu
    ekrany: object = app.state.ekrany
    if not isinstance(ekrany, tuple):
        raise ValueError("Fabryka strony nie zapisała ekranów w app.state.ekrany.")
    return cast("tuple[Ekran, ...]", ekrany)


def podlacz_operacje(app: FastAPI, ust: UstawieniaStrony, sr: Srodowisko) -> None:
    ekrany = _ekrany_z_aplikacji(app)
    s = _Strona(ust=ust, sr=sr, ekrany=ekrany)
    for op in sr.rejestr.wszystkie():
        _trasy_operacji(app, s, op)
    for ekran in ekrany:
        for klucz in ekran.operacje:
            sr.rejestr.operacja(klucz)
        _trasa_ekranu(app, s, ekran)

    async def wykonanie(request: Request, identyfikator: str) -> Response:
        return await _wykonanie_strona(s, request, identyfikator)

    app.add_api_route("/wykonania/{identyfikator}", wykonanie, methods=["GET"], name="wykonanie-pokaz")

    async def wykonania_grupy_pokaz(request: Request) -> Response:
        return await _wykonania_grupy_strona(s, request)

    app.add_api_route("/wykonania", wykonania_grupy_pokaz, methods=["GET"], name="wykonania-grupy")


def _trasy_operacji(app: FastAPI, s: _Strona, op: OperacjaRejestru) -> None:
    adres = adres_operacji(op.klucz)

    async def pokaz(request: Request) -> Response:
        _sprawdz_trybu(s.ust.tryb, op)
        return await _obsluz_get(s, op, request)

    async def zapisz(request: Request) -> Response:
        _sprawdz_trybu(s.ust.tryb, op)
        return await _zapis(s, op, request)

    async def przelicz(request: Request) -> Response:
        _sprawdz_trybu(s.ust.tryb, op)
        return await _przelicz(s, op, request)

    app.add_api_route(adres, pokaz, methods=["GET"], name=f"op-{op.klucz}-pokaz")
    app.add_api_route(adres, zapisz, methods=["POST"], name=f"op-{op.klucz}-zapis")
    app.add_api_route(adres + "/formularz", przelicz, methods=["POST"], name=f"op-{op.klucz}-przelicz")
    if op.potwierdzenie is not None:
        # Wykonanie idzie osobnym adresem, żeby podgląd i wykonanie nie dzieliły jednego żądania
        async def wykonaj_potwierdzona(request: Request) -> Response:
            _sprawdz_trybu(s.ust.tryb, op)
            return await _wykonaj_potwierdzenie(s, op, request)

        app.add_api_route(adres + "/wykonaj", wykonaj_potwierdzona, methods=["POST"], name=f"op-{op.klucz}-wykonaj")
    if op.potwierdzenie is not None and op.potwierdzenie.wiele is not None:

        async def podglad_wiele(request: Request) -> Response:
            return await _podglad_wiele(s, op, request)

        app.add_api_route(adres + "/wiele", podglad_wiele, methods=["POST"], name=f"op-{op.klucz}-wiele")


def _trasa_ekranu(app: FastAPI, s: _Strona, ekran: Ekran) -> None:
    async def pokaz(request: Request) -> Response:
        return await _ekran(s, ekran, request)

    app.add_api_route(ekran.adres, pokaz, methods=["GET"], name=f"ekran-{ekran.nazwa}")
