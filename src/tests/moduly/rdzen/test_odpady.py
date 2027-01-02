"""Odpady i BDO rdzenia: ewidencja roku, progi zwolnienia i uproszczenia, sprawozdanie, zakończenie i złożenie.

Wartości oczekiwane są przepisane z opisu kroku N10-2-1 i z przykładów bdo/001 do bdo/020, a nie liczone funkcjami
testowanymi. Zegar testowy to 31.12.2026 23:30 w Warszawie. Przepisy czyta `przepisy.zbior.wczytaj`.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.rdzen import operacje_odpady, usluga_odpady, usluga_zlozenia, usluga_zobowiazania
from eliczydlo.moduly.rdzen.dane_odpady import (
    SprawdzBdo,
    SprawdzZakonczenieBdo,
    WycofajOdpad,
    WynikBdo,
    ZapiszOdpad,
    ZapiszZlozenieBdo,
)
from eliczydlo.moduly.rdzen.operacje_odpady import _zdanie_bdo
from eliczydlo.moduly.rdzen.walidacja_spolki import wymagaj_dnia, wymagaj_kwoty
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno, Okres
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn = baza_testowa(tmp_path / "odpady.sqlite")
    # Firma od 2023 roku, bo reguły BDO liczą się od 2023 i od 2025, a firma domyślna zaczyna się w 2026.
    cechy = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
    firma = Firma(
        id="firma-odpadow",
        nazwa="Firma odpadów",
        okresy=(OkresCech(okno=Okno(od=date(2023, 1, 1), do=None), cechy=cechy),),
    )
    yield replace(kontekst_testowy(conn), przepisy=wczytaj(), firma=firma)
    conn.close()


def _zapisz(k: Kontekst, rok: int, kod: str, masa: str, *, niebezpieczny: bool = False, komunalny: bool = False) -> int:
    return usluga_odpady.zapisz_odpad(k, ZapiszOdpad(rok, kod, niebezpieczny, komunalny, Decimal(masa)))


def _bdo(k: Kontekst, rok: int = 2026, *, transport: bool = False, pozwolenie: bool = False) -> WynikBdo:
    return usluga_odpady.sprawdz_bdo(k, SprawdzBdo(rok, transport, pozwolenie))


# Zdanie wyniku BDO mówi, z jakiego tytułu wpis jest albo nie jest potrzebny, i że opakowań program nie bada.


def test_bdo_zdanie_komunalne_nie_mowi_o_braku_wpisu_w_ogole(k: Kontekst) -> None:
    # Przypadek z recenzji: rok 2026, tylko odpady komunalne, bez transportu i pozwolenia. Sklep z torbami albo
    # wprowadzający opakowania ma wpis z innego tytułu, którego program nie sprawdza.
    _zapisz(k, 2026, "20 03 01", "100", komunalny=True)
    zdanie = _zdanie_bdo(_bdo(k))
    assert "Z tytułu wytwarzania i transportu odpadów wpisu do rejestru BDO nie trzeba." in zdanie
    assert "Program nie sprawdza wpisu z tytułu opakowań, toreb, sprzętu, baterii i pojazdów." in zdanie


def test_bdo_zdanie_przy_wpisie_wymaganym_mowi_z_tytulu_odpadow(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 01 01", "10001")
    assert "Wpis do rejestru BDO z tytułu wytwarzania i transportu odpadów jest wymagany." in _zdanie_bdo(_bdo(k))


# Przykłady bdo/001 do bdo/003: zwolnienie z tabeli i próg 10 000 kg dla kodu 17 01 01.


def test_bdo_001_dziewiec_tysiecy_kg_jest_bez_ewidencji(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 01 01", "9999")
    wynik = _bdo(k)
    assert wynik.ewidencja_wytworcy is False
    assert wynik.wpis_wymagany is False
    assert wynik.sprawozdanie is None
    assert wynik.uproszczona is None


def test_bdo_002_dziesiec_tysiecy_kg_rowno_z_limitem_jest_bez_ewidencji(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 01 01", "10000")
    assert _bdo(k).ewidencja_wytworcy is False


def test_bdo_003_dziesiec_tysiecy_jeden_kg_daje_pelna_ewidencje_i_wpis_lit_e(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 01 01", "10001")
    wynik = _bdo(k)
    assert wynik.ewidencja_wytworcy is True
    assert wynik.uproszczona is False
    assert wynik.wpis_wymagany is True
    assert wynik.sprawozdanie is not None
    # 15.03.2027 to poniedziałek, więc nie ma przesunięcia.
    assert wynik.sprawozdanie.dzien == date(2027, 3, 15)


# Przykłady bdo/004 do bdo/007: asfalt 17 03 02 nie ma zwolnienia, a próg uproszczonej to 5000 kg.


def test_bdo_004_asfalt_jeden_kg_to_uproszczona_ewidencja_i_wpis(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 03 02", "1")
    wynik = _bdo(k)
    assert wynik.ewidencja_wytworcy is True
    assert wynik.uproszczona is True
    assert wynik.wpis_wymagany is True
    assert wynik.sprawozdanie is not None
    assert wynik.sprawozdanie.dzien == date(2027, 3, 15)


def test_bdo_005_asfalt_4999_kg_jest_uproszczona(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 03 02", "4999")
    assert _bdo(k).uproszczona is True


def test_bdo_006_asfalt_5000_kg_rowno_jest_uproszczona(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 03 02", "5000")
    assert _bdo(k).uproszczona is True


def test_bdo_007_asfalt_5001_kg_jest_pelna_ewidencja(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 03 02", "5001")
    assert _bdo(k).uproszczona is False


# Kod 13 02 05 to odpad niebezpieczny, więc próg uproszczonej to 100 kg (art. 71 pkt 1 lit. a).


def test_bdo_008_dziewiecdziesiat_dziewiec_kg_niebezpiecznych_jest_uproszczona(k: Kontekst) -> None:
    _zapisz(k, 2026, "13 02 05", "99", niebezpieczny=True)
    assert _bdo(k).uproszczona is True


def test_bdo_008_sto_kg_niebezpiecznych_rowno_jest_uproszczona(k: Kontekst) -> None:
    _zapisz(k, 2026, "13 02 05", "100", niebezpieczny=True)
    assert _bdo(k).uproszczona is True


def test_bdo_008_sto_jeden_kg_niebezpiecznych_jest_pelna_ewidencja(k: Kontekst) -> None:
    _zapisz(k, 2026, "13 02 05", "101", niebezpieczny=True)
    assert _bdo(k).uproszczona is False


def test_bdo_009_zwolniony_kod_wlicza_sie_do_sumy_progu(k: Kontekst) -> None:
    # 17 01 01 10 000 kg jest zwolnione, ale do sumy art. 71 wchodzi (założenie z opisu). Suma 10 100 kg > 5000 kg.
    _zapisz(k, 2026, "17 01 01", "10000")
    _zapisz(k, 2026, "17 03 02", "100")
    wynik = _bdo(k)
    assert wynik.ewidencja_wytworcy is True
    assert wynik.uproszczona is False


def test_bdo_010_kod_bez_ograniczen_bez_ewidencji_bez_limitu(k: Kontekst) -> None:
    _zapisz(k, 2026, "02 01 03", "50000")
    wynik = _bdo(k)
    assert wynik.ewidencja_wytworcy is False
    assert wynik.wpis_wymagany is False
    assert wynik.sprawozdanie is None
    assert wynik.uproszczona is None


def test_bdo_011_wozi_cudze_bez_wlasnych_mas_daje_wpis_lit_b_i_ewidencje_transportu(k: Kontekst) -> None:
    wynik = _bdo(k, transport=True)
    assert wynik.ewidencja_transportu is True
    assert wynik.ewidencja_wytworcy is False
    assert wynik.uproszczona is True
    assert wynik.wpis_wymagany is True
    assert wynik.obliczenie.ustalenie("wpis_transport").wartosc is True
    assert wynik.sprawozdanie is None


def test_bdo_012_wozi_tylko_wlasne_odpady_bez_wpisu(k: Kontekst) -> None:
    # Art. 51 ust. 2 pkt 4: nie podlegają wpisowi transportujący wytworzone przez siebie odpady.
    _zapisz(k, 2026, "17 01 01", "8000")
    wynik = _bdo(k, transport=False)
    assert wynik.wpis_wymagany is False


def test_bdo_013_pozwolenie_daje_pelna_ewidencje_i_wpis_z_urzedu(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 03 02", "6000")
    wynik = _bdo(k, pozwolenie=True)
    assert wynik.ewidencja_wytworcy is True
    assert wynik.uproszczona is False
    assert wynik.wpis_wymagany is True
    assert wynik.obliczenie.ustalenie("wpis_z_urzedu").wartosc is True
    assert wynik.obliczenie.ustalenie("wpis_na_wniosek").wartosc is False


def test_bdo_014_komunalny_nie_wchodzi_do_ewidencji(k: Kontekst) -> None:
    _zapisz(k, 2026, "20 03 01", "1000", komunalny=True)
    wynik = _bdo(k)
    assert wynik.ewidencja_wytworcy is False
    assert wynik.sprawozdanie is None


def test_bdo_015_sprawozdanie_za_2025_15_marca_2026_niedziela_przechodzi_na_16(k: Kontekst) -> None:
    _zapisz(k, 2025, "17 03 02", "100")
    wynik = _bdo(k, 2025)
    assert wynik.sprawozdanie is not None
    assert wynik.sprawozdanie.dzien_ustawowy == date(2026, 3, 15)
    assert wynik.sprawozdanie.dzien == date(2026, 3, 16)


def test_bdo_017_rok_2024_nie_ma_reguly(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _bdo(k, 2024)
    assert blad.value.kod == "przepisy.brak_reguly"


def test_bdo_018_zakonczenie_z_wpisem_i_sprawozdaniem_ma_terminy_10_plus_14_i_10_plus_7(k: Kontekst) -> None:
    ob = usluga_odpady.sprawdz_zakonczenie_bdo(k, SprawdzZakonczenieBdo(date(2027, 3, 10), True, True))
    wykreslenie = ob.termin("rdzen.termin_wykreslenia_bdo")
    koniec = ob.termin("rdzen.termin_sprawozdania_bdo_koniec")
    assert wykreslenie is not None
    assert wykreslenie.dzien == date(2027, 3, 24)
    assert koniec is not None
    assert koniec.dzien == date(2027, 3, 17)


def test_bdo_019_zakonczenie_bez_wpisu_i_sprawozdania_nie_ma_terminow(k: Kontekst) -> None:
    ob = usluga_odpady.sprawdz_zakonczenie_bdo(k, SprawdzZakonczenieBdo(date(2027, 3, 10), False, False))
    assert ob.termin("rdzen.termin_wykreslenia_bdo") is None
    assert ob.termin("rdzen.termin_sprawozdania_bdo_koniec") is None


def test_bdo_020_wlasne_i_transport_cudzych_nie_daje_uproszczonej(k: Kontekst) -> None:
    # Uproszczona ewidencja transportu przysługuje tylko podmiotowi, który wykonuje wyłącznie usługę transportu.
    # Własne odpady ją wyłączają, więc ewidencja zostaje zwykła, a sprawozdania nie ma, bo wytwórca nie ma ewidencji.
    _zapisz(k, 2026, "17 01 01", "8000")
    wynik = _bdo(k, transport=True)
    assert wynik.ewidencja_wytworcy is False
    assert wynik.ewidencja_transportu is True
    assert wynik.uproszczona is False
    assert wynik.wpis_wymagany is True
    assert wynik.obliczenie.ustalenie("wpis_transport").wartosc is True
    assert wynik.sprawozdanie is None


# Usługa: kody odmów z opisu kroku i przykładów.


def test_kod_bez_spacji_daje_odmowe_bledny_kod_odpadu(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, "170101", "10")
    assert blad.value.kod == "rdzen.bledny_kod_odpadu"


def test_poprawny_kod_w_trzech_parach_przechodzi(k: Kontekst) -> None:
    assert _zapisz(k, 2026, "17 01 01", "10") > 0


def test_masa_zero_daje_odmowe_masa_bledna(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, "17 01 01", "0")
    assert blad.value.kod == "rdzen.masa_bledna"


def test_masa_ujemna_daje_odmowe_masa_bledna(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, "17 01 01", "-1")
    assert blad.value.kod == "rdzen.masa_bledna"


def test_drugi_wpis_tego_samego_kodu_w_roku_daje_odmowe(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 01 01", "10")
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, 2026, "17 01 01", "20")
    assert blad.value.kod == "rdzen.odpad_juz_wpisany"


def test_wycofany_wpis_mozna_dodac_ponownie(k: Kontekst) -> None:
    odpad_id = _zapisz(k, 2026, "17 01 01", "10")
    usluga_odpady.wycofaj_odpad(k, WycofajOdpad(odpad_id, "pomyłka"))
    assert _zapisz(k, 2026, "17 01 01", "20") > odpad_id


def test_wycofanie_nieznanego_wpisu_to_blad_programu(k: Kontekst) -> None:
    with pytest.raises(KeyError):
        usluga_odpady.wycofaj_odpad(k, WycofajOdpad(999, "pomyłka"))


def test_zlozenie_jutro_daje_odmowe_dzien_z_przyszlosci(k: Kontekst) -> None:
    # Zegar testowy to 31.12.2026, więc 1.01.2027 jest jutrem.
    with pytest.raises(Odmowa) as blad:
        usluga_odpady.zapisz_zlozenie_bdo(k, ZapiszZlozenieBdo(2026, date(2027, 1, 1)))
    assert blad.value.kod == "rdzen.dzien_z_przyszlosci"


# Zobowiązania: pozycja za sprawozdanie, załatwiona złożeniem i znów otwarta po cofnięciu.


def test_zobowiazanie_za_marzec_2027_zalatwione_po_zlozeniu_i_po_cofnieciu(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 03 02", "1")
    okres = Okres(date(2027, 3, 1), date(2027, 3, 31))
    przed = usluga_zobowiazania.zobowiazania(k, okres)
    assert len(przed) == 1
    assert przed[0].klucz == "rdzen.bdo_sprawozdanie"
    assert przed[0].nazwa == "Sprawozdanie BDO za 2026"
    assert przed[0].kwota is None
    assert przed[0].termin.dzien == date(2027, 3, 15)
    assert przed[0].zalatwiono is None

    # Złożenie 1.03.2027 wymaga, żeby zegar był już po tym dniu.
    po_terminie = replace(k, zegar=Zegar(datetime(2027, 3, 2, 10, 0, tzinfo=UTC)))
    zlozenie_id = usluga_odpady.zapisz_zlozenie_bdo(po_terminie, ZapiszZlozenieBdo(2026, date(2027, 3, 1)))
    po = usluga_zobowiazania.zobowiazania(po_terminie, okres)
    assert po[0].zalatwiono == date(2027, 3, 1)

    usluga_zlozenia.cofnij_zlozenie(po_terminie, zlozenie_id, "pomyłka")
    assert usluga_zobowiazania.zobowiazania(po_terminie, okres)[0].zalatwiono is None


def test_zobowiazanie_poza_okresem_nie_wchodzi(k: Kontekst) -> None:
    _zapisz(k, 2026, "17 03 02", "1")
    assert usluga_zobowiazania.zobowiazania(k, Okres(date(2027, 4, 1), date(2027, 4, 30))) == ()


# Walidacja spółki: kwota i dzień.


def test_kwota_minus_grosz_i_1_001_to_odmowa_kwota_bledna() -> None:
    for zla in (Decimal("-0.01"), Decimal("1.001")):
        with pytest.raises(Odmowa) as blad:
            wymagaj_kwoty(zla, "kwota")
        assert blad.value.kod == "rdzen.kwota_bledna"


def test_kwota_zero_i_jeden_zero_zero_przechodzi() -> None:
    wymagaj_kwoty(Decimal("0"), "kwota")
    wymagaj_kwoty(Decimal("1.00"), "kwota")


def test_wymagaj_dnia_nie_przepuszcza_jutra(k: Kontekst) -> None:
    wymagaj_dnia(k, date(2026, 12, 31), "dzien")
    with pytest.raises(Odmowa) as blad:
        wymagaj_dnia(k, date(2027, 1, 1), "dzien")
    assert blad.value.kod == "rdzen.dzien_z_przyszlosci"


# Operacje.


def test_operacje_maja_klucze_z_opisu_kroku() -> None:
    klucze = {operacja.klucz for operacja in operacje_odpady.OPERACJE_ODPADOW}
    assert klucze == {
        "rdzen.odpad_zapisz",
        "rdzen.odpad_wycofaj",
        "rdzen.bdo_sprawdz",
        "rdzen.bdo_zlozone",
        "rdzen.bdo_zakonczenie",
    }

