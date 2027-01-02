"""Usługa wpłaty na mikrorachunek: ustala, kto płaci, i składa dane dla urzędu. Zapisuje tylko odpowiedź wspólnika."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.ordynacja.dane_wplata import (
    DaneWplaty,
    DaneWplatyZSymbolem,
    KartaWplaty,
    PokazWplate,
    TytulWplaty,
    WplataDoUrzedu,
    ZapiszWspolnikVat,
)
from eliczydlo.moduly.ordynacja.reguly_wplata import WYBOR_WPLATA, WYBOR_WPLATA_Z_SYMBOLEM
from eliczydlo.moduly.rdzen import usluga_osoby, usluga_firma, usluga_zapisy
from eliczydlo.moduly.rdzen.dane_firma import StatusRejestracji
from eliczydlo.moduly.rdzen.dane_osoby import Rola
from eliczydlo.moduly.rdzen.dane_qr import DanePrzelewuQr
from eliczydlo.moduly.rdzen.usluga_qr import obraz_qr, tekst_qr
from eliczydlo.silnik.firma import Cechy, Forma
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

RODZAJ_WSPOLNIK_VAT = "ordynacja.wspolnik_vat"
KOD_WSPOLNIK_VAT = "zarejestrowany"
POWOD_ZMIANY_ODPOWIEDZI = "Nowa odpowiedź"

KODY_ODMOW: tuple[str, ...] = ("ordynacja.brak_vat_wspolnika", "rdzen.wspolnika_nie_ma")


@dataclass(frozen=True, slots=True)
class _Platnik:
    osoba_fizyczna: bool
    podatnik_vat: bool
    nip: str | None
    pesel: str | None


def _wlasciciel_pesel(k: Kontekst) -> str | None:
    # Osoba z rolą właściciela to osoba fizyczna JDG. Wycofaną osobę pomija się.
    wlasciciel = next((o for o in usluga_osoby.osoby(k, Rola.WLASCICIEL) if not o.wycofana), None)
    return None if wlasciciel is None else wlasciciel.pesel


def _platnik_firmy(k: Kontekst, cechy: Cechy, zaplata: date) -> _Platnik:
    # Status z rejestru VAT, nie z `Cechy.vat`, bo niezarejestrowany ma tam zwolnienie.
    status = usluga_firma.status_vat(k, zaplata)
    osoba_fizyczna = cechy.forma is Forma.JDG
    return _Platnik(
        osoba_fizyczna=osoba_fizyczna,
        podatnik_vat=status is not StatusRejestracji.NIEZAREJESTROWANY,
        nip=usluga_firma.dane_firmy(k, zaplata).nip,
        pesel=_wlasciciel_pesel(k) if osoba_fizyczna else None,
    )


def _osoba_wspolnika(k: Kontekst, wspolnik_id: str) -> int:
    # Funkcja deklaruje `int | None`, ale dla podanego numeru zwraca osobę albo sama odmawia. Ta gałąź zostaje dla typu.
    osoba_id = usluga_osoby.osoba_wspolnika(k, wspolnik_id)
    if osoba_id is None:
        raise Odmowa(
            "rdzen.wspolnika_nie_ma",
            "Nie ma wspólnika o tym numerze.",
            "Wybierz wspólnika z listy.",
            pole="wspolnik_id",
        )
    return osoba_id


def _platnik_wspolnika(k: Kontekst, wspolnik_id: str, zaplata: date) -> _Platnik:
    osoba_id = _osoba_wspolnika(k, wspolnik_id)
    # Wspólnik płaci za siebie: liczy się jego własna rejestracja w VAT, nie rejestracja spółki.
    odpowiedz = usluga_zapisy.oswiadczenie_na_dzien(k, RODZAJ_WSPOLNIK_VAT, osoba_id, zaplata)
    if odpowiedz is None:
        raise Odmowa(
            "ordynacja.brak_vat_wspolnika",
            "Nie wiemy, czy wspólnik jest sam zarejestrowany w VAT.",
            "Zaznacz tak albo nie.",
            pole="wspolnik_id",
        )
    osoba = usluga_osoby.osoba(k, osoba_id)
    return _Platnik(
        osoba_fizyczna=True,
        podatnik_vat=odpowiedz == "tak",
        nip=osoba.nip,
        pesel=osoba.pesel,
    )


def _wplata(o: Obliczenie) -> WplataDoUrzedu:
    return WplataDoUrzedu(
        numer=str(o.ustalenie("numer").wartosc),
        symbol=str(o.ustalenie("symbol").wartosc),
        okres=str(o.ustalenie("okres").wartosc),
        typ_identyfikatora=str(o.ustalenie("typ_identyfikatora").wartosc),
        identyfikator=str(o.ustalenie("identyfikator").wartosc),
        tytul=str(o.ustalenie("tytul").wartosc),
    )


def dane_wplaty(
    k: Kontekst, tytul: TytulWplaty, okres: Okres, zaplata: date, wspolnik_id: str | None
) -> WplataDoUrzedu:
    if wspolnik_id is None:
        cechy = k.firma.na_dzien(zaplata)
        platnik = _platnik_firmy(k, cechy, zaplata)
    else:
        cechy = k.firma.cechy_wspolnika(wspolnik_id, zaplata)
        platnik = _platnik_wspolnika(k, wspolnik_id, zaplata)
    dane = DaneWplaty(
        tytul=tytul,
        okres=okres,
        zaplata=zaplata,
        osoba_fizyczna=platnik.osoba_fizyczna,
        podatnik_vat=platnik.podatnik_vat,
        nierejestrowana_z_kasa=False,
        nip=platnik.nip,
        pesel=platnik.pesel,
    )
    return _wplata(policz(WYBOR_WPLATA, dane, cechy=cechy, na_dzien=zaplata, przepisy=k.przepisy))


def dane_wplaty_z_symbolem(k: Kontekst, symbol: str, okres: Okres, zaplata: date) -> WplataDoUrzedu:
    # Płatnik płaci za firmę, nie za wspólnika, więc zawsze bierze się jej cechy i identyfikator.
    cechy = k.firma.na_dzien(zaplata)
    platnik = _platnik_firmy(k, cechy, zaplata)
    dane = DaneWplatyZSymbolem(
        symbol=symbol,
        okres=okres,
        zaplata=zaplata,
        osoba_fizyczna=platnik.osoba_fizyczna,
        podatnik_vat=platnik.podatnik_vat,
        nierejestrowana_z_kasa=False,
        nip=platnik.nip,
        pesel=platnik.pesel,
    )
    return _wplata(
        policz(WYBOR_WPLATA_Z_SYMBOLEM, dane, cechy=cechy, na_dzien=zaplata, przepisy=k.przepisy)
    )


def karta_wplaty(k: Kontekst, p: PokazWplate) -> KartaWplaty:
    wplata = dane_wplaty(k, p.tytul, p.okres, p.zaplata, p.wspolnik_id)
    if p.kwota <= 0:
        return KartaWplaty(wplata=wplata, tekst_qr=None, obraz_qr=None)
    qr = DanePrzelewuQr(rachunek=wplata.numer, kwota=p.kwota, odbiorca="Urząd Skarbowy", tytul=wplata.tytul)
    return KartaWplaty(wplata=wplata, tekst_qr=tekst_qr(qr), obraz_qr=obraz_qr(qr))


def zapisz_wspolnik_vat(k: Kontekst, p: ZapiszWspolnikVat) -> int:
    osoba_id = _osoba_wspolnika(k, p.wspolnik_id)
    okres = Okres(p.od, date.max)
    wartosc = "tak" if p.tak else "nie"
    with transakcja(k.conn):
        # Odpowiedź za ten sam dzień zastępuje poprzednią w tej samej transakcji, bo dwie czynne dawałyby odmowę przy odczycie.
        poprzednia = usluga_zapisy.oswiadczenie(k, RODZAJ_WSPOLNIK_VAT, KOD_WSPOLNIK_VAT, okres, osoba_id)
        if poprzednia is not None:
            usluga_zapisy.cofnij_oswiadczenie(k, poprzednia.id, POWOD_ZMIANY_ODPOWIEDZI)
        return usluga_zapisy.zapisz_oswiadczenie(
            k, RODZAJ_WSPOLNIK_VAT, KOD_WSPOLNIK_VAT, okres, wartosc, None, osoba_id
        )
