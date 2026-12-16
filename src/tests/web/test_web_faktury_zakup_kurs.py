"""Strona faktury zakupu w walucie bez kursu NBP (K2.3): formularz w szczegółach i trasa
`POST /faktury-zakup/{id}/kurs`.

Strona woła tę samą funkcję co CLI (`polecenia.uzupelnij_kurs_zakupu`). Kurs z NBP idzie przez
kolejkę `faktura_kurs_uzupelnij`, bo strona nie ma sieci. Dowód to wiersz w bazie, wpis w dzienniku
i zadanie w kolejce, a nie sama odpowiedź HTTP.

Liczby policzone ręcznie: 1000,00 EUR netto po kursie 4,31 to 4310,00 zł.
"""

from __future__ import annotations

import json

from tests.web.dane_faktur import TOKEN, liczba, wiersz, wstaw_fakture_zakupu
from tests.web.mapa_pokrycia import pokrywa_mutacje

TOKEN_NBP = "token-kurs-nbp-0123456789ab"


def _podstawa(csrf: str, token: str = TOKEN) -> dict[str, str]:
    return {"csrf": csrf, "token_operacji": token}


def test_szczegoly_faktury_w_walucie_bez_kursu_maja_formularz(klient, csrf_sesji, baza_ksiegowa):
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    html = klient.get("/faktury-zakup/1?rok=2026").text
    assert "Uzupełnij kurs NBP (EUR)" in html
    assert 'action="/faktury-zakup/1/kurs"' in html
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


def test_kurs_reczny_z_bledem_to_400_i_nic_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    wstaw_fakture_zakupu(baza_ksiegowa, waluta="EUR")
    for zmiana in ({"kurs": "0", "tabela": "173/A/NBP/2026"}, {"kurs": "4,31", "tabela": ""}):
        odp = klient.post(
            "/faktury-zakup/1/kurs",
            data={**_podstawa(csrf_sesji, token=f"token-zly-{zmiana['kurs']}-{zmiana['tabela']}-0123"),
                  "tryb": "reczny", **zmiana},
        )
        assert odp.status_code == 400, odp.text
    assert wiersz(ustawienia, "SELECT kurs_nbp FROM faktura_zakupu WHERE id = 1") == (None,)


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
