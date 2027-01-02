"""Usługa reguł nabywcy ryczałtu: zapis, zmiana, usunięcie i odczyt reguł.

Zapis, zmiana i usunięcie idą w jednej transakcji i zostają w dzienniku. Reguła nie rusza wpisów, które już są
w ewidencji, bo one zapisały się z regułą sprzed zmiany.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import replace

from eliczydlo.moduly.ryczalt import baza_reguly
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_reguly import (
    ListaRegul,
    PokazReguly,
    RegulaPrzychodu,
    UsunRegule,
    ZapiszRegule,
    ZmienRegule,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

OPERACJA_ZAPISU = "ryczalt.regula_zapisz"
OPERACJA_ZMIANY = "ryczalt.regula_zmien"
OPERACJA_USUNIECIA = "ryczalt.regula_usun"

KODY_ODMOW_REGUL: tuple[str, ...] = (
    "ryczalt.numer_nabywcy",
    "ryczalt.regula_juz_jest",
    "ryczalt.brak_reguly",
)

_UWAGA_WPISOW = "Zmiana i usunięcie reguły nie ruszają wpisów, które już są w ewidencji."
_KRAJ = re.compile(r"[A-Z]{2}")
_NIP_PL = re.compile(r"[0-9]{10}")


def zapisz_regule(k: Kontekst, p: ZapiszRegule) -> RegulaPrzychodu:
    """Zapisuje regułę nabywcy. Wycofana reguła tego nabywcy wraca w tym samym wierszu, z nowymi danymi."""
    with transakcja(k.conn):
        kraj, numer = _nabywca(p.nabywca_kraj, p.nabywca_numer)
        _sprawdz_punkt(p.zrodlo, p.punkt, p.powiazany)
        stara = _wczytana(k.conn, kraj, numer)
        if stara is not None and stara.czynna:
            raise Odmowa(
                "ryczalt.regula_juz_jest",
                "Ten nabywca ma już stałą regułę.",
                "Zmień ją na liście reguł.",
                pole="nabywca_numer",
            )
        if stara is None:
            regula_id = baza_reguly.dodaj(
                k.conn,
                {"nabywca_kraj": kraj, "nabywca_numer": numer, **_dane(p.zrodlo, p.punkt, p.powiazany)},
                k.zegar.teraz(),
            )
        else:
            regula_id = stara.id
            baza_reguly.ustaw(k.conn, regula_id, {**_dane(p.zrodlo, p.punkt, p.powiazany), "wycofano": None})
        nowa = RegulaPrzychodu(
            id=regula_id,
            nabywca_kraj=kraj,
            nabywca_numer=numer,
            zrodlo=p.zrodlo,
            punkt=p.punkt,
            powiazany=p.powiazany,
            czynna=True,
        )
        przed = None if stara is None else _zapis(stara)
        dziennik.zapisz(k, OPERACJA_ZAPISU, baza_reguly.TABELA, regula_id, przed, _zapis(nowa))
        return nowa


def zmien_regule(k: Kontekst, p: ZmienRegule) -> RegulaPrzychodu:
    with transakcja(k.conn):
        stara = _czynna(k.conn, p.regula_id)
        _sprawdz_punkt(p.zrodlo, p.punkt, p.powiazany)
        baza_reguly.ustaw(k.conn, p.regula_id, _dane(p.zrodlo, p.punkt, p.powiazany))
        nowa = replace(stara, zrodlo=p.zrodlo, punkt=p.punkt, powiazany=p.powiazany)
        dziennik.zapisz(k, OPERACJA_ZMIANY, baza_reguly.TABELA, p.regula_id, _zapis(stara), _zapis(nowa))
        return nowa


def usun_regule(k: Kontekst, p: UsunRegule) -> RegulaPrzychodu:
    with transakcja(k.conn):
        stara = _czynna(k.conn, p.regula_id)
        baza_reguly.ustaw(k.conn, p.regula_id, {"wycofano": chwila_utc(k.zegar.teraz())})
        nowa = replace(stara, czynna=False)
        dziennik.zapisz(k, OPERACJA_USUNIECIA, baza_reguly.TABELA, p.regula_id, _zapis(stara), _zapis(nowa))
        return nowa


def pokaz_reguly(k: Kontekst, p: PokazReguly) -> ListaRegul:
    wiersze = tuple(_regula(w) for w in baza_reguly.lista(k.conn, p.wycofane))
    return ListaRegul(wiersze=wiersze, uwagi=(_UWAGA_WPISOW,) if wiersze else ())


def regula_nabywcy(k: Kontekst, kraj: str, numer: str) -> RegulaPrzychodu | None:
    """Czynna reguła nabywcy albo `None`. Kraj i numer przechodzą tę samą kontrolę co przy zapisie."""
    nabywca_kraj, nabywca_numer = _nabywca(kraj, numer)
    regula = _wczytana(k.conn, nabywca_kraj, nabywca_numer)
    return regula if regula is not None and regula.czynna else None


def _nabywca(kraj: str, numer: str) -> tuple[str, str]:
    # Numer wpisany z kreskami, spacjami albo z przedrostkiem kraju zapisuje się w postaci samych cyfr i liter.
    czysty = re.sub(r"[\s-]", "", numer)
    if czysty.startswith(kraj):
        czysty = czysty[len(kraj) :]
    if _KRAJ.fullmatch(kraj) is None or not czysty or (kraj == "PL" and _NIP_PL.fullmatch(czysty) is None):
        raise Odmowa(
            "ryczalt.numer_nabywcy",
            "Kraj albo numer nabywcy jest niepoprawny.",
            "Podaj dwie litery kraju i numer; polski NIP ma 10 cyfr.",
            pole="nabywca_numer",
        )
    return kraj, czysty


def _sprawdz_punkt(zrodlo: ZrodloPrzychodu, punkt: Punkt, powiazany: bool | None) -> None:
    # Odpowiedź o powiązaniu przy punkcie 4 wraca przy fakturze od 2027 r., więc reguła jej nie wymaga.
    if punkt is Punkt.ZBYCIE_PRAW:
        raise Odmowa(
            "ryczalt.zbycie_osobno",
            "Sprzedaż składnika majątku zapisuje się osobno.",
            "Użyj operacji „Sprzedaż składnika majątku”.",
            pole="punkt",
        )
    if punkt is Punkt.P8:
        raise Odmowa(
            "ryczalt.punkt8_poza_ewidencja",
            "Sprzedaż przetworzonych produktów rolnych ma osobną ewidencję.",
            "Zapisz ją w ewidencji sprzedaży produktów, poza ewidencją firmy.",
            pole="punkt",
        )
    if punkt is Punkt.P1B and powiazany is not True:
        raise Odmowa(
            "ryczalt.powiazanie_sprzeczne",
            "Punkt 1b dotyczy tylko umów z podmiotem powiązanym.",
            "Zmień punkt albo zaznacz podmiot powiązany.",
            pole="powiazany",
        )
    if zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY and punkt not in (Punkt.P4, Punkt.P1B):
        raise Odmowa(
            "ryczalt.najem_zly_punkt",
            "Najem prywatny rozlicza się tylko w punkcie 4 albo 1b.",
            "Zmień punkt albo źródło przychodu.",
            pole="punkt",
        )


def _czynna(conn: sqlite3.Connection, regula_id: int) -> RegulaPrzychodu:
    wiersz = baza_reguly.wczytaj_po_id(conn, regula_id)
    regula = None if wiersz is None else _regula(wiersz)
    if regula is None or not regula.czynna:
        raise Odmowa("ryczalt.brak_reguly", "Nie ma takiej czynnej reguły.", "Odśwież listę reguł.", pole="regula_id")
    return regula


def _wczytana(conn: sqlite3.Connection, kraj: str, numer: str) -> RegulaPrzychodu | None:
    wiersz = baza_reguly.wczytaj(conn, kraj, numer)
    return None if wiersz is None else _regula(wiersz)


def _regula(w: baza_reguly.Wiersz) -> RegulaPrzychodu:
    regula_id, kraj, numer, zrodlo, punkt, powiazany, wycofano = w
    return RegulaPrzychodu(
        id=regula_id,
        nabywca_kraj=kraj,
        nabywca_numer=numer,
        zrodlo=ZrodloPrzychodu(zrodlo),
        punkt=Punkt(punkt),
        powiazany=None if powiazany is None else powiazany == 1,
        czynna=wycofano is None,
    )


def _dane(zrodlo: ZrodloPrzychodu, punkt: Punkt, powiazany: bool | None) -> dict[str, SqlWartosc]:
    return {
        "zrodlo": zrodlo.value,
        "punkt": punkt.value,
        "podmiot_powiazany": None if powiazany is None else int(powiazany),
    }


def _zapis(r: RegulaPrzychodu) -> dict[str, str | bool | None]:
    # Ślad dziennika: wartości w postaci, którą da się zapisać w JSON.
    return {
        "nabywca_kraj": r.nabywca_kraj,
        "nabywca_numer": r.nabywca_numer,
        "zrodlo": r.zrodlo.value,
        "punkt": r.punkt.value,
        "powiazany": r.powiazany,
        "czynna": r.czynna,
    }
