"""Strona Kontrahenci, „Do zapłaty” (3.8): kolumny „Tytuł przelewu” i „Komunikat MPP”.

Tytuł i komunikat składa `uslugi.kontrahenci.do_zaplaty`, ta sama lista co CLI i okno. Strona ma
je tylko pokazać, więc test porównuje tekst z wierszem bazy, a nie z własnym składaniem.
"""

from __future__ import annotations

from tests.web.dane_faktur import wiersz
from tests.web.test_web_kontrahenci import _zasiej


def test_do_zaplaty_pokazuje_kolumny_tytulu_i_mpp_z_numerem_ksef(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _zasiej(baza_ksiegowa)
    (nr_ksef,) = wiersz(ustawienia, "SELECT nr_ksef FROM faktura_zakupu WHERE id = 7")

    html = klient.get("/kontrahenci").text

    assert "<th scope=\"col\">Tytuł przelewu</th>" in html
    assert "<th scope=\"col\">Komunikat MPP</th>" in html
    assert "<th scope=\"col\">Art. 108g</th>" in html
    assert "108g ustawy o VAT" in html
    assert f"Za fakturę FV/ZAKUP/DUZA; nr KSeF {nr_ksef}" in html
