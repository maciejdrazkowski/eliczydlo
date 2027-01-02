"""Koszty samochodów osobowych CIT: przykłady odpisu SO, składki SU, opłat SL i używania SZ oraz usługa SS.

Oczekiwane wartości są przepisane z przykładów samochodów CIT, bez poprawek. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import usluga_roznice
from eliczydlo.moduly.cit import usluga_rok
from eliczydlo.moduly.cit import usluga_samochody as usluga
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_roznice import CharakterRoznicy, KategoriaNkup
from eliczydlo.moduly.cit.dane_samochody import (
    DaneOplatySamochodu,
    DaneSamochodOdpis,
    DaneUbezpieczeniaSamochodu,
    DaneUzywaniaSamochodu,
    DodajKosztSamochodu,
    DowodEmisji,
    KategoriaSamochodu,
    RodzajKosztuSamochodu,
    RodzajUmowySamochodu,
    ZapiszDowodSamochodu,
)
from eliczydlo.moduly.cit.operacje_samochody import OPERACJE_SAMOCHOD
from eliczydlo.moduly.cit.reguly_samochody import (
    WYBOR_SAMOCHOD_ODPIS,
    WYBOR_SAMOCHOD_OPLATY,
    WYBOR_SAMOCHOD_UBEZPIECZENIE,
    WYBOR_SAMOCHOD_UZYWANIE,
)
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
_NA_DZIEN = date(2026, 12, 31)

E = KategoriaSamochodu.ELEKTRYCZNY_WODOROWY
NN = KategoriaSamochodu.NISKOEMISYJNY
PO = KategoriaSamochodu.POZOSTALY
CEP = DowodEmisji.CEP


def _licz(wybor, dane):  # type: ignore[no-untyped-def]
    return policz(wybor, dane, cechy=SPOLKA_CIT, na_dzien=_NA_DZIEN, przepisy=wczytaj_przepisy())


def _odpis(
    wartosc: str,
    odpis: str,
    kategoria: KategoriaSamochodu,
    wprowadzono: date,
    najem: bool = False,
    dowod: DowodEmisji | None = None,
    zgoda: bool | None = None,
) -> DaneSamochodOdpis:
    return DaneSamochodOdpis(
        wartosc_poczatkowa=Decimal(wartosc),
        odpis=Decimal(odpis),
        kategoria=kategoria,
        data_wprowadzenia=wprowadzono,
        oddawany_w_najem=najem,
        dowod_emisji=dowod,
        elektryczny_po_zgodzie_ke=zgoda,
    )


# SO-01 do SO-12: odpis z limitem wartości, art. 16 ust. 1 pkt 4 i ust. 5b.
@pytest.mark.parametrize(
    ("dane", "koszt", "nkup"),
    [
        pytest.param(_odpis("200000", "40000", PO, date(2026, 1, 1)), "20000.00", "20000.00", id="SO-01"),
        pytest.param(_odpis("200000", "40000", PO, date(2025, 12, 31)), "30000.00", "10000.00", id="SO-02"),
        pytest.param(
            _odpis("200000", "40000", NN, date(2026, 2, 2), dowod=CEP), "30000.00", "10000.00", id="SO-03",
        ),
        pytest.param(_odpis("300000", "60000", E, date(2026, 2, 2)), "45000.00", "15000.00", id="SO-04"),
        pytest.param(_odpis("100000", "20000", PO, date(2026, 1, 1)), "20000.00", "0.00", id="SO-05"),
        pytest.param(_odpis("99999", "20000", PO, date(2026, 1, 1)), "20000.00", "0.00", id="SO-06"),
        pytest.param(_odpis("100001", "20000", PO, date(2026, 1, 1)), "19999.80", "0.20", id="SO-07"),
        pytest.param(
            _odpis("200000", "40000", PO, date(2026, 1, 1), najem=True), "40000.00", "0.00", id="SO-08",
        ),
        pytest.param(
            _odpis("200000", "40000", E, date(2020, 6, 1), zgoda=False), "30000.00", "10000.00", id="SO-11",
        ),
        pytest.param(_odpis("200000", "40000", NN, date(2025, 12, 31)), "30000.00", "10000.00", id="SO-12"),
    ],
)
def test_odpis_z_limitem(dane: DaneSamochodOdpis, koszt: str, nkup: str) -> None:
    wynik = _licz(WYBOR_SAMOCHOD_ODPIS, dane)
    assert wynik.kwota("odpis_koszt").wartosc == Decimal(koszt)
    assert wynik.kwota("odpis_nkup").wartosc == Decimal(nkup)


def test_so_01_limit_pozostaly_to_100000() -> None:
    wynik = _licz(WYBOR_SAMOCHOD_ODPIS, _odpis("200000", "40000", PO, date(2026, 1, 1)))
    assert wynik.kwota("limit").wartosc == Decimal("100000.00")


def test_so_08_najem_nie_tworzy_limitu() -> None:
    wynik = _licz(WYBOR_SAMOCHOD_ODPIS, _odpis("200000", "40000", PO, date(2026, 1, 1), najem=True))
    with pytest.raises(KeyError):
        wynik.kwota("limit")


def test_so_09_niskoemisyjny_bez_dowodu_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_SAMOCHOD_ODPIS, _odpis("200000", "40000", NN, date(2026, 2, 2)))
    assert blad.value.kod == "cit.samochod_bez_dowodu"
    assert blad.value.pole == "dowod_emisji"


def test_so_10_elektryczny_dawny_bez_zgody_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_SAMOCHOD_ODPIS, _odpis("200000", "40000", E, date(2020, 6, 1)))
    assert blad.value.kod == "cit.samochod_elektryczny_dawny"
    assert blad.value.pole == "elektryczny_po_zgodzie_ke"


def test_odpis_z_zerowa_wartoscia_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_SAMOCHOD_ODPIS, _odpis("0", "40000", PO, date(2026, 1, 1)))
    assert blad.value.kod == "cit.samochod_wartosc"


# SU-01 do SU-05: składka ponad limit 150 000 zł, art. 16 ust. 1 pkt 49.
@pytest.mark.parametrize(
    ("wartosc", "koszt", "nkup"),
    [
        pytest.param("200000", "3000.00", "1000.00", id="SU-01"),
        pytest.param("150000", "4000.00", "0.00", id="SU-02"),
        pytest.param("149999", "4000.00", "0.00", id="SU-03"),
        pytest.param("150001", "3999.97", "0.03", id="SU-04"),
    ],
)
def test_skladka_ubezpieczenia(wartosc: str, koszt: str, nkup: str) -> None:
    wynik = _licz(WYBOR_SAMOCHOD_UBEZPIECZENIE, DaneUbezpieczeniaSamochodu(Decimal("4000"), Decimal(wartosc)))
    assert wynik.kwota("skladka_koszt").wartosc == Decimal(koszt)
    assert wynik.kwota("skladka_nkup").wartosc == Decimal(nkup)


def test_su_05_zerowa_wartosc_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_SAMOCHOD_UBEZPIECZENIE, DaneUbezpieczeniaSamochodu(Decimal("4000"), Decimal("0")))
    assert blad.value.kod == "cit.samochod_wartosc"


def _oplata(**zmiany: object) -> DaneOplatySamochodu:
    baza = DaneOplatySamochodu(
        umowa=RodzajUmowySamochodu.LEASING,
        krocej_niz_6_miesiecy=False,
        kategoria=PO,
        dowod_emisji=None,
        splata_wartosci=Decimal("0"),
        pozostala_oplata=Decimal("0"),
        eksploatacja=Decimal("0"),
        wartosc_samochodu=Decimal("200000"),
        wartosc_ubezpieczenia=None,
        uzytek_mieszany=False,
    )
    return replace(baza, **zmiany)  # type: ignore[arg-type]


NAJEM = RodzajUmowySamochodu.NAJEM_LUB_PODOBNA

# SL-01 do SL-08: opłaty leasingu i najmu, art. 16 ust. 1 pkt 49a i ust. 5a do 5e.
@pytest.mark.parametrize(
    ("dane", "koszt", "nkup"),
    [
        pytest.param(
            _oplata(splata_wartosci=Decimal("2000"), pozostala_oplata=Decimal("300")), "1300.00", "1000.00",
            id="SL-01",
        ),
        pytest.param(
            _oplata(umowa=NAJEM, splata_wartosci=Decimal("2000"), pozostala_oplata=Decimal("300")),
            "1150.00", "1150.00", id="SL-02",
        ),
        pytest.param(
            _oplata(kategoria=E, wartosc_samochodu=Decimal("300000"), splata_wartosci=Decimal("4000")),
            "3000.00", "1000.00", id="SL-03",
        ),
        pytest.param(
            _oplata(
                umowa=NAJEM, krocej_niz_6_miesiecy=True, wartosc_ubezpieczenia=Decimal("250000"),
                splata_wartosci=Decimal("1000"),
            ),
            "400.00", "600.00", id="SL-04",
        ),
        pytest.param(
            _oplata(
                splata_wartosci=Decimal("1000"), wartosc_samochodu=Decimal("100000"),
                eksploatacja=Decimal("200"), uzytek_mieszany=True,
            ),
            "1150.00", "50.00", id="SL-06",
        ),
        pytest.param(
            _oplata(splata_wartosci=Decimal("1000"), wartosc_samochodu=Decimal("100001")),
            "999.99", "0.01", id="SL-07",
        ),
        pytest.param(
            _oplata(splata_wartosci=Decimal("1000"), wartosc_samochodu=Decimal("99999")),
            "1000.00", "0.00", id="SL-08",
        ),
    ],
)
def test_oplaty_leasingu_i_najmu(dane: DaneOplatySamochodu, koszt: str, nkup: str) -> None:
    wynik = _licz(WYBOR_SAMOCHOD_OPLATY, dane)
    assert wynik.kwota("oplata_koszt").wartosc == Decimal(koszt)
    assert wynik.kwota("oplata_nkup").wartosc == Decimal(nkup)


def test_sl_05_krotki_najem_bez_wartosci_polisy_to_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(
            WYBOR_SAMOCHOD_OPLATY,
            _oplata(umowa=NAJEM, krocej_niz_6_miesiecy=True, splata_wartosci=Decimal("1000")),
        )
    assert blad.value.kod == "cit.samochod_brak_wartosci_ubezpieczenia"


# SZ-01 do SZ-04: używanie samochodu, art. 16 ust. 1 pkt 51 i ust. 5f, 5g.
@pytest.mark.parametrize(
    ("tylko_firmowo", "ewidencja", "zwolniony", "koszt", "nkup"),
    [
        pytest.param(False, True, False, "750.00", "250.00", id="SZ-01"),
        pytest.param(True, True, False, "1000.00", "0.00", id="SZ-02"),
        pytest.param(True, False, False, "750.00", "250.00", id="SZ-03"),
        pytest.param(True, False, True, "1000.00", "0.00", id="SZ-04"),
    ],
)
def test_uzywanie_samochodu(
    tylko_firmowo: bool, ewidencja: bool, zwolniony: bool, koszt: str, nkup: str
) -> None:
    dane = DaneUzywaniaSamochodu(Decimal("1000"), tylko_firmowo, ewidencja, zwolniony)
    wynik = _licz(WYBOR_SAMOCHOD_UZYWANIE, dane)
    assert wynik.kwota("wydatki_koszt").wartosc == Decimal(koszt)
    assert wynik.kwota("wydatki_nkup").wartosc == Decimal(nkup)


# Usługa na bazie z migracjami. Rok 2026 jest otwarty, a zegar stoi na 30.04.2027.
@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "samochody.sqlite")
    yield polaczenie
    polaczenie.close()


def _otworz(k: Kontekst, nazwa: str, od: date, do: date) -> None:
    ksiegi_usluga.otworz_okres(k, OtworzOkres(nazwa, od, do, RodzajOkresu.ZWYKLY, None, None))


def _opisz(k: Kontekst, rok: date) -> None:
    usluga_rok.opisz_rok(
        k,
        OpiszRok(
            rok=rok,
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(2026, 1, 1),
            numer_roku=1,
        ),
    )


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-samochody",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=wczytaj_przepisy(),
        zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)),
    )
    _otworz(kontekst, "2026", date(2026, 1, 1), date(2026, 12, 31))
    _opisz(kontekst, date(2026, 6, 1))
    return kontekst


def _odmowa_kod(k: Kontekst, funkcja, polecenie) -> str:  # type: ignore[no-untyped-def]
    with pytest.raises(Odmowa) as blad:
        funkcja(k, polecenie)
    return blad.value.kod


def _koszt(rodzaj: RodzajKosztuSamochodu, **zmiany: object) -> DodajKosztSamochodu:
    baza = DodajKosztSamochodu(rodzaj=rodzaj, data_ujecia=date(2026, 6, 30), opis="Koszt samochodu")
    return replace(baza, **zmiany)  # type: ignore[arg-type]


# SS-01: brak części danych dla wybranego rodzaju to odmowa, a nie zerowy koszt.
def test_ss_01_brak_danych_dla_rodzaju_to_odmowa(k: Kontekst) -> None:
    polecenie = _koszt(RodzajKosztuSamochodu.UBEZPIECZENIE, skladka=Decimal("4000"))
    with pytest.raises(Odmowa) as blad:
        usluga.dodaj_koszt_samochodu(k, polecenie)
    assert blad.value.kod == "cit.samochod_brak_danych"
    assert blad.value.pole == "rodzaj"
    assert _brak_roznic(k)


def _brak_roznic(k: Kontekst) -> bool:
    return usluga_roznice.szczegoly_roznic(k, Okres.rok(2026)) == ()


# SS-03: dowód zapisany dla samochodu uzupełnia odpis, który bez niego byłby odmową.
def test_ss_03_dowod_z_oswiadczenia_uzupelnia_odpis(k: Kontekst) -> None:
    usluga.zapisz_dowod_samochodu(
        k,
        ZapiszDowodSamochodu(
            srodek_id=7, dzien=date(2026, 2, 2), dowod_emisji=CEP, elektryczny_po_zgodzie_ke=None,
        ),
    )
    dane = _odpis("200000", "40000", NN, date(2026, 2, 2))
    wynik = usluga.odpis_samochodu(k, 7, dane, date(2026, 12, 31))
    assert wynik.kwota("odpis_koszt").wartosc == Decimal("30000.00")
    assert wynik.kwota("odpis_nkup").wartosc == Decimal("10000.00")
    assert _brak_roznic(k)


def test_ss_03_bez_dowodu_odpis_niskoemisyjny_to_odmowa(k: Kontekst) -> None:
    dane = _odpis("200000", "40000", NN, date(2026, 2, 2))
    with pytest.raises(Odmowa) as blad:
        usluga.odpis_samochodu(k, 8, dane, date(2026, 12, 31))
    assert blad.value.kod == "cit.samochod_bez_dowodu"


def test_skladka_z_nadwyzka_zapisuje_roznice_trwala(k: Kontekst) -> None:
    polecenie = _koszt(
        RodzajKosztuSamochodu.UBEZPIECZENIE, skladka=Decimal("4000"), wartosc_ubezpieczenia=Decimal("200000"),
    )
    wynik = usluga.dodaj_koszt_samochodu(k, polecenie)
    assert wynik.nadwyzka == Decimal("1000.00")
    assert wynik.roznica is not None
    wiersze = usluga_roznice.szczegoly_roznic(k, Okres.rok(2026))
    assert len(wiersze) == 1
    assert wiersze[0].kategoria is KategoriaNkup.SAMOCHOD_UBEZPIECZENIE
    assert wiersze[0].kwota == Decimal("1000.00")
    assert wiersze[0].charakter is CharakterRoznicy.TRWALY


def test_skladka_bez_nadwyzki_nie_zapisuje_roznicy(k: Kontekst) -> None:
    polecenie = _koszt(
        RodzajKosztuSamochodu.UBEZPIECZENIE, skladka=Decimal("4000"), wartosc_ubezpieczenia=Decimal("150000"),
    )
    wynik = usluga.dodaj_koszt_samochodu(k, polecenie)
    assert wynik.roznica is None
    assert wynik.nadwyzka == Decimal("0")
    assert wynik.uwagi == ("Cały wydatek jest kosztem podatkowym.",)
    assert _brak_roznic(k)


def test_uzywanie_mieszane_zapisuje_czwarta_czesc_wydatku(k: Kontekst) -> None:
    polecenie = _koszt(
        RodzajKosztuSamochodu.UZYWANIE,
        wydatki=Decimal("1000"),
        tylko_firmowo=False,
        ewidencja_vat=True,
        zwolniony_z_ewidencji=False,
    )
    wynik = usluga.dodaj_koszt_samochodu(k, polecenie)
    assert wynik.nadwyzka == Decimal("250.00")
    assert wynik.roznica is not None
    assert wynik.roznica.kwota == Decimal("250.00")


def test_dowod_nadpisany_cofa_poprzednia_odpowiedz(k: Kontekst) -> None:
    dzien = date(2026, 2, 2)
    usluga.zapisz_dowod_samochodu(
        k, ZapiszDowodSamochodu(srodek_id=9, dzien=dzien, dowod_emisji=CEP, elektryczny_po_zgodzie_ke=None),
    )
    usluga.zapisz_dowod_samochodu(
        k,
        ZapiszDowodSamochodu(
            srodek_id=9, dzien=dzien, dowod_emisji=DowodEmisji.DOKUMENT_TDT, elektryczny_po_zgodzie_ke=None,
        ),
    )
    wynik = usluga.odpis_samochodu(
        k, 9, _odpis("200000", "40000", NN, dzien), date(2026, 12, 31),
    )
    assert wynik.kwota("odpis_nkup").wartosc == Decimal("10000.00")


def test_zapis_dowodu_zwraca_srodek_i_dzien(k: Kontekst) -> None:
    wynik = usluga.zapisz_dowod_samochodu(
        k, ZapiszDowodSamochodu(srodek_id=3, dzien=date(2026, 2, 2), dowod_emisji=CEP, elektryczny_po_zgodzie_ke=None),
    )
    assert wynik.srodek_id == 3
    assert wynik.dzien == date(2026, 2, 2)


def test_operacje_samochodu_maja_wlasciwe_skutki() -> None:
    skutki = {operacja.klucz: operacja.skutek.name for operacja in OPERACJE_SAMOCHOD}
    assert skutki == {"cit.samochod_koszt_dodaj": "ZAPIS", "cit.samochod_dowod_zapisz": "ZAPIS"}
    koszt = next(operacja for operacja in OPERACJE_SAMOCHOD if operacja.klucz == "cit.samochod_koszt_dodaj")
    assert koszt.ekran == "/cit/samochod"
