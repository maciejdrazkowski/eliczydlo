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


def test_zaplata_nieustalona_pokazuje_wlasny_tekst_tytulu(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Faktura 24 600 EUR z numerem KSeF, zapłacona z rachunku w PLN bez kursu: zapłaty nie ustalono, a numeru KSeF
    nie brakuje. Strona nie pisze więc „brak numeru KSeF”."""
    _zasiej(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE id = 7")
    baza_ksiegowa.execute(
        """
        INSERT INTO wyciag_pozycja
            (rachunek_wlasny, data_waluty, kwota, opis, zrodlo_pliku, typ_zrodla,
             hash_pozycji, faktura_zakupu_id)
        VALUES ('RACHUNEK-TESTOWY-PLN', '2026-08-10', '-24600.00', 'przelew', 'wyciag-fikcyjny.csv', 'csv',
                'h-eur-web-1', 7)
        """
    )
    baza_ksiegowa.commit()

    html = klient.get("/kontrahenci").text

    assert "nie ustalono zapłaty: tytuł przelewu nie jest podany" in html
    assert "brak numeru KSeF: tytuł bez numeru KSeF" not in html
