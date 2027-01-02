"""Opis wpisu dziennika: przykłady N7 do N14 z planu, wartości przepisane z opisu kroku N14-1-19."""

from __future__ import annotations

from eliczydlo.moduly.rdzen.opis_wpisu import zdanie_wpisu, zmiany_pol

# Nazwa operacji bez wpisu w nazwach: pola zostają z kluczy, a test nie zależy od słowników.
OPERACJA = "rdzen.test_opisu"


def test_n7_kwota_w_groszach_pokazuje_zlote_jako_jedna_zmiana() -> None:
    zmiany = zmiany_pol(OPERACJA, '{"cena_gr":10000,"nazwa":"A"}', '{"cena_gr":12050,"nazwa":"A"}')

    assert len(zmiany) == 1
    assert (zmiany[0].bylo, zmiany[0].jest) == ("100,00 zł", "120,50 zł")


def test_n8_brak_przed_i_prawda_po_daje_zmiane_z_brak_na_tak() -> None:
    zmiany = zmiany_pol(OPERACJA, None, '{"aktywny":true}')

    assert len(zmiany) == 1
    assert (zmiany[0].bylo, zmiany[0].jest) == ("—", "tak")


def test_n9_data_w_dzienniku_pokazuje_sie_jako_dzien_miesiac_rok() -> None:
    zmiany = zmiany_pol(OPERACJA, '{"od":"2027-03-01"}', '{"od":null}')

    assert len(zmiany) == 1
    assert (zmiany[0].bylo, zmiany[0].jest) == ("01.03.2027", "—")


def test_n10_zapis_nie_bedacy_obiektem_zostaje_jednym_polem_z_surowym_tekstem() -> None:
    zmiany = zmiany_pol(OPERACJA, None, "[1")

    assert len(zmiany) == 1
    assert zmiany[0].pole == "dane"
    assert zmiany[0].jest == "[1"


def test_n11_numer_i_nazwa_daja_zdanie_z_jedna_kropka_na_koncu() -> None:
    po = '{"numer":"FV/1/2027","nabywca_nazwa":"Test sp. z o.o."}'

    wynik = zdanie_wpisu("Wystawiono fakturę", "faktura_sprzedazy", None, None, po)

    assert wynik == "Wystawiono fakturę: FV/1/2027, Test sp. z o.o."


def test_n12_sama_nazwa_daje_zdanie_z_nazwa() -> None:
    wynik = zdanie_wpisu("Dodano wyposażenie", "wyposazenie", None, None, '{"nazwa":"Drukarka"}')

    assert wynik == "Dodano wyposażenie: Drukarka."


def test_n13_bez_numeru_i_nazwy_zdanie_bierze_encje_i_wiersz() -> None:
    wynik = zdanie_wpisu("Zamknięto okres", "Zamknięcie", 7, None, None)

    assert wynik == "Zamknięto okres: Zamknięcie nr 7."


def test_n14_bez_numeru_nazwy_i_wiersza_zostaje_sama_operacja() -> None:
    wynik = zdanie_wpisu("Zamknięto okres", "Zamknięcie", None, None, None)

    assert wynik == "Zamknięto okres."
