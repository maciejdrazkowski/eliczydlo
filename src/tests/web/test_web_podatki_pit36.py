"""Zeznanie PIT-36 (skala podatkowa) na stronie Podatki.

`POST /podatki/pit36-dane` zapisuje adres i małżonka (ta sama funkcja co okno
i CLI `podatki pit36-dane ustaw`), `POST /podatki/pit36-xml` zapisuje plik
zeznania (ta sama funkcja co CLI `podatki pit36-xml`). Oba POST-y idą przez
token jednorazowy: powtórka z tym samym tokenem nie wykonuje operacji drugi raz.
Spółka dostaje 404 przed zapisem, bo ekran Podatki jest tylko dla JDG.
"""

from __future__ import annotations

import re
from datetime import date

import pytest

from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.core.transakcja import transakcja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki import profil as podatki_profil
from tests.conftest import zasiej_pit11_bez_wyplat, zasiej_zbieg_tytulow
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import TOKEN, tekst_strony, zasiej_przychod

DANE_ADRESOWE = {
    "wojewodztwo": "mazowieckie",
    "powiat": "Testowy",
    "gmina": "Testowo",
    "miejscowosc": "Testowo",
    "kod_pocztowy": "00-001",
    "ulica": "Testowa",
    "nr_domu": "1",
    "nr_lokalu": "",
}


@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    """Zaliczka i składka liczą się tylko przy zbiegu tytułów (kod 05 10)."""
    zasiej_zbieg_tytulow(baza_ksiegowa)


@pytest.fixture
def skala(ustawienia, baza_ksiegowa):
    """Profil skali od 2026 i kompletny rok z przychodem: PIT-36 liczy się tylko na skali."""
    with transakcja(baza_ksiegowa):
        podatki_profil.zapisz(
            baza_ksiegowa,
            obowiazuje_od=date(2026, 1, 1),
            forma_opodatkowania="skala",
            status_vat="czynny",
            czestotliwosc_jpk="miesieczna",
            metoda_kasowa=False,
            kod_urzedu_skarbowego="0202",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )
    zasiej_przychod(ustawienia.cfg, baza_ksiegowa, rok_kompletny=True)
    zasiej_pit11_bez_wyplat(baza_ksiegowa, rok=2026)


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


def _dane(klient, csrf, token=TOKEN, **zmiany):
    return _post(klient, csrf, "/podatki/pit36-dane", token=token, rok="2026", **{**DANE_ADRESOWE, **zmiany})


@pokrywa_mutacje("zapisz_dane_pit36")
def test_dane_pit36_zapisuja_wiersz_i_pokazuja_potwierdzenie(klient, csrf_sesji, baza_ksiegowa):
    odp = _dane(klient, csrf_sesji)

    assert odp.status_code == 200, odp.text
    assert "Dane zeznania PIT-36 za 2026 zapisane." in tekst_strony(odp)
    wiersz = baza_ksiegowa.execute(
        "SELECT wojewodztwo, gmina, nr_domu, nr_lokalu, malzonek_identyfikator FROM zeznanie_pit36_dane WHERE rok = 2026"
    ).fetchone()
    # Pusty numer lokalu to brak lokalu (NULL), a brak małżonka to rozliczenie indywidualne.
    assert wiersz == ("mazowieckie", "Testowo", "1", None, None)


def test_formularz_strony_otwiera_sie_z_zapisanym_malzonkiem(klient, csrf_sesji, baza_ksiegowa):
    # Po zapisie strona pokazuje formularz z zapisanymi danymi, więc poprawka adresu nie wyśle między pustymi polami.
    odp = _dane(
        klient, csrf_sesji, token="pit36-dane-prefill",
        malzonek_nip="80010100109", malzonek_imie="Anna", malzonek_nazwisko="Testowa",
        malzonek_data_urodzenia="1982-03-04", malzonek_przychod="12000,00", malzonek_koszty="500,00",
        malzonek_zaliczka="1500", malzonek_skladki_spoleczne="1645,20",
    )
    assert odp.status_code == 200
    assert 'name="malzonek_imie" value="Anna"' in odp.text
    assert 'name="malzonek_skladki_spoleczne" value="1645,20"' in odp.text
    assert 'name="nr_domu" value="1"' in odp.text


def test_strona_wypelnia_stan_osobno_i_sposob_zaliczek(klient, csrf_sesji, baza_ksiegowa):
    """Strona wypełnia stan cywilny, kwoty małżonka osobno i sposób zaliczek zapisane za rok, tak jak okno.
    Zaznaczone usunięcie przy polach równych zapisanym przechodzi i kasuje dochód osobno."""
    malzonek = {
        "malzonek_nip": "1111111111",
        "malzonek_imie": "Anna",
        "malzonek_nazwisko": "Testowa",
        "malzonek_data_urodzenia": "1982-03-04",
        "malzonek_przychod": "0",
        "malzonek_koszty": "0",
        "malzonek_zaliczka": "0",
        "malzonek_skladki_spoleczne": "0",
    }
    odp = _dane(
        klient, csrf_sesji, token="pit36-dane-wypelnia", stan_cywilny="malzenstwo_caly_rok",
        malzonek_osobno_dochod="62000,00", malzonek_osobno_skladki_spoleczne="0,00",
        malzonek_sposob_zaliczek="kwartalne", **malzonek,
    )
    assert odp.status_code == 200, odp.text
    assert 'value="malzenstwo_caly_rok" selected' in odp.text
    assert 'value="kwartalne" selected' in odp.text
    assert 'name="malzonek_osobno_dochod" value="62000,00"' in odp.text
    assert 'name="malzonek_osobno_skladki_spoleczne" value="0,00"' in odp.text

    odp = _dane(
        klient, csrf_sesji, token="pit36-dane-usun-rowne", stan_cywilny="malzenstwo_caly_rok",
        malzonek_osobno_dochod="62000,00", malzonek_osobno_skladki_spoleczne="0,00",
        usun_malzonka_osobno="tak", **malzonek,
    )
    assert odp.status_code == 200, odp.text
    assert 'name="malzonek_osobno_dochod" value=""' in odp.text
    assert 'value="malzenstwo_caly_rok" selected' in odp.text


@pokrywa_mutacje("zapisz_dane_pit36")
def test_sposob_zaliczek_malzonka_z_formularza_idzie_do_wiersza(klient, csrf_sesji, baza_ksiegowa):
    # Małżonek z pełnym zestawem pól i wybranym sposobem: P_53 idzie z wartości "kwartalne".
    malzonek = {
        "malzonek_nip": "1111111111",
        "malzonek_imie": "Anna",
        "malzonek_nazwisko": "Testowa",
        "malzonek_data_urodzenia": "1982-03-04",
        "malzonek_przychod": "0",
        "malzonek_koszty": "0",
        "malzonek_zaliczka": "0",
        "malzonek_skladki_spoleczne": "0",
    }
    odp = _dane(klient, csrf_sesji, token="pit36-dane-sposob-0001", malzonek_sposob_zaliczek="kwartalne", **malzonek)
    assert odp.status_code == 200, odp.text
    sposob = "SELECT malzonek_sposob_zaliczek FROM zeznanie_pit36_dane WHERE rok = 2026"
    assert baza_ksiegowa.execute(sposob).fetchone() == ("kwartalne",)

    # Pole bez wyboru zostawia wpisany sposób; zapis danych nie wymusza nowego.
    odp = _dane(klient, csrf_sesji, token="pit36-dane-sposob-0002", **malzonek)
    assert odp.status_code == 200, odp.text
    assert baza_ksiegowa.execute(sposob).fetchone() == ("kwartalne",)


@pokrywa_mutacje("zapisz_dane_pit36")
def test_malzonek_w_polowie_odmawia_bez_zapisu(klient, csrf_sesji, baza_ksiegowa):
    odp = _dane(klient, csrf_sesji, token="pit36-dane-malzonek-polowa", malzonek_nip="1112223334")

    assert odp.status_code == 200
    assert "Dane małżonka są w komplecie" in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT count(*) FROM zeznanie_pit36_dane WHERE rok = 2026").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_dane_pit36")
def test_inne_dane_z_tym_samym_tokenem_to_nowy_zapis(klient, csrf_sesji, baza_ksiegowa):
    # Skrót danych w kluczu operacji: ten sam token z innym województwem to drugi zapis, a nie odtworzenie pierwszego.
    token = "pit36-dane-inne-0001"
    _dane(klient, csrf_sesji, token=token)

    odp = _dane(klient, csrf_sesji, token=token, wojewodztwo="łódzkie")

    assert odp.status_code == 200
    assert "Dane zeznania PIT-36 za 2026 zapisane." in tekst_strony(odp)
    assert baza_ksiegowa.execute("SELECT wojewodztwo FROM zeznanie_pit36_dane WHERE rok = 2026").fetchone() == (
        "łódzkie",
    )


@pokrywa_mutacje("zapisz_dane_pit36")
def test_ten_sam_formularz_z_tym_samym_tokenem_to_powtorka(klient, csrf_sesji, baza_ksiegowa):
    token = "pit36-dane-powtorka-0001"
    _dane(klient, csrf_sesji, token=token)

    odp = _dane(klient, csrf_sesji, token=token)

    assert odp.status_code == 200
    assert "nic nie zapisano drugi raz" in odp.text
    assert baza_ksiegowa.execute("SELECT count(*) FROM zeznanie_pit36_dane WHERE rok = 2026").fetchone() == (1,)


@pokrywa_mutacje("zapisz_dane_pit36")
def test_odmowa_malzonka_zwalnia_token_i_poprawiony_zapis_sie_wykonuje(klient, csrf_sesji, baza_ksiegowa):
    token = "pit36-dane-zwolnienie-0001"
    odmowa = _dane(klient, csrf_sesji, token=token, malzonek_nip="1112223334")
    assert "Dane małżonka są w komplecie" in tekst_strony(odmowa)
    assert baza_ksiegowa.execute("SELECT count(*) FROM zeznanie_pit36_dane WHERE rok = 2026").fetchone() == (0,)

    pelny = {
        "malzonek_nip": "1111111111",
        "malzonek_imie": "Anna",
        "malzonek_nazwisko": "Testowa",
        "malzonek_data_urodzenia": "1982-03-04",
        "malzonek_przychod": "0",
        "malzonek_koszty": "0",
        "malzonek_zaliczka": "0",
        "malzonek_skladki_spoleczne": "0",
        "malzonek_sposob_zaliczek": "kwartalne",
    }
    poprawka = _dane(klient, csrf_sesji, token=token, **pelny)
    assert "Dane zeznania PIT-36 za 2026 zapisane." in tekst_strony(poprawka)
    assert baza_ksiegowa.execute("SELECT count(*) FROM zeznanie_pit36_dane WHERE rok = 2026").fetchone() == (1,)


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_spolka_nie_dostaje_formularza_pit36(klient, csrf_sesji, baza_ksiegowa, forma_prawna):
    """Ekran Podatki jest tylko dla JDG: spółka dostaje 404, zanim cokolwiek zapisze."""
    odp = _dane(klient, csrf_sesji, token="pit36-dane-spolka-0001")

    assert odp.status_code == 404
    assert baza_ksiegowa.execute("SELECT count(*) FROM zeznanie_pit36_dane").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_dane_pit36")
def test_stan_cywilny_z_formularza_idzie_do_wiersza_i_pole_bez_wyboru_zostawia_go(klient, csrf_sesji, baza_ksiegowa):
    stan = "SELECT stan_cywilny FROM zeznanie_pit36_dane WHERE rok = 2026"
    odp = _dane(klient, csrf_sesji, token="pit36-dane-stan-0001", stan_cywilny="inny")
    assert odp.status_code == 200, odp.text
    assert baza_ksiegowa.execute(stan).fetchone() == ("inny",)

    # Pole bez wyboru zostawia zapisany stan; zapis danych adresowych go nie kasuje.
    odp = _dane(klient, csrf_sesji, token="pit36-dane-stan-0002")
    assert odp.status_code == 200, odp.text
    assert baza_ksiegowa.execute(stan).fetchone() == ("inny",)


@pokrywa_mutacje("zapisz_dane_pit36")
def test_stan_slub_w_trakcie_roku_z_formularza_zapisuje_sie(klient, csrf_sesji, baza_ksiegowa):
    stan = "SELECT stan_cywilny FROM zeznanie_pit36_dane WHERE rok = 2026"
    odp = _dane(klient, csrf_sesji, token="pit36-dane-slub-0001", stan_cywilny="slub_w_trakcie_roku")
    assert odp.status_code == 200, odp.text
    assert baza_ksiegowa.execute(stan).fetchone() == ("slub_w_trakcie_roku",)


@pokrywa_mutacje("zapisz_xml_pit36")
def test_xml_bez_danych_odmawia_i_nie_zapisuje_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa, skala):
    odp = _post(klient, csrf_sesji, "/podatki/pit36-xml", token="pit36-xml-bez-danych", rok="2026")

    assert odp.status_code == 200
    assert "Brak danych zeznania PIT-36 za 2026" in tekst_strony(odp)
    # Odmowa nie tworzy wiersza danych ani pliku: program nie zgaduje adresu.
    assert baza_ksiegowa.execute("SELECT count(*) FROM zeznanie_pit36_dane").fetchone()[0] == 0
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.xml"
    assert not plik.exists()


@pokrywa_mutacje("zapisz_xml_pit36")
def test_plik_xml_pit36_przechodzi_xsd_i_pokazuje_wydruk(klient, csrf_sesji, ustawienia, skala):
    assert _dane(klient, csrf_sesji).status_code == 200

    odp = _post(klient, csrf_sesji, "/podatki/pit36-xml", token="pit36-xml-plik-0001", rok="2026")

    assert odp.status_code == 200, odp.text
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.xml"
    assert plik.exists()
    assert WalidatorXSD(SCHEMATY_XSD_DOMYSLNE / "PIT-36(32)_v3-1E_schemat.xsd").waliduj(plik.read_bytes()).ok
    tekst = tekst_strony(odp)
    assert "2026-pit36.xml" in tekst
    assert "Podatek należny (poz. 306)" in tekst


def _formularz(html: str, akcja: str) -> dict[str, str]:
    """Ukryte pola formularza o podanym `action`, tak jak przeglądarka je wysyła."""
    poczatek = html.index(f'action="{akcja}"') if f'action="{akcja}"' in html else html.index(f'action="{akcja}?')
    koniec = html.index("</form>", poczatek)
    return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', html[poczatek:koniec]))


def test_ekran_podatki_prowadzi_odsylaczem_do_pobrania_xml(klient, csrf_sesji, ustawienia, skala):
    """Użytkownik idzie od ekranu Podatki do pobrania tylko przez odsyłacz i formularze ze stron,
    bez wpisywania adresu. Bez odsyłacza na ekranie ten test nie dochodzi do pobrania."""
    assert _dane(klient, csrf_sesji).status_code == 200

    ekran = klient.get("/podatki?okres=2026-09&rok=2026&karta=roczne")
    assert ekran.status_code == 200, ekran.text
    # Odsyłacz niesie rok podatkowy i miesiąc z nagłówka; cel zostaje ten sam, tylko z okresem.
    odsylacz = re.search(r'href="(/podatki/pit36-xml\?rok=2026(?:&amp;okres=[0-9]{4}-[0-9]{2})?)"', ekran.text)
    assert odsylacz is not None, "na ekranie podatków nie ma odsyłacza do XML PIT-36"

    strona = klient.get(odsylacz.group(1).replace("&amp;", "&"))
    assert strona.status_code == 200, strona.text
    zapis = klient.post("/podatki/pit36-xml", data=_formularz(strona.text, "/podatki/pit36-xml"))
    assert zapis.status_code == 200, zapis.text
    assert "Podatek należny (poz. 306)" in zapis.text

    pobranie = klient.post("/podatki/pit36-xml/pobierz", data=_formularz(zapis.text, "/podatki/pit36-xml/pobierz"))
    assert pobranie.status_code == 200, pobranie.text
    assert "2026-pit36.xml" in pobranie.headers["content-disposition"]


@pokrywa_mutacje("zapisz_wydruk_pit36")
def test_wydruk_pit36_zapisuje_plik_i_oddaje_go_do_pobrania(klient, csrf_sesji, ustawienia, skala):
    odp = _post(klient, csrf_sesji, "/podatki/wydruk-pit36", token="pit36-wydruk-0001", rok="2026")

    assert odp.status_code == 200, odp.text
    assert "2026-pit36.md" in odp.headers["content-disposition"]
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.md"
    assert plik.exists()
    assert odp.content == plik.read_bytes()
    assert b"PIT-36" in odp.content


MALZONEK = {
    "malzonek_nip": "80010100109",
    "malzonek_imie": "Anna",
    "malzonek_nazwisko": "Testowa",
    "malzonek_data_urodzenia": "1980-01-01",
    "malzonek_przychod": "20000,00",
    "malzonek_koszty": "250,00",
    "malzonek_zaliczka": "1000",
    "malzonek_skladki_spoleczne": "0,00",
}


def _pola_formularza(html: str, akcja: str) -> dict[str, str]:
    """Pola `input` z wartością w formularzu o podanym `action`, tak jak przeglądarka je wysyła: zaznaczony
    checkbox albo radio, niezaznaczonych nie."""
    poczatek = html.index(f'action="{akcja}"') if f'action="{akcja}"' in html else html.index(f'action="{akcja}?')
    koniec = html.index("</form>", poczatek)
    pola: dict[str, str] = {}
    for znacznik in re.findall(r"<input\b[^>]*>", html[poczatek:koniec]):
        nazwa = re.search(r'\sname="(\w+)"', znacznik)
        wartosc = re.search(r'\svalue="([^"]*)"', znacznik)
        if nazwa is None or wartosc is None:
            continue
        typ = re.search(r'\stype="(\w+)"', znacznik)
        if typ is not None and typ.group(1) in ("checkbox", "radio") and re.search(r"\schecked\b", znacznik) is None:
            continue
        pola[nazwa.group(1)] = wartosc.group(1)
    return pola


def test_pola_formularza_pomija_niezaznaczone_pola_wyboru():
    html = (
        '<form action="/x"><input type="checkbox" name="a" value="1">'
        '<input type="radio" name="b" value="2" checked><input type="text" name="c" value="3"></form>'
    )
    assert _pola_formularza(html, "/x") == {"b": "2", "c": "3"}


def test_zmiana_adresu_na_stronie_zachowuje_malzonka(klient, csrf_sesji, baza_ksiegowa, skala):
    """Formularz startuje z zapisanymi danymi, więc poprawka numeru domu wysłana ze strony nie kasuje
    małżonka (wspólne rozliczenie zostaje wspólne). Przed poprawką pola były puste i zapis tworzył
    rozliczenie indywidualne."""
    assert _dane(klient, csrf_sesji, token="pit36-dane-malzonek-0001", **MALZONEK).status_code == 200

    ekran = klient.get("/podatki?okres=2026-09&rok=2026&karta=roczne")
    assert ekran.status_code == 200, ekran.text
    pola = _pola_formularza(ekran.text, "/podatki/pit36-dane")
    assert pola["malzonek_nip"] == MALZONEK["malzonek_nip"]
    assert pola["nr_domu"] == DANE_ADRESOWE["nr_domu"]
    pola["nr_domu"] = "7"

    odp = klient.post("/podatki/pit36-dane", data=pola)

    assert odp.status_code == 200, odp.text
    # Wiersz z połączenia to sqlite3.Row, a Row nie równa się krotce: porównujemy te same wartości po tuple.
    wiersz = baza_ksiegowa.execute(
        "SELECT nr_domu, malzonek_identyfikator FROM zeznanie_pit36_dane WHERE rok = 2026"
    ).fetchone()
    assert tuple(wiersz) == ("7", "80010100109")
