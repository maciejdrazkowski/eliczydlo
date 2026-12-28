"""Ekran „Estoński CIT” na stronie: warunki, ZAW-RD, podstawa, wpłaty i CIT-8E.

Każda mutacja sprawdza SKUTEK w bazie albo w dzienniku, a nie sam kod odpowiedzi. Odmowa nie zostawia
wiersza. Zegar strony to 1.10.2026 (`web/pomocnicze.py`), więc ZAW-RD za 2026 rok jest w terminie.
"""

from __future__ import annotations

import re
from datetime import date

import pytest

from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import estonski as uslugi_estonski
from tests.web.dane_ekranow import liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj
from tests.web.pomocnicze_ekranow import bez_nowego_tokenu, tekst_widoczny

TOKEN = "tokenTestowyEstonski01"
SPOLKA = pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
WARUNKI = {
    "przychody_pasywne_ponizej_50": "tak",
    "zatrudnienie_lub_wydatki": "tak",
    "wspolnicy_osoby_fizyczne": "tak",
    "brak_udzialow_w_innych_podmiotach": "tak",
    "brak_sprawozdan_msr": "tak",
    "brak_wylaczen_art_28k": "tak",
}


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst(ustawienia.cfg.firma_nip, zrodlo="test", powod="test")


def _kartoteka_przed_ryczaltem(ustawienia, conn) -> None:
    uslugi_cit.ustal_profil(
        conn,
        kontekst=_kontekst(ustawienia),
        obowiazuje_od=date(2020, 1, 1),
        status_podatnika="pozostaly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="Testowa podstawa statusu: spółka z ograniczoną odpowiedzialnością",
    )


def _status_2027(ustawienia, conn) -> None:
    """Stawka za 2027 potwierdzona osobno: ZAW-RD obowiązuje tylko za rok złożenia."""
    uslugi_estonski.zapisz_status_roku(
        conn, kontekst=_kontekst(ustawienia), rok=2027, status_stawki="maly", data_rozpoczecia=date(2026, 1, 1),
    )


def _zapisz_warunki(klient, csrf: str, *, odpowiedzi: dict[str, str] | None = None, od: str = "2026-01-01"):
    dane = {"csrf": csrf, "token_operacji": TOKEN, "od": od, **(odpowiedzi or WARUNKI)}
    return klient.post("/estonski/oswiadczenia", data=dane)


_FRAZA_ZAW = "ZAPISZ ZŁOŻONE ZAW-RD OD 2026-01-01"


def _zloz_zawiadomienie(klient, csrf: str, *, data_zlozenia: str = "2026-01-20"):
    return klient.post(
        "/estonski/zawiadomienie",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "zaw",
            "od": "2026-01-01",
            "data_zlozenia": data_zlozenia,
            "stawka": "maly",
            "potwierdzenie": _FRAZA_ZAW,
        },
    )


@SPOLKA
def test_zawiadomienie_bez_frazy_nie_zapisuje_zaw(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Bez frazy z okresem odmowa przed zapisem: ZAW-RD to fakt z urzędu, więc program wymaga jawnego potwierdzenia."""
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)

    odp = klient.post(
        "/estonski/zawiadomienie",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "zaw",
            "od": "2026-01-01",
            "data_zlozenia": "2026-01-20",
            "stawka": "maly",
            "potwierdzenie": "TAK",
        },
    )

    assert f"Wpisz dokładnie: {_FRAZA_ZAW}" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_zawiadomienie") == 0


@SPOLKA
def test_ekran_pokazuje_cztery_czesci_i_nic_nie_zapisuje(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")

    odp = klient.get("/estonski")

    assert odp.status_code == 200
    assert "1. Warunki wejścia w ryczałt" in odp.text
    assert "4. Deklaracja CIT-8E" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") == przed


@SPOLKA
def test_selecty_stawki_i_rodzaju_zaczynaja_od_pustego_wyboru(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Bez pustej pozycji przeglądarka wysyła pierwszą opcję: 'maly' dla stawki ZAW-RD, 'podzielony_zysk' dla rodzaju.
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)

    odp = klient.get("/estonski")

    assert re.search(r'<select id="stawka"[^>]*>\s*<option value="" selected disabled>', odp.text)
    assert re.search(r'<select id="rodzaj"[^>]*>\s*<option value="" selected disabled>', odp.text)


@SPOLKA
def test_strona_zaznacza_zapisane_odpowiedzi_za_rok(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Zapisane „tak” za 2026-01-01 wraca na stronę za 2026 jako zaznaczone pola. Za 2027 nic nie zapisano,
    więc żadne pole nie jest zaznaczone. Bez odczytu przy GET pola zawsze były puste."""
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji, odpowiedzi={"brak_sprawozdan_msr": "tak", "brak_wylaczen_art_28k": "tak"})

    za_2026 = klient.get("/estonski?rok=2026").text
    za_2027 = klient.get("/estonski?rok=2027").text

    assert sorted(re.findall(r'name="(\w+)" value="tak" checked>', za_2026)) == [
        "brak_sprawozdan_msr",
        "brak_wylaczen_art_28k",
    ]
    assert re.findall(r'name="(\w+)" value="tak" checked>', za_2027) == []


@SPOLKA
def test_strona_wczytuje_odpowiedzi_za_ostatni_zapisany_okres_w_roku(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """Odpowiedzi zapisane za 2026-03-01 wracają na stronę: pole „od” pokazuje 2026-03-01, a zaznaczenie jest za ten okres.
    Strona czytała tylko za 1 stycznia, więc pola były puste, a ponowny zapis zamieniłby zapisane „tak” na „nie”.
    MUTACJA: w `estonski()` zamień `okres_od` na `date(rok_wybrany, 1, 1)` — test czerwienieje."""
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji, odpowiedzi={"brak_sprawozdan_msr": "tak"}, od="2026-03-01")

    strona = klient.get("/estonski?rok=2026").text

    assert 'value="2026-03-01"' in strona
    assert re.findall(r'name="(\w+)" value="tak" checked>', strona) == ["brak_sprawozdan_msr"]


def test_jdg_nie_ma_ekranu_estonski(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    assert klient.get("/estonski").status_code == 404


@SPOLKA
@pokrywa_mutacje("zapisz_oswiadczenia_estonski")
def test_oswiadczenia_zostaja_w_tabeli_i_w_dzienniku(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)

    odp = _zapisz_warunki(klient, csrf_sesji)

    assert odp.status_code == 200
    assert "Zapisano odpowiedzi na warunki wejścia za okres od 2026-01-01." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_oswiadczenie WHERE spelnia = 1") == 6
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", "estonski.oswiadczenie"
    ) == 6


@SPOLKA
@pokrywa_mutacje("zapisz_oswiadczenia_estonski")
def test_oswiadczenia_ponowny_zapis_po_innej_odpowiedzi_zostawia_pierwsza(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """A, B, A z jednym tokenem. Trzeci zapis to nowy zapis, a nie powtórka wyniku B, więc w tabeli zostają
    odpowiedzi A: sześć warunków spełnionych.

    Bez `ustawia_stan` trzeci zapis dostaje zapamiętany wynik pierwszego, a w tabeli zostaje B: pięć warunków."""
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    inna = {**WARUNKI, "brak_sprawozdan_msr": "nie"}
    for odpowiedzi in (WARUNKI, inna, WARUNKI):
        odp = _zapisz_warunki(klient, csrf_sesji, odpowiedzi=odpowiedzi)
        assert odp.status_code == 200, odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_oswiadczenie WHERE spelnia = 1") == 6


@SPOLKA
def test_zatrudnienie_nie_w_roku_rozpoczecia_nie_blokuje_zawiadomienia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Konfiguracja ma start 1.01.2026, a formularz wysyła okres od 2026-01-01: to rok rozpoczęcia, w którym
    # warunek zatrudnienia nie dotyczy (art. 28j ust. 2 pkt 2). Odmowa dla tego roku byłaby błędem.
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji, odpowiedzi=dict(WARUNKI, zatrudnienie_lub_wydatki="nie"))

    _zloz_zawiadomienie(klient, csrf_sesji)

    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_zawiadomienie") == 1


@SPOLKA
@pokrywa_mutacje("zloz_zawiadomienie_estonski")
def test_zawiadomienie_ustawia_ryczalt_w_kartotece(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)

    odp = _zloz_zawiadomienie(klient, csrf_sesji)

    assert odp.status_code == 200
    assert "Zawiadomienie ZAW-RD zapisane: ryczałt od 2026-01-01." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_status_roku WHERE rok = 2026 AND status_stawki = 'maly'") == 1
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM profil_cit WHERE status_podatnika = 'ryczalt' AND obowiazuje_od = '2026-01-01'",
    ) == 1


@SPOLKA
def test_zawiadomienie_po_terminie_odmawia_bez_wiersza(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)

    # Termin za 2026 r.: 31.01.2026 to sobota, więc przesuwa się na poniedziałek 02.02 (art. 12 § 5 OP).
    odp = _zloz_zawiadomienie(klient, csrf_sesji, data_zlozenia="2026-02-03")

    assert "jest po terminie" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_zawiadomienie") == 0


@SPOLKA
def test_zawiadomienie_w_pierwszym_dniu_roboczym_po_weekendzie_przechodzi_na_stronie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)

    # 31.01.2026 to sobota: art. 12 § 5 OP przenosi termin na poniedziałek 2.02.2026, więc 2.02 jest w terminie.
    odp = _zloz_zawiadomienie(klient, csrf_sesji, data_zlozenia="2026-02-02")

    assert "jest po terminie" not in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_zawiadomienie") == 1


@SPOLKA
@pokrywa_mutacje("zapisz_status_roku_estonski")
def test_status_roku_z_formularza_zapisuje_stawke_i_przepuszcza_pozycje(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)

    odp = klient.post(
        "/estonski/status",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "st", "rok": "2027", "stawka": "pozostaly"},
    )

    assert "Status stawki za 2027 rok zapisany" in odp.text
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM estonski_status_roku WHERE rok = 2027 AND status_stawki = 'pozostaly'"
    ) == 1
    # 500 zł przy stawce 20 % (art. 28o ust. 1 pkt 2) to 100 zł ryczałtu.
    odp_pozycji = klient.post(
        "/estonski/podstawa",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "poz", "rodzaj": "ukryte_zyski",
            "data": "2027-03-15", "kwota": "500", "rok_zysku": "", "opis": "Wypłata po potwierdzeniu",
        },
    )
    assert "Pozycja nr 1: ryczałt 100,00 zł" in odp_pozycji.text
    assert liczba(baza_ksiegowa, "SELECT ryczalt_grosze FROM estonski_podstawa WHERE id = 1") == 10000


@SPOLKA
@pokrywa_mutacje("zapisz_status_roku_estonski")
def test_status_roku_bez_wyboru_stawki_odmawia_z_nazwa_pola_i_nic_nie_zapisuje(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)

    odp = klient.post(
        "/estonski/status",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "bez", "rok": "2027", "stawka": ""},
    )

    assert "Nie wybrano stawki za 2027 rok" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_status_roku WHERE rok = 2027") == 0


@SPOLKA
@pokrywa_mutacje("dodaj_podstawe_estonski")
def test_pozycja_podstawy_liczy_ryczalt_i_zostaje_w_bazie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)
    _status_2027(ustawienia, baza_ksiegowa)

    odp = klient.post(
        "/estonski/podstawa",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "poz", "rodzaj": "ukryte_zyski",
            "data": "2026-03-15", "kwota": "5000", "rok_zysku": "", "opis": "Wypłata bez uchwały",
        },
    )

    assert "Pozycja nr 1: ryczałt 500,00 zł, wpłata do 20.04.2026." in odp.text
    assert liczba(baza_ksiegowa, "SELECT ryczalt_grosze FROM estonski_podstawa WHERE id = 1") == 50000
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", "estonski.podstawa"
    ) == 1


@SPOLKA
@pokrywa_mutacje("cofnij_wplate_estonski")
def test_cofniecie_wplaty_odmawia_ponad_wplacone_i_zeruje_zaplacone(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Ukryte zyski 5 000 zł: ryczałt 500 zł. Wpłacono 10 zł (1 000 gr), cofnięcie 11 zł odmawia, 10 zł zeruje.
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)
    _status_2027(ustawienia, baza_ksiegowa)
    klient.post(
        "/estonski/podstawa",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "poz", "rodzaj": "ukryte_zyski",
            "data": "2026-03-15", "kwota": "5000", "rok_zysku": "", "opis": "x",
        },
    )
    klient.post(
        "/estonski/zaplata",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "wp", "podstawa_id": "1", "kwota": "10"},
    )

    odmowa = klient.post(
        "/estonski/wplata/cofnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "c1", "podstawa_id": "1", "kwota": "11"},
    )
    assert "Nie cofa się więcej" in odmowa.text
    assert liczba(baza_ksiegowa, "SELECT zaplacono_grosze FROM estonski_podstawa WHERE id = 1") == 1000

    klient.post(
        "/estonski/wplata/cofnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "c2", "podstawa_id": "1", "kwota": "10"},
    )
    assert liczba(baza_ksiegowa, "SELECT zaplacono_grosze FROM estonski_podstawa WHERE id = 1") == 0


@SPOLKA
def test_podstawa_bez_przeladowania_daje_wynik_bez_nowego_tokenu(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)
    _status_2027(ustawienia, baza_ksiegowa)

    odp = klient.post(
        "/estonski/podstawa",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "poz2", "rodzaj": "ukryte_zyski",
            "data": "2026-03-15", "kwota": "5000", "rok_zysku": "", "opis": "Wypłata bez uchwały",
        },
    )

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "Pozycja nr 1: ryczałt 500,00 zł, wpłata do 20.04.2026." in tekst_widoczny(odp.text)
    bez_nowego_tokenu(odp.text)


@SPOLKA
def test_cofniecie_wplaty_przeladowuje_widok_a_odmowa_zostaje_przy_tokenie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Ukryte zyski 5 000 zł: ryczałt 500 zł, wpłacono 10 zł. Cofnięcie 11 zł odmawia bez przeładowania,
    # cofnięcie 10 zł przechodzi i przeładowuje widok, bo wynik to samo potwierdzenie.
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)
    _status_2027(ustawienia, baza_ksiegowa)
    klient.post(
        "/estonski/podstawa",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "poz", "rodzaj": "ukryte_zyski",
            "data": "2026-03-15", "kwota": "5000", "rok_zysku": "", "opis": "x",
        },
    )
    klient.post(
        "/estonski/zaplata",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "wp", "podstawa_id": "1", "kwota": "10"},
    )

    odmowa = klient.post(
        "/estonski/wplata/cofnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "c1", "podstawa_id": "1", "kwota": "11"},
    )
    assert "Nie cofa się więcej" in odmowa.text
    assert "HX-Refresh" not in odmowa.headers
    bez_nowego_tokenu(odmowa.text)

    sukces = klient.post(
        "/estonski/wplata/cofnij",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "c2", "podstawa_id": "1", "kwota": "10"},
    )
    assert sukces.status_code == 200, sukces.text
    assert "Wpłata cofnięta: pozycja nr 1" in tekst_widoczny(sukces.text)
    assert sukces.headers.get("HX-Refresh") == "true"


@SPOLKA
@pokrywa_mutacje("zaplac_podstawe_estonski")
def test_wplata_zapisuje_zaplacone_i_odmawia_nadplaty(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)
    _status_2027(ustawienia, baza_ksiegowa)
    klient.post(
        "/estonski/podstawa",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "poz", "rodzaj": "ukryte_zyski",
            "data": "2026-03-15", "kwota": "5000", "rok_zysku": "", "opis": "x",
        },
    )

    nadplata = klient.post(
        "/estonski/zaplata",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "n", "podstawa_id": "1", "kwota": "501"},
    )
    assert "przekroczyłyby należny ryczałt pozycji" in nadplata.text
    assert liczba(baza_ksiegowa, "SELECT zaplacono_grosze FROM estonski_podstawa WHERE id = 1") == 0

    odp = klient.post(
        "/estonski/zaplata",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "z", "podstawa_id": "1", "kwota": "300"},
    )
    assert "Wpłata zapisana: pozycja nr 1" in odp.text
    assert liczba(baza_ksiegowa, "SELECT zaplacono_grosze FROM estonski_podstawa WHERE id = 1") == 30000


@SPOLKA
@pokrywa_mutacje("usun_podstawe_estonski")
def test_usuniecie_pozycji_bez_wplaty_zostaje_w_dzienniku_a_z_wplata_odmawia(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)
    klient.post(
        "/estonski/podstawa",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "poz", "rodzaj": "ukryte_zyski",
            "data": "2026-03-15", "kwota": "5000", "rok_zysku": "", "opis": "Pomyłka",
        },
    )

    odp = klient.post(
        "/estonski/podstawa/usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "u", "podstawa_id": "1"},
    )

    assert "Pozycja nr 1 usunięta" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_podstawa") == 0
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", "estonski.podstawa_usunieta"
    ) == 1

    # Pozycja z wpłatą (10 zł z 500 zł ryczałtu) nie znika: odmowa przed usunięciem.
    klient.post(
        "/estonski/podstawa",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "poz2", "rodzaj": "ukryte_zyski",
            "data": "2026-03-16", "kwota": "5000", "rok_zysku": "", "opis": "x",
        },
    )
    klient.post(
        "/estonski/zaplata",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "z2", "podstawa_id": "2", "kwota": "10"},
    )
    odmowa = klient.post(
        "/estonski/podstawa/usun",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN + "u2", "podstawa_id": "2"},
    )

    assert "wpłacono już" in odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_podstawa WHERE id = 2") == 1


@SPOLKA
@pokrywa_mutacje("cit8e_estonski")
def test_cit8e_oddaje_plik_i_zapisuje_wpis_w_dzienniku(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)
    _status_2027(ustawienia, baza_ksiegowa)

    odp = klient.post(
        "/estonski/cit8e",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "c", "rok": "2027",
            "imie": "Jan", "nazwisko": "Kowalski", "data_wypelnienia": "2028-02-01",
        },
    )

    plik = ustawienia.cfg.sciezka("biezace") / "2027" / "cit" / "CIT-8E_2027.xml"
    assert odp.status_code == 200, odp.text
    assert "attachment" in odp.headers["content-disposition"]
    assert "CIT-8E_2027.xml" in odp.headers["content-disposition"]
    assert odp.content == plik.read_bytes()
    assert b"<P_224>Jan</P_224>" in odp.content
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", "estonski.cit8e.generuj"
    ) == 1


@SPOLKA
def test_ekran_daje_pobranie_cit8e_z_polem_nadpisz(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    strona = klient.get("/estonski")

    assert strona.status_code == 200
    assert 'action="/estonski/cit8e?okres=' in strona.text
    assert 'name="nadpisz"' in strona.text
    assert "Pobierz XML CIT-8E" in strona.text


@SPOLKA
def test_cit8e_drugie_pobranie_bez_nadpisz_odmawia_a_z_nadpisz_oddaje_plik(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)
    _status_2027(ustawienia, baza_ksiegowa)
    dane = {"csrf": csrf_sesji, "rok": "2027", "imie": "Jan", "nazwisko": "Kowalski", "data_wypelnienia": "2028-02-01"}

    pierwsze = klient.post("/estonski/cit8e", data={**dane, "token_operacji": TOKEN + "c3"})
    assert pierwsze.status_code == 200, pierwsze.text

    bez_zgody = klient.post("/estonski/cit8e", data={**dane, "token_operacji": TOKEN + "c4"})
    assert bez_zgody.status_code == 409
    assert "nadpisz" in bez_zgody.text
    assert "attachment" not in bez_zgody.headers.get("content-disposition", "")

    z_zgoda = klient.post("/estonski/cit8e", data={**dane, "token_operacji": TOKEN + "c5", "nadpisz": "1"})
    assert z_zgoda.status_code == 200, z_zgoda.text
    assert "CIT-8E_2027.xml" in z_zgoda.headers["content-disposition"]
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", "estonski.cit8e.nadpisanie"
    ) == 1


@SPOLKA
def test_cit8e_za_2026_odmawia_bez_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)
    _zapisz_warunki(klient, csrf_sesji)
    _zloz_zawiadomienie(klient, csrf_sesji)
    _status_2027(ustawienia, baza_ksiegowa)

    odp = klient.post(
        "/estonski/cit8e",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "c2", "rok": "2026",
            "imie": "Jan", "nazwisko": "Kowalski", "data_wypelnienia": "2027-02-01",
        },
    )

    assert "rozpoczętego po 31.12.2026" in odp.text
    assert not (ustawienia.cfg.sciezka("biezace") / "2026" / "cit").exists()


@SPOLKA
def test_ekran_ma_wybor_roku_i_pokazuje_wybrany_rok(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    # Zegar strony to 1.10.2026, a za 2027 rok nie ma jeszcze podstawy: sam wybór roku w formularzu
    # musi przełączyć ekran na 2027, bez ręcznej zmiany adresu.
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)

    strona = klient.get("/estonski?rok=2027")

    assert strona.status_code == 200
    assert re.search(r'<form method="get" action="/estonski(?:\?[^"]*)?"', strona.text)
    assert '<input type="number" id="rok-estonski" name="rok" value="2027" required>' in strona.text
    assert "Za 2027 r. nie ma wpisanej podstawy." in strona.text


@SPOLKA
def test_formularze_estonskiego_nie_powtarzaja_identyfikatorow_pol(klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna):
    """Każde pole formularza ma id z prefiksem tego formularza. Bez prefiksu `od`, `rok`, `kwota` i `podstawa_id`
    powtarzały się w trzech albo czterech formularzach, a etykieta prowadziła do pola z innego formularza."""
    _kartoteka_przed_ryczaltem(ustawienia, baza_ksiegowa)

    strona = klient.get("/estonski?rok=2027").text

    identyfikatory = re.findall(r'<(?:input|select|textarea)\b[^>]*\sid="([^"]+)"', strona)
    assert sorted({i for i in identyfikatory if identyfikatory.count(i) > 1}) == []
    for id_pola in (
        "oswiadczenia-od", "status-rok", "zawiadomienie-od", "podstawa-kwota", "zaplata-kwota",
        "wplata-cofnij-kwota", "podstawa-usun-podstawa_id", "cit8e-rok",
    ):
        assert f'id="{id_pola}"' in strona, id_pola


@SPOLKA
def test_spolka_rozpoczynajaca_bez_kartoteki_wybiera_zaliczki_na_stronie(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    # Konfiguracja: rozpoczęcie 1.01.2026. Bez kartoteki CIT przed tym dniem zawiadomienie bierze zaliczki z formularza.
    baza_ksiegowa.execute("DELETE FROM profil_cit")
    baza_ksiegowa.commit()
    _zapisz_warunki(klient, csrf_sesji)

    odp = klient.post(
        "/estonski/zawiadomienie",
        data={
            "csrf": csrf_sesji, "token_operacji": TOKEN + "zaw", "od": "2026-01-01",
            "data_zlozenia": "2026-01-20", "stawka": "maly", "zaliczki": "kwartalna", "potwierdzenie": _FRAZA_ZAW,
        },
    )

    assert "Zawiadomienie ZAW-RD zapisane: ryczałt od 2026-01-01." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM estonski_zawiadomienie") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM profil_cit WHERE czestotliwosc_zaliczek = 'kwartalna'") == 1
