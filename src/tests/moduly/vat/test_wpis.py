"""Ewidencja VAT: tabele, zapis i odczyt wpisów, storno i odmowy usługi wpisu."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.vat import usluga_wpis as usluga
from eliczydlo.moduly.vat.dane_wpis import KwotaPola, NowyWpis, PrawoOdliczenia, RodzajWpisu, WycofajWpis
from eliczydlo.moduly.vat.usluga_cechy import cechy_czynnej
from eliczydlo.silnik.baza.kontrola_schematu import sprawdz as sprawdz_schemat
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.podstawa import Tabela, WierszTabeli
from eliczydlo.silnik.potwierdzenie import skrot
from eliczydlo.silnik.transakcja import transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.silnik.przepisy_testowe import PrzepisyTestowe

OKRES = Okres.miesiac(2026, 1)
# Kody są fikcyjne. Prawdziwe tabele pól i oznaczeń piszą inne kroki.
_POLA = ("K_19", "K_20", "K_23")
_OZNACZENIA = ("OFF", "WEW")


def _tabela(klucz: str, kody: tuple[str, ...]) -> Tabela:
    wiersze = tuple(
        WierszTabeli(kod=kod, nazwa=kod, ponad=None, do=None, do_wlacznie=False, wartosci=()) for kod in kody
    )
    return Tabela(
        klucz=klucz,
        nazwa=klucz,
        jednostka_progu=None,
        wiersze=wiersze,
        okno=Okno(date(2025, 1, 1), None),
        podstawy=(),
    )


class PrzepisyVat(PrzepisyTestowe):
    """Przepisy testowe z kodami pól i oznaczeń VAT."""

    def tabela(self, klucz: str, dzien: date) -> Tabela:
        if klucz == "vat.pola_ewidencji":
            return _tabela(klucz, _POLA)
        if klucz in ("vat.oznaczenie_sprzedaz", "vat.oznaczenie_zakup"):
            return _tabela(klucz, _OZNACZENIA)
        return super().tabela(klucz, dzien)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "firma.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=PrzepisyVat())
    conn.close()


def _wpis(
    rodzaj: RodzajWpisu = RodzajWpisu.SPRZEDAZ,
    dowod: str = "FV/1/2026",
    kwoty: tuple[KwotaPola, ...] = (KwotaPola("K_19", Decimal("100.00")),),
    prawo: PrawoOdliczenia | None = None,
    proporcja: Decimal | None = None,
    waluta: str = "PLN",
    kurs: Decimal | None = None,
) -> NowyWpis:
    return NowyWpis(
        rodzaj=rodzaj,
        okres=OKRES,
        dowod=dowod,
        data_wystawienia=date(2026, 1, 15),
        data_sprzedazy=None,
        data_obowiazku=date(2026, 1, 15),
        data_wplywu=None,
        nr_ksef=None,
        off=False,
        bfk=False,
        typ_dokumentu=None,
        faktura_sprzedazy_id=None,
        faktura_zakupu_id=None,
        kraj=None,
        nr_kontrahenta=None,
        nazwa_kontrahenta=None,
        waluta=waluta,
        kwota_wal=None,
        kurs=kurs,
        tabela_nbp=None,
        stawka=Decimal("0.23"),
        wartosc=Decimal("100.00"),
        ilosc=None,
        opis=None,
        prawo_do_odliczenia=prawo,
        proporcja=proporcja,
        srodek_trwaly=None,
        podatek_dokumentu=None,
        udzial_pojazdu=None,
        kasowa=False,
        nabywca_czynny=None,
        tp=False,
        powod_braku_vat=None,
        data_powrotu=None,
        call_off_id=None,
        wylaczenie_id=None,
        kwoty=kwoty,
        oznaczenia=(),
    )


def _dodaj(k: Kontekst, w: NowyWpis) -> int:
    with transakcja(k.conn):
        return usluga.dodaj_wpis(k, w).id


def _liczba_wpisow(conn: sqlite3.Connection) -> int:
    wiersz: tuple[int] = conn.execute("SELECT COUNT(*) FROM vat_wpis").fetchone()
    return wiersz[0]


def _zamknij_vat(k: Kontekst, od: str, do: str) -> None:
    with transakcja(k.conn):
        k.conn.execute(
            'INSERT INTO zamkniecie (ksiega, od, "do", utworzono) VALUES (?, ?, ?, ?)',
            ("vat", od, do, "2027-01-02T10:00:00.000Z"),
        )


def test_schemat_po_migracjach_jest_zgodny(k: Kontekst) -> None:
    assert sprawdz_schemat(k.conn) == ()


@pytest.mark.parametrize("rodzaj", list(RodzajWpisu))
def test_kazdy_rodzaj_przechodzi_zapis_i_odczyt(k: Kontekst, rodzaj: RodzajWpisu) -> None:
    wpis_id = _dodaj(k, _wpis(rodzaj=rodzaj))

    wiersze = usluga.ewidencja_okresu(k, OKRES).wiersze
    assert [wiersz.id for wiersz in wiersze] == [wpis_id]
    assert wiersze[0].rodzaj is rodzaj
    assert wiersze[0].kwoty == (KwotaPola("K_19", Decimal("100.00")),)


def test_wpis_w_zamknietym_miesiacu_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    _zamknij_vat(k, "2026-01-01", "2026-12-31")

    with pytest.raises(Odmowa) as blad:
        _dodaj(k, _wpis())

    assert blad.value.kod == "baza.okres_zamkniety"
    assert _liczba_wpisow(k.conn) == 0


def test_storno_w_zamknietym_miesiacu_odmawia_i_nic_nie_zapisuje(k: Kontekst) -> None:
    wpis_id = _dodaj(k, _wpis())
    _zamknij_vat(k, "2026-01-01", "2026-12-31")

    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga.stornuj_wpis(k, wpis_id, "pomyłka")

    assert blad.value.kod == "baza.okres_zamkniety"
    assert _liczba_wpisow(k.conn) == 1


def test_para_ze_stornem_nie_zmienia_sum(k: Kontekst) -> None:
    kwoty = (KwotaPola("K_19", Decimal("100.00")), KwotaPola("K_20", Decimal("23.00")))
    wpis_id = _dodaj(k, _wpis(kwoty=kwoty))
    with transakcja(k.conn):
        usluga.stornuj_wpis(k, wpis_id, "pomyłka")

    ewidencja = usluga.ewidencja_okresu(k, OKRES)

    assert ewidencja.sumy == (KwotaPola("K_19", Decimal("0")), KwotaPola("K_20", Decimal("0")))
    assert usluga.sprzedaz_wpisana(k, OKRES) == ()


def test_drugie_storno_odmawia_indeks(k: Kontekst) -> None:
    wpis_id = _dodaj(k, _wpis())
    with transakcja(k.conn):
        usluga.stornuj_wpis(k, wpis_id, "pierwsze")

    # Wyzwalacz odmawia zamiany chronionego wpisu, a usługa zgłasza to jako Odmowa z kodem wyzwalacza.
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga.stornuj_wpis(k, wpis_id, "drugie")

    assert blad.value.kod == "baza.podmiana"


def test_brak_pola_w_przepisach_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga.dodaj_wpis(k, _wpis(kwoty=(KwotaPola("K_99", Decimal("1.00")),)))

    assert blad.value.kod == "vat.pole_nieznane"
    assert blad.value.pole == "kwoty.0.pole"


def test_czesciowe_odliczenie_bez_proporcji_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga.dodaj_wpis(k, _wpis(prawo=PrawoOdliczenia.CZESCIOWE))

    assert blad.value.kod == "vat.wpis_bez_proporcji"


def test_waluta_obca_bez_kursu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga.dodaj_wpis(k, _wpis(waluta="EUR"))

    assert blad.value.kod == "vat.wpis_bez_kursu"


def test_storno_nieistniejacego_wpisu_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga.stornuj_wpis(k, 999, "pomyłka")

    assert blad.value.kod == "vat.wpis_nie_istnieje"


def test_wycofanie_przekazania_odmawia(k: Kontekst) -> None:
    wpis_id = _dodaj(k, _wpis(dowod="PREZENT-2026-01-05"))

    with pytest.raises(Odmowa) as blad, transakcja(k.conn):
        usluga.wycofaj_wpis(k, WycofajWpis(wpis_id, "pomyłka"))

    assert blad.value.kod == "vat.wpis_prezentu"


def test_wycofanie_po_potwierdzeniu_stornuje_wpis(k: Kontekst) -> None:
    wpis_id = _dodaj(k, _wpis())
    polecenie = WycofajWpis(wpis_id, "pomyłka")
    potwierdzony = replace(k, potwierdzony_podglad=skrot(usluga.podglad_wycofaj_wpis(k, polecenie)))

    with transakcja(k.conn):
        storno = usluga.wycofaj_wpis(potwierdzony, polecenie)

    assert storno.storno_do == wpis_id
    assert usluga.powod_nie_wycofac(k, wpis_id) == "Ten wpis jest już wycofany."


def test_cechy_czynnej_biora_ostatnia_czesc_z_czynnym_vat(k: Kontekst) -> None:
    czynna = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
    zwolniona = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
    firma = Firma(
        id="f1",
        nazwa="Firma testowa",
        okresy=(
            OkresCech(Okno(date(2026, 1, 1), date(2026, 6, 30)), czynna),
            OkresCech(Okno(date(2026, 7, 1), None), zwolniona),
        ),
    )
    testowa = replace(k, firma=firma)

    assert cechy_czynnej(testowa, Okres.rok(2026)) == czynna
    with pytest.raises(Odmowa) as blad:
        cechy_czynnej(testowa, Okres(date(2026, 7, 1), date(2026, 12, 31)))
    assert blad.value.kod == "vat.tylko_czynny"
