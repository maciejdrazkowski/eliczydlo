"""Dziennik na stronie: dekret, storno, bilans otwarcia i stawka amortyzacji bilansowej.

Każdy POST woła te same polecenia co okno i CLI. Test sprawdza skutek w bazie (wiersz `dekret`,
zapisy `zapis` w groszach, wpis w dzienniku zdarzeń) i odmowę bez zapisu: dekret niezbilansowany,
pusta data, storno bez danych, bilans bez okresu. Każde zgłoszenie dostaje nowy token.

Ekran dziennika jest tylko dla spółki z o.o. (księgi handlowe), stąd `forma_prawna` = `sp_zoo`
w każdym teście: dla JDG strona odpowiada 404, co pokrywa osobny test ekranu.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, wiersze, zasiej_ksiegi

ADRES = "/ksiegi/dziennik"
TOKEN_DRUGI = "token-operacji-0f1e2d3c4b5a6978"
TOKEN_TRZECI = "token-operacji-8899aabbccddeeff"
TOKEN_CZWARTY = "token-operacji-1122334455667788"
TOKEN_PIATY = "token-operacji-99aabbccddeeff00"
TOKEN_WYCOFAJ = "token-operacji-5a4b3c2d1e0f9a8b"


def _dekrety(ustawienia) -> int:
    return int(wiersze(ustawienia, "SELECT count(*) FROM dekret")[0][0])


def _zapisy_dekretu(ustawienia, dekret_id: int) -> list[tuple]:
    """Zapisy dekretu: konto, strona i kwota w złotych (w bazie w groszach ze znakiem)."""
    return [
        (konto, strona, f"{Decimal(grosze) / 100:.2f}")
        for konto, strona, grosze in wiersze(
            ustawienia,
            "SELECT konto_numer, strona, kwota_grosze FROM zapis WHERE dekret_id = ? ORDER BY lp",
            (dekret_id,),
        )
    ]


def _formularz_dekretu(**zmiany: object) -> dict[str, object]:
    """Poprawny dekret bilansujący się: Wn 130 = Ma 700, w dwóch pozycjach."""
    dane: dict[str, object] = {
        "data_operacji_tekst": "2026-06-01",
        "data_zaksiegowania_tekst": "2026-06-01",
        "opis_dekretu": "Wpłata testowa",
        "dokument_id_tekst": "",
        "typ_dowodu": "",
        "uzasadnienie_dowodu": "",
        "wykaz_dowodow": "",
        "konto": ["130", "700"],
        "strona": ["Wn", "Ma"],
        "kwota": ["100,00", "100,00"],
        "opis": ["", ""],
    }
    dane.update(zmiany)
    return dane


@pokrywa_mutacje("zaksieguj_dekret")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zaksieguj_dekret_zapisuje_pozycje_i_wpis(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekrety_przed = _dekrety(ustawienia)
    zdarzenia_przed = int(wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen")[0][0])

    odp = klient.post(f"{ADRES}/zaksieguj", data={"csrf": csrf_sesji, "token_operacji": TOKEN, **_formularz_dekretu()})

    assert odp.status_code == 200
    assert "zaksięgowany" in odp.text
    assert _dekrety(ustawienia) == dekrety_przed + 1
    nowy_id = int(wiersze(ustawienia, "SELECT max(id) FROM dekret")[0][0])
    assert _zapisy_dekretu(ustawienia, nowy_id) == [("130", "Wn", "100.00"), ("700", "Ma", "100.00")]
    assert int(wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen")[0][0]) > zdarzenia_przed


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zaksieguj_niezbilansowany_dekret_odmawia_bez_zapisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekrety_przed = _dekrety(ustawienia)

    odp = klient.post(
        f"{ADRES}/zaksieguj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_DRUGI, **_formularz_dekretu(kwota=["100,00", "90,00"])},
    )

    assert odp.status_code == 200
    assert "niezbilansowany" in odp.text
    assert _dekrety(ustawienia) == dekrety_przed


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zaksieguj_pusta_data_odmawia_bez_zapisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekrety_przed = _dekrety(ustawienia)

    odp = klient.post(
        f"{ADRES}/zaksieguj",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_TRZECI, **_formularz_dekretu(data_operacji_tekst="")},
    )

    assert "Uzupełnij" in odp.text
    assert _dekrety(ustawienia) == dekrety_przed


@pokrywa_mutacje("stornuj_dekret")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_storno_zapisuje_nowy_dekret_i_odmawia_bez_zapisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekret_do_storna = int(wiersze(ustawienia, "SELECT min(id) FROM dekret WHERE status = 'zatwierdzony'")[0][0])
    dekrety_przed = _dekrety(ustawienia)

    pusty = klient.post(
        f"{ADRES}/storno",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_CZWARTY,
            "dekret": str(dekret_do_storna),
            "data_zaksiegowania_tekst": "",
            "opis_storna": "Storno testowe",
        },
    )
    assert "Uzupełnij" in pusty.text
    assert _dekrety(ustawienia) == dekrety_przed

    odp = klient.post(
        f"{ADRES}/storno",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_PIATY,
            "dekret": str(dekret_do_storna),
            "data_zaksiegowania_tekst": "2026-06-30",
            "opis_storna": "Storno testowe",
        },
    )
    assert odp.status_code == 200
    assert "Storno zapisane" in odp.text
    assert _dekrety(ustawienia) == dekrety_przed + 1


@pokrywa_mutacje("wycofaj_wiersz_vat_zakupu")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_wycofaj_vat_odmawia_dekretu_bez_storna_i_nic_nie_zapisuje(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    """G-1. Wycofanie wiersza VAT jest tylko po stornie. Dekret zatwierdzony (nie stornowany) odmawia: 400, bez wpisu
    `rejestr_vat_zakup_wycofany` w dzienniku. Formularz jest na stronie dziennika."""
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    dekret = int(wiersze(ustawienia, "SELECT min(id) FROM dekret WHERE status = 'zatwierdzony'")[0][0])

    strona = klient.get(ADRES)
    assert 'action="/ksiegi/dziennik/wycofaj-vat"' in strona.text

    odp = klient.post(
        f"{ADRES}/wycofaj-vat",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_WYCOFAJ, "dekret": str(dekret)},
    )
    assert odp.status_code == 400, odp.text
    assert "nie jest stornowany" in odp.text
    assert int(
        wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_zakup_wycofany'")[0][0]
    ) == 0


@pokrywa_mutacje("wprowadz_bilans_otwarcia")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_bilans_otwarcia_bez_okresu_odmawia_bez_zapisu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    dekrety_przed = _dekrety(ustawienia)
    zapisy_przed = wiersze(ustawienia, "SELECT count(*) FROM zapis")

    odp = klient.post(
        f"{ADRES}/bilans-otwarcia",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN,
            "okres": "",
            "opis_bilansu": "",
            "konto": ["130", "800"],
            "strona": ["Wn", "Ma"],
            "kwota": ["5000,00", "5000,00"],
        },
    )
    assert "Uzupełnij" in odp.text
    # Odmowa nie zostawia ani dekretu, ani wpisu w dzienniku zdarzeń.
    assert _dekrety(ustawienia) == dekrety_przed
    assert wiersze(ustawienia, "SELECT count(*) FROM zapis") == zapisy_przed


@pokrywa_mutacje("ustal_stawke_amortyzacji_bilansowej")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_stawka_bilansowa_zapisuje_sie_w_skladniku(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, ustawienia.cfg.firma_nip)
    baza_ksiegowa.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, "
        "stawka_amortyzacji_roczna, rodzaj_skladnika) VALUES ('Komputer', '491', '2026-02-01', '12000.00', '0.20', 'srodek_trwaly')"
    )
    baza_ksiegowa.commit()
    srodek_id = int(wiersze(ustawienia, "SELECT max(id) FROM srodek_trwaly")[0][0])

    odp = klient.post(
        f"{ADRES}/stawka",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN, "srodek": str(srodek_id), "stawka": "0,30"},
    )

    assert odp.status_code == 200
    assert "zapisana" in odp.text
    assert wiersze(
        ustawienia, "SELECT stawka_amortyzacji_bilansowa FROM srodek_trwaly WHERE id = ?", (srodek_id,)
    ) == [("0.30",)]
