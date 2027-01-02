"""Odczyty kartoteki wspólnika: składki wpisane ręcznie za miesiące, lista okresów i wycofanie zapisów osoby.

Plik czyta rdzeń przez `usluga_osoby` i zapisuje tylko przez `zus.baza`. Okien wspólnika nie liczy sam.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.moduly.zus import baza
from eliczydlo.moduly.zus.dane_wspolnik import (
    ListaOkresowWspolnika,
    PokazOkresyWspolnika,
    SkladkiWspolnika,
    WierszOkresuWspolnika,
    WycofajZapisyOsoby,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

_OPERACJA_ZAPISY_OSOBY = "zus.wspolnik_zapisy_wycofane"
# Okres bez końca: odczyt okresów pokazuje wszystkie lata, które mają wpis w kartotece.
_WSZYSTKIE_LATA = Okres(date(1, 1, 1), date(9999, 12, 31))


def _dzien(dzien: date) -> str:
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _okres_miesiaca(miesiac: str) -> Okres:
    # Miesiąc w bazie to tekst RRRR-MM.
    return Okres.miesiac(int(miesiac[:4]), int(miesiac[5:7]))


def _zachodzi(a: Okres, b: Okres) -> bool:
    return a.od <= b.do and b.od <= a.do


def _czynne_skladki(k: Kontekst, osoba_id: int, okres: Okres | None) -> tuple[baza.SurowaReczna, ...]:
    # Wpis wspólnika liczy się tylko wtedy, gdy jego okno w roku wpisu należy do tej osoby.
    okna: dict[int, frozenset[int]] = {}
    wynik: list[baza.SurowaReczna] = []
    for wiersz in baza.czynne_skladki_osoby(k.conn, osoba_id):
        _, _, wspolnik_id, miesiac, _, _ = wiersz
        miesiac_okresu = _okres_miesiaca(miesiac)
        if okres is not None and not _zachodzi(miesiac_okresu, okres):
            continue
        if wspolnik_id is not None:
            rok = miesiac_okresu.od.year
            if rok not in okna:
                okna[rok] = frozenset(int(okno.id) for okno in usluga_osoby.okna_osoby(k, osoba_id, rok))
            if wspolnik_id not in okna[rok]:
                continue
        wynik.append(wiersz)
    return tuple(wynik)


def skladki_miesiecy(k: Kontekst, osoba_id: int, okres: Okres | None) -> tuple[SkladkiWspolnika, ...]:
    # Brak wpisu to `None`, a nie zero, bo zero jest wpisanym zerem.
    grupy: dict[str, dict[str, Decimal]] = {}
    for _, _, _, miesiac, rodzaj, kwota_gr in _czynne_skladki(k, osoba_id, okres):
        grupy.setdefault(miesiac, {})[rodzaj] = z_groszy(kwota_gr)
    return tuple(
        SkladkiWspolnika(
            miesiac=_okres_miesiaca(miesiac),
            spoleczne=grupa.get("spoleczne"),
            zdrowotna=grupa.get("zdrowotna"),
        )
        for miesiac, grupa in sorted(grupy.items())
    )


def _wiersz(k: Kontekst, okres_id: int, dzis: date) -> WierszOkresuWspolnika:
    okres = baza.wczytaj_okres_wspolnika(k.conn, okres_id)
    if okres is None:
        raise ValueError(f"Okres wspólnika {okres_id} nie istnieje.")
    tytul = baza.ostatni_tytul(k.conn, okres_id, dzis)
    zmiana = baza.ostatnia_zmiana_chorobowej(k.conn, okres_id, dzis)
    return WierszOkresuWspolnika(
        id=okres.id,
        rodzaj=okres.rodzaj.value,
        od=okres.od,
        do=okres.do,
        trwa=okres.do is None,
        kod_tytulu=okres.kod_tytulu,
        tytul=tytul,
        tytul_od=None if tytul is None else baza.ostatni_tytul_od(k.conn, okres_id, dzis),
        chorobowa=okres.chorobowa if zmiana is None else zmiana,
    )


def lista_okresow_wspolnika(k: Kontekst, p: PokazOkresyWspolnika) -> ListaOkresowWspolnika:
    dzis = k.zegar.dzis()
    wiersze = tuple(
        _wiersz(k, okres.id, dzis) for okres in baza.okresy_wspolnika(k.conn, p.osoba_id, _WSZYSTKIE_LATA)
    )
    uwagi = tuple(f"Okres od {_dzien(w.od)} nie ma wpisanego tytułu." for w in wiersze if w.tytul is None)
    return ListaOkresowWspolnika(wiersze=wiersze, uwagi=uwagi)


def wycofaj_zapisy_osoby(k: Kontekst, osoba_id: int, powod: str) -> int:
    # Wywołujący ma otwartą transakcję, więc ta funkcja niczego nie otwiera ani nie zatwierdza.
    if not powod.strip():
        raise Odmowa("zus.brak_powodu", "Podaj powód wycofania.", "Wpisz krótki powód.", pole="powod")
    if baza.ma_wspolpracujacych(k.conn, osoba_id):
        raise Odmowa(
            "zus.ma_wspolpracujacych",
            "Z tą osobą jest zapisana osoba współpracująca.",
            "Najpierw popraw albo wycofaj jej okres ubezpieczenia.",
            pole="osoba_id",
        )
    teraz = k.zegar.teraz()
    skladki = _czynne_skladki(k, osoba_id, None)
    for wpis_id, *_ in skladki:
        baza.cofnij_skladke_reczna(k.conn, wpis_id, powod, teraz)
    for okres_id in baza.id_aktywnych(k.conn, "okres_ubezpieczenia", osoba_id):
        baza.wycofaj_okres_ubezpieczenia(k.conn, okres_id, teraz)
    for okres_id in baza.id_aktywnych(k.conn, "okres_wspolnika", osoba_id):
        baza.cofnij_decyzje_okresu(k.conn, okres_id, powod, teraz)
        baza.wycofaj_wiersz(k.conn, "okres_wspolnika", okres_id, teraz)
    for etat_id in baza.id_aktywnych(k.conn, "podstawa_etatu", osoba_id):
        baza.wycofaj_wiersz(k.conn, "podstawa_etatu", etat_id, teraz)
    dziennik.zapisz(k, _OPERACJA_ZAPISY_OSOBY, "osoba", osoba_id, None, WycofajZapisyOsoby(osoba_id, powod))
    return len({wiersz[3] for wiersz in skladki})
