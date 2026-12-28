"""Ekran „Ryczałt" na stronie: formularze i ewidencja, dopisanie przychodu i
JPK_EWP(4). Mutacje dowodzą skutkiem (wiersz w bazie, dziennik, plik), nie kodem
odpowiedzi. Odmowa punktu poza wersją zostaje w bazie bez wpisu; token
jednorazowy nie dopisuje drugi raz."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.web.formaty import kwota
from tests.conftest import kontekst_testowy, zasiej_zus_wlasciciela
from tests.test_uslugi_ryczalt_pit28_xml import _ADRES, _pozycje
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika

TOKEN = "token-ryczalt-0123456789abcdef"
TOKEN_KOREKTY = "token-korekta-0123456789abcdef"
TOKEN_PLIK = "token-pit28-plik-0123456789abcdef"


@pytest.fixture(autouse=True)
def profil_ryczalt(baza_ksiegowa):
    """Ryczałt wymaga profilu z formą `ryczalt`; bez niego usługa odmawia, nie zgaduje."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )


def _liczba(baza_ksiegowa, sql: str) -> int:
    return int(baza_ksiegowa.execute(sql).fetchone()[0])


def _przychod(klient, csrf: str, *, punkt: str = "1", kwota: str = "1000,00", token: str = TOKEN, mimo: bool = False):
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "data": "2026-03-01",
        "kwota": kwota,
        "punkt": punkt,
        "dowod": "FV/2026/1",
    }
    if mimo:
        dane["mimo_powtorzenia"] = "on"
    return klient.post("/ryczalt/przychod", data=dane)


def test_strona_pokazuje_formularze_ewidencje_i_punkty(klient, csrf_sesji):
    odp = klient.get("/ryczalt")
    assert odp.status_code == 200
    assert re.search(r'action="/ryczalt/przychod(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert re.search(r'action="/ryczalt/jpk-ewp(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert "pkt 8 (program tego punktu nie przyjmuje)" in odp.text
    assert "Ewidencja —" in odp.text


@pokrywa_mutacje("dodaj_przychod_ryczalt")
def test_post_przychodu_zapisuje_wiersz_ze_stawka_i_dziennik(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    odp = _przychod(klient, csrf_sesji)
    assert odp.status_code == 200
    assert "Zapisano przychód" in odp.text
    assert "(pkt 1, stawka 17 %)" in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod WHERE punkt = '1' AND stawka_procent = '17'") == 1
    assert liczba_dziennika(ustawienia, "ryczalt_przychod_dodaj") == 1


@pytest.mark.parametrize(("punkt", "przepis"), [("8", "Punkt 8")])
def test_punkt_poza_wersja_odmawia_i_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa, punkt, przepis):
    odp = _przychod(klient, csrf_sesji, punkt=punkt)
    assert odp.status_code == 200
    assert przepis in odp.text, "odmowa na stronie ma nazwać przepis punktu"
    assert "Wpis nie został zapisany." in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod") == 0


def test_powtorne_wyslanie_tego_samego_tokenu_nie_dopisuje_drugi_raz(klient, csrf_sesji, baza_ksiegowa):
    _przychod(klient, csrf_sesji)
    _przychod(klient, csrf_sesji)
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod") == 1


@pytest.mark.parametrize(("kwota_drugi", "mimo", "zapisow", "komunikat"), [
    ("500,00", False, 1, "wpisz mimo to"),
    ("500,00", True, 2, "Zapisano przychód"),
    ("1000,00", False, 1, "nic nie zapisano drugi raz"),
])
def test_skrot_danych_przychodu_druga_kwota_tej_samej_faktury_wymaga_flagi(
    klient, csrf_sesji, baza_ksiegowa, kwota_drugi, mimo, zapisow, komunikat
):
    _przychod(klient, csrf_sesji)
    drugi = _przychod(klient, csrf_sesji, kwota=kwota_drugi, mimo=mimo)
    assert komunikat in drugi.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod") == zapisow


def test_odmowa_punktu_zwalnia_token_i_poprawny_wpis_sie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    token = "token-przychod-zwolnienie-0001"
    odmowa = _przychod(klient, csrf_sesji, punkt="8", token=token)
    assert "Punkt 8" in odmowa.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod") == 0
    odp = _przychod(klient, csrf_sesji, punkt="1", token=token)
    assert "Zapisano przychód" in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod") == 1


def test_korekta_na_stronie_wybiera_wpis_z_ewidencji_z_opisem(klient, csrf_sesji, baza_ksiegowa):
    """Pole korekty to lista wpisów roku z datą, dowodem, kwotą i stawką, więc właściciel widzi, którego wpisu dotyczy.
    Ręcznie: wpis 1000,00 zł z dowodem FV/2026/1 z datą 1.03.2026; kwotę w opcji liczy `kwota` z formatów strony."""
    _przychod(klient, csrf_sesji, kwota="1000,00")
    nr = _liczba(baza_ksiegowa, "SELECT id FROM ryczalt_przychod")

    odp = klient.get("/ryczalt")

    assert odp.status_code == 200
    assert '<select id="korekta-nr" name="nr" required>' in odp.text
    opcja = f'<option value="{nr}">nr {nr}: 2026-03-01, dowód FV/2026/1, kwota {kwota(Decimal("1000"))} zł, stawka '
    assert opcja in odp.text


def test_formularz_korekty_niesie_rok_strony(klient, csrf_sesji, baza_ksiegowa):
    """Adres formularza korekty ma `?rok=` strony, więc odpowiedź po odmowie wraca na ten sam rok, a nie na bieżący.
    Ręcznie: strona 2026 z wpisem 1000,00 zł z 1.03.2026; korekta 1000,01 przekracza wpis o grosz."""
    _przychod(klient, csrf_sesji, kwota="1000,00")
    nr = _liczba(baza_ksiegowa, "SELECT id FROM ryczalt_przychod")

    strona = klient.get("/ryczalt?rok=2026")

    assert re.search(r'action="/ryczalt/korekta\?rok=2026&amp;okres=[0-9]{4}-[0-9]{2}"', strona.text)
    odmowa = klient.post(
        "/ryczalt/korekta?rok=2026",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_KOREKTY,
            "nr": str(nr),
            "data": "2026-03-05",
            "dowod": "KFV/2026/1",
            "kwota": "1000,01",
        },
    )
    assert "przekracza to, co zostało z wpisu" in odmowa.text
    assert "Ewidencja — 2026" in odmowa.text
    assert f'<option value="{nr}">' in odmowa.text


def test_odmowa_korekty_zwalnia_token_i_poprawiona_korekta_sie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    _przychod(klient, csrf_sesji, kwota="1000,00")
    nr = _liczba(baza_ksiegowa, "SELECT id FROM ryczalt_przychod")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN_KOREKTY, "nr": str(nr), "data": "2026-03-05", "dowod": "KFV/2026/1"}
    odmowa = klient.post("/ryczalt/korekta", data={**dane, "kwota": "1000,01"})
    assert "przekracza to, co zostało z wpisu" in odmowa.text
    odp = klient.post("/ryczalt/korekta", data={**dane, "kwota": "250,00"})
    assert "Zapisano korektę" in odp.text
    assert (
        _liczba(
            baza_ksiegowa,
            f"SELECT count(*) FROM ryczalt_przychod WHERE kwota = '-250.00' AND korygowany_id = {nr}",
        )
        == 1
    )


def test_brak_cechy_najmu_zwalnia_token_i_poprawiona_cecha_sie_ustala(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    uslugi_ryczalt.dodaj_przychod(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal("1000"),
        punkt="4",
        numer_dowodu="FV/N/1",
        data_wpisu=date(2026, 3, 2),
        dzisiaj=date(2027, 1, 10),
        najem_prywatny=True,
    )
    baza_ksiegowa.execute("UPDATE ryczalt_przychod SET najem_prywatny = NULL")
    dane = {"csrf": csrf_sesji, "token_operacji": "token-najem-zwolnienie-0001", "nr": "1"}
    odmowa = klient.post("/ryczalt/najem", data={**dane, "najem_prywatny": ""})
    assert "Wybierz, czy to najem prywatny" in odmowa.text
    odp = klient.post("/ryczalt/najem", data={**dane, "najem_prywatny": "nie"})
    assert "Ustalono cechę najmu wpisu nr 1: działalność." in odp.text


def test_zly_numer_wpisu_zwalnia_token_i_poprawka_ustala_kontrahenta(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    uslugi_ryczalt.dodaj_przychod(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal("1000"),
        punkt="1",
        numer_dowodu="FV/1",
        data_wpisu=date(2026, 3, 2),
        dzisiaj=date(2027, 1, 10),
    )
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": "token-kontrahent-zwolnienie-0001",
        "nr_ksef": "5260000000-20260115-0123AB-456CDE-7F",
        "kraj": "PL",
        "identyfikator": "5260000000",
        "bez_kontrahenta": "",
    }
    odmowa = klient.post("/ryczalt/kontrahent", data={**dane, "nr": "99"})
    assert "Zapisano dane wpisu" not in odmowa.text
    odp = klient.post("/ryczalt/kontrahent", data={**dane, "nr": "1"})
    assert "Zapisano dane wpisu nr 1: kontrahent PL 5260000000." in odp.text


def test_zly_rok_pit28_zwalnia_token_i_poprawny_wydruk_sie_pokazuje(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    # Punkt 2b (12 %), jak w teście wydruku PIT-28 wyżej: 10 000 zł × 12 % = 1 200 zł.
    token = "token-pit28-zwolnienie-0001"
    _przychod(klient, csrf_sesji, punkt="2b", kwota="10000,00", token=token)
    zasiej_zus_wlasciciela(baza_ksiegowa, rok=2026)
    odmowa = klient.post("/ryczalt/pit28", data={"csrf": csrf_sesji, "token_operacji": token, "rok": "x"})
    assert "musi być liczbą" in odmowa.text
    odp = klient.post("/ryczalt/pit28", data={"csrf": csrf_sesji, "token_operacji": token, "rok": "2026"})
    assert "suma 12 miesięcy: 1200,00 zł" in odp.text


@pokrywa_mutacje("zapisz_jpk_ewp")
def test_post_jpk_zapisuje_plik_i_dziennik(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    wpis = uslugi_ryczalt.dodaj_przychod(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal("1000"),
        punkt="1",
        numer_dowodu="FV/2026/1",
        data_wpisu=date(2026, 3, 2),
        dzisiaj=date(2027, 1, 10),
    )
    # Wpis z 2026 r. bez kolumn 5-7 nie wchodzi do JPK_EWP, więc kontrahent jest wpisany przed plikiem.
    uslugi_ryczalt.ustaw_dane_kontrahenta(
        baza_ksiegowa, kontekst=kontekst_testowy(), id_wpisu=wpis.id, kraj="PL", identyfikator="5260000000",
    )
    odp = klient.post(
        "/ryczalt/jpk-ewp",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2026-01-01", "do": "2026-12-31"},
    )
    plik = ustawienia.cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_EWP_2026-01-01_2026-12-31_cel0.xml"
    assert plik.is_file()
    # Plik zapisany w dzienniku trafia do przeglądarki jako załącznik, bajt w bajt.
    assert odp.status_code == 200
    assert odp.headers["content-disposition"] == 'attachment; filename="JPK_EWP_2026-01-01_2026-12-31_cel0.xml"'
    assert odp.content == plik.read_bytes()
    assert liczba_dziennika(ustawienia, "ryczalt_jpk_ewp_zapisz") == 1


def test_zeznanie_pit28_xml_pokazuje_pozycje_a_plik_pobiera_osobno(klient, csrf_sesji, ustawienia, monkeypatch):
    # Strona pokazuje pozycje 232 do 238 z `tekst_zeznania_pit28`, a plik oddaje osobna trasa. Obie wołają tę
    # samą usługę, więc plik i tekst pochodzą z jednego zeznania. Ryczałt 8 500 zł, wpłacone 6 000 zł: do zapłaty
    # 8 500 − 6 000 = 2 500 zł. Tę arytmetykę robi usługa; test podaje jej wynik i sprawdza, co widzi użytkownik.
    sciezka = ustawienia.cfg.sciezka("eksport") / "2026-pit28.xml"
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    sciezka.write_bytes(b"<?xml version='1.0' encoding='UTF-8'?><PIT-28/>")
    monkeypatch.setattr(
        polecenia,
        "zeznanie_pit28_ryczalt_xml",
        lambda cfg, conn, *, rok, kontekst: SimpleNamespace(
            rok=rok,
            sciezka=sciezka,
            ryczalt_nalezny=Decimal("8500"),
            zaliczki_wplacone=Decimal("6000"),
            do_zaplaty=Decimal("2500"),
            nadplata=Decimal("0"),
        ),
    )

    odp = klient.post("/ryczalt/pit28-xml", data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"})

    assert odp.status_code == 200
    assert "Ryczałt należny (poz. 232): 8500 zł" in odp.text
    assert "Zaliczki zapłacone (poz. 236): 6000 zł" in odp.text
    assert "Do zapłaty (poz. 237): 2500 zł" in odp.text
    assert "2026-pit28.xml" in odp.text

    plik = klient.post(
        "/ryczalt/pit28-xml/plik", data={"csrf": csrf_sesji, "token_operacji": TOKEN_PLIK, "rok": "2026"}
    )
    assert plik.status_code == 200
    assert plik.headers["content-disposition"] == 'attachment; filename="2026-pit28.xml"'
    assert plik.content == sciezka.read_bytes()


@pokrywa_mutacje("skoryguj_przychod_ryczalt")
def test_post_korekty_zapisuje_ujemny_wiersz_wskazujacy_wpis_i_dziennik(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    _przychod(klient, csrf_sesji, kwota="1000,00")
    nr = _liczba(baza_ksiegowa, "SELECT id FROM ryczalt_przychod")
    odp = klient.post(
        "/ryczalt/korekta",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_KOREKTY,
            "nr": str(nr),
            "data": "2026-03-05",
            "kwota": "250,00",
            "dowod": "KFV/2026/1",
        },
    )
    assert odp.status_code == 200
    assert "Zapisano korektę" in odp.text
    assert (
        _liczba(
            baza_ksiegowa,
            f"SELECT count(*) FROM ryczalt_przychod WHERE kwota = '-250.00' AND korygowany_id = {nr}",
        )
        == 1
    )
    assert liczba_dziennika(ustawienia, "ryczalt_przychod_skoryguj") == 1


def test_korekta_ponad_wpis_odmawia_i_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    _przychod(klient, csrf_sesji, kwota="1000,00")
    nr = _liczba(baza_ksiegowa, "SELECT id FROM ryczalt_przychod")
    odp = klient.post(
        "/ryczalt/korekta",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_KOREKTY,
            "nr": str(nr),
            "data": "2026-03-05",
            "kwota": "1000,01",
            "dowod": "KFV/2026/1",
        },
    )
    assert odp.status_code == 200
    assert "przekracza to, co zostało z wpisu" in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod") == 1


@pokrywa_mutacje("ustaw_dane_kontrahenta_ryczalt")
def test_dane_kontrahenta_wpisu_ustalane_na_stronie(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    # Faktura w KSeF z 1.03.2026 (wpis nr 1): strona zapisuje numer KSeF, kraj PL i NIP nabywcy.
    uslugi_ryczalt.dodaj_przychod(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal("1000"),
        punkt="1",
        numer_dowodu="FV/1",
        data_wpisu=date(2026, 3, 2),
        dzisiaj=date(2027, 1, 10),
    )
    odp = klient.post(
        "/ryczalt/kontrahent",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN, "nr": "1",
            "nr_ksef": "5260000000-20260115-0123AB-456CDE-7F", "kraj": "PL",
            "identyfikator": "5260000000", "bez_kontrahenta": "",
        },
    )
    assert odp.status_code == 200
    assert "Zapisano dane wpisu nr 1: kontrahent PL 5260000000." in odp.text
    assert _liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM ryczalt_przychod WHERE nr_ksef = '5260000000-20260115-0123AB-456CDE-7F' "
        "AND kontrahent_kraj = 'PL' AND kontrahent_id = '5260000000' AND bez_kontrahenta = 0",
    ) == 1


@pokrywa_mutacje("ustaw_najem_prywatny_ryczalt")
def test_cecha_najmu_starego_wpisu_ustalana_na_stronie_i_widoczna_na_liscie(
    klient, csrf_sesji, baza_ksiegowa, ustawienia
):
    uslugi_ryczalt.dodaj_przychod(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal("1000"),
        punkt="4",
        numer_dowodu="FV/N/1",
        data_wpisu=date(2026, 3, 2),
        dzisiaj=date(2027, 1, 10),
        najem_prywatny=True,
    )
    # Wpis sprzed migracji 0252 nie ma cechy, a lista musi to pokazać, zamiast udawać „tak” albo „nie”.
    baza_ksiegowa.execute("UPDATE ryczalt_przychod SET najem_prywatny = NULL")
    assert "nieustalona" in klient.get("/ryczalt").text
    odp = klient.post(
        "/ryczalt/najem",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "nr": "1", "najem_prywatny": "nie"},
    )
    assert odp.status_code == 200
    assert "Ustalono cechę najmu wpisu nr 1: działalność." in odp.text
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM ryczalt_przychod WHERE najem_prywatny = 0") == 1
    assert "nieustalona" not in klient.get("/ryczalt").text


def test_jpk_pierwsze_zlozenie_okres_czesciowy_odmawia_bez_pliku(klient, csrf_sesji, ustawienia):
    odp = klient.post(
        "/ryczalt/jpk-ewp",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "od": "2026-01-01",
            "do": "2026-03-31",
            "pierwsze_zlozenie": "on",
        },
    )
    assert odp.status_code == 200
    assert "obejmuje cały rok podatkowy" in odp.text
    assert liczba_dziennika(ustawienia, "ryczalt_jpk_ewp_zapisz") == 0


def test_jpk_korekta_okres_czesciowy_odmawia_bez_pliku(klient, csrf_sesji, ustawienia):
    odp = klient.post(
        "/ryczalt/jpk-ewp",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "od": "2026-01-01",
            "do": "2026-03-31",
            "korekta": "on",
        },
    )
    assert odp.status_code == 200
    assert "obejmuje cały rok podatkowy" in odp.text
    assert liczba_dziennika(ustawienia, "ryczalt_jpk_ewp_zapisz") == 0


def test_jpk_okres_bez_wpisow_odmawia_bez_pliku(klient, csrf_sesji, ustawienia):
    odp = klient.post(
        "/ryczalt/jpk-ewp",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "od": "2026-01-01", "do": "2026-12-31"},
    )
    assert odp.status_code == 200
    assert "nie ma żadnego wpisu ewidencji" in odp.text
    assert liczba_dziennika(ustawienia, "ryczalt_jpk_ewp_zapisz") == 0
    assert not (ustawienia.cfg.sciezka("biezace") / "2026" / "jpk").exists()


@pokrywa_mutacje("potwierdz_przychod_roku_ryczalt")
def test_potwierdzenie_kompletnosci_roku_z_formularza_zapisuje_dziennik(klient, csrf_sesji, ustawienia):
    # Pola bierze z HTML strony, tak jak przeglądarka: bez ukrytego `csrf` w formularzu POST dostaje 403.
    _przychod(klient, csrf_sesji)
    strona = klient.get("/ryczalt").text
    forma = re.search(r'<form method="post" action="/ryczalt/przychod-roku(?:\?okres=[0-9]{4}-[0-9]{2})">(.*?)</form>', strona, re.S)
    assert forma is not None
    csrf = re.search(r'name="csrf" value="([^"]+)"', forma.group(1))
    token = re.search(r'name="token_operacji" value="([^"]+)"', forma.group(1))
    assert csrf is not None and token is not None
    odp = klient.post(
        "/ryczalt/przychod-roku",
        data={"csrf": csrf.group(1), "token_operacji": token.group(1), "rok": "2026"},
    )
    assert odp.status_code == 200
    assert liczba_dziennika(ustawienia, "ryczalt_przychod_roku_potwierdzony") == 1


def test_zdrowotna_za_miesiac_zawieszony_w_calosci_pokazuje_powod(klient, csrf_sesji, baza_ksiegowa):
    token = "token-zdrowotna-0123456789abcdef"
    _przychod(klient, csrf_sesji, kwota="10000,00", token=token)
    baza_ksiegowa.execute(
        "INSERT INTO okres_zawieszenia (od, do, podstawa, rejestr) VALUES ('2026-03-01', '2026-03-31', 'test', 'ceidg')"
    )
    baza_ksiegowa.commit()
    odp = klient.post(
        "/ryczalt/zdrowotna",
        data={"csrf": csrf_sesji, "token_operacji": "token-zdrowotna-0123456789abcdef", "miesiac": "2026-03"},
    )
    assert odp.status_code == 200
    assert "Składka zdrowotna za 2026-03: 0,00" in odp.text
    assert "działalność zawieszona cały miesiąc" in odp.text


@pokrywa_mutacje("zeznanie_pit28_ryczalt_xml")
def test_zeznanie_pit28_xml_odmawia_roku_bez_wzoru_bez_pliku(klient, csrf_sesji, ustawienia):
    odp = klient.post(
        "/ryczalt/pit28-xml",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2027"},
    )
    assert odp.status_code == 200
    assert "Wzór PIT-28(28) obowiązuje za 2026" in odp.text
    assert not (ustawienia.cfg.sciezka("eksport") / "2027-pit28.xml").exists()


def test_zeznanie_pit28_xml_bez_adresu_odmawia_bez_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    zasiej_zus_wlasciciela(baza_ksiegowa, rok=2026)
    odp = klient.post(
        "/ryczalt/pit28-xml",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"},
    )
    assert odp.status_code == 200
    assert "Wpisz go w danych zeznania PIT-36 za 2026 na ekranie Podatki" in odp.text
    assert not (ustawienia.cfg.sciezka("eksport") / "2026-pit28.xml").exists()


@pokrywa_mutacje("przeklasyfikuj_zaliczke_na_ryczalt")
def test_zaliczka_pit_za_miesiac_ryczaltu_zmienia_rodzaj_dopiero_po_potwierdzeniu(klient, csrf_sesji, baza_ksiegowa):
    id_wplaty = wplaty.zapisz(
        baza_ksiegowa,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("1000"),
    )
    baza_ksiegowa.commit()

    def wyslij(token: str, **pola):
        return klient.post(
            "/podatki/wplata/przeklasyfikuj",
            data={"csrf": csrf_sesji, "token_operacji": token, "id_wplaty": str(id_wplaty), **pola},
        )

    rodzaj = "SELECT rodzaj, kwota, okres FROM wplata"
    assert "wymaga potwierdzenia" in wyslij(TOKEN).text
    assert [tuple(w) for w in baza_ksiegowa.execute(rodzaj)] == [("zaliczka_pit", "1000", "2026-03")]

    odp = wyslij(TOKEN_KOREKTY, potwierdzam="on")
    assert odp.status_code == 200, odp.text
    assert [tuple(w) for w in baza_ksiegowa.execute(rodzaj)] == [("zaliczka_ryczaltu", "1000", "2026-03")]
    assert _liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'wplata_przeklasyfikowana'") == 1


def test_przeklasyfikowanie_bez_potwierdzenia_zwalnia_token_i_potwierdzenie_sie_wykonuje(klient, csrf_sesji, baza_ksiegowa):
    id_wplaty = wplaty.zapisz(
        baza_ksiegowa,
        rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("1000"),
    )
    baza_ksiegowa.commit()
    dane = {"csrf": csrf_sesji, "token_operacji": "token-przeklasyfikuj-zwolnienie-0001", "id_wplaty": str(id_wplaty)}
    odmowa = klient.post("/podatki/wplata/przeklasyfikuj", data=dane)
    assert "wymaga potwierdzenia" in odmowa.text
    odp = klient.post("/podatki/wplata/przeklasyfikuj", data={**dane, "potwierdzam": "on"})
    assert odp.status_code == 200, odp.text
    assert [tuple(w) for w in baza_ksiegowa.execute("SELECT rodzaj FROM wplata")] == [("zaliczka_ryczaltu",)]


def test_zeznanie_pit28_xml_zapisuje_plik_z_pozycjami_i_dziennikiem(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    # Bez podmiany usługi: przychód 100 000 zł w pkt 2b (12 %), składki społeczne z kartoteki 12 × 1 788,29 zł
    # = 21 459,48 zł. (100 000 − 21 459,48) × 12 % = 9 424,86 zł, poz. 232 w pełnych złotych = 9 425 zł.
    uslugi_ryczalt.dodaj_przychod(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal("100000"),
        punkt="2b",
        numer_dowodu="FV/1",
        data_wpisu=date(2026, 3, 1),
        dzisiaj=date(2027, 1, 10),
    )
    zasiej_zus_wlasciciela(baza_ksiegowa, rok=2026)
    # Bez adresu jest odmowa. Adres wpisuje się na innym ekranie, a ten sam formularz ma potem zadziałać.
    bez_adresu = klient.post(
        "/ryczalt/pit28-xml",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"},
    )
    assert "Wpisz go w danych zeznania PIT-36 za 2026 na ekranie Podatki" in bez_adresu.text
    uslugi_podatki.zapisz_dane_pit36(ustawienia.cfg, baza_ksiegowa, 2026, adres=_ADRES, malzonek=None)

    odp = klient.post(
        "/ryczalt/pit28-xml",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"},
    )
    plik = ustawienia.cfg.sciezka("eksport") / "2026-pit28.xml"
    assert plik.is_file()
    assert odp.status_code == 200
    assert "Ryczałt należny (poz. 232): 9425 zł" in odp.text
    assert "Do zapłaty (poz. 237): 9425 zł" in odp.text
    poz = _pozycje(plik)
    assert Decimal(poz["P_30"]) == Decimal("100000")
    assert Decimal(poz["P_232"]) == Decimal("9425")
    assert Decimal(poz["P_237"]) == Decimal("9425")
    assert liczba_dziennika(ustawienia, "ryczalt_pit28_xml_zapisz") == 1


def test_strona_pokazuje_do_zaplaty_po_wplacie_zaliczki_ryczaltu(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    # Ta sama ewidencja co wyżej: ryczałt 9 425 zł. Wpłacone 6 000 zł za marzec, do zapłaty 9 425 − 6 000 = 3 425 zł.
    uslugi_ryczalt.dodaj_przychod(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal("100000"),
        punkt="2b",
        numer_dowodu="FV/1",
        data_wpisu=date(2026, 3, 1),
        dzisiaj=date(2027, 1, 10),
    )
    zasiej_zus_wlasciciela(baza_ksiegowa, rok=2026)
    uslugi_podatki.zapisz_dane_pit36(ustawienia.cfg, baza_ksiegowa, 2026, adres=_ADRES, malzonek=None)
    wplaty.zapisz(
        baza_ksiegowa,
        rodzaj=wplaty.RODZAJ_ZALICZKA_RYCZALTU,
        data_wplaty=date(2026, 4, 20),
        okres="2026-03",
        kwota=Decimal("6000"),
    )

    odp = klient.post(
        "/ryczalt/pit28-xml",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "rok": "2026"},
    )

    assert odp.status_code == 200
    assert "Zaliczki zapłacone (poz. 236): 6000 zł" in odp.text
    assert "Do zapłaty (poz. 237): 3425 zł" in odp.text
