"""Usługa zaliczek kwartalnych PIT: dane roku, prawo do kwartalnych i termin zaliczki.

Odpowiedzi i kwoty zapisuje rdzeń przez `usluga_zapisy`, a kurs NBP czyta przez `usluga_kurs`.
Ten plik niczego nie tworzy w bazie modułu, więc nie ma własnej tabeli ani migracji.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.pit.dane_wplata import (
    DaneKwartalnych,
    DaneKwartalnychZapisane,
    TrybZaliczek,
    ZapiszDaneKwartalnych,
)
from eliczydlo.moduly.pit.reguly_wplata import ZALICZKI_KWARTALNE
from eliczydlo.moduly.rdzen import usluga_firma, usluga_kurs, usluga_osoby, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_firma import TrybZaliczekPit
from eliczydlo.silnik.firma import Cechy, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

RODZAJ_SPRZEDAZY = "pit.sprzedaz_brutto"
KOD_SPRZEDAZY = "wszystkie_dzialalnosci"
RODZAJ_WCZESNIEJSZEJ = "pit.wczesniejsza_dzialalnosc"
KOD_WCZESNIEJSZEJ = "art_22k_11"
RODZAJ_SPOSOBU = "pit.sposob_zaliczek"
KOD_SPOSOBU = "zaliczki"
ZRODLO_UZYTKOWNIK = "uzytkownik"
# Wartości oświadczenia o sposobie zaliczek, takie jak w profilu rdzenia.
_TRYB_OSWIADCZENIA: dict[str, TrybZaliczek] = {
    "miesieczne": TrybZaliczek.MIESIECZNE,
    "kwartalne": TrybZaliczek.KWARTALNE,
    "uproszczone": TrybZaliczek.UPROSZCZONE,
}


def dzien_kursu(przepisy: Przepisy, rok: int) -> date:
    # Kurs do limitu małego podatnika bierze się z pierwszego dnia roboczego października roku poprzedniego.
    return przepisy.termin("pit.dzien_kursu_limitu", date(rok, 1, 1)).dzien


def dane_kwartalnych(k: Kontekst, rok: int, wspolnik_id: str | None) -> DaneKwartalnych:
    osoba_id = usluga_osoby.osoba_wspolnika(k, wspolnik_id)
    rozpoczecie = usluga_firma.poczatek_dzialalnosci(k)
    return DaneKwartalnych(
        rok=rok,
        rozpoczecie=rozpoczecie,
        wczesniejsza_dzialalnosc=_wczesniejsza(k, rozpoczecie.year, osoba_id),
        sprzedaz_brutto_poprzedni_rok=_sprzedaz(k, rok, osoba_id),
        kurs_euro=_kurs(k, rok),
    )


def zapisz_dane_kwartalnych(k: Kontekst, p: ZapiszDaneKwartalnych) -> DaneKwartalnychZapisane:
    if p.sprzedaz_brutto is not None and p.sprzedaz_brutto < 0:
        raise Odmowa("pit.sprzedaz_ujemna", "Sprzedaż nie może być ujemna.", "Popraw kwotę.", pole="sprzedaz_brutto")
    osoba_id = usluga_osoby.osoba_wspolnika(k, p.wspolnik_id)
    rozpoczecie = usluga_firma.poczatek_dzialalnosci(k)
    with transakcja(k.conn):
        if p.sprzedaz_brutto is not None:
            _ustaw_sprzedaz(k, p.rok, osoba_id, p.sprzedaz_brutto)
        if p.wczesniejsza_dzialalnosc is not None:
            _ustaw_wczesniejsza(k, rozpoczecie.year, osoba_id, p.wczesniejsza_dzialalnosc)
    dane = dane_kwartalnych(k, p.rok, p.wspolnik_id)
    return DaneKwartalnychZapisane(
        rok=p.rok,
        wczesniejsza_dzialalnosc=dane.wczesniejsza_dzialalnosc,
        sprzedaz_brutto=dane.sprzedaz_brutto_poprzedni_rok,
        kurs_euro=dane.kurs_euro,
        dzien_kursu=dzien_kursu(k.przepisy, p.rok),
    )


def prawo_do_kwartalnych(k: Kontekst, rok: int, wspolnik_id: str | None) -> Obliczenie:
    dzien = date(rok, 12, 31)
    return policz(
        ZALICZKI_KWARTALNE,
        dane_kwartalnych(k, rok, wspolnik_id),
        cechy=_cechy(k, wspolnik_id, dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def termin_zaliczki(przepisy: Przepisy, tryb: TrybZaliczek, okres: Okres) -> date:
    """Dzień zapłaty zaliczki za okres: kwartalny termin przy trybie kwartalnym albo kwartale, inaczej miesięczny."""
    kwartal = Okres.kwartal(okres.do.year, (okres.do.month - 1) // 3 + 1)
    jest_kwartalem = (okres.od, okres.do) == (kwartal.od, kwartal.do)
    if tryb is TrybZaliczek.KWARTALNE or jest_kwartalem:
        return przepisy.termin("pit.zaliczka_kwartalna", kwartal.do).dzien
    return przepisy.termin("pit.zaliczka_miesieczna", okres.do).dzien


def termin_platnosci_zaliczki(k: Kontekst, okres: Okres) -> date | None:
    """Termin zaliczki PIT za okres. `None`, gdy forma nie płaci zaliczek albo tryb nie jest znany."""
    match k.firma.na_dzien(okres.do).opodatkowanie:
        case Opodatkowanie.SKALA | Opodatkowanie.LINIOWY:
            rdzen_tryb = usluga_firma.tryb_zaliczek(k, okres.do)
            if rdzen_tryb is None:
                return None
            return termin_zaliczki(k.przepisy, _z_rdzenia(rdzen_tryb), okres)
        case Opodatkowanie.U_WSPOLNIKOW:
            return _termin_wspolnikow(k, okres)
        case _:
            return None


def _z_rdzenia(tryb: TrybZaliczekPit) -> TrybZaliczek:
    match tryb:
        case TrybZaliczekPit.MIESIECZNE:
            return TrybZaliczek.MIESIECZNE
        case TrybZaliczekPit.KWARTALNE:
            return TrybZaliczek.KWARTALNE
        case TrybZaliczekPit.UPROSZCZONE:
            return TrybZaliczek.UPROSZCZONE
        case _ as nieznany:
            assert_never(nieznany)


def _termin_wspolnikow(k: Kontekst, okres: Okres) -> date | None:
    # Spółka nie płaci zaliczek sama, więc termin wynika z trybów wspólników na skali i liniowym.
    terminy: set[date] = set()
    for wspolnik in usluga_osoby.wspolnicy(k, okres.do):
        if wspolnik.forma not in (Opodatkowanie.SKALA, Opodatkowanie.LINIOWY):
            continue
        tryb = _tryb_oswiadczenia(k, wspolnik.osoba_id, okres.do)
        if tryb is None:
            return None
        terminy.add(termin_zaliczki(k.przepisy, tryb, okres))
    # Różne terminy u wspólników nie dają jednego dnia dla spółki, więc brak terminu.
    if len(terminy) != 1:
        return None
    return next(iter(terminy))


def _tryb_oswiadczenia(k: Kontekst, osoba_id: int | None, dzien: date) -> TrybZaliczek | None:
    if osoba_id is None:
        return None
    wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_SPOSOBU, KOD_SPOSOBU, Okres.rok(dzien.year), osoba_id)
    return None if wpis is None else _TRYB_OSWIADCZENIA.get(wpis.wartosc)


def _ustaw_sprzedaz(k: Kontekst, rok: int, osoba_id: int | None, kwota: Decimal) -> None:
    # Zmiana kwoty to cofnięcie starego wpisu i nowy wpis w tej samej transakcji; ta sama kwota nic nie zmienia.
    okres = Okres.rok(rok - 1)
    for wpis in usluga_zapisy.kwoty_wpisane(k, RODZAJ_SPRZEDAZY, okres, osoba_id):
        if wpis.kod == KOD_SPRZEDAZY and wpis.okres == okres:
            if wpis.kwota == kwota:
                return
            usluga_zapisy.cofnij_kwote(k, wpis.id, "Zmiana sprzedaży w ustawieniach zaliczek.")
            break
    usluga_zapisy.wpisz_kwote(k, RODZAJ_SPRZEDAZY, KOD_SPRZEDAZY, okres, kwota, ZRODLO_UZYTKOWNIK, osoba_id)


def _ustaw_wczesniejsza(k: Kontekst, rok_rozpoczecia: int, osoba_id: int | None, tak: bool) -> None:
    okres = Okres.rok(rok_rozpoczecia)
    wartosc = "tak" if tak else "nie"
    obecne = usluga_zapisy.oswiadczenie(k, RODZAJ_WCZESNIEJSZEJ, KOD_WCZESNIEJSZEJ, okres, osoba_id)
    if obecne is not None:
        if obecne.wartosc == wartosc:
            return
        usluga_zapisy.cofnij_oswiadczenie(k, obecne.id, "Zmiana odpowiedzi w ustawieniach zaliczek.")
    usluga_zapisy.zapisz_oswiadczenie(k, RODZAJ_WCZESNIEJSZEJ, KOD_WCZESNIEJSZEJ, okres, wartosc, None, osoba_id)


def _wczesniejsza(k: Kontekst, rok_rozpoczecia: int, osoba_id: int | None) -> bool | None:
    wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_WCZESNIEJSZEJ, KOD_WCZESNIEJSZEJ, Okres.rok(rok_rozpoczecia), osoba_id)
    return None if wpis is None else wpis.wartosc == "tak"


def _sprzedaz(k: Kontekst, rok: int, osoba_id: int | None) -> Decimal | None:
    return usluga_zapisy.kwota_wpisana(k, RODZAJ_SPRZEDAZY, KOD_SPRZEDAZY, Okres.rok(rok - 1), osoba_id)


def _kurs(k: Kontekst, rok: int) -> Decimal | None:
    # Brak tabeli NBP za ten dzień to brak kursu, a nie zero, więc reguła zgłosi go jako odmowę.
    try:
        return usluga_kurs.kurs_nbp_dnia(k, "EUR", dzien_kursu(k.przepisy, rok)).kurs
    except Odmowa:
        return None


def _cechy(k: Kontekst, wspolnik_id: str | None, dzien: date) -> Cechy:
    if wspolnik_id is None:
        return k.firma.na_dzien(dzien)
    return k.firma.cechy_wspolnika(wspolnik_id, dzien)
