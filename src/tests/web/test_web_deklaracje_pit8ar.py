"""PIT-8AR na stronie „Płace — PIT-4R i PIT-11” (`web/trasy/deklaracje_place.py`).

Wpis kwoty, zapis XML i pobranie idą przez te same adaptery co okno i CLI. Test skutku sprawdza
wiersz w `pit8ar_przychod` i plik na dysku, a nie tylko napis odpowiedzi. Zegar adaptera zapisu
jest podstawiony na datę przed końcem roku, żeby test nie zależał od dnia uruchomienia.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import kontekst_testowy
from tests.test_place_lista import PESEL_ZLECENIUSZ, _lista, _stopa, _umowa
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, tekst_widoczny, wiersze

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


@pokrywa_mutacje("usun_przychod_pit8ar")
def test_usun_pit8ar_kasuje_reczny_wpis_w_bazie(klient, konto, csrf_sesji, ustawienia):
    _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2025", wiersz="17", miesiac="3", kwota="126,32")
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(1,)]

    odp = _post(
        klient, csrf_sesji, "/pit8ar/usun", token=TOKEN + "usun", rok="2025", wiersz="17", miesiac="3"
    )

    assert "Usunięto ręczny wpis PIT-8AR za 2025 r.: wiersz 17, miesiąc 3." in tekst_widoczny(odp.text), odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(0,)]


def _zatwierdzona_lista_zlecenia(ustawienia, conn) -> None:
    """Zlecenie 200 zł wypłacone 20.11.2026 na zatwierdzonej liście z ryczałtem: źródło wiersza 6."""
    cfg = ustawienia.cfg
    kontekst = kontekst_testowy(reason="zasiew strony PIT-8AR", nip=cfg.firma_nip)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia")
    lista_id = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-11-20", numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="200,00", godziny_tekst="4",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


@pokrywa_mutacje("wpisz_przychod_pit8ar")
def test_wpis_pit8ar_wiersz_6_bez_listy_zapisuje_kwote(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2025", wiersz="6", miesiac="3", kwota="100")

    assert "Wpisano przychód PIT-8AR za 2025 r.: wiersz 6, miesiąc 3." in tekst_widoczny(odp.text), odp.text
    assert wiersze(ustawienia, "SELECT wiersz, miesiac, kwota FROM pit8ar_przychod") == [(6, 3, "100.00")]


@pokrywa_mutacje("wpisz_przychod_pit8ar")
def test_wpis_pit8ar_wiersz_6_przy_liscie_z_ryczaltem_to_odmowa(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    _zatwierdzona_lista_zlecenia(ustawienia, baza_ksiegowa)

    odp = _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2026", wiersz="6", miesiac="11", kwota="24")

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
    assert liczba_dziennika(ustawienia, "pit8ar_zapisany") == 0


@pokrywa_mutacje("zapisz_pit8ar")
def test_pobranie_pit8ar_przed_koncem_roku_to_odmowa_bez_pliku(
    klient, konto, csrf_sesji, ustawienia, monkeypatch
):
    monkeypatch.setattr(polecenia, "date", _DzisiajPrzedKoncemRoku)

    odp = _post(klient, csrf_sesji, "/pit8ar/pobierz", rok="2025")

    assert "komunikat-blad" in odp.text, odp.text
    assert not list(ustawienia.cfg.sciezka("biezace").rglob("*PIT-8AR*.xml"))
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(0,)]
