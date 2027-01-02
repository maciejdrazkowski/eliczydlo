"""Kontrahenci: numer i identyfikator, wpis bez numeru, wycofanie, wyszukiwanie, kolejność i odmowy."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen.dane_kontrahent import (
    DodajKontrahenta,
    PokazKontrahentow,
    PrzywrocKontrahenta,
    WycofajKontrahenta,
    ZmienKontrahenta,
    ZnajdzKontrahentow,
)
from eliczydlo.moduly.rdzen.operacje_kontrahent import OPERACJE_KONTRAHENTOW
from eliczydlo.moduly.rdzen.usluga_kontrahent import (
    KODY_ODMOW,
    dodaj_kontrahenta,
    dodaj_kontrahenta_w_transakcji,
    kontrahent,
    kontrahent_po_identyfikatorze,
    kontrahent_po_nip,
    kontrahenci,
    przywroc_kontrahenta,
    wycofaj_kontrahenta,
    zmien_kontrahenta,
    znajdz_kontrahentow,
)
from eliczydlo.operacje.deklaracja import WynikLista
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import BladTransakcji, transakcja
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

# NIP 1234563218 ma poprawną cyfrę kontrolną (suma 118, 118 mod 11 = 8), tak jak w testach osób.
NIP_ALFA = "1234563218"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "kontrahenci.sqlite")
    yield polaczenie
    polaczenie.close()


def _pl(nip: str | None = NIP_ALFA, *, nazwa: str = "Alfa Sp. z o.o.", powiazany: bool | None = None) -> DodajKontrahenta:
    return DodajKontrahenta(
        nip=nip,
        kraj="PL",
        numer_zagraniczny=None,
        nazwa=nazwa,
        adres=None,
        powiazany=powiazany,
    )


def _zagraniczny(
    kraj: str = "DE", numer: str | None = "123456789", nazwa: str = "Muller GmbH"
) -> DodajKontrahenta:
    return DodajKontrahenta(
        nip=None,
        kraj=kraj,
        numer_zagraniczny=numer,
        nazwa=nazwa,
        adres=None,
        powiazany=None,
    )


def _bez_numeru(
    nazwa: str = "  Anna   Nowak ", adres: str | None = "ul. Długa 1", kraj: str = "PL"
) -> DodajKontrahenta:
    return DodajKontrahenta(
        nip=None,
        kraj=kraj,
        numer_zagraniczny=None,
        nazwa=nazwa,
        adres=adres,
        powiazany=None,
        bez_numeru=True,
    )


def test_kraj_pl_tworzy_identyfikator_z_nipu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _pl())
    wpis = kontrahent(k, kontrahent_id)
    # Identyfikator to PL i NIP bez dodatkowych znaków, a numer to sam NIP.
    assert wpis.identyfikator == "PL1234563218"
    assert wpis.kraj == "PL"
    assert wpis.numer == "1234563218"
    assert wpis.nip == "1234563218"
    assert wpis.nazwa == "Alfa Sp. z o.o."
    assert wpis.adres is None
    assert wpis.powiazany is None
    assert wpis.wycofany is False
    po_nip = kontrahent_po_nip(k, NIP_ALFA)
    assert po_nip is not None
    assert po_nip.id == kontrahent_id


def test_pl_z_blednym_nipem_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, _pl(nip="1234563219"))
    assert blad.value.kod == "rdzen.nip_bledny"
    assert blad.value.pole == "nip"


def test_pl_bez_nipu_odmawia_brakiem_numeru(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, _pl(nip=None))
    assert blad.value.kod == "rdzen.kontrahent_brak_numeru"
    assert blad.value.pole == "nip"


def test_pl_z_numerem_zagranicznym_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    p = DodajKontrahenta(
        nip=NIP_ALFA,
        kraj="PL",
        numer_zagraniczny="123",
        nazwa="Alfa",
        adres=None,
        powiazany=None,
    )
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, p)
    assert blad.value.kod == "rdzen.kontrahent_zly_numer"
    assert blad.value.pole == "numer_zagraniczny"


def test_zagraniczny_identyfikator_bez_spacji_wielkimi_literami(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _zagraniczny(kraj="de", numer=" 123 456 789 "))
    wpis = kontrahent(k, kontrahent_id)
    assert wpis.identyfikator == "DE123456789"
    assert wpis.kraj == "DE"
    assert wpis.numer == "123456789"
    assert wpis.nip is None
    # Wyszukanie po identyfikatorze pomija spacje i małe litery w zapytaniu.
    znaleziony = kontrahent_po_identyfikatorze(k, " de 123 456 789 ")
    assert znaleziony is not None
    assert znaleziony.id == kontrahent_id


def test_zagraniczny_z_nipem_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    p = DodajKontrahenta(
        nip=NIP_ALFA,
        kraj="DE",
        numer_zagraniczny="123456789",
        nazwa="Muller",
        adres=None,
        powiazany=None,
    )
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, p)
    assert blad.value.kod == "rdzen.kontrahent_zly_numer"
    assert blad.value.pole == "nip"


def test_zagraniczny_bez_numeru_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, _zagraniczny(numer=None))
    assert blad.value.kod == "rdzen.kontrahent_brak_numeru"
    assert blad.value.pole == "numer_zagraniczny"


@pytest.mark.parametrize("kraj", ["DEU", "1A", "D", " ", "ß"])
def test_kod_kraju_dwie_litery(conn: sqlite3.Connection, kraj: str) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, _zagraniczny(kraj=kraj))
    assert blad.value.kod == "rdzen.kontrahent_kraj"
    assert blad.value.pole == "kraj"


def test_drugi_wpis_tego_samego_nipu_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    dodaj_kontrahenta(k, _pl())
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, _pl(nazwa="Inna nazwa"))
    assert blad.value.kod == "rdzen.kontrahent_juz_jest"
    assert blad.value.pole == "nip"


def test_dodanie_numeru_wycofanego_kontrahenta_odmawia_ze_wskazaniem_przywrocenia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _pl())
    wycofaj_kontrahenta(k, WycofajKontrahenta(id=kontrahent_id))
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, _pl())
    assert blad.value.kod == "rdzen.kontrahent_juz_jest"
    assert blad.value.co_dalej == "Wybierz go z listy albo przywróć."


def test_osoba_bez_numeru_ma_identyfikator_z_nazwa_i_adresem(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _bez_numeru())
    wpis = kontrahent(k, kontrahent_id)
    # Nazwa i adres idą małymi literami, z pojedynczymi spacjami. Nazwa w polu zostaje tylko przycięta.
    assert wpis.identyfikator == "PL-BN:anna nowak|ul. długa 1"
    assert wpis.numer == ""
    assert wpis.nip is None
    assert wpis.nazwa == "Anna   Nowak"


def test_druga_osoba_o_tej_samej_nazwie_i_adresie_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    dodaj_kontrahenta(k, _bez_numeru())
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, _bez_numeru(nazwa="ANNA  nowak", adres="UL. DŁUGA 1"))
    assert blad.value.kod == "rdzen.kontrahent_juz_jest"
    assert blad.value.pole == "nazwa"


def test_osoba_bez_numeru_o_innym_adresie_to_osobny_wpis(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    pierwszy = dodaj_kontrahenta(k, _bez_numeru())
    drugi = dodaj_kontrahenta(k, _bez_numeru(adres="ul. Krótka 2"))
    assert pierwszy != drugi


def test_osoba_bez_numeru_z_numerem_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    p = DodajKontrahenta(
        nip=NIP_ALFA,
        kraj="PL",
        numer_zagraniczny=None,
        nazwa="Anna",
        adres=None,
        powiazany=None,
        bez_numeru=True,
    )
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, p)
    assert blad.value.kod == "rdzen.kontrahent_zly_numer"
    assert blad.value.pole == "nip"


def test_osoba_bez_numeru_musi_mieć_nazwe(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        dodaj_kontrahenta(k, _bez_numeru(nazwa="   "))
    assert blad.value.kod == "rdzen.kontrahent_brak_nazwy"
    assert blad.value.pole == "nazwa"


def test_powiazany_brak_odpowiedzi_to_none_a_nie_nie(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    bez_odpowiedzi = dodaj_kontrahenta(k, _pl(powiazany=None))
    przeczenie = dodaj_kontrahenta(
        k,
        DodajKontrahenta(
            nip=None,
            kraj="DE",
            numer_zagraniczny="111111",
            nazwa="Nie",
            adres=None,
            powiazany=False,
        ),
    )
    assert kontrahent(k, bez_odpowiedzi).powiazany is None
    assert kontrahent(k, przeczenie).powiazany is False


def test_zmien_zmienia_dane_ale_nie_numeru(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _pl())
    zmien_kontrahenta(
        k,
        ZmienKontrahenta(id=kontrahent_id, nazwa="Beta", adres="ul. Nowa 5", powiazany=True),
    )
    wpis = kontrahent(k, kontrahent_id)
    assert wpis.nazwa == "Beta"
    assert wpis.adres == "ul. Nowa 5"
    assert wpis.powiazany is True
    assert wpis.nip == NIP_ALFA
    assert wpis.identyfikator == "PL1234563218"
    zapisy = dziennik.wpisy_wiersza(conn, "kontrahent", kontrahent_id)
    assert [zapis.operacja for zapis in zapisy] == ["rdzen.kontrahent_dodaj", "rdzen.kontrahent_zmien"]


def test_wycofanie_ukrywa_wpis_i_przywrocenie_go_przywraca(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _pl())
    wycofaj_kontrahenta(k, WycofajKontrahenta(id=kontrahent_id))
    assert kontrahent(k, kontrahent_id).wycofany is True
    assert kontrahenci(k, PokazKontrahentow(z_wycofanymi=False)).wiersze == ()
    pokazani = kontrahenci(k, PokazKontrahentow(z_wycofanymi=True)).wiersze
    assert [wpis.id for wpis in pokazani] == [kontrahent_id]
    # Wycofany nadal jest w kartotece, bo po numerze trzeba go znaleźć przy próbie dodania.
    po_nip = kontrahent_po_nip(k, NIP_ALFA)
    assert po_nip is not None
    assert po_nip.wycofany is True
    przywroc_kontrahenta(k, PrzywrocKontrahenta(id=kontrahent_id))
    assert kontrahent(k, kontrahent_id).wycofany is False
    assert [wpis.id for wpis in kontrahenci(k, PokazKontrahentow(z_wycofanymi=False)).wiersze] == [kontrahent_id]


def test_wycofanie_dwa_razy_i_przywrocenie_aktywnego_odmawiaja(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _pl())
    with pytest.raises(Odmowa) as blad:
        przywroc_kontrahenta(k, PrzywrocKontrahenta(id=kontrahent_id))
    assert blad.value.kod == "rdzen.kontrahent_stan_juz_jest"
    wycofaj_kontrahenta(k, WycofajKontrahenta(id=kontrahent_id))
    with pytest.raises(Odmowa) as drugi:
        wycofaj_kontrahenta(k, WycofajKontrahenta(id=kontrahent_id))
    assert drugi.value.kod == "rdzen.kontrahent_stan_juz_jest"


def test_nieistniejacy_kontrahent_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as odczyt:
        kontrahent(k, 999)
    assert odczyt.value.kod == "rdzen.kontrahenta_nie_ma"
    assert odczyt.value.pole == "id"
    with pytest.raises(Odmowa) as zmiana:
        zmien_kontrahenta(k, ZmienKontrahenta(id=999, nazwa="X", adres=None, powiazany=None))
    assert zmiana.value.kod == "rdzen.kontrahenta_nie_ma"
    with pytest.raises(Odmowa) as wycofanie:
        wycofaj_kontrahenta(k, WycofajKontrahenta(id=999))
    assert wycofanie.value.kod == "rdzen.kontrahenta_nie_ma"


def test_po_identyfikatorze_bez_trafienia_daje_brak(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    assert kontrahent_po_identyfikatorze(k, "DE000") is None


def test_znajdz_ignoruje_wielkosc_liter_i_polskie_znaki(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    dodaj_kontrahenta(k, _pl(nazwa="Żółw Sp. z o.o."))
    dodaj_kontrahenta(k, _zagraniczny(nazwa="Müller GmbH"))
    wynik = znajdz_kontrahentow(k, ZnajdzKontrahentow(tekst="ZÓŁW", limit=10))
    assert [trafienie.nazwa for trafienie in wynik] == ["Żółw Sp. z o.o."]
    assert wynik[0].nip == NIP_ALFA
    wynik_muller = znajdz_kontrahentow(k, ZnajdzKontrahentow(tekst="MULLER", limit=10))
    assert [trafienie.nazwa for trafienie in wynik_muller] == ["Müller GmbH"]
    # Kontrahent z numerem zagranicznym nie ma NIP-u, więc pole zostaje puste.
    assert wynik_muller[0].nip is None


def test_znajdz_szuka_w_identyfikatorze_i_w_adresie_osoby_bez_numeru(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _bez_numeru(nazwa="Anna Nowak", adres="ul. Długa 1"))
    po_adresie = znajdz_kontrahentow(k, ZnajdzKontrahentow(tekst="dluga", limit=10))
    assert [trafienie.id for trafienie in po_adresie] == [kontrahent_id]
    assert po_adresie[0].nazwa == "Anna Nowak"
    assert po_adresie[0].nip is None


def test_pusta_nazwa_w_bazie_pokazuje_sie_jako_identyfikator(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _zagraniczny(kraj="FR", numer="12345", nazwa=""))
    wynik = znajdz_kontrahentow(k, ZnajdzKontrahentow(tekst="fr123", limit=10))
    assert len(wynik) == 1
    assert wynik[0].id == kontrahent_id
    assert wynik[0].nazwa == "FR12345"


def test_znajdz_sortuje_po_nazwie_po_uproszczeniu_a_potem_po_id(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    beta = dodaj_kontrahenta(k, _zagraniczny(numer="111111", nazwa="Beta Sp."))
    alfa_wielka = dodaj_kontrahenta(k, _zagraniczny(numer="222222", nazwa="Alfa Sp."))
    alfa_mala = dodaj_kontrahenta(k, _zagraniczny(numer="333333", nazwa="alfa sp."))
    wynik = znajdz_kontrahentow(k, ZnajdzKontrahentow(tekst="sp.", limit=10))
    # "Alfa Sp." i "alfa sp." mają po uproszczeniu tę samą nazwę, więc rozstrzyga numer wpisu.
    assert [trafienie.id for trafienie in wynik] == [alfa_wielka, alfa_mala, beta]
    najwyzej_dwa = znajdz_kontrahentow(k, ZnajdzKontrahentow(tekst="sp.", limit=2))
    assert [trafienie.id for trafienie in najwyzej_dwa] == [alfa_wielka, alfa_mala]


def test_znajdz_pusty_tekst_i_zerowy_limit_daja_pusto(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    dodaj_kontrahenta(k, _pl())
    assert znajdz_kontrahentow(k, ZnajdzKontrahentow(tekst="   ", limit=10)) == ()
    assert znajdz_kontrahentow(k, ZnajdzKontrahentow(tekst="alfa", limit=0)) == ()


def test_wycofany_nie_trafia_w_wyszukiwaniu(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _pl())
    wycofaj_kontrahenta(k, WycofajKontrahenta(id=kontrahent_id))
    assert znajdz_kontrahentow(k, ZnajdzKontrahentow(tekst="alfa", limit=10)) == ()


def test_dodanie_w_transakcji_wymaga_otwartego_bloku(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(BladTransakcji):
        dodaj_kontrahenta_w_transakcji(k, _pl())
    with transakcja(conn):
        kontrahent_id = dodaj_kontrahenta_w_transakcji(k, _pl())
    assert kontrahent(k, kontrahent_id).identyfikator == "PL1234563218"


def test_lista_kontrahentow_bez_wycofanych_i_z_nimi_w_kolejnosci_numerow(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    pierwszy = dodaj_kontrahenta(k, _pl())
    drugi = dodaj_kontrahenta(k, _zagraniczny(numer="111111", nazwa="Beta"))
    wycofaj_kontrahenta(k, WycofajKontrahenta(id=pierwszy))
    assert [wpis.id for wpis in kontrahenci(k, PokazKontrahentow(z_wycofanymi=False)).wiersze] == [drugi]
    assert [wpis.id for wpis in kontrahenci(k, PokazKontrahentow(z_wycofanymi=True)).wiersze] == [pierwszy, drugi]


def test_dodanie_zapisuje_wpis_w_dzienniku(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(k, _pl())
    zapisy = dziennik.wpisy_wiersza(conn, "kontrahent", kontrahent_id)
    assert [zapis.operacja for zapis in zapisy] == ["rdzen.kontrahent_dodaj"]


def test_kody_odmow_zawieraja_kody_kontrahentow() -> None:
    kody_kontrahentow = {
        "rdzen.nip_bledny",
        "rdzen.kontrahent_kraj",
        "rdzen.kontrahent_brak_numeru",
        "rdzen.kontrahent_zly_numer",
        "rdzen.kontrahent_brak_nazwy",
        "rdzen.kontrahent_juz_jest",
        "rdzen.kontrahent_stan_juz_jest",
        "rdzen.kontrahenta_nie_ma",
    }
    assert kody_kontrahentow == set(KODY_ODMOW)


def test_zmiana_nazwy_nie_kasuje_adresu_ani_powiazania(conn: sqlite3.Connection) -> None:
    # Przypadek z recenzji r059: kontrahent z adresem i powiązaniem, w formularzu poprawiona tylko nazwa
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(
        k,
        DodajKontrahenta(
            nip=NIP_ALFA,
            kraj="PL",
            numer_zagraniczny=None,
            nazwa="Alfa sp. z o.o.",
            adres="ul. Długa 1",
            powiazany=True,
        ),
    )
    zmien_kontrahenta(k, ZmienKontrahenta(id=kontrahent_id, nazwa="Alfa Sp. z o.o.", adres=None, powiazany=None))
    wynik = kontrahent(k, kontrahent_id)
    assert wynik.nazwa == "Alfa Sp. z o.o."
    assert wynik.adres == "ul. Długa 1"
    assert wynik.powiazany is True


def test_zmiana_zapisuje_wpisane_adres_i_powiazanie(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    kontrahent_id = dodaj_kontrahenta(
        k,
        DodajKontrahenta(nip=NIP_ALFA, kraj="PL", numer_zagraniczny=None, nazwa="Alfa", adres="ul. Długa 1", powiazany=True),
    )
    zmien_kontrahenta(k, ZmienKontrahenta(id=kontrahent_id, nazwa="Alfa", adres="ul. Krótka 2", powiazany=False))
    wynik = kontrahent(k, kontrahent_id)
    assert wynik.adres == "ul. Krótka 2"
    assert wynik.powiazany is False


def test_wiersz_listy_przenosi_do_zmiany_nazwe_adres_i_powiazanie() -> None:
    wynik = OPERACJE_KONTRAHENTOW[0].wynik
    assert isinstance(wynik, WynikLista)
    zmien = next(czynnosc for czynnosc in wynik.czynnosci if czynnosc.operacja == "rdzen.kontrahent_zmien")
    assert dict(zmien.z_wiersza) == {"id": "id", "nazwa": "nazwa", "adres": "adres", "powiazany": "powiazany"}


def test_operacje_kontrahentow_maja_klucze_i_cofniecia_z_opisu() -> None:
    assert [operacja.klucz for operacja in OPERACJE_KONTRAHENTOW] == [
        "rdzen.kontrahenci",
        "rdzen.kontrahent_dodaj",
        "rdzen.kontrahent_zmien",
        "rdzen.kontrahent_wycofaj",
        "rdzen.kontrahent_przywroc",
    ]
    assert [operacja.cofniecie for operacja in OPERACJE_KONTRAHENTOW[1:]] == [
        "Wycofaj kontrahenta.",
        "Zapisz poprzednie dane.",
        "Przywróć kontrahenta.",
        "Wycofaj kontrahenta.",
    ]
