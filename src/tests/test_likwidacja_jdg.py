"""Zakończenie działalności JDG: data w configu, spis z natury na dzień zakończenia, VAT spisu w P_38,
terminy po zakończeniu i wykaz składników majątku.

Wartości oczekiwane liczone ręcznie z przepisów:
- art. 24 ust. 2 PIT: dochód = przychód − koszty + (remanent końcowy − remanent początkowy),
  czyli 4 000 − 10 000 = −6 000 zł.
- art. 14 ust. 5 i 8 ustawy o VAT: podatek = cena nabycia × stawka. 4 000 zł × 23 % = 920 zł,
  1 000 zł × 8 % = 80 zł, razem 1 000 zł do P_33.
- ZWUA: 7 dni od ostatniego dnia tytułu (30.09.2027 → 7.10.2027). Wycena spisu: 14 dni od jego
  zakończenia (30.09.2027 → 14.10.2027).
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal

import pytest

from eliczydlo.bledy import KonfiguracjaError, KpirError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7m as jpk_v7m
from eliczydlo.kpir import model as kpir_model
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku
from eliczydlo.podatki import maly_podatnik as podatki_maly
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zakonczenie as uslugi_zakonczenie
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from tests.conftest import REPO_ROOT, kontekst_testowy, oznacz_podmiot

KONIEC = date(2027, 9, 30)
XSD_JPK_V7M = REPO_ROOT / "src" / "eliczydlo" / "core" / "schematy_xsd" / "JPK_V7M(3)_schemat.xsd"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(
    tmp_path, *, zakonczenie: date | None = None, forma: str = "jdg", rozpoczecie: date = date(2026, 7, 14)
) -> Konfiguracja:
    dzialalnosc: dict = {"data_rozpoczecia": rozpoczecie, "status_vat": "czynny"}
    if zakonczenie is not None:
        dzialalnosc["data_zakonczenia"] = zakonczenie
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": forma},
            "dzialalnosc": dzialalnosc,
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )


def _pozycje_wyrejestrowania(cfg: Konfiguracja, conn: sqlite3.Connection) -> list:
    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 10, 1))
    return [p for p in skrzynka.pozycje if p.identyfikator.startswith("wyrejestrowanie-vat:")]


def _zapisz_poczatkowy(conn: sqlite3.Connection) -> None:
    kpir_model.zapisz_remanent_poczatkowy(
        conn,
        rok=2027,
        data_spisu=date(2027, 1, 1),
        wartosc=Decimal("10000"),
        pozycje=[kpir_model.PozycjaRemanentu("Towar startowy", Decimal("1"), "szt", Decimal("10000"), "remanent")],
    )


def _zamknij_miesiace_do_zakonczenia(conn: sqlite3.Connection) -> None:
    for m in range(1, 10):
        kpir_zamkniecie.zamknij_miesiac(conn, f"2027-{m:02d}")


def _spis_likwidacyjny(
    conn: sqlite3.Connection, pozycje: list[kpir_model.PozycjaRemanentu], wartosc: Decimal
) -> int:
    return zamkniecie_roku.zapisz_remanent_koncowy(
        conn,
        2027,
        KONIEC,
        wartosc,
        pozycje=pozycje,
        dni_spisu_zakonczenia=frozenset({KONIEC}),
        ze_spisu_zakonczenia=True,
    )


def test_brak_data_zakonczenia_w_configu_to_dzialalnosc_trwa(tmp_path):
    assert _cfg(tmp_path).data_zakonczenia is None


def test_data_zakonczenia_przed_rozpoczeciem_to_odmowa_konfiguracji(tmp_path):
    cfg = _cfg(tmp_path, zakonczenie=date(2026, 1, 1))

    with pytest.raises(KonfiguracjaError) as blad:
        _ = cfg.data_zakonczenia
    assert blad.value.kod == "konfiguracja.data_zakonczenia"


def test_skladnik_spisu_vat_bez_stawki_jest_odmowa_a_skladnik_remanentu_bez_vat_przechodzi(conn: sqlite3.Connection):
    """Stawki VAT wymaga tylko składnik spisu VAT (zbiór spis_vat albo oba). Towar tylko z remanentu
    (bez odliczonego VAT) nie ma podatku należnego, więc jego brak stawki nie jest błędem."""
    with pytest.raises(ValueError, match="musi mieć stawkę VAT"):
        kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), "oba")

    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)
    _spis_likwidacyjny(
        conn,
        [kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), "remanent")],
        Decimal("4000"),
    )
    wartosc = conn.execute("SELECT wartosc FROM remanent WHERE rok = 2027 AND typ = 'koncowy'").fetchone()[0]
    assert Decimal(wartosc) == Decimal("4000")


def test_spis_na_31_12_nie_niesie_stawki_vat(conn: sqlite3.Connection):
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
    )

    with pytest.raises(ValueError, match="tylko w spisie z dnia zakończenia"):
        zamkniecie_roku.zapisz_remanent_koncowy(
            conn,
            2027,
            date(2027, 12, 31),
            Decimal("4000"),
            pozycje=[
                kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), "oba", stawka_vat="23")
            ],
        )


def test_remanent_likwidacyjny_obniza_dochod_o_6000_i_rok_zamyka_sie_do_zakonczenia(conn: sqlite3.Connection):
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)
    _spis_likwidacyjny(
        conn,
        [kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), "oba", stawka_vat="23")],
        Decimal("4000"),
    )

    # Dochód: 0 przychodu, 0 kosztów, korekta 4 000 − 10 000 = −6 000 zł (art. 24 ust. 2 PIT).
    assert zamkniecie_roku.dochod_roczny(conn, 2027) == Decimal("-6000")

    wynik = zamkniecie_roku.zamknij_rok(conn, 2027)
    assert wynik.dochod_roczny == Decimal("-6000")


def test_rok_likwidacji_bez_zamknietego_miesiaca_do_zakonczenia_odmawia(conn: sqlite3.Connection):
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)
    conn.execute("DELETE FROM zamkniecie_miesiaca WHERE okres = '2027-09'")
    _spis_likwidacyjny(
        conn,
        [kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), "oba", stawka_vat="23")],
        Decimal("4000"),
    )

    with pytest.raises(KpirError, match="2027-09"):
        zamkniecie_roku.waliduj_kompletnosc_roku(conn, 2027)


def test_p33_spisu_zaprzestania_liczy_podatek_z_pozycji_i_wchodzi_do_k33_p33_p38(conn: sqlite3.Connection):
    _zapisz_poczatkowy(conn)
    _spis_likwidacyjny(
        conn,
        [
            kpir_model.PozycjaRemanentu("Towar 23", Decimal("1"), "szt", Decimal("4000"), "oba", stawka_vat="23"),
            kpir_model.PozycjaRemanentu("Żywność", Decimal("1"), "szt", Decimal("1000"), "oba", stawka_vat="8"),
            kpir_model.PozycjaRemanentu("Książka", Decimal("1"), "szt", Decimal("500"), "oba", stawka_vat="zw"),
        ],
        Decimal("5500"),
    )

    # 4 000 zł x 23 % = 920 zł, 1 000 zł x 8 % = 80 zł, 500 zł zw = 0 zł: razem 1 000 zł.
    podatek, data_spisu = jpk_dane._spis_zaprzestania(conn, "2027-09")
    assert podatek == Decimal("1000")
    assert data_spisu == "2027-09-30"
    assert jpk_dane._spis_zaprzestania(conn, "2027-10")[0] == Decimal("0")

    # Ewidencja niesie podatek od spisu jako K_33 w wierszu WEW (SprzedazWiersz), a P_33, P_38
    # i SprzedazCtrl/PodatekNalezny liczą się z tego wiersza, więc są zgodne z ewidencją.
    dane = jpk_dane.zbierz(conn, "2027-09")
    assert [w.kwoty for w in dane.sprzedaz] == [{"k_33": Decimal("1000")}]
    assert dane.k_33 == Decimal("1000")
    assert dane.p_33 == Decimal("1000")
    assert dane.p_38_podatek_nalezny == Decimal("1000")
    assert dane.podatek_nalezny == Decimal("1000")


def test_zakonczenie_zapisuje_dziennik_i_zwraca_blok_do_configu(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path)

    wynik = uslugi_zakonczenie.zapisz_zakonczenie(cfg, conn, KONIEC, kontekst=kontekst)

    # Data w configu to data TOML bez cudzysłowu: `Konfiguracja.data_zakonczenia` odrzuca napis.
    assert wynik.do_recznego_wklejenia == "data_zakonczenia = 2027-09-30"
    wpisy = dziennik.wpisy(conn, encja="dzialalnosc")
    assert [w["operacja"] for w in wpisy] == ["dzialalnosc_zakonczenie"]
    assert any("ZWUA" in z and "2027-10-07" in z for z in wynik.konsekwencje)
    assert any("2027-10-14" in z for z in wynik.konsekwencje)
    assert any("zastępuje VAT-Z" in z for z in wynik.konsekwencje)


def test_zakonczenie_przy_zapisanym_configu_i_przed_startem_to_odmowa(tmp_path, conn: sqlite3.Connection, kontekst):
    with pytest.raises(KonfiguracjaError):
        uslugi_zakonczenie.zapisz_zakonczenie(_cfg(tmp_path, zakonczenie=KONIEC), conn, KONIEC, kontekst=kontekst)
    with pytest.raises(NieprawidloweDaneError):
        uslugi_zakonczenie.zapisz_zakonczenie(_cfg(tmp_path), conn, date(2026, 1, 1), kontekst=kontekst)
    assert dziennik.wpisy(conn, encja="dzialalnosc") == []


def _profil_liniowy(conn: sqlite3.Connection) -> None:
    """Forma z profilu: bez niej program nie nazywa zaliczki ani zeznania PIT-36L (brak profilu to brak nazwy)."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        status_vat="czynny",
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def test_zakonczenie_bez_vat_nie_wymienia_p33_ani_vat_z(tmp_path, conn: sqlite3.Connection):
    """Podmiot ze statusem VAT „niezarejestrowany” nie ma deklaracji VAT: zdania nie wymieniają P_33, a zdanie o VAT-Z
    też nie pada, bo nie ma czego wykreślać. Dla zwolnionego (zwolnienie podmiotowe) P_33 też odpada."""
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _profil_liniowy(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        status_vat="niezarejestrowany",
        forma_opodatkowania="liniowy",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    zdania = " ".join(uslugi_zakonczenie.konsekwencje_zakonczenia(cfg, conn, KONIEC))
    assert "P_33" not in zdania
    assert "VAT-Z" not in zdania
    assert "Informacja o spisie" not in zdania
    assert "ZWUA" in zdania, "ZWUA dotyczy każdej działalności, także bez VAT"


def test_zakonczenie_spolki_cywilnej_bez_zaliczki_i_zeznania_pit(tmp_path, conn: sqlite3.Connection, kontekst):
    """Spółka cywilna nie płaci PIT (art. 8 ust. 1 ustawy o PIT), więc zdania o zaliczce PIT-36L i o zeznaniu rocznym
    nie padają. ZWUA i VAT zostają."""
    cfg = _cfg(tmp_path, zakonczenie=KONIEC, forma="sp_cywilna")
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)
    zdania = " ".join(uslugi_zakonczenie.konsekwencje_zakonczenia(cfg, conn, KONIEC))
    assert "PIT-36" not in zdania
    assert "Zaliczka PIT" not in zdania
    assert "Zeznanie roczne" not in zdania
    assert "ZWUA" in zdania
    assert "P_33" in zdania


def test_terminy_po_zakonczeniu(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _profil_liniowy(conn)

    na_pazdziernik = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 10, 1))

    assert any(t.opis.startswith("ZUS ZWUA") and t.data == date(2027, 10, 7) for t in na_pazdziernik)
    assert any(t.opis.startswith("Wycena spisu") and t.data == date(2027, 10, 14) for t in na_pazdziernik)
    # Zaliczka za 09.2027 zostaje (20.10.2027, środa); za 10.2027 nie ma żadnej zaliczki.
    assert any(t.opis.startswith("Zaliczka PIT-36L") and t.data == date(2027, 10, 20) for t in na_pazdziernik)
    assert not any(t.opis.startswith("Spis z natury") for t in na_pazdziernik)
    # Terminy są od dnia 21.10.2027: zaliczka za 09.2027 (20.10) już minęła, a za 10.2027 (termin 20.11) nie ma,
    # bo KONIEC to 30.09.2027. Bez odcięcia po zakończeniu program pokazałby tę zaliczkę jako najbliższą.
    po_terminie = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 10, 21))
    assert not any(t.opis.startswith("Zaliczka PIT-36L") for t in po_terminie)


def test_pit36l_i_jpk_pkpir_za_rok_zakonczenia_do_2_maja_2028(tmp_path, conn: sqlite3.Connection):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _profil_liniowy(conn)

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2028, 1, 10))

    # 30.04.2028 to niedziela, 1.05 święto: termin przechodzi na wtorek 2.05.2028.
    assert any(t.opis.startswith("Zeznanie PIT-36L za 2027") and t.data == date(2028, 5, 2) for t in terminy)
    # JPK_PKPiR zależy od profilu (`_termin_jpk_kpir`), więc tu sprawdzam sam mechanizm roczny.
    przesuwane, nieprzesuwane = terminarz_model.roczne_kpir(
        date(2028, 1, 10), jpk_za_rok=2027, forma_zeznania=None, po_zakonczeniu=KONIEC
    )
    # Data ustawowa 30.04.2028 (niedziela); przesuniecie na 2.05 robi `najblizsze`.
    assert [d for d, o in przesuwane if o.startswith("JPK_PKPiR")] == [date(2028, 4, 30)]
    assert nieprzesuwane == []


def test_wykaz_skladnikow_na_dzien_zakonczenia(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_nabycia, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna,"
        " wydatki_nabycia)"
        " VALUES ('Samochód', '320', '2026-07-20', '2026-08-01', '50000', '0.20', '50000')"
    )
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, stawka_amortyzacji_roczna)"
        " VALUES ('Po zakończeniu', '320', '2027-10-05', '1000', '0.20')"
    )
    # Odpis wskazuje wiersz KPiR (CHECK: dokładnie jeden z kpir_wpis_id, dekret_id).
    wpis_id = conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol8_opis,"
        " kol15_pozostale_wydatki, kol16_razem_wydatki, zrodlo_typ)"
        " VALUES (2027, 1, '2027-09', '2027-09-30', 'ODP', 'odpis', '833.33', '833.33', 'dowod_wewnetrzny')"
    ).lastrowid
    conn.execute(
        "INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota, kpir_wpis_id)"
        " VALUES (1, '2027-09', '833.33', ?)",
        (wpis_id,),
    )
    conn.execute(
        "INSERT INTO odpis_amortyzacyjny (srodek_trwaly_id, miesiac, kwota, kpir_wpis_id)"
        " VALUES (1, '2027-10', '833.33', ?)",
        (wpis_id,),
    )

    wiersze = uslugi_zakonczenie.wykaz_skladnikow(cfg, conn).skladniki

    assert [(w.lp, w.nazwa) for w in wiersze] == [(1, "Samochód")]
    assert wiersze[0].wartosc_poczatkowa == Decimal("50000")
    assert wiersze[0].suma_odpisow == Decimal("833.33")  # odpis z października nie wchodzi
    # Jedyny odpis objęty wykazem (wrzesień) wskazuje wpis KPiR z kol15 = 833,33, a październik odpada z wykazu.
    assert wiersze[0].zaliczone_do_kosztow == Decimal("833.33")


def test_wpis_kpir_z_data_po_zakonczeniu_odmawia_z_kodem(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _zapisz_poczatkowy(conn)

    with pytest.raises(KpirError) as blad:
        uslugi_kpir.zaksieguj_przychod_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst,
            rok=2027,
            miesiac="2027-10",
            data_zdarzenia=date(2027, 10, 1),
            nip_kontrahenta="1122003017",
            nazwa_kontrahenta="Kontrahent",
            opis="Usługa po zakończeniu",
            kwota_netto=Decimal("100"),
            nip_pracodawcow=[],
            nr_dowodu="FV 1/TEST",
        )
    assert blad.value.kod == "kpir.po_zakonczeniu"
    assert conn.execute("SELECT count(*) FROM kpir_wpis WHERE miesiac = '2027-10'").fetchone()[0] == 0


def test_wpis_kpir_z_dniem_zakonczenia_przechodzi(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _zapisz_poczatkowy(conn)

    wynik = uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst,
        rok=2027,
        miesiac="2027-09",
        data_zdarzenia=KONIEC,
        nip_kontrahenta="1122003017",
        nazwa_kontrahenta="Kontrahent",
        opis="Ostatnia usługa",
        kwota_netto=Decimal("100"),
        nip_pracodawcow=[],
        nr_dowodu="FV 1/TEST",
    )
    assert wynik.wpis_id > 0


def test_bramka_po_zakonczeniu_bez_daty_w_configu_przepuszcza_kazda_date(tmp_path, conn: sqlite3.Connection):
    uslugi_kpir.wymagaj_przed_zakonczeniem(_cfg(tmp_path), conn, date(2030, 1, 1))
    uslugi_kpir.wymagaj_przed_zakonczeniem(_cfg(tmp_path, zakonczenie=KONIEC), conn, KONIEC)
    with pytest.raises(KpirError) as blad:
        uslugi_kpir.wymagaj_przed_zakonczeniem(_cfg(tmp_path, zakonczenie=KONIEC), conn, date(2027, 10, 1))
    assert blad.value.kod == "kpir.po_zakonczeniu"


def test_spis_na_dzien_zakonczenia_liczy_wartosc_i_vat_z_pozycji(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)

    # Rachunek: 1 × 4 000 zł = 4 000 zł, VAT 23 % = 920 zł; 2 × 500 zł = 1 000 zł, VAT 8 % = 80 zł.
    # Razem wartość 5 000 zł, podatek należny 1 000 zł (art. 14 ust. 5 ustawy o VAT).
    wynik = uslugi_zakonczenie.zapisz_spis_zakonczenia(
        cfg,
        conn,
        ("Towar A:1:szt:4000:23:oba", "Towar B:2:szt:500:8:oba"),
        kontekst=kontekst,
        spis_pusty=False,
    )

    assert wynik.dzien == KONIEC
    assert wynik.wartosc == Decimal("5000")
    assert wynik.podatek_vat == Decimal("1000")
    assert kpir_model.czy_remanent_istnieje(conn, 2027, "koncowy")
    stawki = [
        r[0]
        for r in conn.execute(
            "SELECT p.stawka_vat FROM pozycja_remanentu p JOIN remanent r ON r.id = p.remanent_id "
            "WHERE r.typ = 'koncowy' ORDER BY p.id"
        )
    ]
    assert stawki == ["23", "8"]


def test_spis_pusty_wymaga_zgody_a_pozycje_bez_zgody_to_odmowa(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)

    with pytest.raises(NieprawidloweDaneError) as brak:
        uslugi_zakonczenie.zapisz_spis_zakonczenia(cfg, conn, (), kontekst=kontekst, spis_pusty=False)
    assert brak.value.kod == "zakonczenie.spis_bez_pozycji_ani_zgody"
    with pytest.raises(NieprawidloweDaneError):
        uslugi_zakonczenie.zapisz_spis_zakonczenia(
            cfg, conn, ("Towar:1:szt:10:23:oba",), kontekst=kontekst, spis_pusty=True
        )
    assert not kpir_model.czy_remanent_istnieje(conn, 2027, "koncowy")

    pusty = uslugi_zakonczenie.zapisz_spis_zakonczenia(cfg, conn, (), kontekst=kontekst, spis_pusty=True)
    assert pusty.wartosc == Decimal("0")
    assert kpir_model.czy_remanent_istnieje(conn, 2027, "koncowy")


def test_pozycja_spisu_zly_format_i_liczba_z_litera_to_odmowa():
    with pytest.raises(NieprawidloweDaneError) as zly_format:
        uslugi_zakonczenie.pozycje_spisu_z_wierszy(("Towar:1:szt:4000",))
    assert zly_format.value.kod == "zakonczenie.spis_zly_format"

    with pytest.raises(NieprawidloweDaneError) as nieliczbowa:
        uslugi_zakonczenie.pozycje_spisu_z_wierszy(("Towar:2,5x:kg:4:23:oba",))
    assert nieliczbowa.value.kod == "zakonczenie.spis_nieliczbowa"

    # Przecinek jak w formularzu remanentu (ta sama funkcja kwot): 2,5 kg × 4,50 zł = 11,25 zł.
    (z_przecinkiem,) = uslugi_zakonczenie.pozycje_spisu_z_wierszy(("Towar:2,5:kg:4,50:23:oba",))
    assert z_przecinkiem.ilosc == Decimal("2.5")
    assert z_przecinkiem.wartosc == Decimal("11.25")

    pozycje = uslugi_zakonczenie.pozycje_spisu_z_wierszy(("A:1:szt:10:zw:oba", "B:3:m:2:0:oba"))
    assert [p.stawka_vat for p in pozycje] == ["zw", "0"]


def test_liczba_niejednoznaczna_w_spisie_podaje_powod_odmowy():
    # „1.500” to 1500 albo 1,5, więc kwoty odmawiają (test_core_kwoty). Odmowa spisu musi powiedzieć tę przyczynę,
    # a nie tylko „muszą być liczbami”.
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zakonczenie.pozycje_spisu_z_wierszy(("Towar:1.500:kg:4:23:oba",))
    assert blad.value.kod == "zakonczenie.spis_nieliczbowa"
    assert "można czytać na dwa sposoby" in str(blad.value)
    assert "(„1500”)" in str(blad.value)


def test_stan_zakonczenia_bez_daty_to_dzialalnosc_trwa(tmp_path, conn: sqlite3.Connection):
    stan = uslugi_zakonczenie.stan_zakonczenia(_cfg(tmp_path), conn)

    assert stan.data_zakonczenia is None
    assert stan.konsekwencje == ()


def test_stan_zakonczenia_z_data_podaje_skutki(tmp_path, conn: sqlite3.Connection):
    stan = uslugi_zakonczenie.stan_zakonczenia(_cfg(tmp_path, zakonczenie=KONIEC), conn)

    assert stan.data_zakonczenia == KONIEC
    assert any("2027-10-07" in zdanie for zdanie in stan.konsekwencje)


def _profil_formy(conn: sqlite3.Connection, forma: str, zaliczki_sposob: str | None = None) -> None:
    """Profil z formą i sposobem zaliczek. Bez formy program nie nazywa zeznania ani wpłaty zaliczkowej."""
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 7, 14),
        status_vat="czynny",
        forma_opodatkowania=forma,
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        zaliczki_sposob=zaliczki_sposob,
    )


def _maly_podatnik_2027(conn: sqlite3.Connection) -> None:
    """Kwartalne za 2027 r. (poza rokiem startu 2026) przysługują małemu podatnikowi: limit 2 000 000 euro × 4,2500 =
    8 500 000 zł, a przychód 2026 r. 100 000 zł się w nim mieści."""
    podatki_maly.zapisz_kurs(
        conn, rok=2027, kurs=Decimal("4.2500"), tabela="191/A/NBP/2026", data_publikacji=date(2026, 10, 1)
    )
    podatki_maly.zapisz_przychod(conn, rok=2026, kwota=Decimal("100000"))


def test_konsekwencje_2026_to_vat_z_bez_terminu_i_informacja_o_spisie(tmp_path, conn: sqlite3.Connection):
    zdania = uslugi_zakonczenie.konsekwencje_zakonczenia(_cfg(tmp_path), conn, date(2026, 12, 31))

    assert any("VAT-Z (art. 96 ust. 6 ustawy o VAT)" in z and "nie podaje terminu" in z for z in zdania)
    assert any("Informacja o spisie" in z for z in zdania)
    assert not any("zastępuje VAT-Z" in z for z in zdania)


def test_wklejona_linia_daje_config_ktory_sie_wczytuje(tmp_path, conn: sqlite3.Connection, kontekst):
    """Właściciel wkleja linię pod istniejącą tabelą [dzialalnosc] repo config.toml. Config ma się nadal wczytać.
    Stary blok z drugim nagłówkiem [dzialalnosc] daje błąd tomllib ("Cannot declare twice")."""
    wynik = uslugi_zakonczenie.zapisz_zakonczenie(_cfg(tmp_path), conn, KONIEC, kontekst=kontekst)
    tekst = (REPO_ROOT / "config.toml").read_text(encoding="utf-8")
    assert tekst.count("[dzialalnosc]\n") == 1
    sciezka = tmp_path / "config.toml"
    sciezka.write_text(
        tekst.replace("[dzialalnosc]\n", "[dzialalnosc]\n" + wynik.do_recznego_wklejenia + "\n", 1), encoding="utf-8"
    )

    assert core_config.wczytaj(sciezka_config=sciezka).data_zakonczenia == KONIEC


def test_zeznanie_nazywa_forme_z_profilu_skala_nie_liniowy(tmp_path, conn: sqlite3.Connection):
    """Skala: PIT-36, nie PIT-36L. Termin 30.04.2028 to niedziela, 1.05 święto, więc 2.05.2028 (wtorek)."""
    _profil_formy(conn, "skala")

    zdania = uslugi_zakonczenie.konsekwencje_zakonczenia(_cfg(tmp_path, zakonczenie=KONIEC), conn, KONIEC)

    assert "PIT-36 i JPK_PKPiR za rok zakończenia do 2028-05-02 (ustawowo 30 kwietnia)." in zdania
    assert not any("PIT-36L" in z for z in zdania)


def test_zeznanie_ryczaltowe_to_pit28_i_jpk_ewp(tmp_path, conn: sqlite3.Connection):
    _profil_formy(conn, "ryczalt")

    zdania = uslugi_zakonczenie.konsekwencje_zakonczenia(_cfg(tmp_path, zakonczenie=KONIEC), conn, KONIEC)

    assert "PIT-28 i JPK_EWP za rok zakończenia do 2028-05-02 (ustawowo 30 kwietnia)." in zdania


def test_bez_profilu_skutki_mowia_forma_nieznana(tmp_path, conn: sqlite3.Connection):
    zdania = uslugi_zakonczenie.konsekwencje_zakonczenia(_cfg(tmp_path, zakonczenie=KONIEC), conn, KONIEC)

    assert any("forma opodatkowania nieznana (brak profilu na 1.01.2027)" in z for z in zdania)
    assert any("forma i sposób wpłat nieznane" in z for z in zdania)
    assert not any("PIT-36L" in z for z in zdania)


def test_kwartalny_platnik_konczy_zaliczka_za_kwartal_zakonczenia(tmp_path, conn: sqlite3.Connection):
    """Zaliczki kwartalne, koniec 15.07.2027: ostatnia zaliczka to III kwartał 2027, płatna do 20.10.2027
    (środa, art. 44 ust. 6 ustawy o PIT). Zaliczki miesięczne za lipiec nie ma."""
    koniec = date(2027, 7, 15)
    _profil_formy(conn, "liniowy", zaliczki_sposob="kwartalne")
    _maly_podatnik_2027(conn)

    zdania = uslugi_zakonczenie.konsekwencje_zakonczenia(_cfg(tmp_path, zakonczenie=koniec), conn, koniec)

    assert "Zaliczka PIT-36L za III kwartał 2027 do 2027-10-20 zostaje; za kolejne kwartały zaliczki nie ma." in zdania
    assert not any("2027-07" in z and "Zaliczka" in z for z in zdania)


def test_kwartalne_bez_przychodu_za_poprzedni_rok_nie_daja_terminu_ostatniej_zaliczki(
    tmp_path, conn: sqlite3.Connection
):
    """Bez przychodu za 2026 r. program nie wie, czy kwartalne przysługują (limit małego podatnika), więc zdanie o
    ostatniej zaliczce podaje powód zamiast terminu 20.10.2027."""
    koniec = date(2027, 7, 15)
    _profil_formy(conn, "liniowy", zaliczki_sposob="kwartalne")

    zdania = uslugi_zakonczenie.konsekwencje_zakonczenia(_cfg(tmp_path, zakonczenie=koniec), conn, koniec)

    zaliczka = next(z for z in zdania if z.startswith("Zaliczka PIT-36L"))
    assert "program nie podaje terminu" in zaliczka
    assert "wymagają przychodu za 2026 r." in zaliczka
    assert "2027-10-20" not in zaliczka


def test_skrzynka_zostawia_zaliczke_kwartalna_po_zakonczeniu_w_lipcu(tmp_path, conn: sqlite3.Connection):
    """Kwartalny płatnik kończy 15.07.2027. Skrzynka nie przerywa na lipcu: zaliczka za III kwartał (wrzesień
    zamyka kwartał) płatna do 20.10.2027 (środa) zostaje, a za IV kwartał już nie ma żadnej."""
    koniec = date(2027, 7, 15)
    _profil_formy(conn, "liniowy", zaliczki_sposob="kwartalne")
    _maly_podatnik_2027(conn)

    terminy = uslugi_skrzynka.terminy_podmiotu(_cfg(tmp_path, zakonczenie=koniec), conn, date(2027, 8, 1))

    zaliczki = [(t.data, t.opis) for t in terminy if t.opis.startswith("Zaliczka PIT-36L")]
    # Wpłata 20.10.2027 to zaliczka za III kwartał 2027 (okres 2027-09), tak jak w opisie terminu.
    assert zaliczki == [(date(2027, 10, 20), "Zaliczka PIT-36L za III kwartał 2027")]


def test_p33_w_deklaracji_kwartalnej_sumuje_miesiace_kwartalu(conn: sqlite3.Connection):
    _zapisz_poczatkowy(conn)
    _spis_likwidacyjny(
        conn,
        [kpir_model.PozycjaRemanentu("Towar 23", Decimal("1"), "szt", Decimal("4000"), "oba", stawka_vat="23")],
        Decimal("4000"),
    )

    # Spis z 30.09.2027 wpada w miesiąc 09 i w kwartał III: 4 000 zł x 23 % = 920 zł
    # (art. 14 ust. 5 i 8 ustawy o VAT).
    # Deklaracja kwartalna (V7K) wykazuje ten sam podatek w P_33, bo sumuje trzy miesiące kwartału.
    kwartal = jpk_dane.zbierz_kwartal(conn, "2027-09")
    assert kwartal.kwartal_dane.p_33 == Decimal("920")
    assert kwartal.kwartal_dane.p_38_podatek_nalezny == Decimal("920")
    assert kwartal.kwartal_dane.podatek_nalezny == Decimal("920")
    assert kwartal.miesiac.p_33 == Decimal("920")


def test_jpk_v7m_09_2027_niesie_p33_i_przechodzi_xsd(conn: sqlite3.Connection, tmp_path):
    _zapisz_poczatkowy(conn)
    _spis_likwidacyjny(
        conn,
        [kpir_model.PozycjaRemanentu("Towar 23", Decimal("1"), "szt", Decimal("4000"), "oba", stawka_vat="23")],
        Decimal("4000"),
    )
    # Sierpień nie ma deklaracji w programie, więc P_39 za wrzesień wpisuje się jawnie (zero: brak nadwyżki).
    cfg = _cfg(tmp_path)
    uslugi_jpk.ustaw_nadwyzke_otwarcia(
        cfg, conn, "2027-09", "0", kontekst=kontekst_testowy("P_39 września: zero z deklaracji poza programem")
    )
    dane = jpk_dane.zbierz(conn, "2027-09")

    xml = jpk_v7m.buduj_xml(
        dane,
        nip="1122003017",
        imie="Jan",
        nazwisko="Testowy",
        data_urodzenia=date(1990, 1, 1),
        email="eliczydlo@example.test",
        kod_urzedu="0202",
        data_wytworzenia=datetime(2027, 10, 20, 10, 0, 0),
    )

    assert b"<P_33>920</P_33>" in xml
    # Ewidencja: wiersz spisu z K_33, a SprzedazCtrl/PodatekNalezny go liczy (XSD V7M, K_33 w SprzedazWiersz).
    assert b"<K_33>920" in xml
    assert b"<PodatekNalezny>920" in xml
    WalidatorXSD(XSD_JPK_V7M).waliduj_lub_wyjatek(xml)


def test_remanent_kpir_i_p33_rozdzielaja_skladniki_spisu(conn: sqlite3.Connection):
    """Towar 1 000 zł (remanent i spis VAT) i laptop 4 000 zł (tylko spis VAT), oba z VAT 23 %.
    Remanent KPiR to 1 000 zł: laptop nie zawyża dochodu. P_33 to 230 zł + 920 zł = 1 150 zł
    (art. 14 ust. 5 ustawy o VAT): laptop nie znika z podatku od spisu."""
    _zapisz_poczatkowy(conn)
    _spis_likwidacyjny(
        conn,
        [
            kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("1000"), "oba", stawka_vat="23"),
            kpir_model.PozycjaRemanentu("Laptop", Decimal("1"), "szt", Decimal("4000"), "spis_vat", stawka_vat="23"),
        ],
        Decimal("1000"),
    )

    wartosc = conn.execute("SELECT wartosc FROM remanent WHERE rok = 2027 AND typ = 'koncowy'").fetchone()[0]
    assert Decimal(wartosc) == Decimal("1000")
    assert jpk_dane.zbierz(conn, "2027-09").p_33 == Decimal("1150")


def test_spis_zakonczenia_liczy_remanent_bez_skladnika_spisu_vat(tmp_path, conn: sqlite3.Connection, kontekst):
    """Towar 1 000 zł (oba) i laptop 4 000 zł (spis_vat), oba z VAT 23 %, przez drogę spisu zakończenia.
    Remanent KPiR to 1 000 zł, bo laptop nie wchodzi do remanentu. Podatek od spisu to 230 zł + 920 zł = 1 150 zł
    (art. 14 ust. 5 ustawy o VAT)."""
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)

    wynik = uslugi_zakonczenie.zapisz_spis_zakonczenia(
        cfg,
        conn,
        ("Towar:1:szt:1000:23:oba", "Laptop:1:szt:4000:23:spis_vat"),
        kontekst=kontekst,
        spis_pusty=False,
    )

    assert wynik.wartosc == Decimal("1000")
    assert wynik.podatek_vat == Decimal("1150")
    wartosc = conn.execute("SELECT wartosc FROM remanent WHERE rok = 2027 AND typ = 'koncowy'").fetchone()[0]
    assert Decimal(wartosc) == Decimal("1000")


@pytest.mark.parametrize("dzien", [date(2027, 12, 31), KONIEC])
def test_remanent_roczny_na_dzien_zakonczenia_odmawia_przed_zapisem(
    tmp_path, conn: sqlite3.Connection, kontekst, dzien: date
):
    """Okno, strona i `kpir remanent-koncowy` nadają składnikom zbiór `remanent` bez stawki. Na dzień
    zakończenia taki zapis dałby spis bez podatku od spisu (art. 14 ust. 5 ustawy o VAT), więc odmowa idzie
    przed zapisem, a spis ma iść drogą `dzialalnosc spis`."""
    cfg = _cfg(tmp_path, zakonczenie=dzien)
    _zapisz_poczatkowy(conn)

    with pytest.raises(ValueError, match="dzialalnosc spis"):
        uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst,
            rok=2027,
            data_spisu=dzien,
            wartosc=Decimal("4000"),
            pozycje=[kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), "remanent")],
        )
    assert not kpir_model.czy_remanent_istnieje(conn, 2027, "koncowy")


def test_roczny_remanent_na_31_12_przy_zakonczeniu_w_roku_odmawia_i_nie_blokuje_spisu(
    tmp_path, conn: sqlite3.Connection, kontekst
):
    """Zakończenie 30.09.2027: remanent roczny na 31.12 bez stawek nie zastępuje spisu na 30.09 (art. 14 ust. 5
    ustawy o VAT). Przed tą poprawką zapisywał się i blokował spis na 30.09 jako drugi remanent końcowy roku.
    Po odmowie spis na 30.09 z towarem 4 000 zł przy 23 %: VAT 920 zł (ręcznie: 4 000 × 23 %)."""
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)

    with pytest.raises(ValueError, match="nie zastępuje spisu"):
        uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst,
            rok=2027,
            data_spisu=date(2027, 12, 31),
            wartosc=Decimal("4000"),
            pozycje=[kpir_model.PozycjaRemanentu("Towar", Decimal("1"), "szt", Decimal("4000"), "remanent")],
        )
    assert not kpir_model.czy_remanent_istnieje(conn, 2027, "koncowy")

    wynik = uslugi_zakonczenie.zapisz_spis_zakonczenia(
        cfg,
        conn,
        ("Towar:1:szt:4000:23:oba",),
        kontekst=kontekst,
        spis_pusty=False,
    )
    assert wynik.dzien == KONIEC
    assert wynik.podatek_vat == Decimal("920")


def test_spolka_cywilna_zapisuje_spis_na_dzien_zakonczenia(tmp_path, conn: sqlite3.Connection, kontekst):
    """Spółka cywilna rozwiązana 30.09.2027 sporządza spis z natury na ten dzień (art. 14 ust. 1 pkt 1 i ust. 5
    ustawy o VAT; obowiązek spisu przy likwidacji działalności z § 20 ust. 1 rozporządzenia DU/2025/1299). Odmowa „sp_cywilna nie płaci podatku dochodowego”
    blokowała tę drogę. Ręcznie: towar 1 000 zł przy 23 % (oba) daje VAT 230 zł; narzędzie 300 zł bez VAT
    (remanent) wchodzi do remanentu, nie do podatku. Remanent 1 000 + 300 = 1 300 zł."""
    cfg = _cfg(tmp_path, zakonczenie=KONIEC, forma="sp_cywilna")
    _zapisz_poczatkowy(conn)
    _zamknij_miesiace_do_zakonczenia(conn)

    wynik = uslugi_zakonczenie.zapisz_spis_zakonczenia(
        cfg,
        conn,
        ("Towar:1:szt:1000:23:oba", "Narzedzie:1:szt:300:-:remanent"),
        kontekst=kontekst,
        spis_pusty=False,
    )

    assert wynik.wartosc == Decimal("1300")
    assert wynik.podatek_vat == Decimal("230")
    wiersz = conn.execute("SELECT wartosc, data FROM remanent WHERE rok = 2027 AND typ = 'koncowy'").fetchone()
    assert Decimal(wiersz[0]) == Decimal("1300")
    assert wiersz[1] == "2027-09-30"


def test_spis_zakonczenia_na_31_12_zapisuje_remanent_i_vat(tmp_path, conn: sqlite3.Connection, kontekst):
    """Ta sama data, co w odmowie wyżej, idzie drogą spisu zakończenia: towar 4 000 zł z VAT 23 % daje 920 zł."""
    cfg = _cfg(tmp_path, zakonczenie=date(2027, 12, 31))
    _zapisz_poczatkowy(conn)
    for miesiac in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"2027-{miesiac:02d}")

    wynik = uslugi_zakonczenie.zapisz_spis_zakonczenia(
        cfg,
        conn,
        ("Towar:1:szt:4000:23:oba",),
        kontekst=kontekst,
        spis_pusty=False,
    )

    assert wynik.dzien == date(2027, 12, 31)
    assert wynik.wartosc == Decimal("4000")
    assert wynik.podatek_vat == Decimal("920")


def test_kpir_remanent_nie_przyjmuje_stawki_vat_w_pozycji():
    """Stawkę VAT i zbiór podaje się tylko w spisie z dnia zakończenia. Pozycja remanentu rocznego ma cztery pola."""
    from eliczydlo.__main__ import _parsuj_pozycje_remanentu

    with pytest.raises(ValueError, match="dzialalnosc spis"):
        _parsuj_pozycje_remanentu(["Towar:1:szt:4000:23"])
    pozycje = _parsuj_pozycje_remanentu(["Towar:1:szt:4000"])
    assert [(p.zbior, p.stawka_vat) for p in pozycje] == [("remanent", None)]


def test_parsowanie_pozycji_remanentu_ma_ten_sam_parser_co_okno():
    """CLI czyta ilość i cenę tak samo jak okno: „12,50” to 12,50, a „1.500” to odmowa (tysiące albo ułamek),
    nie 1,5. Bez poprawki CLI przyjmował „1.500” jako 1,5 zł."""
    from decimal import Decimal

    from eliczydlo.__main__ import _parsuj_pozycje_remanentu

    pozycje = _parsuj_pozycje_remanentu(["Towar:2:szt:12,50"])
    assert (pozycje[0].ilosc, pozycje[0].cena_jednostkowa) == (Decimal("2"), Decimal("12.50"))
    with pytest.raises(ValueError, match="można czytać na dwa sposoby"):
        _parsuj_pozycje_remanentu(["Towar:1:szt:1.500"])


def test_zbior_pozycji_spisu_odmawia_sprzecznej_stawki():
    """Składnik tylko remanentu nie ma VAT (stawka `-`), a składnik spisu VAT musi go mieć. Brak zbioru to odmowa."""
    pozycje = uslugi_zakonczenie.pozycje_spisu_z_wierszy(("Ziemia:2:szt:10:-:remanent",))
    assert pozycje[0].stawka_vat is None
    assert pozycje[0].w_remanencie

    for wiersz in ("Towar:1:szt:10:23:remanent", "Towar:1:szt:10:-:spis_vat", "Towar:1:szt:10:23:inne"):
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_zakonczenie.pozycje_spisu_z_wierszy((wiersz,))
        assert blad.value.kod == "zakonczenie.spis_zbior_albo_stawka"


def test_zakonczenie_2027_zastepuje_vat_z_wnioskiem_ceidg_w_skrzynce(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)

    pozycje = _pozycje_wyrejestrowania(cfg, conn)

    assert len(pozycje) == 1
    assert pozycje[0].tytul == "Wniosek o wykreślenie z CEIDG zamiast VAT-Z"
    assert pozycje[0].termin is None
    assert "--kanal ceidg --rodzaj CEIDG-1" in pozycje[0].naprawa

    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal="ceidg", rodzaj="CEIDG-1", zlozono="2027-10-01"
    )
    assert _pozycje_wyrejestrowania(cfg, conn) == []


def test_zakonczenie_2026_to_pozycja_vat_z_i_znika_po_zlozeniu(tmp_path, conn: sqlite3.Connection, kontekst):
    cfg = _cfg(tmp_path, zakonczenie=date(2026, 12, 31))

    pozycje = _pozycje_wyrejestrowania(cfg, conn)

    assert [p.tytul for p in pozycje] == ["Zgłoszenie zaprzestania VAT-Z"]
    assert pozycje[0].termin is None
    assert "--rodzaj VAT-Z" in pozycje[0].naprawa

    uslugi_zlozenia.odnotuj(conn, kontekst=kontekst, kanal="inny", rodzaj="VAT-Z", zlozono="2027-01-05")
    assert _pozycje_wyrejestrowania(cfg, conn) == []


def test_pit4r_przy_zaprzestaniu_zastepuje_zwykly_termin_w_terminach(tmp_path, conn: sqlite3.Connection, monkeypatch):
    # Zatwierdzona lista z wypłatą w 2027 roku: bez zaprzestania PIT-4R za 2027 idzie na 31.01.2028.
    monkeypatch.setattr(uslugi_skrzynka, "_lata_wyplat_zatwierdzonych", lambda _conn: {2027})
    cfg = _cfg(tmp_path, zakonczenie=KONIEC)

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 9, 1))

    # Art. 38 ust. 1b ustawy o PIT: deklaracja PIT-4R przekazywana do dnia zaprzestania, bez przesunięcia.
    przy_zaprzestaniu = [t for t in terminy if t.opis.startswith("PIT-4R za 2027 r. przy zaprzestaniu")]
    assert [t.data for t in przy_zaprzestaniu] == [KONIEC]
    assert not any(t.opis.startswith("PIT-4R za 2027 r.") and t.data == date(2028, 1, 31) for t in terminy)
    # Kontrola: bez daty zaprzestania ten sam rok ma zwykły termin, więc asercja wyżej nie jest pusta.
    assert [d for d, _ in uslugi_skrzynka._terminy_pit4r(conn)] == [date(2028, 1, 31)]


def test_pit11_przy_zaprzestaniu_zastepuje_zwykly_termin_w_terminach(tmp_path, conn: sqlite3.Connection, monkeypatch):
    # Wypłata zatwierdzona za 2026, zaprzestanie 30.06.2026: PIT-11 za 2026 idzie do urzędu i do podatnika
    # do dnia zaprzestania (art. 42g ust. 2 ustawy o PIT). Zwykłe terminy 31.01.2027 i 28.02.2027 znikają.
    monkeypatch.setattr(uslugi_skrzynka, "_lata_wyplat_zatwierdzonych", lambda _conn: {2026})
    # Wypłata za 2026 wymaga działalności w tym roku, więc start to 1.01.2026, a nie domyślne 14.07.2026.
    cfg = _cfg(tmp_path, zakonczenie=date(2026, 6, 30), rozpoczecie=date(2026, 1, 1))

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2026, 6, 1))

    pit11 = [t for t in terminy if t.opis.startswith("PIT-11 za 2026 r.")]
    assert [t.data for t in pit11] == [date(2026, 6, 30)]
    assert [t.opis for t in pit11][0].startswith("PIT-11 za 2026 r. przy zaprzestaniu")


def test_pit11_przy_zaprzestaniu_tnie_terminy_wedlug_przesunietej_daty(conn: sqlite3.Connection, monkeypatch):
    # Wypłata za 2026. Ustawowe terminy: urząd 31.01.2027 (niedziela, przesunięty na 1.02.2027) i podatnik
    # 28.02.2027 (niedziela, przesunięty na 1.03.2027). Zaprzestanie w piątek 29.01 kończy oba; we wtorek 2.02
    # urząd jeszcze zdążył (1.02 przed zaprzestaniem) i zostaje, a podatnik dostaje dzień zaprzestania.
    monkeypatch.setattr(uslugi_skrzynka, "_lata_wyplat_zatwierdzonych", lambda _conn: {2026})
    zwykle = uslugi_skrzynka._terminy_pit11(conn)
    assert [d for d, _ in zwykle] == [date(2027, 1, 31), date(2027, 2, 28)]

    def przy_pit11(koniec: date) -> list[date]:
        return [
            d
            for d, opis, _polecenie in uslugi_skrzynka._terminy_pit_przy_zaprzestaniu(conn, koniec)
            if opis.startswith("PIT-11 za 2026 r. przy zaprzestaniu")
        ]

    assert uslugi_skrzynka._terminy_pit11(conn, date(2027, 1, 29)) == []
    assert przy_pit11(date(2027, 1, 29)) == [date(2027, 1, 29)]

    assert uslugi_skrzynka._terminy_pit11(conn, date(2027, 2, 2)) == [zwykle[0]]
    assert przy_pit11(date(2027, 2, 2)) == [date(2027, 2, 2)]

    # Zaprzestanie 1.03.2027 jest poza oknem PIT-11 za 2026: żadnego terminu nie rusza.
    assert uslugi_skrzynka._terminy_pit11(conn, date(2027, 3, 1)) == zwykle
    assert przy_pit11(date(2027, 3, 1)) == []


def test_pit11_przy_zaprzestaniu_w_niedziele_nie_przepuszcza_terminu_przesunietego_na_poniedzialek(
    conn: sqlite3.Connection, monkeypatch
):
    # Wypłata za 2025. Termin urzędu 31.01.2026 to sobota, więc przesuwa się na poniedziałek 2.02.2026. Zaprzestanie
    # w niedzielę 1.02.2026 jest przed tym terminem: surowa data 31.01 byłaby przed zaprzestaniem, ale po
    # przesunięciu termin wypada po nim, więc cały obowiązek kończy się w dniu zaprzestania.
    monkeypatch.setattr(uslugi_skrzynka, "_lata_wyplat_zatwierdzonych", lambda _conn: {2025})
    koniec = date(2026, 2, 1)
    assert [d for d, _ in uslugi_skrzynka._terminy_pit11(conn)] == [date(2026, 1, 31), date(2026, 2, 28)]

    assert uslugi_skrzynka._terminy_pit11(conn, koniec) == []
    przy = [
        d
        for d, opis, _polecenie in uslugi_skrzynka._terminy_pit_przy_zaprzestaniu(conn, koniec)
        if opis.startswith("PIT-11 za 2025 r. przy zaprzestaniu")
    ]
    assert przy == [koniec]
