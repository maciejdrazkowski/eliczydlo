"""Usługa zdarzeń podmiotu, złożeń i deklaracji.

Każdy zapis otwiera transakcję, sprawdza dane, zapisuje przez `baza_zlozenia` i dopisuje wpis do dziennika
w tej samej transakcji. Odczyty nic nie zapisują. Cofnięcie zdarzenia i złożenia to osobny wiersz z `cofa_id`.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from typing import assert_never

from eliczydlo.moduly.rdzen import baza_zawiazanie, baza_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    COFA_WLASCICIEL,
    NAZWY_ZDARZEN,
    ROKIEM_ZLOZENIA,
    ZALEZNE,
    CofnijZdarzenie,
    Deklaracja,
    FormaUmowy,
    ListaZdarzen,
    ListaZlozen,
    NoweZdarzenie,
    NoweZlozenie,
    PodgladCofnieciaZdarzenia,
    PokazZdarzenia,
    PokazZlozenia,
    KanalZlozenia,
    RodzajZdarzenia,
    WierszZdarzenia,
    WydanieDeklaracji,
    ZmienStatusZlozenia,
    Zdarzenie,
    Zlozenie,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.obliczenie import zapisz_obliczenie
from eliczydlo.silnik.baza.plik import zapisz_plik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zegar import WARSZAWA

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.zdarzenie_brak_danych",
    "rdzen.zdarzenie_zbedne_dane",
    "rdzen.zdarzenia_nie_ma",
    "rdzen.zdarzenie_ma_nastepne",
    "rdzen.zdarzenie_z_zapisu",
    "rdzen.umowa_ma_zawiazanie",
    "rdzen.korekta_bez_powodu",
    "rdzen.zlozenia_nie_ma",
    "rdzen.zlozenie_okres",
    "rdzen.deklaracji_nie_ma",
    "rdzen.powod_pusty",
)

# Typ pliku deklaracji. Wszystkie wzory, które program wydaje urzędom, są XML.
TYP_PLIKU_DEKLARACJI = "application/xml"
ZAPIS_RAZEM_Z_INNYM = "To zdarzenie powstało razem z innym zapisem."
ZAWIAZANIE_ZAPISANE = "Do tej umowy są zapisane dane zawiązania."
_POWOD_ZMIANY_STATUSU = "Zmiana statusu"

_ROK = re.compile(r"[0-9]{4}")
_MIESIAC = re.compile(r"[0-9]{4}-[0-9]{2}")
_DZIEN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_RODZAJ_Z_ID = re.compile(r"[a-z_]+:[0-9]+")


def zapisz_zdarzenie(k: Kontekst, z: NoweZdarzenie) -> int:
    _sprawdz_zdarzenie(z)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zapisz_zdarzenie")
        zdarzenie_id = baza_zlozenia.wstaw_zdarzenie(k.conn, k.zegar.teraz(), z)
        dziennik.zapisz(
            k,
            "rdzen.zapisz_zdarzenie",
            "zdarzenie_podmiotu",
            zdarzenie_id,
            None,
            Zdarzenie(zdarzenie_id, z.rodzaj, z.data, z.forma, z.kapital, z.udzial, z.oplaty, z.bilans),
        )
    return zdarzenie_id


def zdarzenia(k: Kontekst, rodzaj: RodzajZdarzenia) -> tuple[Zdarzenie, ...]:
    return tuple(z for z in baza_zlozenia.zdarzenia_czynne(k.conn) if z.rodzaj is rodzaj)


def zdarzenie(k: Kontekst, zdarzenie_id: int) -> Zdarzenie:
    wynik = baza_zlozenia.zdarzenie_czynne(k.conn, zdarzenie_id)
    if wynik is None:
        raise Odmowa(
            kod="rdzen.zdarzenia_nie_ma",
            komunikat="Nie ma czynnego zdarzenia o tym numerze.",
            co_dalej="Wybierz je z listy.",
            pole="zdarzenie_id",
        )
    return wynik


def zdarzenie_do_wycofania(k: Kontekst, zdarzenie_id: int) -> Zdarzenie:
    """Zdarzenie, które wolno wycofać z poziomu zdarzeń firmy.

    Zapisane razem z innym zapisem cofa tylko ten zapis. Umowy z zapisanym zawiązaniem nie cofa się, dopóki zawiązanie
    nie jest wycofane, bo dane zawiązania zostałyby bez umowy.
    """
    wynik = zdarzenie(k, zdarzenie_id)
    if powstalo_razem_z_zapisem(wynik):
        raise Odmowa(
            kod="rdzen.zdarzenie_z_zapisu",
            komunikat=ZAPIS_RAZEM_Z_INNYM,
            co_dalej=co_dalej_wlasciciela(wynik),
            pole="zdarzenie_id",
        )
    if _ma_zawiazanie(k.conn, wynik):
        raise Odmowa(
            kod="rdzen.umowa_ma_zawiazanie",
            komunikat=ZAWIAZANIE_ZAPISANE,
            co_dalej="Najpierw wycofaj dane zawiązania.",
            pole="zdarzenie_id",
        )
    return wynik


def powstalo_razem_z_zapisem(z: Zdarzenie) -> bool:
    # Zmiana KRS dotyczy właściciela tylko wtedy, gdy zmieniła kapitał. Bez kapitału jest zwykłym zdarzeniem.
    if z.rodzaj is RodzajZdarzenia.ZMIANA_KRS:
        return z.kapital is not None
    return z.rodzaj in COFA_WLASCICIEL


def co_dalej_wlasciciela(z: Zdarzenie) -> str:
    return COFA_WLASCICIEL[z.rodzaj]


def cofnij_zdarzenie(k: Kontekst, zdarzenie_id: int, powod: str) -> None:
    _sprawdz_powod(powod)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.cofnij_zdarzenie")
        z = zdarzenie(k, zdarzenie_id)
        nastepne = _nastepne(baza_zlozenia.zdarzenia_czynne(k.conn), z)
        if nastepne is not None:
            raise _odmowa_nastepne(nastepne)
        cofniecie_id = baza_zlozenia.cofnij_zdarzenie(k.conn, k.zegar.teraz(), zdarzenie_id, powod)
        dziennik.zapisz(k, "rdzen.cofnij_zdarzenie", "zdarzenie_podmiotu", cofniecie_id, z, None, powod=powod)


def podglad_cofniecia_zdarzenia(k: Kontekst, polecenie: CofnijZdarzenie) -> PodgladCofnieciaZdarzenia:
    _sprawdz_powod(polecenie.powod)
    z = zdarzenie(k, polecenie.zdarzenie_id)
    nastepne = _nastepne(baza_zlozenia.zdarzenia_czynne(k.conn), z)
    if nastepne is not None:
        raise _odmowa_nastepne(nastepne)
    return PodgladCofnieciaZdarzenia(
        skutki=("Zdarzenie zostanie cofnięte, a jego zapis zostaje w dzienniku.",),
        nazwa=NAZWY_ZDARZEN[z.rodzaj],
        data=z.data,
    )


def lista_zdarzen(k: Kontekst, polecenie: PokazZdarzenia) -> ListaZdarzen:
    czynne = baza_zlozenia.zdarzenia_czynne(k.conn)
    wiersze: list[WierszZdarzenia] = []
    for z in czynne:
        powod = _powod_blokady(k.conn, czynne, z)
        wiersze.append(
            WierszZdarzenia(
                id=z.id,
                rodzaj=z.rodzaj,
                nazwa=NAZWY_ZDARZEN[z.rodzaj],
                data=z.data,
                wolno_wycofac=powod == "",
                powod_blokady=powod,
            )
        )
    return ListaZdarzen(wiersze=tuple(wiersze), uwagi=())


def zapisz_zlozenie(k: Kontekst, z: NoweZlozenie) -> int:
    _sprawdz_okres(z.rodzaj, z.okres)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zapisz_zlozenie")
        zlozenie_id = baza_zlozenia.wstaw_zlozenie(k.conn, k.zegar.teraz(), z)
        dziennik.zapisz(k, "rdzen.zapisz_zlozenie", "zlozenie", zlozenie_id, None, _jako_zlozenie(zlozenie_id, z))
    return zlozenie_id


def zlozenia(k: Kontekst, kanal: KanalZlozenia, rodzaj: str, okres: str | None) -> tuple[Zlozenie, ...]:
    # Odrzucone złożenia zostają w wyniku, bo tylko wołający wie, czy je pokazać.
    return tuple(
        z
        for z in baza_zlozenia.zlozenia_czynne(k.conn)
        if z.kanal is kanal and z.rodzaj == rodzaj and (okres is None or z.okres == okres)
    )


def zlozenie(k: Kontekst, zlozenie_id: int) -> Zlozenie:
    wynik = baza_zlozenia.zlozenie_czynne(k.conn, zlozenie_id)
    if wynik is None:
        raise Odmowa(
            kod="rdzen.zlozenia_nie_ma",
            komunikat="Nie ma czynnego złożenia o tym numerze.",
            co_dalej="Wybierz je z listy.",
            pole="zlozenie_id",
        )
    return wynik


def lista_zlozen(k: Kontekst, polecenie: PokazZlozenia) -> ListaZlozen:
    wiersze = tuple(
        z for z in baza_zlozenia.zlozenia_czynne(k.conn) if z.zlozono.astimezone(WARSZAWA).year == polecenie.rok
    )
    return ListaZlozen(wiersze=wiersze, uwagi=())


def cofnij_zlozenie(k: Kontekst, zlozenie_id: int, powod: str) -> None:
    _sprawdz_powod(powod)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.cofnij_zlozenie")
        _cofnij_w_transakcji(k, zlozenie(k, zlozenie_id), powod)


def zmien_status_zlozenia(k: Kontekst, polecenie: ZmienStatusZlozenia) -> int:
    """Cofa poprzedni wiersz i dopisuje nowy z tymi samymi danymi i nowym statusem. Historia zostaje."""
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zmien_status_zlozenia")
        stare = zlozenie(k, polecenie.zlozenie_id)
        _cofnij_w_transakcji(k, stare, _POWOD_ZMIANY_STATUSU)
        nowe = NoweZlozenie(
            kanal=stare.kanal,
            rodzaj=stare.rodzaj,
            okres=stare.okres,
            zlozono=stare.zlozono,
            status=polecenie.status,
            zrodlo=stare.zrodlo,
            identyfikator=stare.identyfikator,
            numer_dokumentu=stare.numer_dokumentu,
            kwota=stare.kwota,
            deklaracja_id=stare.deklaracja_id,
            osoba_id=stare.osoba_id,
            uwagi=stare.uwagi,
        )
        nowe_id = baza_zlozenia.wstaw_zlozenie(k.conn, k.zegar.teraz(), nowe)
        dziennik.zapisz(
            k,
            "rdzen.zmien_status_zlozenia",
            "zlozenie",
            nowe_id,
            stare,
            _jako_zlozenie(nowe_id, nowe),
            powod=_POWOD_ZMIANY_STATUSU,
        )
    return nowe_id


def wydaj_deklaracje(
    k: Kontekst, w: WydanieDeklaracji, pozycje: Callable[[int], None] | None = None
) -> int:
    """Zapisuje plik, obliczenie i deklarację, a potem pozycje i zatwierdzenie w jednej transakcji."""
    if k.id_polecenia is None:
        raise ValueError("Wydanie deklaracji bez id_polecenia to błąd programu: plik potrzebuje numeru polecenia.")
    _sprawdz_korekte(w)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.wydaj_deklaracje")
        teraz = k.zegar.teraz()
        numer = 0 if w.koryguje_id is None else _numer_po_korygowanej(k, w.koryguje_id)
        plik = zapisz_plik(
            k.conn,
            Plik(nazwa=w.nazwa_pliku, typ_mime=TYP_PLIKU_DEKLARACJI, tresc=w.tresc),
            k.katalog_plikow,
            id_polecenia=k.id_polecenia,
            teraz=teraz,
        )
        if w.obliczenie is not None:
            obliczenie_id = zapisz_obliczenie(
                k.conn, w.obliczenie, rodzaj=w.rodzaj, okres=w.okres, teraz=teraz, osoba_id=w.osoba_id
            )
        elif w.obliczenie_id is not None:
            obliczenie_id = w.obliczenie_id
        else:
            raise ValueError("Wydanie deklaracji bez obliczenia i bez jego numeru to błąd programu.")
        deklaracja_id = baza_zlozenia.wstaw_deklaracje(
            k.conn,
            teraz,
            w.rodzaj,
            w.okres,
            w.osoba_id,
            numer,
            w.koryguje_id,
            w.powod_korekty,
            w.schemat,
            obliczenie_id,
            plik.id,
        )
        if pozycje is not None:
            pozycje(deklaracja_id)
        baza_zlozenia.zatwierdz_deklaracje(k.conn, teraz, deklaracja_id)
        dziennik.zapisz(
            k,
            "rdzen.wydaj_deklaracje",
            "deklaracja",
            deklaracja_id,
            None,
            Deklaracja(
                id=deklaracja_id,
                rodzaj=w.rodzaj,
                okres=w.okres,
                osoba_id=w.osoba_id,
                numer_korekty=numer,
                koryguje_id=w.koryguje_id,
                powod_korekty=w.powod_korekty,
                schemat=w.schemat,
                obliczenie_id=obliczenie_id,
                plik_id=plik.id,
                zatwierdzono=teraz,
                zlozono=None,
            ),
        )
    return deklaracja_id


def deklaracje(k: Kontekst, rodzaj: str, okres: Okres | None, osoba_id: int | None) -> tuple[Deklaracja, ...]:
    return baza_zlozenia.deklaracje_wydane(k.conn, rodzaj, okres, osoba_id)


def _cofnij_w_transakcji(k: Kontekst, z: Zlozenie, powod: str) -> None:
    cofniecie_id = baza_zlozenia.cofnij_zlozenie(k.conn, k.zegar.teraz(), z.id, powod)
    dziennik.zapisz(k, "rdzen.cofnij_zlozenie", "zlozenie", cofniecie_id, z, None, powod=powod)


def _jako_zlozenie(zlozenie_id: int, z: NoweZlozenie) -> Zlozenie:
    return Zlozenie(
        id=zlozenie_id,
        kanal=z.kanal,
        rodzaj=z.rodzaj,
        okres=z.okres,
        zlozono=z.zlozono,
        status=z.status,
        zrodlo=z.zrodlo,
        identyfikator=z.identyfikator,
        numer_dokumentu=z.numer_dokumentu,
        kwota=z.kwota,
        deklaracja_id=z.deklaracja_id,
        osoba_id=z.osoba_id,
        uwagi=z.uwagi,
    )


def _powod_blokady(conn: sqlite3.Connection, czynne: tuple[Zdarzenie, ...], z: Zdarzenie) -> str:
    if powstalo_razem_z_zapisem(z):
        return ZAPIS_RAZEM_Z_INNYM
    if _ma_zawiazanie(conn, z):
        return ZAWIAZANIE_ZAPISANE
    nastepne = _nastepne(czynne, z)
    if nastepne is None:
        return ""
    return _tekst_nastepnego(nastepne)


def _nastepne(czynne: tuple[Zdarzenie, ...], z: Zdarzenie) -> Zdarzenie | None:
    """Późniejsze czynne zdarzenie, które zależy od cofanego. Wybiera najpóźniejsze, bo ono cofa się pierwsze."""
    zalezne = ZALEZNE.get(z.rodzaj, ())
    pozniejsze = [w for w in czynne if w.rodzaj in zalezne and (w.data, w.id) > (z.data, z.id)]
    return max(pozniejsze, key=lambda w: (w.data, w.id), default=None)


def _tekst_nastepnego(nastepne: Zdarzenie) -> str:
    return f"Od tego zdarzenia zależy: {NAZWY_ZDARZEN[nastepne.rodzaj]} z {nastepne.data:%d.%m.%Y}."


def _odmowa_nastepne(nastepne: Zdarzenie) -> Odmowa:
    nazwa = NAZWY_ZDARZEN[nastepne.rodzaj]
    return Odmowa(
        kod="rdzen.zdarzenie_ma_nastepne",
        komunikat=_tekst_nastepnego(nastepne),
        co_dalej=f"Najpierw cofnij: {nazwa}.",
        pole="zdarzenie_id",
    )


def _sprawdz_zdarzenie(z: NoweZdarzenie) -> None:
    wartosci: dict[str, object] = {
        "forma": z.forma,
        "kapital": z.kapital,
        "udzial": z.udzial,
        "oplaty": z.oplaty,
        "bilans": z.bilans,
    }
    for pole in _wymagane_pola(z):
        if wartosci[pole] is None:
            raise Odmowa(
                kod="rdzen.zdarzenie_brak_danych",
                komunikat="Brakuje danych tego zdarzenia.",
                co_dalej="Uzupełnij wskazane pole.",
                pole=pole,
            )
    dozwolone = _dozwolone_pola(z.rodzaj)
    for pole, wartosc in wartosci.items():
        if wartosc is not None and pole not in dozwolone:
            raise Odmowa(
                kod="rdzen.zdarzenie_zbedne_dane",
                komunikat="To pole nie dotyczy tego zdarzenia.",
                co_dalej="Zostaw je puste.",
                pole=pole,
            )


def _wymagane_pola(z: NoweZdarzenie) -> tuple[str, ...]:
    if z.rodzaj is RodzajZdarzenia.UMOWA_SPOLKI:
        # S24 płaci opłatę od umowy, notarialna jej nie wymaga w tym miejscu.
        return ("forma", "kapital", "udzial", "oplaty") if z.forma is FormaUmowy.S24 else ("forma", "kapital", "udzial")
    if z.rodzaj is RodzajZdarzenia.UCHWALA_ZATWIERDZENIA:
        return ("bilans",)
    return ()


def _dozwolone_pola(rodzaj: RodzajZdarzenia) -> tuple[str, ...]:
    match rodzaj:
        case RodzajZdarzenia.UMOWA_SPOLKI:
            return ("forma", "kapital", "udzial", "oplaty")
        case RodzajZdarzenia.ZBYCIE_UDZIALOW:
            return ("udzial",)
        case RodzajZdarzenia.ZMIANA_KRS:
            return ("kapital",)
        case RodzajZdarzenia.UCHWALA_ZATWIERDZENIA:
            return ("bilans",)
        case (
            RodzajZdarzenia.WPIS_KRS
            | RodzajZdarzenia.WYKRESLENIE
            | RodzajZdarzenia.OTWARCIE_LIKWIDACJI
            | RodzajZdarzenia.OGLOSZENIE_LIKWIDACJI
            | RodzajZdarzenia.ZATWIERDZENIE_LIKWIDACJI
            | RodzajZdarzenia.OGLOSZENIE_UPADLOSCI
            | RodzajZdarzenia.PRZEKSZTALCENIE
        ):
            return ()
        case _ as nieznany:
            assert_never(nieznany)


def _ma_zawiazanie(conn: sqlite3.Connection, z: Zdarzenie) -> bool:
    return z.rodzaj is RodzajZdarzenia.UMOWA_SPOLKI and baza_zawiazanie.czynne_zawiazanie(conn, z.id) is not None


def _sprawdz_okres(rodzaj: str, okres: str | None) -> None:
    if okres is None:
        return
    if rodzaj in ROKIEM_ZLOZENIA:
        # Okres tego rodzaju to sam rok, bo tak zapisuje przeniesienie. Dzień albo miesiąc to inny zapis tego samego złożenia.
        if _ROK.fullmatch(okres):
            return
        raise Odmowa(
            kod="rdzen.zlozenie_okres",
            komunikat="Ten rodzaj zapisuje się samym rokiem.",
            co_dalej="Wpisz rok, np. 2026.",
            pole="okres",
        )
    if _poprawny_okres(okres):
        return
    raise Odmowa(
        kod="rdzen.zlozenie_okres",
        komunikat="Nieprawidłowy zapis okresu.",
        co_dalej="Wpisz rok, miesiąc RRRR-MM albo dzień.",
        pole="okres",
    )


def _poprawny_okres(okres: str) -> bool:
    if _RODZAJ_Z_ID.fullmatch(okres) or _ROK.fullmatch(okres):
        return True
    try:
        if _MIESIAC.fullmatch(okres):
            date.fromisoformat(f"{okres}-01")
            return True
        if _DZIEN.fullmatch(okres):
            date.fromisoformat(okres)
            return True
    except ValueError:
        return False
    return False


def _sprawdz_korekte(w: WydanieDeklaracji) -> None:
    if w.koryguje_id is None:
        if w.powod_korekty is not None:
            raise ValueError("Powód korekty bez korygowanej deklaracji to błąd programu.")
        return
    if w.powod_korekty is None or not w.powod_korekty.strip():
        raise Odmowa(
            kod="rdzen.korekta_bez_powodu",
            komunikat="Korekta wymaga powodu.",
            co_dalej="Wpisz powód.",
            pole="powod_korekty",
        )


def _numer_po_korygowanej(k: Kontekst, koryguje_id: int) -> int:
    numer = baza_zlozenia.numer_korekty(k.conn, koryguje_id)
    if numer is None:
        raise Odmowa(
            kod="rdzen.deklaracji_nie_ma",
            komunikat="Nie ma takiej deklaracji.",
            co_dalej="Wybierz ją z listy.",
            pole="koryguje_id",
        )
    return numer + 1


def _sprawdz_powod(powod: str) -> None:
    if not powod.strip():
        raise Odmowa(
            kod="rdzen.powod_pusty",
            komunikat="Wpisz powód cofnięcia.",
            co_dalej="Uzupełnij pole.",
            pole="powod",
        )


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

