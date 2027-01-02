"""Reguły obowiązków rdzenia: przykłady N10-2-2 dla środowiska, gotówki, PKD i pełnomocnictwa.

Oczekiwane wartości są przepisane z przykładów planu, a nie z kodu. Dane są fikcyjne.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import usluga_obowiazki
from eliczydlo.moduly.rdzen.operacje_obowiazki import _zdanie_gotowki
from eliczydlo.moduly.rdzen.dane_obowiazki import (
    Adresat,
    Kierunek,
    OplataRodzaju,
    Pelnomocnictwo,
    RodzajKorzystania,
    SprawdzGotowke,
    SprawdzPelnomocnictwo,
    SprawdzPkd,
    SprawdzSrodowisko,
)
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, firma_testowa, kontekst_testowy
from tests.moduly.obowiazki_przepisy import PrzepisyObowiazkow

GAZY = RodzajKorzystania.GAZY_I_PYLY
ODPADY = RodzajKorzystania.SKLADOWANIE_ODPADOW
ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.KPIR,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.ZWOLNIONY,
)


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "obowiazki.sqlite")
    yield replace(kontekst_testowy(conn), przepisy=PrzepisyObowiazkow())
    conn.close()


def _z_cechami(k: Kontekst, cechy: Cechy, od: date) -> Kontekst:
    """Firma, która od dnia `od` ma podane cechy. Przykłady z 2025 roku potrzebują cech z tego roku."""
    return replace(k, firma=replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=od, do=None), cechy=cechy),)))


def _oplata(rodzaj: RodzajKorzystania, kwota: str) -> OplataRodzaju:
    return OplataRodzaju(rodzaj=rodzaj, kwota=Decimal(kwota))


def _srodowisko(k: Kontekst, rok: int, *oplaty: OplataRodzaju, prog: str | None = None) -> Obliczenie:
    return usluga_obowiazki.sprawdz_srodowisko(
        k,
        SprawdzSrodowisko(rok=rok, oplaty=oplaty, prog_uchwaly=None if prog is None else Decimal(prog)),
    )


def _gotowka(k: Kontekst, dzien: date, kwota: str, kurs: str, *, za_towar: bool = True) -> Obliczenie:
    return usluga_obowiazki.sprawdz_gotowke(
        k,
        SprawdzGotowke(
            dzien=dzien,
            kierunek=Kierunek.PRZYJETA,
            kwota=Decimal(kwota),
            kurs=Decimal(kurs),
            za_towar=za_towar,
        ),
    )


def _pkd(k: Kontekst, dzien: date, zmiana: date | None = None) -> Obliczenie:
    return usluga_obowiazki.sprawdz_pkd(k, SprawdzPkd(dzien=dzien, zmiana_wpisu=zmiana))


def _pelnomocnictwo(
    k: Kontekst,
    dzien: date,
    rodzaj: Pelnomocnictwo,
    adresat: Adresat = Adresat.URZAD_ALBO_SAD,
    *,
    stosunki: int = 1,
    bliska_osoba: bool = False,
    ubezpieczenia: bool = False,
) -> Obliczenie:
    return usluga_obowiazki.sprawdz_oplate_pelnomocnictwa(
        k,
        SprawdzPelnomocnictwo(
            dzien=dzien,
            rodzaj=rodzaj,
            adresat=adresat,
            bliska_osoba=bliska_osoba,
            ubezpieczenia=ubezpieczenia,
            stosunki=stosunki,
        ),
    )


# Środowisko: każdy przykład srodowisko/001 do 009 z opisu N10-2-2.


def test_srodowisko_001_prog_rowny_ma_zero_i_wykaz_do_31_marca(k: Kontekst) -> None:
    # 800 ≤ 800, więc 0 zł. Wykaz tak, bo 800 > 100. Termin 31.03.2027.
    o = _srodowisko(k, 2026, _oplata(GAZY, "800.00"))
    assert o.kwota("do_zaplaty").wartosc == Decimal("0")
    assert o.ustalenie("bez_wykazu").wartosc is False
    termin = o.termin("rdzen.termin_oplaty_srodowiskowej")
    assert termin is not None
    assert termin.dzien == date(2027, 3, 31)


def test_srodowisko_002_ponad_prog_jest_cala_kwota(k: Kontekst) -> None:
    o = _srodowisko(k, 2026, _oplata(GAZY, "800.01"))
    assert o.kwota("do_zaplaty").wartosc == Decimal("800.01")
    termin = o.termin("rdzen.termin_oplaty_srodowiskowej")
    assert termin is not None
    assert termin.dzien == date(2027, 3, 31)


def test_srodowisko_003_ponizej_progu_zero_i_wykaz_tak(k: Kontekst) -> None:
    o = _srodowisko(k, 2026, _oplata(GAZY, "799.99"))
    assert o.kwota("do_zaplaty").wartosc == Decimal("0")
    assert o.ustalenie("bez_wykazu").wartosc is False


def test_srodowisko_004_rodzaje_ponizej_wykazu_bez_wykazu_i_bez_terminu(k: Kontekst) -> None:
    # Gazy 100,00 i odpady 100,00: każdy rodzaj mieści się w progu wykazu, więc wykazu nie ma i terminu też.
    o = _srodowisko(k, 2026, _oplata(GAZY, "100.00"), _oplata(ODPADY, "100.00"))
    assert o.kwota("do_zaplaty").wartosc == Decimal("0")
    assert o.ustalenie("bez_wykazu").wartosc is True
    assert o.termin("rdzen.termin_oplaty_srodowiskowej") is None


def test_srodowisko_004_gazy_99_99_bez_wykazu_i_bez_terminu(k: Kontekst) -> None:
    o = _srodowisko(k, 2026, _oplata(GAZY, "99.99"))
    assert o.kwota("do_zaplaty").wartosc == Decimal("0")
    assert o.ustalenie("bez_wykazu").wartosc is True
    assert o.termin("rdzen.termin_oplaty_srodowiskowej") is None


def test_srodowisko_005_wykaz_od_granicy_100_01(k: Kontekst) -> None:
    o = _srodowisko(k, 2026, _oplata(GAZY, "100.01"))
    assert o.kwota("do_zaplaty").wartosc == Decimal("0")
    assert o.ustalenie("bez_wykazu").wartosc is False


def test_srodowisko_006_progi_sa_osobne_dla_kazdego_rodzaju(k: Kontekst) -> None:
    # Gazy 900 przekraczają próg 800 i płacą się. Odpady 700 są poniżej i nic nie płacą.
    o = _srodowisko(k, 2026, _oplata(GAZY, "900"), _oplata(ODPADY, "700"))
    assert o.kwota("do_zaplaty").wartosc == Decimal("900")


def test_srodowisko_007_podwyzszony_prog_rowny_dozwolonemu_jest_dopuszczalny(k: Kontekst) -> None:
    # 800 × 1,5 = 1200. Uchwała 1200 nie przekracza tego progu, więc 0 zł.
    o = _srodowisko(k, 2026, _oplata(GAZY, "1200"), prog="1200")
    assert o.kwota("do_zaplaty").wartosc == Decimal("0")


def test_srodowisko_007_prog_tuz_ponizej_dozwolonego_jest_dopuszczalny(k: Kontekst) -> None:
    o = _srodowisko(k, 2026, _oplata(GAZY, "1199.99"), prog="1199.99")
    assert o.kwota("do_zaplaty").wartosc == Decimal("0")


def test_srodowisko_008_prog_uchwaly_ponad_dozwolony_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _srodowisko(k, 2026, _oplata(GAZY, "1000"), prog="1200.01")
    assert blad.value.kod == "rdzen.prog_srodowiska_za_wysoki"
    assert blad.value.pole == "prog_uchwaly"


def test_srodowisko_010_prog_uchwaly_ponizej_ustawowego_to_odmowa(k: Kontekst) -> None:
    # Przypadek z recenzji: uchwała z progiem 0 zł przy gazach 500 zł. Sejmik może tylko podnieść próg (art. 289 ust. 2).
    with pytest.raises(Odmowa) as blad:
        _srodowisko(k, 2026, _oplata(GAZY, "500"), prog="0")
    assert blad.value.kod == "rdzen.prog_srodowiska_za_niski"
    assert blad.value.pole == "prog_uchwaly"
    assert _pary(blad.value.przepisy) == (("DU/2001/627", "art. 289 ust. 2"),)


def test_srodowisko_010_prog_rowny_ustawowemu_jest_dopuszczalny(k: Kontekst) -> None:
    o = _srodowisko(k, 2026, _oplata(GAZY, "800"), prog="800")
    assert o.kwota("do_zaplaty").wartosc == Decimal("0")


def test_srodowisko_011_bez_uchwaly_500_zl_daje_zero_i_wykaz(k: Kontekst) -> None:
    # Ta sama kwota bez uchwały: próg ustawowy 800 zł, więc 0 zł, ale wykaz tak, bo 500 zł jest ponad 100 zł.
    o = _srodowisko(k, 2026, _oplata(GAZY, "500"))
    assert o.kwota("do_zaplaty").wartosc == Decimal("0")
    assert o.ustalenie("bez_wykazu").wartosc is False
    termin = o.termin("rdzen.termin_oplaty_srodowiskowej")
    assert termin is not None
    assert termin.dzien == date(2027, 3, 31)


def test_srodowisko_009_spolka_cywilna_2025_do_31_marca_2026(k: Kontekst) -> None:
    kontekst = _z_cechami(k, SPOLKA_CYWILNA, date(2025, 1, 1))
    o = _srodowisko(kontekst, 2025, _oplata(GAZY, "1000"))
    assert o.kwota("do_zaplaty").wartosc == Decimal("1000")
    termin = o.termin("rdzen.termin_oplaty_srodowiskowej")
    assert termin is not None
    assert termin.dzien == date(2026, 3, 31)


def test_srodowisko_powtorzony_rodzaj_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _srodowisko(k, 2026, _oplata(GAZY, "100"), _oplata(GAZY, "200"))
    assert blad.value.kod == "rdzen.srodowisko_rodzaj_powtorzony"


# Gotówka: każdy przykład gotowka/001 do 005 z opisu N10-2-2.


def test_gotowka_001_ponizej_10000_euro_nie_zgłasza(k: Kontekst) -> None:
    # 42 499,99 zł przy kursie 4,2500 to 9999,99… euro, czyli poniżej progu.
    o = _gotowka(k, date(2026, 6, 1), "42499.99", "4.2500")
    assert o.ustalenie("instytucja_obowiazana").wartosc is False


def test_gotowka_002_rowno_10000_euro_zgłasza_bo_prog_jest_wlaczny(k: Kontekst) -> None:
    o = _gotowka(k, date(2026, 6, 1), "42500.00", "4.2500")
    assert o.ustalenie("instytucja_obowiazana").wartosc is True


def test_gotowka_003_powyzej_progu_zgłasza(k: Kontekst) -> None:
    o = _gotowka(k, date(2026, 6, 1), "42500.01", "4.2500")
    assert o.ustalenie("instytucja_obowiazana").wartosc is True


def test_gotowka_zdanie_przy_50_000_zl_mowi_o_instytucji_a_nie_o_zgloszeniu(k: Kontekst) -> None:
    # Przypadek z recenzji: 50 000 zł przy kursie 4,25 to 11 764,71 euro. Firma jest instytucją obowiązaną,
    # a do GIIF zgłasza się dopiero wpłatę albo wypłatę ponad 15 000 euro.
    o = _gotowka(k, date(2026, 6, 1), "50000", "4.25")
    zdanie = _zdanie_gotowki(o)
    assert zdanie == (
        "Firma jest instytucją obowiązaną przy tej płatności i stosuje środki bezpieczeństwa finansowego. "
        "Zgłoszenie do GIIF dotyczy wpłaty albo wypłaty ponad 15 000 euro i trzeba je złożyć w ciągu 7 dni."
    )
    assert o.ustalenie("instytucja_obowiazana").opis == (
        "Próg jest włączny: od kwoty równej progowi firma jest instytucją obowiązaną i stosuje środki bezpieczeństwa finansowego."
    )


def test_gotowka_004_platnosc_za_usluge_nie_zgłasza_nawet_powyzej_progu(k: Kontekst) -> None:
    o = _gotowka(k, date(2026, 6, 1), "100000", "4.2500", za_towar=False)
    assert o.ustalenie("instytucja_obowiazana").wartosc is False


def test_gotowka_005_zmiana_prawa_w_2025_zgłasza_po_przeliczeniu(k: Kontekst) -> None:
    # 50 000 zł przy kursie 4,2500 to 11 764,70… euro, czyli powyżej progu. Dzień z 2025 roku.
    kontekst = _z_cechami(k, ZOO, date(2025, 1, 1))
    o = _gotowka(kontekst, date(2025, 1, 10), "50000", "4.2500")
    assert o.ustalenie("instytucja_obowiazana").wartosc is True


# PKD 2007: każdy przykład pkd/001 do 005 z opisu N10-2-2.


def test_pkd_001_jdg_bez_zmiany_wpisu_wolno_do_konca_2026(k: Kontekst) -> None:
    o = _pkd(k, date(2026, 12, 31))
    assert o.ustalenie("wolno").wartosc is True


def test_pkd_002_jdg_od_1_stycznia_2027_nie_wolno(k: Kontekst) -> None:
    # Okres przejściowy kończy się 31.12.2026, więc od 1.01.2027 kodu PKD 2007 już nie wolno.
    o = _pkd(k, date(2027, 1, 1))
    assert o.ustalenie("wolno").wartosc is False


@pytest.mark.parametrize(
    ("dzien", "oczekiwane"),
    [(date(2026, 5, 9), True), (date(2026, 5, 10), True), (date(2026, 5, 11), False)],
    ids=["dzien_przed_zmiana", "dzien_zmiany", "dzien_po_zmianie"],
)
def test_pkd_003_jdg_zmiana_wpisu_10_05_2026(k: Kontekst, dzien: date, oczekiwane: bool) -> None:
    o = _pkd(k, dzien, zmiana=date(2026, 5, 10))
    assert o.ustalenie("wolno").wartosc is oczekiwane


@pytest.mark.parametrize(
    ("dzien", "oczekiwane"),
    [(date(2026, 5, 9), True), (date(2026, 5, 10), False), (date(2026, 5, 11), False)],
    ids=["dzien_przed_wnioskiem", "dzien_wniosku", "dzien_po_wniosku"],
)
def test_pkd_004_spolka_z_oo_wniosek_10_05_2026(k: Kontekst, dzien: date, oczekiwane: bool) -> None:
    kontekst = _z_cechami(k, ZOO, date(2026, 1, 1))
    o = _pkd(kontekst, dzien, zmiana=date(2026, 5, 10))
    assert o.ustalenie("wolno").wartosc is oczekiwane


def test_pkd_005_spolka_cywilna_1_01_2025_bez_wniosku_wolno(k: Kontekst) -> None:
    kontekst = _z_cechami(k, SPOLKA_CYWILNA, date(2025, 1, 1))
    o = _pkd(kontekst, date(2025, 1, 1))
    assert o.ustalenie("wolno").wartosc is True


# Opłata za pełnomocnictwo: każdy przykład pelnomocnictwo/001 do 008 z opisu N10-2-2.


def test_pelnomocnictwo_001_deklaracje_elektroniczne_sa_bez_oplaty(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.DEKLARACJE_ELEKTRONICZNE)
    assert o.kwota("oplata").wartosc == Decimal("0")


def test_pelnomocnictwo_002_szczegolne_do_urzedu_17_zl_platne_15_01_2027(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.INNE)
    assert o.kwota("oplata").wartosc == Decimal("17")
    assert o.ustalenie("termin_zaplaty").wartosc == date(2027, 1, 15)


def test_pelnomocnictwo_003_ogolne_podatkowe_sa_bez_oplaty(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.OGOLNE_PODATKOWE)
    assert o.kwota("oplata").wartosc == Decimal("0")


def test_pelnomocnictwo_004_dla_brata_jest_bez_oplaty(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.INNE, bliska_osoba=True)
    assert o.kwota("oplata").wartosc == Decimal("0")


def test_pelnomocnictwo_005_sprawa_ubezpieczen_spolecznych_jest_bez_oplaty(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.INNE, ubezpieczenia=True)
    assert o.kwota("oplata").wartosc == Decimal("0")


def test_pelnomocnictwo_006_dla_kontrahenta_jest_bez_oplaty(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.INNE, Adresat.KSEF_LUB_KONTRAHENT)
    assert o.kwota("oplata").wartosc == Decimal("0")


def test_pelnomocnictwo_007_dwa_stosunki_daja_34_zl(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.INNE, stosunki=2)
    assert o.kwota("oplata").wartosc == Decimal("34")


def test_pelnomocnictwo_008_zero_stosunkow_to_odmowa(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.INNE, stosunki=0)
    assert blad.value.kod == "rdzen.brak_pelnomocnika"
    assert blad.value.pole == "stosunki"
    assert _pary(blad.value.przepisy) == (("DU/2006/1635", "zał. 1 cz. IV"),)


def _pary(przepisy: tuple[Podstawa, ...]) -> tuple[tuple[str, str], ...]:
    return tuple((p.eli, p.jednostka) for p in przepisy)


# Ślad podstaw: każde ustalenie i kwota cytuje przepis, z którego wynika.

ART_1_PKT_2 = ("DU/2006/1635", "art. 1 ust. 1 pkt 2")


def test_gotowka_przeliczenie_na_euro_cytuje_art_5(k: Kontekst) -> None:
    o = _gotowka(k, date(2026, 6, 1), "42499.99", "4.2500")
    assert _pary(o.kwota("kwota_euro").przepisy) == (("DU/2018/723", "art. 5"),)


def test_pelnomocnictwo_002_platna_i_termin_cytuja_zakres_i_art_6(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.INNE)
    assert _pary(o.ustalenie("platna").przepisy) == (ART_1_PKT_2,)
    assert _pary(o.ustalenie("termin_zaplaty").przepisy) == (
        ("DU/2006/1635", "art. 6 ust. 1 pkt 4"),
        ("DU/2006/1635", "art. 6 ust. 2"),
    )


def test_pelnomocnictwo_001_zwolnienie_deklaracje_cytuje_pkt_5_i_nie_ma_terminu(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.DEKLARACJE_ELEKTRONICZNE)
    assert o.ustalenie("platna").wartosc is False
    assert _pary(o.ustalenie("platna").przepisy) == (ART_1_PKT_2, ("DU/2006/1635", "zał. 1 cz. IV pkt 5"))
    with pytest.raises(KeyError):
        o.ustalenie("termin_zaplaty")


def test_pelnomocnictwo_003_zwolnienie_ogolne_cytuje_pkt_6(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.OGOLNE_PODATKOWE)
    assert _pary(o.ustalenie("platna").przepisy) == (ART_1_PKT_2, ("DU/2006/1635", "zał. 1 cz. IV pkt 6"))


def test_pelnomocnictwo_004_zwolnienie_bliska_osoba_cytuje_pkt_3(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.INNE, bliska_osoba=True)
    assert _pary(o.ustalenie("platna").przepisy) == (ART_1_PKT_2, ("DU/2006/1635", "zał. 1 cz. IV"))


def test_pelnomocnictwo_005_zwolnienie_ubezpieczenia_cytuje_lit_b(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.INNE, ubezpieczenia=True)
    assert _pary(o.ustalenie("platna").przepisy) == (ART_1_PKT_2, ("DU/2006/1635", "art. 2 ust. 1 pkt 1 lit. b"))


def test_pelnomocnictwo_006_poza_urzedem_cytuje_tylko_zakres(k: Kontekst) -> None:
    o = _pelnomocnictwo(k, date(2027, 1, 15), Pelnomocnictwo.INNE, Adresat.KSEF_LUB_KONTRAHENT)
    assert _pary(o.ustalenie("platna").przepisy) == (ART_1_PKT_2,)
