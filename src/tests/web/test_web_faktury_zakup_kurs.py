"""Strona faktury zakupu w walucie bez kursu NBP (K2.3): formularz w szczegółach i trasa
`POST /faktury-zakup/{id}/kurs`.

Strona woła tę samą funkcję co CLI (`polecenia.uzupelnij_kurs_zakupu`). Kurs z NBP idzie przez
kolejkę `faktura_kurs_uzupelnij`, bo strona nie ma sieci. Dowód to wiersz w bazie, wpis w dzienniku
i zadanie w kolejce, a nie sama odpowiedź HTTP.

Liczby policzone ręcznie: 1000,00 EUR netto po kursie 4,31 to 4310,00 zł.
"""

from __future__ import annotations

import json
import re

from tests.web.dane_faktur import TOKEN, liczba, wiersz, wstaw_fakture_zakupu
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN_NBP = "token-kurs-nbp-0123456789ab"


def _podstawa(csrf: str, token: str = TOKEN) -> dict[str, str]:
    return {"csrf": csrf, "token_operacji": token}


def test_szczegoly_faktury_w_walucie_bez_kursu_maja_formularz(klient, csrf_sesji, baza_ksiegowa):
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    html = klient.get("/faktury-zakup/1?rok=2026").text
    assert "Uzupełnij kurs NBP (EUR)" in html
    assert re.search(r'action="/faktury-zakup/1/kurs(?:\?okres=[0-9]{4}-[0-9]{2})"', html)
    assert 'name="tryb" value="nbp"' in html
    assert 'name="tryb" value="reczny"' in html


def test_faktura_w_zlotych_nie_ma_formularza_kursu(klient, csrf_sesji, baza_ksiegowa):
    wstaw_fakture_zakupu(baza_ksiegowa)
    assert "Uzupełnij kurs NBP" not in klient.get("/faktury-zakup/1?rok=2026").text


@pokrywa_mutacje("uzupelnij_kurs_zakupu")
def test_kurs_reczny_zapisuje_od_razu_i_raz_na_token(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    dane = {**_podstawa(csrf_sesji), "tryb": "reczny", "kurs": "4,31", "tabela": "173/A/NBP/2026"}

    odp = klient.post("/faktury-zakup/1/kurs", data=dane)

    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT kurs_nbp, tabela_nbp, netto_pln FROM faktura_zakupu WHERE id = 1") == (
        "4,31",
        "173/A/NBP/2026",
        "4310.00",
    )
    # Ten sam token drugi raz nie dopisuje drugiego zapisu ani wpisu w dzienniku.
    assert klient.post("/faktury-zakup/1/kurs", data=dane).status_code == 200
    assert (
        liczba(
            ustawienia,
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_zakupu_kurs_uzupelniony'",
        )
        == 1
    )


def test_kurs_reczny_z_bledem_to_400_z_powodem_i_nic_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    # Tokeny poprawne jak z formularza, więc 400 pochodzi z walidacji kursu (uslugi/kursy.py), a nie z kontroli tokenu.
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    przypadki = (
        ({"kurs": "0", "tabela": "173/A/NBP/2026"}, "Kurs musi być dodatni."),
        ({"kurs": "4,31", "tabela": ""}, "Podaj numer tabeli NBP"),
    )
    for numer, (zmiana, powod) in enumerate(przypadki):
        odp = klient.post(
            "/faktury-zakup/1/kurs",
            data={**_podstawa(csrf_sesji, token=f"{TOKEN}-{numer}"), "tryb": "reczny", **zmiana},
        )
        assert odp.status_code == 400, odp.text
        assert powod in odp.text
    assert wiersz(ustawienia, "SELECT kurs_nbp FROM faktura_zakupu WHERE id = 1") == (None,)
    assert (
        liczba(
            ustawienia,
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'faktura_zakupu_kurs_uzupelniony'",
        )
        == 0
    )


def test_kurs_nbp_zleca_zadanie_w_kolejce_bez_zapisu_od_razu(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")

    odp = klient.post("/faktury-zakup/1/kurs", data={**_podstawa(csrf_sesji, TOKEN_NBP), "tryb": "nbp"})

    assert odp.status_code == 200, odp.text
    rodzaj, parametry = wiersz(ustawienia, "SELECT rodzaj, parametry FROM kolejka_zadan")
    assert rodzaj == "faktura_kurs_uzupelnij"
    assert json.loads(parametry) == {"faktura_zakupu_id": 1, "z_nbp": True}
    assert wiersz(ustawienia, "SELECT kurs_nbp FROM faktura_zakupu WHERE id = 1") == (None,)


def test_nieznany_tryb_to_400_i_nic_nie_jest_zlecane(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    assert klient.post("/faktury-zakup/1/kurs", data={**_podstawa(csrf_sesji), "tryb": ""}).status_code == 400
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def _dane_kursu_nbp(csrf: str) -> dict[str, str]:
    # Wystawienie 5.08, wykonanie 30.07, zapłata 10.08: kurs PIT z 5.08, kurs VAT z 30.07 (wcześniejsza data).
    # Trasa `kurs-nbp` czyta osobny token `token_kurs_nbp` (nie `token_operacji` z formularza księgowania).
    return {
        "csrf": csrf,
        "token_kurs_nbp": TOKEN_NBP,
        "waluta": "EUR",
        "data_wystawienia": "2026-08-05",
        "data_wykonania": "2026-07-30",
        "data_zaplaty": "2026-08-10",
    }


def test_pit_i_vat_z_jednego_formularza_zlecaja_dwa_kursy(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """Przyciski PIT i VAT dzielą token formularza. Każdy cel ma inny dzień kursu, więc drugi
    klik nie może dostać konfliktu tokenu (409) i musi zlecić własne zadanie."""
    odp_pit = klient.post("/faktury-zakup/kurs-nbp", data={**_dane_kursu_nbp(csrf_sesji), "cel": "pit"})
    odp_vat = klient.post("/faktury-zakup/kurs-nbp", data={**_dane_kursu_nbp(csrf_sesji), "cel": "vat"})

    assert odp_pit.status_code == 200, odp_pit.text
    assert odp_vat.status_code == 200, odp_vat.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 2
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan WHERE parametry LIKE '%2026-08-05%'") == 1
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan WHERE parametry LIKE '%2026-07-30%'") == 1


def test_ponowne_klikniecie_tego_samego_kursu_nie_dopisuje_zadania(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    dane = {**_dane_kursu_nbp(csrf_sesji), "cel": "pit"}
    assert klient.post("/faktury-zakup/kurs-nbp", data=dane).status_code == 200
    assert klient.post("/faktury-zakup/kurs-nbp", data=dane).status_code == 200
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 1


def test_kurs_reczny_po_odmowie_przyjmuje_poprawke_tym_samym_tokenem(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    """C233#1: kurs równy zero to odmowa bez zapisu, więc token się zwalnia, a poprawka tym samym tokenem się wykonuje.
    Ręcznie: 1000,00 EUR netto × kurs 4,31 = 4310,00 zł netto w KPiR."""
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    dane = {**_podstawa(csrf_sesji), "tryb": "reczny", "tabela": "173/A/NBP/2026"}

    odmowa = klient.post("/faktury-zakup/1/kurs", data={**dane, "kurs": "0"})
    poprawka = klient.post("/faktury-zakup/1/kurs", data={**dane, "kurs": "4,31"})

    assert odmowa.status_code == 400, odmowa.text
    assert poprawka.status_code == 200, poprawka.text
    assert wiersz(ustawienia, "SELECT kurs_nbp, netto_pln FROM faktura_zakupu WHERE id = 1") == ("4,31", "4310.00")


def test_kurs_vat_bez_daty_zaplaty_i_bez_znacznika_to_400_i_nic_nie_zlecane(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    # Ta sama kontrola co przy zapisie faktury: pusta data bez „niezapłacona” to odmowa, bo dzień obowiązku VAT
    # zależy od tej decyzji. Bez tej kontroli trasa liczyła pustą datę jak niezapłaconą i zlecała kurs.
    dane = {**_dane_kursu_nbp(csrf_sesji), "cel": "vat", "data_zaplaty": ""}

    odp = klient.post("/faktury-zakup/kurs-nbp", data=dane)

    assert odp.status_code == 400, odp.text
    assert "niezapłacona" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_kurs_vat_z_data_zaplaty_i_znacznikiem_naraz_to_400_i_nic_nie_zlecane(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    dane = {**_dane_kursu_nbp(csrf_sesji), "cel": "vat", "niezaplacona": "tak"}

    odp = klient.post("/faktury-zakup/kurs-nbp", data=dane)

    assert odp.status_code == 400, odp.text
    assert "nie oba naraz" in odp.text
    assert liczba(ustawienia, "SELECT count(*) FROM kolejka_zadan") == 0


def test_kurs_vat_niezaplaconej_zleca_kurs_z_dnia_wykonania(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    # Bez zapłaty obowiązek VAT przypada z wykonaniem usługi (art. 19a ust. 1): 30.07.2026, nie 5.08.2026.
    dane = {**_dane_kursu_nbp(csrf_sesji), "cel": "vat", "data_zaplaty": "", "niezaplacona": "tak"}

    odp = klient.post("/faktury-zakup/kurs-nbp", data=dane)

    assert odp.status_code == 200, odp.text
    assert json.loads(wiersz(ustawienia, "SELECT parametry FROM kolejka_zadan")[0]) == {
        "waluta": "EUR",
        "na_dzien": "2026-07-30",
    }


def _kurs_pit_bez_vat(baza):
    """Faktura EUR z kursem PIT 4,31. Wykonanie 7.09, więc dzień tabeli VAT (4.09) różni się od dnia PIT i kursu VAT brakuje."""
    wstaw_fakture_zakupu(baza, waluta="EUR")
    baza.execute(
        "UPDATE faktura_zakupu SET data_wystawienia = '2026-09-08', data_wykonania = '2026-09-07', "
        "kurs_nbp = '4,31', tabela_nbp = '173/A/NBP/2026', netto_pln = '431.00' WHERE id = 1"
    )
    baza.commit()


def test_strona_pokazuje_poprawe_pit_gdy_brakuje_jeszcze_kursu_vat(klient, csrf_sesji, baza_ksiegowa):
    _kurs_pit_bez_vat(baza_ksiegowa)

    html = klient.get("/faktury-zakup/1?rok=2026").text

    assert 'name="kurs" inputmode="decimal"' in html
    assert 'name="kurs" inputmode="decimal" required' not in html


def test_strona_przyjmuje_sam_kurs_vat_gdy_kurs_pit_zapisany(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _kurs_pit_bez_vat(baza_ksiegowa)
    dane = {**_podstawa(csrf_sesji), "tryb": "reczny", "kurs_vat": "4,30", "tabela_vat": "173/B/NBP/2026"}

    odp = klient.post("/faktury-zakup/1/kurs", data=dane)

    assert odp.status_code == 200, odp.text
    assert wiersz(ustawienia, "SELECT kurs_nbp, kurs_vat, tabela_vat FROM faktura_zakupu WHERE id = 1") == (
        "4,31",
        "4,30",
        "173/B/NBP/2026",
    )


def test_strona_zglasza_poprawiono_przy_poprawce_kursu_pit(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _kurs_pit_bez_vat(baza_ksiegowa)
    dane = {**_podstawa(csrf_sesji), "tryb": "reczny", "kurs": "4,20", "tabela": "174/A/NBP/2026"}

    odp = klient.post("/faktury-zakup/1/kurs", data=dane)

    assert odp.status_code == 200, odp.text
    assert "Poprawiono kurs" in odp.text
    assert wiersz(ustawienia, "SELECT kurs_nbp, tabela_nbp FROM faktura_zakupu WHERE id = 1") == ("4,20", "174/A/NBP/2026")
