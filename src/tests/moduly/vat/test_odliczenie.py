"""Odliczenie VAT: okres odliczenia, korekta zmiany prawa, faktury po utracie i okres korekty zakupu.

Oczekiwane wartości są z przykładów `N04-vat-1z4.przyklady.md`, sekcja N04-1-4, przepisane ręcznie z tabel.
Rachunków nie liczy funkcja testowana.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.vat import usluga
from eliczydlo.moduly.vat.dane import (
    DaneFaktur,
    DaneKorekty,
    DaneKorektyZakupu,
    DaneOdliczenia,
    FakturaPoUtracie,
    Kierunek,
    KierunekZmianyVat,
    RodzajZakupu,
)
from eliczydlo.moduly.vat.podstawy import USTAWA_2023_1598_11, VAT_86_19D
from eliczydlo.moduly.vat.reguly_odliczenie import (
    WYBOR_FAKTURY_DO_KOREKTY,
    WYBOR_KOREKTA_ZMIANY_PRAWA,
    WYBOR_OKRES_KOREKTY_ZAKUPU,
    WYBOR_OKRES_ODLICZENIA,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
CZYNNY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ZWOLNIONY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
N = Kierunek.NABYCIE_PRAWA
U = Kierunek.UTRATA_PRAWA
SRODEK = RodzajZakupu.SRODEK_RUCHOMY
NIERUCHOMOSC = RodzajZakupu.NIERUCHOMOSC
POZOSTALE = RodzajZakupu.POZOSTALE_UZYWANE
TOWAR = RodzajZakupu.TOWAR_LUB_MATERIAL


def _dane(
    kierunek: Kierunek,
    *,
    rodzaj: RodzajZakupu = SRODEK,
    podatek: str = "4600",
    odliczono: bool | None = False,
    wartosc: str | None = "20000",
    rok_oddania: str | None = "2026",
    rok_zmiany: str = "2027",
    proporcja: str | None = None,
    koniec: date | None = None,
    niewykorzystany: bool | None = None,
    jednorazowo: bool = False,
) -> DaneKorekty:
    return DaneKorekty(
        rodzaj=rodzaj,
        kierunek=kierunek,
        podatek=Decimal(podatek),
        odliczono_przed_zmiana=odliczono,
        wartosc_poczatkowa=None if wartosc is None else Decimal(wartosc),
        rok_oddania=None if rok_oddania is None else Decimal(rok_oddania),
        rok_pierwszej_korekty=Decimal(rok_zmiany),
        proporcja_roku_zmiany=None if proporcja is None else Decimal(proporcja),
        koniec_okresu_oddania=koniec,
        niewykorzystany=niewykorzystany,
        jednorazowo=jednorazowo,
    )


def _zmiana(dane: DaneKorekty, dzien: date, cechy: Cechy = CZYNNY) -> Obliczenie:
    return policz(WYBOR_KOREKTA_ZMIANY_PRAWA, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def _odliczenie(
    obowiazek: date,
    otrzymanie: date,
    zaplata: date | None = None,
    *,
    zwiazek: bool = True,
    dozwolone: bool | None = True,
    cechy: Cechy = CZYNNY,
) -> Obliczenie:
    dane = DaneOdliczenia(
        obowiazek_u_sprzedawcy=obowiazek,
        otrzymanie=otrzymanie,
        zaplata_kasowa=zaplata,
        zwiazek_z_opodatkowana=zwiazek,
        odliczenie_dozwolone=dozwolone,
    )
    return policz(WYBOR_OKRES_ODLICZENIA, dane, cechy=cechy, na_dzien=otrzymanie, przepisy=PRZEPISY)


def _korekta_zakupu(dane: DaneKorektyZakupu, cechy: Cechy = CZYNNY) -> Obliczenie:
    return policz(WYBOR_OKRES_KOREKTY_ZAKUPU, dane, cechy=cechy, na_dzien=dane.wystawiono, przepisy=PRZEPISY)


def _zakup(
    kierunek: KierunekZmianyVat,
    *,
    wystawiono: date,
    otrzymano: date,
    ustrukturyzowana: bool,
    uzgodniono: date | None = None,
    spelniono: date | None = None,
    przyczyna: date | None = None,
    prawo: bool | None = True,
    odliczono: bool | None = True,
) -> DaneKorektyZakupu:
    return DaneKorektyZakupu(
        kierunek=kierunek,
        wystawiono=wystawiono,
        otrzymano=otrzymano,
        ustrukturyzowana=ustrukturyzowana,
        warunki_uzgodniono=uzgodniono,
        warunki_spelniono=spelniono,
        dzien_przyczyny=przyczyna,
        prawo_do_odliczenia=prawo,
        odliczono_oryginal=odliczono,
    )


def _kod(odmowa: Odmowa) -> str:
    return odmowa.kod


# Okres odliczenia, CZYNNY (art. 86 ust. 10, 10b pkt 1, 10e).


@pytest.mark.parametrize(
    ("obowiazek", "otrzymanie", "zaplata", "najwczesniej"),
    [
        pytest.param(date(2027, 3, 31), date(2027, 3, 31), None, date(2027, 3, 31), id="001"),
        pytest.param(date(2027, 3, 31), date(2027, 4, 1), None, date(2027, 4, 1), id="002"),
        pytest.param(date(2027, 4, 1), date(2027, 3, 31), None, date(2027, 4, 1), id="003"),
        pytest.param(date(2027, 3, 10), date(2027, 3, 12), date(2027, 3, 13), date(2027, 3, 13), id="004"),
        pytest.param(date(2027, 3, 10), date(2027, 3, 12), date(2027, 3, 12), date(2027, 3, 12), id="005"),
        pytest.param(date(2027, 3, 10), date(2027, 3, 12), date(2027, 3, 11), date(2027, 3, 12), id="006"),
    ],
)
def test_okres_odliczenia_najwczesniej_to_najpozniejszy_dzien(
    obowiazek: date, otrzymanie: date, zaplata: date | None, najwczesniej: date
) -> None:
    obliczenie = _odliczenie(obowiazek, otrzymanie, zaplata)
    assert obliczenie.ustalenie("odliczenie").wartosc is True
    assert obliczenie.ustalenie("najwczesniej").wartosc == najwczesniej


def test_okres_odliczenia_007_bez_zwiazku_ze_sprzedaza_opodatkowana() -> None:
    obliczenie = _odliczenie(date(2027, 3, 31), date(2027, 3, 31), zwiazek=False)
    assert obliczenie.ustalenie("odliczenie").wartosc is False


def test_okres_odliczenia_008_zakaz_odliczenia() -> None:
    obliczenie = _odliczenie(date(2027, 3, 31), date(2027, 3, 31), dozwolone=False)
    assert obliczenie.ustalenie("odliczenie").wartosc is False


def test_okres_odliczenia_009_brak_odpowiedzi_o_zakazie() -> None:
    with pytest.raises(Odmowa) as blad:
        _odliczenie(date(2027, 3, 31), date(2027, 3, 31), dozwolone=None)
    assert _kod(blad.value) == "vat.brak_odpowiedzi_o_zakazie"


def test_okres_odliczenia_010_zwolniony_tylko_czynny() -> None:
    with pytest.raises(Odmowa) as blad:
        _odliczenie(date(2027, 3, 31), date(2027, 3, 31), cechy=ZWOLNIONY)
    assert _kod(blad.value) == "vat.tylko_czynny"


# Korekta przy zmianie prawa do odliczenia, CZYNNY (art. 91 ust. 2, 3, 7 do 7e).


@pytest.mark.parametrize(
    ("dane", "dzien", "kwota", "korekta", "dzien_ujecia"),
    [
        pytest.param(_dane(N, odliczono=False, proporcja="0.60"), date(2027, 6, 14), "3312.00", True,
                     date(2028, 1, 1), id="001"),
        pytest.param(_dane(N, odliczono=False, podatek="3450", wartosc="15000.01"), date(2027, 1, 1), "2760.00", True,
                     date(2028, 1, 1), id="002"),
        pytest.param(_dane(N, rodzaj=SRODEK, podatek="3450", wartosc="15000", koniec=date(2026, 6, 30)),
                     date(2027, 6, 30), "3450.00", True, date(2027, 6, 30), id="003"),
        pytest.param(_dane(N, rodzaj=SRODEK, podatek="3450", wartosc="15000", koniec=date(2026, 6, 30)),
                     date(2027, 7, 1), "0.00", False, None, id="004"),
        pytest.param(_dane(N, rodzaj=SRODEK, podatek="3450", wartosc="15000", koniec=date(2026, 6, 30)),
                     date(2027, 6, 29), "3450.00", True, date(2027, 6, 29), id="005"),
        pytest.param(_dane(N, rodzaj=SRODEK, podatek="3450", wartosc="14999.99", koniec=date(2026, 6, 30)),
                     date(2027, 6, 30), "3450.00", True, date(2027, 6, 30), id="006"),
        pytest.param(_dane(N, rodzaj=NIERUCHOMOSC, podatek="23000", odliczono=False, wartosc="100000"),
                     date(2027, 1, 1), "20700.00", True, date(2028, 1, 1), id="007"),
        pytest.param(_dane(N, rodzaj=NIERUCHOMOSC, podatek="3450", wartosc="15000", koniec=date(2026, 6, 30)),
                     date(2027, 6, 30), "3450.00", True, date(2027, 6, 30), id="008"),
        pytest.param(_dane(N, rodzaj=TOWAR, podatek="1150", odliczono=False, niewykorzystany=True),
                     date(2027, 6, 14), "1150.00", True, date(2027, 6, 14), id="009"),
        pytest.param(_dane(N, rodzaj=TOWAR, podatek="1150", odliczono=False, niewykorzystany=False),
                     date(2027, 6, 14), "0.00", False, None, id="010"),
        pytest.param(_dane(U, odliczono=True, rok_zmiany="2029", jednorazowo=True),
                     date(2028, 12, 31), "1840.00", True, date(2028, 12, 31), id="011"),
        pytest.param(_dane(U, odliczono=False, rok_zmiany="2029"), date(2028, 12, 31), "0.00", False, None,
                     id="012"),
        pytest.param(_dane(U, odliczono=True, rok_zmiany="2028", proporcja="0.40"), date(2028, 6, 30), "2392.00",
                     True, date(2029, 1, 1), id="013"),
        pytest.param(_dane(U, odliczono=True, rok_zmiany="2029"), date(2028, 12, 31), "1840.00", True,
                     date(2030, 1, 1), id="014"),
        pytest.param(_dane(N, odliczono=True, rok_zmiany="2027"), date(2027, 1, 1), "0.00", False, None, id="015"),
        pytest.param(_dane(N, odliczono=False, rok_oddania="2021", rok_zmiany="2026"), date(2026, 1, 1), "0.00",
                     False, None, id="016"),
        pytest.param(_dane(N, odliczono=False, rok_oddania="2022", rok_zmiany="2026"), date(2026, 1, 1), "920.00",
                     True, date(2027, 1, 1), id="017"),
        pytest.param(_dane(N, odliczono=False, rok_oddania="2020", rok_zmiany="2026"), date(2026, 1, 1), "0.00",
                     False, None, id="018"),
        pytest.param(_dane(N, rodzaj=POZOSTALE, podatek="230", odliczono=False, wartosc=None, rok_oddania=None,
                           koniec=date(2027, 3, 31)), date(2027, 6, 14), "230.00", True, date(2027, 6, 14),
                     id="019"),
        pytest.param(_dane(U, rodzaj=POZOSTALE, podatek="2300", odliczono=True, wartosc=None, rok_oddania=None,
                           koniec=date(2027, 12, 31)), date(2028, 12, 30), "2300.00", True, date(2028, 12, 30),
                     id="028"),
        pytest.param(_dane(U, rodzaj=POZOSTALE, podatek="2300", odliczono=True, wartosc=None, rok_oddania=None,
                           koniec=date(2027, 12, 31)), date(2028, 12, 31), "0.00", False, None, id="029"),
        pytest.param(_dane(U, rodzaj=POZOSTALE, podatek="2300", odliczono=True, wartosc=None, rok_oddania=None,
                           koniec=date(2027, 12, 31)), date(2029, 1, 1), "0.00", False, None, id="030"),
        pytest.param(_dane(N, odliczono=False, podatek="1234.56", rok_zmiany="2027"), date(2027, 1, 1), "987.64",
                     True, date(2028, 1, 1), id="031"),
        pytest.param(_dane(N, odliczono=False, podatek="1234.58", rok_zmiany="2027"), date(2027, 1, 1), "987.68",
                     True, date(2028, 1, 1), id="032"),
        pytest.param(_dane(N, odliczono=False, podatek="1234.56", proporcja="0.55"), date(2027, 6, 14), "876.53",
                     True, date(2028, 1, 1), id="033"),
        pytest.param(_dane(U, odliczono=True, rok_zmiany="2028", jednorazowo=True), date(2028, 6, 30), "2760.00",
                     True, date(2028, 6, 30), id="034"),
    ],
)
def test_korekta_zmiany_prawa_kwota_korekta_i_dzien(
    dane: DaneKorekty, dzien: date, kwota: str, korekta: bool, dzien_ujecia: date | None
) -> None:
    obliczenie = _zmiana(dane, dzien)
    assert obliczenie.kwota("kwota_razem").wartosc == Decimal(kwota)
    assert obliczenie.ustalenie("korekta").wartosc is korekta
    if dzien_ujecia is not None:
        assert obliczenie.ustalenie("pierwszy_dzien_ujecia").wartosc == dzien_ujecia


def test_korekta_zmiany_prawa_001_czesc_roku_zmiany_i_kierunek() -> None:
    obliczenie = _zmiana(_dane(N, odliczono=False, proporcja="0.60"), date(2027, 6, 14))
    assert obliczenie.kwota("kwota_roczna").wartosc == Decimal("920.00")
    assert obliczenie.kwota("czesc_roku_zmiany").wartosc == Decimal("552.00")
    assert obliczenie.kwota("rata_roku_zmiany").wartosc == Decimal("552.00")
    assert obliczenie.ustalenie("kierunek").wartosc == "zwieksza"


def test_korekta_zmiany_prawa_013_utrata_w_srodku_roku_zmniejsza_odliczenie() -> None:
    obliczenie = _zmiana(_dane(U, odliczono=True, rok_zmiany="2028", proporcja="0.40"), date(2028, 6, 30))
    assert obliczenie.kwota("czesc_roku_zmiany").wartosc == Decimal("368.00")
    assert obliczenie.kwota("rata_roku_zmiany").wartosc == Decimal("552.00")
    assert obliczenie.ustalenie("kierunek").wartosc == "zmniejsza"


def test_korekta_zmiany_prawa_033_czesc_roku_po_zaokragleniu_do_grosza() -> None:
    obliczenie = _zmiana(_dane(N, odliczono=False, podatek="1234.56", proporcja="0.55"), date(2027, 6, 14))
    assert obliczenie.kwota("kwota_roczna").wartosc == Decimal("246.91")
    assert obliczenie.kwota("czesc_roku_zmiany").wartosc == Decimal("135.80")


@pytest.mark.parametrize(
    ("dane", "dzien", "kod"),
    [
        pytest.param(_dane(N, odliczono=None), date(2027, 6, 14), "vat.brak_odpowiedzi_o_odliczeniu", id="020"),
        pytest.param(_dane(N, odliczono=False, jednorazowo=True), date(2027, 6, 14),
                     "vat.jednorazowo_tylko_utrata", id="021"),
        pytest.param(_dane(N, odliczono=False, wartosc=None), date(2027, 6, 14), "vat.brak_wartosci_poczatkowej",
                     id="022"),
        pytest.param(_dane(N, odliczono=False, rok_oddania=None), date(2027, 6, 14), "vat.brak_dnia_oddania",
                     id="023"),
        pytest.param(_dane(N, rodzaj=POZOSTALE, odliczono=False, wartosc=None, koniec=None), date(2027, 6, 14),
                     "vat.brak_dnia_oddania", id="024"),
        pytest.param(_dane(N, odliczono=False), date(2027, 6, 14), "vat.brak_proporcji_roku", id="025"),
        pytest.param(_dane(N, rodzaj=TOWAR, odliczono=False, niewykorzystany=None), date(2027, 6, 14),
                     "vat.brak_odpowiedzi_o_wykorzystaniu", id="026"),
    ],
)
def test_korekta_zmiany_prawa_odmowy(dane: DaneKorekty, dzien: date, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _zmiana(dane, dzien)
    assert _kod(blad.value) == kod


def test_korekta_zmiany_prawa_027_zwolniony_tylko_czynny() -> None:
    with pytest.raises(Odmowa) as blad:
        _zmiana(_dane(N, odliczono=False), date(2027, 6, 14), cechy=ZWOLNIONY)
    assert _kod(blad.value) == "vat.tylko_czynny"


# Faktury po utracie zwolnienia, dzień utraty 14.06.2027, kolejność utraty 3, CZYNNY (art. 106j ust. 1 pkt 1).


def test_korekta_zmiany_prawa_w1_zmiana_przed_rokiem_oddania_liczy_od_roku_oddania() -> None:
    # Środek za 100 000 zł kupiony bez odliczenia, oddany w 2027 r., prawo od 1.12.2026 r. Bez odmowy wychodziło
    # 6 lat po 4 600 zł, czyli 27 600 zł ponad VAT 23 000 zł z faktury, a ustawa daje 5 lat od roku oddania.
    # Okres korekty liczy się od roku oddania (art. 91 ust. 2), więc to 5 rocznych części po 4 600 zł, razem 23 000 zł.
    obliczenie = _zmiana(
        _dane(N, wartosc="100000", podatek="23000", rok_oddania="2027", rok_zmiany="2026", odliczono=False),
        date(2026, 12, 1),
    )
    assert obliczenie.kwota("lata_pozostale").wartosc == Decimal("5")
    assert obliczenie.kwota("kwota_roczna").wartosc == Decimal("4600.00")
    assert obliczenie.kwota("kwota_razem").wartosc == Decimal("23000.00")
    assert obliczenie.ustalenie("pierwszy_dzien_ujecia").wartosc == date(2028, 1, 1)


def test_korekta_zmiany_prawa_w2_druga_zmiana_liczy_od_stanu_po_pierwszej() -> None:
    # Maszyna za 23 000 zł odliczona w 2025 r., na zwolnieniu od 2026 r. (utrata), czynny od 1.01.2027 r. (nabycie).
    # Przed tą zmianą VAT nie był odliczony, więc korekta to 3 lata po 4 600 zł, razem 13 800 zł (art. 91 ust. 7a).
    obliczenie = _zmiana(
        _dane(N, wartosc="20000", podatek="23000", rok_oddania="2025", rok_zmiany="2027", odliczono=False),
        date(2027, 1, 1),
    )
    assert obliczenie.ustalenie("korekta").wartosc is True
    assert obliczenie.kwota("kwota_roczna").wartosc == Decimal("4600.00")
    assert obliczenie.kwota("lata_pozostale").wartosc == Decimal("3")
    assert obliczenie.kwota("kwota_razem").wartosc == Decimal("13800.00")


def test_korekta_zmiany_prawa_w2_utrata_po_nabyciu_nie_daje_zera() -> None:
    # Ta sama maszyna po nabyciu z odliczeniem: przed utratą VAT był odliczony, więc utrata ma korektę, a nie zero.
    obliczenie = _zmiana(
        _dane(U, wartosc="20000", podatek="23000", rok_oddania="2025", rok_zmiany="2027", odliczono=True),
        date(2027, 12, 31),
    )
    assert obliczenie.ustalenie("korekta").wartosc is True
    assert obliczenie.ustalenie("kierunek").wartosc == "zmniejsza"


def test_korekta_zmiany_prawa_utrata_7d_dzien_pierwszy_bez_prawa() -> None:
    # Towar niewykorzystany, prawo utracone po ostatnim dniu z prawem 31.12.2028: zmiana przypada na 1.01.2029 (ust. 7d).
    obliczenie = _zmiana(
        _dane(U, rodzaj=TOWAR, odliczono=True, niewykorzystany=True, rok_zmiany="2029"), date(2028, 12, 31),
    )
    assert obliczenie.ustalenie("pierwszy_dzien_ujecia").wartosc == date(2029, 1, 1)


def test_korekta_zmiany_prawa_nabycie_7d_dzien_pierwszy_z_prawem() -> None:
    # Przy nabyciu pierwszy dzień z prawem jest dniem zmiany (ust. 7d).
    obliczenie = _zmiana(
        _dane(N, rodzaj=TOWAR, odliczono=False, niewykorzystany=True, rok_zmiany="2027"), date(2027, 3, 1),
    )
    assert obliczenie.ustalenie("pierwszy_dzien_ujecia").wartosc == date(2027, 3, 1)


def _faktury(kolejnosc_utraty: str, *faktury: FakturaPoUtracie) -> DaneFaktur:
    return DaneFaktur(kolejnosc_utraty=Decimal(kolejnosc_utraty), faktury=faktury)


def _faktura(id_: str, kolejnosc: str, zwolniona: bool) -> FakturaPoUtracie:
    return FakturaPoUtracie(id=id_, kolejnosc=Decimal(kolejnosc), zwolniona=zwolniona)


def _po_utracie(dane: DaneFaktur, cechy: Cechy = CZYNNY) -> Obliczenie:
    return policz(WYBOR_FAKTURY_DO_KOREKTY, dane, cechy=cechy, na_dzien=date(2027, 6, 14), przepisy=PRZEPISY)


def test_faktury_do_korekty_001_po_utracie_i_zwolnione() -> None:
    obliczenie = _po_utracie(_faktury("3", _faktura("2", "2", True), _faktura("3", "3", True), _faktura("4", "4", True)))
    assert obliczenie.ustalenie("faktura.2").wartosc is False
    assert obliczenie.ustalenie("faktura.3").wartosc is True
    assert obliczenie.ustalenie("faktura.4").wartosc is True
    assert obliczenie.ustalenie("korekta_potrzebna").wartosc is True


def test_faktury_do_korekty_002_przed_utrata_nie_potrzeba_korekty() -> None:
    obliczenie = _po_utracie(_faktury("3", _faktura("1", "1", True), _faktura("2", "2", True)))
    assert obliczenie.ustalenie("faktura.1").wartosc is False
    assert obliczenie.ustalenie("faktura.2").wartosc is False
    assert obliczenie.ustalenie("korekta_potrzebna").wartosc is False


def test_faktury_do_korekty_003_opodatkowana_po_utracie_nie_wymaga_korekty() -> None:
    obliczenie = _po_utracie(_faktury("3", _faktura("3", "3", False), _faktura("4", "4", True)))
    assert obliczenie.ustalenie("faktura.3").wartosc is False
    assert obliczenie.ustalenie("faktura.4").wartosc is True
    assert obliczenie.ustalenie("korekta_potrzebna").wartosc is True


def test_faktury_do_korekty_004_zwolniony_tylko_czynny() -> None:
    with pytest.raises(Odmowa) as blad:
        _po_utracie(_faktury("3", _faktura("4", "4", True)), cechy=ZWOLNIONY)
    assert _kod(blad.value) == "vat.tylko_czynny"


# Okres korekty VAT zakupu, CZYNNY, prawo do odliczenia tak (art. 86 ust. 19a, DU/2023/1598 art. 11).

_ZMNIEJSZENIE = KierunekZmianyVat.ZMNIEJSZENIE
_ZWIEKSZENIE = KierunekZmianyVat.ZWIEKSZENIE


@pytest.mark.parametrize(
    ("dane", "korekta", "dzien_ujecia"),
    [
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 2, 1), otrzymano=date(2026, 3, 3),
                            ustrukturyzowana=False),
                     True, date(2026, 3, 3), id="001"),
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 1, 31), otrzymano=date(2026, 2, 4),
                            uzgodniono=date(2026, 1, 15), spelniono=date(2026, 1, 16), ustrukturyzowana=False),
                     True, date(2026, 1, 16), id="002"),
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 1, 31), otrzymano=date(2026, 2, 4),
                            uzgodniono=date(2026, 1, 15), spelniono=date(2026, 1, 15), ustrukturyzowana=False),
                     True, date(2026, 1, 15), id="003"),
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 1, 31), otrzymano=date(2026, 2, 4),
                            uzgodniono=date(2026, 1, 15), spelniono=date(2026, 1, 14), ustrukturyzowana=False),
                     True, date(2026, 1, 15), id="004"),
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2027, 5, 10), otrzymano=date(2027, 5, 11),
                            odliczono=False, ustrukturyzowana=False), True, None, id="005"),
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2027, 5, 10), otrzymano=date(2027, 5, 11), prawo=False,
                            ustrukturyzowana=False),
                     False, None, id="006"),
        pytest.param(_zakup(_ZWIEKSZENIE, wystawiono=date(2027, 5, 4), otrzymano=date(2027, 5, 5),
                            przyczyna=date(2027, 4, 10), ustrukturyzowana=False),
                     True, date(2027, 5, 5), id="007"),
        pytest.param(_zakup(_ZWIEKSZENIE, wystawiono=date(2027, 4, 10), otrzymano=date(2027, 4, 10),
                            przyczyna=date(2027, 4, 10), ustrukturyzowana=False),
                     True, date(2027, 4, 10), id="008"),
        pytest.param(_zakup(_ZWIEKSZENIE, wystawiono=date(2027, 4, 9), otrzymano=date(2027, 4, 9),
                            przyczyna=date(2027, 4, 10), ustrukturyzowana=False),
                     True, date(2027, 4, 10), id="009"),
        pytest.param(_zakup(_ZWIEKSZENIE, wystawiono=date(2026, 1, 20), otrzymano=date(2026, 1, 22),
                            przyczyna=date(2026, 1, 20), odliczono=None, ustrukturyzowana=False),
                     True, date(2026, 1, 22), id="010"),
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2025, 5, 16), otrzymano=date(2025, 5, 20),
                            uzgodniono=date(2025, 5, 16), spelniono=date(2025, 5, 16), ustrukturyzowana=False),
                     True, date(2025, 5, 16), id="011"),
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 1, 31), otrzymano=date(2026, 2, 4),
                            uzgodniono=date(2026, 1, 15), spelniono=date(2026, 1, 15), ustrukturyzowana=True),
                     True, date(2026, 2, 4), id="019"),
    ],
)
def test_okres_korekty_zakupu_dzien_i_korekta(
    dane: DaneKorektyZakupu, korekta: bool, dzien_ujecia: date | None
) -> None:
    obliczenie = _korekta_zakupu(dane)
    assert obliczenie.ustalenie("korekta").wartosc is korekta
    if dzien_ujecia is not None:
        assert obliczenie.ustalenie("dzien_ujecia").wartosc == dzien_ujecia


def test_okres_korekty_zakupu_019_ustrukturyzowana_dawne_brzmienie_cytuje_19d() -> None:
    obliczenie = _korekta_zakupu(
        _zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 1, 31), otrzymano=date(2026, 2, 4),
               uzgodniono=date(2026, 1, 15), spelniono=date(2026, 1, 15), ustrukturyzowana=True)
    )
    assert obliczenie.ustalenie("dzien_ujecia").przepisy == (VAT_86_19D, USTAWA_2023_1598_11)


def test_okres_korekty_zakupu_ustrukturyzowana_bez_warunkow() -> None:
    # Przy fakturze ustrukturyzowanej liczy się dzień otrzymania, więc brak dnia uzgodnienia nie jest odmową.
    obliczenie = _korekta_zakupu(
        _zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 1, 31), otrzymano=date(2026, 2, 4), ustrukturyzowana=True)
    )
    assert obliczenie.ustalenie("dzien_ujecia").wartosc == date(2026, 2, 4)


def test_okres_korekty_zakupu_nowe_brzmienie_nie_zmienia_wyniku_ustrukturyzowana() -> None:
    # Od 1.02.2026 liczy się otrzymanie, więc pole ustrukturyzowana nie wpływa na dzień ujęcia.
    for ustrukturyzowana in (False, True):
        obliczenie = _korekta_zakupu(
            _zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 2, 1), otrzymano=date(2026, 3, 3),
                   ustrukturyzowana=ustrukturyzowana)
        )
        assert obliczenie.ustalenie("dzien_ujecia").wartosc == date(2026, 3, 3)


def test_okres_korekty_zakupu_005_razem_z_odliczeniem_bez_dnia() -> None:
    obliczenie = _korekta_zakupu(_zakup(_ZMNIEJSZENIE, wystawiono=date(2027, 5, 10), otrzymano=date(2027, 5, 11),
                                        odliczono=False, ustrukturyzowana=False))
    assert obliczenie.ustalenie("razem_z_odliczeniem").wartosc is True
    assert obliczenie.ustalenie("kierunek").wartosc == "zmniejsza"


@pytest.mark.parametrize(
    ("dane", "kod"),
    [
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 2, 1), otrzymano=date(2026, 3, 3), prawo=None,
                            ustrukturyzowana=False),
                     "vat.brak_prawa_z_oryginalu", id="012"),
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 2, 1), otrzymano=date(2026, 3, 3), odliczono=None,
                            ustrukturyzowana=False),
                     "vat.brak_odpowiedzi_o_odliczeniu", id="013"),
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 1, 31), otrzymano=date(2026, 2, 4),
                            uzgodniono=date(2026, 1, 15), ustrukturyzowana=False),
                     "vat.brak_warunkow_korekty", id="014"),
        pytest.param(_zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 1, 31), otrzymano=date(2026, 2, 4),
                            spelniono=date(2026, 1, 16), ustrukturyzowana=False),
                     "vat.brak_warunkow_korekty", id="015"),
        pytest.param(_zakup(_ZWIEKSZENIE, wystawiono=date(2026, 1, 20), otrzymano=date(2026, 1, 22),
                            ustrukturyzowana=False),
                     "vat.brak_przyczyny_zwiekszenia", id="016"),
    ],
)
def test_okres_korekty_zakupu_odmowy(dane: DaneKorektyZakupu, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _korekta_zakupu(dane)
    assert _kod(blad.value) == kod


def test_okres_korekty_zakupu_017_zwolniony_tylko_czynny() -> None:
    dane = _zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 2, 1), otrzymano=date(2026, 3, 3), ustrukturyzowana=False)
    with pytest.raises(Odmowa) as blad:
        _korekta_zakupu(dane, cechy=ZWOLNIONY)
    assert _kod(blad.value) == "vat.tylko_czynny"


def test_usluga_okres_korekty_zakupu_bierze_cechy_z_dnia_otrzymania(tmp_path: Path) -> None:
    conn = baza_testowa(tmp_path / "korekta.sqlite")
    try:
        firma = Firma(
            id="firma-czynna",
            nazwa="Firma czynna",
            okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=CZYNNY),),
        )
        k = replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma)
        obliczenie = usluga.okres_korekty_zakupu(
            k, _zakup(_ZMNIEJSZENIE, wystawiono=date(2026, 1, 31), otrzymano=date(2026, 2, 4),
                      uzgodniono=date(2026, 1, 15), spelniono=date(2026, 1, 16), ustrukturyzowana=False)
        )
        assert obliczenie.ustalenie("dzien_ujecia").wartosc == date(2026, 1, 16)
    finally:
        conn.close()
