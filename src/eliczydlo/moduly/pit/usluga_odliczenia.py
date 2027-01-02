"""Usługa odliczeń od dochodu w zeznaniu PIT: wpisy IKZE, związków, internetu, darowizn i rehabilitacji oraz odczyt roku.

Zapis sprawdza dane przed transakcją, a wiersz i wpis dziennika idą w jednej transakcji. Odczyt roku liczy reguły,
a lista roku tylko pokazuje wpisy.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit import baza
from eliczydlo.moduly.pit.dane_odliczenia import (
    DaneIkze,
    DaneOdliczen,
    DaneRehabilitacji,
    DarowiznaRoku,
    DarowiznaZalacznika,
    ListaOdliczen,
    OdliczeniaRoku,
    PytanieOdliczen,
    RodzajDarowizny,
    RodzajRehabilitacji,
    UzupelnijDarowizne,
    WierszOdliczenia,
    WydatekRehabilitacyjny,
)
from eliczydlo.moduly.pit.reguly_odliczenia import ODLICZENIA_OD_DOCHODU, ODLICZENIE_IKZE, ULGA_REHABILITACYJNA
from eliczydlo.moduly.pit.reguly_wspolne import brak_spolka
from eliczydlo.moduly.rdzen import usluga_osoby
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.firma import Cechy, Forma, OkresCech, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

TABELA = "zeznanie_odliczenie"

KODY_ODMOW: tuple[str, ...] = (
    "pit.odliczenie_wybierz_zeznanie",
    "pit.darowizna_brak_kraju",
    "pit.darowizna_nie_ma",
    "pit.odliczenie_brak_wpisu",
    "pit.odliczenie_rok_zly",
)

_UWAGA_LISTY = "Lista pokazuje wpisy. Limity i wybór formy liczy zeznanie."

_OPISY_DAROWIZN: dict[str, str] = {
    "pozytek": "pożytku publicznego",
    "kult": "kultu religijnego",
    "krew": "krwi",
    "ksztalcenie": "kształcenia zawodowego",
    "odbudowa": "odbudowy",
    "odrebna": "odrębnej ustawy",
}

_OPISY_REHABILITACJI: dict[str, str] = {
    "pieluchomajtki": "pieluchomajtki",
    "przewodnik": "przewodnik",
    "pies_asystujacy": "pies asystujący",
    "samochod": "samochód",
    "leki": "leki",
    "bez_limitu": "bez limitu",
}


def odliczenia_roku(k: Kontekst, p: PytanieOdliczen) -> OdliczeniaRoku:
    """Odliczenia roku dla jednej osoby. Odczyt nic nie zapisuje, a odmowa reguły wychodzi jako wyjątek."""
    _sprawdz_roku(p.rok)
    cechy, dzien = _cechy_roku(k, p.rok, p.wspolnik_id, p.opodatkowanie)
    wiersze = baza.wiersze_roku(k.conn, p.rok, usluga_osoby.osoba_wspolnika(k, p.wspolnik_id))
    # Cechy bierze się tylko z roku z działalnością, więc limit z działalnością obowiązuje.
    ikze = policz(
        ODLICZENIE_IKZE,
        DaneIkze(wplaty=_suma(wiersze, "ikze"), prowadzi_dzialalnosc=True),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    if cechy.opodatkowanie is Opodatkowanie.LINIOWY:
        return OdliczeniaRoku(ikze=ikze, pozostale=None, rehabilitacja=None)
    pozostale = policz(
        ODLICZENIA_OD_DOCHODU,
        _dane_odliczen(wiersze, p.dochod),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    rehabilitacja = policz(
        ULGA_REHABILITACYJNA,
        _dane_rehabilitacji(wiersze),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    return OdliczeniaRoku(ikze=ikze, pozostale=pozostale, rehabilitacja=rehabilitacja)


def lista_odliczen(k: Kontekst, rok: int, wspolnik_id: str | None) -> ListaOdliczen:
    _sprawdz_roku(rok)
    _sprawdz_wspolnika_spolki(k, rok, wspolnik_id)
    wiersze = baza.wiersze_roku(k.conn, rok, usluga_osoby.osoba_wspolnika(k, wspolnik_id))
    return ListaOdliczen(wiersze=tuple(_wiersz_listy(w) for w in wiersze), uwagi=(_UWAGA_LISTY,))


def dodaj_ikze(k: Kontekst, data: date, kwota: Decimal, wspolnik_id: str | None) -> int:
    _sprawdz_nieujemna(kwota, "kwota")
    osoba_id = _osoba_zapisu(k, data.year, wspolnik_id)
    return _zapisz(
        k,
        "pit.odliczenie_ikze_dodaj",
        data.year,
        osoba_id,
        {"rodzaj": "ikze", "data": data.isoformat(), "kwota_gr": na_grosze(kwota)},
    )


def dodaj_zwiazki(k: Kontekst, data: date, kwota: Decimal, wspolnik_id: str | None) -> int:
    _sprawdz_nieujemna(kwota, "kwota")
    osoba_id = _osoba_zapisu(k, data.year, wspolnik_id)
    return _zapisz(
        k,
        "pit.odliczenie_zwiazki_dodaj",
        data.year,
        osoba_id,
        {"rodzaj": "zwiazki", "data": data.isoformat(), "kwota_gr": na_grosze(kwota)},
    )


def dodaj_internet(
    k: Kontekst, rok: int, kwota: Decimal, pierwszy_rok: int | None, wspolnik_id: str | None
) -> int:
    _sprawdz_roku(rok)
    _sprawdz_nieujemna(kwota, "kwota")
    if pierwszy_rok is None:
        # Wpis internetu zawsze ma rok pierwszy, bo tabela go wymaga, więc brak roku to odmowa tak jak w regule.
        raise Odmowa(
            "pit.internet_brak_roku",
            "Nie podano pierwszego roku ulgi na internet.",
            "Podaj rok, za który odliczono ją pierwszy raz.",
            pole="internet_pierwszy_rok",
        )
    osoba_id = _osoba_zapisu(k, rok, wspolnik_id)
    _sprawdz_internet(k, rok, kwota, pierwszy_rok, wspolnik_id)
    return _zapisz(
        k,
        "pit.odliczenie_internet_dodaj",
        rok,
        osoba_id,
        {
            "rodzaj": "internet",
            "kwota_gr": na_grosze(kwota),
            "rok_pierwszego": pierwszy_rok,
        },
    )


def dodaj_darowizne(
    k: Kontekst,
    data: date,
    rodzaj: RodzajDarowizny,
    kwota: Decimal | None,
    litry: Decimal | None,
    obdarowany: str | None,
    identyfikator: str | None,
    kraj: str | None,
    obdarowany_wylaczony: bool | None,
    w_kosztach: bool | None,
    wspolnik_id: str | None,
) -> int:
    osoba_id = _osoba_zapisu(k, data.year, wspolnik_id)
    wspolne = {"rodzaj": "darowizna", "data": data.isoformat(), "rodzaj_darowizny": rodzaj.name.lower()}
    if rodzaj is RodzajDarowizny.KREW:
        # Krew nie ma obdarowanego ani kosztu, a kwotę liczy reguła z litrów, więc pola te zostają puste.
        wartosci: dict[str, SqlWartosc] = {
            **wspolne,
            "litry": _litry_tekst(litry),
            "kwota_gr": None,
            "obdarowany": None,
            "identyfikator_obdarowanego": None,
            "kraj": None,
            "obdarowany_wylaczony": None,
            "w_kosztach": None,
        }
    else:
        if kwota is None:
            raise Odmowa(
                "pit.darowizna_brak_ilosci",
                "Brak ilości krwi albo kwoty darowizny.",
                "Uzupełnij pole.",
                pole="kwota",
            )
        _sprawdz_nieujemna(kwota, "kwota")
        wartosci = {
            **wspolne,
            "kwota_gr": na_grosze(kwota),
            "litry": None,
            "obdarowany": _tekst(obdarowany),
            "identyfikator_obdarowanego": _tekst(identyfikator),
            "kraj": _kraj(kraj),
            "obdarowany_wylaczony": _bit(obdarowany_wylaczony),
            "w_kosztach": _bit(w_kosztach),
        }
    return _zapisz(k, "pit.darowizna_dodaj", data.year, osoba_id, wartosci)


def dodaj_rehabilitacje(
    k: Kontekst,
    data: date,
    rodzaj: RodzajRehabilitacji,
    kwota: Decimal,
    dofinansowanie: Decimal,
    orzeczenie: bool | None,
    dochod_osoby_w_limicie: bool | None,
    wspolnik_id: str | None,
) -> int:
    _sprawdz_nieujemna(kwota, "kwota")
    _sprawdz_nieujemna(dofinansowanie, "dofinansowanie")
    if dofinansowanie > kwota:
        raise Odmowa(
            "pit.dofinansowanie_za_duze",
            "Dofinansowanie jest większe niż wydatek.",
            "Popraw kwotę.",
            pole="dofinansowanie",
        )
    osoba_id = _osoba_zapisu(k, data.year, wspolnik_id)
    wartosci: dict[str, SqlWartosc] = {
        "rodzaj": "rehabilitacja",
        "data": data.isoformat(),
        "kwota_gr": na_grosze(kwota),
        "rodzaj_rehabilitacji": rodzaj.name.lower(),
        "dofinansowanie_gr": na_grosze(dofinansowanie),
        "orzeczenie": _bit(orzeczenie),
        "dochod_osoby_w_limicie": _bit(dochod_osoby_w_limicie),
    }
    return _zapisz(k, "pit.rehabilitacja_dodaj", data.year, osoba_id, wartosci)


def cofnij_odliczenie(k: Kontekst, wpis_id: int, powod: str) -> int:
    przed = baza.czynny_wpis(k.conn, wpis_id)
    if przed is None:
        raise Odmowa(
            "pit.odliczenie_brak_wpisu",
            "Tego wpisu nie ma albo już go cofnięto.",
            "Wybierz wpis z listy.",
            pole="id",
        )
    with transakcja(k.conn):
        cofniecie_id = baza.cofnij_wpis(k.conn, wpis_id, powod, k.zegar.teraz())
        dziennik.zapisz(
            k,
            "pit.odliczenie_cofnij",
            TABELA,
            cofniecie_id,
            przed,
            baza.wczytaj_wpis(k.conn, cofniecie_id),
            powod=powod,
        )
    return cofniecie_id


_POWOD_UZUPELNIENIA = "Uzupełnienie danych darowizny"


def uzupelnij_darowizne(k: Kontekst, p: UzupelnijDarowizne) -> int:
    przed = baza.czynny_wpis(k.conn, p.id)
    if przed is None or przed.rodzaj != "darowizna":
        raise Odmowa(
            "pit.darowizna_nie_ma",
            "Nie ma takiej darowizny.",
            "Wybierz ją z listy odliczeń.",
            pole="id",
        )
    # Krew nie ma kraju, więc brak kraju jest odmową tylko przy pozostałych darowiznach.
    krew = przed.rodzaj_darowizny == RodzajDarowizny.KREW.name.lower()
    kraj = przed.kraj if p.kraj is None else _kraj(p.kraj)
    if kraj is None and not krew:
        raise _brak_kraju("kraj")
    wartosci: dict[str, SqlWartosc] = {
        "rodzaj_darowizny": przed.rodzaj_darowizny,
        "data": None if przed.data is None else przed.data.isoformat(),
        "kwota_gr": przed.kwota_gr,
        "litry": przed.litry,
        "obdarowany": przed.obdarowany,
        "identyfikator_obdarowanego": przed.identyfikator_obdarowanego,
        "kraj": kraj,
        "obdarowany_wylaczony": _bit(
            przed.obdarowany_wylaczony if p.obdarowany_wylaczony is None else p.obdarowany_wylaczony
        ),
        "w_kosztach": _bit(przed.w_kosztach if p.w_kosztach is None else p.w_kosztach),
    }
    try:
        # Cofnięcie i nowy wpis idą razem, żeby darowizna nigdy nie była bez czynnego wpisu.
        with transakcja(k.conn):
            baza.cofnij_wpis(k.conn, p.id, _POWOD_UZUPELNIENIA, k.zegar.teraz())
            wpis_id = baza.wstaw_wpis(
                k.conn,
                {"rok": przed.rok, "osoba_id": przed.osoba_id, "rodzaj": "darowizna", **wartosci},
                k.zegar.teraz(),
            )
            dziennik.zapisz(
                k,
                "pit.darowizna_uzupelnij",
                TABELA,
                wpis_id,
                przed,
                baza.wczytaj_wpis(k.conn, wpis_id),
                powod=_POWOD_UZUPELNIENIA,
            )
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad
    return wpis_id


def darowizny_zalacznika(k: Kontekst, rok: int, wspolnik_id: str | None) -> tuple[DarowiznaZalacznika, ...]:
    """Czynne darowizny roku po numerze dla załącznika PIT/O. Kwotę krwi bierze z reguły, a kraju nie wymaga do liczenia."""
    _sprawdz_roku(rok)
    cechy, dzien = _cechy_roku(k, rok, wspolnik_id, None)
    wiersze = baza.wiersze_roku(k.conn, rok, usluga_osoby.osoba_wspolnika(k, wspolnik_id))
    darowizny = tuple(w for w in wiersze if w.rodzaj == "darowizna")
    # Reguła numeruje darowizny w kolejności podanej tu, więc `darowizna.<n>` pasuje do `enumerate` niżej.
    # Dochód wpływa tylko na limit sum, a kwota krwi liczy się przed tym limitem.
    wynik = policz(
        ODLICZENIA_OD_DOCHODU,
        DaneOdliczen(
            zwiazki=Decimal(0),
            internet=Decimal(0),
            internet_pierwszy_rok=None,
            darowizny=tuple(_darowizna(w) for w in darowizny),
            dochod=Decimal(0),
        ),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    return tuple(_zalacznik(nr, w, wynik) for nr, w in enumerate(darowizny))


def _zalacznik(nr: int, wpis: baza.WpisOdliczenia, wynik: Obliczenie) -> DarowiznaZalacznika:
    rodzaj = RodzajDarowizny[(wpis.rodzaj_darowizny or "").upper()]
    krew = rodzaj is RodzajDarowizny.KREW
    return DarowiznaZalacznika(
        id=wpis.id,
        rodzaj=rodzaj,
        obdarowany=wpis.obdarowany,
        identyfikator=wpis.identyfikator_obdarowanego,
        kraj=None if krew else _kraj(wpis.kraj, pole=f"darowizny.{nr}.kraj"),
        kwota=wynik.kwota(f"darowizna.{nr}").wartosc if krew else _kwota(wpis),
    )


def _zapisz(k: Kontekst, operacja: str, rok: int, osoba_id: int | None, wartosci: dict[str, SqlWartosc]) -> int:
    kolumny: dict[str, SqlWartosc] = {"rok": rok, "osoba_id": osoba_id, **wartosci}
    try:
        with transakcja(k.conn):
            wpis_id = baza.wstaw_wpis(k.conn, kolumny, k.zegar.teraz())
            dziennik.zapisz(k, operacja, TABELA, wpis_id, None, baza.wczytaj_wpis(k.conn, wpis_id))
            return wpis_id
    except sqlite3.IntegrityError as blad:
        # Wyzwalacz tabeli podaje odmowę jako `kod|zdanie`, np. drugi czynny wpis internetu za ten rok.
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _osoba_zapisu(k: Kontekst, rok: int, wspolnik_id: str | None) -> int | None:
    _sprawdz_wspolnika_spolki(k, rok, wspolnik_id)
    return usluga_osoby.osoba_wspolnika(k, wspolnik_id)


def _sprawdz_internet(
    k: Kontekst, rok: int, kwota: Decimal, pierwszy_rok: int, wspolnik_id: str | None
) -> None:
    # Zapis liczy regułę ulgi na internet, żeby odmowa przyszła przy wpisie, a nie dopiero przy zeznaniu.
    # Prawo do ulgi nie zależy od formy, więc przy dwóch formach bierze się cechy z ostatniego dnia roku.
    cechy, dzien = _cechy_zapisu(k, rok, wspolnik_id)
    policz(
        ODLICZENIA_OD_DOCHODU,
        DaneOdliczen(
            zwiazki=Decimal(0),
            internet=kwota,
            internet_pierwszy_rok=pierwszy_rok,
            darowizny=(),
            # Dochód wpływa tylko na limit darowizn, a ta kontrola nie liczy darowizn.
            dochod=Decimal(0),
        ),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def _cechy_roku(
    k: Kontekst, rok: int, wspolnik_id: str | None, wybrane: Opodatkowanie | None
) -> tuple[Cechy, date]:
    if wspolnik_id is not None:
        return _cechy_wspolnika(k, rok, wspolnik_id, wybrane)
    okresy = _okresy_roku(k, rok)
    formy = tuple(dict.fromkeys(o.cechy.opodatkowanie for o in okresy))
    if wybrane is not None:
        if wybrane not in formy:
            raise _dwie_formy()
        forma = wybrane
    elif len(formy) == 1:
        forma = formy[0]
    else:
        raise _dwie_formy()
    # Cechy bierze się z ostatniego dnia tej formy w roku, a tej formy może nie być na koniec roku.
    dzien = max(_koniec(o.okno.do, rok) for o in okresy if o.cechy.opodatkowanie is forma)
    return k.firma.na_dzien(dzien), dzien


def _cechy_zapisu(k: Kontekst, rok: int, wspolnik_id: str | None) -> tuple[Cechy, date]:
    if wspolnik_id is not None:
        return _cechy_wspolnika(k, rok, wspolnik_id, None)
    okresy = _okresy_roku(k, rok)
    dzien = max(_koniec(o.okno.do, rok) for o in okresy)
    return k.firma.na_dzien(dzien), dzien


def _cechy_wspolnika(
    k: Kontekst, rok: int, wspolnik_id: str, wybrane: Opodatkowanie | None
) -> tuple[Cechy, date]:
    wspolnik = next((w for w in k.firma.wspolnicy if w.id == wspolnik_id), None)
    poczatek, koniec = date(rok, 1, 1), date(rok, 12, 31)
    if wspolnik is None or wspolnik.okno.od > koniec or (wspolnik.okno.do is not None and wspolnik.okno.do < poczatek):
        raise Odmowa(
            "firma.brak_wspolnika",
            f"Brak wspólnika {wspolnik_id} w roku {rok}.",
            "Wybierz wspólnika, którego okres obejmuje ten rok.",
            pole="wspolnik_id",
        )
    if wybrane is not None and wybrane is not wspolnik.opodatkowanie:
        raise _dwie_formy()
    dzien = koniec if wspolnik.okno.do is None or wspolnik.okno.do > koniec else wspolnik.okno.do
    return k.firma.cechy_wspolnika(wspolnik_id, dzien), dzien


def _okresy_roku(k: Kontekst, rok: int) -> tuple[OkresCech, ...]:
    okresy = k.firma.podziel(Okres.rok(rok))
    if not okresy:
        raise Odmowa(
            "firma.brak_cech",
            f"Firma nie ma cech w roku {rok}.",
            "Uzupełnij okresy działalności firmy w tym roku.",
        )
    return okresy


def _sprawdz_wspolnika_spolki(k: Kontekst, rok: int, wspolnik_id: str | None) -> None:
    # Spółka cywilna nie płaci PIT, a odliczenia należą do wspólnika, więc bez wspólnika nie ma czego zapisać ani pokazać.
    if wspolnik_id is not None:
        return
    if any(o.cechy.forma is Forma.SPOLKA_CYWILNA for o in k.firma.podziel(Okres.rok(rok))):
        brak = brak_spolka(date(rok, 1, 1))
        raise Odmowa(brak.kod, brak.komunikat, brak.co_dalej, pole="wspolnik", przepisy=brak.przepisy)


def _dwie_formy() -> Odmowa:
    return Odmowa(
        "pit.odliczenie_wybierz_zeznanie",
        "W roku były dwie formy opodatkowania.",
        "Wskaż zeznanie, w którym odliczasz wydatek.",
        pole="opodatkowanie",
    )


def _koniec(do: date | None, rok: int) -> date:
    return date(rok, 12, 31) if do is None else do


def _sprawdz_roku(rok: int) -> None:
    if not 1900 <= rok <= 9999:
        raise Odmowa(
            "pit.odliczenie_rok_zly",
            "Rok ma cztery cyfry, np. 2026.",
            "Wpisz rok zeznania.",
            pole="rok",
        )


def _sprawdz_nieujemna(kwota: Decimal, pole: str) -> None:
    if kwota < 0:
        raise Odmowa("pit.kwota_ujemna", "Kwota nie może być ujemna.", "Wpisz kwotę z dokumentu.", pole=pole)


def _litry_tekst(litry: Decimal | None) -> str:
    # Litry zapisuje się najwyżej z 6 miejscami po przecinku. Zero i liczba ujemna to brak ilości.
    if litry is None or litry <= 0 or litry.normalize().as_tuple().exponent < -6:
        raise Odmowa(
            "pit.darowizna_brak_ilosci",
            "Ilość krwi jest brakująca albo zła.",
            "Podaj litry większe od zera, z najwyżej 6 miejscami po przecinku.",
            pole="litry",
        )
    return format(litry.normalize(), "f")


def _kraj(kraj: str | None, pole: str = "kraj") -> str:
    # Kraj jest wymagany przy każdej darowiźnie poza krwią i ma być dwiema wielkimi literami.
    wartosc = (kraj or "").strip()
    if len(wartosc) != 2 or not wartosc.isascii() or not wartosc.isalpha() or not wartosc.isupper():
        raise _brak_kraju(pole)
    return wartosc


def _brak_kraju(pole: str) -> Odmowa:
    return Odmowa(
        "pit.darowizna_brak_kraju",
        "Brakuje kraju obdarowanego.",
        "Podaj kraj obdarowanego, np. PL.",
        pole=pole,
    )


def _tekst(wartosc: str | None) -> str | None:
    # Puste pole to NULL, nigdy pusty napis, bo pusty napis wyglądałby jak wpisana wartość.
    if wartosc is None or not wartosc.strip():
        return None
    return wartosc.strip()


def _bit(wartosc: bool | None) -> int | None:
    # Brak odpowiedzi zostaje NULL, a nie „nie”, bo reguła wymaga odpowiedzi od podatnika.
    return None if wartosc is None else int(wartosc)


def _kwota(wpis: baza.WpisOdliczenia) -> Decimal:
    # Tabela nie dopuszcza kwoty pustej przy tym rodzaju wpisu, więc brak kwoty to błąd danych, nie zero.
    if wpis.kwota_gr is None:
        raise ValueError(f"Wpis odliczenia {wpis.id} nie ma kwoty, a tabela tego nie dopuszcza.")
    return z_groszy(wpis.kwota_gr)


def _suma(wiersze: tuple[baza.WpisOdliczenia, ...], rodzaj: str) -> Decimal:
    return sum((_kwota(w) for w in wiersze if w.rodzaj == rodzaj), Decimal(0))


def _dane_odliczen(wiersze: tuple[baza.WpisOdliczenia, ...], dochod: Decimal) -> DaneOdliczen:
    internet = tuple(w for w in wiersze if w.rodzaj == "internet")
    return DaneOdliczen(
        zwiazki=_suma(wiersze, "zwiazki"),
        internet=_suma(wiersze, "internet"),
        internet_pierwszy_rok=internet[0].rok_pierwszego if internet else None,
        darowizny=tuple(_darowizna(w) for w in wiersze if w.rodzaj == "darowizna"),
        dochod=dochod,
    )


def _darowizna(wpis: baza.WpisOdliczenia) -> DarowiznaRoku:
    if wpis.rodzaj_darowizny is None:
        raise ValueError(f"Darowizna {wpis.id} nie ma rodzaju, a tabela tego nie dopuszcza.")
    return DarowiznaRoku(
        rodzaj=RodzajDarowizny[wpis.rodzaj_darowizny.upper()],
        kwota=None if wpis.kwota_gr is None else z_groszy(wpis.kwota_gr),
        litry=None if wpis.litry is None else Decimal(wpis.litry),
        obdarowany_wylaczony=wpis.obdarowany_wylaczony,
        w_kosztach=wpis.w_kosztach,
    )


def _dane_rehabilitacji(wiersze: tuple[baza.WpisOdliczenia, ...]) -> DaneRehabilitacji:
    return DaneRehabilitacji(wydatki=tuple(_wydatek(w) for w in wiersze if w.rodzaj == "rehabilitacja"))


def _wydatek(wpis: baza.WpisOdliczenia) -> WydatekRehabilitacyjny:
    if wpis.rodzaj_rehabilitacji is None or wpis.dofinansowanie_gr is None:
        raise ValueError(f"Wydatek {wpis.id} nie ma rodzaju albo dofinansowania, a tabela tego nie dopuszcza.")
    # Miesiąc bierze się z daty tylko przy lekach, bo próg 100 zł liczy się co miesiąc.
    miesiac = wpis.data.month if wpis.rodzaj_rehabilitacji == "leki" and wpis.data is not None else None
    return WydatekRehabilitacyjny(
        rodzaj=RodzajRehabilitacji[wpis.rodzaj_rehabilitacji.upper()],
        kwota=_kwota(wpis),
        dofinansowanie=z_groszy(wpis.dofinansowanie_gr),
        miesiac=miesiac,
        orzeczenie=wpis.orzeczenie,
        dochod_osoby_w_limicie=wpis.dochod_osoby_w_limicie,
    )


def _wiersz_listy(wpis: baza.WpisOdliczenia) -> WierszOdliczenia:
    return WierszOdliczenia(
        id=wpis.id,
        data=wpis.data,
        rodzaj=wpis.rodzaj,
        opis=_opis(wpis),
        kwota=None if wpis.kwota_gr is None else z_groszy(wpis.kwota_gr),
        litry=None if wpis.litry is None else Decimal(wpis.litry),
    )


def _opis(wpis: baza.WpisOdliczenia) -> str:
    if wpis.rodzaj == "ikze":
        return "Wpłata na IKZE"
    if wpis.rodzaj == "zwiazki":
        return "Składki na związki zawodowe"
    if wpis.rodzaj == "internet":
        return f"Internet, pierwszy rok ulgi {wpis.rok_pierwszego}"
    if wpis.rodzaj == "darowizna" and wpis.rodzaj_darowizny is not None:
        return f"Darowizna: {_OPISY_DAROWIZN[wpis.rodzaj_darowizny]}"
    if wpis.rodzaj == "rehabilitacja" and wpis.rodzaj_rehabilitacji is not None:
        return f"Rehabilitacja: {_OPISY_REHABILITACJI[wpis.rodzaj_rehabilitacji]}"
    raise ValueError(f"Wpis odliczenia {wpis.id} ma rodzaj {wpis.rodzaj}, którego tabela nie dopuszcza.")
