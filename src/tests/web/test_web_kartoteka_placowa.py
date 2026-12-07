"""Osoby i umowy płacowe na stronie: skutek w bazie i dzienniku, PESEL nigdy na
stronie ani w wyniku operacji, odmowa usługi bez zapisu, tor OBA (obie formy).

MUTACJA-DOWOD: w `trasy/kartoteka_placowa.py::dodaj_umowe` przekazanie
`kod_tytulu` bez zamiany „brak" na None -> czerwony
`test_kod_brak_przy_umowie_o_prace_to_odmowa`; usunięcie
`replace(...)` maskowania w `dodaj_umowe` (PESEL w `wykonaj`) -> czerwony
`test_pesel_nie_wraca_na_strone_ani_do_dziennika`. Po cofnięciu zielono."""

from __future__ import annotations

import pytest

from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, liczba_dziennika, wiersze

PESEL = "90010100009"
URL = "/kartoteka-placowa"


def _umowa(klient, csrf, token=TOKEN, **zmiany):
    dane = {
        "csrf": csrf,
        "token_operacji": token,
        "imie": "Anna",
        "nazwisko": "Testowa",
        "pesel": PESEL,
        "rodzaj": "umowa_o_prace",
        "odplatnosc": "tak",
        "kod_tytulu": "011000",
        "kup": "podstawowe",
        "pit2": "tak",
        "ppk": "nie_uczestniczy",
        "obowiazuje_od": "2026-01-01",
        "obowiazuje_do": "",
    }
    return klient.post(f"{URL}/umowa", data={**dane, **zmiany})


def _id_umowy(ustawienia) -> int:
    return int(wiersze(ustawienia, "SELECT id FROM umowa_placowa")[0][0])


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_ekran_otwarty_na_obu_formach(klient, konto, csrf_sesji, forma_prawna):
    assert klient.get(URL).status_code == 200, forma_prawna


@pokrywa_mutacje("zapisz_umowe_placowa")
@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_dodaj_umowe_zapisuje_wiersz_zakres_i_dziennik(klient, konto, csrf_sesji, ustawienia, forma_prawna):
    odp = _umowa(klient, csrf_sesji)
    assert odp.status_code == 200 and "Zapisano umowę" in odp.text, odp.text
    assert wiersze(
        ustawienia, "SELECT ubezpieczony_id, rodzaj, obowiazuje_od, obowiazuje_do, kod_tytulu FROM umowa_placowa"
    ) == [(1, "umowa_o_prace", "2026-01-01", None, "011000")]
    # Umowa o pracę niesie wszystkie pięć składek; zakres wyprowadza usługa z rodzaju.
    assert sorted(w[0] for w in wiersze(ustawienia, "SELECT skladka FROM zakres_skladek_umowy")) == [
        "chorobowe",
        "emerytalne",
        "rentowe",
        "wypadkowe",
        "zdrowotne",
    ]
    assert liczba_dziennika(ustawienia, "umowa_placowa_zapisana") == 1
    # Ta sama odpowiedź nie drugi raz: drugie kliknięcie tym samym tokenem to nie nowy wiersz.
    _umowa(klient, csrf_sesji)
    assert len(wiersze(ustawienia, "SELECT id FROM umowa_placowa")) == 1


@pokrywa_mutacje("zapisz_umowe_placowa")
def test_pesel_nie_wraca_na_strone_ani_do_dziennika(klient, konto, csrf_sesji, ustawienia):
    odp = _umowa(klient, csrf_sesji)
    assert PESEL not in odp.text
    assert PESEL not in klient.get(URL).text
    # PESEL nie wchodzi do dziennika zdarzeń (`dane_po` niesie tylko dane umowy).
    assert wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE dane_po LIKE ?", (f"%{PESEL}%",)) == [(0,)]
    # Na stronie tylko zamaskowany numer.
    assert "900101•••••" in klient.get(URL).text


@pokrywa_mutacje("zapisz_umowe_placowa")
def test_kod_brak_przy_umowie_o_prace_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    odp = _umowa(klient, csrf_sesji, token=TOKEN + "b", kod_tytulu="brak")
    assert "komunikat-blad" in odp.text and "Podaj kod tytułu 011000" in odp.text
    assert wiersze(ustawienia, "SELECT id FROM umowa_placowa") == []


@pokrywa_mutacje("zapisz_umowe_placowa")
def test_zly_pesel_to_odmowa_bez_numeru_w_komunikacie(klient, konto, csrf_sesji, ustawienia, web_db):
    odp = _umowa(klient, csrf_sesji, token=TOKEN + "p", pesel="90010100017")
    assert "komunikat-blad" in odp.text and "90010100017" not in odp.text
    assert wiersze(ustawienia, "SELECT id FROM umowa_placowa") == []
    assert "90010100017" not in str(web_db.execute("SELECT wynik FROM token_operacji").fetchall())


@pokrywa_mutacje("zakoncz_umowe_placowa")
def test_zakoncz_umowe_ustawia_date_konca_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)
    odp = klient.post(
        f"{URL}/zakoncz",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "z",
            "umowa_id": str(_id_umowy(ustawienia)),
            "obowiazuje_do": "2026-06-30",
        },
    )
    assert "zakończona z dniem 2026-06-30" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_do FROM umowa_placowa") == [("2026-06-30",)]
    assert liczba_dziennika(ustawienia, "umowa_placowa_zakonczona") == 1


@pokrywa_mutacje("zapisz_stope_wypadkowa")
def test_dodaj_stope_zapisuje_wiersz_z_zrodlem_i_dziennik(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{URL}/stopa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "s",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "stopa": "1,67",
            "podstawa": "informacja ZUS 2026",
        },
    )
    assert "Zapisano stopę wypadkową" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT obowiazuje_od, obowiazuje_do, stopa, podstawa FROM stopa_wypadkowa_platnika") == [
        ("2026-01-01", None, "1.67", "informacja ZUS 2026")
    ]
    assert liczba_dziennika(ustawienia, "stopa_wypadkowa_zapisana") == 1


@pokrywa_mutacje("zapisz_stope_wypadkowa")
def test_stopa_bez_zrodla_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = klient.post(
        f"{URL}/stopa",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "x",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
            "stopa": "1,67",
            "podstawa": "",
        },
    )
    assert "komunikat-blad" in odp.text
    assert wiersze(ustawienia, "SELECT id FROM stopa_wypadkowa_platnika") == []
