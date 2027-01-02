"""Dane kontrahenta z REGON w usłudze: odpowiedź, środowisko, uwagi, brak podmiotu, brak klucza i brak połączenia."""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import httpx
import pytest

from eliczydlo.moduly.rdzen.dane_gus import DaneZRejestru, PobierzZRejestru, UstawZrodloGus
from eliczydlo.moduly.rdzen.operacje_gus import adres_dodania
from eliczydlo.moduly.rdzen.port_regon import PortRegonBir
from eliczydlo.moduly.rdzen.usluga_gus import dane_z_rejestru, ustaw_zrodlo_gus
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.porty import OdpowiedzRegon, PortRegon, SrodowiskoRegon
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy
from tests.atrapy.porty import AtrapaRegon, atrapy_portow

NIP_FIRMY = "1122004005"
NIP_KONTRAHENTA = "1234563218"
# Cyfra kontrolna się nie zgadza (poprawna byłaby 8), więc usługa ma odmówić przed zapytaniem.
NIP_BLEDNY = "1234563219"
KLUCZ_FIKCYJNY = "FIKCYJNY-KLUCZ-TESTOWY-0001"

FIRMA = OdpowiedzRegon(
    znaleziony=True,
    nazwa="Alfa Sp. z o.o.",
    adres="ul. Kwiatowa 1, 00-001 Warszawa",
    regon="123456785",
    zakonczona=None,
)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "gus.sqlite")
    yield polaczenie
    polaczenie.close()


def _config(tmp_path: Path, *, z_kluczem: bool = True) -> Path:
    if z_kluczem:
        katalog = tmp_path / "sekrety" / NIP_FIRMY
        katalog.mkdir(parents=True)
        (katalog / "klucz-gus.txt").write_text(KLUCZ_FIKCYJNY + "\n", encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text(
        f'[firma]\nnip = "{NIP_FIRMY}"\n\n[sekrety]\nzrodlo = "dpapi"\nkatalog = "sekrety"\n',
        encoding="utf-8",
    )
    return config


def _kontekst(conn: sqlite3.Connection, config: Path, regon: PortRegon) -> Kontekst:
    return dataclasses.replace(kontekst_testowy(conn), config=config, porty=atrapy_portow(regon=regon))


def _liczniki(conn: sqlite3.Connection) -> tuple[int, int]:
    dziennik: int = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen").fetchone()[0]
    kontrahenci: int = conn.execute("SELECT COUNT(*) FROM kontrahent").fetchone()[0]
    return dziennik, kontrahenci


def _zakazana_siec(zadanie: httpx.Request) -> httpx.Response:
    raise AssertionError("bez klucza port nie może łączyć się z siecią")


def _brak_polaczenia(zadanie: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("brak połączenia z usługą", request=zadanie)


def test_g01_odpowiedz_prawdziwego_rejestru_bez_zapisu(conn: sqlite3.Connection, tmp_path: Path) -> None:
    atrapa = AtrapaRegon(odpowiedz=FIRMA)
    k = _kontekst(conn, _config(tmp_path), atrapa)
    przed = _liczniki(conn)

    wynik = dane_z_rejestru(k, PobierzZRejestru(NIP_KONTRAHENTA))

    assert wynik == DaneZRejestru(
        nip=NIP_KONTRAHENTA,
        srodowisko=SrodowiskoRegon.PRAWDZIWE,
        nazwa="Alfa Sp. z o.o.",
        adres="ul. Kwiatowa 1, 00-001 Warszawa",
        regon="123456785",
        zakonczona=None,
        uwagi=(),
    )
    assert atrapa.szukania == [(NIP_KONTRAHENTA, SrodowiskoRegon.PRAWDZIWE)]
    assert _liczniki(conn) == przed
    assert adres_dodania(wynik) == (
        "/op/rdzen/kontrahent_dodaj?kraj=PL&nip=1234563218&nazwa=Alfa+Sp.+z+o.o."
        "&adres=ul.+Kwiatowa+1%2C+00-001+Warszawa"
    )


def test_g02_probne_daje_uwage_o_danych_probnych(conn: sqlite3.Connection, tmp_path: Path) -> None:
    atrapa = AtrapaRegon(odpowiedz=FIRMA)
    k = _kontekst(conn, _config(tmp_path), atrapa)
    ustaw_zrodlo_gus(k, UstawZrodloGus(SrodowiskoRegon.PROBNE))

    wynik = dane_z_rejestru(k, PobierzZRejestru(NIP_KONTRAHENTA))

    assert wynik.srodowisko is SrodowiskoRegon.PROBNE
    assert wynik.uwagi == ("To są dane próbne, nie z prawdziwego rejestru.",)
    assert atrapa.szukania == [(NIP_KONTRAHENTA, SrodowiskoRegon.PROBNE)]


def test_g03_zakonczona_firma_daje_uwage_z_data(conn: sqlite3.Connection, tmp_path: Path) -> None:
    atrapa = AtrapaRegon(odpowiedz=dataclasses.replace(FIRMA, zakonczona=date(2026, 3, 31)))
    k = _kontekst(conn, _config(tmp_path), atrapa)

    wynik = dane_z_rejestru(k, PobierzZRejestru(NIP_KONTRAHENTA))

    assert wynik.zakonczona == date(2026, 3, 31)
    assert wynik.uwagi == ("Ta firma zakończyła działalność 31.03.2026.",)


def test_g04_zly_nip_odmawia_bez_zapytania(conn: sqlite3.Connection, tmp_path: Path) -> None:
    atrapa = AtrapaRegon(odpowiedz=FIRMA)
    k = _kontekst(conn, _config(tmp_path), atrapa)

    with pytest.raises(Odmowa) as blad:
        dane_z_rejestru(k, PobierzZRejestru(NIP_BLEDNY))

    assert blad.value.kod == "rdzen.nip_bledny"
    assert blad.value.pole == "nip"
    assert atrapa.szukania == []


def test_g06_bez_ustawienia_prawdziwy_a_po_ustawieniu_probny(conn: sqlite3.Connection, tmp_path: Path) -> None:
    atrapa = AtrapaRegon(odpowiedz=FIRMA)
    k = _kontekst(conn, _config(tmp_path), atrapa)

    assert dane_z_rejestru(k, PobierzZRejestru(NIP_KONTRAHENTA)).srodowisko is SrodowiskoRegon.PRAWDZIWE

    przed = _liczniki(conn)
    ustaw_zrodlo_gus(k, UstawZrodloGus(SrodowiskoRegon.PROBNE))
    assert _liczniki(conn)[0] == przed[0] + 1, "zmiana rejestru idzie do dziennika"
    assert dane_z_rejestru(k, PobierzZRejestru(NIP_KONTRAHENTA)).srodowisko is SrodowiskoRegon.PROBNE


def test_brak_podmiotu_odmawia_gus_nie_ma(conn: sqlite3.Connection, tmp_path: Path) -> None:
    atrapa = AtrapaRegon(
        odpowiedz=OdpowiedzRegon(znaleziony=False, nazwa=None, adres=None, regon=None, zakonczona=None)
    )
    k = _kontekst(conn, _config(tmp_path), atrapa)

    with pytest.raises(Odmowa) as blad:
        dane_z_rejestru(k, PobierzZRejestru(NIP_KONTRAHENTA))

    assert blad.value.kod == "rdzen.gus_nie_ma"
    assert blad.value.pole == "nip"


def test_brak_klucza_odmawia_przed_siecia(conn: sqlite3.Connection, tmp_path: Path) -> None:
    config = _config(tmp_path, z_kluczem=False)
    k = _kontekst(conn, config, PortRegonBir(config, httpx.MockTransport(_zakazana_siec)))

    with pytest.raises(Odmowa) as blad:
        dane_z_rejestru(k, PobierzZRejestru(NIP_KONTRAHENTA))

    assert blad.value.kod == "rdzen.gus_brak_klucza"


def test_usluga_niedostepna_odmawia_brakiem_polaczenia(conn: sqlite3.Connection, tmp_path: Path) -> None:
    config = _config(tmp_path)
    k = _kontekst(conn, config, PortRegonBir(config, httpx.MockTransport(_brak_polaczenia)))

    with pytest.raises(Odmowa) as blad:
        dane_z_rejestru(k, PobierzZRejestru(NIP_KONTRAHENTA))

    assert blad.value.kod == "rdzen.gus_brak_polaczenia"


@pytest.mark.parametrize(
    "kod",
    ["rdzen.gus_brak_klucza", "rdzen.gus_zly_klucz", "rdzen.gus_brak_polaczenia", "rdzen.gus_zla_odpowiedz"],
)
def test_usluga_oddaje_kod_odmowy_z_portu_bez_zmian(conn: sqlite3.Connection, tmp_path: Path, kod: str) -> None:
    atrapa = AtrapaRegon(blad=Odmowa(kod=kod, komunikat="komunikat", co_dalej="dalej"))
    k = _kontekst(conn, _config(tmp_path), atrapa)

    with pytest.raises(Odmowa) as blad:
        dane_z_rejestru(k, PobierzZRejestru(NIP_KONTRAHENTA))

    assert blad.value.kod == kod


def test_g10_komunikat_odmowy_i_dziennik_bez_klucza(conn: sqlite3.Connection, tmp_path: Path) -> None:
    config = _config(tmp_path)
    k = _kontekst(conn, config, PortRegonBir(config, httpx.MockTransport(_brak_polaczenia)))
    przed = _liczniki(conn)

    with pytest.raises(Odmowa) as blad:
        dane_z_rejestru(k, PobierzZRejestru(NIP_KONTRAHENTA))

    assert KLUCZ_FIKCYJNY not in str(blad.value)
    assert _liczniki(conn) == przed
