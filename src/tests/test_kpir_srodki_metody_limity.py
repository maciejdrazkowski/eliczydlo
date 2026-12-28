"""Testy metod amortyzacji i limitów samochodu (art. 22i, 22j, 22k, 23 ust. 1 pkt 4,
46, 46a, 47, 47a ustawy o PIT): Wykaz stawek przez KŚT, odmowa przy samochodzie bez
kategorii, plan degresywny i jednorazowy, koszt samochodu po limicie."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import KpirError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.kpir import kst as kst_slownik
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.podatki import rejestr_regul


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(
        polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    yield polaczenie
    polaczenie.close()


DZIEN = date(2026, 7, 1)


# --- Wykaz stawek przez KŚT ---


def test_wykaz_ma_wiersze_z_podstawa_i_bez_zdublowanych_pozycji():
    wiersze = rejestr_regul.WYKAZ_STAWEK_AMORTYZACYJNYCH
    assert len(wiersze) == 143
    assert len({(w.symbol_kst, w.stawka, w.nazwa) for w in wiersze}) == len(wiersze)
    assert all(w.symbol_kst.isdigit() for w in wiersze)
    assert all(w.podstawa.jednostka == "zał. 1" for w in wiersze)


# C055#3: stawki spisane z tekstu załącznika nr 1 (DU/1991/350, t.j. Dz.U. 2026 poz. 592) dla symboli, których
# przyporządkowanie do stawki w tekście jest jednoznaczne (np. "14 41 Obrabiarki do metali", "20 8 Narzędzia").
# Każdy symbol ma w tabeli jeden wiersz, więc zmiana jego stawki w kodzie wywala test. Reszta tabeli nie jest tu
# sprawdzona: w wyciągu tekstowym załącznika stawki scalone dla wielu symboli nie dają się przypisać bez PDF.
_STAWKI_Z_ZALACZNIKA = {
    "2": Decimal("0.045"),
    "3": Decimal("0.07"),
    "4": Decimal("0.10"),
    "6": Decimal("0.10"),
    "8": Decimal("0.20"),
    "10": Decimal("0.025"),
    "41": Decimal("0.14"),
    "200": Decimal("0.20"),
    "202": Decimal("0.14"),
    "487": Decimal("0.30"),
    "741": Decimal("0.20"),
}


@pytest.mark.parametrize("symbol, stawka", sorted(_STAWKI_Z_ZALACZNIKA.items()))
def test_stawka_wiersza_zgodna_z_zalacznikiem(symbol, stawka):
    wiersze = [w for w in rejestr_regul.WYKAZ_STAWEK_AMORTYZACYJNYCH if w.symbol_kst == symbol]
    assert [w.stawka for w in wiersze] == [stawka]


# C055#3: pełny wykaz z załącznika nr 1 (DU 2026 poz. 592), spisany z tekstu aneksu. Stawki w procentach jak w aneksie,
# każdy symbol to jedna para (symbol, stawka). W aneksie jest 143 pary, tyle samo wierszy ma wykaz.
_ZALACZNIK_1_STAWKI: dict[str, tuple[str, ...]] = {
    "2,5": ("10", "110", "121", "224", "225", "226", "21", "290", "291"),
    "4,5": ("2", "102", "104", "600", "601", "623", "641", "648", "656", "660"),
    "7": (
        "3", "70", "71", "72", "73", "77", "431", "450", "451", "454", "473", "475",
        "506", "507", "548", "583",
    ),
    "10": (
        "4", "6", "56", "103", "109", "010", "211", "221", "512", "513", "514", "520",
        "523", "525", "529", "582", "805", "806",
    ),
    "14": (
        "41", "44", "46", "47", "50", "52", "53", "54", "55", "57", "59", "202", "322", "323",
        "324", "325", "343", "344", "349", "517", "561", "568", "700", "710", "743", "745",
        "746", "747", "76", "770", "773", "780", "781", "803",
    ),
    "18": (
        "51", "58", "61", "79", "449", "461", "469", "472", "479", "481", "482", "484",
        "486", "488", "489", "505", "641", "662", "681", "745", "783", "789",
    ),
    "20": (
        "8", "200", "434", "461", "506", "510", "511", "518", "535", "579", "580", "581",
        "582", "629", "633", "644", "662", "664", "669", "740", "741", "742", "744", "782",
    ),
    "25": ("501", "511", "524", "571", "581", "644", "801", "802", "804"),
    "30": ("487",),
}


def test_caly_wykaz_zgodny_z_zalacznikiem_nr_1():
    oczekiwane = sorted(
        (symbol, Decimal(stawka.replace(",", ".")) / 100)
        for stawka, symbole in _ZALACZNIK_1_STAWKI.items()
        for symbol in symbole
    )
    assert len(oczekiwane) == 143
    faktyczne = sorted(
        (w.symbol_kst, w.stawka) for w in rejestr_regul.WYKAZ_STAWEK_AMORTYZACYJNYCH
    )
    assert faktyczne == oczekiwane


def test_komputer_kst_491_dostaje_30_procent_po_przekodowaniu():
    # 491 w ewidencji to zespoły komputerowe, w Wykazie 2026 pod symbolem 487: 30 %.
    assert kst_slownik.stawka_z_wykazu("491", DZIEN) == Decimal("0.30")
    assert kst_slownik.stawka_z_wykazu("487", DZIEN) == Decimal("0.30")


def test_samochod_osobowy_741_ma_20_procent_i_jest_rozpoznawany():
    assert kst_slownik.stawka_z_wykazu("741", DZIEN) == Decimal("0.20")
    assert kst_slownik.jest_samochod_osobowy("741")
    assert not kst_slownik.jest_samochod_osobowy("491")


def test_symbol_bez_wezszego_wiersza_bierze_stawke_grupy():
    # 101 (budynki przemysłowe) nie ma węższego wiersza: grupa 10 daje 2,5 %.
    assert kst_slownik.stawka_z_wykazu("101", DZIEN) == Decimal("0.025")


@pytest.mark.parametrize(
    ("kst", "stawka_grupy"),
    [
        ("103", "2.5 %"),
        ("102", "2.5 %"),
        ("104", "2.5 %"),
        ("109", "2.5 %"),
        ("110", "2.5 %"),
        ("202", "4.5 %"),
        ("221", "4.5 %"),
    ],
)
def test_wezszy_wiersz_nie_daje_stawki_calemu_rodzajowi(kst, stawka_grupy):
    # Kioski w 103 (10 %) to nie cały rodzaj 103 (budynki handlowo-usługowe): bez stawki wprost
    # program odmawia i podaje obie stawki, nie wybiera jednej.
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_z_wykazu(kst, DZIEN)
    assert blad.value.kod == "kpir.kst_wezszy_wyjatek"
    assert "wiersz węższy" in str(blad.value)
    assert stawka_grupy in str(blad.value)


def test_kiosk_103_bez_stawki_odmawia_a_stawka_grupy_daje_odpis_1250(conn: sqlite3.Connection):
    # Werdykt C055#1: 600 000 zł przy 10 % dawałoby 5 000 zł miesięcznie; przy 2,5 % jest 1 250 zł.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Budynek handlowo-usługowy", "103", date(2026, 7, 15), Decimal("600000")
        )
    assert blad.value.kod == "kpir.kst_wezszy_wyjatek"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0

    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Budynek handlowo-usługowy",
        "103",
        date(2026, 7, 15),
        Decimal("600000"),
        stawka_amortyzacji_roczna=Decimal("0.025"),
        potwierdzam_niemieszkalny=True,
    )
    stawka = conn.execute(
        "SELECT stawka_amortyzacji_roczna FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ).fetchone()[0]
    assert Decimal(stawka) == Decimal("0.025")
    assert srodki_trwale.odpis_miesieczny(Decimal("600000"), Decimal("0.025")) == Decimal("1250")


@pytest.mark.parametrize("kst", ["802", "669", "211", "291", "548", "2", "325", "561", "644"])
def test_wiersz_wezszy_albo_niepewny_nie_daje_stawki_calemu_rodzajowi(kst):
    # Werdykt G-F11-1 (KST-1, KST-2): wiersz węższy oraz wiersz z pewnością „niepewne” nie mogą
    # dać stawki całemu rodzajowi. Przyjęcie bez stawki pyta użytkownika.
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_z_wykazu(kst, DZIEN)
    assert blad.value.kod == "kpir.kst_wezszy_wyjatek"


@pytest.mark.parametrize(("kst", "stawka"), [("101", "0.025"), ("121", "0.025"), ("741", "0.20")])
def test_wiersz_pelny_przypisuje_stawke_bez_pytania(kst, stawka):
    # Symbol bez wiersza węższego ma jedną stawkę w Wykazie: program przypisuje ją sam.
    assert kst_slownik.stawka_z_wykazu(kst, DZIEN) == Decimal(stawka)


@pytest.mark.parametrize(
    ("kst", "stawka_skladnika"),
    [("103", "0.10"), ("103", "0.025"), ("802", "0.25"), ("802", "0.20")],
)
def test_zmiana_na_rok_dla_wezszego_liczy_od_stawki_skladnika(kst, stawka_skladnika):
    # Punkt odniesienia zmiany na rok to stawka zapisana przy składniku, jeśli jest jedną z dwóch
    # stawek Wykazu dla symbolu: wąskiej albo ogólnej.
    punkt = kst_slownik.stawka_do_zmiany_na_rok(kst, Decimal(stawka_skladnika), DZIEN)
    assert punkt == Decimal(stawka_skladnika)


def test_zmiana_na_rok_dla_wezszego_odmawia_stawki_spoza_wykazu():
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_do_zmiany_na_rok("103", Decimal("0.20"), DZIEN)
    assert blad.value.kod == "kpir.kst_wezszy_wyjatek"


def test_zmiana_na_rok_dla_pelnego_symbolu_bierze_stawke_z_wykazu():
    # Pełny symbol nie ma wiersza węższego: punktem jest stawka z Wykazu, nie stawka składnika.
    assert kst_slownik.stawka_do_zmiany_na_rok("101", Decimal("0.20"), DZIEN) == Decimal("0.025")


def test_symbol_z_dwiema_stawkami_jest_odmowa():
    # 745: trolejbusy i ciężarówki elektryczne 14 %, pozostałe elektryczne 18 %.
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_z_wykazu("745", DZIEN)
    assert blad.value.kod == "kpir.kst_niejednoznaczny"


def test_pary_pokrywajace_rodzaj_nie_dopuszczaja_stawki_z_wiersza_nadrzednego():
    # 511: obudowy zmechanizowane 20 % i maszyny górnicze bez obudów 25 % pokrywają cały rodzaj.
    # 18 % z wiersza 51 do 511 nie dociera, więc komunikat i zbiór nie mogą go zawierać.
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_z_wykazu("511", DZIEN)
    assert blad.value.kod == "kpir.kst_niejednoznaczny"
    assert "20 %" in str(blad.value) and "25 %" in str(blad.value)
    assert "18 %" not in str(blad.value)
    with pytest.raises(KpirError) as blad_zmiany:
        kst_slownik.stawka_do_zmiany_na_rok("511", Decimal("0.18"), DZIEN)
    assert blad_zmiany.value.kod == "kpir.kst_niejednoznaczny"
    # Zmiana na rok liczy się od stawki składnika, który ma jedną z dwóch stawek pary (20 % albo 25 %).
    assert kst_slownik.stawka_do_zmiany_na_rok("511", Decimal("0.20"), DZIEN) == Decimal("0.20")
    assert kst_slownik.stawka_do_zmiany_na_rok("511", Decimal("0.25"), DZIEN) == Decimal("0.25")


@pytest.mark.parametrize(("stawka", "oczekiwana"), [("0.14", "0.14"), ("0.18", "0.18")])
def test_symbol_z_dwiema_stawkami_zmiana_na_rok_liczy_od_stawki_skladnika(stawka, oczekiwana):
    # 745: trolejbusy i ciężarówki elektryczne 14 %, pozostałe elektryczne 18 %. Składnik z jedną z
    # tych stawek (wprowadzony wprost) to punkt zmiany na rok; program nie wybiera stawki za niego.
    assert kst_slownik.stawka_do_zmiany_na_rok("745", Decimal(stawka), DZIEN) == Decimal(oczekiwana)


def test_symbol_z_dwiema_stawkami_zmiana_na_rok_odmawia_stawki_spoza_pary():
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_do_zmiany_na_rok("745", Decimal("0.10"), DZIEN)
    assert blad.value.kod == "kpir.kst_niejednoznaczny"

    # 581: wibratory 25 % są węższe; reszta rodzaju to 20 %, a 18 % z wiersza 58 odpada.
    with pytest.raises(KpirError) as blad_581:
        kst_slownik.stawka_z_wykazu("581", DZIEN)
    assert blad_581.value.kod == "kpir.kst_wezszy_wyjatek"
    assert "20 %" in str(blad_581.value) and "18 %" not in str(blad_581.value)
    assert kst_slownik.stawka_do_zmiany_na_rok("581", Decimal("0.20"), DZIEN) == Decimal("0.20")
    assert kst_slownik.stawka_do_zmiany_na_rok("581", Decimal("0.25"), DZIEN) == Decimal("0.25")
    with pytest.raises(KpirError) as blad_581_18:
        kst_slownik.stawka_do_zmiany_na_rok("581", Decimal("0.18"), DZIEN)
    assert blad_581_18.value.kod == "kpir.kst_wezszy_wyjatek"


def test_symbol_pod_wierszem_z_wyjatkami_dostaje_jego_stawke():
    # 470 nie ma własnego wiersza. Rodzaj 47 (14 %) obejmuje go, bo wyjątki 47 mają własne
    # wiersze, a 470 wśród nich nie ma.
    assert kst_slownik.stawka_z_wykazu("470", DZIEN) == Decimal("0.14")
    assert kst_slownik.stawka_do_zmiany_na_rok("470", Decimal("0.14"), DZIEN) == Decimal("0.14")
    # Sam symbol 2, 46 albo 47 to rodzaj z wyjątkami: bez stawki wprost odmowa.
    with pytest.raises(KpirError) as blad_47:
        kst_slownik.stawka_z_wykazu("47", DZIEN)
    assert blad_47.value.kod == "kpir.kst_wezszy_wyjatek"


@pytest.mark.parametrize(("kst", "stawka_wezsza"), [("469", "0.18"), ("475", "0.07"), ("479", "0.18")])
def test_wyjatek_w_czesci_rodzaju_zostaje_w_rodzaju_ogolnym(kst, stawka_wezsza):
    # 469 (chłodnice odmulin), 475 (suszarki z półkami obrotowymi poza komorowymi) i 479 (odbieralnice)
    # są wyłączone z 46 albo 47 tylko w części. Pozostałe aparaty tego symbolu to rodzaj ogólny
    # 46 albo 47: 14 %. Wiersz węższy i rodzaj ogólny to dwie stawki, więc stawkę podaje się wprost.
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_z_wykazu(kst, DZIEN)
    assert blad.value.kod == "kpir.kst_wezszy_wyjatek"
    assert "14 %" in str(blad.value)
    assert "10 %" not in str(blad.value)
    assert kst_slownik.stawka_do_zmiany_na_rok(kst, Decimal("0.14"), DZIEN) == Decimal("0.14")
    assert kst_slownik.stawka_do_zmiany_na_rok(kst, Decimal(stawka_wezsza), DZIEN) == Decimal(stawka_wezsza)
    with pytest.raises(KpirError) as blad_10:
        kst_slownik.stawka_do_zmiany_na_rok(kst, Decimal("0.10"), DZIEN)
    assert blad_10.value.kod == "kpir.kst_wezszy_wyjatek"


def test_wyjatek_w_calosci_dostaje_reszte_z_wiersza_4():
    # 472 (kolumny nitracyjne) jest w całości wyłączony z 47, więc 14 % z 47 do niego nie należy.
    # Reszta to wiersz 4: 10 %. Zbiór dopuszczalny: 18 % (472) i 10 % (4).
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_z_wykazu("472", DZIEN)
    assert blad.value.kod == "kpir.kst_wezszy_wyjatek"
    assert "10 %" in str(blad.value) and "14 %" not in str(blad.value)
    assert kst_slownik.stawka_do_zmiany_na_rok("472", Decimal("0.10"), DZIEN) == Decimal("0.10")
    assert kst_slownik.stawka_do_zmiany_na_rok("472", Decimal("0.18"), DZIEN) == Decimal("0.18")
    with pytest.raises(KpirError) as blad_14:
        kst_slownik.stawka_do_zmiany_na_rok("472", Decimal("0.14"), DZIEN)
    assert blad_14.value.kod == "kpir.kst_wezszy_wyjatek"


@pytest.mark.parametrize(("kst", "stawka"), [("221", "0.045"), ("202", "0.045")])
def test_wiersz_nadrzedny_2_dopuszcza_4_5_procent_w_zmianie_na_rok(kst, stawka):
    # Wykaz wyłącza z 2 tylko ogrody i parki, więc 4,5 % obejmuje 202 i 221 jako punkt zmiany.
    assert kst_slownik.stawka_do_zmiany_na_rok(kst, Decimal(stawka), DZIEN) == Decimal(stawka)


def test_803_wezszy_dopuszcza_20_procent_z_wiersza_8_jako_punkt():
    # Decyzja do potwierdzenia przez właściciela: 803 to wiersz węższy, a 20 % z wiersza 8 jest
    # dla niego dopuszczalnym punktem (ten sam mechanizm co 103 z 2,5 %). Wiersz 803 zostaje węższy.
    assert kst_slownik.stawka_do_zmiany_na_rok("803", Decimal("0.14"), DZIEN) == Decimal("0.14")
    assert kst_slownik.stawka_do_zmiany_na_rok("803", Decimal("0.20"), DZIEN) == Decimal("0.20")
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_do_zmiany_na_rok("803", Decimal("0.10"), DZIEN)
    assert blad.value.kod == "kpir.kst_wezszy_wyjatek"


def test_symbol_bez_stawki_w_wykazie_jest_odmowa():
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_z_wykazu("999", DZIEN)
    assert blad.value.kod == "kpir.kst_bez_stawki"


def test_wiersz_582_ma_pelna_nazwe_z_aktu_z_obiema_progami():
    # Wiersz 582 (10 %) z załącznika nr 1 (poz. 582): pojemniki do bitumu i odśnieżarki. Stara nazwa kończyła się
    # dwukropkiem, więc odmowa dla KŚT 582 nie mówiła, czego wiersz dotyczy. Pełna nazwa ma oba progi: 20 000 l i 120 KM.
    wiersz = next(w for w in rejestr_regul.WYKAZ_STAWEK_AMORTYZACYJNYCH if w.symbol_kst == "582" and w.stawka == Decimal("0.1"))
    assert "20 000 l" in wiersz.nazwa and "120 KM" in wiersz.nazwa
    with pytest.raises(KpirError) as blad:
        kst_slownik.stawka_z_wykazu("582", DZIEN)
    assert blad.value.kod == "kpir.kst_wezszy_wyjatek"
    assert "120 KM" in str(blad.value)


def test_przyjecie_bez_stawki_bierze_stawke_z_wykazu(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Komputer", "491", date(2026, 7, 15), Decimal("5000")
    )
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT stawka_amortyzacji_roczna FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ).fetchone()
    assert Decimal(wiersz["stawka_amortyzacji_roczna"]) == Decimal("0.30")


# --- samochód osobowy: art. 23 ust. 1 pkt 4 (K2.22, K2.24) ---


def test_samochod_200_000_bez_kategorii_nie_dostaje_odpisu(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód", "741", date(2026, 7, 15), Decimal("200000"), Decimal("0.20")
    )
    with pytest.raises(KpirError) as blad:
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    assert blad.value.kod == "kpir.samochod_bez_kategorii"


@pytest.mark.parametrize(
    ("data_przyjecia", "wartosc", "prog_w_odmowie"),
    [
        # Przed 1.01.2026 najniższy limit to lit. c 150 000 zł (art. 30 ustawy z 2.12.2021).
        # 120 000 zł mieści się w limicie bez kategorii: odpis 120 000 × 20 % / 12 = 2 000,00 zł idzie w całości.
        (date(2025, 6, 1), Decimal("120000"), None),
        # 160 000 zł przekracza 150 000 zł, więc odpis wymaga kategorii.
        (date(2025, 6, 1), Decimal("160000"), "150000"),
        # Od 1.01.2026 najniższy limit to 100 000 zł: 120 000 zł już wymaga kategorii.
        (date(2026, 1, 1), Decimal("120000"), "100000"),
    ],
)
def test_samochod_bez_kategorii_prog_zalezy_od_daty_przyjecia(
    conn: sqlite3.Connection, data_przyjecia: date, wartosc: Decimal, prog_w_odmowie: str | None
):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód", "741", data_przyjecia, wartosc, Decimal("0.20")
    )
    if prog_w_odmowie is None:
        wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
        conn.row_factory = sqlite3.Row
        wpis = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
        assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("2000.00")
        return
    with pytest.raises(KpirError) as blad:
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    assert blad.value.kod == "kpir.samochod_bez_kategorii"
    assert f"ponad {prog_w_odmowie} zł" in str(blad.value)


def test_samochod_kategoria_c_ksiegowany_z_limitem(conn: sqlite3.Connection):
    # Ręcznie: odpis miesięczny 200 000 × 20 % / 12 = 3 333,33 zł. Limit lit. c 100 000 zł:
    # udział 100 000 / 200 000 = 0,5; koszt w KPiR 3 333,33 × 0,5 = 1 666,665 → 1 666,67 zł.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Samochód",
        "741",
        date(2026, 7, 15),
        Decimal("200000"),
        Decimal("0.20"),
        kategoria_samochodu="c",
    )
    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT * FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("1666.67")
    assert "limit art. 23 ust. 1 pkt 4" in wpis["kol8_opis"]
    odpis = conn.execute(
        "SELECT kwota FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()
    assert Decimal(odpis["kwota"]) == Decimal("3333.33")


@pytest.mark.parametrize(
    ("data_przyjecia", "koszt_w_kpir"),
    [
        # Przyjęty przed 1.01.2026: lit. c ma dotychczasowe 150 000 zł (art. 30 ustawy z 2.12.2021).
        # Odpis sierpniowy 200 000 × 20 % / 12 = 3 333,33 zł, udział 150 000 / 200 000 = 0,75,
        # koszt 3 333,33 × 0,75 = 2 499,9975 → 2 500,00 zł.
        (date(2025, 12, 31), Decimal("2500.00")),
        # Przyjęty 1.01.2026: 100 000 zł, udział 0,5, koszt 3 333,33 × 0,5 = 1 666,665 → 1 666,67 zł.
        (date(2026, 1, 1), Decimal("1666.67")),
    ],
)
def test_limit_lit_c_zalezy_od_daty_przyjecia_do_ewidencji(
    conn: sqlite3.Connection, data_przyjecia: date, koszt_w_kpir: Decimal
):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Samochód",
        "741",
        data_przyjecia,
        Decimal("200000"),
        Decimal("0.20"),
        kategoria_samochodu="c",
    )
    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    conn.row_factory = sqlite3.Row
    wpis = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == koszt_w_kpir


def test_elektryk_osobowy_pod_kst_745_ma_limit(conn: sqlite3.Connection):
    """300 000 zł, 18 %: odpis 4500,00 zł miesięcznie. Limit lit. a to 225 000 zł, udział 0,75, więc w KPiR
    3375,00 zł. Bez odpowiedzi, czy to samochód osobowy, środek się nie przyjmuje."""

    def przyjmij(kategoria: str | None) -> int:
        return srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Elektryk", "745", date(2026, 7, 15), Decimal("300000"), Decimal("0.18"),
            kategoria_samochodu=kategoria,
        )

    def koszt(srodek_id: int) -> Decimal:
        wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
        return Decimal(conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()[0])

    with pytest.raises(KpirError) as blad:
        przyjmij(None)
    assert blad.value.kod == "kpir.samochod_elektryczny_bez_kategorii"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0
    assert koszt(przyjmij("a")) == Decimal("3375.00")
    assert koszt(przyjmij("nie_osobowy")) == Decimal("4500.00")


def test_samochod_kategoria_tylko_dla_samochodu(conn: sqlite3.Connection):
    with pytest.raises(ValueError):
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Laptop",
            "491",
            date(2026, 7, 15),
            Decimal("12000"),
            Decimal("0.20"),
            kategoria_samochodu="a",
        )


# --- uzupełnienie kategorii w istniejącym wpisie (wpis z 0.1.0 ma kategorię NULL) ---


def _kategoria_w_bazie(conn: sqlite3.Connection, srodek_id: int) -> str | None:
    return conn.execute("SELECT kategoria_samochodu FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0]


def test_wpis_0_1_0_bez_kategorii_dostaje_kategorie_i_odpis_z_limitem(conn: sqlite3.Connection):
    # Ręcznie: 200 000 zł, 20 %, odpis miesięczny 200 000 × 20 % / 12 = 3 333,33 zł. Przyjęty 1.06.2025, więc lit. c
    # ma 150 000 zł: udział 150 000 / 200 000 = 0,75, koszt w KPiR 3 333,33 × 0,75 = 2 499,9975 → 2 500,00 zł.
    # Wpis z 0.1.0 ma kategorię NULL: ewidencja go przyjmuje, a odmowa wychodzi dopiero przy odpisie.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód", "741", date(2025, 6, 1), Decimal("200000"), Decimal("0.20")
    )
    with pytest.raises(KpirError) as blad:
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    assert blad.value.kod == "kpir.samochod_bez_kategorii"
    assert (
        f"srodki-trwale uzupelnij --id {srodek_id} --kategoria-samochodu <a|b|c> --rok-eksportu 2026"
        in str(blad.value)
    )

    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="c")
    assert _kategoria_w_bazie(conn, srodek_id) == "c"
    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()[0]
    assert Decimal(kol15) == Decimal("2500.00")


def test_uzupelnienie_kategorii_zostawia_stan_przed_i_po_w_dzienniku(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód", "741", date(2025, 6, 1), Decimal("200000"), Decimal("0.20")
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="c")
    wpis = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'uzupelnienie_danych_jpk_st'"
    ).fetchone()
    assert '"kategoria_samochodu": null' in wpis[0]
    assert '"kategoria_samochodu": "c"' in wpis[1]


def test_zapisana_inna_kategoria_odmawia_a_ta_sama_przechodzi(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód", "741", date(2025, 6, 1), Decimal("200000"), Decimal("0.20")
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="c")
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="c")
    assert _kategoria_w_bazie(conn, srodek_id) == "c"

    with pytest.raises(KpirError) as blad:
        srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="a")
    assert blad.value.kod == "kpir.kategoria_samochodu_ustalona"
    assert _kategoria_w_bazie(conn, srodek_id) == "c"


@pytest.mark.parametrize(
    ("kst", "wartosc", "stawka", "kategoria_przyjecia", "kategoria", "kod"),
    [
        # Komputer (KŚT 491) to nie samochód, więc kategorii do niego nie dopisuje się.
        ("491", "6000", "0.30", None, "a", "kpir.kategoria_nie_samochod_osobowy"),
        # Litery spoza a–c to odmowa, nie cicha zmiana.
        ("741", "6000", "0.20", None, "d", "kpir.kategoria_nieznana"),
        # „nie_osobowy” to odpowiedź o KŚT 745, nie o samochodzie w ogóle: dla KŚT 741 program odmawia.
        ("741", "6000", "0.20", None, "nie_osobowy", "kpir.kategoria_nie_samochod_osobowy"),
    ],
)
def test_uzupelnienie_kategorii_odmawia_nie_samochodu_i_nieznanej(
    conn: sqlite3.Connection,
    kst: str,
    wartosc: str,
    stawka: str,
    kategoria_przyjecia: str | None,
    kategoria: str,
    kod: str,
):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Składnik", kst, date(2026, 7, 15), Decimal(wartosc), Decimal(stawka),
        kategoria_samochodu=kategoria_przyjecia,
    )
    with pytest.raises(NieprawidloweDaneError) as blad:
        srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu=kategoria)
    assert blad.value.kod == kod
    # Przyjęcie „nie_osobowy” zapisuje NULL, więc po odmowie zostaje NULL, a nie wartość z przyjęcia.
    assert _kategoria_w_bazie(conn, srodek_id) is None


def test_745_nieosobowy_bez_odpisow_dostaje_kategorie(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Ciężarówka elektryczna", "745", date(2026, 7, 15), Decimal("300000"), Decimal("0.14"),
        kategoria_samochodu="nie_osobowy",
    )
    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="a")
    assert _kategoria_w_bazie(conn, srodek_id) == "a"


def test_745_nieosobowy_z_odpisem_nie_dostaje_kategorii(conn: sqlite3.Connection):
    # Ręcznie: 300 000 zł, 14 %: odpis miesięczny 300 000 × 14 % / 12 = 3 500,00 zł. Przyjęty jako nieosobowy, więc
    # odpis poszedł do KPiR w całości. Dopisanie kategorii zmieniłoby jego koszt, a program go nie przelicza.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Ciężarówka elektryczna", "745", date(2026, 7, 15), Decimal("300000"), Decimal("0.14"),
        kategoria_samochodu="nie_osobowy",
    )
    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()[0]
    assert Decimal(kol15) == Decimal("3500.00")

    with pytest.raises(KpirError) as blad:
        srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="a")
    assert blad.value.kod == "kpir.kategoria_po_odpisach_nieosobowego"
    assert _kategoria_w_bazie(conn, srodek_id) is None


# --- odpowiedź o samochód osobowy (kolumna `samochod_osobowy`, migracja 0485) ---


def _przyjmij_745(conn: sqlite3.Connection, kategoria: str | None, wartosc: Decimal = Decimal("300000"), stawka: Decimal = Decimal("0.14")) -> int:
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Elektryk", "745", date(2026, 7, 15), wartosc, stawka, kategoria_samochodu=kategoria,
    )


def _bez_odpowiedzi(conn: sqlite3.Connection, srodek_id: int) -> None:
    """Stan wiersza sprzed odpowiedzi (0.1.0): KŚT 745 bez kategorii i bez odpowiedzi. Przyjęcie tak nie zapisze,
    więc stan ustawia się wprost, tak jak zostawia go migracja bez klucza w dzienniku."""
    conn.execute(
        "UPDATE srodek_trwaly SET kategoria_samochodu = NULL, samochod_osobowy = NULL WHERE id = ?", (srodek_id,)
    )
    conn.commit()


def _ostatni_dziennik_uzupelnienia(conn: sqlite3.Connection) -> dict:
    dane_po = conn.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'uzupelnienie_danych_jpk_st' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    return json.loads(dane_po)


def test_745_bez_odpowiedzi_odmawia_odpisu_przed_zapisem(conn: sqlite3.Connection):
    # Ręcznie: 300 000 zł, stawka 14 %, odpis 300 000 × 14 % / 12 = 3 500,00 zł. Najniższy limit (lit. c po 1.01.2026)
    # to 100 000 zł, więc 300 000 zł jest powyżej. Bez odpowiedzi nie wiadomo, czy limit obowiązuje: odmowa przed zapisem.
    srodek_id = _przyjmij_745(conn, "nie_osobowy")
    _bez_odpowiedzi(conn, srodek_id)

    with pytest.raises(KpirError) as blad:
        srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    assert blad.value.kod == "kpir.samochod_bez_kategorii"
    assert "--kategoria-samochodu <a|b|c|nie_osobowy>" in str(blad.value)
    # Odmowa mówi też, gdzie odpowiedzieć bez CLI: w oknie i na stronie, a nie tylko w poleceniu.
    assert (
        "W oknie: przycisk „Uzupełnij metadane JPK_ST…” na ekranie Środki trwałe. "
        "Na stronie: sekcja „Metadane JPK_ST”, pole o samochód osobowy."
    ) in str(blad.value)
    assert conn.execute(
        "SELECT COUNT(*) FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek_id,)
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ = 'odpis_amortyzacyjny'"
    ).fetchone()[0] == 0


def test_745_bez_odpowiedzi_ponizej_limitu_ksieguje_pelna_kwote(conn: sqlite3.Connection):
    # Ręcznie: 90 000 zł, 14 %: odpis 90 000 × 14 % / 12 = 1 050,00 zł. Poniżej najniższego limitu 100 000 zł każda
    # odpowiedź daje pełny koszt, więc odpis nie czeka na odpowiedź.
    srodek_id = _przyjmij_745(conn, "nie_osobowy", wartosc=Decimal("90000"))
    _bez_odpowiedzi(conn, srodek_id)

    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()[0]
    assert Decimal(kol15) == Decimal("1050.00")


def test_przyjecie_zapisuje_odpowiedz_o_samochodzie_osobowym(conn: sqlite3.Connection):
    osobowy_745 = _przyjmij_745(conn, "a")
    nieosobowy_745 = _przyjmij_745(conn, "nie_osobowy")
    osobowy_741 = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Osobowy", "741", date(2026, 7, 15), Decimal("6000"), Decimal("0.20")
    )
    nie_samochod = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Komputer", "491", date(2026, 7, 15), Decimal("12000"), Decimal("0.30")
    )

    # 741 jest osobowy z samego symbolu; 745 z kategorią też; 745 „nie_osobowy” ma 0; składnik spoza samochodów nie ma odpowiedzi.
    assert dict(conn.execute("SELECT id, samochod_osobowy FROM srodek_trwaly").fetchall()) == {
        osobowy_745: 1, nieosobowy_745: 0, osobowy_741: 1, nie_samochod: None,
    }
    dane_po = json.loads(
        conn.execute(
            "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'przyjecie_srodka_trwalego' AND encja_id = ?",
            (nieosobowy_745,),
        ).fetchone()[0]
    )
    assert dane_po["samochod_osobowy"] == 0


def test_uzupelnienie_nieosobowy_po_odpisach_bez_odpowiedzi(conn: sqlite3.Connection):
    # Odpis za sierpień poszedł w pełnej kwocie, zanim była odpowiedź (3 500,00 zł, patrz wyżej). Odpowiedź
    # „nie_osobowy” ją przyjmuje i jest to poprawny koszt, bo samochodu osobowego nie ma: lista do sprawdzenia
    # w dzienniku jest pusta.
    srodek_id = _przyjmij_745(conn, "nie_osobowy")
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    _bez_odpowiedzi(conn, srodek_id)

    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="nie_osobowy")

    assert tuple(conn.execute(
        "SELECT samochod_osobowy, kategoria_samochodu FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ).fetchone()) == (0, None)
    assert "odpisy_w_pelnej_kwocie" not in _ostatni_dziennik_uzupelnienia(conn)
    # Przy zapisanej odpowiedzi „nieosobowy” kategoria po odpisach nadal odmawia.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="a")
    assert blad.value.kod == "kpir.kategoria_po_odpisach_nieosobowego"


def test_uzupelnienie_osobowy_ponizej_limitu_nie_wymienia_odpisu_na_liste(conn: sqlite3.Connection):
    # Ręcznie: 90 000 zł, 14 %: odpis 90 000 × 14 % / 12 = 1 050,00 zł. Lit. c od 2026 r. to 100 000 zł, więc wartość
    # jest w limicie: odpowiedź „a” nie zmienia kosztu tego odpisu, więc nie idzie na listę do sprawdzenia.
    srodek_id = _przyjmij_745(conn, "nie_osobowy", wartosc=Decimal("90000"))
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    _bez_odpowiedzi(conn, srodek_id)

    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="a")

    assert "odpisy_w_pelnej_kwocie" not in _ostatni_dziennik_uzupelnienia(conn)


def test_uzupelnienie_kategorii_a_liczy_prog_wybranej_kategorii(conn: sqlite3.Connection):
    # Ręcznie: 150 000 zł, 14 %: odpis 150 000 × 14 % / 12 = 1 750,00 zł. Elektryk z odpowiedzią „a” ma limit 225 000 zł,
    # więc 150 000 zł go nie przekracza i odpis nie idzie na listę. Próg lit. c (100 000 zł) nie ma tu znaczenia.
    srodek_id = _przyjmij_745(conn, "nie_osobowy", wartosc=Decimal("150000"))
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    _bez_odpowiedzi(conn, srodek_id)

    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="a")

    assert "odpisy_w_pelnej_kwocie" not in _ostatni_dziennik_uzupelnienia(conn)


def test_uzupelnienie_kategorii_po_odpisach_bez_odpowiedzi_i_ponowna_zmiana(conn: sqlite3.Connection):
    # Ręcznie: 300 000 zł, 18 %: odpis 300 000 × 18 % / 12 = 4 500,00 zł. Lit. a: limit 225 000 zł, udział 0,75,
    # więc odpis za wrzesień w KPiR 4 500 × 0,75 = 3 375,00 zł. Odpis sierpniowy (przed odpowiedzią) zostaje w pełnej kwocie.
    srodek_id = _przyjmij_745(conn, "nie_osobowy", stawka=Decimal("0.18"))
    srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-08")
    _bez_odpowiedzi(conn, srodek_id)

    srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu="a")
    assert tuple(conn.execute(
        "SELECT samochod_osobowy, kategoria_samochodu FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ).fetchone()) == (1, "a")
    assert _ostatni_dziennik_uzupelnienia(conn)["odpisy_w_pelnej_kwocie"] == ["2026-08"]

    wpis_id = srodki_trwale.zaksieguj_odpis(conn, srodek_id, "2026-09")
    kol15 = conn.execute("SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE id = ?", (wpis_id,)).fetchone()[0]
    assert Decimal(kol15) == Decimal("3375.00")

    # Zapisana odpowiedź nie zmienia się ani na „nie_osobowy”, ani na inną kategorię.
    for nowa in ("nie_osobowy", "b"):
        with pytest.raises(KpirError) as blad:
            srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, kategoria_samochodu=nowa)
        assert blad.value.kod == "kpir.kategoria_samochodu_ustalona"
    assert _kategoria_w_bazie(conn, srodek_id) == "a"


def test_koszt_samochodu_udzial_limitu():
    wartosc = Decimal("200000")
    assert srodki_trwale.udzial_limitu_samochodu(wartosc, rejestr_regul.SAMOCHOD_LIMIT_KAT_C, DZIEN) == Decimal("0.5")
    # Wartość równa limitowi: udział 1.
    assert (
        srodki_trwale.udzial_limitu_samochodu(
            Decimal("100000"), rejestr_regul.SAMOCHOD_LIMIT_KAT_C, DZIEN
        )
        == Decimal("1")
    )
    # Lit. a (225 000 zł) dla samochodu 300 000 zł: 225 000 / 300 000 = 0,75.
    assert srodki_trwale.udzial_limitu_samochodu(
        Decimal("300000"), rejestr_regul.SAMOCHOD_LIMIT_KAT_A, DZIEN
    ) == Decimal("0.75")


def test_paliwo_mieszany_75_procent():
    # 1 000 zł paliwa przy użytku mieszanym: 25 % wyłączone (pkt 46a), koszt 750,00 zł.
    assert srodki_trwale.koszt_uzywania_samochodu_mieszany(
        Decimal("1000"), DZIEN, rejestr_regul.SAMOCHOD_UDZIAL_WYLACZONY_46A
    ) == Decimal("750.00")


def test_samochod_poza_majatkiem_20_procent():
    # Pkt 46: koszty używania samochodu niebędącego składnikiem majątku w 20 %.
    assert srodki_trwale.koszt_samochodu_poza_majatkiem(Decimal("1000"), DZIEN) == Decimal("200.00")


def test_ubezpieczenie_samochodu_limit_150_000():
    # Pkt 47: składka 3 000 zł od samochodu 200 000 zł: udział 150 000 / 200 000 = 0,75.
    koszt = srodki_trwale.koszt_samochodu(
        Decimal("3000"), Decimal("200000"), rejestr_regul.SAMOCHOD_LIMIT_UBEZPIECZENIE, DZIEN
    )
    assert koszt == Decimal("2250.00")


def test_samochod_nie_moze_byc_degresywny(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Samochód",
            "741",
            date(2026, 7, 15),
            Decimal("90000"),
            metoda="degresywna",
        )
    assert blad.value.kod == "kpir.metoda_niedozwolona"


# --- metoda degresywna (K2.23) ---


def test_degresywna_pierwszy_rok_dwa_razy_stawka(conn: sqlite3.Connection):
    # Stawka degresywna idzie od stawki z Wykazu (art. 22k ust. 1), dla 491 to 487 po 30 %, a nie 14 %.
    # Ręcznie: 100 000 zł × 30 % × 2,0 = 60 000 zł w pierwszym roku. Przyjęcie w grudniu 2026,
    # pierwszy odpis za styczeń 2027, pełny rok 2027 daje 60 000,00 zł, czyli 5 000,00 zł co miesiąc.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna",
        "491",
        date(2026, 12, 15),
        Decimal("100000"),
        Decimal("0.30"),
        metoda="degresywna",
    )
    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    rok_2027 = [p for p in plan if p.miesiac.startswith("2027-")]
    assert len(rok_2027) == 12
    assert sum((p.kwota for p in rok_2027), Decimal("0")) == Decimal("60000.00")
    assert rok_2027[0].kwota == Decimal("5000.00")
    assert rok_2027[-1].kwota == Decimal("5000.00")


def test_degresywna_plan_sumuje_sie_do_wartosci_poczatkowej(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna",
        "491",
        date(2026, 12, 15),
        Decimal("100000"),
        Decimal("0.30"),
        metoda="degresywna",
    )
    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("100000.00")
    # Ręcznie, stawka z Wykazu dla 487 (KŚT 491) to 30 %, współczynnik 2,0, czyli 60 % od wartości
    # pozostałej. Liniowo to 100 000 × 30 % = 30 000 zł rocznie; gdy degresywna kwota spada poniżej
    # liniowej, odpisy są liniowe do zrównania:
    #   2027: 100 000 × 60 % = 60 000,00
    #   2028: 40 000 × 60 % = 24 000,00 < 30 000, więc liniowo 30 000,00
    #   2029: reszta 100 000 − 60 000 − 30 000 = 10 000,00 (mniej niż rata roczna 30 000)
    oczekiwane = {
        "2027": Decimal("60000.00"),
        "2028": Decimal("30000.00"),
        "2029": Decimal("10000.00"),
    }
    assert sorted({p.miesiac[:4] for p in plan}) == list(oczekiwane)
    for rok, kwota in oczekiwane.items():
        roczne = [p for p in plan if p.miesiac.startswith(f"{rok}-")]
        assert sum((p.kwota for p in roczne), Decimal("0")) == kwota, rok


def test_degresywna_nie_dla_grupy_1(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Budynek",
            "10",
            date(2026, 7, 15),
            Decimal("90000"),
            Decimal("0.025"),
            metoda="degresywna",
        )
    assert blad.value.kod == "kpir.metoda_niedozwolona"


def test_degresywna_przed_2018_odmawia_bez_zapisu(conn: sqlite3.Connection):
    # Współczynnik 2,0 jest w rejestrze od 1.01.2018, a pierwszy odpis za 2017 rok nie ma czym się
    # policzyć. Odmowa idzie przed INSERT-em, bo zapisany wiersz psuł listę wszystkich środków.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Maszyna",
            "491",
            date(2017, 6, 10),
            Decimal("100000"),
            Decimal("0.14"),
            metoda="degresywna",
        )
    assert blad.value.kod == "kpir.degresywna_brak_wspolczynnika"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_degresywna_przyjecie_w_grudniu_2025_liczy_sie_od_roku_2026(conn: sqlite3.Connection):
    # Granica to rok pierwszego odpisu, nie rok przyjęcia: przyjęcie 15.12.2025 daje pierwszy odpis
    # za styczeń 2026. Ręcznie: 100 000 zł × 14 % × 2,0 = 28 000 zł w 2026 roku.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna",
        "491",
        date(2025, 12, 15),
        Decimal("100000"),
        Decimal("0.14"),
        metoda="degresywna",
    )
    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    rok_2026 = [p for p in plan if p.miesiac.startswith("2026-")]
    assert len(rok_2026) == 12
    assert sum((p.kwota for p in rok_2026), Decimal("0")) == Decimal("28000.00")


def test_degresywna_przyjecie_w_2025_przechodzi_i_plan_liczy_od_2025(conn: sqlite3.Connection):
    # Współczynnik 2,0 obowiązuje od 1.01.2018, więc odpis za 2025 rok ma go w rejestrze. Stawka 30 % z Wykazu
    # dla KŚT 491 (pozycja 487). Przed poprawką odmowa `kpir.degresywna_brak_wspolczynnika` przy przyjęciu w 2025.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna",
        "491",
        date(2025, 6, 10),
        Decimal("100000"),
        Decimal("0.30"),
        metoda="degresywna",
    )
    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    assert plan[0].miesiac.startswith("2025-")


def test_wnip_licencja_z_2025_przechodzi_z_okresem_z_rejestru(conn: sqlite3.Connection):
    # Okres odpisów od licencji na program nie krótszy niż 24 miesiące (art. 22m ust. 1 pkt 1), od 1.01.2018.
    # Stawka 0,50 daje 1 / 0,50 = 2 lata, czyli dokładnie minimum. Przed poprawką brak reguły dla 2025 roku.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Licencja",
        "491",
        date(2025, 6, 1),
        Decimal("9000"),
        Decimal("0.50"),
        rodzaj_skladnika="wnip",
        rodzaj_wnip="licencja_program",
    )
    assert srodek_id > 0


def test_okres_wnip_przed_2018_nadal_bez_reguly():
    # Reguła licencji na program startuje 1.01.2018, więc 31.12.2017 zostaje bez odpowiedzi.
    with pytest.raises(PodatkiError) as blad:
        rejestr_regul.wartosc(rejestr_regul.WNIP_OKRES_LICENCJA_PROGRAM, date(2017, 12, 31))
    assert blad.value.kod == "podatki.brak_reguly"


# --- zawieszenie (art. 22c pkt 5) i wykaz na dzień zakończenia (art. 24 ust. 3a) ---


def test_zawieszenie_przesuwa_rate_na_nastepny_miesiac(conn: sqlite3.Connection):
    # Zawieszenie od 15.06.2026 do 31.08.2026: za czerwiec odpis jest, za lipiec i sierpień nie
    # (art. 22c pkt 5: od miesiąca następującego po zawieszeniu). Rata 12 000 zł × 20 % / 12 = 200 zł,
    # 60 rat od lutego 2026 do stycznia 2031. Dwie raty przechodzą na luty i marzec 2031, więc plan
    # kończy się w marcu 2031 i nadal sumuje się do 12 000 zł.
    conn.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa) VALUES ('2026-06-15', '2026-08-31', 'wniosek CEIDG 1/2026')"
    )
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Maszyna", "491", date(2026, 1, 15), Decimal("12000"), Decimal("0.20")
    )
    plan = srodki_trwale.plan_odpisow(conn, srodek_id)
    miesiace = [p.miesiac for p in plan]
    assert "2026-07" not in miesiace
    assert "2026-08" not in miesiace
    assert len(plan) == 60
    assert miesiace[-1] == "2031-03"
    assert sum((p.kwota for p in plan), Decimal("0")) == Decimal("12000")


def test_wykaz_pomija_zbyte_i_podaje_date_nabycia(conn: sqlite3.Connection):
    zbyty = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Samochód sprzedany", "491", date(2026, 1, 5), Decimal("8000"), Decimal("0.20"),
        data_nabycia=date(2025, 11, 28),
    )
    conn.execute(
        "UPDATE srodek_trwaly SET data_zbycia = '2027-03-15', przyczyna_zbycia = 'S' WHERE id = ?",
        (zbyty,),
    )
    komputer = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Komputer", "491", date(2026, 1, 5), Decimal("6000"), Decimal("0.20"),
        data_nabycia=date(2025, 11, 28),
    )
    # Wykaz wymaga wydatków na nabycie (migracja 0309): kupiony za 6 000 zł, bez innych kosztów.
    srodki_trwale.uzupelnij_dane_jpk_st(conn, komputer, wydatki_nabycia=Decimal("6000"))

    wykaz = srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2027, 9, 30))

    assert [(w.nazwa, w.data_nabycia) for w in wykaz] == [("Komputer", date(2025, 11, 28))]


def test_wykaz_odmawia_bez_daty_nabycia(conn: sqlite3.Connection):
    # Data przyjęcia do ewidencji nie jest datą nabycia, więc wykaz nie może jej podać w jej miejsce.
    srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Stary sprzęt", "491", date(2026, 1, 5), Decimal("6000"), Decimal("0.20")
    )
    with pytest.raises(KpirError) as blad:
        srodki_trwale.wykaz_skladnikow_na_dzien(conn, date(2026, 12, 31))
    assert blad.value.kod == "kpir.wykaz_brak_daty_nabycia"
    assert "'Stary sprzęt'" in str(blad.value)


# --- metoda jednorazowa (art. 22k ust. 7 i 12): limit 50 000 euro w złotych po kursie NBP ---

# 50 000 euro × 4,3770 = 218 850 zł, zaokrąglone do 1000 zł: 219 000 zł (art. 22k ust. 12).
KURS_2026 = Decimal("4.3770")


def _jednorazowy(conn: sqlite3.Connection, wartosc: str, *, kurs: Decimal | None = KURS_2026) -> int:
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna",
        "491",
        date(2026, 7, 15),
        Decimal(wartosc),
        metoda="jednorazowa",
        uprawnienie_jednorazowe=True,
        kurs_euro=kurs,
    )


def test_jednorazowy_w_limicie_przyjety(conn: sqlite3.Connection):
    assert _jednorazowy(conn, "100000") > 0


def test_jednorazowy_suma_rowna_limitowi_przyjeta(conn: sqlite3.Connection):
    # 100 000 + 119 000 = 219 000 zł: równo limitu nie przekracza go.
    _jednorazowy(conn, "100000")
    assert _jednorazowy(conn, "119000") > 0


def test_jednorazowy_ponad_limit_odmowa(conn: sqlite3.Connection):
    # 100 000 + 120 000 = 220 000 zł > 219 000 zł.
    _jednorazowy(conn, "100000")
    with pytest.raises(KpirError) as blad:
        _jednorazowy(conn, "120000")
    assert blad.value.kod == "kpir.limit_jednorazowy_przekroczony"


def test_jednorazowy_wartosci_do_10000_nie_wchodza_do_limitu(conn: sqlite3.Connection):
    # Ust. 9: odpisy od wartości do 10 000 zł nie wchodzą do limitu. Po 219 000 zł mieści się jeszcze
    # 10 000 zł, ale 10 001 zł już nie: wtedy cała wartość powyżej progu wchodzi do limitu.
    _jednorazowy(conn, "219000")
    assert _jednorazowy(conn, "10000") > 0
    with pytest.raises(KpirError) as blad:
        _jednorazowy(conn, "10001")
    assert blad.value.kod == "kpir.limit_jednorazowy_przekroczony"


def test_jednorazowy_bez_kursu_odmowa(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        _jednorazowy(conn, "9000", kurs=None)
    assert blad.value.kod == "kpir.limit_euro_brak_kursu"


# --- przy zakupie spoza wykazu i używanym: art. 22j ---


def test_uzywany_stawka_za_wysoka_dla_minimum(conn: sqlite3.Connection):
    # Wartość 20 000 zł, grupa 4: minimum 24 miesiące, więc stawka najwyżej 50 %.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Maszyna używana",
            "491",
            date(2026, 7, 15),
            Decimal("20000"),
            Decimal("0.60"),
            uzywany=True,
        )
    assert blad.value.kod == "kpir.okres_amortyzacji_za_krotki"


def test_uzywany_stawka_dopuszczalna(conn: sqlite3.Connection):
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Maszyna używana",
        "491",
        date(2026, 7, 15),
        Decimal("20000"),
        Decimal("0.50"),
        uzywany=True,
    )
    assert srodek_id > 0


def test_uzywany_budynek_nieobslugiwany(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Budynek", "10", date(2026, 7, 15), Decimal("90000"), Decimal("0.025"), uzywany=True,
            potwierdzam_niemieszkalny=True,
        )
    assert blad.value.kod == "kpir.uzywany_nieobslugiwany"


def test_metoda_nieznana_jest_bledem_wartosci(conn: sqlite3.Connection):
    with pytest.raises(ValueError):
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Maszyna", "491", date(2026, 7, 15), Decimal("9000"), Decimal("0.2"), metoda="kosmiczna"
        )


def test_wnip_bez_stawki_jest_odmowa_a_nie_stawka_z_wykazu(conn: sqlite3.Connection):
    # WNiP nie bierze stawki z Wykazu po KŚT: okresy są w art. 22m, z rodzajem składnika.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Licencja",
            "491",
            date(2026, 7, 15),
            Decimal("9000"),
            rodzaj_skladnika="wnip",
            rodzaj_wnip="pozostale",
        )
    assert blad.value.kod == "kpir.stawka_wnip_wymagana"


# --- WNiP: okresy minimalne z art. 22m ust. 1 (rejestr reguł, z podstawą przy każdej) ---


def test_grunt_nie_przyjmuje_sie_z_odpisami_nawet_ze_stawka(conn: sqlite3.Connection):
    # Art. 22c pkt 1: grunty nie podlegają amortyzacji. Symbol 011 z grupy 0 nie ma pozycji w Wykazie,
    # więc odmowa idzie też przy stawce podanej wprost. Plantacja 010 jest w Wykazie i przyjmuje się.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Działka", "011", date(2026, 7, 15), Decimal("90000"), Decimal("0.10")
        )
    assert blad.value.kod == "kpir.grunt_nieamortyzowany"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0
    assert srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Plantacja wikliny", "010", date(2026, 7, 15), Decimal("9000"), Decimal("0.10")
    ) > 0


def test_karta_liniowej_pokazuje_plan_ze_zmiana_stawki_na_rok(conn: sqlite3.Connection):
    # Ręcznie: 120 000 zł × 20 % / 12 = 2 000 zł miesięcznie; przyjęcie 15.07.2026, pierwszy odpis w sierpniu.
    # 2026 (sierpień–grudzień): 5 × 2 000 = 10 000 zł. Zmiana na rok 2027 to 10 %: 120 000 × 10 % = 12 000 zł
    # za rok, czyli 12 rat po 1 000 zł. Od 2028 wraca stawka bazowa 20 % (zmiana obowiązuje tylko w swoim roku):
    # 120 000 − 10 000 − 12 000 = 98 000 zł, czyli 49 rat po 2 000 zł. Razem 5 + 12 + 49 = 66 rat, ostatnia w styczniu 2032.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Maszyna", "491", date(2026, 7, 15), Decimal("120000"), Decimal("0.20")
    )
    conn.execute(
        "INSERT INTO srodek_stawka_roku (srodek_trwaly_id, rok, stawka) VALUES (?, 2027, '0.10')", (srodek_id,)
    )
    karta = srodki_trwale.karta_skladnika(conn, srodek_id)
    assert karta.okres_amortyzacji_rat == 66
    assert karta.odpis_miesieczny_tekst == "2000.00"
    assert karta.miesiac_ostatniego_odpisu == "2032-01"


def _wnip(conn: sqlite3.Connection, stawka: str, rodzaj: str | None, *, uzywany: bool = False) -> int:
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Wartość niematerialna",
        "491",
        date(2026, 7, 15),
        Decimal("9000"),
        Decimal(stawka),
        rodzaj_skladnika="wnip",
        rodzaj_wnip=rodzaj,
        uzywany=uzywany,
    )


def test_wnip_pozostale_60_miesiecy_przyjete_przy_stawce_20_procent(conn: sqlite3.Connection):
    # Ręcznie: 20 % × 60 miesięcy = 12, czyli okres 5 lat, dokładnie minimum z art. 22m ust. 1 pkt 4.
    assert _wnip(conn, "0.20", "pozostale") > 0


def test_wnip_pozostale_krotszy_okres_odmowa(conn: sqlite3.Connection):
    # Ręcznie: 25 % × 60 = 15 > 12, czyli okres 48 miesięcy, za krotki o 12 miesięcy.
    with pytest.raises(KpirError) as blad:
        _wnip(conn, "0.25", "pozostale")
    assert blad.value.kod == "kpir.okres_amortyzacji_za_krotki"


def test_uzywana_licencja_na_programy_przyjeta_zamiast_odmowy(conn: sqlite3.Connection):
    # Dawniej używana WNiP była odmawiana. Ustawa daje okres 24 miesiące dla licencji na programy
    # (art. 22m ust. 1 pkt 1), a art. 22j dotyczy tylko środków trwałych: 50 % × 24 = 12, dopuszczalne.
    assert _wnip(conn, "0.50", "licencja_program", uzywany=True) > 0


def test_uzywana_licencja_krotszy_okres_odmowa(conn: sqlite3.Connection):
    # Ręcznie: 60 % × 24 = 14,4 > 12, czyli okres poniżej 24 miesięcy.
    with pytest.raises(KpirError) as blad:
        _wnip(conn, "0.60", "licencja_program", uzywany=True)
    assert blad.value.kod == "kpir.okres_amortyzacji_za_krotki"


def test_wnip_bez_rodzaju_odmowa(conn: sqlite3.Connection):
    # Okres z art. 22m zależy od rodzaju, więc bez rodzaju program nie wie, co sprawdzić.
    with pytest.raises(KpirError) as blad:
        _wnip(conn, "0.20", None)
    assert blad.value.kod == "kpir.rodzaj_wnip_wymagany"


def test_jednorazowy_wnip_odmowa_bo_22k_dotyczy_srodkow_trwalych(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Licencja",
            "491",
            date(2026, 7, 15),
            Decimal("9000"),
            metoda="jednorazowa",
            uprawnienie_jednorazowe=True,
            rodzaj_skladnika="wnip",
            rodzaj_wnip="pozostale",
            kurs_euro=KURS_2026,
        )
    assert blad.value.kod == "kpir.metoda_niedozwolona"


def test_rodzaj_wnip_tylko_dla_wnip(conn: sqlite3.Connection):
    with pytest.raises(ValueError):
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Maszyna", "491", date(2026, 7, 15), Decimal("9000"), Decimal("0.2"), rodzaj_wnip="pozostale"
        )


# --- samochód: opłata leasingu, najmu i dzierżawy (art. 23 ust. 1 pkt 47a, ust. 5c i 5e) ---


def test_leasing_kategoria_b_limit_150_000():
    # Ręcznie: samochód 200 000 zł, limit lit. b 150 000 zł, udział 150 000 / 200 000 = 0,75.
    # Spłata wartości 3 000 zł: poza kosztem 3 000 × 0,25 = 750 zł; koszt 4 000 − 750 = 3 250 zł.
    leasing = srodki_trwale.LeasingSamochodu(Decimal("200000"), "b", Decimal("3000"))
    assert srodki_trwale.koszt_leasingu_samochodu(
            Decimal("4000"), leasing, DZIEN, srodki_trwale.KATEGORIE_SAMOCHODU
        ) == Decimal("3250.00")


def test_leasing_kategoria_c_limit_100_000():
    # Ręcznie: udział 100 000 / 200 000 = 0,5; poza kosztem 3 000 × 0,5 = 1 500 zł; koszt 2 500 zł.
    leasing = srodki_trwale.LeasingSamochodu(Decimal("200000"), "c", Decimal("3000"))
    assert srodki_trwale.koszt_leasingu_samochodu(
            Decimal("4000"), leasing, DZIEN, srodki_trwale.KATEGORIE_SAMOCHODU
        ) == Decimal("2500.00")


def test_najem_cala_oplata_pod_limitem():
    # Najem: cała opłata 4 000 zł objęta limitem c; poza kosztem 4 000 × 0,5 = 2 000 zł; koszt 2 000 zł.
    leasing = srodki_trwale.LeasingSamochodu(Decimal("200000"), "c", Decimal("4000"))
    assert srodki_trwale.koszt_leasingu_samochodu(
            Decimal("4000"), leasing, DZIEN, srodki_trwale.KATEGORIE_SAMOCHODU
        ) == Decimal("2000.00")


def test_leasing_samochod_ponizej_limitu_bez_ograniczenia():
    # Samochód 90 000 zł poniżej limitu c (100 000 zł): udział 1, koszt pełny.
    leasing = srodki_trwale.LeasingSamochodu(Decimal("90000"), "c", Decimal("3000"))
    assert srodki_trwale.koszt_leasingu_samochodu(
            Decimal("4000"), leasing, DZIEN, srodki_trwale.KATEGORIE_SAMOCHODU
        ) == Decimal("4000.00")


def test_leasing_elektryczny_kategoria_a_limit_225_000():
    # Pojazd elektryczny: limit 225 000 zł (ust. 5e). Samochód 250 000 zł: udział 225 000 / 250 000 = 0,9;
    # poza kosztem 3 000 × 0,1 = 300 zł; koszt 4 000 − 300 = 3 700 zł.
    leasing = srodki_trwale.LeasingSamochodu(Decimal("250000"), "a", Decimal("3000"))
    assert srodki_trwale.koszt_leasingu_samochodu(
            Decimal("4000"), leasing, DZIEN, srodki_trwale.KATEGORIE_SAMOCHODU
        ) == Decimal("3700.00")


def test_leasing_czesc_wieksza_od_kosztu_odmowa():
    leasing = srodki_trwale.LeasingSamochodu(Decimal("200000"), "b", Decimal("4001"))
    with pytest.raises(ValueError):
        srodki_trwale.koszt_leasingu_samochodu(
            Decimal("4000"), leasing, DZIEN, srodki_trwale.KATEGORIE_SAMOCHODU
        )


def test_leasing_nieznana_kategoria_odmowa():
    leasing = srodki_trwale.LeasingSamochodu(Decimal("200000"), "d", Decimal("3000"))
    with pytest.raises(ValueError):
        srodki_trwale.koszt_leasingu_samochodu(
            Decimal("4000"), leasing, DZIEN, srodki_trwale.KATEGORIE_SAMOCHODU
        )


# --- przyjęcie: stawka, metoda WNiP, grupa 1 KŚT; uzupełnienie rodzaju ---


def _nowy_srodek(
    conn: sqlite3.Connection, kst: str, stawka: str | None, wartosc: str = "12000", **nadpisania
) -> int:
    return srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Składnik",
        kst,
        date(2026, 7, 15),
        Decimal(wartosc),
        None if stawka is None else Decimal(stawka),
        **nadpisania,
    )


def test_wnip_degresywna_jest_odmowa_bo_art_22k_dotyczy_maszyn(conn: sqlite3.Connection):
    # Art. 22k ust. 1 i 7 obejmują maszyny, urządzenia i środki transportu, a WNiP ma tylko
    # odpisy liniowe (art. 22m). Odmowa przychodzi przed zapisem, więc w ewidencji nie ma wiersza.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn,
            "Licencja",
            "491",
            date(2026, 7, 15),
            Decimal("9000"),
            Decimal("0.50"),
            rodzaj_skladnika="wnip",
            rodzaj_wnip="licencja_program",
            metoda="degresywna",
        )
    assert blad.value.kod == "kpir.metoda_niedozwolona"
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_stawka_wprost_wyzsza_niz_wykaz_jest_odmowa(conn: sqlite3.Connection):
    # KŚT 491 to 487 w Wykazie po 30 % (art. 22i ust. 1). Podwyższenie wymaga przypadku z ust. 2,
    # którego przy przyjęciu program nie wybiera. Ręcznie: 200 000 zł × 100 % to cały koszt w 12 miesięcy.
    with pytest.raises(KpirError) as blad:
        _nowy_srodek(conn, "491", "1", wartosc="200000")
    assert blad.value.kod == "kpir.stawka_wyzsza_niz_wykaz"
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_degresywna_od_stawki_spoza_wykazu_jest_odmowa(conn: sqlite3.Connection):
    # Art. 22k ust. 1: odpis degresywny idzie od stawki z Wykazu (487: 30 %), a 14 % do niej nie należy.
    with pytest.raises(KpirError) as blad:
        _nowy_srodek(conn, "491", "0.14", metoda="degresywna")
    assert blad.value.kod == "kpir.degresywna_nie_z_wykazu"
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_budynek_grupy_1_bez_potwierdzenia_niemieszkalnego_jest_odmowa(conn: sqlite3.Connection):
    # Lokal niemieszkalny (KŚT 121) przyjmuje się tylko z potwierdzeniem, że nie jest mieszkalny (art. 22c pkt 2).
    # Ręcznie: 300 000 zł × 2,5 % = 7 500 zł rocznie, to odpis, którego bez potwierdzenia program nie liczy.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Lokal", "121", date(2026, 7, 15), Decimal("300000"), Decimal("0.025")
        )
    assert blad.value.kod == "kpir.budynek_bez_potwierdzenia"
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 0
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn,
        "Lokal",
        "121",
        date(2026, 7, 15),
        Decimal("300000"),
        Decimal("0.025"),
        potwierdzam_niemieszkalny=True,
    )
    wiersz = conn.execute("SELECT stawka_amortyzacji_roczna FROM srodek_trwaly WHERE id = ?", (srodek_id,))
    assert Decimal(wiersz.fetchone()[0]) == Decimal("0.025")


def test_lokal_mieszkalny_122_odmawia_takze_z_potwierdzeniem(conn: sqlite3.Connection):
    # Symbol 122 mówi, że to lokal mieszkalny, więc odmowa idzie z `kst_nieamortyzowany`, a potwierdzenie
    # niemieszkalności tego nie zmienia (art. 22c pkt 2 wyłącza mieszkalne z amortyzacji).
    for potwierdzenie in (False, True):
        with pytest.raises(KpirError) as blad:
            srodki_trwale.przyjmij_srodek_trwaly(
                conn, "Lokal", "122", date(2026, 7, 15), Decimal("300000"), Decimal("0.025"),
                potwierdzam_niemieszkalny=potwierdzenie,
            )
        assert blad.value.kod == "kpir.kst_nieamortyzowany"
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_kst_110_placowka_jest_amortyzowana_a_11x_i_122_nie(conn: sqlite3.Connection):
    # KST 110 (placówka opiekuńczo-wychowawcza, Wykaz 2,5 %) nie jest mieszkalny; 111 i 122 są mieszkalne.
    assert srodki_trwale.kst_nieamortyzowany("110") is False
    assert srodki_trwale.kst_nieamortyzowany("111") is True
    assert srodki_trwale.kst_nieamortyzowany("122") is True


def test_placowka_110_przyjmuje_sie_ze_stawka_25_i_potwierdzeniem(conn: sqlite3.Connection):
    # Ręcznie: 300 000 zł × 2,5 % = 7 500 zł rocznie. Bez potwierdzenia odmowa i zero wierszy.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Placówka", "110", date(2026, 7, 15), Decimal("300000"), Decimal("0.025")
        )
    assert blad.value.kod == "kpir.placowka_bez_potwierdzenia"
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 0

    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Placówka", "110", date(2026, 7, 15), Decimal("300000"), Decimal("0.025"),
        potwierdzam_placowke=True,
    )
    wiersz = conn.execute("SELECT stawka_amortyzacji_roczna FROM srodek_trwaly WHERE id = ?", (srodek_id,))
    assert Decimal(wiersz.fetchone()[0]) == Decimal("0.025")


def test_placowka_110_ze_stawka_innej_niz_wykaz_jest_odmowa(conn: sqlite3.Connection):
    # Stawka 2 % przy potwierdzeniu nie jest stawką z pozycji 110 (2,5 %), więc program nie przyjmuje składnika.
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Placówka", "110", date(2026, 7, 15), Decimal("300000"), Decimal("0.02"),
            potwierdzam_placowke=True,
        )
    assert blad.value.kod == "kpir.placowka_stawka"
    # Komunikat podaje stawkę tak, jak ją przyjmują okno i strona (w procentach), a w wierszu poleceń 0.025.
    assert "Podaj 2,5 % (w wierszu poleceń `--stawka 0.025`)" in str(blad.value)
    assert conn.execute("SELECT count(*) FROM srodek_trwaly").fetchone()[0] == 0


def test_uzupelnienie_nie_ustawia_wnip_bez_przyjecia_z_okresem(conn: sqlite3.Connection):
    # Środek 487 przyjęty bez rodzaju (12 000 zł, 30 % z Wykazu) nie staje się WNiP przez uzupełnienie:
    # tam nie ma okresu z art. 22m ani kontroli metody.
    srodek_id = _nowy_srodek(conn, "487", None)
    with pytest.raises(KpirError) as blad:
        srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, rodzaj_skladnika="wnip")
    assert blad.value.kod == "kpir.wnip_tylko_przy_przyjeciu"
    rodzaj = conn.execute("SELECT rodzaj_skladnika FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0]
    assert rodzaj is None


def test_rodzaj_ustawiony_przy_przyjeciu_sie_nie_zmienia(conn: sqlite3.Connection):
    # WNiP przyjęty z okresem (licencja: stawka 20 %, czyli 60 miesięcy, minimum 24 z art. 22m ust. 1 pkt 1)
    # nie wraca na środek trwały, bo zmiana rodzaju omijałaby ten okres.
    srodek_id = _wnip(conn, "0.20", "licencja_program")
    with pytest.raises(KpirError) as blad:
        srodki_trwale.uzupelnij_dane_jpk_st(conn, srodek_id, rodzaj_skladnika="srodek_trwaly")
    assert blad.value.kod == "kpir.rodzaj_skladnika_ustalony"
    rodzaj = conn.execute("SELECT rodzaj_skladnika FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0]
    assert rodzaj == "wnip"


# --- KŚT 745: kategoria zawsze, stawka obniżona względem pozycji Wykazu ---
#
# 745 ma w Wykazie dwie pozycje: trolejbusy i samochody ciężarowe elektryczne 14 %, pozostałe samochody elektryczne 18 %.
# Osobowy należy do pozycji „pozostałe” (18 %). Bez kategorii program nie wie, której pozycji składnik należy.


def test_745_bez_kategorii_odmawia_takze_przy_stawce_14_procent(conn: sqlite3.Connection):
    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Ciężarówka elektryczna", "745", date(2026, 7, 15), Decimal("300000"), Decimal("0.14"),
        )
    assert blad.value.kod == "kpir.samochod_elektryczny_bez_kategorii"
    assert conn.execute("SELECT COUNT(*) FROM srodek_trwaly").fetchone()[0] == 0

    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Ciężarówka elektryczna", "745", date(2026, 7, 15), Decimal("300000"), Decimal("0.14"),
        kategoria_samochodu="nie_osobowy",
    )
    assert conn.execute("SELECT kategoria_samochodu FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] is None


def test_obnizona_stawka_745_bez_kategorii_porownuje_z_nizsza_pozycja(conn: sqlite3.Connection):
    # Ręcznie: 10 % jest niższe od 14 % i od 18 %, więc to obniżka dla każdej pozycji i przechodzi.
    # 15 % jest niższe od 18 %, ale nie od 14 %: program nie wie, która pozycja, więc odmawia.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Ciężarówka elektryczna", "745", date(2026, 7, 15), Decimal("300000"), Decimal("0.10"),
        kategoria_samochodu="nie_osobowy", rodzaj_stawki="obnizona",
    )
    assert conn.execute("SELECT rodzaj_stawki FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] == "obnizona"

    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Ciężarówka elektryczna", "745", date(2026, 7, 15), Decimal("300000"), Decimal("0.15"),
            kategoria_samochodu="nie_osobowy", rodzaj_stawki="obnizona",
        )
    assert blad.value.kod == "kpir.stawka_nie_obnizona"


def test_obnizona_stawka_745_osobowego_porownuje_z_pozycja_pozostale(conn: sqlite3.Connection):
    # Ręcznie: osobowy ma pozycję 18 %, więc obniżka 16 % przechodzi, a 18 % nie jest obniżką.
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        conn, "Osobowy elektryczny", "745", date(2026, 7, 15), Decimal("300000"), Decimal("0.16"),
        kategoria_samochodu="a", rodzaj_stawki="obnizona",
    )
    assert conn.execute("SELECT stawka_amortyzacji_roczna FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()[0] == "0.16"

    with pytest.raises(KpirError) as blad:
        srodki_trwale.przyjmij_srodek_trwaly(
            conn, "Osobowy elektryczny", "745", date(2026, 7, 15), Decimal("300000"), Decimal("0.18"),
            kategoria_samochodu="a", rodzaj_stawki="obnizona",
        )
    assert blad.value.kod == "kpir.stawka_nie_obnizona"
