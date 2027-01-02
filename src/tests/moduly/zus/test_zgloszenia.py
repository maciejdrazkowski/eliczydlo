"""Zgłoszenia do ZUS (N07-2-6). Oczekiwane wartości są z przykładów B-01 do B-08 i z opisu kroku, nie z funkcji testowanych."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, ZapiszOsobe
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, StatusZlozenia, ZmienStatusZlozenia
from eliczydlo.moduly.rdzen.usluga_osoby import zapisz_osobe
from eliczydlo.moduly.zus import usluga_kartoteka, usluga_zgloszenia
from eliczydlo.moduly.zus.dane_kartoteka import RodzajWspolnika, ZapiszOkresWspolnika, ZmianaPodstawy
from eliczydlo.moduly.zus.dane_terminy import DrogaZgloszenia, Platnik
from eliczydlo.moduly.zus.dane_zgloszenia import (
    DaneZgloszeniaPlatnika,
    OdnotujZgloszenie,
    RodzajDokumentu,
    ZdarzeniePlatnika,
)
from eliczydlo.moduly.zus.reguly_zgloszenia import WYBOR_ZGLOSZENIA_PLATNIKA
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
ZEGAR = Zegar(datetime(2027, 1, 2, 12, 0, tzinfo=WARSZAWA))
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
PESEL_WSPOLNIKA = "85030700009"
NIP_WSPOLNIKA = "5260250274"
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.SKALA,
    vat=StatusVat.CZYNNY,
)
KLUCZ_PLIKU = "0123456789abcdef0123456789abcdef"


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _policz_platnika(przepisy: ZbiorPrzepisow, dane: DaneZgloszeniaPlatnika, cechy: Cechy) -> Obliczenie:
    return policz(WYBOR_ZGLOSZENIA_PLATNIKA, dane, cechy=cechy, na_dzien=dane.dzien, przepisy=przepisy)


# Przykłady B-01 do B-08 kroku 6: forma, płatnik, zdarzenie, dzień, termin, droga i dokument.
@pytest.mark.parametrize(
    ("numer", "cechy", "platnik", "dzien", "termin", "droga", "dokument"),
    [
        ("B-01", JDG, Platnik.FIRMA, date(2026, 10, 1), date(2026, 10, 8), "CEIDG_ALBO_ZUS", "zgłoszenie płatnika przez wpis"),
        ("B-02", SPOLKA_ZOO, Platnik.FIRMA, date(2026, 10, 1), date(2026, 10, 8), "URZAD_SKARBOWY", "dane uzupełniające, bez ZPA"),
        ("B-03", SPOLKA_ZOO, Platnik.FIRMA, date(2027, 3, 1), date(2027, 3, 8), "URZAD_SKARBOWY", "dane uzupełniające, bez ZPA"),
        ("B-04", SPOLKA_CYWILNA, Platnik.FIRMA, date(2028, 10, 31), date(2028, 11, 7), "ZUS", "ZPA"),
        ("B-06", SPOLKA_CYWILNA, Platnik.WLASCICIEL, date(2026, 10, 1), date(2026, 10, 8), "CEIDG_ALBO_ZUS", "zgłoszenie płatnika przez wpis"),
        ("B-07", SPOLKA_ZOO, Platnik.WLASCICIEL, date(2026, 10, 1), date(2026, 10, 8), "ZUS", "ZFA"),
        ("B-08", JDG, Platnik.FIRMA, date(2025, 2, 7), date(2025, 2, 14), "CEIDG_ALBO_ZUS", "zgłoszenie płatnika przez wpis"),
    ],
)
def test_zgloszenie_platnika_przyklady_b(
    przepisy: ZbiorPrzepisow,
    numer: str,
    cechy: Cechy,
    platnik: Platnik,
    dzien: date,
    termin: date,
    droga: str,
    dokument: str,
) -> None:
    dane = DaneZgloszeniaPlatnika(zdarzenie=ZdarzeniePlatnika.NOWY_PLATNIK, dzien=dzien, platnik=platnik)
    wynik = _policz_platnika(przepisy, dane, cechy)
    termin_wyniku = wynik.termin("zus.termin_zgloszenia")
    assert termin_wyniku is not None, numer
    assert termin_wyniku.dzien == termin, numer
    assert wynik.ustalenie("droga").wartosc == droga, numer
    assert wynik.ustalenie("dokument").wartosc == dokument, numer


def test_b05_spolka_cywilna_od_1_11_2028_to_odmowa_ceidg(przepisy: ZbiorPrzepisow) -> None:
    dane = DaneZgloszeniaPlatnika(
        zdarzenie=ZdarzeniePlatnika.NOWY_PLATNIK, dzien=date(2028, 11, 1), platnik=Platnik.FIRMA
    )
    with pytest.raises(Odmowa) as blad:
        _policz_platnika(przepisy, dane, SPOLKA_CYWILNA)
    assert blad.value.kod == "zus.spolka_cywilna_przez_ceidg"


def test_droga_platnika_oddaje_enum_z_wyniku_uslugi(przepisy: ZbiorPrzepisow, tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "platnik.sqlite")
    firma = Firma(id="firma-testowa", nazwa="Firma testowa", okresy=(OkresCech(okno=Okno(date(2000, 1, 1), None), cechy=JDG),))
    k = replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR, firma=firma)
    try:
        wynik = usluga_zgloszenia.podglad_zgloszenia_platnika(
            k,
            DaneZgloszeniaPlatnika(
                zdarzenie=ZdarzeniePlatnika.NOWY_PLATNIK, dzien=date(2026, 10, 1), platnik=Platnik.FIRMA
            ),
        )
    finally:
        conn.close()
    assert wynik.droga is DrogaZgloszenia.CEIDG_ALBO_ZUS
    assert wynik.termin == date(2026, 10, 8)


@pytest.fixture
def k(tmp_path: Path, przepisy: ZbiorPrzepisow) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "zgloszenia.sqlite")
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=JDG),),
    )
    yield replace(kontekst_testowy(conn), przepisy=przepisy, zegar=ZEGAR, firma=firma)
    conn.close()


def _wspolnik(k: Kontekst) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie="Anna",
            nazwisko="Testowa",
            pesel=PESEL_WSPOLNIKA,
            data_urodzenia=None,
            kobieta=True,
            nip=NIP_WSPOLNIKA,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _potwierdzony(k: Kontekst, podglad: object) -> Kontekst:
    return replace(k, potwierdzony_podglad=potwierdzenie.skrot(podglad))


def _okres_wspolnika(
    k: Kontekst, osoba_id: int, id_okresu: int | None, od: date, do: date | None, trwa: bool
) -> int:
    p = ZapiszOkresWspolnika(
        id=id_okresu,
        osoba_id=osoba_id,
        rodzaj=RodzajWspolnika.JEDNOOSOBOWA_ZOO,
        kod_tytulu="0510",
        od=od,
        do=do,
        trwa=trwa,
        zgloszono=None,
        chorobowa=False,
        wniosek_er=False,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
    )
    podglad = usluga_kartoteka.podglad_zapisz_okres_wspolnika(k, p)
    return usluga_kartoteka.zapisz_okres_wspolnika(_potwierdzony(k, podglad), p).id


def _odnotuj(
    k: Kontekst, osoba_id: int, okres_id: int | None, rodzaj: RodzajDokumentu, zdarzenie: date, zlozono: date
) -> int:
    return usluga_zgloszenia.odnotuj_zgloszenie(
        k,
        OdnotujZgloszenie(
            osoba_id=osoba_id,
            rodzaj=rodzaj,
            zdarzenie=zdarzenie,
            zlozono=zlozono,
            kanal=KanalZlozenia.CEIDG,
            okres_wspolnika_id=okres_id,
        ),
    )


def _wiersze_okresu(k: Kontekst) -> int:
    (liczba,) = k.conn.execute("SELECT COUNT(*) FROM okres_wspolnika_zgloszenie").fetchone()
    return int(liczba)


def _przygotowany_plik(k: Kontekst, okres_id: int, rodzaj: str) -> None:
    # Przygotowany plik to wiersz z plikiem i bez złożenia, jaki zostawia przeniesienie okresu.
    with transakcja(k.conn):
        kursor = k.conn.execute(
            "INSERT INTO plik (klucz, nazwa, typ_mime, sciezka, utworzono) VALUES (?, ?, ?, ?, ?)",
            (KLUCZ_PLIKU, "zgloszenie.xml", "application/xml", "zgloszenie.xml", chwila_utc(k.zegar.teraz())),
        )
        k.conn.execute(
            "INSERT INTO okres_wspolnika_zgloszenie (okres_wspolnika_id, rodzaj, plik_id, zlozono, zlozenie_id, utworzono) "
            "VALUES (?, ?, ?, NULL, NULL, ?)",
            (okres_id, rodzaj, kursor.lastrowid, chwila_utc(k.zegar.teraz())),
        )


def test_przygotowany_plik_nie_blokuje_zmiany_okresu(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _okres_wspolnika(k, wspolnik, None, date(2026, 1, 1), None, trwa=True)
    _przygotowany_plik(k, okres, "ZUA")
    assert usluga_zgloszenia.zgloszenie_zlozone(k, okres) is False


def test_odnotowanie_blokuje_zmiane_okresu(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _okres_wspolnika(k, wspolnik, None, date(2026, 1, 1), None, trwa=True)
    assert usluga_zgloszenia.zgloszenie_zlozone(k, okres) is False
    _odnotuj(k, wspolnik, okres, RodzajDokumentu.ZUA, date(2026, 1, 1), date(2026, 1, 5))
    assert usluga_zgloszenia.zgloszenie_zlozone(k, okres) is True
    zmiana = ZapiszOkresWspolnika(
        id=okres,
        osoba_id=wspolnik,
        rodzaj=RodzajWspolnika.JEDNOOSOBOWA_ZOO,
        kod_tytulu="0510",
        od=date(2026, 2, 1),
        do=None,
        trwa=True,
        zgloszono=None,
        chorobowa=False,
        wniosek_er=False,
        zmiana_podstawy=ZmianaPodstawy.BEZ_ZMIAN,
        podstawa_deklarowana=None,
    )
    with pytest.raises(Odmowa) as blad:
        usluga_kartoteka.podglad_zapisz_okres_wspolnika(k, zmiana)
    assert blad.value.kod == "zus.okres_zgloszony"
    assert blad.value.pole == "okres_wspolnika_id"


def test_przeniesiony_wiersz_dopina_zlozenie_zamiast_nowego(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _okres_wspolnika(k, wspolnik, None, date(2026, 1, 1), None, trwa=True)
    _przygotowany_plik(k, okres, "ZUA")
    _odnotuj(k, wspolnik, okres, RodzajDokumentu.ZUA, date(2026, 1, 1), date(2026, 1, 5))
    assert _wiersze_okresu(k) == 1
    assert usluga_zgloszenia.zgloszenie_zlozone(k, okres) is True


def test_cofniecie_zdejmuje_blokade_zmiany_okresu(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _okres_wspolnika(k, wspolnik, None, date(2026, 1, 1), None, trwa=True)
    zlozenie = _odnotuj(k, wspolnik, okres, RodzajDokumentu.ZUA, date(2026, 1, 1), date(2026, 1, 5))
    usluga_zlozenia.cofnij_zlozenie(k, zlozenie, "Wpisano omyłkowo.")
    assert usluga_zgloszenia.zgloszenie_zlozone(k, okres) is False
    _okres_wspolnika(k, wspolnik, okres, date(2026, 2, 1), None, trwa=True)


def test_odrzucone_zgloszenie_zdejmuje_blokade(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _okres_wspolnika(k, wspolnik, None, date(2026, 1, 1), None, trwa=True)
    zlozenie = _odnotuj(k, wspolnik, okres, RodzajDokumentu.ZUA, date(2026, 1, 1), date(2026, 1, 5))
    usluga_zlozenia.zmien_status_zlozenia(k, ZmienStatusZlozenia(zlozenie, StatusZlozenia.ODRZUCONE))
    assert usluga_zgloszenia.zgloszenie_zlozone(k, okres) is False


def test_zmiana_statusu_na_przyjete_zachowuje_blokade(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _okres_wspolnika(k, wspolnik, None, date(2026, 1, 1), None, trwa=True)
    zlozenie = _odnotuj(k, wspolnik, okres, RodzajDokumentu.ZUA, date(2026, 1, 1), date(2026, 1, 5))
    usluga_zlozenia.zmien_status_zlozenia(k, ZmienStatusZlozenia(zlozenie, StatusZlozenia.PRZYJETE))
    assert usluga_zgloszenia.zgloszenie_zlozone(k, okres) is True


def test_zgloszenie_z_przyszlosci_to_odmowa(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _okres_wspolnika(k, wspolnik, None, date(2026, 1, 1), None, trwa=True)
    with pytest.raises(Odmowa) as blad:
        _odnotuj(k, wspolnik, okres, RodzajDokumentu.ZUA, date(2026, 1, 1), date(2027, 1, 3))
    assert blad.value.kod == "zus.zgloszenie_z_przyszlosci"
    assert blad.value.pole == "zlozono"


def test_zwua_na_koniec_grudnia_2026_ma_termin_7_01_2027_i_zalatwiono_po_odnotowaniu(k: Kontekst) -> None:
    wspolnik = _wspolnik(k)
    okres = _okres_wspolnika(k, wspolnik, None, date(2026, 1, 1), date(2026, 12, 31), trwa=False)
    przed = usluga_zgloszenia.zobowiazania_zgloszen(k, Okres.miesiac(2026, 12))
    zwua = [z for z in przed if z.encja_id == f"{okres}:ZWUA"]
    assert len(zwua) == 1
    assert zwua[0].termin.dzien == date(2027, 1, 7)
    assert zwua[0].zalatwiono is None
    po_zlozeniu = replace(k, zegar=Zegar(datetime(2027, 1, 6, 12, 0, tzinfo=WARSZAWA)))
    _odnotuj(po_zlozeniu, wspolnik, okres, RodzajDokumentu.ZWUA, date(2026, 12, 31), date(2027, 1, 5))
    po = usluga_zgloszenia.zobowiazania_zgloszen(po_zlozeniu, Okres.miesiac(2026, 12))
    zwua_po = [z for z in po if z.encja_id == f"{okres}:ZWUA"]
    assert len(zwua_po) == 1
    assert zwua_po[0].zalatwiono == date(2027, 1, 5)


def test_usluga_zgloszenia_nie_importuje_kartoteki() -> None:
    # Usługa zgłoszeń nie zna kartoteki, bo to kartoteka pyta ją o blokadę zmiany okresu.
    zrodlo = Path(usluga_zgloszenia.__file__).read_text(encoding="utf-8")
    importy = {
        alias.name
        for wezel in ast.walk(ast.parse(zrodlo))
        if isinstance(wezel, ast.ImportFrom)
        for alias in wezel.names
    }
    assert "usluga_kartoteka" not in importy
