"""PIT-8AR na stronie „Płace — PIT-4R i PIT-11” (`web/trasy/deklaracje_place.py`).

Wpis kwoty, zapis XML i pobranie idą przez te same adaptery co okno i CLI. Test skutku sprawdza
wiersz w `pit8ar_przychod` i plik na dysku, a nie tylko napis odpowiedzi. Zegar adaptera zapisu
jest podstawiony na datę przed końcem roku, żeby test nie zależał od dnia uruchomienia.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.klienci import polecenia
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, tekst_widoczny, wiersze

URL = "/deklaracje-place"


class _DzisiajPrzedKoncemRoku(date):
    @classmethod
    def today(cls) -> date:
        return date(2026, 12, 9)


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(f"{URL}{sciezka}", data={"csrf": csrf, "token_operacji": token, **pola})


def test_strona_z_rokiem_pokazuje_pit8ar(klient, konto, csrf_sesji):
    odp = klient.get(f"{URL}?rok=2025")

    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert "PIT-8AR za 2025" in tekst
    assert "Nie wpisano jeszcze przychodów PIT-8AR" in tekst


@pokrywa_mutacje("wpisz_przychod_pit8ar")
def test_wpis_pit8ar_zapisuje_kwote_w_bazie(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2025", wiersz="17", miesiac="3", kwota="126,32")

    assert "Wpisano przychód PIT-8AR za 2025 r.: wiersz 17, miesiąc 3." in tekst_widoczny(odp.text), odp.text
    assert wiersze(ustawienia, "SELECT wiersz, miesiac, kwota FROM pit8ar_przychod") == [(17, 3, "126.32")]


@pokrywa_mutacje("wpisz_przychod_pit8ar")
def test_wpis_pit8ar_wiersz_bez_stawki_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2025", wiersz="1", miesiac="3", kwota="100")

    assert "komunikat-blad" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(0,)]


@pokrywa_mutacje("zapisz_pit8ar")
def test_zapis_pit8ar_przed_koncem_roku_to_odmowa_bez_pliku(
    klient, konto, csrf_sesji, ustawienia, monkeypatch
):
    monkeypatch.setattr(polecenia, "date", _DzisiajPrzedKoncemRoku)

    odp = _post(klient, csrf_sesji, "/pit8ar/zapisz", rok="2025")

    assert "komunikat-blad" in odp.text, odp.text
    assert not list(ustawienia.cfg.sciezka("biezace").rglob("*PIT-8AR*.xml"))
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(0,)]


@pokrywa_mutacje("zapisz_pit8ar")
def test_pobranie_pit8ar_przed_koncem_roku_to_odmowa_bez_pliku(
    klient, konto, csrf_sesji, ustawienia, monkeypatch
):
    monkeypatch.setattr(polecenia, "date", _DzisiajPrzedKoncemRoku)

    odp = _post(klient, csrf_sesji, "/pit8ar/pobierz", rok="2025")

    assert "komunikat-blad" in odp.text, odp.text
    assert not list(ustawienia.cfg.sciezka("biezace").rglob("*PIT-8AR*.xml"))
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(0,)]
