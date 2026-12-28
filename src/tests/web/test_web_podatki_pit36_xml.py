"""Zeznanie PIT-36(32) XML na stronie: ulgi (migracja 0218) i plik zeznania.

`POST /podatki/pit36-xml/ulga` i `.../ulga/usun` wołają te same funkcje co CLI
`podatki pit36-ulgi` i okno (`dodaj_ulge_pit36`, `usun_ulge_pit36`), a każdy zapis
ulgi trafia do `dziennik_zdarzen` (`ulga_pit36_dodana`, `ulga_pit36_usunieta`).
`POST /podatki/pit36-xml` zapisuje plik zeznania (`zapisz_xml_pit36`). Test mutujący
sprawdza wiersz w bazie, na dysku albo liczbę wpisów dziennika; odmowa domeny to
409 bez wiersza i bez wpisu w dzienniku.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import profil as podatki_profil
from tests.conftest import zasiej_pit11_bez_wyplat
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_miesiaca import TOKEN, zasiej_przychod

ROK = "2026"


@pytest.fixture(autouse=True)
def _zbieg_tytulow(baza_ksiegowa):
    from tests.conftest import zasiej_zbieg_tytulow

    zasiej_zbieg_tytulow(baza_ksiegowa)


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


def _wpisy_dziennika(baza_ksiegowa, operacja: str) -> int:
    return baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)
    ).fetchone()[0]


def _dziecko(**zmiany):
    pola = {
        "rodzaj": "dziecko",
        "rok": ROK,
        "imie": "Jan",
        "nazwisko": "Testowy",
        "data_urodzenia": "2015-05-01",
        "pesel": "",
        "miesiace": "12",
        "odlicza": "podatnik",
    }
    pola.update(zmiany)
    return pola


def test_strona_zeznania_pit36_pokazuje_sekcje_ulg(klient, csrf_sesji):
    odp = klient.get(f"/podatki/pit36-xml?rok={ROK}")

    assert odp.status_code == 200, odp.text
    assert "Ulgi i odliczenia za 2026" in odp.text
    assert "Brak dzieci." in odp.text


@pokrywa_mutacje("dodaj_ulge_pit36")
def test_dziecko_zapisuje_sie_w_tabeli_i_wraca_na_strone(klient, csrf_sesji, baza_ksiegowa):
    odp = _post(klient, csrf_sesji, "/podatki/pit36-xml/ulga", **_dziecko())

    assert odp.status_code == 200, odp.text
    assert "Zapisano ulgę (dziecko)" in odp.text
    wiersze = baza_ksiegowa.execute(
        "SELECT imie, miesiace, odlicza FROM zeznanie_pit36_dziecko WHERE rok = ?", (int(ROK),)
    ).fetchall()
    assert wiersze == [("Jan", 12, "podatnik")]
    assert _wpisy_dziennika(baza_ksiegowa, "ulga_pit36_dodana") == 1


def test_formularz_ulgi_nie_ma_domyslnego_odlicza_ani_kraju(klient, csrf_sesji):
    """Lista „Odlicza” zaczyna się od pustej pozycji „wybierz”, a pole kraju jest puste. Program nie wpisuje za
    użytkownika ani „podatnik”, ani „PL”."""
    tekst = klient.get(f"/podatki/pit36-xml?rok={ROK}").text

    assert '<select name="odlicza"><option value="">wybierz</option><option value="podatnik">' in tekst
    assert '<input name="kraj">' in tekst


@pokrywa_mutacje("dodaj_ulge_pit36")
def test_dziecko_bez_wyboru_odlicza_odmawia_i_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    """Dziecko bez pola „odlicza” to odmowa usługi przed zapisem: bez wiersza i bez wpisu w dzienniku. Dawniej trasa
    wpisywała „podatnik” po cichu."""
    dane = _dziecko()
    del dane["odlicza"]

    odp = _post(klient, csrf_sesji, "/podatki/pit36-xml/ulga", **dane)

    assert "Ulgę na dziecko odlicza" in odp.text, odp.text
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM zeznanie_pit36_dziecko WHERE rok = ?", (int(ROK),)
    ).fetchone()[0] == 0
    assert _wpisy_dziennika(baza_ksiegowa, "ulga_pit36_dodana") == 0


@pokrywa_mutacje("dodaj_ulge_pit36")
def test_darowizna_bez_kraju_odmawia_i_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    """Kraj obdarowanego nie ma domyślnej wartości „PL”: pusty kraj to odmowa usługi, bez wiersza darowizny."""
    odp = _post(
        klient,
        csrf_sesji,
        "/podatki/pit36-xml/ulga",
        rodzaj="darowizna",
        rok=ROK,
        rodzaj_darowizny="pozytku",
        nazwa="Fundacja Testowa",
        identyfikator="1234567890",
        kwota="100,00",
    )

    assert "Kod kraju obdarowanego" in odp.text, odp.text
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM zeznanie_pit36_darowizna WHERE rok = ?", (int(ROK),)
    ).fetchone()[0] == 0


@pokrywa_mutacje("dodaj_ulge_pit36")
def test_wplaty_ikze_ponad_limit_odmawiaja_i_nie_zapisuja_nadwyzki(klient, csrf_sesji, baza_ksiegowa):
    _post(
        klient,
        csrf_sesji,
        "/podatki/pit36-xml/ulga",
        rodzaj="ikze",
        rok=ROK,
        data_wplaty="2026-03-01",
        kwota="16000,00",
    )

    odp = _post(
        klient,
        csrf_sesji,
        "/podatki/pit36-xml/ulga",
        token="ulga-ikze-nadwyzka-0002",
        rodzaj="ikze",
        rok=ROK,
        data_wplaty="2026-09-01",
        kwota="957,01",
    )

    assert odp.status_code == 409, odp.text
    assert "16956" in odp.text
    liczba = baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM zeznanie_pit36_ikze_wplata WHERE rok = ?", (int(ROK),)
    ).fetchone()[0]
    assert liczba == 1
    # Odmowa nie zostawia wpisu: w dzienniku jest tylko pierwsza, przyjęta wpłata.
    assert _wpisy_dziennika(baza_ksiegowa, "ulga_pit36_dodana") == 1


@pokrywa_mutacje("dodaj_ulge_pit36")
def test_odmowa_limitu_zwalnia_token_i_mniejsza_wplata_sie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    token = "ulga-ikze-zwolnienie-0001"
    _post(
        klient,
        csrf_sesji,
        "/podatki/pit36-xml/ulga",
        rodzaj="ikze",
        rok=ROK,
        data_wplaty="2026-03-01",
        kwota="16000,00",
    )
    odmowa = _post(
        klient,
        csrf_sesji,
        "/podatki/pit36-xml/ulga",
        token=token,
        rodzaj="ikze",
        rok=ROK,
        data_wplaty="2026-09-01",
        kwota="957,01",
    )
    assert odmowa.status_code == 409 and "16956" in odmowa.text, odmowa.text

    odp = _post(
        klient,
        csrf_sesji,
        "/podatki/pit36-xml/ulga",
        token=token,
        rodzaj="ikze",
        rok=ROK,
        data_wplaty="2026-09-01",
        kwota="500,00",
    )
    assert odp.status_code == 200, odp.text
    liczba = baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM zeznanie_pit36_ikze_wplata WHERE rok = ?", (int(ROK),)
    ).fetchone()[0]
    assert liczba == 2


@pokrywa_mutacje("dodaj_ulge_pit36")
def test_powtorka_tokenu_nie_dopisuje_drugiej_wplaty_ikze(klient, csrf_sesji, baza_ksiegowa):
    # Odświeżenie strony ponawia POST z tym samym tokenem. Wpłata 1 000,00 zł ma być zapisana raz,
    # a nie dwa razy (2 000,00 zł w limicie 16 956 zł).
    for _ in range(2):
        _post(
            klient,
            csrf_sesji,
            "/podatki/pit36-xml/ulga",
            token="ulga-ikze-powtorka-0001",
            rodzaj="ikze",
            rok=ROK,
            data_wplaty="2026-03-01",
            kwota="1000,00",
        )

    liczba = baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM zeznanie_pit36_ikze_wplata WHERE rok = ?", (int(ROK),)
    ).fetchone()[0]
    assert liczba == 1
    assert _wpisy_dziennika(baza_ksiegowa, "ulga_pit36_dodana") == 1


@pokrywa_mutacje("usun_ulge_pit36")
def test_odmowa_usuniecia_zwalnia_token_i_poprawne_usuniecie_sie_wykonuje(klient, csrf_sesji, baza_ksiegowa):
    _post(
        klient,
        csrf_sesji,
        "/podatki/pit36-xml/ulga",
        rodzaj="darowizna",
        rok=ROK,
        rodzaj_darowizny="pozytku",
        nazwa="Fundacja Testowa",
        identyfikator="1234567890",
        kraj="PL",
        kwota="100,00",
    )
    (numer,) = baza_ksiegowa.execute(
        "SELECT id FROM zeznanie_pit36_darowizna WHERE rok = ?", (int(ROK),)
    ).fetchone()
    token = "ulga-usun-zwolnienie-0001"
    _post(klient, csrf_sesji, "/podatki/pit36-xml/ulga/usun", token=token, rok=ROK, rodzaj="darowizna", id_wpisu="99999")
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM zeznanie_pit36_darowizna WHERE rok = ?", (int(ROK),)
    ).fetchone()[0] == 1

    odp = _post(klient, csrf_sesji, "/podatki/pit36-xml/ulga/usun", token=token, rok=ROK, rodzaj="darowizna", id_wpisu=str(numer))
    assert odp.status_code == 200, odp.text
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM zeznanie_pit36_darowizna WHERE rok = ?", (int(ROK),)
    ).fetchone()[0] == 0


@pokrywa_mutacje("usun_ulge_pit36")
def test_usuniecie_darowizny_kasuje_wiersz(klient, csrf_sesji, baza_ksiegowa):
    _post(
        klient,
        csrf_sesji,
        "/podatki/pit36-xml/ulga",
        rodzaj="darowizna",
        rok=ROK,
        rodzaj_darowizny="pozytku",
        nazwa="Fundacja Testowa",
        identyfikator="1234567890",
        kraj="PL",
        kwota="100,00",
    )
    (numer,) = baza_ksiegowa.execute(
        "SELECT id FROM zeznanie_pit36_darowizna WHERE rok = ?", (int(ROK),)
    ).fetchone()

    odp = _post(klient, csrf_sesji, "/podatki/pit36-xml/ulga/usun", rok=ROK, rodzaj="darowizna", id_wpisu=str(numer))

    assert odp.status_code == 200, odp.text
    pozostalo = baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM zeznanie_pit36_darowizna WHERE rok = ?", (int(ROK),)
    ).fetchone()[0]
    assert pozostalo == 0
    assert _wpisy_dziennika(baza_ksiegowa, "ulga_pit36_usunieta") == 1


@pokrywa_mutacje("zapisz_xml_pit36")
def test_bez_danych_zeznania_odmawia_i_nie_zapisuje_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    odp = _post(klient, csrf_sesji, "/podatki/pit36-xml", rok=ROK)

    assert odp.status_code == 200, odp.text
    assert "Brak danych zeznania PIT-36 za 2026" in odp.text
    plik: Path = ustawienia.cfg.sciezka("biezace") / ROK / "deklaracje" / f"{ROK}-pit36.xml"
    assert not plik.exists()
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zeznanie_pit36_dane").fetchone()[0] == 0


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


def _formularz(html: str, akcja: str) -> dict[str, str]:
    """Ukryte pola formularza o podanym `action`, tak jak przeglądarka je wysyła."""
    poczatek = html.index(f'action="{akcja}"')
    koniec = html.index("</form>", poczatek)
    return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', html[poczatek:koniec]))


@pytest.fixture
def zeznanie(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Profil skali od 2026, rok kompletny i dane adresowe zapisane przez stronę. Dzięki temu zapis
    zeznania przechodzi i pobranie dochodzi do porównania SHA-256."""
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
    odp = _post(klient, csrf_sesji, "/podatki/pit36-dane", token="pit36-pobierz-dane-0001", rok=ROK, **DANE_ADRESOWE)
    assert odp.status_code == 200, odp.text


@pokrywa_mutacje("zapisz_xml_pit36")
def test_pobranie_z_dobrym_skrotem_oddaje_zapisany_plik(klient, csrf_sesji, ustawienia, zeznanie):
    zapis = _post(klient, csrf_sesji, "/podatki/pit36-xml", token="pit36-xml-pobranie-0001", rok=ROK)
    assert zapis.status_code == 200, zapis.text
    plik: Path = ustawienia.cfg.sciezka("biezace") / ROK / "deklaracje" / f"{ROK}-pit36.xml"

    pobranie = klient.post("/podatki/pit36-xml/pobierz", data=_formularz(zapis.text, "/podatki/pit36-xml/pobierz"))

    assert pobranie.status_code == 200, pobranie.text
    assert pobranie.content == plik.read_bytes()
    assert f"{ROK}-pit36.xml" in pobranie.headers["content-disposition"]


@pokrywa_mutacje("zapisz_xml_pit36")
def test_pobranie_ze_zlym_skrotem_nie_oddaje_pliku(klient, csrf_sesji, ustawienia, zeznanie):
    # Dane są, więc zapis przechodzi i dopiero porównanie SHA-256 odmawia. Plik zostaje zapisany
    # na nowo, ale nie leci do przeglądarki.
    odp = _post(
        klient,
        csrf_sesji,
        "/podatki/pit36-xml/pobierz",
        token="pit36-pobierz-zly-0001",
        rok=ROK,
        sha256="0" * 64,
    )

    plik: Path = ustawienia.cfg.sciezka("biezace") / ROK / "deklaracje" / f"{ROK}-pit36.xml"

    assert odp.status_code == 409, odp.text
    assert "inny SHA-256" in odp.text
    assert odp.headers.get("content-disposition") is None
    assert plik.is_file()


def test_rodzaj_darowizny_odbudowy_ma_ustawowy_zakres(klient, csrf_sesji):
    """Lit. e art. 26 ust. 1 pkt 9 PIT obejmuje wyłącznie odbudowę Pałacu Saskiego, Pałacu Brühla i kamienic
    przy Królewskiej w Warszawie. Etykieta nie może sugerować każdego zabytku."""
    tekst = klient.get(f"/podatki/pit36-xml?rok={ROK}").text

    assert 'value="odbudowy">odbudowa Pałacu Saskiego, Pałacu Brühla i kamienic przy Królewskiej</option>' in tekst
    assert "odbudowy zabytków" not in tekst
