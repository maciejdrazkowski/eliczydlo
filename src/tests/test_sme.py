"""Zwolnienie SME (art. 113b ustawy o VAT): numer EX, limit obrotu UE, odmowa faktury, skrzynka,
informacja kwartalna, kurs euro EBC.

Liczby liczone ręcznie:
- limit 100 000 euro w poprzednim i bieżącym roku (art. 113a ust. 1 pkt 1),
- złotówki na euro kursem EBC z pierwszego dnia roku (art. 113a ust. 8 w zw. z art. 113b ust. 21),
- informacja kwartalna: ostatni dzień miesiąca po kwartale (art. 113b ust. 14 pkt 1). Termin upływa
  również w sobotę i dzień wolny, bez przesunięcia: 31.07.2027 (sobota) zostaje 31.07.2027,
  30.04.2027 (piątek) zostaje,
- 15 dni roboczych od 31.05.2027 (poniedziałek) bez świąt do 21.06.2027 (art. 113b ust. 17).
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import FakturyError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.faktury.fa3 import _NS_MAIN, buduj_fa3
from eliczydlo.faktury.model import DaneFaktury, DaneZaliczki, KursNbp, Podmiot, PozycjaFaktury, ZaliczkaRozliczana
from eliczydlo.faktury.numeracja import zarezerwuj_numer
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import sme as uslugi_sme
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zwolnienie_vat
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_faktury_rozliczenie import _wystawiona_zaliczka, _zapisz_xml
from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

NUMER_EX = "PL123456EX"

#: Dzień, na który program ogląda się w testach SME. Uprzednie powiadomienie z 1.01.2027 i odmowa daty z przyszłości
#: zależą od dnia; bez ustawienia wynik zależałby od daty biegu (przed 1.01.2027 każdy scenariusz 2027 odmawia).
_DZIS = date(2027, 6, 1)


@pytest.fixture(autouse=True)
def _dzis_ustawiony(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(uslugi_sme, "_dzis", lambda: _DZIS)


@pytest.fixture
def cfg(tmp_path: Path) -> core_config.Konfiguracja:
    return _cfg(tmp_path)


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


def _zwolnienie(cfg, conn: sqlite3.Connection, *, od: date, panstwa=("DE", "CZ")) -> None:
    # Uprzednie powiadomienie tego samego dnia co nadanie: kwartał nadania nie leży przed nadaniem, więc
    # informacje za kwartały przed nadaniem (art. 113b ust. 16) nie zmieniają pozycji Skrzynki w tych testach.
    polecenia.zapisz_zwolnienie_sme(
        cfg,
        conn,
        numer_ex=NUMER_EX,
        panstwa_tekst=",".join(panstwa),
        od_tekst=od.isoformat(),
        uprzednie_tekst=od.isoformat(),
        kontekst=kontekst_testowy("test sme"),
    )


def _kurs_roku(cfg, conn: sqlite3.Connection, rok: int, kurs: str = "4.2500") -> None:
    """Kurs EBC z pierwszego dnia roku (art. 113a ust. 8)."""
    polecenia.zapisz_kurs_euro_sme(
        cfg,
        conn,
        rok=rok,
        dzien_kursu_tekst=f"{rok}-01-01",
        kurs_tekst=kurs,
        zrodlo=f"kurs EBC EUR/PLN z 1.01.{rok}",
        kontekst=kontekst_testowy("kurs"),
    )


def _sprzedaz_ue(
    conn: sqlite3.Connection,
    *,
    numer: str,
    dzien: str,
    netto: str,
    kraj: str = "DE",
    waluta: str = "EUR",
    stawka: str = "zw",
) -> None:
    """Wystawiona faktura sprzedaży z kwotą netto, krajem nabywcy, walutą i stawką pozycji (jak po wystawieniu).
    Zwolniona do kraju spoza PL dostaje XML z P_19C: obrót SME czyta z niego zwolnienie, a nie z samego kodu `zw`."""
    faktura_id = _dodaj_fakture_sprzedazy(
        conn, numer=numer, data=dzien, nr_ksef=None, pozycje=((stawka, netto, "0.00"),)
    )
    conn.execute(
        "UPDATE faktura_sprzedazy SET netto = ?, nabywca_kod_kraju = ?, waluta = ? WHERE id = ?",
        (netto, kraj, waluta, faktura_id),
    )
    conn.commit()
    if stawka == "zw" and kraj != "PL":
        _zapisz_xml_sme(
            conn, faktura_id, numer=numer, dzien=date.fromisoformat(dzien), kraj=kraj, netto=netto, waluta=waluta
        )


def _zapisz_plik_xml(conn: sqlite3.Connection, faktura_id: int, xml: bytes) -> None:
    """Zapisuje XML obok bazy testu i wskazuje go na fakturze, jak `faktury.wystaw`."""
    katalog = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    sciezka = katalog / f"sme-faktura-{faktura_id}.xml"
    sciezka.write_bytes(xml)
    conn.execute("UPDATE faktura_sprzedazy SET sciezka_xml = ? WHERE id = ?", (str(sciezka), faktura_id))
    conn.commit()


def _zapisz_xml_sme(
    conn: sqlite3.Connection, faktura_id: int, *, numer: str, dzien: date, kraj: str, netto: str, waluta: str
) -> None:
    """XML zwolnienia SME z P_19C (numer EX i państwo), ten sam, który buduje `faktury.fa3.buduj_fa3`."""
    dane = replace(
        _faktura_sme(numer, dzien=dzien, netto=netto, kraj=kraj, waluta=waluta), zwolnienie_sme_ex=NUMER_EX
    )
    _zapisz_plik_xml(conn, faktura_id, buduj_fa3(dane))


def _zapisz_xml_bez_sme(conn: sqlite3.Connection, faktura_id: int) -> None:
    """XML zwykłego zwolnienia z VAT bez P_19C: sprzedaż krajowa, nie SME."""
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Faktura xmlns="{_NS_MAIN}"><Fa><Adnotacje><Zwolnienie><P_19N>1</P_19N></Zwolnienie></Adnotacje></Fa>'
        "</Faktura>"
    )
    _zapisz_plik_xml(conn, faktura_id, xml.encode("utf-8"))


def _raport_kasy(conn: sqlite3.Connection, *, dowod: str, data: str, netto: str, podatek: str, brutto: str) -> None:
    """Raport kasy 23 % wpisany przez człowieka (migracja 0140): program liczy z niego netto w euro, więc kwoty są tu wprost."""
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, podatek, "
        "k_19, k_20) VALUES (?, ?, ?, '23', ?, ?, ?, ?, ?)",
        (data[:7], dowod, data, brutto, netto, podatek, netto, podatek),
    )
    conn.commit()


def _kurs_waluty(cfg, conn: sqlite3.Connection, waluta: str, kurs: str, dzien: date) -> None:
    """Kurs EBC waluty wpisany tą samą funkcją co CLI, okno i strona (art. 113a ust. 8)."""
    polecenia.zapisz_kurs_waluty_sme(
        cfg,
        conn,
        rok=dzien.year,
        waluta=waluta,
        dzien_kursu_tekst=dzien.isoformat(),
        kurs_tekst=kurs,
        zrodlo=f"kurs EBC {waluta} z {dzien.isoformat()}",
        kontekst=kontekst_testowy("kurs waluty"),
    )


def _nabywca_sme(kraj: str) -> Podmiot:
    """Nabywca faktury SME: podatnik z numerem VAT UE z państwa SME (usługa i WDT są opodatkowane w kraju nabywcy),
    albo krajowy nabywca dla `PL`. Numer VAT UE ma postać bez prefiksu kraju."""
    if kraj == "PL":
        return Podmiot(nip="1111111111", nazwa="Nabywca", adres_l1="ul. B 2", adres_l2="00-002 B")
    return Podmiot(
        nip="123456789", nazwa="Nabywca", adres_l1="ul. B 2", adres_l2="00-002 B", kod_kraju=kraj, rodzaj_id="vat_ue"
    )


# Ustawowe dni wolne od pracy w 2026 i 2027, w które NBP nie publikuje tabeli. Soboty i niedziele omija cofanie.
# Wigilia (24.12) jest dniem wolnym od 2025 r., więc NBP nie publikuje w niej tabeli: kurs VAT na 28.12.2026 to 23.12.
# Daty policzone ręcznie: Wielkanoc 2026 to 5.04, więc poniedziałek wielkanocny 6.04, a Boże Ciało (Wielkanoc+60)
# 4.06. Wielkanoc 2027 to 28.03, więc poniedziałek 29.03, a Boże Ciało 27.05.
_DNI_WOLNE_TESTOWE = frozenset(
    {
        date(2026, 1, 1),
        date(2026, 1, 6),
        date(2026, 4, 6),
        date(2026, 5, 1),
        date(2026, 5, 3),
        date(2026, 6, 4),
        date(2026, 8, 15),
        date(2026, 11, 1),
        date(2026, 11, 11),
        date(2026, 12, 24),
        date(2026, 12, 25),
        date(2026, 12, 26),
        date(2027, 1, 1),
        date(2027, 1, 6),
        date(2027, 3, 29),
        date(2027, 5, 1),
        date(2027, 5, 3),
        date(2027, 5, 27),
        date(2027, 8, 15),
        date(2027, 11, 1),
        date(2027, 11, 11),
        date(2027, 12, 25),
        date(2027, 12, 26),
    }
)


def _ostatni_dzien_roboczy_przed(dzien: date) -> date:
    """Ostatni dzień roboczy przed `dzien`, czyli data tabeli NBP dla kursu VAT (art. 31a ust. 1 i 2 ustawy o VAT).
    Liczone ręcznie z kalendarza, nie funkcją programu:
    - 1.03.2026 (niedziela) -> 27.02.2026 (piątek),
    - 1.06.2026 (poniedziałek) -> 29.05.2026 (piątek),
    - 10.05.2026 (niedziela) -> 8.05.2026 (piątek),
    - 1.11.2026 (niedziela, święto) -> 30.10.2026 (piątek),
    - 1.02.2027 (poniedziałek) -> 29.01.2027 (piątek),
    - 10.12.2026 (czwartek) -> 9.12.2026 (środa),
    - 1.07.2026 (środa) -> 30.06.2026 (wtorek)."""
    kandydat = dzien - timedelta(days=1)
    while kandydat.weekday() >= 5 or kandydat in _DNI_WOLNE_TESTOWE:
        kandydat -= timedelta(days=1)
    return kandydat


def _faktura_sme(
    numer: str, *, dzien: date, netto: str, kraj: str = "DE", waluta: str = "PLN", nabywca_kraj: str | None = None
) -> DaneFaktury:
    """Faktura zwolniona SME. Program liczy jej wartość w euro kursem EBC roku sprzedaży.
    Waluta inna niż PLN dostaje kurs NBP z ostatniego dnia roboczego przed sprzedażą (`_ostatni_dzien_roboczy_przed`),
    bo kurs VAT i kurs KPiR muszą pochodzić z tego dnia. Kursu NBP SME nie używa.
    Nabywca jest z państwa SME (`kraj`), chyba że `nabywca_kraj` wskazuje inaczej: wtedy odmowa zwolnienia."""
    kursy: dict[str, KursNbp] = {}
    if waluta != "PLN":
        nbp = KursNbp(
            waluta=waluta,
            kurs=Decimal("0.4000"),
            tabela="239/A/NBP/2026",
            data_publikacji=_ostatni_dzien_roboczy_przed(dzien),
        )
        kursy = {"kurs": nbp, "kurs_pit": nbp}
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=dzien,
        data_sprzedazy=dzien,
        miejsce_wystawienia="Testowo",
        sprzedawca=Podmiot(nip=NIP_TESTOWY, nazwa="Testowa firma", adres_l1="ul. A 1", adres_l2="00-001 A"),
        nabywca=_nabywca_sme(kraj if nabywca_kraj is None else nabywca_kraj),
        tryb_vat="zwolniony_113",
        waluta=waluta,
        **kursy,
        zwolnienie_sme_kraj=kraj,
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal(netto), stawka_vat="zw"
            ),
        ),
    )


# --- scenariusz 1: obrót 90 000 euro w 2026, numer EX i DE, faktura przechodzi ---------------


def test_scenariusz_1_faktura_dla_de_przechodzi_przy_obrocie_90k(tmp_path, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-01", netto="90000.00", kraj="DE")
    _kurs_roku(cfg, conn, 2026)
    zbuduj, _ostrzezenia = zwolnienie_vat.z_ostrzezeniami_limitu(
        _cfg(tmp_path), conn, lambda numer: _faktura_sme(numer, dzien=date(2026, 12, 10), netto="5000.00")
    )

    dane = zbuduj("FV/2026/2")

    # Ręcznie: 5 000,00 zł : 4,2500 = 1 176,47 euro; 90 000,00 + 1 176,47 = 91 176,47 euro, poniżej 100 000 euro.
    assert dane.zwolnienie_sme_ex == NUMER_EX
    assert dane.zwolnienie_sme_kraj == "DE"


def test_obrot_uwzglednia_polski_i_eu_a_pomija_spoza_ue(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-01", netto="1000.00", kraj="DE")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-03-02", netto="2000.00", kraj="PL")
    # Usługa dla nabywcy z USA (np I) to sprzedaż poza UE: nie ma zwolnienia SME, więc nie ma P_19C ani numeru VAT UE.
    _sprzedaz_ue(conn, numer="FV/2026/3", dzien="2026-03-03", netto="9000.00", kraj="US", stawka="np I")

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("3000.00")


def test_pln_przelicza_sie_kursem_ebc_roku(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    # Sprzedaż w czerwcu w złotych: 4 250,00 zł : 4,2500 = 1 000,00 euro, niezależnie od dnia sprzedaży.
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-08", netto="4250.00", kraj="DE", waluta="PLN")

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("1000.00")


def test_brak_kursu_roku_odmawia_z_poleceniem(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-08", netto="4250.00", kraj="DE", waluta="PLN")

    with pytest.raises(NieprawidloweDaneError, match=r"sme kurs --rok 2026"):
        uslugi_sme.suma_roku(conn, 2026)


def test_kurs_innego_roku_nie_przelicza_faktury(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _sprzedaz_ue(conn, numer="FV/2027/1", dzien="2027-02-01", netto="4250.00", kraj="DE", waluta="PLN")

    with pytest.raises(NieprawidloweDaneError, match=r"sme kurs --rok 2027"):
        uslugi_sme.suma_roku(conn, 2027)


# --- scenariusz 2: obrót 2027 105 000 euro osiągnięty 31.05.2027 -----------------------------


def _obrot_2027(cfg, conn: sqlite3.Connection) -> None:
    _zwolnienie(cfg, conn, od=date(2027, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2027/1", dzien="2027-03-10", netto="60000.00", kraj="NL")
    _sprzedaz_ue(conn, numer="FV/2027/2", dzien="2027-05-31", netto="45000.00", kraj="DE")


def test_scenariusz_2_przekroczenie_wskazuje_fakture_z_31_maja(cfg, conn):
    _obrot_2027(cfg, conn)

    przekroczenie = uslugi_sme.przekroczenie(conn, 2027)

    assert przekroczenie is not None
    assert przekroczenie.sprzedaz.numer == "FV/2027/2"
    assert przekroczenie.sprzedaz.dzien == date(2027, 5, 31)
    assert przekroczenie.suma == Decimal("105000.00")


def test_scenariusz_2_faktura_po_przekroczeniu_odmawia(tmp_path, conn):
    _obrot_2027(cfg, conn)
    _kurs_roku(cfg, conn, 2027)

    # 4 250,00 zł : 4,2500 = 1 000,00 euro ponad 105 000,00 euro z 31 maja.
    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2027/3", dzien=date(2027, 6, 15), netto="4250.00"), "FV/2027/3"
        )
    assert blad.value.kod == "sme.limit_przekroczony"


def test_scenariusz_2_faktura_przed_przekroczeniem_przechodzi(cfg, conn):
    _obrot_2027(cfg, conn)
    _kurs_roku(cfg, conn, 2027)

    dane = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2027/4", dzien=date(2027, 5, 10), netto="4250.00"), "FV/2027/4"
    )

    # Ręcznie: 60 000,00 (10 marca) + 1 000,00 = 61 000,00 euro, przed 31 maja.
    assert dane.zwolnienie_sme_ex == NUMER_EX


def test_scenariusz_2_skrzynka_pokazuje_przekroczenie_z_terminem_15_dni_roboczych(cfg, conn):
    _obrot_2027(cfg, conn)

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2027, date(2027, 6, 1))

    przekroczenia = [p for p in pozycje if p.identyfikator == "sme-przekroczenie:2027"]
    assert len(przekroczenia) == 1
    # 15 dni roboczych po poniedziałku 31.05.2027: 21.06.2027 (poniedziałek).
    assert przekroczenia[0].termin == date(2027, 6, 21)
    assert przekroczenia[0].waga == "Wysoki"


def test_obrot_roku_poprzedniego_powyzej_limitu_wylacza_zwolnienie_w_roku(tmp_path, conn):
    _zwolnienie(cfg, conn, od=date(2027, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-11-01", netto="100000.01", kraj="DE")
    _kurs_roku(cfg, conn, 2027)

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2027/1", dzien=date(2027, 1, 5), netto="42.50"), "FV/2027/1"
        )
    assert blad.value.kod == "sme.limit_roku_poprzedniego"


# --- scenariusz 3: informacja kwartalna i jej termin -----------------------------------------


def test_scenariusz_3_termin_i_kwartalu_2027_bez_przesuniecia():
    assert uslugi_sme.termin_informacji_kwartalnej(2027, 1) == date(2027, 4, 30)


def test_scenariusz_3_termin_ii_kwartalu_2027_sobota_bez_przesuniecia():
    # 31.07.2027 to sobota. Art. 113b ust. 14 pkt 1: termin „upływa również” w sobotę, więc zostaje 31.07.2027.
    assert uslugi_sme.termin_informacji_kwartalnej(2027, 2) == date(2027, 7, 31)


def test_scenariusz_3_termin_iv_kwartalu_przechodzi_na_nowy_rok_bez_przesuniecia():
    # 31.01.2028 to poniedziałek, więc termin zostaje bez zmian.
    assert uslugi_sme.termin_informacji_kwartalnej(2027, 4) == date(2028, 1, 31)
    # 31.01.2027 to niedziela. Termin upływa również w niedzielę, więc zostaje 31.01.2027.
    assert uslugi_sme.termin_informacji_kwartalnej(2026, 4) == date(2027, 1, 31)


def test_scenariusz_3_informacja_zawiera_obroty_per_panstwo_i_termin(cfg, conn):
    _obrot_2027(cfg, conn)
    _sprzedaz_ue(conn, numer="FV/2027/9", dzien="2027-04-20", netto="500.00", kraj="PL")

    informacja = uslugi_sme.informacja_kwartalna(conn, rok=2027, kwartal=2)

    # Kwartał II, limit przekroczony 31.05 (60 000 + 45 000 euro): okres do 31.05 włącznie. DE 45 000,00 i
    # 20.04 PL 500,00. Marcowa sprzedaż NL to kwartał I. Termin 15 dni roboczych od 31.05.2027 to 21.06.2027.
    assert informacja.obroty == (("DE", Decimal("45000.00")), ("PL", Decimal("500.00")))
    assert informacja.okres_do == date(2027, 5, 31)
    assert informacja.termin == date(2027, 6, 21)
    tekst = informacja.tekst()
    assert "Okres: od 01.04.2027 do 31.05.2027" in tekst
    assert "Termin złożenia: 21.06.2027" in tekst
    assert "02.08.2027" not in tekst
    assert "przypada na dzień wolny" not in tekst
    assert "  DE: 45000,00 euro" in tekst
    assert "  PL (sprzedaż na terytorium kraju): 500,00 euro" in tekst
    assert "NL" not in tekst


def test_informacja_po_przekroczeniu_pomija_sprzedaz_pozniejsza(cfg, conn):
    """Limit przekroczony 31.05.2027 (60 000 + 45 000 euro). Informacja za II kwartał obejmuje okres do 31.05
    włącznie i termin 15 dni roboczych od 31.05 (art. 113b ust. 17): 21.06.2027. Sprzedaż z 10.06 (1 000 euro)
    jest po przekroczeniu i odpada. Ręcznie: DE 45 000,00 euro, bez 1 000,00."""
    _obrot_2027(cfg, conn)
    _sprzedaz_ue(conn, numer="FV/2027/10", dzien="2027-06-10", netto="1000.00", kraj="DE")

    informacja = uslugi_sme.informacja_kwartalna(conn, rok=2027, kwartal=2)

    assert informacja.obroty == (("DE", Decimal("45000.00")),)
    assert informacja.okres_do == date(2027, 5, 31)
    assert informacja.termin == date(2027, 6, 21)
    tekst = informacja.tekst()
    assert "Okres: od 01.04.2027 do 31.05.2027" in tekst
    assert "Termin złożenia: 21.06.2027" in tekst
    assert "  DE: 45000,00 euro" in tekst
    assert "1000,00" not in tekst


def test_scenariusz_3_skrzynka_i_wydruk_za_pierwszy_kwartal(tmp_path, conn):
    _zwolnienie(cfg, conn, od=date(2027, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2027/1", dzien="2027-02-01", netto="1000.00", kraj="DE")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2027, date(2027, 4, 10))
    kwartaly = {p.identyfikator: p for p in pozycje}
    assert kwartaly["sme-informacja:2027-K1"].termin == date(2027, 4, 30)
    assert "sme-informacja:2027-K2" not in kwartaly  # kwartał jeszcze się nie skończył

    sciezka = uslugi_sme.zapisz_wydruk_informacji(_cfg(tmp_path), conn, rok=2027, kwartal=1)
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


def test_panstwo_spoza_listy_odmawia(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1), panstwa=("DE",))

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/1", dzien=date(2026, 5, 1), netto="10.00", kraj="CZ"), "FV/2026/1"
        )
    assert blad.value.kod == "sme.panstwo_spoza_listy"


def test_sprzedaz_przed_dniem_obowiazywania_numeru_odmawia(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 7, 1))

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/1", dzien=date(2026, 6, 30), netto="10.00"), "FV/2026/1"
        )
    assert blad.value.kod == "sme.przed_numerem_ex"


@pytest.mark.parametrize("numer", ["PL123", "DE123456EX", "PL123456"])
def test_zly_numer_ex_odrzucony(cfg, conn, numer):
    with pytest.raises(NieprawidloweDaneError):
        polecenia.zapisz_zwolnienie_sme(
            cfg, conn, numer_ex=numer, panstwa_tekst="DE", od_tekst="2026-01-01", kontekst=kontekst_testowy("test")
        )


def test_polska_i_nieznane_panstwo_odrzucone(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="PL to kraj podatnika"):
        polecenia.zapisz_zwolnienie_sme(
            cfg, conn, numer_ex=NUMER_EX, panstwa_tekst="PL", od_tekst="2026-01-01", kontekst=kontekst_testowy("test")
        )
    with pytest.raises(NieprawidloweDaneError, match="ZZ"):
        polecenia.zapisz_zwolnienie_sme(
            cfg, conn, numer_ex=NUMER_EX, panstwa_tekst="DE,ZZ", od_tekst="2026-01-01", kontekst=kontekst_testowy("test")
        )


def test_kurs_roku_jest_niezmienny(cfg, conn):
    _kurs_roku(cfg, conn, 2026)

    with pytest.raises(NieprawidloweDaneError, match="już jest"):
        _kurs_roku(cfg, conn, 2026, kurs="4.3000")


def test_kurs_z_innego_roku_odrzucony(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="nie jest kursem roku 2027"):
        polecenia.zapisz_kurs_euro_sme(
            cfg, conn,
            rok=2027,
            dzien_kursu_tekst="2026-01-01",
            kurs_tekst="4.2500",
            zrodlo="kurs EBC",
            kontekst=kontekst_testowy("test"),
        )


def test_stan_roku_podaje_kurs_obrot_i_limit(cfg, conn):
    """Obrót UE: 425,00 EUR z faktury w euro plus 4250,00 zł przeliczone kursem 4,2500 (=1000,00 EUR),
    razem 1425,00 euro wobec limitu 100 000 euro (art. 113a ust. 1 pkt 1 ustawy o VAT)."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-10", netto="425.00", kraj="DE", waluta="EUR")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-04-10", netto="4250.00", kraj="PL", waluta="PLN")

    stan = uslugi_sme.stan_roku(conn, 2026)

    assert stan.zwolnienie is not None and stan.zwolnienie.numer_ex == NUMER_EX
    assert stan.kurs == Decimal("4.2500")
    assert stan.kurs_tekst == "4,2500"
    assert stan.kurs_dzien == date(2026, 1, 1)
    assert stan.kurs_zrodlo == "kurs EBC EUR/PLN z 1.01.2026"
    assert stan.limit == Decimal("100000")
    assert stan.obrot == Decimal("1425.00")
    assert stan.brak_obrotu is None
    assert stan.przekroczenie is None
    assert stan.opis_przekroczenia() is None


def test_stan_roku_bez_kursu_podaje_powod_zamiast_zera(cfg, conn):
    """Faktura w złotówkach bez kursu EBC: obrót nie jest zerem, tylko nieznany, z poleceniem wpisania kursu."""
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-04-10", netto="4250.00", kraj="DE", waluta="PLN")

    stan = uslugi_sme.stan_roku(conn, 2026)

    assert stan.kurs is None and stan.kurs_tekst is None
    assert stan.obrot is None
    assert stan.brak_obrotu is not None and "Brak kursu euro EBC na rok 2026" in stan.brak_obrotu


def test_stan_roku_przekroczenie_podaje_sprzedaz_i_termin(cfg, conn):
    """60000,00 + 50000,01 euro = 110000,01 euro. Limit przekracza druga sprzedaz (11.06.2026, czwartek).
    Termin informacji: 15 dni roboczych od 11.06.2026 bez tego dnia: 12.06 (1), 15-19.06 (2-6),
    22-26.06 (7-11), 29.06-2.07 (12-15), wiec 02.07.2026. Swieta w tym okresie nie wypadaja."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-10", netto="60000.00", kraj="DE", waluta="EUR")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-06-11", netto="50000.01", kraj="DE", waluta="EUR")

    stan = uslugi_sme.stan_roku(conn, 2026)

    assert stan.przekroczenie is not None
    assert stan.przekroczenie.sprzedaz.numer == "FV/2026/2"
    assert stan.przekroczenie.suma == Decimal("110000.01")
    assert stan.obrot == Decimal("110000.01")
    opis = stan.opis_przekroczenia()
    assert opis is not None
    assert "Limit przekroczony sprzedażą FV/2026/2 z 11.06.2026 (DE)" in opis
    assert "do 02.07.2026 (art. 113b ust. 17)" in opis


def test_stan_roku_2025_ma_limit_i_przyjmuje_kurs(cfg, conn):
    """Limit 2025 r. jest w rejestrze od 1.01.2025 (art. 10 ustawy z 8.11.2024). Bez kursu stan roku podaje powód,
    a po wpisaniu kursu liczy obrót. 4250,00 zł : 4,2500 = 1000,00 euro."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2025/1", dzien="2025-06-10", netto="4250.00", kraj="DE", waluta="PLN")

    stan = uslugi_sme.stan_roku(conn, 2025)

    assert stan.limit == Decimal("100000")
    assert stan.brak_limitu is None
    assert stan.obrot is None
    assert stan.brak_obrotu is not None and "Brak kursu euro EBC na rok 2025" in stan.brak_obrotu
    assert stan.przekroczenie is None

    _kurs_roku(cfg, conn, 2025)
    stan = uslugi_sme.stan_roku(conn, 2025)

    assert stan.limit == Decimal("100000")
    assert stan.obrot == Decimal("1000.00")
    assert stan.brak_obrotu is None


def test_stan_roku_2026_ma_limit_i_brak_powodu(cfg, conn):
    stan = uslugi_sme.stan_roku(conn, 2026)

    assert stan.limit == Decimal("100000")
    assert stan.brak_limitu is None


# --- skrzynka w 2026 r.: obrót roku poprzedniego wobec limitu roku bieżącego ----------------------


def test_skrzynka_2026_nie_pada_gdy_rok_poprzedni_jest_pod_limitem(cfg, conn):
    """Obrót 2025 = 1000,00 euro, poniżej 100 000 euro: żadnej pozycji, a skrzynka nie pada."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2025/1", dzien="2025-06-10", netto="1000.00", kraj="DE", waluta="EUR")

    assert uslugi_skrzynka._pozycje_sme(conn, 2026, date(2026, 3, 2)) == ()


def test_skrzynka_2026_utrata_gdy_obrot_2025_przekroczyl_100k(cfg, conn):
    """Obrót 2025 = 100 000,01 euro, więcej niż limit 100 000 euro roku 2026 (art. 113a ust. 1 pkt 1):
    zwolnienie SME nie przysługuje w 2026 r. i skrzynka to pokazuje."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2025/1", dzien="2025-11-01", netto="100000.01", kraj="DE", waluta="EUR")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2026, date(2026, 3, 2))

    utraty = [p for p in pozycje if p.identyfikator == "sme-utrata:2026"]
    assert len(utraty) == 1
    assert utraty[0].waga == "Wysoki"


def test_faktura_sme_z_2025_odmawia_po_przekroczeniu_limitu_z_rejestru(cfg, conn):
    """Limit 2025 r. działa na fakturze: 99 999,00 euro z marca plus 2,00 euro z czerwca to 100 001,00 euro,
    więc druga faktura ma odmowę z kodem przekroczenia limitu, a nie wyjątek braku limitu."""
    _zwolnienie(cfg, conn, od=date(2025, 1, 1))
    _kurs_roku(cfg, conn, 2025)
    _sprzedaz_ue(conn, numer="FV/2025/1", dzien="2025-03-01", netto="99999.00", kraj="DE", waluta="EUR")

    # Faktura SME jest w złotych: 8,50 zł po kursie 4,2500 to 2,00 euro.
    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2025/2", dzien=date(2025, 6, 10), netto="8.50"), "FV/2025/2"
        )
    assert blad.value.kod == "sme.limit_przekroczony"


def test_skrzynka_2026_pokazuje_przekroczenie_z_grudnia_2025(cfg, conn):
    """Sprzedaż 12.12.2025 r. przekroczyła 100 000 euro. Termin 15 dni roboczych wypada 9.01.2026 r.: 24.12 jest
    wolny od 2025 r. (Wigilia), 26.12, 1.01 i 6.01 też są wolne. Skrzynka za 2026 r. z 5.01.2026 r. ma pozycję."""
    _zwolnienie(cfg, conn, od=date(2025, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2025/9", dzien="2025-12-12", netto="100000.01", kraj="DE", waluta="EUR")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2026, date(2026, 1, 5))

    przekroczenia = [p for p in pozycje if p.identyfikator == "sme-przekroczenie:2025"]
    assert len(przekroczenia) == 1
    assert przekroczenia[0].termin == date(2026, 1, 9)
    assert przekroczenia[0].waga == "Wysoki"


# --- złożenie informacji kwartalnej: wpis człowieka, odmowy i zniknięcie ze Skrzynki ------------------


def test_zlozenie_informacji_z_przyszlosci_odmawia_bez_wpisu(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    # Dzień programu w tych testach to _DZIS (fixture wyżej), więc „jutro” liczy się od niego, a nie od zegara.
    jutro = _DZIS + timedelta(days=1)

    with pytest.raises(NieprawidloweDaneError, match="z przyszłości"):
        uslugi_sme.zapisz_zlozenie_informacji(
            conn, rok=2026, kwartal=1, data_zlozenia=jutro, kontekst=kontekst_testowy("test sme")
        )
    assert conn.execute("SELECT COUNT(*) FROM sme_informacja_zlozona").fetchone()[0] == 0


def test_zlozenie_informacji_zapisuje_wiersz_i_dziennik(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))

    uslugi_sme.zapisz_zlozenie_informacji(
        conn, rok=2026, kwartal=1, data_zlozenia=date(2026, 5, 4), kontekst=kontekst_testowy("test sme")
    )

    assert uslugi_sme.informacja_zlozona(conn, rok=2026, kwartal=1) == date(2026, 5, 4)
    assert conn.execute("SELECT rok, kwartal, data_zlozenia FROM sme_informacja_zlozona").fetchall() == [
        (2026, 1, "2026-05-04")
    ]
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'sme_informacja_zlozona_zapisana'"
    ).fetchone()[0] == 1


def test_zlozenie_przed_koncem_kwartalu_odmawia_bez_wiersza(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))

    with pytest.raises(NieprawidloweDaneError, match="składa się po jego końcu \\(30.06.2026\\)"):
        uslugi_sme.zapisz_zlozenie_informacji(
            conn, rok=2026, kwartal=2, data_zlozenia=date(2026, 6, 29), kontekst=kontekst_testowy("test sme")
        )
    assert uslugi_sme.informacja_zlozona(conn, rok=2026, kwartal=2) is None


def test_zlozenie_po_przekroczeniu_limitu_przechodzi_przed_koncem_kwartalu(cfg, conn):
    """Limit przekroczony 12.05.2026: informację składa się w 15 dni roboczych od tego dnia (art. 113b ust. 17),
    więc 20.05.2026, przed końcem kwartału, jest dobrą datą. Pozycja przekroczenia znika ze Skrzynki."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/9", dzien="2026-05-12", netto="100000.01", kraj="DE", waluta="EUR")

    with pytest.raises(NieprawidloweDaneError, match="od dnia przekroczenia limitu \\(12.05.2026\\)"):
        uslugi_sme.zapisz_zlozenie_informacji(
            conn, rok=2026, kwartal=2, data_zlozenia=date(2026, 5, 11), kontekst=kontekst_testowy("test sme")
        )
    uslugi_sme.zapisz_zlozenie_informacji(
        conn, rok=2026, kwartal=2, data_zlozenia=date(2026, 5, 20), kontekst=kontekst_testowy("test sme")
    )

    assert uslugi_sme.informacja_zlozona(conn, rok=2026, kwartal=2) == date(2026, 5, 20)
    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2026, date(2026, 7, 10))
    assert [p.identyfikator for p in pozycje] == ["sme-informacja:2026-K1"]


def test_drugie_zlozenie_tego_samego_kwartalu_odmawia(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    uslugi_sme.zapisz_zlozenie_informacji(
        conn, rok=2026, kwartal=1, data_zlozenia=date(2026, 5, 4), kontekst=kontekst_testowy("test sme")
    )

    with pytest.raises(NieprawidloweDaneError, match="już odnotowane z dnia 04.05.2026"):
        uslugi_sme.zapisz_zlozenie_informacji(
            conn, rok=2026, kwartal=1, data_zlozenia=date(2026, 5, 5), kontekst=kontekst_testowy("test sme")
        )
    assert uslugi_sme.informacja_zlozona(conn, rok=2026, kwartal=1) == date(2026, 5, 4)


def test_zlozenie_bez_numeru_ex_i_zly_kwartal_odmawiaja(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="Brak numeru EX"):
        uslugi_sme.zapisz_zlozenie_informacji(
            conn, rok=2026, kwartal=1, data_zlozenia=date(2026, 5, 4), kontekst=kontekst_testowy("test sme")
        )

    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    with pytest.raises(NieprawidloweDaneError, match="Kwartał 5 nie istnieje"):
        uslugi_sme.zapisz_zlozenie_informacji(
            conn, rok=2026, kwartal=5, data_zlozenia=date(2026, 5, 4), kontekst=kontekst_testowy("test sme")
        )


def test_zlozona_informacja_znika_ze_skrzynki(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    przed = uslugi_skrzynka._pozycje_sme(conn, 2026, date(2026, 6, 1))
    assert [p.identyfikator for p in przed] == ["sme-informacja:2026-K1"]

    uslugi_sme.zapisz_zlozenie_informacji(
        conn, rok=2026, kwartal=1, data_zlozenia=date(2026, 5, 4), kontekst=kontekst_testowy("test sme")
    )

    assert uslugi_skrzynka._pozycje_sme(conn, 2026, date(2026, 6, 1)) == ()


# --- skrzynka: informacje kwartalne na przełomie roku i po terminie ---------------------------


def test_skrzynka_w_styczniu_pokazuje_informacje_za_iv_kwartal_roku_poprzedniego(cfg, conn):
    """IV kwartał 2026 kończy się 31.12.2026; termin to 31.01.2027 (niedziela, bez przesunięcia). 10.01.2027 pozycja
    jest, choć rok w skrzynce to już 2027. Zwolnienie od 1.10.2026, więc korzystano tylko w IV kwartale: I, II i III
    kwartał nie objęte zwolnieniem i bez uprzedniego powiadomienia nie dają karty. Pełna lista kart: K4."""
    _zwolnienie(cfg, conn, od=date(2026, 10, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-11-05", netto="1000.00", kraj="DE", waluta="EUR")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2027, date(2027, 1, 10))

    assert [p.identyfikator for p in pozycje] == ["sme-informacja:2026-K4"]
    assert pozycje[0].termin == date(2027, 1, 31)
    assert pozycje[0].waga == "Średni"


def test_skrzynka_za_2026_w_styczniu_2027_pokazuje_iv_kwartal_2026(cfg, conn):
    """Skrzynka liczona za 2026 r., oglądana 10.01.2027. IV kwartał 2026 ma termin 31.01.2027, więc termin
    wypada w roku następnym i filtr po roku terminu nie może jej odrzucić. Pozycja ma wagę Średnia."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-11-05", netto="1000.00", kraj="DE", waluta="EUR")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2026, date(2027, 1, 10))

    iv = [p for p in pozycje if p.identyfikator == "sme-informacja:2026-K4"]
    assert len(iv) == 1
    assert iv[0].termin == date(2027, 1, 31)
    assert iv[0].waga == "Średni"


def test_skrzynka_po_terminie_zostaje_jako_przeterminowana(cfg, conn):
    """I kwartał 2026 miał termin 30.04.2026 (czwartek). 1.06.2026 pozycja zostaje z ostrzeżeniem, że termin
    minął, a program nie wie, czy informację złożono."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2026, date(2026, 6, 1))

    assert [p.identyfikator for p in pozycje] == ["sme-informacja:2026-K1"]
    assert pozycje[0].termin == date(2026, 4, 30)
    assert pozycje[0].waga == "Wysoki"
    assert "Termin minął" in pozycje[0].zdanie


def test_skrzynka_przekroczenie_z_grudnia_pokazuje_sie_w_styczniu(cfg, conn):
    """Obrót 2026: 60 000,00 + 40 000,01 euro. Przekroczenie 28.12.2026 (poniedziałek). 15 dni roboczych:
    29.12 (1), 30.12 (2), 31.12 (3), 4.01 (4), 5.01 (5), 7.01 (6), 8.01 (7), 11.01 (8), 12.01 (9), 13.01 (10),
    14.01 (11), 15.01 (12), 18.01 (13), 19.01 (14), 20.01 (15). Wolne: 1.01 i 6.01.2027. Termin 20.01.2027."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-10", netto="60000.00", kraj="DE", waluta="EUR")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-12-28", netto="40000.01", kraj="DE", waluta="EUR")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2027, date(2027, 1, 10))

    przekroczenia = [p for p in pozycje if p.identyfikator == "sme-przekroczenie:2026"]
    assert len(przekroczenia) == 1
    assert przekroczenia[0].termin == date(2027, 1, 20)
    assert przekroczenia[0].waga == "Wysoki"


# --- waluta inna niż PLN i EUR: odmowa z komunikatem, a nie przeliczenie kursem NBP -------------


def test_skutecznosc_rezygnacji_wedlug_miesiaca_zgloszenia():
    """Art. 113b ust. 10: zgłoszenie w 1. albo 2. miesiącu kwartału działa od 1. miesiąca następnego kwartału,
    w ostatnim od 2. miesiąca. Ręcznie: maj to 2. miesiąc II kwartału, więc od 1.07; marzec to ostatni miesiąc I kwartału,
    więc od 1.05; listopad to 2. miesiąc IV kwartału, więc od 1.01.2027; grudzień to ostatni, więc od 1.02.2027."""
    assert uslugi_sme.skutecznosc_rezygnacji(date(2026, 5, 10)) == date(2026, 7, 1)
    assert uslugi_sme.skutecznosc_rezygnacji(date(2026, 3, 31)) == date(2026, 5, 1)
    assert uslugi_sme.skutecznosc_rezygnacji(date(2026, 11, 3)) == date(2027, 1, 1)
    assert uslugi_sme.skutecznosc_rezygnacji(date(2026, 12, 15)) == date(2027, 2, 1)


def test_rezygnacja_z_jednego_panstwa_konczy_je_i_odmawia_faktury_po_dniu_skutecznosci(cfg, conn):
    """Zgłoszone 10.05.2026, skuteczne od 1.07.2026, więc DE działa do 30.06.2026 włącznie. CZ zostaje, numer EX
    nie jest dezaktywowany. Faktura DE z 1.07 odmawia, a z 30.06 przechodzi."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    zw = uslugi_sme.rezygnuj_zwolnienie(
        conn, panstwa=["DE"], zlozono=date(2026, 5, 10), kontekst=kontekst_testowy("test")
    )
    assert zw.panstwa == ("CZ",)
    assert zw.numer_do is None
    assert zw.panstwo("DE").do == date(2026, 6, 30)
    with pytest.raises(FakturyError, match="przestało obowiązywać 30.06.2026"):
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/7", dzien=date(2026, 7, 1), netto="1000.00"), "FV/2026/7"
        )
    dane = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2026/8", dzien=date(2026, 6, 30), netto="1000.00"), "FV/2026/8"
    )
    assert dane.zwolnienie_sme_ex == NUMER_EX


def test_rezygnacja_ze_wszystkich_panstw_dezaktywuje_numer_ex(cfg, conn):
    """Zgłoszone 10.05.2026 w DE i CZ: numer EX dezaktywowany, ostatni dzień ważności 30.06.2026 (art. 113b ust. 11).
    Ponowny zapis tego samego numeru odmawia: nowy numer nadaje naczelnik."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    zw = uslugi_sme.rezygnuj_zwolnienie(
        conn, panstwa=["DE", "CZ"], zlozono=date(2026, 5, 10), kontekst=kontekst_testowy("test")
    )
    assert zw.panstwa == ()
    assert zw.numer_do == date(2026, 6, 30)
    with pytest.raises(NieprawidloweDaneError, match="został dezaktywowany"):
        uslugi_sme.zapisz_zwolnienie(
            conn, numer_ex=NUMER_EX, panstwa=["DE"], od=date(2026, 7, 1), kontekst=kontekst_testowy("test")
        )


def test_dopisanie_panstwa_nie_przesuwa_dnia_czynnych_panstw(cfg, conn):
    """Numer z DE i CZ od 1.01.2026. Dopisanie AT od 1.06.2026 zostawia DE i CZ z 1.01.2026, a numer EX ma nadal 1.01.2026.
    Dotąd jedna data nadpisywała wszystkie państwa."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    zw = uslugi_sme.zapisz_zwolnienie(
        conn, numer_ex=NUMER_EX, panstwa=["DE", "CZ", "AT"], od=date(2026, 6, 1), kontekst=kontekst_testowy("test")
    )
    assert {p.kod: p.od for p in zw.okresy} == {"AT": date(2026, 6, 1), "CZ": date(2026, 1, 1), "DE": date(2026, 1, 1)}
    assert zw.od == date(2026, 1, 1)


def test_ponowny_zapis_bez_czynnego_panstwa_odmawia(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    with pytest.raises(NieprawidloweDaneError, match="CZ mają czynne zwolnienie"):
        uslugi_sme.zapisz_zwolnienie(
            conn, numer_ex=NUMER_EX, panstwa=["DE"], od=date(2026, 6, 1), kontekst=kontekst_testowy("test")
        )
    assert uslugi_sme.zwolnienie(conn).panstwa == ("CZ", "DE")


def test_rezygnacja_przed_startem_panstwa_odmawia(cfg, conn):
    """Zwolnienie w DE od 1.08.2026. Zgłoszenie 10.05.2026 dałoby koniec 30.06.2026, czyli przed startem: odmowa."""
    _zwolnienie(cfg, conn, od=date(2026, 8, 1), panstwa=("DE",))
    with pytest.raises(NieprawidloweDaneError, match="przed dniem, od którego"):
        uslugi_sme.rezygnuj_zwolnienie(
            conn, panstwa=["DE"], zlozono=date(2026, 5, 10), kontekst=kontekst_testowy("test")
        )
    assert uslugi_sme.zwolnienie(conn).panstwo("DE").do is None


def test_eksport_do_panstwa_spoza_ue_liczy_sie_w_polsce(cfg, conn):
    """Eksport 0 EX do USA: towar wysyłany z Polski jest opodatkowany w Polsce (art. 22 ust. 1 pkt 1 ustawy o VAT),
    więc miejscem opodatkowania jest terytorium UE i sprzedaż wchodzi do obrotu (art. 113a ust. 1 pkt 1).
    Ręcznie: 150 000,00 euro > 100 000 euro, przekroczenie tą sprzedażą."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(
        conn, numer="FV/2026/1", dzien="2026-03-10", netto="150000.00", kraj="US", waluta="EUR", stawka="0 EX"
    )

    stan = uslugi_sme.stan_roku(conn, 2026)

    assert stan.obrot == Decimal("150000.00")
    assert stan.przekroczenie is not None
    assert stan.przekroczenie.sprzedaz.numer == "FV/2026/1"


def test_wdt_liczy_sie_w_polsce_a_usluga_w_kraju_nabywcy(cfg, conn):
    """Informacja kwartalna (art. 113b ust. 15): WDT 30 000 euro do DE to sprzedaż na terytorium PL, a np I 5 000 euro
    dla nabywcy z DE to obrót DE, bo usługa jest opodatkowana w kraju nabywcy. Ręcznie: DE 5 000,00 i PL 30 000,00."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(
        conn, numer="FV/2026/1", dzien="2026-04-10", netto="30000.00", kraj="DE", waluta="EUR", stawka="0 WDT"
    )
    _sprzedaz_ue(
        conn, numer="FV/2026/2", dzien="2026-05-10", netto="5000.00", kraj="DE", waluta="EUR", stawka="np I"
    )

    informacja = uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2)

    assert informacja.obroty == (("DE", Decimal("5000.00")), ("PL", Decimal("30000.00")))


def _raport_kasy_2026_czerwiec(conn) -> None:
    """Raport kasy z 15.06.2026 na 382 500,00 zł netto. Ręcznie: 382 500,00 : 4,2500 = 90 000,00 euro."""
    _raport_kasy(
        conn,
        dowod="RO/2026/0001",
        data="2026-06-15",
        netto="382500.00",
        podatek="87975.00",
        brutto="470475.00",
    )


def test_raport_kasy_wchodzi_do_obrotu_ue(cfg, conn):
    """Kasa: 90 000 euro sprzedaży krajowej z raportu RO plus 20 000 euro faktury do DE z 1.07.2026. Razem 110 000 euro
    przekracza limit tą fakturą. Ręcznie: 90 000,00 + 20 000,00 = 110 000,00 euro."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _raport_kasy_2026_czerwiec(conn)
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-07-01", netto="20000.00", kraj="DE", waluta="EUR")

    stan = uslugi_sme.stan_roku(conn, 2026)

    assert stan.obrot == Decimal("110000.00")
    assert stan.przekroczenie is not None
    assert stan.przekroczenie.sprzedaz.numer == "FV/2026/2"
    assert stan.przekroczenie.suma == Decimal("110000.00")


def test_faktura_do_paragonu_nie_liczy_sie_obok_raportu_kasy(cfg, conn):
    """Faktura do paragonu jest już w raporcie kasy, więc nie wchodzi do obrotu drugi raz. Ręcznie: 90 000,00 euro z RO,
    a 4 250,00 zł (1 000,00 euro) z faktury FP odpada: 90 000,00, nie 91 000,00."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _raport_kasy_2026_czerwiec(conn)
    _sprzedaz_ue(conn, numer="FP/2026/1", dzien="2026-08-01", netto="4250.00", kraj="PL", waluta="PLN")
    conn.execute("UPDATE faktura_sprzedazy SET faktura_do_paragonu = 1 WHERE numer = 'FP/2026/1'")
    conn.commit()

    assert uslugi_sme.stan_roku(conn, 2026).obrot == Decimal("90000.00")


def test_kurs_euro_spoza_pierwszego_tygodnia_stycznia_odrzucony(cfg, conn):
    """Kurs EBC roku to kurs z pierwszego dnia roku albo najbliższego dnia publikacji (art. 113a ust. 8 w zw. z art. 113b
    ust. 21). 8.01.2026 jest poza oknem 1-7 stycznia, więc odmowa bez zapisu. 7.01.2026 przechodzi."""
    with pytest.raises(NieprawidloweDaneError, match="nie jest kursem z początku roku 2026"):
        polecenia.zapisz_kurs_euro_sme(
            cfg,
            conn,
            rok=2026,
            dzien_kursu_tekst="2026-01-08",
            kurs_tekst="4,2500",
            zrodlo="kurs EBC EUR/PLN z 8.01.2026",
            kontekst=kontekst_testowy("kurs"),
        )
    assert uslugi_sme.kurs_euro(conn, 2026) is None

    polecenia.zapisz_kurs_euro_sme(
        cfg,
        conn,
        rok=2026,
        dzien_kursu_tekst="2026-01-07",
        kurs_tekst="4,2500",
        zrodlo="kurs EBC EUR/PLN z 7.01.2026",
        kontekst=kontekst_testowy("kurs"),
    )
    assert uslugi_sme.kurs_euro(conn, 2026) == Decimal("4.2500")


def test_kurs_ebc_waluty_spoza_pierwszego_tygodnia_stycznia_odrzucony(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="nie jest kursem z początku roku 2026"):
        _kurs_waluty(cfg, conn, "SEK", "11,0000", date(2026, 1, 8))
    assert uslugi_sme.kurs_ebc_wpis(conn, 2026, "SEK") is None


def test_korekta_kursu_ebc_przelicza_obrot_nowym_kursem_i_zwraca_faktury(cfg, conn):
    # Wpis SEK 112,3450 zamiast 11,2345 (kurs z 2.01.2026). Ręcznie przed korektą: 5000,00 : 112,3450 = 44,5084, czyli 44,51 euro.
    # Po korekcie: 5000,00 : 11,2345 = 445,0576, czyli 445,06 euro. Faktura z marca idzie do ostrzeżenia.
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-01", netto="5000.00", kraj="DE", waluta="SEK")
    _kurs_waluty(cfg, conn, "SEK", "112,3450", date(2026, 1, 2))
    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("44.51")
    with pytest.raises(NieprawidloweDaneError, match="Podaj powód korekty"):
        uslugi_sme.popraw_kurs_ebc(
            conn, rok=2026, waluta="SEK", dzien_kursu=date(2026, 1, 2), kurs=Decimal("11.2345"),
            zrodlo="kurs EBC SEK z 2.01.2026", powod=" ", kontekst=kontekst_testowy("test"),
        )
    faktury = uslugi_sme.popraw_kurs_ebc(
        conn, rok=2026, waluta="SEK", dzien_kursu=date(2026, 1, 2), kurs=Decimal("11.2345"),
        zrodlo="kurs EBC SEK z 2.01.2026", powod="literówka w kursie", kontekst=kontekst_testowy("test"),
    )
    assert faktury == ("FV/2026/1",)
    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("445.06")
    assert conn.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_ebc_waluty_skorygowany'"
    ).fetchone() == (1,)


def test_faktura_sek_bez_kursu_ebc_nie_blokuje_reszty_obrotu(cfg, conn):
    # Ręcznie: 4250,00 zł przy kursie euro 4,2500 to 1000,00 euro. Faktura w SEK bez kursu EBC
    # SEK nie wchodzi do sumy, nie przerywa jej ani nie blokuje faktur w złotych. Obrót jest pokazany
    # jako niepełny z numerem tej faktury, a nie jako liczba.
    _kurs_roku(cfg, conn, 2026)
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-01", netto="1000.00", kraj="DE", waluta="SEK")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-06-02", netto="4250.00", kraj="PL", waluta="PLN")

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("1000.00")
    stan = uslugi_sme.stan_roku(conn, 2026)
    assert stan.obrot is None
    assert stan.brak_obrotu is not None and "FV/2026/1 z 01.06.2026 w SEK" in stan.brak_obrotu


def test_kurs_ebc_waluty_przelicza_fakture_na_euro_i_wchodzi_do_obrotu(cfg, conn):
    # Ręcznie: 5000,00 SEK / 11,0000 (kurs EBC SEK z 2.01.2026) = 454,5454 euro, zaokrąglone do 454,55.
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _kurs_waluty(cfg, conn, "SEK", "11,0000", date(2026, 1, 2))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-01", netto="5000.00", kraj="DE", waluta="SEK")

    stan = uslugi_sme.stan_roku(conn, 2026)
    assert stan.obrot == Decimal("454.55")
    assert stan.brak_obrotu is None
    inf = uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2)
    assert inf.obroty == (("DE", Decimal("454.55")),)


def test_kurs_ebc_waluty_odrzuca_pln_i_eur_rok_i_drugi_zapis(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="PLN i EUR"):
        _kurs_waluty(cfg, conn, "EUR", "1", date(2026, 1, 2))
    with pytest.raises(NieprawidloweDaneError, match="nie jest kursem roku 2027"):
        polecenia.zapisz_kurs_waluty_sme(
            cfg, conn, rok=2027, waluta="SEK", dzien_kursu_tekst="2026-01-02", kurs_tekst="11,0000",
            zrodlo="kurs EBC", kontekst=kontekst_testowy("test"),
        )
    _kurs_waluty(cfg, conn, "SEK", "11,0000", date(2026, 1, 2))
    with pytest.raises(NieprawidloweDaneError, match="już jest"):
        _kurs_waluty(cfg, conn, "SEK", "12,0000", date(2026, 1, 2))
    # Odrzucone zapisy nie zostawiają wierszy, a kurs roku zostaje ten pierwszy.
    assert [tuple(w) for w in conn.execute("SELECT rok, waluta, kurs FROM kurs_ebc_waluty").fetchall()] == [
        (2026, "SEK", "11.0000")
    ]


def test_informacja_kwartalna_odmawia_przy_sprzedazy_bez_kursu_ebc(cfg, conn):
    # Informacja bez tej sprzedaży byłaby zła, więc nie powstaje, dopóki kurs EBC SEK nie jest wpisany.
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _sprzedaz_ue(conn, numer="FV/2026/5", dzien="2026-05-10", netto="5000.00", kraj="DE", waluta="SEK")

    with pytest.raises(NieprawidloweDaneError, match="SEK"):
        uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2)


def test_faktura_w_walucie_obcej_dla_nabywcy_spoza_ue_nie_blokuje_obrotu(cfg, conn):
    # Sprzedaż do kraju spoza UE nie wchodzi do obrotu SME, więc jej waluta nie ma znaczenia.
    _kurs_roku(cfg, conn, 2026)
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-01", netto="1000.00", kraj="CH", waluta="SEK", stawka="np I")

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("0.00")


def test_faktura_sme_w_pln_odmawia_gdy_rok_ma_sek_bez_kursu_ebc(cfg, conn):
    # Sprzedaż w SEK bez kursu EBC (zwykła WDT) zjada znany limit roku: następna faktura SME dostaje odmowę
    # z numerem i datą faktury w SEK, a nie numer. Faktura SME tego testu jest w złotych, bo sprawdza odmowę z powodu kursu SEK.
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-01", netto="1000.00", kraj="DE", waluta="SEK")

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/3", dzien=date(2026, 12, 10), netto="5000.00"), "FV/2026/3"
        )
    assert blad.value.kod == "sme.brak_kursu_ebc_waluty"
    assert "FV/2026/1 z 01.06.2026 w SEK" in str(blad.value)
    assert "sme kurs-waluty" in str(blad.value)
    # Odmowa nie zapisuje nic: numer faktury SME nie wchodzi do rejestru.
    assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy WHERE numer = 'FV/2026/3'").fetchone()[0] == 0


def test_faktura_sme_w_pln_przechodzi_po_wpisaniu_kursu_ebc(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _kurs_waluty(cfg, conn, "SEK", "11,0000", date(2026, 1, 2))
    # 55 000 SEK / 11,0000 = 5 000,00 euro w obrocie UE; faktura SME w złotych przechodzi.
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-01", netto="55000.00", kraj="DE", waluta="SEK")

    wynik = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2026/2", dzien=date(2026, 12, 10), netto="5000.00"), "FV/2026/2"
    )
    assert wynik.zwolnienie_sme_ex == NUMER_EX


def test_nabywca_z_polski_przy_zwolnieniu_sme_w_de_odmawia_przed_numerem(cfg, conn):
    # Zwolnienie SME w DE dotyczy sprzedaży opodatkowanej w DE. Nabywca z Polski: sprzedaż jest w Polsce
    # (art. 113a ust. 1 pkt 1 ustawy o VAT), więc faktura ze zwolnieniem DE nie dostaje numeru. Odmowa przed
    # przeliczeniem, więc kwoty nie ma. Przed poprawką ta faktura dostała numer EX.
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/9", dzien=date(2026, 5, 1), netto="4250.00", nabywca_kraj="PL"), "FV/2026/9"
        )
    assert blad.value.kod == "sme.nabywca_spoza_panstwa"


def test_informacja_za_kwartal_bez_korzystania_ze_zwolnienia_odmawia(cfg, conn):
    # Rezygnacja z DE i CZ zgłoszona 10.05.2026 jest skuteczna od 1.07.2026 (art. 113b ust. 10), więc ostatni dzień
    # zwolnienia to 30.06.2026. Kwartał II 2026 jeszcze korzystał ze zwolnienia (informacja bez sprzedaży, zera),
    # kwartał III nie, więc informacji za niego nie ma. Przed poprawką program wypisywał plik z zerowymi obrotami.
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    uslugi_sme.rezygnuj_zwolnienie(
        conn, panstwa=["DE", "CZ"], zlozono=date(2026, 5, 10), kontekst=kontekst_testowy("test")
    )

    assert uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2).obroty == ()
    with pytest.raises(NieprawidloweDaneError, match="nie korzystano ze zwolnienia SME"):
        uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=3)


# --- limit 100 000 euro: granica, grosz ponad limit i przeliczenie faktury w złotych (art. 113a ust. 1 pkt 1) ---


def test_obrot_rowny_limitowi_nie_przekracza_a_grosz_wiecej_przekracza(cfg, conn):
    """Równość z limitem go nie przekracza. Obrót 100 000,00 euro: przekroczenia nie ma. Dopiero 0,01 euro
    więcej jest przekroczeniem tą sprzedażą. Ręcznie: 100 000,00 + 0,01 = 100 000,01 euro."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-10", netto="100000.00", kraj="DE", waluta="EUR")
    assert uslugi_sme.przekroczenie(conn, 2026) is None

    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-03-11", netto="0.01", kraj="DE", waluta="EUR")
    przekroczenie = uslugi_sme.przekroczenie(conn, 2026)
    assert przekroczenie is not None
    assert przekroczenie.sprzedaz.numer == "FV/2026/2"
    assert przekroczenie.suma == Decimal("100000.01")


def test_obrot_roku_poprzedniego_rowny_limitowi_nie_wylacza_zwolnienia(cfg, conn):
    """Limit roku poprzedniego też jest „nie przekroczył”: 100 000,00 euro w 2026 r. nie wyłącza zwolnienia w 2027.
    Ręcznie: 42,50 zł : 4,2500 = 10,00 euro, w 2027 r. razem 10,00 euro, pod limitem."""
    _zwolnienie(cfg, conn, od=date(2027, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-11-01", netto="100000.00", kraj="DE", waluta="EUR")
    _kurs_roku(cfg, conn, 2027)

    dane = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2027/1", dzien=date(2027, 1, 5), netto="42.50"), "FV/2027/1"
    )
    assert dane.zwolnienie_sme_ex == NUMER_EX


def test_faktura_w_zlotych_na_granicy_limitu_przechodzi_po_przeliczeniu(cfg, conn):
    """Obrót 90 000,00 euro plus faktura 42 500,00 zł po kursie 4,2500: 42 500,00 : 4,2500 = 10 000,00 euro.
    Razem 100 000,00 euro, równo z limitem, więc zwolnienie zostaje. Bez przeliczenia (42 500 euro) byłaby
    fałszywa odmowa."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-01", netto="90000.00", kraj="DE", waluta="EUR")

    dane = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2026/2", dzien=date(2026, 12, 10), netto="42500.00"), "FV/2026/2"
    )
    assert dane.zwolnienie_sme_ex == NUMER_EX


def test_faktura_w_zlotych_ponad_limit_o_grosz_odmawia(cfg, conn):
    """Obrót 90 000,00 euro plus 42 500,04 zł po kursie 4,2500: 42 500,04 : 4,2500 = 10 000,0094, czyli 10 000,01 euro.
    Razem 100 000,01 euro, o grosz ponad limit: odmowa z kodem sme.limit_przekroczony."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-06-01", netto="90000.00", kraj="DE", waluta="EUR")

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/2", dzien=date(2026, 12, 10), netto="42500.04"), "FV/2026/2"
        )
    assert blad.value.kod == "sme.limit_przekroczony"


def test_drugie_wywolanie_po_wysylce_nie_liczy_faktury_dwa_razy(cfg, conn):
    """Faktura 25 000 euro jest już wysłana, więc jej wiersz stoi w bazie. Obrót przed nią: 60 000 euro (FV/2026/1).
    Ręcznie: 60 000,00 + 25 000,00 = 85 000,00 euro, pod limitem 100 000,00. Przed poprawką wiersz własny dodawał
    się drugi raz: 60 000 + 25 000 + 25 000 = 110 000 euro i faktura dostawała odmowę po wysyłce."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-01", netto="60000.00", kraj="DE", waluta="EUR")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-06-02", netto="25000.00", kraj="DE", waluta="EUR")

    dane = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2026/2", dzien=date(2026, 6, 2), netto="25000.00", waluta="EUR"), "FV/2026/2"
    )
    assert dane.zwolnienie_sme_ex == NUMER_EX


def test_obrot_80k_i_faktura_25k_odmawia_przed_numerem(cfg, conn):
    """Obrót 80 000 euro (FV/2026/1) i nowa faktura 25 000 euro: 80 000,00 + 25 000,00 = 105 000,00 euro, ponad
    limit 100 000,00. Odmowa przed numerem, bez wiersza własnego w bazie (przed wysyłką)."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-01", netto="80000.00", kraj="DE", waluta="EUR")

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/2", dzien=date(2026, 6, 2), netto="25000.00", waluta="EUR"), "FV/2026/2"
        )
    assert blad.value.kod == "sme.limit_przekroczony"


def test_trzecia_faktura_liczy_dwie_poprzednie_raz(cfg, conn):
    """Obrót przed FV/2026/3: 60 000 + 25 000 = 85 000 euro (obie wysłane, każda liczy się raz).
    15 000,00 euro daje 100 000,00, czyli równo z limitem, więc przechodzi. 15 000,01 daje 100 000,01: odmowa."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-01", netto="60000.00", kraj="DE", waluta="EUR")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-06-02", netto="25000.00", kraj="DE", waluta="EUR")

    dane = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2026/3", dzien=date(2026, 7, 1), netto="15000.00", waluta="EUR"), "FV/2026/3"
    )
    assert dane.zwolnienie_sme_ex == NUMER_EX

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/3", dzien=date(2026, 7, 1), netto="15000.01", waluta="EUR"), "FV/2026/3"
        )
    assert blad.value.kod == "sme.limit_przekroczony"


def _ioss(conn: sqlite3.Connection, *, rok: int, miesiac: int, kraj: str, netto: str, waluta: str, kurs_pln=None) -> None:
    """Wpis zestawienia IOSS tak, jak zapisuje go `uslugi.oss` (stawka państwa 19%)."""
    conn.execute(
        "INSERT INTO ioss_zestawienie (rok, miesiac, kraj, stawka_panstwa, netto, waluta, kurs_pln) "
        "VALUES (?, ?, ?, '19', ?, ?, ?)",
        (rok, miesiac, kraj, netto, waluta, kurs_pln),
    )
    conn.commit()


def test_zestawienie_ioss_wchodzi_do_obrotu_ue(cfg, conn):
    """Sprzedaż SME 70 000,00 euro w marcu i IOSS 40 000,00 euro za czerwiec (DE). Obrót roku: 70 000,00 + 40 000,00 =
    110 000,00 euro. Przekroczenie wypada na wpisie IOSS, dzień 30.06.2026 (ostatni dzień miesiąca), przy sumie 110 000,00.
    Przed poprawką IOSS nie wchodziło do obrotu: 70 000,00 euro, bez przekroczenia."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-10", netto="70000.00", kraj="DE", waluta="EUR")
    _ioss(conn, rok=2026, miesiac=6, kraj="DE", netto="40000.00", waluta="EUR")

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("110000.00")
    przekroczenie = uslugi_sme.przekroczenie(conn, 2026)
    assert przekroczenie is not None
    assert przekroczenie.sprzedaz.numer == "IOSS 2026-06 DE"
    assert przekroczenie.sprzedaz.dzien == date(2026, 6, 30)
    assert przekroczenie.suma == Decimal("110000.00")


def test_faktura_sme_po_ioss_ponad_limit_odmawia(cfg, conn):
    """Po IOSS (110 000,00 euro) nowa faktura SME 1 000,00 euro przekroczy limit: odmowa przed numerem."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-10", netto="70000.00", kraj="DE", waluta="EUR")
    _ioss(conn, rok=2026, miesiac=6, kraj="DE", netto="40000.00", waluta="EUR")

    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/2", dzien=date(2026, 7, 1), netto="1000.00", waluta="EUR"), "FV/2026/2"
        )
    assert blad.value.kod == "sme.limit_przekroczony"


def test_ioss_w_zlotych_przelicza_kursem_ebc_roku(cfg, conn):
    """IOSS 4 250,00 zł za czerwiec przy kursie EBC 4,2500: 4 250,00 : 4,2500 = 1 000,00 euro."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _ioss(conn, rok=2026, miesiac=6, kraj="DE", netto="4250.00", waluta="PLN", kurs_pln="4.2500")

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("1000.00")


def test_ioss_w_zlotych_bez_kursu_euro_odmawia(cfg, conn):
    """Bez kursu EBC roku nie ma jak przeliczyć złotowego IOSS: obrót odmawia, tak jak przy fakturze bez kursu."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _ioss(conn, rok=2026, miesiac=6, kraj="DE", netto="4250.00", waluta="PLN", kurs_pln="4.2500")

    with pytest.raises(NieprawidloweDaneError, match="Brak kursu euro EBC na rok 2026"):
        uslugi_sme.suma_roku(conn, 2026)


def _korygowana_sme(conn: sqlite3.Connection, *, netto_po: str) -> int:
    """Faktura FV/2026/1 60 000,00 euro do DE i korekta FK typu 2 do `netto_po` euro. Korekta ma dwa wiersze, jak
    zapisuje `faktury.wystaw`: stan przed (60 000,00, `stan_przed`) i stan po (`netto_po`). Zwraca id korekty."""
    fv = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-03-01", pozycje=(("zw", "60000.00", "0.00"),))
    fk = _dodaj_fakture_sprzedazy(
        conn,
        numer="FK/2026/1",
        data="2026-04-01",
        pozycje=(("zw", "60000.00", "0.00"), ("zw", netto_po, "0.00")),
        seria="FK",
        koryguje_fakture_id=fv,
        typ_korekty=2,
    )
    conn.execute("UPDATE pozycja_faktury_sprzedazy SET stan_przed = 1 WHERE faktura_id = ? AND lp = 1", (fk,))
    conn.execute(
        "UPDATE faktura_sprzedazy SET nabywca_kod_kraju = 'DE', waluta = 'EUR' WHERE id IN (?, ?)", (fv, fk)
    )
    conn.commit()
    _zapisz_xml_sme(conn, fv, numer="FV/2026/1", dzien=date(2026, 3, 1), kraj="DE", netto="60000.00", waluta="EUR")
    _zapisz_xml_sme(conn, fk, numer="FK/2026/1", dzien=date(2026, 4, 1), kraj="DE", netto=netto_po, waluta="EUR")
    return fk


# Zamówienie 200 000,00 zł netto przy 23% (dane fikcyjne). Zaliczka 30%: 73 800,00 zł brutto przy 23%, czyli
# 73 800,00 : 1,23 = 60 000,00 zł netto. Pozycje ZAL i ROZ niosą całe zamówienie, kwoty są w XML dokumentu.
_ZAMOWIENIE_200K = (
    PozycjaFaktury(
        nazwa="Realizacja", ilosc=Decimal("1"), jm="szt.", cena_netto=Decimal("200000.00"), stawka_vat="23"
    ),
)
_ZAL_30_PROC = DaneZaliczki(kwota_zaplaty=Decimal("73800.00"), stawka="23", data_otrzymania=date(2026, 3, 10))


def _zaliczka_sme(conn, tmp_path) -> int:
    return _wystawiona_zaliczka(
        conn,
        tmp_path,
        data_otrzymania="2026-03-10",
        data_wystawienia="2026-03-10",
        kwota="73800.00",
        stawka="23",
        pozycje=_ZAMOWIENIE_200K,
    )


def _rozliczenie_sme(conn, tmp_path, zal_id: int) -> int:
    """ROZ przyjęta z pozycjami całego zamówienia i XML-em, który niesie zaliczkę 60 000,00 zł netto:
    netto ROZ to 200 000,00 - 60 000,00 = 140 000,00 zł."""
    roz = zarezerwuj_numer(conn, 2026, "ROZ")
    conn.execute(
        "UPDATE faktura_sprzedazy SET status = 'przyjeta', data_wystawienia = '2026-04-30', "
        "data_sprzedazy = '2026-04-30' WHERE id = ?",
        (roz.id,),
    )
    conn.execute(
        "INSERT INTO pozycja_faktury_sprzedazy (faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto, "
        "stawka_vat, kwota_vat, wartosc_brutto, zalacznik_15, stan_przed) "
        "VALUES (?, 1, 'Realizacja', '1', 'szt.', '200000.00', '200000.00', '23', '46000.00', '246000.00', 0, 0)",
        (roz.id,),
    )
    conn.execute("INSERT INTO rozliczenie_zaliczki (rozliczenie_id, zaliczka_id) VALUES (?, ?)", (roz.id, zal_id))
    _zapisz_xml(
        conn,
        tmp_path,
        roz.id,
        DaneFaktury(
            jst=False,
            gv=False,
            numer=roz.numer,
            data_wystawienia=date(2026, 4, 30),
            data_sprzedazy=date(2026, 4, 30),
            miejsce_wystawienia="Testowo",
            sprzedawca=Podmiot(nip="1234563218", nazwa="Sprzedawca Testowy", adres_l1="ul. A 1", adres_l2="00-001 A"),
            nabywca=Podmiot(nip="2222222222", nazwa="Nabywca Testowy", adres_l1="ul. B 2", adres_l2="00-002 B"),
            tryb_vat="vat",
            pozycje=_ZAMOWIENIE_200K,
            rozliczone_zaliczki=(ZaliczkaRozliczana(numer="ZAL/2026/1", nr_ksef=None, zaliczka=_ZAL_30_PROC),),
        ),
    )
    return roz.id


def test_zaliczka_liczy_sie_kwota_z_xml_a_nie_cale_zamowienie(cfg, conn, tmp_path):
    """Zaliczka 30% zamówienia 200 000,00 zł: 60 000,00 zł netto. Euro kursem 4,2500: 60 000,00 : 4,2500 = 14 117,647,
    czyli 14 117,65 euro. Pozycje zaliczki niosą całe zamówienie, więc przed poprawką obrót wyniósłby 47 058,82 euro."""
    _kurs_roku(cfg, conn, 2026)
    _zaliczka_sme(conn, tmp_path)

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("14117.65")


def test_po_rozliczeniu_obrot_zaliczki_i_roz_to_200k_zl(cfg, conn, tmp_path):
    """Zaliczka 60 000,00 zł i rozliczenie 140 000,00 zł razem to 200 000,00 zł netto. W euro każdy dokument
    przelicza się osobno, jak w rejestrze: 60 000,00 : 4,2500 = 14 117,65 i 140 000,00 : 4,2500 = 32 941,18,
    razem 47 058,83 euro. Jedna konwersja 200 000 zł dałaby 47 058,82; grosz różnicy to zaokrąglenie dokumentów."""
    _kurs_roku(cfg, conn, 2026)
    zal = _zaliczka_sme(conn, tmp_path)
    _rozliczenie_sme(conn, tmp_path, zal)

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("47058.83")


def test_storno_raportu_kasy_liczy_sie_w_dacie_raportu(cfg, conn):
    """Raport kasy z 30.12.2026 na 500 000,00 zł netto zamiast 5 000,00 zł, storno w styczniu 2027 i poprawny raport 5 000,00 zł.
    Storno zdejmuje 500 000,00 zł w dacie raportu (30.12.2026), a nie w styczniu. Ręcznie: 500 000,00 : 4,2500 = 117 647,06 euro
    (zdjęte stornem), a 5 000,00 : 4,2500 = 1 176,47 euro zostaje w 2026 r. W 2027 r. nie ma obrotu z tego raportu.
    Przed poprawką storno liczyło się w 2027 r. (ujemnie) i 2026 r. przekraczał limit przed zdjęciem."""
    _kurs_roku(cfg, conn, 2026)
    _raport_kasy(conn, dowod="RO/2026/1", data="2026-12-30", netto="500000.00", podatek="115000.00", brutto="615000.00")
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, podatek, "
        "k_19, k_20, koryguje_dowod) VALUES ('2027-01', 'RO/2027/1', '2027-01-08', '23', '-615000.00', "
        "'-500000.00', '-115000.00', '-500000.00', '-115000.00', 'RO/2026/1')"
    )
    conn.commit()
    _raport_kasy(conn, dowod="RO/2026/2", data="2026-12-30", netto="5000.00", podatek="1150.00", brutto="6150.00")

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("1176.47")
    assert uslugi_sme.suma_roku(conn, 2027) == Decimal("0")
    assert uslugi_sme.przekroczenie(conn, 2026) is None


def test_storno_bez_raportu_odmawia(cfg, conn):
    """Storno wskazuje raport RO/2026/99, którego nie ma. Nie wiadomo, którego dnia zdjąć kwotę, więc odmowa."""
    _kurs_roku(cfg, conn, 2026)
    conn.execute(
        "INSERT INTO rejestr_vat_raport_kasy (okres, dowod_sprzedazy, data_raportu, stawka, brutto, netto, podatek, "
        "k_19, k_20, koryguje_dowod) VALUES ('2027-01', 'RO/2027/1', '2027-01-08', '23', '-615.00', '-500.00', "
        "'-115.00', '-500.00', '-115.00', 'RO/2026/99')"
    )
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_sme.suma_roku(conn, 2026)
    assert blad.value.kod == "sme.storno_bez_raportu"


def test_zwykle_zwolnienie_do_de_i_us_liczy_sie_w_polsce(cfg, conn):
    """Zwykłe zwolnienie (`zw` bez P_19C) to sprzedaż krajowa, która w rejestrze VAT zostaje w K_10. Nabywca z DE
    i nabywca z US (oba bez P_19C) liczą się w Polsce: 1 000,00 + 2 000,00 = 3 000,00 euro. Przed poprawką 1 000 euro
    wypadało jako DE, a sprzedaż do US znikała z obrotu UE."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    de = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-05-10", pozycje=(("zw", "1000.00", "0.00"),))
    us = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-05-11", pozycje=(("zw", "2000.00", "0.00"),))
    conn.execute("UPDATE faktura_sprzedazy SET nabywca_kod_kraju = 'DE', waluta = 'EUR' WHERE id = ?", (de,))
    conn.execute("UPDATE faktura_sprzedazy SET nabywca_kod_kraju = 'US', waluta = 'EUR' WHERE id = ?", (us,))
    conn.commit()
    _zapisz_xml_bez_sme(conn, de)
    _zapisz_xml_bez_sme(conn, us)

    informacja = uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2)

    assert dict(informacja.obroty) == {"PL": Decimal("3000.00")}


def test_zwolnienie_sme_liczy_sie_w_kraju_nabywcy(cfg, conn):
    """Zwolnienie SME z P_19C do DE: 1 000,00 euro to obrót DE, a nie PL."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-05-10", netto="1000.00", kraj="DE", waluta="EUR")

    informacja = uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2)

    assert dict(informacja.obroty) == {"DE": Decimal("1000.00")}


def test_zwolniona_sprzedaz_spoza_pl_bez_xml_odmawia(cfg, conn):
    """Zwolniona sprzedaż do nabywcy spoza PL bez XML: nie wiadomo, czy to SME, więc obrót nie przypisuje jej do państwa."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    fv = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-05-10", pozycje=(("zw", "1000.00", "0.00"),))
    conn.execute("UPDATE faktura_sprzedazy SET nabywca_kod_kraju = 'DE', waluta = 'EUR' WHERE id = ?", (fv,))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_sme.suma_roku(conn, 2026)
    assert blad.value.kod == "sme.zw_bez_xml"


def test_zaliczka_bez_xml_odmawia_zamiast_liczyc_pozycji(cfg, conn, tmp_path):
    """Zaliczka bez XML nie ma kwot dokumentu. Program nie liczy wtedy całego zamówienia z pozycji."""
    _kurs_roku(cfg, conn, 2026)
    zal = _zaliczka_sme(conn, tmp_path)
    conn.execute("UPDATE faktura_sprzedazy SET sciezka_xml = NULL WHERE id = ?", (zal,))
    conn.commit()

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_sme.suma_roku(conn, 2026)
    assert blad.value.kod == "sme.xml_zal_roz"


def test_korekta_sme_odejmuje_wiersz_stan_przed(cfg, conn):
    """Obrót roku z faktury 60 000,00 euro i korekty do 50 000,00 euro: 60 000,00 - 60 000,00 + 50 000,00 = 50 000,00.
    Przed poprawką wiersz sprzed korekty dodawał się: 60 000 + 60 000 + 50 000 = 170 000 euro."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _korygowana_sme(conn, netto_po="50000.00")

    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("50000.00")


def test_po_korekcie_do_50k_kolejna_faktura_45k_przechodzi(cfg, conn):
    """Po korekcie obrót to 50 000,00 euro, więc faktura 45 000,00 euro daje 95 000,00: pod limitem.
    Przy błędnym obrocie 170 000 euro ta sama faktura byłaby odrzucona."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _korygowana_sme(conn, netto_po="50000.00")

    dane = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2026/2", dzien=date(2026, 7, 1), netto="45000.00", waluta="EUR"), "FV/2026/2"
    )
    assert dane.zwolnienie_sme_ex == NUMER_EX


# --- uprzednie powiadomienie (art. 113b ust. 16 ustawy o VAT) -------------------------------------


def _nadaj_numer(cfg, conn: sqlite3.Connection, *, od: str, uprzednie: str = "", panstwa: str = "DE,CZ") -> None:
    polecenia.zapisz_zwolnienie_sme(
        cfg,
        conn,
        numer_ex=NUMER_EX,
        panstwa_tekst=panstwa,
        od_tekst=od,
        uprzednie_tekst=uprzednie,
        kontekst=kontekst_testowy("test sme"),
    )


def test_uprzednie_w_kwartale_przed_nadaniem_daje_informacje_z_terminem_nadania(cfg, conn):
    """Uprzednie powiadomienie 4.05.2026 (II kwartał), numer EX nadany 3.08.2026 (III kwartał). Informacja za II kwartał
    jest dopuszczona i składa się razem z informacją za III kwartał, czyli do 31.10.2026 (art. 113b ust. 16).
    WDT 30 000,00 euro do DE to sprzedaż opodatkowana w Polsce, więc obrót PL: 30 000,00 euro."""
    _nadaj_numer(cfg, conn, od="2026-08-03", uprzednie="2026-05-04")
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-05-12", netto="30000.00", kraj="DE", stawka="0 WDT")

    informacja = uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2)

    assert informacja.przed_nadaniem is True
    assert informacja.termin == date(2026, 10, 31)
    assert informacja.numery_ex == (NUMER_EX,)
    assert informacja.obroty == (("PL", Decimal("30000.00")),)
    assert (informacja.okres_od, informacja.okres_do) == (date(2026, 4, 1), date(2026, 6, 30))


def test_informacja_za_kwartal_przed_uprzednim_powiadomieniem_odmawia(cfg, conn):
    """Uprzednie w II kwartale, więc I kwartał 2026 nie jest objęty: nie korzystano ze zwolnienia i informacji nie ma."""
    _nadaj_numer(cfg, conn, od="2026-08-03", uprzednie="2026-05-04")

    with pytest.raises(NieprawidloweDaneError, match="nie korzystano ze zwolnienia SME"):
        uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=1)


def test_stary_profil_bez_daty_uprzedniego_prosi_o_date(cfg, conn):
    """Numer bez daty uprzedniego powiadomienia: program jej nie zgaduje. Informacja za II kwartał odmawia z prośbą o datę,
    Skrzynka pokazuje tę prośbę, a po wpisaniu daty informacja się otwiera."""
    _nadaj_numer(cfg, conn, od="2026-08-03")

    with pytest.raises(NieprawidloweDaneError, match="sme uprzednie") as blad:
        uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2)
    assert blad.value.kod == "sme.brak_daty_uprzedniego"

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2026, date(2026, 11, 10))
    assert f"sme-uprzednie-brak:{NUMER_EX}" in [p.identyfikator for p in pozycje]
    assert "sme-informacja:2026-K2" not in [p.identyfikator for p in pozycje]

    uslugi_sme.ustaw_uprzednie_powiadomienie(conn, data=date(2026, 5, 4), kontekst=kontekst_testowy("test sme"))
    assert uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2).przed_nadaniem is True


def test_uprzednie_dla_dezaktywowanego_numeru_zdejmuje_jego_karte(cfg, conn):
    """Stary numer PL123456EX dezaktywowany 1.05.2026, nowy PL999999EX od 1.06.2026. Oba bez daty uprzedniego
    powiadomienia, więc Skrzynka ma dwie karty. Data dla starego numeru (`numer_ex`) zdejmuje jego kartę, a karta
    nowego zostaje. Ręcznie: data 15.12.2025 jest przed nadaniem starego numeru (1.01.2026).
    Kod sprzed poprawki: funkcja nie zna numeru, więc data trafia do bieżącego PL999999EX i karta starego zostaje."""
    _nadaj_numer(cfg, conn, od="2026-01-01")
    uslugi_sme.dezaktywuj_numer_ex(
        conn, dzien=date(2026, 5, 1), podstawa="art. 113b ust. 12 pkt 1", kontekst=kontekst_testowy("test")
    )
    polecenia.zapisz_zwolnienie_sme(
        cfg, conn, numer_ex="PL999999EX", panstwa_tekst="DE", od_tekst="2026-06-01", kontekst=kontekst_testowy("test")
    )

    def karty() -> list[str]:
        return [p.identyfikator for p in uslugi_skrzynka._pozycje_sme(conn, 2026, date(2026, 6, 10))]

    assert "sme-uprzednie-brak:PL123456EX" in karty()
    assert "sme-uprzednie-brak:PL999999EX" in karty()

    wynik = uslugi_sme.ustaw_uprzednie_powiadomienie(
        conn, data=date(2025, 12, 15), numer_ex="PL123456EX", kontekst=kontekst_testowy("test")
    )

    # Wynik to numer, który dostał datę, a nie bieżący: CLI i strona podają jego numer i datę. Kod sprzed poprawki
    # zwracał bieżący numer PL999999EX z datą `None`, więc asercja na numer padała.
    assert wynik.numer_ex == "PL123456EX"
    assert wynik.uprzednie_powiadomienie == date(2025, 12, 15)
    assert "sme-uprzednie-brak:PL123456EX" not in karty()
    assert "sme-uprzednie-brak:PL999999EX" in karty()
    assert {n.numer_ex: n.uprzednie_powiadomienie for n in uslugi_sme.numery(conn)} == {
        "PL123456EX": date(2025, 12, 15),
        "PL999999EX": None,
    }


def test_uprzednie_po_nadaniu_numeru_odmawia(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="po dacie numeru EX") as blad:
        _nadaj_numer(cfg, conn, od="2026-08-03", uprzednie="2026-09-01")
    assert blad.value.kod == "sme.uprzednie_po_numerze"
    assert uslugi_sme.zwolnienie(conn) is None


def test_skrzynka_pokazuje_kwartal_przed_nadaniem_z_terminem_nadania(cfg, conn):
    """Dzisiaj 10.11.2026. Informacja za II kwartał (przed nadaniem) i za III kwartał (nadanie) mają wspólny termin
    31.10.2026, który już minął, więc obie pozycje są wysokiej wagi. IV kwartał jeszcze nie minął, ale nie korzystano."""
    _nadaj_numer(cfg, conn, od="2026-08-03", uprzednie="2026-05-04")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2026, date(2026, 11, 10))

    assert [p.identyfikator for p in pozycje] == ["sme-informacja:2026-K2", "sme-informacja:2026-K3"]
    przed, nadanie = pozycje
    assert przed.termin == date(2026, 10, 31) and nadanie.termin == date(2026, 10, 31)
    assert przed.waga == "Wysoki" and nadanie.waga == "Wysoki"
    assert "przed nadaniem" in przed.tytul
    assert "przed nadaniem" not in nadanie.tytul


# --- kurs euro EBC: korekta z powodem (jak kurs waluty) -----------------------------------------


def test_korekta_kursu_euro_przelicza_obrot_i_zapisuje_powod(cfg, conn):
    """Kurs wpisany jako 42,5000 zamiast 4,2500. Sprzedaż 42 500,00 zł: przy 42,5000 to 1 000,00 euro, przy 4,2500 to
    42 500,00 : 4,2500 = 10 000,00 euro. Korekta zwraca fakturę w złotych jako ostrzeżenie i zapisuje stary i nowy kurs."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    polecenia.zapisz_kurs_euro_sme(
        cfg,
        conn,
        rok=2026,
        dzien_kursu_tekst="2026-01-02",
        kurs_tekst="42,5000",
        zrodlo="kurs EBC EUR/PLN z 2.01.2026",
        kontekst=kontekst_testowy("kurs"),
    )
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-10", netto="42500.00", kraj="DE", waluta="PLN", stawka="23")
    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("1000.00")

    faktury = uslugi_sme.popraw_kurs_euro(
        conn,
        rok=2026,
        dzien_kursu=date(2026, 1, 2),
        kurs=Decimal("4.2500"),
        zrodlo="kurs EBC EUR/PLN z 2.01.2026",
        powod="literówka w kursie",
        kontekst=kontekst_testowy("korekta"),
    )

    assert faktury == ("FV/2026/1",)
    assert uslugi_sme.suma_roku(conn, 2026) == Decimal("10000.00")
    assert uslugi_sme.kurs_euro(conn, 2026) == Decimal("4.2500")
    przed, po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'kurs_euro_sme_skorygowany'"
    ).fetchone()
    assert json.loads(przed)["kurs"] == "42.5000"
    assert json.loads(po) == {
        "kurs": "4.2500", "dzien_kursu": "2026-01-02", "zrodlo": "kurs EBC EUR/PLN z 2.01.2026",
        "rok": 2026, "powod": "literówka w kursie",
    }


def test_korekta_kursu_euro_bez_powodu_i_bez_kursu_odmawia(cfg, conn):
    with pytest.raises(NieprawidloweDaneError, match="nie ma, więc nie ma czego korygować"):
        uslugi_sme.popraw_kurs_euro(
            conn,
            rok=2026,
            dzien_kursu=date(2026, 1, 2),
            kurs=Decimal("4.2500"),
            zrodlo="kurs EBC EUR/PLN z 2.01.2026",
            powod="kontrola",
            kontekst=kontekst_testowy("korekta"),
        )

    _kurs_roku(cfg, conn, 2026)
    with pytest.raises(NieprawidloweDaneError, match="powód") as blad:
        uslugi_sme.popraw_kurs_euro(
            conn,
            rok=2026,
            dzien_kursu=date(2026, 1, 2),
            kurs=Decimal("4.2500"),
            zrodlo="kurs EBC EUR/PLN z 2.01.2026",
            powod="  ",
            kontekst=kontekst_testowy("korekta"),
        )
    assert blad.value.kod == "sme.powod"
    assert uslugi_sme.kurs_euro(conn, 2026) == Decimal("4.2500")


# --- wiele okresów i numerów EX: nic nie kasuje historii ----------------------------------------


def test_nowy_okres_panstwa_nie_kasuje_zamknietego(cfg, conn):
    """DE zamknięte rezygnacją zgłoszoną 10.05.2026 (ostatni dzień 30.06.2026). Ponowne zgłoszenie DE od 1.08.2026
    dopisuje nowy okres: stary zostaje. Sprzedaż w DE z 15.06.2026 ma zwolnienie, z 10.07.2026 nie ma (przerwa)."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    uslugi_sme.rezygnuj_zwolnienie(conn, panstwa=["DE"], zlozono=date(2026, 5, 10), kontekst=kontekst_testowy("test"))

    polecenia.zapisz_zwolnienie_sme(
        cfg,
        conn,
        numer_ex=NUMER_EX,
        panstwa_tekst="DE,CZ",
        od_tekst="2026-08-01",
        kontekst=kontekst_testowy("test"),
    )

    okresy = [(p.kod, p.od, p.do) for p in uslugi_sme.zwolnienie(conn).okresy]
    assert okresy == [
        ("CZ", date(2026, 1, 1), None),
        ("DE", date(2026, 1, 1), date(2026, 6, 30)),
        ("DE", date(2026, 8, 1), None),
    ]
    dane = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2026/7", dzien=date(2026, 6, 15), netto="1000.00"), "FV/2026/7"
    )
    assert dane.zwolnienie_sme_ex == NUMER_EX
    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/8", dzien=date(2026, 7, 10), netto="1000.00"), "FV/2026/8"
        )
    assert blad.value.kod == "sme.przed_panstwem"


def test_nowy_numer_ex_nie_kasuje_historii(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    uslugi_sme.rezygnuj_zwolnienie(
        conn, panstwa=["DE", "CZ"], zlozono=date(2026, 5, 10), kontekst=kontekst_testowy("test")
    )

    polecenia.zapisz_zwolnienie_sme(
        cfg,
        conn,
        numer_ex="PL999999EX",
        panstwa_tekst="DE",
        od_tekst="2026-07-01",
        kontekst=kontekst_testowy("test"),
    )

    numery = uslugi_sme.numery(conn)
    assert [(n.numer_ex, n.numer_do) for n in numery] == [(NUMER_EX, date(2026, 6, 30)), ("PL999999EX", None)]
    assert [(p.kod, p.do) for p in numery[0].okresy] == [("CZ", date(2026, 6, 30)), ("DE", date(2026, 6, 30))]
    assert uslugi_sme.zwolnienie(conn).numer_ex == "PL999999EX"


def test_migracja_0432_zachowuje_numer_i_dwa_panstwa_z_rezygnacja(tmp_path):
    """Baza z numerem EX, DE zrezygnowanym 30.06.2026 i CZ czynnym, sprzed migracji 0432. Po niej nic nie znika:
    numer, daty i oba państwa są w nowych tabelach, a stary profil nie ma daty uprzedniego powiadomienia."""
    katalog = tmp_path / "przed0432"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.stem < "0432":
            shutil.copy(plik, katalog / plik.name)
    conn = db.polacz(tmp_path / "przed0432.db")
    db.migruj(conn, katalog=katalog)
    conn.execute(
        "INSERT INTO zwolnienie_sme (id, numer_ex, numer_od, numer_do) VALUES (1, ?, '2026-01-01', NULL)", (NUMER_EX,)
    )
    conn.execute(
        "INSERT INTO zwolnienie_sme_panstwo (panstwo, od, do) VALUES ('CZ', '2026-01-01', NULL), "
        "('DE', '2026-01-01', '2026-06-30')"
    )
    conn.commit()

    db.migruj(conn)

    assert conn.execute(
        "SELECT id, numer_ex, numer_od, numer_do, uprzednie_powiadomienie FROM zwolnienie_sme"
    ).fetchall() == [(1, NUMER_EX, "2026-01-01", None, None)]
    assert conn.execute(
        "SELECT numer_id, panstwo, od, do FROM zwolnienie_sme_panstwo ORDER BY panstwo"
    ).fetchall() == [(1, "CZ", "2026-01-01", None), (1, "DE", "2026-01-01", "2026-06-30")]
    zw = uslugi_sme.zwolnienie(conn)
    assert zw.panstwa == ("CZ",)
    assert zw.panstwo("DE").do == date(2026, 6, 30)
    assert zw.uprzednie_powiadomienie is None


# --- dezaktywacja numeru EX z datą (art. 113b ust. 12) -------------------------------------------


def test_dezaktywacja_zamyka_okresy_i_pozwala_wpisac_nowy_numer(cfg, conn):
    """Postanowienie z 1.05.2026: okresy DE i CZ kończą się 30.04.2026 włącznie, numer dezaktywowany. Nowy numer
    PL999999EX od 1.06.2026 da się wpisać. Sprzedaż 30.04.2026 idzie starym numerem, a 10.05.2026 nie ma zwolnienia."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)

    zw = uslugi_sme.dezaktywuj_numer_ex(
        conn, dzien=date(2026, 5, 1), podstawa="art. 113b ust. 12 pkt 1", kontekst=kontekst_testowy("test")
    )

    assert zw.numer_do == date(2026, 4, 30)
    assert zw.panstwa == ()
    assert [p.do for p in zw.okresy] == [date(2026, 4, 30), date(2026, 4, 30)]
    polecenia.zapisz_zwolnienie_sme(
        cfg, conn, numer_ex="PL999999EX", panstwa_tekst="DE", od_tekst="2026-06-01", kontekst=kontekst_testowy("test")
    )
    assert uslugi_sme.zwolnienie(conn).numer_ex == "PL999999EX"
    dane = uslugi_sme.zastosuj_zwolnienie(
        conn, _faktura_sme("FV/2026/9", dzien=date(2026, 4, 30), netto="1000.00"), "FV/2026/9"
    )
    assert dane.zwolnienie_sme_ex == NUMER_EX
    with pytest.raises(FakturyError) as blad:
        uslugi_sme.zastosuj_zwolnienie(
            conn, _faktura_sme("FV/2026/10", dzien=date(2026, 5, 10), netto="1000.00"), "FV/2026/10"
        )
    assert blad.value.kod == "sme.przed_numerem_ex"


def test_dezaktywacja_odmawia_przed_nadaniem_z_przyszlosci_i_bez_podstawy(cfg, conn):
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))

    with pytest.raises(NieprawidloweDaneError, match="nie po nadaniu numeru"):
        uslugi_sme.dezaktywuj_numer_ex(
            conn, dzien=date(2026, 1, 1), podstawa="art. 113b ust. 12 pkt 1", kontekst=kontekst_testowy("test")
        )
    with pytest.raises(NieprawidloweDaneError, match="z przyszłości"):
        uslugi_sme.dezaktywuj_numer_ex(
            conn, dzien=date(2099, 1, 1), podstawa="art. 113b ust. 12 pkt 1", kontekst=kontekst_testowy("test")
        )
    with pytest.raises(NieprawidloweDaneError, match="Podaj podstawę dezaktywacji"):
        uslugi_sme.dezaktywuj_numer_ex(conn, dzien=date(2026, 5, 1), podstawa=" ", kontekst=kontekst_testowy("test"))
    assert uslugi_sme.zwolnienie(conn).numer_do is None


def test_dezaktywacja_odmawia_gdy_okres_zaczyna_sie_po_dniu_dezaktywacji(cfg, conn):
    """AT od 1.06.2026 nie zamknie się 30.04.2026: dezaktywacja z 1.05.2026 odmawia i nic nie zapisuje."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    polecenia.zapisz_zwolnienie_sme(
        cfg, conn, numer_ex=NUMER_EX, panstwa_tekst="DE,CZ,AT", od_tekst="2026-06-01", kontekst=kontekst_testowy("test")
    )

    with pytest.raises(NieprawidloweDaneError, match="zaczyna się 01.06.2026") as blad:
        uslugi_sme.dezaktywuj_numer_ex(
            conn, dzien=date(2026, 5, 1), podstawa="art. 113b ust. 12 pkt 1", kontekst=kontekst_testowy("test")
        )
    assert blad.value.kod == "sme.okres_po_dezaktywacji"
    assert uslugi_sme.zwolnienie(conn).numer_do is None


# --- braki kursu EBC od 1 stycznia przed przekroczeniem (art. 113b ust. 17) ----------------------


def test_informacja_odmawia_gdy_brakuje_kursu_waluty_od_poczatku_roku(cfg, conn):
    """Faktura SEK 10.02.2026 bez kursu EBC SEK. Przekroczenie liczy się od 1 stycznia, więc bez tego kursu nie wiadomo,
    kiedy limit przekroczono. Informacja za II kwartał odmawia zamiast wyjść z zaniżonym obrotem i zwykłym terminem."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-02-10", netto="5000.00", kraj="DE", waluta="SEK")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-05-05", netto="100000.00", kraj="DE")
    _sprzedaz_ue(conn, numer="FV/2026/3", dzien="2026-05-20", netto="10.00", kraj="DE")

    with pytest.raises(NieprawidloweDaneError, match="SEK") as blad:
        uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2)
    assert blad.value.kod == "sme.brak_kursu_ebc_waluty"


def test_informacja_po_wpisaniu_kursu_waluty_liczy_przekroczenie_z_historii(cfg, conn):
    """Ten sam zestaw z kursem EBC SEK 11,0000 z 2.01.2026. Faktura SEK 5 000,00 to 5 000 : 11 = 454,545... euro, czyli
    454,55 euro. Obrót od 1.01: 454,55 + 100 000,00 = 100 454,55 euro, więc limit przekroczono 5.05.2026 (wcześniej niż
    bez SEK, gdzie to 20.05.2026). Informacja za II kwartał idzie do 5.05.2026 włącznie: 100 000,00 euro. Termin 15 dni
    roboczych od 5.05.2026: 26.05.2026 (bez świąt w tym czasie)."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _kurs_roku(cfg, conn, 2026)
    _kurs_waluty(cfg, conn, "SEK", "11,0000", date(2026, 1, 2))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-02-10", netto="5000.00", kraj="DE", waluta="SEK")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-05-05", netto="100000.00", kraj="DE")
    _sprzedaz_ue(conn, numer="FV/2026/3", dzien="2026-05-20", netto="10.00", kraj="DE")

    informacja = uslugi_sme.informacja_kwartalna(conn, rok=2026, kwartal=2)

    assert uslugi_sme.przekroczenie(conn, 2026).sprzedaz.numer == "FV/2026/2"
    assert informacja.po_przekroczeniu is True
    assert informacja.okres_do == date(2026, 5, 5)
    assert informacja.obroty == (("DE", Decimal("100000.00")),)
    assert informacja.termin == date(2026, 5, 26)


def test_skrzynka_w_styczniu_pokazuje_przeterminowana_informacje_za_iii_kwartal_roku_poprzedniego(cfg, conn):
    """Dzisiaj 10.01.2027. Zwolnienie SME od 1.07.2026 (DE, CZ), sprzedaż 1 000,00 euro w sierpniu 2026, limit
    100 000 euro nie przekroczony, informacji nie złożono. Korzystano ze zwolnienia w III i IV kwartale 2026, w I i II nie.
    Pełna lista kart Skrzynki: K3 (termin 31.10.2026, już po terminie, waga Wysoki, z treścią o przeterminowaniu) i K4
    (termin 31.01.2027, jeszcze do złożenia, waga Średni). Termin III kwartału ma rok 2026, czyli stary filtr po roku
    terminu tę pozycję ucinał."""
    _nadaj_numer(cfg, conn, od="2026-07-01")
    _sprzedaz_ue(conn, numer="FV/2026/7", dzien="2026-08-10", netto="1000.00")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2027, date(2027, 1, 10))

    informacje = [p for p in pozycje if p.identyfikator.startswith("sme-informacja:")]
    assert [p.identyfikator for p in informacje] == ["sme-informacja:2026-K3", "sme-informacja:2026-K4"]
    k3 = informacje[0]
    assert k3.termin == date(2026, 10, 31)
    assert k3.waga == "Wysoki"
    assert uslugi_skrzynka._UWAGA_PO_TERMINIE in k3.zdanie


def test_skrzynka_w_styczniu_pokazuje_cztery_kwartale_roku_poprzedniego_z_wagami(cfg, conn):
    """Dzisiaj 10.01.2027. Korzystano ze zwolnienia w każdym kwartale 2026: po 1 000,00 euro, razem 4 000,00 euro, limit
    nie przekroczony. Informacji nie złożono. Terminy: K1 30.04.2026, K2 31.07.2026, K3 31.10.2026 (po terminie, waga
    Wysoki), K4 31.01.2027 (jeszcze do złożenia, waga Średni). Stary filtr po roku zostawiał tylko K4."""
    _nadaj_numer(cfg, conn, od="2026-01-01")
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-02-10", netto="1000.00")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-05-10", netto="1000.00")
    _sprzedaz_ue(conn, numer="FV/2026/3", dzien="2026-08-10", netto="1000.00")
    _sprzedaz_ue(conn, numer="FV/2026/4", dzien="2026-11-10", netto="1000.00")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2027, date(2027, 1, 10))

    informacje = [p for p in pozycje if p.identyfikator.startswith("sme-informacja:")]
    assert [p.identyfikator for p in informacje] == [
        "sme-informacja:2026-K1",
        "sme-informacja:2026-K2",
        "sme-informacja:2026-K3",
        "sme-informacja:2026-K4",
    ]
    assert [p.termin for p in informacje] == [date(2026, 4, 30), date(2026, 7, 31), date(2026, 10, 31), date(2027, 1, 31)]
    assert [p.waga for p in informacje] == ["Wysoki", "Wysoki", "Wysoki", "Średni"]


def test_skrzynka_przekroczenie_z_terminem_w_grudniu_zostaje_w_styczniu(cfg, conn):
    """Obrót 2026: 60 000,00 euro (10.03) i 40 000,01 euro (1.12), razem 100 000,01 euro. Przekroczenie 1.12.2026
    (wtorek). 15 dni roboczych po tym dniu: 2.12 (1), 3.12 (2), 4.12 (3), 7.12 (4), 8.12 (5), 9.12 (6), 10.12 (7),
    11.12 (8), 14.12 (9), 15.12 (10), 16.12 (11), 17.12 (12), 18.12 (13), 21.12 (14), 22.12 (15). Termin 22.12.2026
    ma rok 2026, więc stary filtr po roku terminu tę pozycję ucinał."""
    _zwolnienie(cfg, conn, od=date(2026, 1, 1))
    _sprzedaz_ue(conn, numer="FV/2026/1", dzien="2026-03-10", netto="60000.00", kraj="DE", waluta="EUR")
    _sprzedaz_ue(conn, numer="FV/2026/2", dzien="2026-12-01", netto="40000.01", kraj="DE", waluta="EUR")

    pozycje = uslugi_skrzynka._pozycje_sme(conn, 2027, date(2027, 1, 10))

    przekroczenia = [p for p in pozycje if p.identyfikator == "sme-przekroczenie:2026"]
    assert len(przekroczenia) == 1
    assert przekroczenia[0].termin == date(2026, 12, 22)
    assert przekroczenia[0].waga == "Wysoki"
