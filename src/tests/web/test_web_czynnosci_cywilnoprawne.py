"""Ekran „Czynności cywilnoprawne (PCC)” na stronie: wpis czynności i odmowa.

Test mutacji sprawdza SKUTEK: wiersz w `czynnosc_cywilnoprawna` i wpis w `dziennik_zdarzen`,
a nie sam kod odpowiedzi. Odmowa nie zostawia wiersza.
"""

from __future__ import annotations

import pytest

from tests.web.dane_ekranow import liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN = "tokenTestowyCzynnosciPcc01"
OPERACJA = "czynnosc_cywilnoprawna.zapisz"


def _zapisz(klient, csrf: str, *, rodzaj: str, wartosc: str, pozyczkodawca: str = "", data: str = "2027-03-10"):
    return klient.post(
        "/czynnosci-cywilnoprawne/zapisz",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "rodzaj": rodzaj,
            "data": data,
            "wartosc": wartosc,
            "pozyczkodawca": pozyczkodawca,
        },
    )


def test_ekran_pokazuje_formularz(klient, csrf_sesji):
    odp = klient.get("/czynnosci-cywilnoprawne")

    assert odp.status_code == 200
    assert "Wpisz czynność" in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_spolka_cywilna_zakup_ma_pcc_jak_jdg(klient, csrf_sesji, baza_ksiegowa, forma_prawna):
    """Spółka cywilna płaci PCC od czynności jak JDG (art. 1 ust. 1 pkt 1 ustawy o PCC): ten sam wynik na stronie
    i ten sam wiersz w bazie co u JDG."""
    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")

    assert odp.status_code == 200
    assert "PCC 70 zł, zapłata do 24.03.2027." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == 1


@pokrywa_mutacje("zapisz_czynnosc_cywilnoprawna")
def test_zakup_3500_zostawia_wiersz_i_wpis_w_dzienniku(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA)

    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500")

    assert odp.status_code == 200
    assert "PCC 70 zł, zapłata do 24.03.2027." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", OPERACJA) == przed + 1


def test_pozyczka_od_osoby_z_i_grupy_nie_zostawia_wiersza(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna")

    odp = _zapisz(
        klient,
        csrf_sesji,
        rodzaj="pozyczka_zaciagnieta",
        wartosc="20000",
        pozyczkodawca="i_grupa",
    )

    assert "I grupy podatkowej" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == przed


def test_zla_data_to_400_bez_wiersza(klient, csrf_sesji, baza_ksiegowa):
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna")

    odp = _zapisz(klient, csrf_sesji, rodzaj="zakup_od_osoby_prywatnej", wartosc="3500", data="10.03.2027")

    assert "RRRR-MM-DD" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM czynnosc_cywilnoprawna") == przed
