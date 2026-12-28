"""Ekran „Wspólnicy spółki cywilnej” na stronie: lista, dopisanie wspólnika i policzenie
zaliczek za miesiąc. Ekran jest tylko dla spółki cywilnej (404 dla JDG i sp. z o.o.).
Mutacje dowodzą skutkiem: wiersz w `wspolnik_spolki` albo `zaliczka_wspolnika` i wpis w
`dziennik_zdarzen`, nie samym kodem odpowiedzi.
"""

from __future__ import annotations

import re
from html import unescape

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika, wiersze

TOKEN_DODAJ = "token-wspolnik-0123456789abcdef"
TOKEN_ZMIANY = "token-zaliczki-0123456789abcdef"


def _liczba(ustawienia, sql: str) -> int:
    return int(wiersze(ustawienia, sql)[0][0])


def _dodaj(
    klient,
    csrf: str,
    *,
    nazwa: str,
    udzial: str,
    forma: str = "liniowy",
    token: str = TOKEN_DODAJ,
    obowiazuje_od: str = "2027-01-01",
):
    return klient.post(
        "/wspolnicy-spolki/dodaj",
        data={
            "csrf": csrf,
            "token_operacji": token,
            "nazwa": nazwa,
            "udzial": udzial,
            "forma": forma,
            "obowiazuje_od": obowiazuje_od,
        },
    )


def _nowy_token(odpowiedz, id_pola: str) -> str:
    """Token, który odpowiedź podmienia w polu formularza `id_pola` (hx-swap-oob). Brak pola to błąd testu."""
    dopasowanie = re.search(rf'id="{id_pola}" name="token_operacji" value="([^"]+)" hx-swap-oob', odpowiedz.text)
    assert dopasowanie is not None, odpowiedz.text
    return dopasowanie.group(1)


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
@pokrywa_mutacje("popraw_wspolnika_spolki")
def test_post_popraw_zmienia_udzial_i_zapisuje_dziennik(klient, csrf_sesji, ustawienia):
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2").status_code == 200
    odp = klient.post(
        "/wspolnicy-spolki/popraw",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "token-popraw-0123456789abcdef",
            "wspolnik_id": "1",
            "udzial": "1/3",
            "forma": "liniowy",
            "obowiazuje_od": "2027-01-01",
        },
    )
    assert odp.status_code == 200
    assert "Poprawiono wspólnika Anna Testowa: udział 1/3, liniowy." in odp.text
    assert _liczba(ustawienia, "SELECT count(*) FROM wspolnik_spolki WHERE udzial_licznik = 1 AND udzial_mianownik = 3") == 1
    assert liczba_dziennika(ustawienia, "spolka.wspolnik.popraw") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_zly_format_miesiaca_pokazuje_komunikat_a_nie_500(klient, csrf_sesji):
    """`01-2027` dawałoby rok `01-2` w składkach i błąd 500. Strona mamy pokazać odmowę o formacie miesiąca,
    bez zaliczek i bez składek za ten napis."""
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2").status_code == 200

    odp = klient.get("/wspolnicy-spolki", params={"miesiac": "01-2027"})

    assert odp.status_code == 200
    assert "w formacie RRRR-MM, np. 2027-01." in odp.text
    assert "Za 01-2027 nie ma zapisanych zaliczek" not in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_formularz_poprawki_zapisuje_wspolnika_pokazanego(klient, csrf_sesji, ustawienia):
    """Dwóch wspólników o różnych danych. Formularz poprawki ma ukryte `wspolnik_id` tego, którego dane
    strona pokazuje (`?wybrany=2`), a nie listy z pierwszym wspólnikiem. Zapis idzie do wspólnika 2, wspólnik 1 zostaje."""
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/3").status_code == 200
    assert _dodaj(
        klient, csrf_sesji, nazwa="Jan Testowy", udzial="2/3", forma="skala", token="token-wspolnik-2-0123456789abcdef"
    ).status_code == 200

    pokazany = klient.get("/wspolnicy-spolki", params={"wybrany": "2"})

    assert pokazany.status_code == 200
    assert re.findall(r'name="wspolnik_id" value="(\d+)"', pokazany.text) == ["2"]
    assert 'id="popraw-wspolnik"' not in pokazany.text
    assert "Wspólnik: <strong>Jan Testowy</strong>" in pokazany.text

    odp = klient.post(
        "/wspolnicy-spolki/popraw",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "token-popraw-2-0123456789abcdef",
            "wspolnik_id": "2",
            "udzial": "2/3",
            "forma": "liniowy",
            "obowiazuje_od": "2027-01-01",
        },
    )

    assert odp.status_code == 200
    assert "Poprawiono wspólnika Jan Testowy: udział 2/3, liniowy." in odp.text
    assert _liczba(
        ustawienia,
        "SELECT count(*) FROM wspolnik_spolki WHERE id = 2 AND udzial_licznik = 2 AND udzial_mianownik = 3 "
        "AND forma_opodatkowania = 'liniowy'",
    ) == 1
    assert _liczba(
        ustawienia,
        "SELECT count(*) FROM wspolnik_spolki WHERE id = 1 AND udzial_licznik = 1 AND udzial_mianownik = 3 "
        "AND forma_opodatkowania = 'liniowy'",
    ) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
@pokrywa_mutacje("zakoncz_wspolnika_spolki")
def test_post_zakoncz_ustawia_koniec_udzialu_i_zapisuje_dziennik(klient, csrf_sesji, ustawienia):
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2").status_code == 200
    odp = klient.post(
        "/wspolnicy-spolki/zakoncz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "token-zakoncz-0123456789abcdef",
            "wspolnik_id": "1",
            "obowiazuje_do": "2027-06-30",
        },
    )
    assert odp.status_code == 200
    assert "Zakończono udział wspólnika Anna Testowa z dniem 2027-06-30." in odp.text
    assert _liczba(ustawienia, "SELECT count(*) FROM wspolnik_spolki WHERE id = 1 AND obowiazuje_do = '2027-06-30'") == 1
    assert liczba_dziennika(ustawienia, "spolka.wspolnik.zakoncz") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_strona_pokazuje_wspolnikow_i_formularze(klient, csrf_sesji):
    odp = klient.get("/wspolnicy-spolki")
    assert odp.status_code == 200
    assert 'action="/wspolnicy-spolki/dodaj"' in odp.text
    assert 'action="/wspolnicy-spolki/policz"' in odp.text
    assert "Spółka nie ma jeszcze wspólników" in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_pozycja_wspolnikow_jest_w_menu_spolki_cywilnej(klient, csrf_sesji):
    odp = klient.get("/wspolnicy-spolki")
    assert 'href="/wspolnicy-spolki"' in odp.text
    assert "Wspólnicy spółki cywilnej" in odp.text


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_ekran_wspolnikow_nie_istnieje_dla_innej_formy(klient, csrf_sesji):
    """JDG nie ma wspólników, a sp. z o.o. płaci CIT, nie PIT wspólników: trasa odpowiada 404."""
    assert klient.get("/wspolnicy-spolki").status_code == 404


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
@pokrywa_mutacje("dodaj_wspolnika_spolki")
def test_post_dodaje_wspolnika_i_zapisuje_dziennik(klient, csrf_sesji, ustawienia):
    odp = _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2")
    assert odp.status_code == 200
    assert "Dopisano wspólnika Anna Testowa: udział 1/2, liniowy." in odp.text
    assert (
        _liczba(
            ustawienia,
            "SELECT count(*) FROM wspolnik_spolki WHERE nazwa = 'Anna Testowa' "
            "AND udzial_licznik = 1 AND udzial_mianownik = 2 AND forma_opodatkowania = 'liniowy'",
        )
        == 1
    )
    assert liczba_dziennika(ustawienia, "spolka.wspolnik.dodaj") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
@pytest.mark.parametrize("udzial", ["50%", "1/0", "0,5"])
def test_zly_udzial_odmawia_i_nie_zapisuje(klient, csrf_sesji, ustawienia, udzial):
    odp = _dodaj(klient, csrf_sesji, nazwa="Jan Testowy", udzial=udzial)
    assert odp.status_code == 200
    assert "nie jest ułamkiem L/M" in odp.text
    assert _liczba(ustawienia, "SELECT count(*) FROM wspolnik_spolki") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
@pokrywa_mutacje("policz_zaliczki_wspolnikow")
@pokrywa_mutacje("cofnij_zaliczki_wspolnikow")
def test_post_policzy_zaliczki_i_pokaze_je_za_miesiac(klient, csrf_sesji, ustawienia):
    """Dwóch wspólników po 1/2: udziały sumują się do 1, więc zaliczki się liczą i zapisują."""
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2").status_code == 200
    assert (
        _dodaj(klient, csrf_sesji, nazwa="Jan Testowy", udzial="1/2", token="token-jan-0123456789abcdef").status_code
        == 200
    )
    for wspolnik_id, token in (("1", "token-skladki-anna-0123456789abcdef"), ("2", "token-skladki-jan-0123456789abcdef")):
        zero = klient.post(
            "/wspolnicy-spolki/skladki",
            data={
                "csrf": csrf_sesji,
                "token_operacji": token,
                "wspolnik_id": wspolnik_id,
                "miesiac": "2027-01",
                "spoleczne": "0",
                "zdrowotna": "0",
            },
        )
        assert zero.status_code == 200
    odp = klient.post(
        "/wspolnicy-spolki/policz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_ZMIANY, "miesiac": "2027-01"},
    )
    assert odp.status_code == 200
    assert "Policzono zaliczki wspólników za 2027-01: 2." in odp.text
    assert _liczba(ustawienia, "SELECT count(*) FROM zaliczka_wspolnika WHERE miesiac = '2027-01'") == 2
    # Jeden wpis dziennika na wspólnika: każda zaliczka zapisana osobno.
    assert liczba_dziennika(ustawienia, "spolka.zaliczka.policz") == 2

    pokaz = klient.get("/wspolnicy-spolki?miesiac=2027-01")
    assert pokaz.status_code == 200
    assert "Zaliczka za miesiąc" in pokaz.text
    assert "Anna Testowa" in pokaz.text and "Jan Testowy" in pokaz.text

    cofniete = klient.post(
        "/wspolnicy-spolki/cofnij",
        data={"csrf": csrf_sesji, "token_operacji": "token-cofnij-0123456789abcdef", "miesiac": "2027-01"},
    )
    assert "Usunięto zaliczki wspólników za 2027-01: 2." in cofniete.text
    assert _liczba(ustawienia, "SELECT count(*) FROM zaliczka_wspolnika") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_policz_i_cofnij_zostaja_na_stronie_z_linkiem_do_miesiaca(klient, csrf_sesji, ustawienia):
    """Wynik zostaje na stronie bez przeładowania (HX-Refresh gubi komunikat), z linkiem do ?miesiac=. Odpowiedź
    niesie nowy token pola każdego formularza (hx-swap-oob), więc policz, cofnij i policz znów to nowe operacje."""
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2").status_code == 200
    assert (
        _dodaj(klient, csrf_sesji, nazwa="Jan Testowy", udzial="1/2", token="token-jan-0123456789abcdef").status_code
        == 200
    )
    for wspolnik_id, token in (("1", "token-skladki-anna-0123456789abcdef"), ("2", "token-skladki-jan-0123456789abcdef")):
        zero = klient.post(
            "/wspolnicy-spolki/skladki",
            data={
                "csrf": csrf_sesji,
                "token_operacji": token,
                "wspolnik_id": wspolnik_id,
                "miesiac": "2027-01",
                "spoleczne": "0",
                "zdrowotna": "0",
            },
        )
        assert zero.status_code == 200

    odp = klient.post(
        "/wspolnicy-spolki/policz",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_ZMIANY, "miesiac": "2027-01"},
    )
    assert odp.status_code == 200
    assert "HX-Refresh" not in odp.headers
    assert "Policzono zaliczki wspólników za 2027-01: 2." in odp.text
    assert 'href="/wspolnicy-spolki?miesiac=2027-01"' in odp.text
    nowy_policz = _nowy_token(odp, "tok-policz")
    assert nowy_policz != TOKEN_ZMIANY

    cofniete = klient.post(
        "/wspolnicy-spolki/cofnij",
        data={"csrf": csrf_sesji, "token_operacji": "token-cofnij-0123456789abcdef", "miesiac": "2027-01"},
    )
    assert cofniete.status_code == 200
    assert "HX-Refresh" not in cofniete.headers
    assert "Usunięto zaliczki wspólników za 2027-01: 2." in cofniete.text
    assert 'href="/wspolnicy-spolki?miesiac=2027-01"' in cofniete.text
    assert _nowy_token(cofniete, "tok-cofnij") != "token-cofnij-0123456789abcdef"

    # Po cofnięciu policz znów tokenem z odpowiedzi policzenia: to nowa operacja i zaliczki wracają.
    ponownie = klient.post(
        "/wspolnicy-spolki/policz",
        data={"csrf": csrf_sesji, "token_operacji": nowy_policz, "miesiac": "2027-01"},
    )
    assert ponownie.status_code == 200
    assert "Policzono zaliczki wspólników za 2027-01: 2." in ponownie.text
    assert _liczba(ustawienia, "SELECT count(*) FROM zaliczka_wspolnika") == 2


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
@pokrywa_mutacje("zapisz_skladki_wspolnika_spolki")
def test_post_zapisuje_skladki_wspolnika_i_pokazuje_odliczenie(klient, csrf_sesji, ustawienia):
    """Składki za styczeń: społeczne 1 000,00 zł i zdrowotna 400,00 zł. Zapis idzie do tabeli i do dziennika."""
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2").status_code == 200
    odp = klient.post(
        "/wspolnicy-spolki/skladki",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "token-skladki-0123456789abcdef",
            "wspolnik_id": "1",
            "miesiac": "2027-01",
            "spoleczne": "1000,00",
            "zdrowotna": "400,00",
        },
    )
    assert odp.status_code == 200
    assert "Zapisano składki wspólnika za 2027-01" in odp.text
    assert _liczba(ustawienia, "SELECT count(*) FROM skladki_wspolnika_spolki WHERE miesiac = '2027-01'") == 1
    assert liczba_dziennika(ustawienia, "spolka.skladki.zapisz") == 1

    pokaz = klient.get("/wspolnicy-spolki?miesiac=2027-01")
    assert pokaz.status_code == 200
    # Separator tysięcy na stronie to wąska spacja (U+202F, `web/formaty.SEPARATOR_TYSIECY`).
    assert "2027-01" in pokaz.text and "1\u202f000,00" in pokaz.text


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_poprawka_pokazuje_dane_wybranego_wspolnika(klient, csrf_sesji, ustawienia):
    # Dwaj wspólnicy o różnym udziale, dacie i formie: poprawka z ?wybrany=2 ma pokazać dane drugiego,
    # a nie pierwszego z listy. Wspólnik nr 1 to Anna (1/2, skala), nr 2 to Jan (1/3, liniowy, od 2027-02-01).
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2", forma="skala").status_code == 200
    assert (
        _dodaj(
            klient,
            csrf_sesji,
            nazwa="Jan Testowy",
            udzial="1/3",
            forma="liniowy",
            token="token-dodaj-jan-0123456789abcdef",
            obowiazuje_od="2027-02-01",
        ).status_code
        == 200
    )

    odp = klient.get("/wspolnicy-spolki?wybrany=2")

    assert odp.status_code == 200
    assert 'value="1/3"' in odp.text
    assert 'value="2027-02-01"' in odp.text
    assert '<option value="liniowy" selected>liniowy</option>' in odp.text
    assert '<option value="2" selected>Jan Testowy, nr 2, od 2027-02-01, do bez końca</option>' in odp.text
    assert '<option value="1" selected>' not in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_odmowa_zwalnia_token_i_poprawiony_udzial_wykonuje_sie_tym_samym_formularzem(klient, csrf_sesji, ustawienia):
    # Udział 50 % odmawia bez zapisu i nie odświeża strony. Poprawka 1/2 wysłana tym samym tokenem ma się wykonać.
    odmowa = _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="50%")
    assert "nie jest ułamkiem L/M" in odmowa.text
    assert "HX-Refresh" not in odmowa.headers
    assert _liczba(ustawienia, "SELECT count(*) FROM wspolnik_spolki") == 0

    odp = _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2")
    assert "Dopisano wspólnika Anna Testowa: udział 1/2, liniowy." in odp.text
    assert _liczba(ustawienia, "SELECT count(*) FROM wspolnik_spolki") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_sukces_dopisania_odswieza_strone(klient, csrf_sesji, ustawienia):
    odp = _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2")
    assert odp.status_code == 200
    assert odp.headers.get("HX-Refresh") == "true"


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_dopisanie_bez_wyboru_formy_odmawia_i_nie_zapisuje_liniowego(klient, csrf_sesji, ustawienia):
    # Pusta forma (pozycja „wybierz formę”) nie dostaje po cichu „liniowy”: usługa odmawia, wiersza nie ma.
    odp = _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2", forma="")
    assert "nieznana" in odp.text
    assert _liczba(ustawienia, "SELECT count(*) FROM wspolnik_spolki") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
@pokrywa_mutacje("usun_wspolnika_spolki")
def test_post_usuwa_pomylkowego_wspolnika_i_zapisuje_dziennik(klient, csrf_sesji, ustawienia):
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2").status_code == 200
    odp = klient.post(
        "/wspolnicy-spolki/usun",
        data={"csrf": csrf_sesji, "token_operacji": "token-usun-0123456789abcdef", "wspolnik_id": "1"},
    )
    assert odp.status_code == 200
    assert "Usunięto wspólnika Anna Testowa. Ślad zostaje w dzienniku." in odp.text
    assert _liczba(ustawienia, "SELECT count(*) FROM wspolnik_spolki") == 0
    assert liczba_dziennika(ustawienia, "spolka.wspolnik.usun") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_skladki_ponowny_zapis_po_innej_kwocie_zostawia_pierwsza_kwote(klient, csrf_sesji, ustawienia):
    """A, B, A z jednym tokenem. Składki za miesiąc w bazie zostają z kwotą A, a wiersz jest jeden."""
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2").status_code == 200
    for spoleczne in ("1000,00", "1100,00", "1000,00"):
        odp = klient.post(
            "/wspolnicy-spolki/skladki",
            data={
                "csrf": csrf_sesji,
                "token_operacji": "token-skladki-ponownie-0123456789abcdef",
                "wspolnik_id": "1",
                "miesiac": "2027-01",
                "spoleczne": spoleczne,
                "zdrowotna": "400,00",
            },
        )
        assert "Zapisano składki wspólnika za 2027-01" in odp.text, odp.text
    assert wiersze(
        ustawienia, "SELECT spoleczne_grosze, zdrowotna_grosze FROM skladki_wspolnika_spolki"
    ) == [(100000, 40000)]


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
def test_dwa_zapisy_skladek_z_tego_samego_formularza_daja_dwa_miesiace(klient, csrf_sesji, ustawienia):
    """Formularz składek zostaje z tym samym tokenem po pierwszym zapisie. Drugi zapis z innym miesiącem i kwotą
    to nowy wiersz: skrót danych odróżnia go od powtórki. Bez skrótu dostawał wynik pierwszego zapisu i nic nie zapisywał."""
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2").status_code == 200
    dane = {
        "csrf": csrf_sesji,
        "token_operacji": "token-skladki-dwa-0123456789abcdef",
        "wspolnik_id": "1",
        "miesiac": "2027-01",
        "spoleczne": "1000,00",
        "zdrowotna": "400,00",
    }

    pierwszy = klient.post("/wspolnicy-spolki/skladki", data=dane)
    drugi = klient.post("/wspolnicy-spolki/skladki", data={**dane, "miesiac": "2027-02", "spoleczne": "1100,00"})

    assert pierwszy.status_code == drugi.status_code == 200
    assert "Zapisano składki wspólnika za 2027-02" in drugi.text
    assert _liczba(ustawienia, "SELECT count(*) FROM skladki_wspolnika_spolki") == 2
    assert "HX-Refresh" not in drugi.headers


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
@pokrywa_mutacje("zapisz_skladki_wspolnika_spolki")
def test_po_zapisie_skladek_odsylacz_zostaje_na_wspolniku_i_nazywa_go_przy_tabeli(klient, csrf_sesji, ustawienia):
    """Składki wspólnika nr 2 za styczeń. Odsyłacz „Odśwież widok” niesie wybranego wspólnika, więc strona wraca na
    niego: jego nazwa stoi przy tabeli składek, a w poprawce wybrany jest wspólnik nr 2. Przed poprawką odsyłacz niósł
    tylko miesiąc, widok wracał na wspólnika nr 1."""
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/3").status_code == 200
    assert (
        _dodaj(klient, csrf_sesji, nazwa="Jan Testowy", udzial="1/3", token="token-jan-0123456789abcdef").status_code
        == 200
    )
    odp = klient.post(
        "/wspolnicy-spolki/skladki",
        data={
            "csrf": csrf_sesji,
            "token_operacji": "token-skladki-jan-odsylacz-0123456789abcdef",
            "wspolnik_id": "2",
            "miesiac": "2027-01",
            "spoleczne": "1000,00",
            "zdrowotna": "400,00",
        },
    )
    assert odp.status_code == 200, odp.text
    odsylacz = unescape(re.search(r'href="(/wspolnicy-spolki\?[^"]*)"', odp.text).group(1))
    assert odsylacz == "/wspolnicy-spolki?miesiac=2027-01&wybrany=2"
    assert _liczba(ustawienia, "SELECT count(*) FROM skladki_wspolnika_spolki WHERE miesiac = '2027-01'") == 1
    assert liczba_dziennika(ustawienia, "spolka.skladki.zapisz") == 1

    pokaz = klient.get(odsylacz)

    assert pokaz.status_code == 200
    assert '<option value="2" selected>' in pokaz.text
    assert '<option value="1" selected>' not in pokaz.text
    assert "<caption>Składki wspólnika: Jan Testowy</caption>" in pokaz.text


@pytest.mark.parametrize("forma_prawna", ["sp_cywilna"])
@pytest.mark.parametrize("miesiac", ["01-2027", "2027-13"])
def test_zly_miesiac_w_adresie_to_komunikat_na_stronie_a_nie_blad_500(klient, csrf_sesji, ustawienia, miesiac):
    """Miesiąc spoza RRRR-MM (w tym `2027-13`) w adresie to komunikat na stronie. Składki i zaliczki czytają rok
    i miesiąc z tego napisu, więc bez kontroli kończyło się błędem 500 albo pustym odczytem bez wyjaśnienia."""
    assert _dodaj(klient, csrf_sesji, nazwa="Anna Testowa", udzial="1/2").status_code == 200

    odp = klient.get(f"/wspolnicy-spolki?miesiac={miesiac}")

    assert odp.status_code == 200
    assert "w formacie RRRR-MM" in odp.text
