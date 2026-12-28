"""Silnik sytuacji na prawdziwej bazie: zakładanie podmiotu, profil albo kartoteka spółki, faktury i wpłaty.

Tu nic nie jest podmieniane: zaległości, status VAT i ewidencja wpłat idą przez prawdziwe usługi.
Liczby policzono ręcznie, niezależnie od kodu:
- VAT 8 000 zł za 2026-10, termin 25.11.2026 (środa), dzień 23.12.2026: 28 dni po terminie.
  odsetki 8 000 × 10,50 % × 28 / 365 = 64,44 zł, do złotych 64 zł.
  z mnożnikiem 150 %: 8 000 × 10,50 % × 1,5 × 28 / 365 = 96,66 zł, do złotych 97 zł.
- zapłata VAT 10.12.2026, po terminie: 15 dni po 25.11. Odsetki 8 000 × 10,50 % × 15 / 365 = 34,52 zł, do złotych 35 zł.
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import transakcja
from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.podatki import wplaty
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.uslugi import decyzje_organu
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import plan_zmiany
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from eliczydlo.uslugi.sytuacje import silnik
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_profil_vat
from tests.test_bank_dopasowanie import _dodaj_fakture_sprzedazy

DZIS = date(2026, 12, 23)
KLUCZ = "JPK_V7M:2026-10"
#: Dzień po terminie deklaracji V7K za IV kwartał 2026 (25.01.2027), żeby kwartał był zaległy.
DZIS_KWARTAL = date(2027, 2, 1)


def _zaloz(tmp_path: Path, nazwa: str, forma: str, *, start: date = date(2026, 1, 1)):
    """Prawdziwy podmiot: `zaloz_podmiot` tworzy katalog, config i bazę, tak jak przy pierwszym uruchomieniu.
    Każde założenie ma własny rejestr podmiotów, bo NIP jest jeden na rejestr i w jednym teście bywa więcej firm."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / nazwa,
        kontekst=kontekst_testowy(f"sytuacje: założenie {nazwa}"),
        nip=NIP_TESTOWY,
        nazwa="Testowa",
        data_rozpoczecia=start,
        forma_prawna=forma,
        rejestr=tmp_path / f"{nazwa}-rejestr.toml",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    return cfg, conn


#: Firma JDG zakłada się od października 2026, żeby jedyną zaległością za pierwsze miesiące był październik.
START_JDG = date(2026, 10, 1)


@pytest.fixture
def jdg_goly(tmp_path: Path):
    """JDG od października bez profilu podatkowego, z nadwyżką otwarcia 0 za październik."""
    cfg, conn = _zaloz(tmp_path, "jdg", "jdg", start=START_JDG)
    zapisz_nadwyzke_otwarcia(conn, "2026-10", Decimal("0"))
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg(jdg_goly):
    """Jak `jdg_goly`, z czynnym profilem miesięcznym od października."""
    cfg, conn = jdg_goly
    oznacz_profil_vat(conn, status_vat="czynny", czestotliwosc_jpk="miesieczna", obowiazuje_od=START_JDG)
    return cfg, conn


@pytest.fixture
def jdg_kwartalny(jdg_goly):
    """Jak `jdg`, ale z profilem kwartalnym (JPK_V7K). Testy V7K wymagają tego profilu."""
    cfg, conn = jdg_goly
    oznacz_profil_vat(conn, status_vat="czynny", czestotliwosc_jpk="kwartalna", obowiazuje_od=START_JDG)
    return cfg, conn


def _faktura_vat_pazdziernik(conn, vat: str = "8000.00") -> None:
    """Faktura sprzedaży za październik z VAT do zapłaty, bez wpłaty i bez złożonego JPK."""
    faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data="2026-10-12", pozycje=(("23", "34782.61", vat),))
    rv.zasilanie_sprzedaz(conn, faktura)


def _zlozony_jpk(conn, okres: str, rodzaj: str = "JPK_V7M") -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', ?, ?, ?, 'przyjete', 'recznie')",
        (rodzaj, okres, f"{okres[:4]}-{int(okres[5:7]) + 1:02d}-20T09:00:00"),
    )
    conn.commit()


def test_prawdziwe_zaleglosci_daja_b01_z_kwota_i_odsetkami(jdg):
    """Liczby z nagłówka modułu: VAT 8 000 zł, termin 25.11.2026, dzień 23.12.2026 (28 dni). Odsetki zwykłe
    8 000 × 10,50 % × 28 / 365 = 64,44 zł, czyli 64 zł; przy ujawnieniu przez urząd ×1,5 to 96,66 zł, czyli 97 zł.
    Razem 8 064 zł."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert [w.klucz for w in wynik.wiersze] == [KLUCZ]
    wiersz = wynik.wiersze[0]
    assert wiersz.kwota_tekst == "8 000,00 zł za 2026-10"
    liczby = dict(silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS).liczby)
    assert liczby["Odsetki na dziś"] == "64,00 zł"
    assert liczby["Odsetki przy ujawnieniu przez urząd"] == "97,00 zł"
    assert liczby["Razem do zapłaty"] == "8 064,00 zł"


def test_wykryj_i_otworz_nie_zapisuja_nic(jdg):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    przed = conn.total_changes

    silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert conn.total_changes == przed
    assert plan_zmiany.kod_planu(json.loads(widok.stan_kodu)) == widok.kod_stanu


def test_zaplata_vat_po_terminie_daje_nie_wiadomo_z_data_zaplaty(jdg):
    """VAT 8 000 zł zapłacony 10.12.2026, po terminie 25.11.2026. Zaległości nie ma, więc kwota to 0 i odsetki są
    „nie wiadomo” z powodem, z datą ostatniej wpłaty. Program nie odtwarza kwoty należnej."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2026, 12, 10),
        okres="2026-10",
        kwota=Decimal("8000"),
        uwagi=None,
        dokument_id=None,
        dekret_id=None,
        kpir_wpis_id=None,
    )

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    liczby = dict(widok.liczby)
    assert liczby["Zaległy VAT za okres"] == "0,00 zł"
    assert liczby["Odsetki na dziś"] == "nie wiadomo"
    assert liczby["Razem do zapłaty"] == "nie wiadomo"
    assert "VAT za 2026-10 wpłacono po terminie (10.12.2026)." in widok.ile
    assert "Program nie zna kwoty odsetek: policz je od kwoty wpłaconej po terminie do dnia wpłaty." in widok.ile
    assert "rosną co dzień" not in widok.najpierw


def test_zaplata_w_terminie_daje_zero_i_tekst_bez_odsetek(jdg):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2026, 11, 20),
        okres="2026-10",
        kwota=Decimal("8000"),
        uwagi=None,
        dokument_id=None,
        dekret_id=None,
        kpir_wpis_id=None,
    )
    _zlozony_jpk(conn, "2026-10")

    assert silnik.wykryj(cfg, conn, dzisiaj=DZIS).wiersze == ()


#: Decyzja o ratach za październik: VAT 8 000 zł, dwie raty po 4 000 zł, 10.12.2026 i 15.12.2026. Oba terminy minęły
#: przed dniem oceny 23.12.2026. Termin VAT za październik to 25.11.2026 (dzień roboczy, art. 12 § 5 OP), więc
#: raty są zaległe z tym terminem. Decyzja obejmuje całą kwotę VAT, więc zwykła pozycja VAT znika.
_RATY_PAZDZIERNIK = [("2026-12-10", "4000"), ("2026-12-15", "4000")]


def _decyzja_ratalna(cfg, conn, raty=_RATY_PAZDZIERNIK) -> int:
    return decyzje_organu.dodaj(
        cfg,
        conn,
        kontekst=kontekst_testowy("sytuacje: decyzja o ratach"),
        zobowiazanie="vat",
        okres="2026-10",
        rodzaj="podatek",
        data_decyzji="2026-12-01",
        doreczono=None,
        kwota="8000",
        raty=raty,
    )


def test_raty_vat_z_decyzji_w_bazie_wchodza_do_kwoty_za_okres_a_odsetki_sa_nie_wiadomo(jdg):
    """Uwaga 11: raty z decyzji zapisanej przez usługę dają kwotę za okres 8 000 zł (suma zaległych rat), a odsetki
    są „nie wiadomo” z powodem, bo każda rata ma swój termin."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    _decyzja_ratalna(cfg, conn)

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert [w.klucz for w in wynik.wiersze] == [KLUCZ]
    assert wynik.wiersze[0].kwota_tekst == "8 000,00 zł za 2026-10"
    liczby = dict(widok.liczby)
    assert liczby["Zaległy VAT za okres"] == "8 000,00 zł"
    assert liczby["Odsetki na dziś"] == "nie wiadomo"
    assert "składa się z rat z decyzji" in widok.ile


def test_zaplacona_rata_wypada_z_kwoty_a_pozostala_zostaje(jdg):
    """Uwaga 11: pierwsza rata (4 000 zł) zapłacona 11.12.2026. Zostaje rata 2 z 15.12.2026: kwota za okres to
    4 000 zł, a nie 8 000 zł."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    decyzja_id = _decyzja_ratalna(cfg, conn)
    decyzje_organu.zaplac(
        cfg,
        conn,
        kontekst=kontekst_testowy("sytuacje: wpłata raty 1"),
        decyzja_id=decyzja_id,
        rata_nr=1,
        data_wplaty="2026-12-11",
        kwota="4000",
    )

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    liczby = dict(silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS).liczby)

    assert [w.kwota_tekst for w in wynik.wiersze] == ["4 000,00 zł za 2026-10"]
    assert liczby["Zaległy VAT za okres"] == "4 000,00 zł"


def test_spolka_z_oo_z_kartoteka_spolki_dostaje_b01(tmp_path):
    """Regułą 1 status VAT spółki idzie z kartoteki spółki, nie z profilu JDG: sp. z o.o. z wpisem czynny ma B01."""
    cfg, conn = _zaloz(tmp_path, "spolka", "sp_zoo")
    try:
        uslugi_vat_spolki.ustal(
            cfg,
            conn,
            kontekst=kontekst_testowy("sytuacje: kartoteka spółki"),
            obowiazuje_od=date(2026, 1, 1),
            status_vat="czynny",
            podstawa="zgłoszenie VAT-R",
            czestotliwosc_jpk="miesieczna",
            metoda_kasowa=False,
        )
        _faktura_vat_pazdziernik(conn)

        wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

        assert "B01" in {w.karta for w in wynik.wiersze}
        assert not any(karta == "B01" and "Uzupełnij profil" in powod for karta, powod in wynik.nie_sprawdzono)
    finally:
        conn.close()


def test_sp_zoo_bez_kartoteki_nie_dostaje_b01_tylko_zapytanie_o_status(tmp_path):
    cfg, conn = _zaloz(tmp_path, "spolka-bez", "sp_zoo")
    try:
        _faktura_vat_pazdziernik(conn)
        wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
        assert "B01" not in {w.karta for w in wynik.wiersze}
        assert any(karta == "B01" for karta, _ in wynik.nie_sprawdzono)
    finally:
        conn.close()


def test_czynny_do_30_11_otwarcie_za_listopad_i_za_pazdziernik(jdg_goly):
    """Uwaga 2: zmiana statusu 1.12, a wiersz z października jest otwierany tym samym sposobem co wykrywany.
    Czynny do 30.11 i zwolniony od 1.12, zaległość za październik i za listopad. Oba okresy czynne, bo dzień oceny to
    ostatni czynny dzień okresu. Zamknięcie działalności nie wpływa na październik."""
    cfg, conn = jdg_goly
    oznacz_profil_vat(conn, status_vat="czynny", obowiazuje_od=START_JDG, obowiazuje_do=date(2026, 11, 30))
    oznacz_profil_vat(conn, status_vat="zwolniony", obowiazuje_od=date(2026, 12, 1))
    _faktura_vat_pazdziernik(conn)

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert [w.klucz for w in wynik.wiersze] == [KLUCZ]
    assert widok.komunikat == ""
    assert widok.najpierw == "JPK za 2026-10 nie jest złożony, a VAT nie jest zapłacony w całości."


def test_wyrejestrowanie_15_11_zachowuje_b01_za_listopad(jdg_goly):
    """Uwaga 6: VAT do 15.11 z wyrejestrowaniem. Listopad ma jeden dzień czynny, więc obowiązek trwa i wiersz zostaje."""
    cfg, conn = jdg_goly
    oznacz_profil_vat(conn, status_vat="czynny", obowiazuje_od=START_JDG, obowiazuje_do=date(2026, 11, 15))
    oznacz_profil_vat(conn, status_vat="niezarejestrowany", obowiazuje_od=date(2026, 11, 16))
    faktura = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/2", data="2026-11-05", pozycje=(("23", "10000.00", "2300.00"),))
    rv.zasilanie_sprzedaz(conn, faktura)

    # Termin JPK za listopad to 25.12.2026, przesunięty na dzień roboczy (28.12). Dzień po nim, żeby zaległość była.
    wynik = silnik.wykryj(cfg, conn, dzisiaj=date(2027, 1, 5))

    klucze = [w.klucz for w in wynik.wiersze] + [i.klucz for w in wynik.wiersze for i in w.inne]
    assert "JPK_V7M:2026-11" in klucze


def _zawieszenie(cfg, conn, od: str, do: str) -> None:
    """Zawieszenie wpisane usługą (ograniczenie: minimum 30 dni, nakładanie sprawdza schemat)."""
    from eliczydlo.uslugi import zawieszenie as uslugi_zawieszenie

    uslugi_zawieszenie.dodaj(
        cfg, conn, kontekst_testowy("sytuacje: zawieszenie"), od_tekst=od, do_tekst=do, podstawa="test"
    )


def _warunek_cala_okres(widok) -> list[str]:
    """Stan warunku „Zawieszenie objęło cały okres” we wszystkich wyjściach karty."""
    return [
        w.stan
        for wyjscie in widok.wyjscia
        for w in wyjscie.warunki
        if "Zawieszenie objęło cały okres" in w.tekst
    ]


def test_zawieszenie_od_polowy_miesiaca_nie_daje_obowiazku_zniesionego(jdg):
    """Uwaga 3: zawieszenie od 15.10 do końca grudnia nie obejmuje całego października, więc warunek daje „niespełniony”."""
    cfg, conn = jdg
    _zawieszenie(cfg, conn, "2026-10-15", "2026-12-31")
    _faktura_vat_pazdziernik(conn)

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert _warunek_cala_okres(widok) == ["niespelniony"]


def test_zawieszenie_od_ostatniego_dnia_miesiaca_nie_jest_calym_okresem(jdg):
    """Zawieszenie od 31.10 do 30.11: obejmuje tylko ostatni dzień października, nie cały miesiąc."""
    cfg, conn = jdg
    _zawieszenie(cfg, conn, "2026-10-31", "2026-11-30")
    _faktura_vat_pazdziernik(conn)

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert _warunek_cala_okres(widok) == ["niespelniony"]


def test_v7k_zawieszenie_obejmujace_dwa_miesiace_kwartalu_nie_spelnia_warunku(jdg_kwartalny):
    """Uwaga 3 dla V7K: zawieszenie od 1.10 do 30.11 pokrywa dwa miesiące kwartału, a grudnia nie. Kwartał nie jest
    pokryty w całości, więc warunek daje „niespełniony”."""
    cfg, conn = jdg_kwartalny
    _zawieszenie(cfg, conn, "2026-10-01", "2026-11-30")
    _faktura_vat_pazdziernik(conn)

    widok = silnik.otworz(cfg, conn, kod="B01", klucz="JPK_V7K:2026-10", dzisiaj=DZIS_KWARTAL)

    assert _warunek_cala_okres(widok) == ["niespelniony"]


def test_v7k_zawieszenie_calego_kwartalu_spelnia_warunek(jdg_kwartalny):
    """Zawieszenie od 1.10 do 31.12 pokrywa cały IV kwartał 2026 r. (ponad 30 dni): warunek spełniony."""
    cfg, conn = jdg_kwartalny
    _zawieszenie(cfg, conn, "2026-10-01", "2026-12-31")
    _faktura_vat_pazdziernik(conn)

    widok = silnik.otworz(cfg, conn, kod="B01", klucz="JPK_V7K:2026-10", dzisiaj=DZIS_KWARTAL)

    assert _warunek_cala_okres(widok) == ["spelniony"]


def test_zawieszenie_calego_miesiaca_spelnia_warunek(jdg):
    """Kontrola w drugą stronę: zawieszenie od 1.10 do 31.10 (ponad 30 dni) obejmuje cały okres i warunek jest spełniony."""
    cfg, conn = jdg
    _zawieszenie(cfg, conn, "2026-10-01", "2026-10-31")
    _faktura_vat_pazdziernik(conn)

    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert _warunek_cala_okres(widok) == ["spelniony"]


def test_wpis_jpk_z_zaleglosci_nie_sprawdzono_idzie_pod_b01(tmp_path):
    """Uwaga 4: okres bez profilu VAT w `zaleglosci` trafia do `Wykryte.nie_sprawdzono` pod B01 z okresem i powodem."""
    cfg, conn = _zaloz(tmp_path, "bez-metody", "jdg")
    try:
        oznacz_profil_vat(conn, status_vat="czynny", czestotliwosc_jpk="miesieczna", obowiazuje_od=date(2026, 10, 1))
        wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

        powody_b01 = [powod for karta, powod in wynik.nie_sprawdzono if karta == "B01"]
        assert powody_b01
    finally:
        conn.close()


def test_licznik_okresow_bez_jpk_nieznany_sasiad_daje_co_najmniej(tmp_path):
    """Uwagi 4 i 13: firma działa od września, ale profil zaczyna się w październiku. Wrzesień nie ma statusu, więc
    licznik za październik podaje „co najmniej 1”, a nie dokładną liczbę."""
    cfg, conn = _zaloz(tmp_path, "wrzesien", "jdg", start=date(2026, 9, 1))
    try:
        oznacz_profil_vat(conn, status_vat="czynny", czestotliwosc_jpk="miesieczna", obowiazuje_od=START_JDG)
        _faktura_vat_pazdziernik(conn)

        widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

        assert dict(widok.liczby)["Liczba kolejnych okresów bez JPK"] == "co najmniej 1"
    finally:
        conn.close()


def test_zgloszona_klucz_reczny_buduje_trafienie_z_nieznana_kwota(jdg):
    """Uwaga 10: klucz `zgloszona:RRRR-MM-DD` daje kartę z kwotą nieznaną z powodem, a nie „nie widzi”."""
    cfg, conn = jdg

    widok = silnik.otworz(cfg, conn, kod="B01", klucz="zgloszona:2026-11-15", dzisiaj=DZIS)

    assert widok.komunikat != "Tego sygnału program już nie widzi."
    assert "kwoty program nie zna" in dict(widok.liczby)["Zaległy VAT za okres"]


def test_zastrzezenie_liczy_sie_od_daty_sprawdzenia_karty(jdg):
    """Uwaga 8: zastrzeżenie idzie z `karta.sprawdzono`, nie z dzisiejszej daty."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=date(2027, 5, 10))

    assert "28.12.2026" in widok.zastrzezenie
    assert "10.05.2027" not in widok.zastrzezenie


def test_kwota_zero_i_kwota_nieznana_maja_osobne_teksty(jdg):
    """Uwagi 7 i 12: VAT zapłacony w terminie, JPK nie złożony. Kwota to 0 zł i żadne z trzech pól nie mówi o odsetkach."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2026, 11, 20),
        okres="2026-10",
        kwota=Decimal("8000"),
        uwagi=None,
        dokument_id=None,
        dekret_id=None,
        kpir_wpis_id=None,
    )
    zero = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert dict(zero.liczby)["Zaległy VAT za okres"] == "0,00 zł"
    assert zero.najpierw == "JPK za 2026-10 nie jest złożony."
    assert "rosną co dzień" not in zero.do_kiedy
    assert "kwoty program nie zna" not in zero.ile


def test_zwolniony_z_vat_nie_dostaje_b01(jdg_goly):
    """Uwaga 15: zwolniony z VAT nie dostaje B01 (karta jest dla czynnych), prawdziwy profil."""
    cfg, conn = jdg_goly
    oznacz_profil_vat(conn, status_vat="zwolniony", obowiazuje_od=START_JDG)
    _faktura_vat_pazdziernik(conn)

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert "B01" not in {w.karta for w in wynik.wiersze}
    assert not any(karta == "B01" for karta, _ in wynik.nie_sprawdzono)


def test_pytania_pomijaja_wstrzymane_wyjscia(jdg, monkeypatch):
    """Uwaga 18: pytanie o wyjście wstrzymane przez brzmienie przepisu nie pojawia się w `pytania`."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    widok_bez = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)
    assert widok_bez.pytania, "karta B01 ma pytania bez wstrzymania"

    # Wstrzymujemy wszystkie wyjścia: pytania z wstrzymanych wyjść nie mają zostać.
    monkeypatch.setattr(silnik, "_wyjscia_wstrzymane", lambda karta, dzisiaj, brzmienia: {w.kod: "test" for w in karta.wyjscia})
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert widok.pytania == ()


def test_wstrzymana_podstawa_przy_ważnej_karcie_nie_pokazuje_daty_z_przyszlosci(jdg, monkeypatch):
    """Uwaga 17: wstrzymanie przez zmienione brzmienie nie pokazuje „nieaktualna od 29.06.2027” w 2026 r."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    from eliczydlo.uslugi.sytuacje import silnik as s

    monkeypatch.setattr(s, "_najpierw_wstrzymane", lambda karta: True)
    widok = silnik.otworz(cfg, conn, kod="B01", klucz=KLUCZ, dzisiaj=DZIS)

    assert widok.wazna
    assert widok.komunikat == silnik.TEKST_ZMIENIONY_PRZEPIS
    assert "29.06.2027" not in widok.komunikat


def test_brak_zapisu_na_prawdziwych_zaleglosciach(jdg):
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    przed = conn.total_changes

    silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert conn.total_changes == przed


def test_spolka_cywilna_z_profilem_dostaje_b01(tmp_path):
    """Uwaga 15: spółka cywilna prowadzi KPiR, więc jej status VAT idzie z profilu (kartoteka spółki już tu nie wchodzi).
    Czynny profil od października daje B01 za październik."""
    cfg, conn = _zaloz(tmp_path, "cywilna", "sp_cywilna", start=START_JDG)
    try:
        zapisz_nadwyzke_otwarcia(conn, "2026-10", Decimal("0"))
        oznacz_profil_vat(conn, status_vat="czynny", czestotliwosc_jpk="miesieczna", obowiazuje_od=START_JDG)
        _faktura_vat_pazdziernik(conn)

        wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

        assert [w.klucz for w in wynik.wiersze] == [KLUCZ]
        assert wynik.wiersze[0].kwota_tekst == "8 000,00 zł za 2026-10"
    finally:
        conn.close()


def test_ryczalt_dostaje_b01_z_profilu_ryczaltu(jdg_goly):
    """Uwaga 15: JDG na ryczałcie z czynnym VAT dostaje B01 za październik (profil z forma_opodatkowania ryczalt)."""
    cfg, conn = jdg_goly
    with transakcja(conn):
        podatki_profil.zapisz(
            conn,
            obowiazuje_od=START_JDG,
            obowiazuje_do=None,
            forma_opodatkowania="ryczalt",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            metoda_kasowa=False,
            kod_urzedu_skarbowego="1471",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )
    _faktura_vat_pazdziernik(conn)

    wynik = silnik.wykryj(cfg, conn, dzisiaj=DZIS)

    assert [w.klucz for w in wynik.wiersze] == [KLUCZ]
    assert silnik.Stan(cfg, conn, DZIS).forma_na(date(2026, 10, 31)) == "jdg_ryczalt"


def _zapytania_wykryj(tmp_path: Path, nazwa: str, start: date, dzien: date) -> tuple[int, int]:
    """Zapytania SQL na prawdziwej bazie od `start`: (zapytania w `wykryj` poza zaległościami, zapytania `zaleglosci`).
    Zaległości są liczone przed pomiarem i podawane silnikowi przez podmianę, więc pierwsza liczba to tylko silnik."""
    cfg, conn = _zaloz(tmp_path, nazwa, "jdg", start=start)
    try:
        oznacz_profil_vat(conn, status_vat="czynny", czestotliwosc_jpk="miesieczna", obowiazuje_od=start)
        zapytania: list[str] = []
        conn.set_trace_callback(zapytania.append)
        try:
            zaleglosci = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzien)
        finally:
            conn.set_trace_callback(None)
        zapytania_zaleglosci = len(zapytania)
        with mock.patch.object(uslugi_zaleglosci, "zaleglosci", return_value=zaleglosci):
            silnik.wykryj(cfg, conn, dzisiaj=dzien)  # rozgrzanie: migracje i cache
            zapytania.clear()
            conn.set_trace_callback(zapytania.append)
            try:
                silnik.wykryj(cfg, conn, dzisiaj=dzien)
            finally:
                conn.set_trace_callback(None)
        return len(zapytania), zapytania_zaleglosci
    finally:
        conn.close()


def test_zapytania_wykryj_nie_rosna_z_liczba_miesiecy(tmp_path):
    """Uwaga 19: zapytania silnika nie rosną z liczbą miesięcy danych.

    Obie firmy mają jedną kartę B01 z trafieniem. Krotka ma jeden zaległy miesiąc (październik), długa 60 miesięcy
    bez JPK. Liczba zapytań SQL silnika musi być równa, bo każde trafienie idzie bez zapytań do bazy.
    Przyrost zapytań w `uslugi.zaleglosci` jest osobno (nie w tym teście)."""
    krotko, _ = _zapytania_wykryj(tmp_path, "miesiac", START_JDG, DZIS)
    dlugo, _ = _zapytania_wykryj(tmp_path, "piec-lat", date(2022, 1, 1), DZIS)

    assert krotko > 0
    assert dlugo == krotko


#: Krótki scenariusz: październik 2026 z terminem 25.11.2026 minionym na dzień 26.11.2026 (jeden zaległy okres).
KROTKO_START = date(2026, 10, 1)
KROTKO_DZIEN = date(2026, 11, 26)


def _zapytania_zaleglosci(tmp_path: Path, nazwa: str, start: date, dzien: date = DZIS) -> list[str]:
    """SQL wykonane przez `zaleglosci` na prawdziwej bazie od `start`, w drugim wywołaniu (po rozgrzaniu migracji)."""
    cfg, conn = _zaloz(tmp_path, nazwa, "jdg", start=start)
    try:
        oznacz_profil_vat(conn, status_vat="czynny", czestotliwosc_jpk="miesieczna", obowiazuje_od=start)
        uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzien)
        zapytania: list[str] = []
        conn.set_trace_callback(zapytania.append)
        try:
            uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=dzien)
        finally:
            conn.set_trace_callback(None)
        return zapytania
    finally:
        conn.close()


def _ile_zapytan_do(zapytania: list[str], tabela: str) -> int:
    return sum(1 for zapytanie in zapytania if re.search(rf"\b{tabela}\b", zapytanie))


def test_zaleglosci_czytaja_tabele_stale_tyle_samo_razy_dla_1_i_60_miesiecy(tmp_path):
    """Uwaga 19: profile, okres zawieszenia, przekształcenie i ubezpieczeni są czytane tyle samo razy dla 1 i 60
    miesięcy. Profil ma dwa odczyty: lista profili i kartoteka VAT, które czytają tę samą tabelę."""
    krotko = _zapytania_zaleglosci(tmp_path, "miesiac", KROTKO_START, KROTKO_DZIEN)
    dlugo = _zapytania_zaleglosci(tmp_path, "piec-lat", date(2022, 1, 1))

    for tabela in ("profil_podatkowy", "okres_zawieszenia", "ubezpieczony", "przeksztalcenie"):
        assert _ile_zapytan_do(dlugo, tabela) == _ile_zapytan_do(krotko, tabela), tabela
    assert _ile_zapytan_do(dlugo, "profil_podatkowy") <= 2


#: Najwyżej tyle zapytań SQL na każdy dodatkowy miesiąc danych. Zmierzone: 49,8 na miesiąc (2 938 zapytań więcej
#: dla 59 dodatkowych miesięcy). Odczyty per okres (rejestr VAT, próby JPK, złożenia, umowy) zostają, każdy raz na miesiąc.
LIMIT_ZAPYTAN_NA_MIESIAC = 50


def test_zaleglosci_przyrost_zapytan_na_miesiac_nie_przekracza_limitu(tmp_path):
    """Uwaga 19: od 1 do 60 miesięcy danych liczba zapytań rośnie co najwyżej o LIMIT_ZAPYTAN_NA_MIESIAC na miesiąc.
    Krótki scenariusz to październik 2026 (jeden zaległy okres), długi to styczeń 2022 – grudzień 2026 (60 miesięcy)."""
    krotko = _zapytania_zaleglosci(tmp_path, "miesiac", KROTKO_START, KROTKO_DZIEN)
    dlugo = _zapytania_zaleglosci(tmp_path, "piec-lat", date(2022, 1, 1))
    miesiace_dodatkowe = 60 - 1

    assert len(dlugo) - len(krotko) <= LIMIT_ZAPYTAN_NA_MIESIAC * miesiace_dodatkowe


def test_pamiec_odczytu_nie_zmienia_wyniku_zaleglosci(jdg):
    """Uwaga 19: wynik `zaleglosci` z pamięcią odczytu (publiczne wywołanie) i bez niej (`_zaleglosci` bez bloku) jest
    ten sam. Scena: faktura VAT za październik i zawieszenie za listopad, więc czytane są też zawieszenia."""
    cfg, conn = jdg
    _faktura_vat_pazdziernik(conn)
    _zawieszenie(cfg, conn, "2026-11-01", "2026-11-30")

    z_pamiecia = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=DZIS)
    bez_pamieci = uslugi_zaleglosci._zaleglosci(cfg, conn, dzisiaj=DZIS)

    assert z_pamiecia.pozycje
    assert repr(z_pamiecia) == repr(bez_pamieci)
