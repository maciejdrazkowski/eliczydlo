"""Usługa pojazdów VAT: status, odliczenie z VAT-26, korekta po zmianie przeznaczenia i zapisy kartoteki.

Zapisy idą w transakcji, a wpis korekty powstaje tą samą transakcją co decyzja o zmianie.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat import baza_pojazd as baza
from eliczydlo.moduly.vat import usluga_wpis
from eliczydlo.moduly.vat.dane_pojazd import (
    PREFIKS_DOWODU_ZMIANY,
    DaneKorektyPojazdu,
    DanePojazdu,
    PodstawaPelnego,
    Pojazd,
    PojazdNaDzien,
    PytanieOPojazd,
    StatusPojazdu,
    WycofajPojazd,
    WycofajZmiane,
    ZapiszPojazd,
    ZapiszVat26,
    ZmienPrzeznaczenie,
    Zmiana,
)
from eliczydlo.moduly.vat.dane_wpis import KwotaPola, NowyWpis, PrawoOdliczenia, RodzajWpisu
from eliczydlo.moduly.vat.podstawy import VAT_86A_5_1, VAT_86A_5_2A, VAT_86A_5_2B
from eliczydlo.moduly.vat.reguly_pojazd import WYBOR_KOREKTA, WYBOR_ODLICZENIE, termin_vat26, zmiana_przed_nabyciem
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.firma import StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

# Korekta zmiany przeznaczenia idzie do kolumny K_44 (środki trwałe), a dowód ma konwencję korekt zmiany prawa.
_POLE_KOREKTY = "K_44"
_ZNAK_SRODKA = "S"

# Kody odmów zgłaszane w tym pliku; test granic wymaga, żeby każdy kod z `Odmowa` stał tu wprost.
KODY_ODMOW: tuple[str, ...] = (
    "vat.pojazd_nie_istnieje",
    "vat.pojazd_bez_ewidencji",
    "vat.pojazd_bez_numeru",
    "vat.pojazd_bez_nazwy",
    "vat.pojazd_numer_zajety",
    "vat.pojazd_bez_zakupu",
    "vat.pojazd_wycofany",
    "vat.zmiana_nie_istnieje",
    "vat.zmiana_nie_czynna",
    "vat.zmiana_nie_ostatnia",
    "vat.zmiana_w_miesiacu",
)


def _dowod(faktura_zakupu_id: int, okres: Okres) -> str:
    return f"{PREFIKS_DOWODU_ZMIANY}-{faktura_zakupu_id}-{_ZNAK_SRODKA}-{okres.od.year:04d}-{okres.od.month:02d}"


def _udzial_z_prawa(prawo: PrawoOdliczenia) -> Decimal:
    if prawo is PrawoOdliczenia.PELNE:
        return Decimal(1)
    if prawo is PrawoOdliczenia.CZESCIOWE:
        return Decimal("0.5")
    return Decimal(0)


def _wiersz(k: Kontekst, pojazd_id: int) -> baza.PojazdWiersz:
    wiersz = baza.wiersz(k.conn, pojazd_id)
    if wiersz is None:
        raise Odmowa(
            "vat.pojazd_nie_istnieje",
            "Nie ma takiego pojazdu.",
            "Wybierz pojazd z listy.",
            pole="pojazd_id",
        )
    return wiersz


def pojazd(k: Kontekst, pojazd_id: int) -> Pojazd:
    # Samochód wycofany też się odczytuje, bo jego zakup i korekty zostają w ewidencji.
    wiersz = _wiersz(k, pojazd_id)
    return Pojazd(id=wiersz.id, nr_rejestracyjny=wiersz.nr_rejestracyjny, nazwa=wiersz.nazwa, prywatny=wiersz.prywatny)


def _pokryta(p: PytanieOPojazd) -> bool:
    if p.ewidencja_od is None or p.dzien < p.ewidencja_od:
        return False
    return p.ewidencja_do is None or p.dzien <= p.ewidencja_do


def _policz_odliczenie(
    k: Kontekst,
    wiersz: baza.PojazdWiersz,
    dzien: date,
    ewidencja_od: date | None,
    ewidencja_do: date | None,
) -> Obliczenie:
    przeslanie = None
    if wiersz.podstawa is PodstawaPelnego.EWIDENCJA and wiersz.pierwszy_wydatek is not None:
        przeslanie = baza.przeslanie_jpk(
            k.conn, Okres.miesiac(wiersz.pierwszy_wydatek.year, wiersz.pierwszy_wydatek.month)
        )
    dane = DanePojazdu(
        podstawa=wiersz.podstawa,
        dzien=dzien,
        ewidencja_od=ewidencja_od,
        ewidencja_do=ewidencja_do,
        pierwszy_wydatek=wiersz.pierwszy_wydatek,
        przeslanie_jpk=przeslanie,
        zlozenie_vat26=wiersz.data_vat26,
        prawo_po_zmianie=baza.prawo_zmiany(k.conn, wiersz.id, dzien),
    )
    return policz(WYBOR_ODLICZENIE, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _udzial_dla_listy(k: Kontekst, wiersz: baza.PojazdWiersz, dzien: date) -> Obliczenie:
    # Bez pierwszego wydatku nie ma terminu VAT-26, więc samochód liczy się jak bez złożenia: 0,50 (P-06).
    if wiersz.podstawa is PodstawaPelnego.EWIDENCJA and wiersz.pierwszy_wydatek is None:
        wiersz = replace(wiersz, podstawa=PodstawaPelnego.BRAK)
    return _policz_odliczenie(k, wiersz, dzien, None, None)


def odliczenie_pojazd(k: Kontekst, p: PytanieOPojazd) -> Obliczenie:
    wiersz = _wiersz(k, p.pojazd_id)
    # Ewidencja musi obejmować dzień wydatku, inaczej pełnego odliczenia nie ma i trzeba podać dzień ewidencji.
    if wiersz.podstawa is PodstawaPelnego.EWIDENCJA and not _pokryta(p):
        raise Odmowa(
            "vat.pojazd_bez_ewidencji",
            "Na ten dzień nie ma ewidencji przebiegu pojazdu.",
            "Podaj dzień rozpoczęcia ewidencji albo odlicz 50 %.",
            pole="ewidencja_od",
        )
    return _policz_odliczenie(k, wiersz, p.dzien, p.ewidencja_od, p.ewidencja_do)


def pojazdy(k: Kontekst, dzien: date) -> tuple[PojazdNaDzien, ...]:
    cechy = k.firma.na_dzien(dzien)
    wynik: list[PojazdNaDzien] = []
    for wiersz in baza.czynne(k.conn):
        if cechy.vat is StatusVat.ZWOLNIONY:
            # Zwolniony nie odlicza VAT, więc lista pokazuje zero zamiast błędu dla każdego samochodu.
            udzial = Decimal(0)
            pod_warunkiem = False
        else:
            # Lista liczy udział z samego VAT-26. Ewidencję przebiegu sprawdza odliczenie dla konkretnego dnia.
            udzial = _udzial_dla_listy(k, wiersz, dzien).kwota("udzial").wartosc
            pod_warunkiem = wiersz.podstawa is PodstawaPelnego.EWIDENCJA
        wynik.append(
            PojazdNaDzien(
                id=wiersz.id,
                nr_rejestracyjny=wiersz.nr_rejestracyjny,
                nazwa=wiersz.nazwa,
                prywatny=wiersz.prywatny,
                podstawa=wiersz.podstawa,
                udzial=udzial,
                pod_warunkiem_ewidencji=pod_warunkiem,
            )
        )
    return tuple(wynik)


def status_pojazdu(k: Kontekst, p: PytanieOPojazd) -> StatusPojazdu:
    wiersz = _wiersz(k, p.pojazd_id)
    if k.firma.na_dzien(p.dzien).vat is StatusVat.ZWOLNIONY:
        return StatusPojazdu(ewidencja_wymagana=False, podstawa_braku_ewidencji=VAT_86A_5_2B, prawo_do_pelnego=False)
    # Pełne prawo idzie z udziału, bo czynna zmiana przeznaczenia może je zmienić przy każdej podstawie.
    prawo = _udzial_dla_listy(k, wiersz, p.dzien).kwota("udzial").wartosc == Decimal(1)
    if wiersz.podstawa is PodstawaPelnego.EWIDENCJA:
        return StatusPojazdu(ewidencja_wymagana=True, podstawa_braku_ewidencji=None, prawo_do_pelnego=prawo)
    if wiersz.podstawa is PodstawaPelnego.BRAK:
        return StatusPojazdu(ewidencja_wymagana=False, podstawa_braku_ewidencji=VAT_86A_5_2A, prawo_do_pelnego=prawo)
    return StatusPojazdu(ewidencja_wymagana=False, podstawa_braku_ewidencji=VAT_86A_5_1, prawo_do_pelnego=prawo)


def policz_korekte_pojazdu(k: Kontekst, d: DaneKorektyPojazdu) -> Obliczenie:
    # Bez zapisu: doradca i podgląd liczą tą samą regułą co zapis. Dzień to koniec miesiąca zmiany.
    koniec = d.miesiac_zmiany.do
    return policz(WYBOR_KOREKTA, d, cechy=k.firma.na_dzien(koniec), na_dzien=koniec, przepisy=k.przepisy)


def zapisz_pojazd(k: Kontekst, z: ZapiszPojazd) -> int:
    nr = z.nr_rejestracyjny.strip()
    if not nr:
        raise Odmowa(
            "vat.pojazd_bez_numeru",
            "Nie podano numeru rejestracyjnego pojazdu.",
            "Wpisz numer rejestracyjny.",
            pole="nr_rejestracyjny",
        )
    if not z.nazwa.strip():
        raise Odmowa(
            "vat.pojazd_bez_nazwy",
            "Nie podano nazwy pojazdu.",
            "Wpisz nazwę, np. marka i model.",
            pole="nazwa",
        )
    if baza.numer_zajety(k.conn, nr):
        raise Odmowa(
            "vat.pojazd_numer_zajety",
            "Ten numer rejestracyjny ma już czynny pojazd.",
            "Wycofaj tamten pojazd albo wpisz inny numer.",
            pole="nr_rejestracyjny",
        )
    with transakcja(k.conn):
        numer = baza.wstaw(k.conn, replace(z, nr_rejestracyjny=nr), k.zegar.teraz())
        zapisany = baza.wiersz(k.conn, numer)
        dziennik.zapisz(k, "vat.pojazd_zapisz", "vat_pojazd", numer, None, zapisany)
    return numer


def zapisz_vat26(k: Kontekst, z: ZapiszVat26) -> bool | None:
    # Zwraca, czy złożenie jest po terminie, a None, gdy dla dnia wydatku nie ma wersji terminu. Zapis przechodzi w obu przypadkach.
    wiersz = _wiersz(k, z.pojazd_id)
    spozniony: bool | None = False
    if wiersz.pierwszy_wydatek is not None:
        przeslanie = baza.przeslanie_jpk(
            k.conn, Okres.miesiac(wiersz.pierwszy_wydatek.year, wiersz.pierwszy_wydatek.month)
        )
        try:
            spozniony = z.dzien > termin_vat26(k.przepisy, wiersz.pierwszy_wydatek, przeslanie)
        except Odmowa:
            # Starszy samochód bez wersji terminu: program nie zgaduje terminu, więc zapisuje złożenie bez oceny.
            spozniony = None
    with transakcja(k.conn):
        baza.ustaw_vat26(k.conn, z.pojazd_id, z.dzien)
        po = baza.wiersz(k.conn, z.pojazd_id)
        dziennik.zapisz(k, "vat.pojazd_vat26_zapisz", "vat_pojazd", z.pojazd_id, wiersz, po)
    return spozniony


def zmien_przeznaczenie(k: Kontekst, z: ZmienPrzeznaczenie) -> int:
    wiersz = _wiersz(k, z.pojazd_id)
    zakup = baza.zakup(k.conn, z.pojazd_id)
    if zakup is None:
        raise Odmowa(
            "vat.pojazd_bez_zakupu",
            "Pojazd nie ma faktury zakupu w ewidencji VAT.",
            "Najpierw zapisz zakup pojazdu.",
            pole="pojazd_id",
        )
    miesiac_zmiany = Okres.miesiac(z.dzien.year, z.dzien.month)
    if miesiac_zmiany.od < zakup.okres.od:
        # Pole `dzien` to pole formularza zmiany; reguła korekty podaje pole `miesiac_zmiany` dla swojego formularza.
        raise zmiana_przed_nabyciem("dzien")
    dane = DaneKorektyPojazdu(
        zmiana=z.zmiana,
        podatek=zakup.podatek,
        wartosc_poczatkowa=z.wartosc_poczatkowa,
        miesiac_nabycia=zakup.okres,
        miesiac_zmiany=miesiac_zmiany,
        udzial_przed=_udzial_przed(k, z.pojazd_id, zakup.udzial),
        proporcja=Decimal(1) if zakup.proporcja is None else zakup.proporcja,
    )
    korekta = policz_korekte_pojazdu(k, dane).kwota("korekta").wartosc
    prawo = PrawoOdliczenia.CZESCIOWE if z.zmiana is Zmiana.NA_MIESZANE else PrawoOdliczenia.PELNE
    okres = dane.miesiac_zmiany
    with transakcja(k.conn):
        zmiana_id = baza.zapisz_zmiane(
            k.conn,
            faktura_zakupu_id=zakup.faktura_zakupu_id,
            dzien=z.dzien,
            prawo=prawo,
            proporcja=dane.proporcja,
            podstawa=wiersz.podstawa,
            data_vat26=wiersz.data_vat26,
            teraz=k.zegar.teraz(),
        )
        if korekta != 0:
            usluga_wpis.dodaj_wpis(
                k,
                NowyWpis(
                    rodzaj=RodzajWpisu.KOREKTA_NALICZONEGO,
                    okres=okres,
                    dowod=_dowod(zakup.faktura_zakupu_id, okres),
                    data_wystawienia=okres.od,
                    data_sprzedazy=None,
                    data_obowiazku=None,
                    data_wplywu=None,
                    nr_ksef=None,
                    off=False,
                    bfk=False,
                    typ_dokumentu=None,
                    faktura_sprzedazy_id=None,
                    faktura_zakupu_id=zakup.faktura_zakupu_id,
                    kraj=None,
                    nr_kontrahenta=None,
                    nazwa_kontrahenta=None,
                    waluta="PLN",
                    kwota_wal=None,
                    kurs=None,
                    tabela_nbp=None,
                    stawka=None,
                    wartosc=None,
                    ilosc=None,
                    opis=None,
                    prawo_do_odliczenia=None,
                    proporcja=None,
                    srodek_trwaly=True,
                    podatek_dokumentu=None,
                    udzial_pojazdu=None,
                    kasowa=False,
                    nabywca_czynny=None,
                    tp=False,
                    powod_braku_vat=None,
                    data_powrotu=None,
                    call_off_id=None,
                    wylaczenie_id=None,
                    kwoty=(KwotaPola(_POLE_KOREKTY, korekta),),
                    oznaczenia=(),
                ),
            )
        dziennik.zapisz(k, "vat.pojazd_zmiana", "vat_zmiana_przeznaczenia", zmiana_id, None, dane)
    return zmiana_id


def _udzial_przed(k: Kontekst, pojazd_id: int, udzial_zakupu: Decimal) -> Decimal:
    # Przed pierwszą zmianą liczy się udział z zakupu, a po niej udział z ostatniej czynnej zmiany.
    prawo = baza.prawo_zmiany(k.conn, pojazd_id, None)
    return udzial_zakupu if prawo is None else _udzial_z_prawa(prawo)


def wycofaj_pojazd(k: Kontekst, p: WycofajPojazd) -> None:
    # Wycofanie zwalnia numer rejestracyjny, a pojazd z zakupem i korektami zostaje w ewidencji.
    wiersz = _wiersz(k, p.pojazd_id)
    with transakcja(k.conn):
        if not baza.wycofaj(k.conn, p.pojazd_id, k.zegar.teraz()):
            raise Odmowa(
                "vat.pojazd_wycofany",
                "Ten samochód jest już wycofany.",
                "Odśwież listę samochodów.",
                pole="pojazd_id",
            )
        po = baza.wiersz(k.conn, p.pojazd_id)
        dziennik.zapisz(k, "vat.pojazd_wycofaj", "vat_pojazd", p.pojazd_id, wiersz, po)


def cofnij_zmiane(k: Kontekst, p: WycofajZmiane) -> None:
    # Cofnięcie zmiany cofa decyzję i korektę K_44 w jednej transakcji. Cofnięcie zostawia wiersz z `cofa_id`.
    zmiana = baza.zmiana(k.conn, p.zmiana_id)
    if zmiana is None:
        raise Odmowa(
            "vat.zmiana_nie_istnieje",
            "Nie ma takiej zmiany przeznaczenia.",
            "Odśwież listę zmian.",
            pole="zmiana_id",
        )
    if not zmiana.czynna:
        raise Odmowa(
            "vat.zmiana_nie_czynna",
            "Ta zmiana przeznaczenia jest już cofnięta albo jest cofnięciem.",
            "Wybierz czynną zmianę.",
            pole="zmiana_id",
        )
    if not baza.czy_ostatnia_czynna(k.conn, zmiana):
        raise Odmowa(
            "vat.zmiana_nie_ostatnia",
            "Późniejsza zmiana tego samochodu liczy się od udziału po tej zmianie.",
            "Najpierw cofnij późniejszą zmianę.",
            pole="zmiana_id",
        )
    if baza.czynne_zmiany_w_miesiacu(k.conn, zmiana) > 1:
        raise Odmowa(
            "vat.zmiana_w_miesiacu",
            "W tym miesiącu są dwie czynne zmiany tego samochodu, więc korekt nie da się przypisać jednej.",
            "Zostaw tę zmianę i zgłoś, że w miesiącu są dwie zmiany.",
            pole="zmiana_id",
        )
    okres = Okres.miesiac(zmiana.data_zmiany.year, zmiana.data_zmiany.month)
    wpisy = baza.korekty_zmiany(k.conn, zmiana, _dowod(zmiana.faktura_zakupu_id, okres))
    if len(wpisy) > 1:
        raise ValueError("Jedna zmiana przeznaczenia ma więcej niż jedną czynną korektę, to błąd programu.")
    with transakcja(k.conn):
        for wpis in wpisy:
            usluga_wpis.stornuj_wpis(k, wpis, p.powod)
        cofniecie = baza.zapisz_cofniecie(k.conn, zmiana, p.powod, k.zegar.teraz())
        po = baza.zmiana(k.conn, cofniecie)
        dziennik.zapisz(k, "vat.pojazd_zmiana_wycofaj", "vat_zmiana_przeznaczenia", cofniecie, zmiana, po, powod=p.powod)
