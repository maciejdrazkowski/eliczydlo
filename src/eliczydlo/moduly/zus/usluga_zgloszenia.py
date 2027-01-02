"""Usługa zgłoszeń do ZUS: terminy, odnotowanie złożenia i zobowiązania zgłoszeń.

Nie importuje `usluga_kartoteka`: to ona pyta tę usługę, czy zgłoszony okres wolno zmienić.
"""

from __future__ import annotations

from datetime import date, datetime, time

from eliczydlo.moduly.rdzen import usluga_osoby, usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, NoweZlozenie, StatusZlozenia, ZrodloZlozenia
from eliczydlo.moduly.zus import baza, baza_zgloszenia, usluga_terminy
from eliczydlo.moduly.zus.dane_terminy import DaneTerminuMzp, DaneZgloszenia, DrogaZgloszenia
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
from eliczydlo.silnik.wybor import Wybor
from eliczydlo.silnik.zegar import WARSZAWA
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

# Kody tytułu Małego ZUS Plus. Zgłoszenie ZUA na ich początek liczy termin jak dla tego tytułu.
# Ten sam zbiór jest w `usluga_kartoteka`, ale tam wybiera chorobowe, a tu termin zgłoszenia.
_KODY_MZP = ("0590", "0592")
_ROLE_BEZ_PRACOWNIKA = (Rola.WLASCICIEL, Rola.WSPOLNIK, Rola.OSOBA_WSPOLPRACUJACA)
_KANALY_ZGLOSZEN = (KanalZlozenia.CEIDG, KanalZlozenia.ZUS)


def zgloszenie_zlozone(k: Kontekst, okres_wspolnika_id: int) -> bool:
    # Przygotowany plik nie blokuje zmiany okresu, a cofnięte albo odrzucone złożenie zdejmuje blokadę.
    return baza_zgloszenia.zlozone(k.conn, okres_wspolnika_id)


def termin_zgloszenia_pokaz(k: Kontekst, d: DaneZgloszenia) -> date:
    return _termin(_licz(k, WYBOR_ZGLOSZENIA, d, d.dzien), "zus.termin_zgloszenia").dzien


def podglad_zgloszenia_platnika(k: Kontekst, d: DaneZgloszeniaPlatnika) -> WynikZgloszeniaPlatnika:
    wynik = _licz(k, WYBOR_ZGLOSZENIA_PLATNIKA, d, d.dzien)
    return WynikZgloszeniaPlatnika(
        termin=_termin(wynik, "zus.termin_zgloszenia").dzien,
        dokument=_tekst(wynik, "dokument"),
        droga=DrogaZgloszenia[_tekst(wynik, "droga")],
    )


def odnotuj_zgloszenie(k: Kontekst, p: OdnotujZgloszenie) -> int:
    """Zapisuje złożenie i dla wspólnika dopina wiersz okresu w jednej transakcji. Program nie wysyła pliku."""
    if p.zlozono > k.zegar.dzis():
        raise Odmowa(
            "zus.zgloszenie_z_przyszlosci",
            "Data złożenia jest późniejsza niż dzisiaj.",
            "Wpisz dzień złożenia.",
            pole="zlozono",
        )
    if p.kanal not in _KANALY_ZGLOSZEN:
        # Wybór na ekranie ogranicza kanał do CEIDG i ZUS, więc inny kanał to błąd wywołania.
        raise ValueError(f"Zgłoszenie do ZUS nie idzie kanałem {p.kanal.name}.")
    if p.okres_wspolnika_id is not None:
        _sprawdz_okres_wspolnika(k, p.osoba_id, p.okres_wspolnika_id)
    with transakcja(k.conn):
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
            _zapisz_wiersz_okresu(k, p, p.okres_wspolnika_id, zlozenie_id)
    return zlozenie_id


def zobowiazania_zgloszen(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """ZUA od pierwszego dnia okresu, ZWUA od ostatniego. Zawieszenie wiersza nie tworzy zobowiązania.

    Obejmuje właściciela, współpracującego i wspólnika. Pracownika pokazuje `place`.
    """
    wynik: list[Zobowiazanie] = []
    for osoba in usluga_osoby.osoby(k, None):
        if osoba.rola not in _ROLE_BEZ_PRACOWNIKA:
            continue
        for encja, okres_id, kod, od, do in _okresy_osoby(k, osoba.rola, osoba.id, okres):
            if okres.od <= od <= okres.do:
                wynik.append(_zobowiazanie(k, osoba.id, encja, okres_id, kod, "ZUA", od))
            if do is not None and okres.od <= do <= okres.do:
                wynik.append(_zobowiazanie(k, osoba.id, encja, okres_id, kod, "ZWUA", do))
    return tuple(wynik)


def _okresy_osoby(
    k: Kontekst, rola: Rola, osoba_id: int, okres: Okres
) -> tuple[tuple[str, int, str | None, date, date | None], ...]:
    if rola is Rola.WSPOLNIK:
        return tuple(
            ("okres_wspolnika", o.id, o.kod_tytulu, o.od, o.do)
            for o in baza.okresy_wspolnika(k.conn, osoba_id, okres)
        )
    return tuple(
        ("okres_ubezpieczenia", o.id, o.kod_tytulu, o.od, o.do) for o in baza.okresy_osoby(k.conn, osoba_id, okres)
    )


def _zobowiazanie(
    k: Kontekst, osoba_id: int, encja: str, okres_id: int, kod: str | None, rodzaj: str, dzien: date
) -> Zobowiazanie:
    return Zobowiazanie(
        klucz=f"zus.zgloszenie:{encja}:{okres_id}:{rodzaj}",
        nazwa=f"Zgłoszenie {rodzaj} do ZUS",
        kwota=None,
        termin=_termin_zobowiazania(k, rodzaj, kod, dzien),
        encja=encja,
        encja_id=f"{okres_id}:{rodzaj}",
        zalatwiono=baza_zgloszenia.zlozono_dla(k.conn, osoba_id, rodzaj, dzien),
    )


def _termin_zobowiazania(k: Kontekst, rodzaj: str, kod: str | None, dzien: date) -> Termin:
    if rodzaj == "ZUA" and kod in _KODY_MZP:
        return _termin(_licz(k, WYBOR_MZP, DaneTerminuMzp(zmiana=dzien), dzien), "zus.termin_zgloszenia")
    return usluga_terminy.termin_zgloszenia(k, dzien)


def _sprawdz_okres_wspolnika(k: Kontekst, osoba_id: int, okres_id: int) -> None:
    okres = baza.wczytaj_okres_wspolnika(k.conn, okres_id)
    if okres is None or okres.osoba_id != osoba_id:
        raise Odmowa(
            "zus.okres_zgloszenia_zla_osoba",
            "Ten okres nie należy do tej osoby.",
            "Wybierz okres tej osoby.",
            pole="okres_wspolnika_id",
        )


def _zapisz_wiersz_okresu(k: Kontekst, p: OdnotujZgloszenie, okres_id: int, zlozenie_id: int) -> None:
    przeniesiony = baza_zgloszenia.przeniesiony_wiersz(k.conn, okres_id, p.rodzaj.value)
    if przeniesiony is not None:
        baza_zgloszenia.dopnij_zlozenie(k.conn, przeniesiony, p.zlozono, zlozenie_id)
        return
    baza_zgloszenia.dodaj_zgloszenie(
        k.conn,
        okres_wspolnika_id=okres_id,
        rodzaj=p.rodzaj.value,
        zlozono=p.zlozono,
        zlozenie_id=zlozenie_id,
        teraz=k.zegar.teraz(),
    )


def _licz[D](k: Kontekst, wybor: Wybor[D], dane: D, na_dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)


def _termin(obliczenie: Obliczenie, klucz: str) -> Termin:
    termin = obliczenie.termin(klucz)
    if termin is None:
        raise ValueError(f"Reguła {obliczenie.regula} nie zapisała terminu {klucz}.")
    return termin


def _tekst(obliczenie: Obliczenie, klucz: str) -> str:
    wartosc = obliczenie.ustalenie(klucz).wartosc
    if not isinstance(wartosc, str):
        raise ValueError(f"Ustalenie {klucz} nie jest tekstem, to błąd programu.")
    return wartosc
