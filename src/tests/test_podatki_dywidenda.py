"""Dywidenda, zaliczka i odsetki od pożyczki wspólnika: reguły wpisu i podatek (bez bazy).

Wartości oczekiwane policzone ręcznie z przepisów:
- dywidenda 10 000 zł, PIT 19 %: 10 000 × 0,19 = 1 900,00 zł (art. 30a ust. 1 pkt 4);
- odsetki 1 234,56 zł, PIT 19 %: 1 234,56 × 0,19 = 234,5664 zł, zaokrąglone do 235 zł (art. 63 § 1 OP);
- zaliczka: najwyżej połowa podstawy (KSH art. 195 § 1), 10 000 zł podstawy daje najwyżej 5 000 zł;
- dzień dywidendy: w ciągu dwóch miesięcy od uchwały (KSH art. 193 § 3): 30.06.2027 + 2 mies. = 30.08.2027.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.ksiegi import art233
from eliczydlo.podatki import dywidenda as podatki_dywidenda
from eliczydlo.podatki import pcc
from eliczydlo.podatki import pit8ar
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz import model as terminarz_model

UCHWALA = date(2027, 6, 30)


def _wpis(**zmiany):
    dane = dict(
        rodzaj="dywidenda",
        uchwala=UCHWALA,
        dzien_dywidendy=date(2027, 7, 1),
        podstawa_zaliczki_grosze=None,
        kwota_grosze=1_000_000,
        data_wyplaty=date(2027, 7, 15),
    )
    dane.update(zmiany)
    return dane


def test_dywidenda_z_uchwaly_i_wyplaty_przechodzi_kontrole():
    assert podatki_dywidenda.sprawdz_wpis(**_wpis()) == date(2027, 7, 15)


def test_pit_od_dywidendy_10000_zl_to_1900_zl():
    stawka = rejestr_regul.wartosc(rejestr_regul.DYWIDENDA_PIT_STAWKA, date(2027, 7, 15))
    assert stawka == Decimal("0.19")
    assert pit8ar.wiersz_pit8ar(przychod=Decimal("10000"), stawka=stawka).podatek == Decimal("1900")


@pytest.mark.parametrize(
    ("przychod", "podatek"),
    [
        # Art. 63 § 1a Ordynacji podatkowej: podatek z pkt 1–3 zaokrąglany w górę do grosza.
        ("1234.56", "234.57"),  # 234,5664
        ("123.45", "23.46"),  # 23,4555
        ("2.00", "0.38"),  # 0,38 bez reszty
    ],
)
def test_pit_od_odsetek_zaokragla_w_gore_do_grosza(przychod, podatek):
    stawka = rejestr_regul.wartosc(rejestr_regul.ODSETKI_POZYCZKA_PIT_STAWKA, date(2027, 3, 10))
    assert stawka == Decimal("0.19")
    assert pit8ar.wiersz_pit8ar_grosze(przychod=Decimal(przychod), stawka=stawka).podatek == Decimal(podatek)
    assert pit8ar.podatek_wiersza_grosze(pit8ar.WIERSZ_ODSETEK, Decimal(przychod), stawka) == int(Decimal(podatek) * 100)


def test_wiersz_dywidendy_zaokragla_do_pelnych_zlotych():
    # Dywidenda (pkt 4) zostaje w złotych: 1 234,56 × 0,19 = 234,5664, czyli 235 zł (art. 63 § 1 OP).
    stawka = rejestr_regul.wartosc(rejestr_regul.DYWIDENDA_PIT_STAWKA, date(2027, 3, 10))
    assert pit8ar.podatek_wiersza_grosze(pit8ar.WIERSZ_DYWIDEND, Decimal("1234.56"), stawka) == 23500


def test_termin_wplaty_to_20_dnia_nastepnego_miesiaca():
    # Wypłata 15.07.2027 (czwartek): wpłata do 20.08.2027 (piątek), bez przesunięcia.
    assert terminarz_model.termin_zryczaltowanego_podatku(date(2027, 7, 15)).data == date(2027, 8, 20)


def test_pit8ar_za_rok_wyplaty_do_konca_stycznia_nastepnego_roku():
    assert terminarz_model.pit8ar_roczny([2027])[0][0] == date(2028, 1, 31)


@pytest.mark.parametrize(
    ("dzien", "oczekiwany"),
    [
        (date(2027, 8, 31), date(2027, 10, 31)),
        (date(2027, 12, 31), date(2028, 2, 29)),
        (date(2027, 6, 30), date(2027, 8, 30)),
    ],
)
def test_dodaj_miesiace_obcina_do_ostatniego_dnia_miesiaca(dzien, oczekiwany):
    assert podatki_dywidenda.dodaj_miesiace(dzien, 2) == oczekiwany


def test_dzien_dywidendy_po_dwoch_miesiacach_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="dwóch miesięcy") as blad:
        podatki_dywidenda.sprawdz_wpis(**_wpis(dzien_dywidendy=date(2027, 8, 31)))
    assert blad.value.kod == "dywidenda.dzien"


def test_wyplata_przed_dniem_dywidendy_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="przed dniem dywidendy") as blad:
        podatki_dywidenda.sprawdz_wpis(**_wpis(data_wyplaty=date(2027, 6, 30)))
    assert blad.value.kod == "dywidenda.wyplata"


def test_bez_daty_wyplaty_odmawia_bez_zgadywania():
    with pytest.raises(NieprawidloweDaneError, match="Brak daty wypłaty") as blad:
        podatki_dywidenda.sprawdz_wpis(**_wpis(data_wyplaty=None))
    assert blad.value.kod == "dywidenda.brak_daty_wyplaty"


def test_dywidenda_bez_dnia_dywidendy_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="wymaga dnia dywidendy"):
        podatki_dywidenda.sprawdz_wpis(**_wpis(dzien_dywidendy=None))


def test_zaliczka_w_polowie_podstawy_przechodzi_a_powyzej_odmawia():
    zaliczka = dict(
        rodzaj="zaliczka",
        dzien_dywidendy=None,
        podstawa_zaliczki_grosze=1_000_000,
        data_wyplaty=date(2027, 7, 15),
    )
    podatki_dywidenda.sprawdz_wpis(**_wpis(kwota_grosze=500_000, **zaliczka))
    with pytest.raises(NieprawidloweDaneError, match="połowę podstawy") as blad:
        podatki_dywidenda.sprawdz_wpis(**_wpis(kwota_grosze=500_001, **zaliczka))
    assert blad.value.kod == "dywidenda.zaliczka_limit"


def test_zaliczka_bez_podstawy_odmawia_i_z_dniem_dywidendy_tez():
    with pytest.raises(NieprawidloweDaneError, match="wymaga podstawy"):
        podatki_dywidenda.sprawdz_wpis(
            **_wpis(rodzaj="zaliczka", dzien_dywidendy=None, podstawa_zaliczki_grosze=None)
        )
    with pytest.raises(NieprawidloweDaneError, match="nie ma dnia dywidendy"):
        podatki_dywidenda.sprawdz_wpis(
            **_wpis(rodzaj="zaliczka", podstawa_zaliczki_grosze=1_000_000)
        )


def test_podstawa_zaliczki_przy_dywidendzie_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="tylko zaliczki"):
        podatki_dywidenda.sprawdz_wpis(**_wpis(podstawa_zaliczki_grosze=1_000_000))


def test_nieznany_rodzaj_i_zerowa_kwota_odmawiaja():
    with pytest.raises(NieprawidloweDaneError, match="nie jest dywidendą"):
        podatki_dywidenda.sprawdz_wpis(**_wpis(rodzaj="premia"))
    with pytest.raises(NieprawidloweDaneError, match="dodatnia"):
        podatki_dywidenda.sprawdz_wpis(**_wpis(kwota_grosze=0))


def test_art233_ostrzega_gdy_strata_przewyzsza_prog():
    # Kapitał 1000 zł, zapasowy 0: próg to połowa kapitału, 500 zł.
    kwargs = dict(kapital_zakladowy=Decimal("1000"), zapasowy_i_rezerwowe=Decimal("0"))
    assert art233.ostrzezenie(**kwargs, zysk_lub_strata=Decimal("-500")) is None
    tekst = art233.ostrzezenie(**kwargs, zysk_lub_strata=Decimal("-501"))
    assert tekst is not None and "KSH art. 233 § 1" in tekst


def test_art233_uwzglednia_kapital_zapasowy_w_progu():
    # Zapasowy 300 zł + połowa kapitału 500 zł = próg 800 zł; strata 800 zł jeszcze nie ostrzega.
    kwargs = dict(kapital_zakladowy=Decimal("1000"), zapasowy_i_rezerwowe=Decimal("300"))
    assert art233.ostrzezenie(**kwargs, zysk_lub_strata=Decimal("-800")) is None
    assert art233.ostrzezenie(**kwargs, zysk_lub_strata=Decimal("-800.01")) is not None


def test_art233_nie_ostrzega_przy_zysku():
    assert (
        art233.ostrzezenie(
            kapital_zakladowy=Decimal("1000"),
            zapasowy_i_rezerwowe=Decimal("0"),
            zysk_lub_strata=Decimal("10"),
        )
        is None
    )


def test_pozyczka_od_wspolnika_jest_zwolniona_z_pcc():
    rozstrzygniecie = pcc.rozstrzygnij_pozyczke_wspolnika(pcc.POZYCZKA_OD_WSPOLNIKA)
    assert rozstrzygniecie.zwolniona is True
    assert rozstrzygniecie.platnik is None
    assert "art. 9 pkt 10 lit. i" in rozstrzygniecie.komunikat


def test_pozyczka_dla_wspolnika_nie_daje_spolce_pozycji_pcc():
    rozstrzygniecie = pcc.rozstrzygnij_pozyczke_wspolnika(pcc.POZYCZKA_DLA_WSPOLNIKA, oprocentowana=False)
    assert rozstrzygniecie.zwolniona is False
    assert rozstrzygniecie.platnik == "wspólnik"
    assert "nie ma pozycji PCC" in rozstrzygniecie.komunikat


def test_oprocentowana_pozyczka_dla_wspolnika_przy_czynnym_vat_jest_zwolniona_z_pcc():
    rozstrzygniecie = pcc.rozstrzygnij_pozyczke_wspolnika(
        pcc.POZYCZKA_DLA_WSPOLNIKA, oprocentowana=True, spolka_czynny_vat=True
    )
    assert rozstrzygniecie.zwolniona is True
    assert rozstrzygniecie.platnik is None
    assert "art. 2 pkt 4 lit. b" in rozstrzygniecie.komunikat


@pytest.mark.parametrize("oprocentowana, czynny_vat", [(False, None), (True, False)])
def test_dla_wspolnika_bez_vat_albo_nieoprocentowana_placi_wspolnik(oprocentowana, czynny_vat):
    rozstrzygniecie = pcc.rozstrzygnij_pozyczke_wspolnika(
        pcc.POZYCZKA_DLA_WSPOLNIKA, oprocentowana=oprocentowana, spolka_czynny_vat=czynny_vat
    )
    assert rozstrzygniecie.zwolniona is False
    assert rozstrzygniecie.platnik == "wspólnik"


@pytest.mark.parametrize("oprocentowana, czynny_vat", [(None, None), (True, None)])
def test_dla_wspolnika_bez_danych_o_vat_nie_rozstrzyga(oprocentowana, czynny_vat):
    with pytest.raises(ValueError, match="wymaga wiedzy"):
        pcc.rozstrzygnij_pozyczke_wspolnika(
            pcc.POZYCZKA_DLA_WSPOLNIKA, oprocentowana=oprocentowana, spolka_czynny_vat=czynny_vat
        )


def test_nieznany_kierunek_pozyczki_odmawia():
    with pytest.raises(ValueError, match="nieznany kierunek"):
        pcc.rozstrzygnij_pozyczke_wspolnika("kto-wie")
