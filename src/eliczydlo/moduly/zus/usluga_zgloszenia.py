"""Usługa zgłoszeń do ZUS: terminy, odnotowanie złożenia wspólnika i zobowiązania okresu.

Nie importuje `usluga_kartoteka`: to ona pyta tę usługę, czy zgłoszony okres wolno zmienić.
"""

from __future__ import annotations

from datetime import date, datetime, time

from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.zus import baza, baza_zgloszenia, usluga_terminy
from eliczydlo.moduly.zus.dane_terminy import DaneTerminuMzp, DaneZgloszenia
from eliczydlo.moduly.zus.dane_zgloszenia import DaneZgloszeniaPlatnika, OdnotujZgloszenie, WynikZgloszeniaPlatnika
from eliczydlo.moduly.zus.reguly_terminy import WYBOR_MZP, WYBOR_ZGLOSZENIA
from eliczydlo.moduly.zus.reguly_zgloszenia import WYBOR_ZGLOSZENIA_PLATNIKA
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

# Kody tytułu Małego ZUS Plus: przy zgłoszeniu ZUA termin liczy się jak dla tego tytułu (SUS art. 36 ust. 14a).
# Ten sam zbiór jest w `usluga_kartoteka`, bo tam wybiera chorobowe od stycznia, a tu termin zgłoszenia.
_KODY_MZP = ("0590", "0592")


def zgloszenie_zlozone(k: Kontekst, okres_wspolnika_id: int) -> bool:
    # Przygotowany plik nie blokuje zmiany okresu, a cofnięte złożenie zdejmuje blokadę.
    return baza_zgloszenia.zlozone(k.conn, okres_wspolnika_id)


def _tekst(obliczenie: Obliczenie, klucz: str) -> str:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, str):
        raise ValueError(f"Ustalenie {klucz} nie jest tekstem to błąd programu.")
    return wartosc


def podglad_zgloszenia_platnika(k: Kontekst, d: DaneZgloszeniaPlatnika) -> WynikZgloszeniaPlatnika:
    wynik = policz(WYBOR_ZGLOSZENIA_PLATNIKA, d, cechy=k.firma.na_dzien(d.dzien), na_dzien=d.dzien, przepisy=k.przepisy)
    termin = wynik.termin("zus.termin_zgloszenia")
    if termin is None:
        raise ValueError("Reguła zgłoszenia płatnika nie zapisała terminu zgłoszenia.")
    return WynikZgloszeniaPlatnika(
        termin=termin.dzien,
        dokument=_tekst(wynik, "dokument"),
        droga=_tekst(wynik, "droga"),
    )


def termin_zgloszenia_pokaz(k: Kontekst, d: DaneZgloszenia) -> date:
    # Termin bierze regułę, więc start w styczniu i zmiana na Mały ZUS Plus są w jednym miejscu.
    wynik = policz(WYBOR_ZGLOSZENIA, d, cechy=k.firma.na_dzien(d.dzien), na_dzien=d.dzien, przepisy=k.przepisy)
    termin = wynik.termin("zus.termin_zgloszenia")
    if termin is None:
        raise ValueError("Reguła zgłoszenia nie zapisała terminu zgłoszenia.")
    return termin.dzien


def odnotuj_zgloszenie(k: Kontekst, p: OdnotujZgloszenie) -> int:
    """Zapisuje złożenie w jednej transakcji i zwraca id złożenia. Plik programu nie uznaje go za złożony."""
    if p.zlozono > k.zegar.dzis():
        raise Odmowa(
            "zus.zgloszenie_z_przyszlosci",
            "Data złożenia jest późniejsza niż dzisiaj.",
            "Wpisz dzień złożenia.",
            pole="zlozono",
        )
    if p.kanal not in (KanalZlozenia.CEIDG, KanalZlozenia.ZUS):
        # Wybór jest zawężony na ekranie do CEIDG i ZUS, więc inny kanał to błąd programu.
        raise ValueError(f"Zgłoszenie do ZUS nie idzie kanałem {p.kanal.name}.")
    with transakcja(k.conn):
        if p.okres_wspolnika_id is not None:
            okres = baza.wczytaj_okres_wspolnika(k.conn, p.okres_wspolnika_id)
            if okres is None or okres.osoba_id != p.osoba_id:
                raise Odmowa(
                    "zus.okres_zgloszenia_nie_ma",
                    "Nie ma takiego okresu tej osoby.",
                    "Wybierz okres z listy.",
                    pole="okres_wspolnika_id",
                )
        zlozenie_id = usluga_zlozenia.zapisz_zlozenie(
            k,
            NoweZlozenie(
                kanal=p.kanal,
                rodzaj=p.rodzaj.value,
                okres=p.zdarzenie.isoformat(),
                zlozono=datetime.combine(p.zlozono, time.min, tzinfo=WARSZAWA),
                status=StatusZlozenia.WYSLANE,
                zrodlo=ZrodloZlozenia.RECZNIE,
                osoba_id=p.osoba_id,
            ),
        )
        if p.okres_wspolnika_id is not None:
            _zapisz_wiersz_okresu(k, p, zlozenie_id)
    return zlozenie_id


def _zapisz_wiersz_okresu(k: Kontekst, p: OdnotujZgloszenie, zlozenie_id: int) -> None:
    # Przeniesiony wiersz tego samego okresu i rodzaju bez złożenia dostaje złożenie zamiast nowego wiersza.
    if p.okres_wspolnika_id is None:
        raise ValueError("Wiersz okresu wspólnika bez okresu to błąd programu.")
    przeniesiony = baza_zgloszenia.przeniesiony_wiersz(k.conn, p.okres_wspolnika_id, p.rodzaj.value)
    if przeniesiony is not None:
        baza_zgloszenia.dopnij_zlozenie(k.conn, przeniesiony, p.zlozono, zlozenie_id)
        return
    baza_zgloszenia.dodaj_zgloszenie(
        k.conn,
        okres_wspolnika_id=p.okres_wspolnika_id,
        rodzaj=p.rodzaj.value,
        zlozono=p.zlozono,
        zlozenie_id=zlozenie_id,
        teraz=k.zegar.teraz(),
    )


def zobowiazania_zgloszen(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """ZUA od pierwszego dnia okresu wspólnika, ZWUA od ostatniego. Zawieszenie wiersza nie tworzy."""
    wynik: list[Zobowiazanie] = []
    for okres_id, kod, od_tekst, do_tekst in baza_zgloszenia.okresy_nachodzace(k.conn, okres):
        od = date.fromisoformat(od_tekst)
        if okres.od <= od <= okres.do:
            wynik.append(_zobowiazanie(k, okres_id, kod, "ZUA", od))
        if do_tekst is not None:
            do = date.fromisoformat(do_tekst)
            if okres.od <= do <= okres.do:
                wynik.append(_zobowiazanie(k, okres_id, kod, "ZWUA", do))
    return tuple(wynik)


def _zobowiazanie(k: Kontekst, okres_id: int, kod: str | None, rodzaj: str, dzien: date) -> Zobowiazanie:
    zlozono = baza_zgloszenia.zlozono_rodzaj(k.conn, okres_id, rodzaj)
    return Zobowiazanie(
        klucz=f"zus.zgloszenie:{okres_id}:{rodzaj}",
        nazwa=f"Zgłoszenie {rodzaj} do ZUS",
        kwota=None,
        termin=_termin(k, rodzaj, kod, dzien),
        encja="okres_wspolnika",
        encja_id=f"{okres_id}:{rodzaj}",
        zalatwiono=zlozono,
    )


def _termin(k: Kontekst, rodzaj: str, kod: str | None, dzien: date) -> Termin:
    if rodzaj == "ZUA" and kod in _KODY_MZP:
        return _termin_mzp(k, dzien)
    return usluga_terminy.termin_zgloszenia(k, dzien)


def _termin_mzp(k: Kontekst, zmiana: date) -> Termin:
    wynik = policz(WYBOR_MZP, DaneTerminuMzp(zmiana=zmiana), cechy=k.firma.na_dzien(zmiana), na_dzien=zmiana, przepisy=k.przepisy)
    termin = wynik.termin("zus.termin_zgloszenia")
    if termin is None:
        raise ValueError("Reguła Małego ZUS Plus nie zapisała terminu zgłoszenia.")
    return termin
