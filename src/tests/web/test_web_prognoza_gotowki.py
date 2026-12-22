"""Ekran „Prognoza gotówki” na stronie (`/prognoza-gotowki`): trasa i szablon
pokazują napisy zwrócone przez `klienci.polecenia.pobierz_prognoze_gotowki`,
tę samą drogę co CLI i ekran. Daty zakupów leżą przed dniem uruchomienia
albo daleko w przyszłości, więc asercje nie zależą od dnia, w którym biegną
testy (strona liczy od zegara systemowego, nie od zegara testów)."""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.klienci import polecenia
from tests.test_uslugi_prognoza_gotowki import (
    _dopisz_xml_zakupu,
    _faktura_zakupu,
    _pozycja,
    _rachunek_kartoteki,
)
from tests.web.pomocnicze_miesiaca import kontekst, tekst_strony


def test_strona_prognozy_pokazuje_napisy_uslugi(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path
):
    # Zakup w EUR z terminem w dalekiej przyszłości (okno „dalej”): stoi w
    # tabeli z kwotą we własnej walucie, poza sumami.
    _faktura_zakupu(baza_ksiegowa, numer="FZ/W1", data="2026-11-20", brutto="123.00")
    baza_ksiegowa.execute("UPDATE faktura_zakupu SET waluta = 'EUR' WHERE numer_faktury = 'FZ/W1'")
    baza_ksiegowa.commit()
    _dopisz_xml_zakupu(baza_ksiegowa, tmp_path, "FZ/W1", "2099-01-01")
    # Zakup z terminem w przeszłości, bez wyciągu: zaległe według ksiąg.
    _faktura_zakupu(baza_ksiegowa, numer="FZ/W2", data="2026-11-21", brutto="456.00")
    _dopisz_xml_zakupu(baza_ksiegowa, tmp_path, "FZ/W2", "2000-01-01")
    # Rachunek bez waluty w kartotece: uwaga o ustawieniu waluty.
    _rachunek_kartoteki(baza_ksiegowa, "PL61 1090 1014 0000 0712 1981 2874", None)
    _pozycja(
        baza_ksiegowa,
        rachunek="PL61109010140000071219812874",
        data="2026-12-01",
        kwota="100.00",
        saldo="100.00",
    )

    dane = polecenia.pobierz_prognoze_gotowki(
        ustawienia.cfg, baza_ksiegowa, kontekst=kontekst()
    )
    odp = klient.get("/prognoza-gotowki")

    assert odp.status_code == 200
    tekst = tekst_strony(odp)
    assert {z.numer for z in dane.zakupy} == {"FZ/W1", "FZ/W2"}
    for z in dane.zakupy:
        assert z.numer in tekst and z.brutto_tekst in tekst
    assert "123,00 EUR" in tekst
    for okno in (dane.okno_30, dane.okno_90):
        assert f"{okno.etykieta}: zaległe według ksiąg: 456,00 zł" in tekst
    assert "waluta rachunku nieustalona w kartotece" in tekst


def _kafel(html: str, poczatek: str) -> str:
    """Wartość kafla strony, którego podpis zaczyna się od `poczatek`. Podpis i wartość to osobne divy."""
    for podpis, wartosc in re.findall(
        r'<div class="podpis">(.*?)</div>\s*<div class="wartosc">(.*?)</div>', html, re.S
    ):
        if " ".join(re.sub(r"<[^>]+>", " ", podpis).split()).startswith(poczatek):
            return " ".join(re.sub(r"<[^>]+>", " ", wartosc).split())
    raise AssertionError(f"brak kafla {poczatek!r}")


def test_strona_prognozy_kafle_maja_saldo_i_prognozy_obu_okien_przy_swojej_etykiecie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, tmp_path
):
    """R202#2: kafle strony niosą saldo z wyciągów i prognozy obu okien, każdą przy swojej etykiecie. Dane:
    saldo 100,00 zł i zakup 200,00 zł z terminem za 60 dni, czyli tylko w oknie 90. Ręcznie: saldo 100,00 zł,
    wydatki okna 90 większe od okna 30 co najmniej o 200,00 zł. Termin liczy się od dzisiaj, bo strona czyta
    zegar systemowy (jak reszta tego pliku). Gdyby szablon zamienił okna miejscami, kafle by się nie zgadzały."""
    _pozycja(
        baza_ksiegowa,
        rachunek="PL61109010140000071219812874",
        data="2026-12-01",
        kwota="100.00",
        saldo="100.00",
    )
    _faktura_zakupu(baza_ksiegowa, numer="FZ/W3", data="2026-11-22", brutto="200.00")
    _dopisz_xml_zakupu(baza_ksiegowa, tmp_path, "FZ/W3", (date.today() + timedelta(days=60)).isoformat())

    dane = polecenia.pobierz_prognoze_gotowki(ustawienia.cfg, baza_ksiegowa, kontekst=kontekst())
    odp = klient.get("/prognoza-gotowki")

    assert odp.status_code == 200
    assert dane.saldo_razem == Decimal("100.00")
    assert dane.okno_90.wydatki - dane.okno_30.wydatki >= Decimal("200.00")
    assert _kafel(odp.text, "Saldo z wyciągów") == dane.saldo_razem_tekst == "100,00 zł"
    assert _kafel(odp.text, f"Prognoza na {dane.okno_30.etykieta}") == dane.okno_30.prognoza_tekst
    assert _kafel(odp.text, f"Prognoza na {dane.okno_90.etykieta}") == dane.okno_90.prognoza_tekst
    assert dane.okno_30.prognoza_tekst != dane.okno_90.prognoza_tekst
