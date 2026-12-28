"""Miesiąc w nagłówku strony: jeden wybór dla wszystkich ekranów miesięcznych.

Zegar strony ustawiony na 14.12.2026: bez `?okres=` nagłówek pokazuje listopad 2026,
czyli ostatni zakończony miesiąc. Nagłówek czytany jest z elementu `okres-naglowka`,
a odsyłacze menu niosą ten sam miesiąc w `?okres=`. Formularze POST niosą miesiąc
w adresie akcji (`action` i `hx-post`), nie w ukrytym polu.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

import eliczydlo
from eliczydlo.uslugi.pulpit import NAPIS_KOMPLETNOSCI_NIE_LICZONEJ
from tests.web.dane_faktur import TOKEN, wstaw_fakture_zakupu

_STYL = Path(eliczydlo.__file__).parent / "web" / "static" / "styl.css"


def _naglowek(odpowiedz) -> str:
    trafienie = re.search(r'id="okres-naglowka"[^>]*>([^<]*)<', odpowiedz.text)
    assert trafienie is not None, "strona nie ma nagłówka okresu"
    return trafienie.group(1).strip()


@pytest.fixture
def zegar_14_grudnia(zegar):
    zegar.teraz = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    return zegar


@pytest.fixture
def zegar_10_stycznia(zegar):
    zegar.teraz = datetime(2027, 1, 10, 10, 0, 0, tzinfo=UTC)
    return zegar


def _menu(tekst: str) -> str:
    poczatek = tekst.index('<nav id="menu"')
    return tekst[poczatek : tekst.index("</nav>", poczatek)]


def _formularze_post(tekst: str) -> list[str]:
    """Znaczniki `<form>` z `method="post"`, bez formularza wylogowania."""
    return [
        znacznik
        for znacznik in re.findall(r"<form\b[^>]*>", tekst)
        if re.search(r'method="post"', znacznik, re.I) and 'action="/wyloguj"' not in znacznik
    ]


def test_bez_okresu_naglowek_pokazuje_ostatni_zakonczony_miesiac(zegar_14_grudnia, klient, csrf_sesji):
    odpowiedz = klient.get("/bank")
    assert odpowiedz.status_code == 200
    assert _naglowek(odpowiedz) == "listopad 2026"


def test_okres_z_zapytania_zmienia_naglowek_i_odsylacze(zegar_14_grudnia, klient, csrf_sesji):
    odpowiedz = klient.get("/bank?okres=2026-10")
    assert odpowiedz.status_code == 200
    assert _naglowek(odpowiedz) == "październik 2026"
    assert "?okres=2026-10" in odpowiedz.text
    assert klient.get("/bank?okres=2026-13").status_code == 400


def test_odmowa_zapisu_na_ekranie_banku_zostawia_miesiac_z_adresu(zegar_14_grudnia, klient, csrf_sesji):
    odpowiedz = klient.post(
        "/bank/mt940?okres=2026-09",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN},
        files={"plik": ("wyciag.sta", b"to nie jest wyciag", "application/octet-stream")},
    )
    assert _naglowek(odpowiedz) == "wrzesień 2026"
    assert "?okres=2026-09" in odpowiedz.text


def test_lista_zakupow_bez_parametrow_bierze_rok_z_naglowka(zegar_10_stycznia, klient, csrf_sesji, baza_ksiegowa):
    wstaw_fakture_zakupu(baza_ksiegowa, numer="FV/ZAKUP/GRUDZIEN", data_wystawienia="2026-12-03")
    odpowiedz = klient.get("/faktury-zakup")
    assert odpowiedz.status_code == 200
    assert _naglowek(odpowiedz) == "grudzień 2026"
    assert "FV/ZAKUP/GRUDZIEN" in odpowiedz.text


@pytest.mark.parametrize(
    ("adres", "okres"),
    [("/bank?okres=2025-12", "2025-12"), ("/bank", "2026-11")],
)
def test_kazdy_odsylacz_menu_niesie_okres(zegar_14_grudnia, klient, csrf_sesji, adres, okres):
    odpowiedz = klient.get(adres)
    assert odpowiedz.status_code == 200
    # Marka (przełącznik podmiotu) i przycisk zamknięcia menu to nie pozycje nawigacji.
    pozycje = [
        href
        for href in re.findall(r'<a href="([^"]*)"', _menu(odpowiedz.text))
        if href.startswith("/") and href != "/centrum/podmioty"
    ]
    assert len(pozycje) >= 10
    assert all(href.endswith(f"?okres={okres}") for href in pozycje), [
        href for href in pozycje if not href.endswith(f"?okres={okres}")
    ]


# Ekrany miesięczne z formularzami POST.
MIESIECZNE_EKRANY = (
    "/bank",
    "/wysylki",
    "/podsumowanie",
    "/podatki",
    "/vat-jpk",
    "/vat-ue",
    "/zamkniecie",
    "/dra-rca-platnika",
)


@pytest.mark.parametrize("sciezka", MIESIECZNE_EKRANY)
def test_formularze_post_niosa_miesiac_w_adresie_akcji(zegar_14_grudnia, klient, csrf_sesji, sciezka):
    """Każdy formularz POST na ekranie miesięcznym wysyła do adresu z `?okres=` tej strony, także przez HTMX.
    Ukrytego pola z miesiącem już nie ma: jedna droga przenoszenia miesiąca."""
    odpowiedz = klient.get(f"{sciezka}?okres=2026-10")
    assert odpowiedz.status_code == 200
    formularze = _formularze_post(odpowiedz.text)
    assert formularze, "strona miesięczna bez formularzy POST"
    for znacznik in formularze:
        adresy = re.findall(r'(?:action|hx-post)="([^"]*)"', znacznik)
        assert adresy, znacznik
        assert all("okres=2026-10" in adres for adres in adresy), znacznik


def test_nowa_faktura_bez_jawnego_roku_bierze_rok_zegara(zegar_10_stycznia, klient, csrf_sesji):
    """Lista faktur pokazuje rok miesiąca z nagłówka. „Nowa faktura” niesie miesiąc z nagłówka, a rok tylko wtedy, gdy wybrano go jawnie."""
    lista = klient.get("/faktury-sprzedaz")
    assert lista.status_code == 200
    assert re.search(r'href="/faktury-sprzedaz/nowa\?okres=\d{4}-\d{2}"', lista.text)
    formularz = klient.get("/faktury-sprzedaz/nowa")
    assert formularz.status_code == 200
    assert "Faktura za rok 2027" in formularz.text


def test_nowa_faktura_z_jawnym_rokiem_niesie_rok_listy(zegar_10_stycznia, klient, csrf_sesji):
    lista = klient.get("/faktury-sprzedaz?rok=2026")
    assert lista.status_code == 200
    assert re.search(r'href="/faktury-sprzedaz/nowa\?rok=2026&amp;okres=\d{4}-\d{2}"', lista.text)


@pytest.mark.parametrize("sciezka", ["/kontrahenci", "/skrzynka", "/dokumenty"])
def test_ekrany_z_okresem_biora_miesiac_z_adresu(zegar_14_grudnia, klient, csrf_sesji, sciezka):
    odpowiedz = klient.get(f"{sciezka}?okres=2026-09")
    assert odpowiedz.status_code == 200
    assert _naglowek(odpowiedz) == "wrzesień 2026"


def test_dokumenty_bez_okresu_pokazuja_ostatni_zakonczony_miesiac(zegar_14_grudnia, klient, csrf_sesji):
    odpowiedz = klient.get("/dokumenty")
    assert odpowiedz.status_code == 200
    assert _naglowek(odpowiedz) == "listopad 2026"


def test_krok_procesu_niesie_miesiac_do_dokumentow(zegar_14_grudnia, klient, csrf_sesji):
    odpowiedz = klient.get("/bank?okres=2026-09")
    assert odpowiedz.status_code == 200
    assert 'href="/dokumenty?okres=2026-09"' in odpowiedz.text


def test_wybor_roku_niesie_miesiac_z_naglowka(zegar_14_grudnia, klient, csrf_sesji):
    odpowiedz = klient.get("/ksiega?okres=2026-10")
    assert odpowiedz.status_code == 200
    odsylacze = re.findall(r'href="\?rok=[^"]*"', odpowiedz.text)
    assert odsylacze, "wybór roku bez odsyłaczy"
    assert all("okres=2026-10" in odsylacz for odsylacz in odsylacze), odsylacze


@pytest.mark.parametrize("sciezka", ["/zamkniecie", "/zamkniecia", "/dokumenty", "/vat-ue"])
def test_okres_bez_regul_nie_daje_500(zegar_14_grudnia, klient, csrf_sesji, sciezka):
    """Miesiąc z roku, którego rejestr reguł nie zna, nie kończy się 500: strona pokazuje się albo odmawia czytelnie."""
    odpowiedz = klient.get(f"{sciezka}?okres=2025-12")
    assert odpowiedz.status_code < 500, odpowiedz.status_code
    assert _naglowek(odpowiedz) == "grudzień 2025"


@pytest.mark.parametrize(
    ("sciezka", "oczekiwany"),
    [
        ("/sme", 'value="2026" selected'),
        ("/podatki-lokalne", "Wpisane za 2026 r."),
    ],
)
def test_ekrany_roczne_biora_rok_z_naglowka(zegar_10_stycznia, klient, csrf_sesji, sciezka, oczekiwany):
    """Styczeń 2027: nagłówek pokazuje grudzień 2026, więc ekrany roczne pokazują 2026, nie rok zegara."""
    odpowiedz = klient.get(sciezka)
    assert odpowiedz.status_code == 200
    assert oczekiwany in odpowiedz.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_estonski_bierze_rok_z_naglowka_na_spolce(zegar_10_stycznia, klient, csrf_sesji, forma_prawna):
    """Estoński CIT jest ekranem ksiąg handlowych, więc test idzie na spółce; rok z nagłówka to 2026."""
    odpowiedz = klient.get("/estonski")
    assert odpowiedz.status_code == 200
    assert 'name="rok" value="2026"' in odpowiedz.text


def test_pulpit_liczy_luki_dla_roku_zakonczonego(zegar_10_stycznia, klient, csrf_sesji):
    odpowiedz = klient.get("/")
    assert odpowiedz.status_code == 200
    assert NAPIS_KOMPLETNOSCI_NIE_LICZONEJ not in odpowiedz.text


def test_gorny_wiersz_ma_firme_strzalki_i_miesiac(zegar_14_grudnia, klient, csrf_sesji):
    odpowiedz = klient.get("/bank?okres=2026-10")
    assert odpowiedz.status_code == 200
    wiersz = re.search(r'<div class="gorny-wiersz">(.*?)</div>\s*<div class="naglowek-strony">', odpowiedz.text, re.S)
    assert wiersz is not None, "brak górnego wiersza z firmą i miesiącem"
    assert 'id="okres-naglowka"' in wiersz.group(1)
    assert "‹" in wiersz.group(1) and "›" in wiersz.group(1)


def test_style_gornego_wiersza_i_dotyk_44_px():
    css = _STYL.read_text(encoding="utf-8")
    assert re.search(r"\.gorny-wiersz\s*\{[^}]*height:\s*48px", css), "brak wysokości 48 px"
    assert re.search(r"\.okres-naglowka a\s*\{[^}]*min-height:\s*44px", css), "strzałki poniżej 44 px"
    assert re.search(r"\.okres-naglowka a\s*\{[^}]*min-width:\s*44px", css), "strzałki węższe niż 44 px"


_OKRES_TESTOWY = "2026-10"


# Nawigacja, której adresy celowo wskazują na inny miesiąc: strzałki ‹ › nagłówka (`okres-naglowka`)
# i przełącznik roku z dwunastoma miesiącami (`wybor-miesiaca`). Wyjmowane po elemencie `nav`, nie po adresie.
_NAWIGACJA_INNEGO_MIESIACA = re.compile(
    r'<nav class="(?:okres-naglowka|wybor-miesiaca)"[^>]*>.*?</nav>', re.S
)


def _wewnetrzne_adresy(tekst: str) -> list[str]:
    """Wartości `href`, `action`, `hx-post` i `hx-get` wskazujące na ścieżki podmiotu (bez statyki i wylogowania).
    Nawigacja po miesiącach (`_NAWIGACJA_INNEGO_MIESIACA`) jest pomijana, reszta strony idzie w sprawdzenie."""
    tekst = _NAWIGACJA_INNEGO_MIESIACA.sub("", tekst)
    adresy = re.findall(r'(?:href|action|hx-post|hx-get)="([^"]*)"', tekst)
    return [
        adres
        for adres in adresy
        if adres.startswith("/")
        and not adres.startswith("//")
        and not adres.startswith("/static")
        and adres != "/wyloguj"
    ]


def test_kazdy_wewnetrzny_adres_na_ekranie_miesiecznym_niesie_okres(klient, csrf_sesji, ustawienia):
    """Odsyłacze, formularze i fragmenty HTMX wiodą do tego samego miesiąca co nagłówek. Idzie po ekranach
    menu podmiotu, a adres bez `okres=` to błąd: po kliknięciu nagłówek wracałby do miesiąca startowego."""
    import sqlite3

    from eliczydlo.web import ekrany

    menu = ekrany.menu_dla(ustawienia.cfg, sqlite3.connect(":memory:"), "/", klient.app.state.rejestr, okres=_OKRES_TESTOWY)
    sciezki = sorted({z.sciezka for p in menu for z in p.zakladki})
    assert sciezki, "menu podmiotu jest puste"
    gubiace: dict[str, list[str]] = {}
    for sciezka in sciezki:
        odpowiedz = klient.get(f"{sciezka}?okres={_OKRES_TESTOWY}")
        assert odpowiedz.status_code == 200, (sciezka, odpowiedz.status_code)
        # Miesiąc z nagłówka musi być w każdym adresie. Zakładka roku niesie inny rok, więc rok w adresie nie jest sprawdzany.
        miesiac = _OKRES_TESTOWY[5:]
        brak = [
            adres
            for adres in _wewnetrzne_adresy(odpowiedz.text)
            if not re.search(rf"okres=\d{{4}}-{miesiac}(?!\d)", adres)
        ]
        if brak:
            gubiace[sciezka] = sorted(set(brak))
    assert not gubiace, gubiace


def test_zamkniecia_wybor_roku_nie_zostawia_miesiaca_z_innego_roku(zegar_14_grudnia, klient, csrf_sesji):
    """Zakładka roku 2026 z miesiącem 2025-12 w adresie: sekcja miesiąca i nagłówek zostają w roku 2026."""
    odpowiedz = klient.get("/zamkniecia?rok=2026&okres=2025-12")
    assert odpowiedz.status_code == 200
    # Miesiąc 12 zostaje, rok idzie za wyborem: grudzień 2026, nie grudzień 2025.
    assert _naglowek(odpowiedz) == "grudzień 2026"


def test_ryczalt_po_zapisie_pokazuje_rok_okresu_nie_zegara(zegar_10_stycznia, klient, csrf_sesji):
    """10.01.2027, nagłówek grudzień 2026. Zapis przychodu z tego miesiąca odświeża stronę w roku 2026, nie 2027."""
    odpowiedz = klient.post(
        "/ryczalt/przychod?okres=2026-12",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "ryczalt-okres-test",
            "data": "2026-12-20",
            "kwota": "1000,00",
            "punkt": "1",
            "dowod": "FV/2026/12",
        },
    )
    assert "Ewidencja — 2026" in odpowiedz.text
    assert "Ewidencja — 2027" not in odpowiedz.text


def test_dokumenty_przy_odmowie_nie_pokazuja_czystego_wyniku(zegar_14_grudnia, klient, csrf_sesji, monkeypatch):
    """Odczyt kroku 1 odmawia (wymuszone), a strona pokazuje tę odmowę, nie „bez uwag” ani „nie znalazł nieprawidłowości”.
    Bez warunków: odmowa musi być w odpowiedzi, a czystego wyniku nie ma wcale."""
    from eliczydlo.klienci import polecenia

    def odmowa_testowa(*_args, **_kwargs):
        raise ValueError("odmowa testowa")

    monkeypatch.setattr(polecenia, "pobierz_stan_rozliczenia_miesiaca", odmowa_testowa)
    odpowiedz = klient.get("/dokumenty?okres=2026-10")
    assert odpowiedz.status_code == 200
    assert "odmowa testowa" in odpowiedz.text
    assert "bez uwag" not in odpowiedz.text
    assert "nie znalazł nieprawidłowości" not in odpowiedz.text


def test_zakladki_lat_importu_historii_niosa_miesiac_naglowka(zegar_14_grudnia, klient, csrf_sesji):
    """Zakładki lat na imporcie historii prowadzą do tego samego miesiąca co nagłówek, nie do miesiąca startowego."""
    odpowiedz = klient.get("/import-historii?okres=2026-03")
    assert odpowiedz.status_code == 200
    # Strzałki ‹ › nagłówka wskazują na sąsiednie miesiące; sprawdzane są zakładki lat, czyli reszta strony.
    tekst = _NAWIGACJA_INNEGO_MIESIACA.sub("", odpowiedz.text)
    adresy = re.findall(r'href="(/import-historii[^"]*)"', tekst)
    assert adresy, "na imporcie nie ma zakładek lat"
    gubiace = [a for a in adresy if "okres=2026-03" not in a]
    assert not gubiace, gubiace


def test_remanenty_wybor_roku_idzie_za_rokiem_okresu_nie_zegara(zegar_10_stycznia, klient, csrf_sesji):
    """10.01.2027, nagłówek grudzień 2026: lata do wyboru na remanentach kończą się na 2026, nie na roku zegara.
    Bez poprawki lista miała 2027, więc wybór roku wyglądał jak rok bieżący."""
    odpowiedz = klient.get("/remanenty?okres=2026-12")
    assert odpowiedz.status_code == 200
    assert "rok=2026" in odpowiedz.text
    assert "rok=2027" not in odpowiedz.text


def test_vat_jpk_odmowa_po_post_zostaje_w_roku_okresu(zegar_10_stycznia, klient, csrf_sesji):
    """10.01.2027, nagłówek 2026-12. POST generowania, który generator odmawia, renderuje stronę z rokiem okresu.
    Bez poprawki strona po odmowie miała w polach rok zegara 2027."""
    odpowiedz = klient.post(
        "/vat-jpk/generuj-st?okres=2026-12",
        data={"csrf": csrf_sesji, "token_operacji": "vat-jpk-okres-test", "rok": ""},
    )
    assert odpowiedz.status_code < 500
    assert 'id="rok-st" name="rok" value="2027"' not in odpowiedz.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_cit_udany_zapis_przekierowuje_z_miesiacem_naglowka(
    zegar_14_grudnia, klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Udany zapis na CIT z `?okres=2026-10` w adresie zostawia ten miesiąc w `HX-Redirect`.
    Bez poprawki przekierowanie szło na `/cit?okres_id=…` bez miesiąca i nagłówek wracał do miesiąca startowego."""
    from tests.web.test_web_cit import _dane_roznicy, _okres_i_kartoteka

    okres = _okres_i_kartoteka(ustawienia, baza_ksiegowa)
    odp = klient.post(
        "/cit/roznica/dodaj?okres=2026-10",
        data=_dane_roznicy(
            okres,
            csrf=csrf_sesji,
            rodzaj="przychod_niepodatkowy",
            charakter="przejsciowy",
            kwota="500,00",
            opis="Dywidenda",
            podstawa_prawna="art. 12 ust. 1 ustawy o CIT",
        ),
    )
    assert odp.status_code == 200
    assert "okres=2026-10" in odp.headers.get("HX-Redirect", "")


def test_zakladka_miesiaca_bez_jawnego_roku_nie_niesie_rok_w_adresie(
    zegar_10_stycznia, klient, csrf_sesji, ustawienia, baza_ksiegowa
):
    """10.01.2027, nagłówek grudzień 2026. Zakładka miesiąca na liście faktur bez `?rok=` nie dopisuje `rok=`:
    kreator po kliknięciu „Nowa faktura” ma wziąć rok zegara, a nie rok z zakładki (bez poprawki 2026 z zakładki)."""
    from tests.web import dane_testowe

    dane_testowe.zasiej_kpir(ustawienia.cfg, baza_ksiegowa)
    dane_testowe.zasiej_faktury_sprzedazy(baza_ksiegowa)
    odpowiedz = klient.get("/faktury-sprzedaz?okres=2026-12")
    assert odpowiedz.status_code == 200
    zakladki = re.findall(r'href="(/faktury-sprzedaz\?[^"]*miesiac=[^"]*)"', odpowiedz.text)
    assert zakladki, "na liście faktur nie ma zakładek miesięcy"
    assert not [z for z in zakladki if "rok=" in z], zakladki


def test_strzalka_miesiaca_na_zamknieciach_przechodzi_granice_roku(zegar_14_grudnia, klient, csrf_sesji):
    """Z grudnia 2026 strzałka „następny” prowadzi na styczeń 2027, nie na styczeń 2026, i wraca na grudzień 2026.
    Rok z adresu nie może przeciągnąć miesiąca przez granicę roku."""
    strona = klient.get("/zamkniecia?rok=2026&okres=2026-12")
    assert strona.status_code == 200
    dalej = re.search(r'href="([^"]*)"[^>]*aria-label="Następny miesiąc"', strona.text)
    assert dalej is not None, "na zamknięciach nie ma strzałki „następny”"
    nastepna = klient.get(dalej.group(1).replace("&amp;", "&"))
    assert nastepna.status_code == 200
    assert _naglowek(nastepna) == "styczeń 2027", _naglowek(nastepna)

    wstecz = re.search(r'href="([^"]*)"[^>]*aria-label="Poprzedni miesiąc"', nastepna.text)
    assert wstecz is not None
    powrot = klient.get(wstecz.group(1).replace("&amp;", "&"))
    assert _naglowek(powrot) == "grudzień 2026", _naglowek(powrot)
