"""Usługa wysyłek: próba zapisana przed wysłaniem, jej wynik i złożenie, które z niej wynika.

Każdy zapis działa w transakcji, także gdy wołający ma własną, bo transakcje się zagnieżdżają.
Odmowa wyzwalacza bazy wraca jako `Odmowa`. Odczyty nic nie zapisują. SQL idzie przez `baza_zlozenia`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal

from eliczydlo.moduly.rdzen import baza_zlozenia, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_wysylki import ListaWysylek, PokazWysylki, Wysylka
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    ROKIEM_ZLOZENIA,
    KanalZlozenia,
    NoweZlozenie,
    StatusZlozenia,
    ZrodloZlozenia,
)
from eliczydlo.moduly.rdzen.usluga_deklaracje_odczyt import deklaracja_albo_odmowa
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.zapis import dopnij
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Sprawa

KODY_ODMOW: tuple[str, ...] = ("rdzen.wysylka_otwarta", "rdzen.uzasadnienie_puste")

WYNIKI_WYSYLKI: tuple[str, ...] = ("przyjete", "odrzucone", "niedoszla")

# Tylko te kanały zapisują złożenie po przyjęciu. KSeF i e-mail nie mają złożenia, bo nie składają deklaracji.
_KANAL_ZLOZENIA: dict[str, KanalZlozenia] = {
    "JPK": KanalZlozenia.URZAD,
    "EDEKLARACJE": KanalZlozenia.URZAD,
    "ZUS": KanalZlozenia.ZUS,
}

# Te rodzaje zapisuje się z dniem końca okresu. CIT-8 idzie rokiem (`ROKIEM_ZLOZENIA`), pozostałe miesiącem albo rokiem.
_RODZAJE_Z_DNIEM = ("CIT-8E",)


def zacznij_wysylke(
    k: Kontekst,
    *,
    kanal: str,
    srodowisko: str,
    rodzaj: str,
    odbiorcy: tuple[str, ...],
    plik_id: int,
    deklaracja_id: int | None = None,
    w_tym_do_zaplaty: Decimal | None = None,
) -> int:
    """Zapisuje próbę przed wysłaniem. Druga otwarta próba tej samej deklaracji to odmowa."""
    id_polecenia = k.id_polecenia
    if id_polecenia is None:
        raise ValueError("Wysyłka bez id_polecenia to błąd programu: próba musi mieć numer polecenia.")
    odbiorcy_tekst = _odbiorcy_tekst(kanal, odbiorcy)
    grosze = None if w_tym_do_zaplaty is None else na_grosze(w_tym_do_zaplaty)
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zacznij_wysylke")
        if deklaracja_id is not None:
            deklaracja_albo_odmowa(k, deklaracja_id)
            if baza_zlozenia.otwarta_wysylka_deklaracji(k.conn, deklaracja_id) is not None:
                raise Odmowa(
                    kod="rdzen.wysylka_otwarta",
                    komunikat="Poprzednia wysyłka tego pliku nie ma wyniku.",
                    co_dalej="Najpierw sprawdź, czy dotarła.",
                )
        wysylka_id = baza_zlozenia.wstaw_wysylke(
            k.conn,
            k.zegar.teraz(),
            id_polecenia=id_polecenia,
            kanal=kanal,
            srodowisko=srodowisko,
            rodzaj=rodzaj,
            odbiorcy=odbiorcy_tekst,
            deklaracja_id=deklaracja_id,
            plik_id=plik_id,
            w_tym_do_zaplaty_gr=grosze,
        )
        dziennik.zapisz(k, "rdzen.zacznij_wysylke", "wysylka", wysylka_id, None, _wysylka_albo_blad(k, wysylka_id))
    return wysylka_id


def potwierdz_wyslanie(k: Kontekst, wysylka_id: int, numer_referencyjny: str | None) -> None:
    """Dopina chwilę wysłania i numer z potwierdzenia. Wartość dopięta raz baza nie zmienia."""
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.potwierdz_wyslanie")
        przed = _wysylka_albo_blad(k, wysylka_id)
        dopnij(
            k.conn,
            "wysylka",
            wysylka_id,
            {"wyslano": chwila_utc(k.zegar.teraz()), "numer_referencyjny": numer_referencyjny},
        )
        dziennik.zapisz(k, "rdzen.potwierdz_wyslanie", "wysylka", wysylka_id, przed, _wysylka_albo_blad(k, wysylka_id))


def zakoncz_wysylke(k: Kontekst, wysylka_id: int, wynik: str, komunikat: str) -> None:
    """Dopina wynik. Przyjęta wysyłka z deklaracją zapisuje złożenie w tej samej transakcji."""
    if wynik not in WYNIKI_WYSYLKI:
        raise ValueError(f"Wynik wysyłki {wynik!r} nie jest znany. To błąd programu.")
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zakoncz_wysylke")
        przed = _wysylka_albo_blad(k, wysylka_id)
        dopnij(
            k.conn,
            "wysylka",
            wysylka_id,
            {"zakonczono": chwila_utc(k.zegar.teraz()), "wynik": wynik, "komunikat": komunikat},
        )
        po = _wysylka_albo_blad(k, wysylka_id)
        dziennik.zapisz(k, "rdzen.zakoncz_wysylke", "wysylka", wysylka_id, przed, po)
        # Test nie składa deklaracji, więc złożenie zapisuje tylko przyjęcie na produkcji.
        if (
            po.wynik == "przyjete"
            and po.srodowisko == "prod"
            and po.deklaracja_id is not None
            and po.kanal in _KANAL_ZLOZENIA
        ):
            _zloz_z_wysylki(k, po, po.deklaracja_id)


def wysylka_polecenia(k: Kontekst, id_polecenia: str) -> Wysylka | None:
    return baza_zlozenia.wysylka_po_polecenia(k.conn, id_polecenia)


def ostatni_odbiorcy(k: Kontekst, rodzaj: str) -> tuple[str, ...]:
    """Odbiorcy z najnowszej przyjętej wysyłki tego rodzaju. Brak takiej wysyłki albo bez adresów to pusta krotka."""
    tekst = baza_zlozenia.ostatni_odbiorcy(k.conn, rodzaj)
    return () if tekst is None else tuple(tekst.split(","))


def sprawy_wysylek(k: Kontekst) -> tuple[Sprawa, ...]:
    return tuple(
        Sprawa(
            klucz="rdzen.wysylka_bez_wyniku",
            nazwa=f"Wysyłka bez wyniku: {wysylka.rodzaj}",
            opis=f"Rozpoczęta {wysylka.rozpoczeto.astimezone(WARSZAWA):%d.%m.%Y}. Sprawdź, czy dotarła.",
            operacja="rdzen.wysylki",
            encja_id=str(wysylka.id),
            pilne=True,
        )
        for wysylka in baza_zlozenia.wysylki(k.conn, tylko_otwarte=True)
    )


def lista_wysylek(k: Kontekst, polecenie: PokazWysylki) -> ListaWysylek:
    wiersze = baza_zlozenia.wysylki(k.conn, tylko_otwarte=polecenie.tylko_otwarte)
    # Pusta lista przy filtrze pokazuje uwagę, a nie `pusto`, bo tabela może mieć wiersze z wynikiem.
    uwagi = ("Nie ma wysyłek bez wyniku.",) if polecenie.tylko_otwarte and not wiersze else ()
    return ListaWysylek(wiersze=wiersze, uwagi=uwagi)


def zapisz_uzasadnienie(k: Kontekst, deklaracja_id: int, nadplata: Decimal | None, uzasadnienie: str) -> int:
    """Dopisuje uzasadnienie do deklaracji. Wpis jest niezmienny, więc zmiana to nowy wpis."""
    if not uzasadnienie.strip():
        raise Odmowa(
            kod="rdzen.uzasadnienie_puste",
            komunikat="Wpisz uzasadnienie.",
            co_dalej="Uzupełnij pole.",
            pole="uzasadnienie",
        )
    with _zapis(k):
        wymagaj_aktywnej(k.conn, "rdzen.zapisz_uzasadnienie")
        deklaracja = deklaracja_albo_odmowa(k, deklaracja_id)
        uzasadnienie_id = baza_zlozenia.wstaw_uzasadnienie(
            k.conn,
            k.zegar.teraz(),
            rodzaj=deklaracja.rodzaj,
            okres=_okres_tekst(deklaracja.rodzaj, deklaracja.okres),
            deklaracja_id=deklaracja_id,
            nadplata_gr=None if nadplata is None else na_grosze(nadplata),
            uzasadnienie=uzasadnienie,
        )
        dziennik.zapisz(k, "rdzen.zapisz_uzasadnienie", "deklaracja_uzasadnienie", uzasadnienie_id, None, uzasadnienie)
    return uzasadnienie_id


def _zloz_z_wysylki(k: Kontekst, wysylka: Wysylka, deklaracja_id: int) -> None:
    deklaracja = deklaracja_albo_odmowa(k, deklaracja_id)
    usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=_KANAL_ZLOZENIA[wysylka.kanal],
            rodzaj=wysylka.rodzaj,
            okres=_okres_tekst(deklaracja.rodzaj, deklaracja.okres),
            zlozono=_chwila_zlozenia(wysylka),
            status=StatusZlozenia.PRZYJETE,
            zrodlo=ZrodloZlozenia.PROGRAM,
            identyfikator=wysylka.numer_referencyjny,
            deklaracja_id=deklaracja_id,
            osoba_id=deklaracja.osoba_id,
        ),
    )


def _chwila_zlozenia(wysylka: Wysylka) -> datetime:
    """Chwila złożenia z przyjętej wysyłki: wysłanie, a gdy go nie zapisano, koniec wysyłki.

    Wynik przychodzi później, więc jego chwila zawyżyłaby spóźnienie, którego nie było.
    """
    if wysylka.wyslano is not None:
        return wysylka.wyslano
    if wysylka.zakonczono is None:
        raise ValueError("Przyjęta wysyłka bez chwili wysłania i zakończenia to błąd programu.")
    return wysylka.zakonczono


def _wysylka_albo_blad(k: Kontekst, wysylka_id: int) -> Wysylka:
    wynik = baza_zlozenia.wysylka_po_id(k.conn, wysylka_id)
    if wynik is None:
        # Numer wysyłki podaje program z własnego zapisu, więc brak wiersza to błąd programu, nie odmowa dla człowieka.
        raise ValueError(f"Nie ma wysyłki o numerze {wysylka_id}. To błąd programu.")
    return wynik


def _odbiorcy_tekst(kanal: str, odbiorcy: tuple[str, ...]) -> str | None:
    if kanal != "EMAIL":
        if odbiorcy:
            raise ValueError(f"Adresy odbiorców są tylko przy e-mailu, a kanał to {kanal}. To błąd programu.")
        return None
    if not odbiorcy:
        return None
    # Kolumna trzyma adresy po przecinku, więc adres z przecinkiem albo pusty zepsułby odczyt.
    if any(not adres.strip() or "," in adres for adres in odbiorcy):
        raise ValueError("Adres odbiorcy jest pusty albo ma przecinek. To błąd programu.")
    return ",".join(odbiorcy)


def _okres_tekst(rodzaj: str, okres: Okres) -> str:
    if rodzaj in _RODZAJE_Z_DNIEM:
        return okres.do.isoformat()
    if rodzaj in ROKIEM_ZLOZENIA:
        # Rok końca okresu, tak jak `data_zlozenia_zeznania` szuka złożeń CIT-8 po roku.
        return f"{okres.do.year:04d}"
    if okres.od == date(okres.od.year, 1, 1) and okres.do == date(okres.od.year, 12, 31):
        return f"{okres.od.year:04d}"
    jeden_miesiac = (
        okres.od.day == 1
        and okres.od.year == okres.do.year
        and okres.od.month == okres.do.month
        and (okres.do + timedelta(days=1)).day == 1
    )
    if jeden_miesiac:
        return f"{okres.od.year:04d}-{okres.od.month:02d}"
    return f"{okres.do.year:04d}-{okres.do.month:02d}"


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
