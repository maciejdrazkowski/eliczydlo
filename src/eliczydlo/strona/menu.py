"""Menu strony: działy na pasku, sekcje otwartego działu i strony Więcej oraz kontrola ekranów wobec rejestru."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from eliczydlo.operacje.deklaracja import WynikLista
from eliczydlo.silnik.wybor import Stan
from eliczydlo.strona.dzialy import (
    Dzial,
    PozycjaDzialu,
    adres_operacji,
    dzial_adresu,
    indeks_grupy,
    miejsce_pozycji,
    nieznane_grupy,
    pozycje,
)
from eliczydlo.strona.widok import GrupaMenu, PozycjaMenu

if TYPE_CHECKING:
    from eliczydlo.operacje.deklaracja import PoleWejscia
    from eliczydlo.operacje.rejestr import Rejestr
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.silnik.okres import Okres
    from eliczydlo.strona.ekrany import Ekran


@dataclass(frozen=True, slots=True)
class Nawigacja:
    # Działy na pasku, sekcje otwartego działu i sekcje strony Więcej. Dział bez pozycji nie wchodzi do żadnej z nich.
    dzialy: tuple[PozycjaMenu, ...]
    w_dziale: tuple[GrupaMenu, ...]
    wiecej: tuple[GrupaMenu, ...]


# Operacje zakresu PROGRAM, których serwer nie prowadzi: zakładanie firmy, skróty i motyw dotyczą komputera,
# na którym działa program
PROGRAM_TYLKO_LOKALNIE = frozenset({"rdzen.firma_zaloz", "rdzen.skroty_ustaw", "rdzen.motyw_ustaw"})
_ADRESY_TYLKO_LOKALNIE = frozenset(adres_operacji(klucz) for klucz in PROGRAM_TYLKO_LOKALNIE)


def menu(
    k: Kontekst,
    miesiac: Okres,
    adres: str,
    rejestr: Rejestr,
    ekrany: tuple[Ekran, ...],
    *,
    tylko_lokalnie: bool = False,
) -> Nawigacja:
    # Stan pozycji liczy się na ostatni dzień miesiąca z ramy, bo tak liczy się wykonanie tego miesiąca
    wszystkie = pozycje(k, miesiac.do, rejestr, ekrany)
    # `tylko_lokalnie` wycina operacje, których serwer nie wykona, więc ich pozycji nie ma na serwerze
    if tylko_lokalnie:
        wszystkie = tuple(p for p in wszystkie if p.adres not in _ADRESY_TYLKO_LOKALNIE)
    otwarty = dzial_adresu(adres, rejestr, ekrany)
    # Każdy adres niesie miesiąc z ramy, żeby kliknięcie nie wracało do miesiąca bieżącego
    miesiac_adresu = f"miesiac={miesiac.od.year:04d}-{miesiac.od.month:02d}"
    return Nawigacja(
        dzialy=_dzialy(wszystkie, otwarty, miesiac_adresu),
        w_dziale=_grupy(_sekcje(wszystkie, otwarty), adres, miesiac_adresu) if otwarty is not None else (),
        wiecej=_grupy(_sekcje(wszystkie, None), adres, miesiac_adresu),
    )


def _dzialy(
    wszystkie: tuple[PozycjaDzialu, ...], otwarty: Dzial | None, miesiac_adresu: str
) -> tuple[PozycjaMenu, ...]:
    # Dział stoi w kolejności `Dzial`, a otwiera go pozycja LICZY o najmniejszej kolejności, potem grupa, potem adres
    wynik: list[PozycjaMenu] = []
    for dzial in Dzial:
        pozycje_dzialu = [p for p in wszystkie if p.dzial is dzial]
        if not pozycje_dzialu:
            # Dział bez pozycji znika z paska
            continue
        otwierajaca = _pozycja_dzialu(pozycje_dzialu)
        wynik.append(
            PozycjaMenu(
                etykieta=dzial.value,
                adres=_z_miesiacem(otwierajaca.adres, miesiac_adresu),
                # Zaznaczony jest dział otwarty, nie konkretna pozycja, bo adres otwartej strony może być spoza menu
                aktywna=dzial is otwarty,
                powod=otwierajaca.powod,
                ikona=dzial.ikona,
            )
        )
    return tuple(wynik)


def _pozycja_dzialu(pozycje_dzialu: list[PozycjaDzialu]) -> PozycjaDzialu:
    # Pozycja LICZY o najmniejszej kolejności; przy remisie miejsce grupy, potem adres.
    # Gdy żadna nie jest LICZY, ta sama reguła wybiera NIEOBSLUGIWANĄ razem z powodem.
    liczace = [p for p in pozycje_dzialu if p.stan is Stan.LICZY]
    kandydaci = liczace or pozycje_dzialu
    return min(kandydaci, key=lambda p: (p.kolejnosc, indeks_grupy(p.grupa), p.adres))


def _sekcje(wszystkie: tuple[PozycjaDzialu, ...], dzial: Dzial | None) -> dict[str, list[PozycjaDzialu]]:
    # Sekcje jednego działu, a dla `None` strony Więcej; klucz to nagłówek sekcji.
    # Pozycje idą w kolejności z `pozycje`, więc w sekcji zostają w kolejności menu.
    po_sekcjach: dict[str, list[PozycjaDzialu]] = {}
    for p in wszystkie:
        if p.dzial is dzial:
            po_sekcjach.setdefault(miejsce_pozycji(p).tytul, []).append(p)
    return po_sekcjach


def _grupy(po_sekcjach: dict[str, list[PozycjaDzialu]], adres: str, miesiac_adresu: str) -> tuple[GrupaMenu, ...]:
    # Główna lista działu, czyli sekcja bez nagłówka, stoi pierwsza, a reszta według najmniejszej kolejności
    nazwy = sorted(po_sekcjach, key=lambda tytul: (tytul != "", min(p.kolejnosc for p in po_sekcjach[tytul])))
    return tuple(
        GrupaMenu(
            nazwa=tytul,
            pozycje=tuple(_pozycja_menu(p, adres, miesiac_adresu) for p in po_sekcjach[tytul]),
        )
        for tytul in nazwy
    )


def _pozycja_menu(pozycja: PozycjaDzialu, adres: str, miesiac_adresu: str) -> PozycjaMenu:
    return PozycjaMenu(
        etykieta=pozycja.nazwa,
        adres=_z_miesiacem(pozycja.adres, miesiac_adresu),
        # Zaznaczenie porównuje adres bez parametrów, bo adres strony też nie ma miesiąca
        aktywna=pozycja.adres == adres,
        powod=pozycja.powod,
        ikona=miejsce_pozycji(pozycja).ikona,
    )


def _z_miesiacem(adres: str, miesiac_adresu: str) -> str:
    # Adres z parametrami dostaje miesiąc za `&`, a goły adres za `?`
    return f"{adres}{'&' if '?' in adres else '?'}{miesiac_adresu}"


def sprawdz_ekrany(rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> tuple[str, ...]:
    # Każde naruszenie to jedno zdanie dla programisty, a pusta krotka znaczy, że ekrany zgadzają się z rejestrem
    uwagi: list[str] = []
    adresy = {ekran.adres for ekran in ekrany}
    for ekran in ekrany:
        # Trasy operacji przyjmują POST, a ekran ma tylko GET, więc adres operacji nie może być ekranem
        if ekran.adres.startswith("/op/"):
            uwagi.append(f"Ekran {ekran.adres} leży na trasie operacji, która przyjmuje POST.")
        for indeks, klucz in enumerate(ekran.operacje):
            try:
                op = rejestr.operacja(klucz)
            except KeyError:
                uwagi.append(f"Ekran {ekran.adres} wskazuje operację {klucz}, a jej nie ma w rejestrze.")
                continue
            if indeks == 0 and op.ekran != ekran.adres:
                uwagi.append(f"Główna operacja {klucz} ekranu {ekran.adres} ma ekran {op.ekran or 'brak'}.")
            elif op.ekran not in ("", ekran.adres):
                uwagi.append(f"Operacja {klucz} wskazuje ekran {op.ekran}, a jest na ekranie {ekran.adres}.")
    for op in rejestr.wszystkie():
        if op.ekran and op.ekran not in adresy:
            uwagi.append(f"Operacja {op.klucz} ma ekran {op.ekran}, którego nie ma w EKRANY.")
    for grupa in nieznane_grupy(rejestr, ekrany):
        uwagi.append(f"Grupa menu {grupa} nie ma miejsca w działach ani na stronie Więcej.")
    return tuple(uwagi)


# Ponad tyle widocznych pól operacja potrzebuje ekranu ręcznego
NAJWYZEJ_WIDOCZNYCH_POL_BEZ_EKRANU = 8


def wymaga_ekranu(pola: tuple[PoleWejscia, ...]) -> bool:
    widoczne = sum(1 for pole in pola if not pole.ukryte)
    return widoczne > NAJWYZEJ_WIDOCZNYCH_POL_BEZ_EKRANU or any(pole.pozycje for pole in pola)


def bez_ekranu(rejestr: Rejestr) -> tuple[str, ...]:
    # Operacje z kryterium ekranu, które nie mają `ekran`
    return tuple(op.klucz for op in rejestr.wszystkie() if wymaga_ekranu(op.pola) and not op.ekran)


def nieosiagalne(rejestr: Rejestr, ekrany: tuple[Ekran, ...]) -> tuple[str, ...]:
    # Droga: pozycja menu, dodaj, czynność wiersza, ekran, po_niepewnym albo czynność Cofnij po zapisie
    osiagalne: set[str] = set()
    for op in rejestr.wszystkie():
        if op.menu is not None:
            osiagalne.add(op.klucz)
        if isinstance(op.wynik, WynikLista):
            if op.wynik.dodaj:
                osiagalne.add(op.wynik.dodaj)
            osiagalne.update(czynnosc.operacja for czynnosc in op.wynik.czynnosci)
        osiagalne.update(op.po_niepewnym)
        if op.cofa_operacja is not None:
            osiagalne.add(op.cofa_operacja.operacja)
    for ekran in ekrany:
        osiagalne.update(ekran.operacje)
    return tuple(op.klucz for op in rejestr.wszystkie() if op.klucz not in osiagalne)
