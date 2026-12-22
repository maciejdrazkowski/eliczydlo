"""PIT-8AR na stronie „Płace — PIT-4R i PIT-11” (`web/trasy/deklaracje_place.py`).

Wpis kwoty, zapis XML i pobranie idą przez te same adaptery co okno i CLI. Test skutku sprawdza
wiersz w `pit8ar_przychod` i plik na dysku, a nie tylko napis odpowiedzi. Zegar adaptera zapisu
jest podstawiony na datę przed końcem roku, żeby test nie zależał od dnia uruchomienia.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import place as uslugi_place
from tests.conftest import kontekst_testowy
from tests.test_pit8ar_xml import _pola
from tests.test_place_lista import PESEL_ZLECENIUSZ, _lista, _stopa, _umowa
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, bez_nowego_tokenu, liczba_dziennika, tekst_widoczny, wiersze

URL = "/deklaracje-place"
TOKEN_WPISU_KWIECIEN = "token-wpisu-kwiecien-0123456789"


class _DzisiajPrzedKoncemRoku(date):
    @classmethod
    def today(cls) -> date:
        return date(2026, 12, 9)


class _DzisiajPoKoncuRoku2025(date):
    @classmethod
    def today(cls) -> date:
        return date(2026, 1, 15)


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


@pokrywa_mutacje("usun_przychod_pit8ar")
def test_usun_pit8ar_po_odmowie_poprawiony_wiersz_z_tym_samym_tokenem_kasuje_wpis(klient, konto, csrf_sesji, ustawienia):
    """Pusty numer wiersza to odmowa przed usunięciem, więc ten sam token wykonuje poprawione usunięcie. Ponowne
    wysłanie tych samych danych nie kasuje drugi raz i nie dopisuje drugiego wpisu dziennika."""
    _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2025", wiersz="17", miesiac="3", kwota="126,32")
    token = TOKEN + "usun-po-odmowie"

    odmowa = _post(klient, csrf_sesji, "/pit8ar/usun", token=token, rok="2025", wiersz="", miesiac="3")
    assert "komunikat-blad" in odmowa.text, odmowa.text
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(1,)]

    poprawka = _post(klient, csrf_sesji, "/pit8ar/usun", token=token, rok="2025", wiersz="17", miesiac="3")
    assert "Usunięto ręczny wpis PIT-8AR za 2025 r.: wiersz 17, miesiąc 3." in tekst_widoczny(poprawka.text), poprawka.text
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(0,)]

    _post(klient, csrf_sesji, "/pit8ar/usun", token=token, rok="2025", wiersz="17", miesiac="3")
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(0,)]
    assert liczba_dziennika(ustawienia, "pit8ar_przychod_usuniecie") == 1


@pokrywa_mutacje("wpisz_przychod_pit8ar")
def test_wpis_pit8ar_po_zapisie_odswieza_widok(
    klient, konto, csrf_sesji, ustawienia
):
    """Po udanym wpisie widok się przeładowuje (HX-Refresh). Kolejny wpis z innymi danymi tym samym tokenem to nowy
    zapis, bo skrót danych jest w kluczu operacji."""
    odp = _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2025", wiersz="17", miesiac="3", kwota="126,32")

    assert odp.headers.get("HX-Refresh") == "true"


@pokrywa_mutacje("wpisz_przychod_pit8ar")
def test_wpis_pit8ar_odmowa_zwalnia_token_do_poprawki(klient, konto, csrf_sesji, ustawienia):
    """Miesiąc 13 to odmowa przed zapisem (1-12), więc ten sam token wraca do poprawionego wpisu:
    miesiąc 3, kwota 126,32 zł, jeden wiersz w bazie."""
    zla = _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2025", wiersz="17", miesiac="13", kwota="126,32")
    assert "komunikat-blad" in zla.text, zla.text

    poprawka = _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2025", wiersz="17", miesiac="3", kwota="126,32")

    assert "Wpisano przychód PIT-8AR za 2025 r.: wiersz 17, miesiąc 3." in tekst_widoczny(poprawka.text), poprawka.text
    assert wiersze(ustawienia, "SELECT wiersz, miesiac, kwota FROM pit8ar_przychod") == [(17, 3, "126.32")]


def _zatwierdzona_lista_zlecenia(ustawienia, conn) -> None:
    """Zlecenie 200 zł wypłacone 20.11.2026 na zatwierdzonej liście z ryczałtem: źródło wiersza 6."""
    cfg = ustawienia.cfg
    kontekst = kontekst_testowy(reason="zasiew strony PIT-8AR", nip=cfg.firma_nip)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa(
        cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", naleznosc_umowy_tekst="200,00",
    )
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
    # Przychód za 2026 jest, więc odmowę daje koniec roku, a nie brak wpisów.
    _post(klient, csrf_sesji, "/pit8ar/wpisz", token=TOKEN + "w", rok="2026", wiersz="17", miesiac="3", kwota="126,32")
    monkeypatch.setattr(polecenia, "date", _DzisiajPrzedKoncemRoku)

    odp = _post(klient, csrf_sesji, "/pit8ar/zapisz", rok="2026")

    assert "komunikat-blad" in odp.text, odp.text
    assert "się nie skończył" in tekst_widoczny(odp.text)
    assert not list(ustawienia.cfg.sciezka("biezace").rglob("*PIT-8AR*.xml"))
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(1,)]
    assert liczba_dziennika(ustawienia, "pit8ar_zapisany") == 0


@pokrywa_mutacje("zapisz_pit8ar")
def test_pobranie_pit8ar_przed_koncem_roku_to_odmowa_bez_pliku(
    klient, konto, csrf_sesji, ustawienia, monkeypatch
):
    _post(klient, csrf_sesji, "/pit8ar/wpisz", token=TOKEN + "w", rok="2026", wiersz="17", miesiac="3", kwota="126,32")
    monkeypatch.setattr(polecenia, "date", _DzisiajPrzedKoncemRoku)

    odp = _post(klient, csrf_sesji, "/pit8ar/pobierz", rok="2026")

    assert "komunikat-blad" in odp.text, odp.text
    assert "się nie skończył" in tekst_widoczny(odp.text)
    assert not list(ustawienia.cfg.sciezka("biezace").rglob("*PIT-8AR*.xml"))
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(1,)]


@pokrywa_mutacje("zapisz_pit8ar")
def test_zapis_pit8ar_po_koncu_roku_zostawia_plik_i_wpis_dziennika(
    klient, konto, csrf_sesji, ustawienia, monkeypatch
):
    monkeypatch.setattr(polecenia, "date", _DzisiajPoKoncuRoku2025)
    _post(klient, csrf_sesji, "/pit8ar/wpisz", token=TOKEN + "w", rok="2025", wiersz="14", miesiac="3", kwota="1000,00")

    odp = _post(klient, csrf_sesji, "/pit8ar/zapisz", token=TOKEN + "z", rok="2025", terminowo="03:tak")

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text, odp.text
    assert "Zapisano PIT-8AR za 2025 r." in tekst_widoczny(odp.text)
    pliki = list(ustawienia.cfg.sciezka("biezace").glob("2025/pit8ar/*-PIT-8AR_2025.xml"))
    assert len(pliki) == 1
    xml = pliki[0].read_bytes()
    wpisy = wiersze(ustawienia, "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'pit8ar_zapisany'")
    assert [json.loads(w[0])["sha256"] for w in wpisy] == [hashlib.sha256(xml).hexdigest()]


@pokrywa_mutacje("zapisz_pit8ar")
def test_powtorka_pobrania_pit8ar_z_tym_samym_tokenem_oddaje_plik_z_nowymi_kwotami(
    klient, konto, csrf_sesji, ustawienia, monkeypatch
):
    # Wiersz 14, marzec: 1 000,00 zł to 190 zł (19 %). Wiersz 14, kwiecień: 500,00 zł to 95 zł.
    # Razem podatek 285 zł. Drugie pobranie tym samym tokenem ma oba miesiące, a nie stary plik.
    monkeypatch.setattr(polecenia, "date", _DzisiajPoKoncuRoku2025)
    _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2025", wiersz="14", miesiac="3", kwota="1000,00")
    pierwszy = _post(klient, csrf_sesji, "/pit8ar/pobierz", rok="2025", terminowo="03:tak,04:tak")
    _post(
        klient, csrf_sesji, "/pit8ar/wpisz", token=TOKEN_WPISU_KWIECIEN,
        rok="2025", wiersz="14", miesiac="4", kwota="500,00",
    )
    drugi = _post(klient, csrf_sesji, "/pit8ar/pobierz", rok="2025", terminowo="03:tak,04:tak")

    assert pierwszy.status_code == 200, pierwszy.text
    assert drugi.status_code == 200, drugi.text
    assert _pola(pierwszy.content)[168] == "190.00"
    assert _pola(drugi.content)[168] == "190.00"  # wiersz 14, marzec
    assert _pola(drugi.content)[169] == "95.00"  # wiersz 14, kwiecień
    assert drugi.content != pierwszy.content
    assert wiersze(ustawienia, "SELECT count(*) FROM pit8ar_przychod") == [(2,)]
    assert liczba_dziennika(ustawienia, "pit8ar_zapisany") == 2


@pokrywa_mutacje("zapisz_pit8ar")
def test_odmowa_zapisu_pit8ar_zwalnia_token_i_poprawka_przechodzi_tym_samym_tokenem(
    klient, konto, csrf_sesji, ustawienia, monkeypatch
):
    # Wiersz 14, marzec 2025: 1 000,00 zł to 190 zł. Zapis bez odpowiedzi o terminowości to odmowa z miesiącem 03.
    # Odmowa przychodzi przed zapisem, więc token się zwalnia: poprawiony formularz z tym samym tokenem zapisuje
    # plik, a nie wraca stara odmowa.
    monkeypatch.setattr(polecenia, "date", _DzisiajPoKoncuRoku2025)
    _post(klient, csrf_sesji, "/pit8ar/wpisz", rok="2025", wiersz="14", miesiac="3", kwota="1000,00")

    odmowa = _post(klient, csrf_sesji, "/pit8ar/zapisz", rok="2025")

    assert "komunikat-blad" in odmowa.text, odmowa.text
    assert "Za miesiące 03 (2025 r.) nie ma zapisanej wpłaty PIT-8AR" in tekst_widoczny(odmowa.text), odmowa.text
    assert liczba_dziennika(ustawienia, "pit8ar_zapisany") == 0

    poprawka = _post(klient, csrf_sesji, "/pit8ar/zapisz", rok="2025", terminowo="03:tak")

    assert "komunikat-blad" not in poprawka.text, poprawka.text
    assert "Zapisano PIT-8AR za 2025 r." in tekst_widoczny(poprawka.text), poprawka.text
    assert liczba_dziennika(ustawienia, "pit8ar_zapisany") == 1
    assert len(list(ustawienia.cfg.sciezka("biezace").rglob("*PIT-8AR*.xml"))) == 1


@pokrywa_mutacje("zapisz_pit8ar")
def test_zapis_pit8ar_bez_przeladowania_daje_wydruk_bez_nowego_tokenu(klient, konto, csrf_sesji, ustawienia, monkeypatch):
    # Wydruk i SHA-256 są tylko w tej odpowiedzi, więc widok się nie przeładowuje.
    monkeypatch.setattr(polecenia, "date", _DzisiajPoKoncuRoku2025)
    _post(klient, csrf_sesji, "/pit8ar/wpisz", token=TOKEN + "w", rok="2025", wiersz="14", miesiac="3", kwota="1000,00")

    odp = _post(klient, csrf_sesji, "/pit8ar/zapisz", token=TOKEN + "z", rok="2025", terminowo="03:tak")

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "Zapisano PIT-8AR za 2025 r." in tekst_widoczny(odp.text)
    bez_nowego_tokenu(odp.text)
