"""Kwoty i zaokrąglenia silnika. Oczekiwane wartości są wpisane ręcznie, nie liczone kodem."""

from decimal import Decimal

import pytest

from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie, kwota_z_tekstu, na_grosze, wartosc_tekst, zaokraglij
from eliczydlo.silnik.odmowa import Odmowa


def test_kwota_z_tekstu_przyjmuje_spacje_i_przecinek() -> None:
    assert kwota_z_tekstu("3 000,50") == Decimal("3000.50")


def test_kwota_z_tekstu_odrzuca_zapis_z_kropka_tysiecy_jako_dwuznaczny() -> None:
    with pytest.raises(Odmowa) as blad:
        kwota_z_tekstu("1.500")
    assert blad.value.kod == "kwoty.nieprawidlowa_kwota"


def test_na_grosze_odrzuca_pol_grosza_jako_blad_programu() -> None:
    with pytest.raises(ValueError):
        na_grosze(Decimal("0.005"))


def test_zloty_od_50_gr_zaokragla_od_polowy_w_gore() -> None:
    assert zaokraglij(Decimal("3000.49"), Zaokraglenie.ZLOTY_OD_50_GR) == Decimal("3000")
    assert zaokraglij(Decimal("3000.50"), Zaokraglenie.ZLOTY_OD_50_GR) == Decimal("3001")


def test_zloty_od_50_gr_dla_kwot_ujemnych_jest_symetryczny() -> None:
    assert zaokraglij(Decimal("-1000.49"), Zaokraglenie.ZLOTY_OD_50_GR) == Decimal("-1000")
    assert zaokraglij(Decimal("-1000.50"), Zaokraglenie.ZLOTY_OD_50_GR) == Decimal("-1001")


def test_grosz_od_polowy_zaokragla_do_grosza_od_polowy() -> None:
    # Wartości wyprowadzono ręcznie z reguły „do 0,01 od połowy”.
    assert zaokraglij(Decimal("1.234"), Zaokraglenie.GROSZ_OD_POLOWY) == Decimal("1.23")
    assert zaokraglij(Decimal("1.235"), Zaokraglenie.GROSZ_OD_POLOWY) == Decimal("1.24")


def test_grosz_w_gore_zaokragla_10_001_do_10_01() -> None:
    assert zaokraglij(Decimal("10.001"), Zaokraglenie.GROSZ_W_GORE) == Decimal("10.01")


def test_grosz_w_dol_zaokragla_dodatnia_w_dol() -> None:
    # Limit ulgi 666,666... idzie do 666,66, a nie do 666,67 jak od połowy.
    assert zaokraglij(Decimal("666.6666666666666666666666667"), Zaokraglenie.GROSZ_W_DOL) == Decimal("666.66")


def test_grosz_w_dol_dla_zera_daje_zero() -> None:
    assert zaokraglij(Decimal("0"), Zaokraglenie.GROSZ_W_DOL) == Decimal("0.00")


def test_grosz_w_dol_dla_ujemnej_idzie_w_strone_minus_nieskonczonosci() -> None:
    assert zaokraglij(Decimal("-0.001"), Zaokraglenie.GROSZ_W_DOL) == Decimal("-0.01")
    assert zaokraglij(Decimal("-666.6666666666666666666666667"), Zaokraglenie.GROSZ_W_DOL) == Decimal("-666.67")


def test_procent_w_gore_zaokragla_0_1201_do_0_13() -> None:
    assert zaokraglij(Decimal("0.1201"), Zaokraglenie.PROCENT_W_GORE) == Decimal("0.13")


def test_dziesiec_groszy_w_dol_zaokragla_12_39_do_12_30() -> None:
    assert zaokraglij(Decimal("12.39"), Zaokraglenie.DZIESIEC_GROSZY_W_DOL) == Decimal("12.30")


def test_tysiac_zl_od_polowy_zaokragla_do_pelnego_tysiaca() -> None:
    assert zaokraglij(Decimal("9218499.99"), Zaokraglenie.TYSIAC_ZL_OD_POLOWY) == Decimal("9218000")
    assert zaokraglij(Decimal("9218500"), Zaokraglenie.TYSIAC_ZL_OD_POLOWY) == Decimal("9219000")


def test_setna_procenta_od_polowy_zaokragla_do_0_0001() -> None:
    assert zaokraglij(Decimal("0.01664"), Zaokraglenie.SETNA_PROCENTA_OD_POLOWY) == Decimal("0.0166")
    assert zaokraglij(Decimal("0.01665"), Zaokraglenie.SETNA_PROCENTA_OD_POLOWY) == Decimal("0.0167")


def test_jednosc_od_polowy_zaokragla_do_calosci() -> None:
    assert zaokraglij(Decimal("9.49"), Zaokraglenie.JEDNOSC_OD_POLOWY) == Decimal("9")
    assert zaokraglij(Decimal("9.5"), Zaokraglenie.JEDNOSC_OD_POLOWY) == Decimal("10")


def test_wartosc_tekst_pokazuje_stawke_jako_procent() -> None:
    assert wartosc_tekst(Decimal("0.055"), Jednostka.ULAMEK) == "5,5 %"


# Litry z ułamkiem idą z przecinkiem, tak jak każda inna liczba w śladzie.
def test_wartosc_tekst_pokazuje_litry_z_ulamkiem() -> None:
    assert wartosc_tekst(Decimal("0.45"), Jednostka.LITRY) == "0,45 l"
    assert wartosc_tekst(Decimal("2"), Jednostka.LITRY) == "2 l"


def test_wartosc_tekst_pokazuje_miary() -> None:
    assert wartosc_tekst(Decimal("12"), Jednostka.METRY_KWADRATOWE) == "12 m²"
    assert wartosc_tekst(Decimal("120"), Jednostka.KILOMETRY) == "120 km"
    assert wartosc_tekst(Decimal("5000"), Jednostka.KILOGRAMY) == "5 000 kg"


def test_wartosc_tekst_pokazuje_kwote_w_zlotych_z_groszami() -> None:
    assert wartosc_tekst(Decimal("1000"), Jednostka.ZL) == "1 000,00 zł"


def test_wartosc_tekst_odmienia_dni_po_polsku() -> None:
    assert wartosc_tekst(Decimal("14"), Jednostka.DNI) == "14 dni"
    assert wartosc_tekst(Decimal("1"), Jednostka.DNI) == "1 dzień"
    assert wartosc_tekst(Decimal("22"), Jednostka.DNI) == "22 dni"
    assert wartosc_tekst(Decimal("12"), Jednostka.DNI) == "12 dni"
