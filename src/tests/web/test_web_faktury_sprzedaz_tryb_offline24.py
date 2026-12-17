"""Kreator faktury sprzedaży na stronie: wybór trybu online albo offline24 (art. 106nda ust. 1-2 ustawy o VAT).

Strona zleca wystawienie workerowi z tym samym trybem, co okno i CLI. Test sprawdza, że formularz
oferuje oba tryby i domyślnie wybiera online. Sam przebieg wystawienia pokrywa kolejka i worker."""

from __future__ import annotations


def test_kreator_ma_wybor_trybu_online_i_offline24_domyslnie_online(klient, csrf_sesji, baza_ksiegowa):
    html = klient.get("/faktury-sprzedaz/nowa").text

    assert 'name="tryb" value="online" checked' in html
    assert 'name="tryb" value="offline"' in html
    assert 'name="tryb" value="offline" checked' not in html
    assert "offline24 (dosyłka do KSeF najpóźniej następnego dnia roboczego)" in html
