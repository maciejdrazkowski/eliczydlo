"""Usługa zarządu spółki z o.o.: członkowie i mandaty, dane na pismach, badanie na żądanie i dane siedziby.

Zapisy idą w transakcji razem z dziennikiem. Odczyty nic nie zapisują.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import baza_zarzad as baza
from eliczydlo.moduly.rdzen import baza_zawiazanie
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_firma import PokazFirme
from eliczydlo.moduly.rdzen.dane_spolka import WynikRejestru
from eliczydlo.moduly.rdzen.dane_zarzad import (
    CzlonekZarzadu,
    DaneBadania,
    DaneMandatu,
    DanePisma,
    KoniecMandatu,
    ListaZarzadu,
    PokazDanePisma,
    PokazZarzad,
    RokObrotowy,
    SprawdzBadanie,
    WierszCzlonka,
    WycofajCzlonka,
    ZakonczMandat,
    ZapiszCzlonka,
    ZapiszDaneSpolki,
)
from eliczydlo.moduly.rdzen.dane_zlozenia import FormaUmowy, RodzajZdarzenia
from eliczydlo.moduly.rdzen.reguly_zarzad import KOD_BRAK_LAT, OD, W_BADANIE, W_DANE_NA_PISMACH, W_MANDAT
from eliczydlo.moduly.rdzen.usluga_firma import firma_pokaz
from eliczydlo.moduly.rdzen.usluga_kapital import kapital_zakladowy, umowa_z_wzorca
from eliczydlo.moduly.rdzen.usluga_osoby import osoba
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.okno import na_dzien, zmien_od
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

_UWAGA_KRS = "Po zmianie zarządu zgłoś ją do KRS i CRBR."


def zarzad_na_dzien(k: Kontekst, dzien: date) -> tuple[CzlonekZarzadu, ...]:
    wynik: list[CzlonekZarzadu] = []
    for wiersz in baza.czynni(k.conn):
        # Członek, którego mandat skończył się przed dniem, nie wchodzi do liczenia reguły.
        if wiersz.powolano > dzien or (wiersz.koniec is not None and wiersz.koniec < dzien):
            continue
        pozycja = _pozycja(k, wiersz)
        if pozycja.mandat_do is None or pozycja.mandat_do >= dzien:
            wynik.append(pozycja)
    return tuple(wynik)


def zarzad(k: Kontekst, p: PokazZarzad) -> ListaZarzadu:
    return ListaZarzadu(wiersze=zarzad_na_dzien(k, p.dzien), uwagi=(_UWAGA_KRS,))


def zapisz_czlonka(k: Kontekst, p: ZapiszCzlonka) -> CzlonekZarzadu:
    if p.osoba_id is not None:
        osoba(k, p.osoba_id)
    _licz_mandat(
        k,
        DaneMandatu(
            powolano=p.powolano,
            kadencja_lat=p.kadencja_lat,
            lata=_lata(k),
            umowa_do=p.umowa_do,
            ostatni_rok_do=p.ostatni_rok_do,
            wspolna_od=p.wspolna_od,
            koniec=None,
            powod=None,
        ),
    )
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.czlonek_zapisz")
        zarzad_id = baza.wstaw(k.conn, k.zegar.teraz(), p)
        dziennik.zapisz(k, "rdzen.czlonek_zapisz", "czlonek_zarzadu", zarzad_id, None, p)
    return _pozycja(k, _czynny(k, zarzad_id))


def zakoncz_mandat(k: Kontekst, p: ZakonczMandat) -> CzlonekZarzadu:
    przed = _czynny(k, p.id)
    _licz_mandat(k, _dane_z_wiersza(k, przed, koniec=p.dzien, powod=p.powod))
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.mandat_zakoncz")
        baza.zakoncz(k.conn, p.id, p.dzien, p.powod)
        dziennik.zapisz(k, "rdzen.mandat_zakoncz", "czlonek_zarzadu", p.id, przed, p)
    return _pozycja(k, _czynny(k, p.id))


def wycofaj_czlonka(k: Kontekst, p: WycofajCzlonka) -> CzlonekZarzadu:
    przed = _czynny(k, p.id)
    pozycja = _pozycja(k, przed)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.czlonek_wycofaj")
        baza.wycofaj(k.conn, k.zegar.teraz(), p.id)
        dziennik.zapisz(k, "rdzen.czlonek_wycofaj", "czlonek_zarzadu", p.id, przed, None, powod=p.powod)
    return pozycja


def zapisz_dane_spolki(k: Kontekst, p: ZapiszDaneSpolki) -> int:
    przed = na_dzien(k.conn, "dane_spolki", p.od)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.dane_spolki_zapisz")
        okno_id = zmien_od(
            k.conn,
            "dane_spolki",
            p.od,
            {
                "siedziba": p.siedziba,
                "sad": p.sad,
                "wklady_niewniesione": int(p.wklady_niewniesione),
                "grupa_spolek": p.grupa_spolek,
            },
            teraz=k.zegar.teraz(),
        )
        dziennik.zapisz(
            k,
            "rdzen.dane_spolki_zapisz",
            "dane_spolki",
            okno_id,
            None if przed is None else _dane_okna(przed),
            p,
        )
    return okno_id


def dane_pisma(k: Kontekst, p: PokazDanePisma) -> WynikRejestru:
    spolka = _dane_spolki(k, p.dzien)
    karta = firma_pokaz(k, PokazFirme(dzien=p.dzien))
    wpisana = any(z.data <= p.dzien for z in usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.WPIS_KRS))
    dane = DanePisma(
        firma=karta.firma.nazwa,
        w_organizacji=not wpisana,
        siedziba=str(spolka["siedziba"]),
        adres=karta.adres,
        sad=spolka["sad"],
        krs=karta.firma.krs,
        nip=karta.firma.nip,
        kapital=_kapital_na_pismo(k, p.dzien),
        wklady_niewniesione=_wklady_niewniesione(k, p.dzien, spolka),
        umowa_z_wzorca=umowa_z_wzorca(k),
        grupa_spolek=spolka["grupa_spolek"],
    )
    obliczenie = policz(W_DANE_NA_PISMACH, dane, cechy=k.firma.na_dzien(p.dzien), na_dzien=p.dzien, przepisy=k.przepisy)
    braki = str(obliczenie.ustalenie("braki").wartosc)
    zdanie = f"Na piśmie: {dane.firma}, {dane.siedziba}."
    if braki != "brak":
        zdanie = f"{zdanie} Brakuje: {braki}."
    return WynikRejestru(obliczenie=obliczenie, zdanie=zdanie)


def badanie_na_zadanie(k: Kontekst, p: SprawdzBadanie) -> WynikRejestru:
    kapital = kapital_zakladowy(k, p.dzien)
    obliczenie = policz(
        W_BADANIE,
        DaneBadania(nominal_zadajacych=p.nominal_zadajacych, kapital=kapital),
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
    if _bool_ustalenia(obliczenie, "moga_zadac"):
        zdanie = "Wspólnicy mogą żądać badania."
    else:
        zdanie = "Wspólnicy nie mogą żądać badania, bo ich udziały nie sięgają progu."
    return WynikRejestru(obliczenie=obliczenie, zdanie=zdanie)


def _pozycja(k: Kontekst, w: WierszCzlonka) -> CzlonekZarzadu:
    try:
        obliczenie = _licz_mandat(k, _dane_z_wiersza(k, w, koniec=w.koniec, powod=w.powod_konca))
    except Odmowa as odmowa:
        # Brak lat nie przerywa listy: członek zostaje z komunikatem, a bez daty końca nie reprezentuje.
        if odmowa.kod != KOD_BRAK_LAT:
            raise
        return _czlonek(w, mandat_do=None, reprezentuje=False, uwaga=odmowa.komunikat)
    mandat_do = None if _bool_ustalenia(obliczenie, "trwa") else _data_ustalenia(obliczenie, "mandat_do")
    return _czlonek(w, mandat_do=mandat_do, reprezentuje=True, uwaga=None)


def _czlonek(
    w: WierszCzlonka, *, mandat_do: date | None, reprezentuje: bool, uwaga: str | None
) -> CzlonekZarzadu:
    return CzlonekZarzadu(
        id=w.id,
        imie=w.imie,
        nazwisko=w.nazwisko,
        funkcja=w.funkcja,
        osoba_id=w.osoba_id,
        powolano=w.powolano,
        mandat_do=mandat_do,
        reprezentuje=reprezentuje,
        uwaga=uwaga,
    )


def _dane_z_wiersza(
    k: Kontekst, w: WierszCzlonka, *, koniec: date | None, powod: KoniecMandatu | None
) -> DaneMandatu:
    return DaneMandatu(
        powolano=w.powolano,
        kadencja_lat=w.kadencja_lat,
        lata=_lata(k),
        umowa_do=w.umowa_do,
        ostatni_rok_do=w.ostatni_rok_do,
        wspolna_od=w.wspolna_od,
        koniec=koniec,
        powod=powod,
    )


def _licz_mandat(k: Kontekst, d: DaneMandatu) -> Obliczenie:
    na = max(d.powolano, OD)
    return policz(W_MANDAT, d, cechy=k.firma.na_dzien(na), na_dzien=na, przepisy=k.przepisy)


def _lata(k: Kontekst) -> tuple[RokObrotowy, ...]:
    # Import wewnątrz funkcji, bo księgi wołają rdzen i import na poziomie modułu zrobiłby pętlę.
    from eliczydlo.moduly.ksiegi.usluga import okresy_obrotowe

    zatwierdzone: dict[date, date] = {
        z.bilans: z.data
        for z in usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UCHWALA_ZATWIERDZENIA)
        if z.bilans is not None
    }
    return tuple(
        RokObrotowy(od=o.okres.od, do=o.okres.do, zatwierdzono=zatwierdzone.get(o.okres.do))
        for o in okresy_obrotowe(k)
    )


def _data_ustalenia(obliczenie: Obliczenie, klucz: str) -> date:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą, to błąd programu.")
    return wartosc


def _bool_ustalenia(obliczenie: Obliczenie, klucz: str) -> bool:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest prawdą albo fałszem, to błąd programu.")
    return wartosc


def _czynny(k: Kontekst, zarzad_id: int) -> WierszCzlonka:
    wiersz = baza.czynny(k.conn, zarzad_id)
    if wiersz is None:
        raise Odmowa(
            "rdzen.czlonka_nie_ma",
            "Nie ma czynnego członka zarządu o tym numerze.",
            "Wybierz osobę z listy.",
            pole="id",
        )
    return wiersz


def _dane_spolki(k: Kontekst, dzien: date) -> sqlite3.Row:
    okno = na_dzien(k.conn, "dane_spolki", dzien)
    if okno is None:
        raise Odmowa(
            "rdzen.brak_danych_spolki",
            "Nie ma zapisanej siedziby spółki.",
            "Uzupełnij dane spółki.",
        )
    return okno


def _dane_okna(okno: sqlite3.Row) -> ZapiszDaneSpolki:
    return ZapiszDaneSpolki(
        od=date.fromisoformat(okno["od"]),
        siedziba=str(okno["siedziba"]),
        sad=okno["sad"],
        wklady_niewniesione=bool(okno["wklady_niewniesione"]),
        grupa_spolek=okno["grupa_spolek"],
    )


def _kapital_na_pismo(k: Kontekst, dzien: date) -> Decimal | None:
    try:
        return kapital_zakladowy(k, dzien)
    except Odmowa as odmowa:
        # Brak kapitału nie jest odmową pisma, bo pismo wymienia go jako brak.
        if odmowa.kod != "rdzen.brak_kapitalu":
            raise
        return None


def _wklady_niewniesione(k: Kontekst, dzien: date, spolka: sqlite3.Row) -> bool:
    umowy = usluga_zlozenia.zdarzenia(k, RodzajZdarzenia.UMOWA_SPOLKI)
    wiersz = None if not umowy else baza_zawiazanie.czynne_zawiazanie(k.conn, umowy[-1].id)
    if not umowy or wiersz is None:
        return bool(spolka["wklady_niewniesione"])
    forma = umowy[-1].forma
    return forma is FormaUmowy.S24 and (wiersz.wklady_wniesione is None or wiersz.wklady_wniesione > dzien)


@contextmanager
def _zapis(k: Kontekst) -> Iterator[None]:
    """Transakcja zapisu. Odmowa wyzwalacza bazy wraca jako `Odmowa`."""
    try:
        with transakcja(k.conn):
            yield
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad
