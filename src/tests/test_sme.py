"""Zwolnienie SME (art. 113b ustawy o VAT): numer EX, limit obrotu UE, odmowa faktury, skrzynka,
informacja kwartalna.

Liczby liczone ręcznie:
- limit 100 000 euro w poprzednim i bieżącym roku (art. 113a ust. 1 pkt 1),
- informacja kwartalna: koniec miesiąca po kwartale (art. 113b ust. 14 pkt 1), bez przesunięcia
  z soboty: 30.04.2027 (piątek) za I kwartał, 31.07.2027 (sobota) za II kwartał,
- 15 dni roboczych od 31.05.2027 (poniedziałek) bez świąt do 21.06.2027 (art. 113b ust. 17).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.terminarz.swieta import ostatni_dzien_roboczy_przed
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import sme as uslugi_sme
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zwolnienie_vat
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

NUMER_EX = "PL123456EX"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(tmp_path: Path) -> core_config.Konfiguracja:
    return core_config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2020, 1, 1), "status_vat": "niezarejestrowany"},
            "podatki": {"kod_urzedu_skarbowego": "2213"},
            "jpk": {"kwota_przychodu_2024": "1000"},
            "sciezki": {"eksport": "dane/eksport"},
        },
    )


def _zwolnienie(conn: sqlite3.Connection, *, od: date, panstwa=("DE", "CZ")) -> None:
    polecenia.zapisz_zwolnienie_sme(
        conn, numer_ex=NUMER_EX, panstwa=list(panstwa), od=od, kontekst=kontekst_testowy("test sme")
    )


def _sprzedaz_ue(
    conn: sqlite3.Connection,
    *,
    numer: str,
    dzien: str,
    netto: str,
    kraj: str = "DE",
    waluta: str = "EUR",
    netto_pln: str | None = None,
) -> None:
    """Wystawiona faktura sprzedaży z kwotą netto, krajem nabywcy i walutą (jak po wystawieniu)."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer=numer, data=dzien, nr_ksef=None, pozycje=(("zw", netto, "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET netto = ?, nabywca_kod_kraju = ?, waluta = ?, netto_pln_kpir = ? "
        "WHERE id = ?",
        (netto, kraj, waluta, netto_pln, faktura_id),
    )
    conn.commit()


def _faktura_sme(numer: str, *, dzien: date, netto: str, kraj: str = "DE") -> DaneFaktury:
    """Faktura zwolniona SME w złotych: model nie wystawia zwolnienia z art. 113 w walucie obcej,
    więc euro liczy się z kursu NBP z dnia poprzedzającego sprzedaż (`uslugi.sme._eur`)."""
    return DaneFaktury(
        numer=numer,
        data_wystawienia=dzien,
        data_sprzedazy=dzien,
        miejsce_wystawienia="Testowo",
        sprzedawca=Podmiot(nip=NIP_TESTOWY, nazwa="Testowa firma", adres_l1="ul. A 1", adres_l2="00-001 A"),
        nabywca=Podmiot(nip="1111111111", nazwa="Nabywca", adres_l1="ul. B 2", adres_l2="00-002 B"),
        tryb_vat="zwolniony_113",
        zwolnienie_sme_kraj=kraj,
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal(netto), stawka_vat="zw"
            ),
        ),
    )


def _kursy_euro(conn: sqlite3.Connection, dni: tuple[date, ...]) -> None:
    for dzien in dni:
        uslugi_sme.zapisz_kurs_euro(
            conn, dzien=dzien, kurs=Decimal("4.2500"), tabela="245/A/NBP/2027", kontekst=kontekst_testowy("kurs")
        )


def _kurs_dla_sprzedazy(conn: sqlite3.Connection, dzien: date) -> None:
    """Kurs euro z dnia ogłoszenia poprzedzającego sprzedaż (art. 31a ust. 1 ustawy o VAT)."""
    _kursy_euro(conn, (ostatni_dzien_roboczy_przed(dzien),))


# --- scenariusz 1: obrót 90 000 euro w 2026, numer EX i DE, faktura przechodzi ---------------


def test_scenariusz_1_faktura_dla_de_przechodzi_przy_obrocie_90k(tmp_path, conn):
    _zwolnienie(conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-01", netto="90000.00", kraj="DE")
    _kurs_dla_sprzedazy(conn, date(2026, 12, 10))
    cfg = _cfg(tmp_path)
    zbuduj, _ostrzezenia = zwolnienie_vat.z_ostrzezeniami_limitu(
        cfg, conn, lambda numer: _faktura_sme(numer, dzien=date(2026, 12, 10), netto="5000.00")
    )

    dane = zbuduj("FV/2026/2")

    # Ręcznie: 5 000,00 zł : 4,2500 = 1 176,47 euro; 90 000,00 + 1 176,47 = 91 176,47 euro, poniżej 100 000 euro.
    assert dane.zwolnienie_sme_ex == NUMER_EX
    assert dane.zwolnienie_sme_kraj == "DE"


def test_obrot_uwzglednia_polski_i_eu_a_pomija_spoza_ue(conn):
    _zwolnienie(conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-01", netto="1000.00", kraj="DE")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-03-02", netto="2000.00", kraj="PL")
    _sprzedaz_ue(conn, numer="FV/2026/3", dzien="2026-03-03", netto="9000.00", kraj="US")

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("3000.00")


def test_pln_przelicza_sie_kursem_euro_z_dnia_poprzedzajacego(conn):
    _zwolnienie(conn, od=date(2026, 1, 1))
    # Sprzedaż w poniedziałek 8.06.2026: kurs z ostatniego dnia roboczego przed nią, piątek 5.06.2026.
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-08", netto="4250.00", kraj="DE", waluta="PLN")
    _kursy_euro(conn, (date(2026, 6, 5),))

    # Ręcznie: 4 250,00 zł : 4,2500 = 1 000,00 euro.
    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("1000.00")


def test_brak_kursu_euro_odmawia_z_poleceniem(tmp_path, conn):
    _zwolnienie(conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-08", netto="4252.50", kraj="DE", waluta="PLN")

    with pytest.raises(NieprawidloweDaneError, match=r"sme kurs --dzien 2026-06-05"):
        uslugi_sme.suma_roku(conn, 2026)


# --- scenariusz 2: obrót 2027 105 000 euro osiągnięty 31.05.2027 -----------------------------


def _obrot_2027(conn: sqlite3.Connection) -> None:
    _zwolnienie(conn, od=date(2027, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2027/1", dzien="2027-03-10", netto="60000.00", kraj="NL")
    _sprzedaz_ue(conn, numer="FV/2027/2", dzien="2027-05-31", netto="45000.00", kraj="DE")


def test_scenariusz_2_przekroczenie_wskazuje_fakture_z_31_maja(conn):
    _obrot_2027(conn)

    przekroczenie = uslugi_sme.przekroczenie(conn, 2027)

    assert przekroczenie is not None
    assert przekroczenie.sprzedaz.numer == "FV/2027/2"
    assert przekroczenie.sprzedaz.dzien == date(2027, 5, 31)
    assert przekroczenie.suma == Decimal("105000.00")


def test_scenariusz_2_faktura_po_przekroczeniu_odmawia(conn):
    _obrot_2027(conn)
    _kurs_dla_sprzedazy(conn, date(2027, 6, 15))

    # 4 250,00 zł : 4,2500 = 1 000,00 euro ponad 105 000,00 euro z 31 maja.
    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2027/3", dzien=date(2027, 6, 15), netto="4250.00"), "FV/2027/3"
        )
    assert blad.value.kod == "sme.limit_przekroczony"


def test_scenariusz_2_faktura_przed_przekroczeniem_przechodzi(conn):
    _obrot_2027(conn)
    _kurs_dla_sprzedazy(conn, date(2027, 5, 10))

    dane = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2027/4", dzien=date(2027, 5, 10), netto="4250.00"), "FV/2027/4"
    )

    # Ręcznie: 60 000,00 (10 marca) + 1 000,00 = 61 000,00 euro, przed 31 maja.
    assert dane.zwolnienie_sme_ex == NUMER_EX


def test_scenariusz_2_skrzynka_pokazuje_przekroczenie_z_terminem_15_dni_roboczych(conn):
    _obrot_2027(conn)

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2027, date(2027, 6, 1))

    przekroczenia = [p for p in pozycje if p.identyfikator == "sme-przekroczenie:2027"]
    assert len(przekroczenia) == 1
    # 15 dni roboczych po poniedziałku 31.05.2027: 21.06.2027 (poniedziałek).
    assert przekroczenia[0].termin == date(2027, 6, 21)
    assert przekroczenia[0].waga == "Wysoki"


def test_obrot_roku_poprzedniego_powyzej_limitu_wylacza_zwolnienie_w_roku(conn):
    _zwolnienie(conn, od=date(2027, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-11-01", netto="100000.01", kraj="DE")

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2027/1", dzien=date(2027, 1, 5), netto="42.50"), "FV/2027/1"
        )
    assert blad.value.kod == "sme.limit_roku_poprzedniego"


# --- scenariusz 3: informacja kwartalna i jej termin -----------------------------------------


def test_scenariusz_3_termin_i_1_kwartalu_2027():
    assert uslugi_sme.termin_informacji_kwartalnej(2027, 1) == date(2027, 4, 30)


def test_scenariusz_3_termin_ii_kwartalu_2027_sobota_bez_przesuniecia():
    termin = uslugi_sme.termin_informacji_kwartalnej(2027, 2)

    assert termin == date(2027, 7, 31)
    assert termin.weekday() == 5  # sobota: ust. 14 pkt 1 nie przesuwa terminu na dzień roboczy


def test_scenariusz_3_termin_iv_kwartalu_przechodzi_na_nowy_rok():
    assert uslugi_sme.termin_informacji_kwartalnej(2027, 4) == date(2028, 1, 31)


def test_scenariusz_3_informacja_zawiera_obroty_per_panstwo_i_termin(conn):
    _obrot_2027(conn)
    _sprzedaz_ue(conn, numer="FV/2027/9", dzien="2027-04-20", netto="500.00", kraj="PL")

    informacja = uslugi_sme.informacja_kwartalna(conn, rok=2027, kwartal=2)

    # Kwartał II: 31.05 DE 45 000,00 i 20.04 PL 500,00. Marcowa sprzedaż NL to kwartał I.
    assert informacja.obroty == (("DE", Decimal("45000.00")), ("PL", Decimal("500.00")))
    tekst = informacja.tekst()
    assert "31.07.2027" in tekst
    assert "  DE: 45000,00 euro" in tekst
    assert "  PL (sprzedaż na terytorium kraju): 500,00 euro" in tekst
    assert "NL" not in tekst


def test_scenariusz_3_skrzynka_i_wydruk_za_pierwszy_kwartal(tmp_path, conn):
    _zwolnienie(conn, od=date(2027, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2027/1", dzien="2027-02-01", netto="1000.00", kraj="DE")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2027, date(2027, 4, 10))
    kwartaly = {p.identyfikator: p for p in pozycje}
    assert kwartaly["sme-informacja:2027-K1"].termin == date(2027, 4, 30)
    assert "sme-informacja:2027-K2" not in kwartaly  # kwartał jeszcze się nie skończył

    sciezka = polecenia.wydruk_informacji_sme(_cfg(tmp_path), conn, rok=2027, kwartal=1)
    assert sciezka.read_text(encoding="utf-8").startswith("Informacja kwartalna SME za 1. kwartał 2027 r.")


# --- scenariusz 4: bez numeru EX faktura SME odmawia z poleceniem -----------------------------


def test_scenariusz_4_bez_numeru_ex_odmawia_z_poleceniem(tmp_path, conn):
    cfg = _cfg(tmp_path)
    zbuduj, _ostrzezenia = zwolnienie_vat.z_ostrzezeniami_limitu(
        cfg, conn, lambda numer: _faktura_sme(numer, dzien=date(2026, 12, 10), netto="5000.00")
    )

    with pytest.raises(FakturyError, match=r"sme ustaw") as blad:
        zbuduj("FV/2026/1")
    assert blad.value.kod == "sme.brak_numeru_ex"


# --- zapis profilu i kursu --------------------------------------------------------------------


def test_panstwo_spoza_listy_odmawia(conn):
    _zwolnienie(conn, od=date(2026, 1, 1), panstwa=("DE",))

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/1", dzien=date(2026, 5, 1), netto="10.00", kraj="CZ"), "FV/2026/1"
        )
    assert blad.value.kod == "sme.panstwo_spoza_listy"


def test_sprzedaz_przed_dniem_obowiazywania_numeru_odmawia(conn):
    _zwolnienie(conn, od=date(2026, 7, 1))

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/1", dzien=date(2026, 6, 30), netto="10.00"), "FV/2026/1"
        )
    assert blad.value.kod == "sme.przed_numerem_ex"


@pytest.mark.parametrize("numer", ["PL123", "DE123456EX", "PL123456"])
def test_zly_numer_ex_odrzucony(conn, numer):
    with pytest.raises(NieprawidloweDaneError):
        polecenia.zapisz_zwolnienie_sme(
            conn, numer_ex=numer, panstwa=["DE"], od=date(2026, 1, 1), kontekst=kontekst_testowy("test")
        )


def test_polska_i_nieznane_panstwo_odrzucone(conn):
    with pytest.raises(NieprawidloweDaneError, match="PL to kraj podatnika"):
        polecenia.zapisz_zwolnienie_sme(
            conn, numer_ex=NUMER_EX, panstwa=["PL"], od=date(2026, 1, 1), kontekst=kontekst_testowy("test")
        )
    with pytest.raises(NieprawidloweDaneError, match="ZZ"):
        polecenia.zapisz_zwolnienie_sme(
            conn, numer_ex=NUMER_EX, panstwa=["DE", "ZZ"], od=date(2026, 1, 1), kontekst=kontekst_testowy("test")
        )


def test_kurs_euro_jest_niezmienny(conn):
    _kursy_euro(conn, (date(2026, 6, 5),))

    with pytest.raises(NieprawidloweDaneError, match="już jest"):
        polecenia.zapisz_kurs_euro_sme(
            conn,
            dzien=date(2026, 6, 5),
            kurs=Decimal("4.3000"),
            tabela="246/A/NBP/2026",
            kontekst=kontekst_testowy("test"),
        )
