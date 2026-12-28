"""Raport dobowy z kasy rejestrującej (RO) w rejestrze VAT i JPK_V7M oraz faktura do
paragonu (FP) bez podwojenia kwoty.

Oczekiwane kwoty liczone RĘCZNIE, nie funkcją programu:
- raport 1230,00 zł brutto przy stawce 23 %: netto = 1230 × 100 / 123 = 1000,00 zł,
  VAT = 1230,00 − 1000,00 = 230,00 zł (K_19 i K_20);
- próg zwolnienia z obowiązku kas: 20 000 zł (DU/2024/1902 § 3 ust. 1 pkt 1), sprzedaż
  konsumentom w roku liczy się netto z raportów RO i faktur do nabywców bez NIP (bez VAT).

Testy jadą przez `uslugi.rejestr_vat.zapisz_raport_kasy` (kontekst i zapis w jednej
transakcji), a wiersz JPK sprawdzają przez `jpk.dane.zbierz`. Jeden test CLI idzie
przez `main(argv)`."""

from __future__ import annotations

import dataclasses
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from lxml import etree

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core import zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.jpk import dane, v7m
from eliczydlo.rejestr_vat import raport_kasy
from eliczydlo.uslugi import rejestr_vat as uslugi_rejestr_vat
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

_OKRES = "2026-12"
_DATA = "2026-12-10"
#: Podmiot JDG (KPiR) do zapisu RO: zamknięcie miesięcy sprawdza `cfg`, a te testy nie zamykają miesięcy.
_CFG_JDG = Konfiguracja(katalog_glowny=Path("."), dane_surowe={"firma": {"forma_prawna": "jdg"}})
#: JDG działający od 2020 r.: sprzedaż w 2026 r. nie jest sprzedażą rozpoczynającego, więc skrzynka podaje datę.
_CFG_JDG_DZIALALNOSC = Konfiguracja(
    katalog_glowny=Path("."),
    dane_surowe={"firma": {"forma_prawna": "jdg"}, "dzialalnosc": {"data_rozpoczecia": "2020-01-01"}},
)
#: JDG rozpoczęty 14.07.2026: próg za 2026 r. liczy się w proporcji do dni od tej daty (DU/2024/1902 § 3 ust. 1 pkt 2).
_CFG_JDG_ROZPOCZETY_2026 = Konfiguracja(
    katalog_glowny=Path("."),
    dane_surowe={"firma": {"forma_prawna": "jdg"}, "dzialalnosc": {"data_rozpoczecia": "2026-07-14"}},
)


#: JDG rozpoczęty 1.10.2025: próg za 2025 r. w proporcji do 92 dni (1.10-31.12), a za 2026 r. pełny.
_CFG_JDG_START_2025 = Konfiguracja(
    katalog_glowny=Path("."),
    dane_surowe={"firma": {"forma_prawna": "jdg"}, "dzialalnosc": {"data_rozpoczecia": "2025-10-01"}},
)


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _kontekst() -> Kontekst:
    return Kontekst.nowy(entity_id=NIP_TESTOWY, source="cli", reason="test: raport kasy")


def _zapisz(conn, **kwargs):
    domyslne = {"kontekst": _kontekst(), "data_raportu": _DATA, "brutto": "1230,00", "stawka": "23"}
    return uslugi_rejestr_vat.zapisz_raport_kasy(_CFG_JDG, conn, **(domyslne | kwargs))


def test_raport_1230_zl_brutto_23_procent_daje_netto_1000_i_vat_230():
    # 1230 × 100 / 123 = 1000,00; VAT 1230 − 1000 = 230,00.
    raport = raport_kasy.przygotuj(data_raportu=date(2026, 12, 10), stawka="23", brutto=Decimal("1230.00"))
    assert (raport.netto, raport.podatek) == (Decimal("1000.00"), Decimal("230.00"))
    assert raport.kwoty == {"k_19": Decimal("1000.00"), "k_20": Decimal("230.00")}


def test_zapis_raportu_zostawia_wpis_w_dzienniku_z_kwotami(conn):
    # Raport 1230,00 zł brutto, 23 %: netto 1000,00 zł, VAT 230,00 zł (ręcznie). Zapis idzie do dziennika.
    wynik = _zapisz(conn)

    wpisy = conn.execute(
        "SELECT encja, encja_id, dane_po FROM dziennik_zdarzen WHERE operacja = 'zapis_raportu_kasy'"
    ).fetchall()
    assert len(wpisy) == 1
    encja, encja_id, dane_po = wpisy[0]
    po = json.loads(dane_po)
    id_wiersza = conn.execute(
        "SELECT id FROM rejestr_vat_raport_kasy WHERE dowod_sprzedazy = ?", (wynik.dowod,)
    ).fetchone()[0]
    assert (encja, encja_id) == ("rejestr_vat_raport_kasy", id_wiersza)
    assert po["dowod"] == "RO/2026/0001"
    assert (Decimal(po["netto"]), Decimal(po["podatek"])) == (Decimal("1000.00"), Decimal("230.00"))
    assert (Decimal(po["k_19"]), Decimal(po["k_20"])) == (Decimal("1000.00"), Decimal("230.00"))


def test_zapis_raportu_nadaje_numer_ro_i_wpisuje_k19_k20(conn):
    wynik = _zapisz(conn)

    assert wynik.dowod == "RO/2026/0001"
    assert (wynik.netto, wynik.podatek, wynik.brutto) == (Decimal("1000.00"), Decimal("230.00"), Decimal("1230.00"))
    wiersz = conn.execute(
        "SELECT dowod_sprzedazy, okres, k_19, k_20, k_15, k_17 FROM rejestr_vat_raport_kasy"
    ).fetchone()
    assert tuple(wiersz) == ("RO/2026/0001", _OKRES, "1000.00", "230.00", None, None)


def test_raport_wchodzi_do_jpk_jako_ro_z_kontrahentem_brak(conn):
    _zapisz(conn)

    okres = dane.zbierz(conn, _OKRES)
    ro = [w for w in okres.sprzedaz if w.typ_dokumentu == "RO"]
    assert len(ro) == 1
    assert (ro[0].nr_kontrahenta, ro[0].dowod_sprzedazy, ro[0].data_wystawienia) == (
        "BRAK",
        "RO/2026/0001",
        _DATA,
    )
    assert okres.k_19 == Decimal("1000.00")
    assert okres.k_20 == Decimal("230.00")
    assert okres.p_38_podatek_nalezny == Decimal("230")

    ewidencja = etree.Element("Ewidencja")
    v7m.wiersz_sprzedazy(ewidencja, ro[0])
    assert ewidencja.find(".//TypDokumentu").text == "RO"
    assert ewidencja.find(".//NrKontrahenta").text == "BRAK"
    # Raport kasy to dowód inny niż faktura (DI), nie faktura spoza KSeF (BFK).
    assert ewidencja.find(".//DI").text == "1"
    assert ewidencja.find(".//BFK") is None
    assert ewidencja.find(".//K_20").text == "230.00"


def test_faktura_do_paragonu_nie_podwaja_kwoty_w_sumach_deklaracji(conn):
    _zapisz(conn)
    okres = dane.zbierz(conn, _OKRES)
    ro = next(w for w in okres.sprzedaz if w.typ_dokumentu == "RO")
    # Faktura FP tej samej sprzedaży: ten sam wiersz kwot, ale oznaczenie FP.
    fp = dataclasses.replace(ro, typ_dokumentu="FP", dowod_sprzedazy="FV/2026/0007")
    z_fp = dataclasses.replace(okres, sprzedaz=(*okres.sprzedaz, fp))

    assert z_fp.k_19 == Decimal("1000.00")
    assert z_fp.k_20 == Decimal("230.00")
    assert z_fp.p_38_podatek_nalezny == Decimal("230")
    # Wiersz FP zostaje w ewidencji, tylko nie w sumach.
    assert len(z_fp.sprzedaz) == 2


def test_prog_20_000_zl_ostrzega_gdy_sprzedaz_konsumentow_przekroczyla_go_w_roku_poprzednim(conn):
    _zapisz(conn, data_raportu="2025-06-30", brutto="25000,00")

    wynik = _zapisz(conn, data_raportu="2026-01-15", brutto="100,00", stawka="8")

    # 25 000 zł brutto przy 23 % to 20 325,20 zł netto (25 000 × 100 / 123): próg liczy się bez VAT.
    assert wynik.uwaga is not None
    assert "20325,20 zł" in wynik.uwaga
    assert "20000,00 zł" in wynik.uwaga
    assert "DU/2024/1902" in wynik.uwaga


def test_prog_nie_ostrzega_gdy_sprzedaz_miesci_sie_w_progu(conn):
    _zapisz(conn, data_raportu="2025-06-30", brutto="19999,99")

    wynik = _zapisz(conn, data_raportu="2026-01-15", brutto="100,00", stawka="8")

    assert wynik.uwaga is None


def _faktura(conn, *, numer, nr, data, rodzaj, status, brutto, netto):
    """Faktura sprzedaży o podanym nabywcy i statusie. Próg liczy się z kolumny netto, VAT to różnica."""
    nabywca_nip = "" if rodzaj == "brak_id" else "1122003017"
    vat = str(Decimal(brutto) - Decimal(netto))
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia, sprzedawca_nip, "
        "nabywca_nip, nabywca_nazwa, netto, vat, brutto, status, nabywca_rodzaj_id, seria) "
        "VALUES (?, ?, ?, ?, ?, ?, 'Nabywca', ?, ?, ?, ?, ?, 'FV')",
        (numer, int(data[:4]), nr, data, NIP_TESTOWY, nabywca_nip, netto, vat, brutto, status, rodzaj),
    )
    conn.commit()


def test_sprzedaz_konsumentow_liczy_netto_faktury_bez_nip_w_tym_roku(conn):
    # Do sumy wchodzą netto: faktura bez NIP przyjęta w 2026 (brutto 21 000 zł, netto 21 000 × 100 / 123 = 17 073,17 zł)
    # i raport RO z 2026 (brutto 1 230 zł, netto 1 000,00 zł), razem netto 18 073,17 zł. Brutto dałoby 22 230 zł.
    # Poza sumą: faktura do firmy z NIP, robocza bez NIP, faktura bez NIP z 2025 r. i raport RO z 2025 r.
    _faktura(
        conn, numer="FV/2026/1", nr=1, data="2026-03-02", rodzaj="brak_id", status="przyjeta",
        brutto="21000", netto="17073.17",
    )
    _faktura(
        conn, numer="FV/2026/2", nr=2, data="2026-03-03", rodzaj="nip", status="przyjeta",
        brutto="5000", netto="4065.04",
    )
    _faktura(
        conn, numer="FV/2026/3", nr=3, data="2026-03-04", rodzaj="brak_id", status="robocza",
        brutto="7000", netto="5691.06",
    )
    _faktura(
        conn, numer="FV/2025/9", nr=9, data="2025-11-03", rodzaj="brak_id", status="przyjeta",
        brutto="9000", netto="7317.07",
    )
    _zapisz(conn)
    _zapisz(conn, data_raportu="2025-06-30", brutto="5000,00")

    assert raport_kasy.sprzedaz_konsumentom(conn, 2026) == Decimal("18073.17")


@pytest.mark.parametrize(
    ("stawka", "netto", "podatek", "k_15_16_17_18"),
    [
        ("8", "92.59", "7.41", (None, None, "92.59", "7.41")),
        ("5", "95.24", "4.76", ("95.24", "4.76", None, None)),
    ],
)
def test_stawka_8_i_5_trafia_do_wlasnych_kolumn_k(conn, stawka, netto, podatek, k_15_16_17_18):
    # 100,00 zł brutto. Stawka 8 %: 100 × 100 / 108 = 92,5926, netto 92,59, VAT 7,41.
    # Stawka 5 %: 100 × 100 / 105 = 95,2381, netto 95,24 (zaokrąglenie w górę), VAT 4,76.
    # Zaokrąglenie w dół dałoby przy 5 % netto 95,23, więc test łapie też ROUND_DOWN.
    wynik = _zapisz(conn, brutto="100,00", stawka=stawka)

    assert (wynik.netto, wynik.podatek) == (Decimal(netto), Decimal(podatek))
    wiersz = conn.execute("SELECT k_15, k_16, k_17, k_18 FROM rejestr_vat_raport_kasy").fetchone()
    assert tuple(wiersz) == k_15_16_17_18


@pytest.mark.parametrize(
    ("brutto", "stawka", "data_raportu"),
    [
        ("1230,00", "", "2026-12-10"),
        ("1230,00", "0", "2026-12-10"),
        ("1230,00", "zw", "2026-12-10"),
        ("0,00", "23", "2026-12-10"),
        ("1230,00", "23", "2026-13-01"),
    ],
)
def test_brak_stawki_kwoty_lub_daty_to_odmowa_bez_zapisu(conn, brutto, stawka, data_raportu):
    with pytest.raises(NieprawidloweDaneError):
        _zapisz(conn, brutto=brutto, stawka=stawka, data_raportu=data_raportu)

    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_raport_kasy").fetchone()[0] == 0


def test_raport_z_trzecim_miejscem_po_przecinku_jest_odmowa():
    # 100,005 zł brutto × 100 / 123 = 81,3049…, netto 81,30; podatek to brutto minus netto = 18,705.
    # Trzy miejsca po przecinku trafiłyby do K_xx bez zaokrąglenia i JPK_V7M odrzuciłby cały miesiąc.
    with pytest.raises(NieprawidloweDaneError, match="dwa miejsca"):
        raport_kasy.przygotuj(data_raportu=date(2026, 12, 10), stawka="23", brutto=Decimal("100.005"))


def test_raport_z_kwota_z_zerem_na_koncu_przechodzi():
    # 1230,50 zł brutto × 100 / 123 = 1000,4065… → netto 1000,41; podatek 1230,50 − 1000,41 = 230,09.
    raport = raport_kasy.przygotuj(data_raportu=date(2026, 12, 10), stawka="23", brutto=Decimal("1230.500"))
    assert (raport.netto, raport.podatek) == (Decimal("1000.41"), Decimal("230.09"))


def test_wynik_raportu_podaje_netto_i_komende_kpir_zeby_przychod_nie_zostal_bez_wpisu(conn):
    # 1230,00 zł brutto × 100 / 123 = 1000,00 zł netto: ta kwota idzie do KPiR osobnym poleceniem.
    wynik = _zapisz(conn)
    assert (
        'kpir zaksieguj przychod --rok 2026 --miesiac 2026-12 --data 2026-12-10 --opis "Raport kasy RO/2026/0001" '
        "--kwota 1000.00 --dowod RO/2026/0001"
    ) in wynik.opis


def test_wynik_raportu_ryczaltowca_idzie_do_ewidencji_a_nie_do_kpir(conn):
    # Ryczałt od 1.01.2026: przychód idzie do ewidencji przychodów (art. 12 ustawy o ryczałcie), a nie do KPiR,
    # którego ryczałt nie prowadzi. Ręcznie: 1230,00 zł brutto × 100 / 123 = 1000,00 zł netto; punktu art. 12 program nie zgaduje.
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zaplanuj_zmiane(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        metoda_kasowa=False,
    )
    wynik = _zapisz(conn)

    assert (
        "netto 1000.00 zł poleceniem `ryczalt przychod dodaj --data 2026-12-10 --kwota 1000.00 "
        "--dowod RO/2026/0001 --punkt <wg art. 12 ust. 1>`"
    ) in wynik.opis
    assert "kpir zaksieguj" not in wynik.opis


def test_skrzynka_pokazuje_brak_zwolnienia_gdy_sprzedaz_konsumentow_przekroczyla_prog(conn):
    # 25 000,00 zł brutto w czerwcu 2026 r. przy progu 20 000 zł (ręcznie: 25 000 > 20 000). Przekroczenie w czerwcu:
    # zwolnienie traci moc po lipcu i sierpniu, czyli od 1.09.2026 (§ 5 ust. 1 pkt 1). Od 1.01.2027 zwolnienia też nie ma.
    _zapisz(conn, data_raportu="2026-06-30", brutto="25000,00", stawka="8")
    pozycje = skrzynka._pozycje_kasy_limitu(_CFG_JDG_DZIALALNOSC, conn, 2026)
    assert [p.identyfikator for p in pozycje] == ["kasy-limit-od:2026", "kasy-limit:2027"]
    assert pozycje[0].tytul == "Brak zwolnienia z kas od 01.09.2026"


def test_przekroczenie_w_marcu_daje_zwolnienie_do_1_czerwca(conn):
    # 25 000,00 zł brutto w marcu 2026 r. przekracza 20 000 zł narastająco: zwolnienie traci moc po kwietniu i maju,
    # więc kasa jest wymagana od 1.06.2026.
    _zapisz(conn, data_raportu="2026-03-15", brutto="25000,00", stawka="8")
    pozycje = skrzynka._pozycje_kasy_limitu(_CFG_JDG_DZIALALNOSC, conn, 2026)
    assert [p.identyfikator for p in pozycje] == ["kasy-limit-od:2026", "kasy-limit:2027"]
    assert pozycje[0].tytul == "Brak zwolnienia z kas od 01.06.2026"


def test_przekroczenie_w_roku_widoczne_w_nastepnym_roku_jako_brak_zwolnienia_od_stycznia(conn):
    # Suma 2026 r. 25 000,00 zł przekracza próg: w 2027 r. zwolnienia nie ma od 1 stycznia (§ 3 ust. 1 pkt 1).
    # Pozycja w 2027 r. ma tytuł na ten rok, bo zwolnienie w tym roku już nie przysługuje.
    _zapisz(conn, data_raportu="2026-06-30", brutto="25000,00", stawka="8")
    pozycje = skrzynka._pozycje_kasy_limitu(_CFG_JDG_DZIALALNOSC, conn, 2027)
    assert [p.identyfikator for p in pozycje] == ["kasy-limit:2027"]
    assert pozycje[0].tytul == "Brak zwolnienia z kas w 2027 r."


def test_podatnik_rozpoczety_w_roku_dostaje_date_z_progu_w_proporcji(conn):
    # Start 14.07.2026: do 31.12 jest 171 dni, więc próg roku to 20 000 × 171 / 365 = 9 369,86 zł.
    # Sprzedaż 25 000 zł brutto przy 8 % to 23 148,15 zł netto (25 000 × 100 / 108): przekracza próg w sierpniu,
    # więc zwolnienie traci moc po wrześniu i październiku: od 1.11.2026 (§ 5 ust. 1 pkt 2). Suma 2026 r. przekracza
    # ten sam próg, więc od 1.01.2027 zwolnienia nie ma (§ 3 ust. 1 pkt 1 z sumy roku).
    _zapisz(conn, data_raportu="2026-08-15", brutto="25000,00", stawka="8")
    pozycje = skrzynka._pozycje_kasy_limitu(_CFG_JDG_ROZPOCZETY_2026, conn, 2026)
    assert [p.identyfikator for p in pozycje] == ["kasy-limit-narastajaco:2026", "kasy-limit:2027"]
    assert pozycje[0].tytul == "Brak zwolnienia z kas od 01.11.2026"
    assert "9369,86 zł" in pozycje[0].zdanie
    assert "od początku działalności" in pozycje[0].zdanie


def test_prog_proporcjonalny_dla_rozpoczetego_w_roku_a_nie_pelne_20_000(conn):
    # Start 14.07.2026: dni 14.07-31.12 to 18 + 31 + 30 + 31 + 30 + 31 = 171, próg za rok 20 000 × 171 / 365 = 9 369,86 zł.
    # Sprzedaż 15 000 zł netto w grudniu (18 450 zł brutto przy 23 %: 18 450 × 100 / 123 = 15 000,00) przekracza próg
    # proporcjonalny, choć nie przekracza 20 000 zł. Przekroczenie w grudniu: zwolnienie traci moc po lutym, od 1.03.2027.
    _zapisz(conn, data_raportu="2026-12-10", brutto="18450,00", stawka="23")
    pozycje = skrzynka._pozycje_kasy_limitu(_CFG_JDG_ROZPOCZETY_2026, conn, 2026)
    assert [p.identyfikator for p in pozycje] == ["kasy-limit-narastajaco:2026"]
    assert pozycje[0].tytul == "Brak zwolnienia z kas od 01.03.2027"
    assert "przekroczyła 9369,86 zł w 12.2026" in pozycje[0].zdanie


def test_prog_rozpoczetego_w_roku_nie_maleje_w_pierwszych_miesiacach(conn):
    # Start 14.07.2026, próg roku 9 369,86 zł. Lipiec: 6 150 zł brutto przy 23 % to 5 000,00 zł netto (6 150 × 100 / 123),
    # pod progiem roku. Próg liczony do końca lipca (20 000 × 18 / 365 = 986,30 zł) dałby fałszywą utratę zwolnienia.
    _zapisz(conn, data_raportu="2026-07-31", brutto="6150,00", stawka="23")
    assert skrzynka._pozycje_kasy_limitu(_CFG_JDG_ROZPOCZETY_2026, conn, 2026) == ()


def test_sprzedaz_pod_progiem_proporcjonalnym_nie_daje_pozycji(conn):
    # Ten sam start. Sprzedaż 9 369,86 zł netto (11 524,93 zł brutto przy 23 %: 11 524,93 × 100 / 123 = 9 369,86) jest pod
    # progiem 9 369,863 zł, więc zwolnienie zostaje.
    _zapisz(conn, data_raportu="2026-12-10", brutto="11524,93", stawka="23")
    assert skrzynka._pozycje_kasy_limitu(_CFG_JDG_ROZPOCZETY_2026, conn, 2026) == ()


def test_start_w_poprzednim_roku_prog_za_rok_nastepny_w_proporcji(conn):
    # Start 1.10.2025: próg za 2025 r. 20 000 × 92 / 365 = 5 041,10 zł (dni 1.10-31.12 to 31 + 30 + 31 = 92). Sprzedaż 15 000 zł netto
    # w grudniu 2025 (18 450 zł brutto przy 23 %) przekracza ten próg, więc w 2026 r. zwolnienia nie ma od 1.01.2026.
    # W grudniu wypada też przekroczenie narastające: termin z § 5 to 1.03.2026, co program wypisuje w zdaniu.
    _zapisz(conn, data_raportu="2025-12-10", brutto="18450,00", stawka="23")
    pozycje = skrzynka._pozycje_kasy_limitu(_CFG_JDG_START_2025, conn, 2026)
    assert [p.identyfikator for p in pozycje] == ["kasy-limit:2026"]
    assert pozycje[0].tytul == "Brak zwolnienia z kas w 2026 r."
    assert "5041,10 zł" in pozycje[0].zdanie
    assert "01.03.2026" in pozycje[0].zdanie
    assert "od początku działalności" in pozycje[0].zdanie


def test_prog_nie_obejmuje_vat_w_skrzynce(conn):
    # 22 000 zł brutto przy 23 % to 17 886,18 zł netto (22 000 × 100 / 123): pod progiem 20 000 zł. Brutto by przekroczyło.
    _zapisz(conn, data_raportu="2026-06-30", brutto="22000,00", stawka="23")
    assert skrzynka._pozycje_kasy_limitu(_CFG_JDG_DZIALALNOSC, conn, 2026) == ()


@pytest.fixture
def zegar_po_raportach(monkeypatch):
    """Raporty z 2027 i 2028 r. są z przyszłości względem zegara maszyny, a te testy opisują okresy po nim.
    Zegar programu stoi w 2028 r., żeby odmowa daty z przyszłości nie zmieniała tego, co test sprawdza."""
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2028, 3, 1, 10, 0).astimezone())


@pytest.mark.usefixtures("zegar_po_raportach")
def test_przekroczenie_w_roku_poprzednim_nie_daje_utraty_w_biezacym(conn):
    # 2026: 25 000 zł brutto w marcu (23 148,15 zł netto przy 8 %) przekracza próg. Od 1.01.2027 zwolnienia nie ma.
    # W 2027 druga sprzedaż w marcu (też 25 000 zł brutto) nie daje pozycji "od 1.06.2027": zwolnienia w 2027 r. i tak nie ma.
    _zapisz(conn, data_raportu="2026-03-15", brutto="25000,00", stawka="8")
    _zapisz(conn, data_raportu="2027-03-15", brutto="25000,00", stawka="8")
    pozycje = skrzynka._pozycje_kasy_limitu(_CFG_JDG_DZIALALNOSC, conn, 2027)
    assert [p.identyfikator for p in pozycje] == ["kasy-limit:2027"]


def test_przekroczenie_w_listopadzie_daje_jedna_pozycje_z_terminem_z_paragrafu_5(conn):
    # 25 000 zł brutto w listopadzie 2026 r. (23 148,15 zł netto przy 8 %): zwolnienie traci moc po grudniu i stycznia,
    # czyli od 1.02.2027 (§ 5 ust. 1 pkt 1). Jedna pozycja z terminem z § 5 i zdaniem, że bezpieczniej mieć kasę od 1.01.2027.
    _zapisz(conn, data_raportu="2026-11-15", brutto="25000,00", stawka="8")
    pozycje = skrzynka._pozycje_kasy_limitu(_CFG_JDG_DZIALALNOSC, conn, 2026)
    assert [p.identyfikator for p in pozycje] == ["kasy-limit:2027"]
    assert pozycje[0].tytul == "Brak zwolnienia z kas od 01.02.2027"
    assert "bezpiecznie jest mieć kasę od 1 stycznia 2027 r." in pozycje[0].zdanie
    # W 2027 r. ta sama sprzedaż daje jedną pozycję o zwolnieniu, z tym samym terminem z § 5.
    pozycje_2027 = skrzynka._pozycje_kasy_limitu(_CFG_JDG_DZIALALNOSC, conn, 2027)
    assert [p.identyfikator for p in pozycje_2027] == ["kasy-limit:2027"]
    assert "01.02.2027" in pozycje_2027[0].zdanie


def test_storno_z_pozniejsza_data_cofa_przekroczenie_w_miesiacu_pierwotnym(conn):
    # Marzec 2026: 25 000 zł brutto omyłkowo (23 148,15 zł netto przy 8 %), storno z datą kwietniową. Kwiecień: 2 500 zł brutto
    # (2 314,81 zł netto). Sprzedaż roku po storno to 2 314,81 zł, pod progiem.
    _zapisz(conn, data_raportu="2026-03-15", brutto="25000,00", stawka="8")
    raport_kasy.storno(conn, "RO/2026/0001", date(2026, 4, 10))
    _zapisz(conn, data_raportu="2026-04-20", brutto="2500,00", stawka="8")

    assert skrzynka._pozycje_kasy_limitu(_CFG_JDG_DZIALALNOSC, conn, 2026) == ()
    # Storno koryguje okres błędu (art. 109 ust. 3e ustawy o VAT), więc stoi w marcu obok raportu.
    okresy = dict(conn.execute("SELECT dowod_sprzedazy, okres FROM rejestr_vat_raport_kasy").fetchall())
    assert okresy == {"RO/2026/0001": "2026-03", "RO/2026/0002": "2026-03", "RO/2026/0003": "2026-04"}


def test_bez_daty_rozpoczecia_pozycja_zamiast_bledu_zrodla(conn):
    # Bez [dzialalnosc] data_rozpoczecia program nie liczy proporcji: pozycja to mówi, a źródło nie pada.
    _zapisz(conn, data_raportu="2026-06-30", brutto="100,00", stawka="8")
    pozycje = skrzynka._pozycje_kasy_limitu(_CFG_JDG, conn, 2026)
    assert [p.identyfikator for p in pozycje] == ["kasy-limit-bez-daty:2026"]
    assert "nie liczy progu w proporcji" in pozycje[0].zdanie


def test_skrzynka_bez_pozycji_gdy_sprzedaz_miesci_sie_w_progu(conn):
    # 19 999,99 zł brutto w 2026 r. to poniżej progu 20 000 zł: zwolnienie na 2027 r. zostaje.
    _zapisz(conn, data_raportu="2026-06-30", brutto="19999,99", stawka="8")
    assert skrzynka._pozycje_kasy_limitu(_CFG_JDG_DZIALALNOSC, conn, 2026) == ()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def test_cli_raport_kasy_zapisuje_ro(repo, capsys):
    kod = main(
        [
            "--config",
            str(repo / "config.toml"),
            "rejestr-vat",
            "raport-kasy",
            "--data",
            _DATA,
            "--brutto",
            "1230,00",
            "--stawka",
            "23",
        ]
    )

    assert kod == 0
    assert "RO/2026/0001" in capsys.readouterr().out
    conn = db.polacz(repo / "dane" / "k.db")
    try:
        wiersz = conn.execute("SELECT dowod_sprzedazy, k_19, k_20 FROM rejestr_vat_raport_kasy").fetchone()
    finally:
        conn.close()
    assert tuple(wiersz) == ("RO/2026/0001", "1000.00", "230.00")


def test_faktura_do_paragonu_przez_rejestr_zapisuje_fp_i_nie_podwaja_sumy(conn):
    """Ta sama sprzedaż dwa razy: raport RO z kasy i faktura do paragonu (FP) z tą samą
    kwotą. Przez prawdziwą ścieżkę (`zasilanie_sprzedaz` z flagą FP) wiersz idzie jako FP,
    a `jpk` liczy K_19 i K_20 tylko raz: 1000,00 i 230,00, nie 2000,00 i 460,00."""
    from tests.test_rejestr_vat_model import _dodaj_fakture_sprzedazy

    from eliczydlo.rejestr_vat import model as rv

    _zapisz(conn)
    faktura_id = _dodaj_fakture_sprzedazy(conn, numer="FV/2026/1", data=_DATA)
    conn.execute("UPDATE faktura_sprzedazy SET faktura_do_paragonu = 1 WHERE id = ?", (faktura_id,))
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)

    typy = [r[0] for r in conn.execute("SELECT typ_dokumentu FROM rejestr_vat_sprzedaz")]
    assert typy == ["FP"]

    okres = dane.zbierz(conn, _OKRES)
    assert okres.k_19 == Decimal("1000.00")
    assert okres.k_20 == Decimal("230.00")
    assert okres.p_38_podatek_nalezny == Decimal("230")


@pytest.mark.usefixtures("zegar_po_raportach")
def test_po_wygasnieciu_zwolnienia_raport_kasy_zapisuje_sie_bez_progu(conn):
    """DU/2024/1902 § 3 ust. 1 pkt 1: zwolnienie działa nie dłużej niż do 31.12.2027. Od 2028 r.
    w rejestrze reguł nie ma progu, a raport RO ma się zapisać mimo to: brak progu nie blokuje
    ewidencji, bo w 2028 r. nie ma zwolnienia, którego przekroczenie groziłoby utratą."""
    _zapisz(conn, data_raportu="2027-06-30", brutto="25000,00")

    wynik = _zapisz(conn, data_raportu="2028-02-01", brutto="100,00", stawka="8")

    assert wynik.uwaga is None
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_raport_kasy").fetchone()[0] == 2


def test_ten_sam_raport_wpisany_drugi_raz_odmawia_bez_drugiego_wiersza(conn):
    # Ta sama data, stawka 23 i kwota 1230,00 w obu zapisach: drugi wpis podwoiłby sprzedaż w JPK_V7M.
    _zapisz(conn)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(conn)

    assert blad.value.kod == "rejestr_vat.raport_kasy"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_raport_kasy").fetchone()[0] == 1


def test_inna_kwota_tego_samego_dnia_to_druga_kasa_z_kolejnym_numerem(conn):
    _zapisz(conn)

    wynik = _zapisz(conn, brutto="615,00")

    assert wynik.dowod == "RO/2026/0002"
    assert conn.execute("SELECT COUNT(*) FROM rejestr_vat_raport_kasy").fetchone()[0] == 2
