"""Ekran „Zamknięcia” na stronie: zamknięcie miesiąca i roku.

Dowody: dane widoku = wynik tych samych funkcji `polecenia.*` (nie liczby
wpisane w teście); po POST wiersz w `zamkniecie_miesiaca` / `zamkniecie_roku`,
wpis w dzienniku zdarzeń i bajty w `dane/eksport/`; pisemne potwierdzenie i
jednorazowy token; drugi tor (spółka) nie ma pieczęci.

MUTACJA-DOWOD: w `web/trasy/zamkniecia.py::zamknij_rok` wywołanie
`sprawdz_potwierdzenie` zamienione na `pass` → czerwony
`test_zamkniecie_roku_wymaga_pisemnego_potwierdzenia`; w `web/operacje.py::
jednorazowo` gałąź `zakonczony` zamieniona na `if False:` → czerwony
`test_zamkniecie_miesiaca_jeden_skutek`. Po cofnięciu zielono.
"""

from __future__ import annotations

import sqlite3

import pytest
from markupsafe import escape

from eliczydlo.klienci import polecenia
from eliczydlo.klienci import sesja as sesja_bazy
from tests.web.dane_ekranow import ROK, liczba, rok_gotowy_do_zamkniecia, wpis_kosztowy
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj

TOKEN = "token-zamkniecia-0123456789abcdef"
TOKEN_2 = "token-zamkniecia-drugi-0123456789"


def _dwa_dokumenty_o_tym_samym_numerze(conn: sqlite3.Connection, miesiac: str) -> None:
    for i, encja_id in ((1, 101), (2, 102)):
        conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, hash_sha256, sciezka,
                                  zrodlo, encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'F/1', '1112223344', ?, ?, ?, 'recznie', 'faktura_zakupu', ?)
            """,
            (f"{miesiac}-15", f"hash-web-{i}", f"plik-web-{i}.pdf", encja_id),
        )
    conn.commit()


def _kontekst(ustawienia):
    return sesja_bazy.nowy_kontekst("test", zrodlo="test", powod="test")


def test_widok_roku_zgadza_sie_z_adapterem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    zaloguj(klient, zegar)
    odp = klient.get(f"/zamkniecia?rok={ROK}")
    assert odp.status_code == 200
    gotowosc = polecenia.pobierz_gotowosc_roku(ustawienia.cfg, baza_ksiegowa, ROK, kontekst=_kontekst(ustawienia))
    assert f"Zamknięcia {ROK}" in odp.text
    for okres, zamkniety in gotowosc.miesiace:
        assert f"Miesiąc {okres}" in odp.text
    assert gotowosc.powod_niekompletnosci
    assert str(escape(gotowosc.powod_niekompletnosci)) in odp.text
    # Nic nie zamyka się samo przy odczycie.
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca") == 0


@pokrywa_mutacje("zamknij_miesiac")
def test_zamkniecie_miesiaca_zostawia_wiersz_dziennik_i_eksport(klient, konto, zegar, ustawienia, baza_ksiegowa):
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/zamkniecia?rok={ROK}&okres={ROK}-01")
    assert strona.status_code == 200
    assert f"ZAMKNIJ {ROK}-01" in strona.text  # fraza budowana przez trasę z danych
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = klient.post(
        "/zamkniecia/miesiac",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres": f"{ROK}-01", "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ {ROK}-01"},
    )
    assert odp.status_code == 200, odp.text
    assert "zamknięty" in odp.text
    wiersz = baza_ksiegowa.execute("SELECT okres FROM zamkniecie_miesiaca WHERE okres = ?", (f"{ROK}-01",)).fetchone()
    assert wiersz is not None
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM kpir_wpis WHERE miesiac = ? AND miesiac_zamkniety = 1", f"{ROK}-01") == 1
    eksport = list(ustawienia.cfg.sciezka("eksport").glob("*"))
    assert eksport, "zamknięcie miesiąca ma zostawić eksporty audytowe w dane/eksport"


def test_zamkniecie_miesiaca_wymaga_pisemnego_potwierdzenia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/zamkniecia/miesiac",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres": f"{ROK}-01", "rok": str(ROK), "potwierdzenie": "zamknij"},
    )
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca") == 0


def test_zamkniecie_miesiaca_jeden_skutek(klient, konto, zegar, ustawienia, baza_ksiegowa):
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    csrf = zaloguj(klient, zegar)
    dane = {"csrf": csrf, "token_operacji": TOKEN, "okres": f"{ROK}-01", "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ {ROK}-01"}
    pierwszy = klient.post("/zamkniecia/miesiac", data=dane)
    drugi = klient.post("/zamkniecia/miesiac", data=dane)
    assert pierwszy.status_code == 200 and drugi.status_code == 200
    assert "nic nie zapisano drugi raz" in drugi.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca WHERE okres = ?", f"{ROK}-01") == 1
    # Nowy token na już zamknięty miesiąc: odmowa domeny (409), nic się nie dubluje.
    trzeci = klient.post("/zamkniecia/miesiac", data={**dane, "token_operacji": TOKEN_2})
    assert trzeci.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca WHERE okres = ?", f"{ROK}-01") == 1


def test_zly_okres_i_rok_to_400(klient, konto, zegar):
    """Zły albo pusty okres odmawia komunikatem o kształcie okresu, zanim trasa sprawdzi potwierdzenie.
    Potwierdzenie podaje frazę dla TEGO okresu, więc 400 bierze się z walidacji okresu: bez niej zamknięcie
    poszłoby do domeny i odmówiłoby innym komunikatem („nie ma postaci RRRR-MM”)."""
    csrf = zaloguj(klient, zegar)
    dane = {"csrf": csrf, "token_operacji": TOKEN, "rok": str(ROK)}
    zly = klient.post(
        "/zamkniecia/miesiac",
        data={**dane, "okres": "2026-13", "potwierdzenie": "ZAMKNIJ 2026-13"},
    )
    assert zly.status_code == 400
    assert "oczekiwano RRRR-MM" in zly.text
    pusty = klient.post(
        "/zamkniecia/miesiac", data={**dane, "okres": "", "potwierdzenie": "ZAMKNIJ"}
    )
    assert pusty.status_code == 400
    assert "oczekiwano RRRR-MM" in pusty.text
    assert klient.get("/zamkniecia?rok=abcd").status_code == 400
    assert klient.get(f"/zamkniecia?rok={ROK}&okres=../../etc").status_code == 400


@pokrywa_mutacje("zamknij_miesiac")
def test_zamkniecie_miesiaca_mimo_ostrzezen_wymaga_uzasadnienia_i_zapisuje_je(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    _dwa_dokumenty_o_tym_samym_numerze(baza_ksiegowa, f"{ROK}-01")
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/zamkniecia?rok={ROK}&okres={ROK}-01")
    assert "mimo ostrzeżeń" in strona.text
    dane = {
        "csrf": csrf,
        "token_operacji": TOKEN,
        "okres": f"{ROK}-01",
        "rok": str(ROK),
        "potwierdzenie": f"ZAMKNIJ {ROK}-01",
    }
    # Zwykłe zamknięcie odmawia (blokada obchodzalna), nic nie powstaje.
    zwykle = klient.post("/zamkniecia/miesiac", data={**dane, "token_operacji": TOKEN_2})
    assert zwykle.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca") == 0
    # Furtka bez uzasadnienia: 400.
    bez = klient.post("/zamkniecia/miesiac-mimo-ostrzezen", data={**dane, "uzasadnienie": "   "})
    assert bez.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca") == 0
    # Z uzasadnieniem: miesiąc zamknięty, a uzasadnienie jest w dzienniku.
    z = klient.post(
        "/zamkniecia/miesiac-mimo-ostrzezen", data={**dane, "uzasadnienie": "Sprawdzone: to nie są duplikaty"}
    )
    assert z.status_code == 200, z.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca WHERE okres = ?", f"{ROK}-01") == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE dane_po LIKE ?", "%Sprawdzone: to nie są duplikaty%") >= 1


@pokrywa_mutacje("otworz_miesiac")
def test_otwarcie_miesiaca_zdejmuje_pieczec_i_zapisuje_powod_w_dzienniku(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Zamknięty miesiąc otwiera się POST-em z powodem: wiersz pieczęci znika, a dziennik niesie powód.
    Ta sama usługa co CLI i okno (`polecenia.otworz_miesiac`), więc skutek sprawdza odczyt bazy."""
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    csrf = zaloguj(klient, zegar)
    zamkniecie = klient.post(
        "/zamkniecia/miesiac",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres": f"{ROK}-01", "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ {ROK}-01"},
    )
    assert zamkniecie.status_code == 200, zamkniecie.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca WHERE okres = ?", f"{ROK}-01") == 1

    odp = klient.post(
        "/zamkniecia/miesiac/otworz",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN_2,
            "okres": f"{ROK}-01",
            "rok": str(ROK),
            "potwierdzenie": f"OTWORZ {ROK}-01",
            "powod": "spozniona faktura",
        },
    )
    assert odp.status_code == 200, odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca WHERE okres = ?", f"{ROK}-01") == 0
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM kpir_wpis WHERE miesiac = ? AND miesiac_zamkniety = 1", f"{ROK}-01") == 0
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ? AND dane_po LIKE ?",
        "otwarcie_miesiaca",
        "%spozniona faktura%",
    ) == 1


def test_otwarcie_miesiaca_bez_powodu_to_400_i_nic_nie_zmienia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    csrf = zaloguj(klient, zegar)
    klient.post(
        "/zamkniecia/miesiac",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres": f"{ROK}-01", "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ {ROK}-01"},
    )
    odp = klient.post(
        "/zamkniecia/miesiac/otworz",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN_2,
            "okres": f"{ROK}-01",
            "rok": str(ROK),
            "potwierdzenie": f"OTWORZ {ROK}-01",
            "powod": "   ",
        },
    )
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca WHERE okres = ?", f"{ROK}-01") == 1


@pokrywa_mutacje("zamknij_rok")
def test_zamkniecie_roku_na_piaskownicy_zostawia_wiersz_dziennik_i_eksport(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    rok_gotowy_do_zamkniecia(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/zamkniecia?rok={ROK}")
    assert f"ZAMKNIJ ROK {ROK}" in strona.text
    przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen")
    odp = klient.post(
        "/zamkniecia/rok",
        data={"csrf": csrf, "token_operacji": TOKEN, "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ ROK {ROK}"},
    )
    assert odp.status_code == 200, odp.text
    wiersz = baza_ksiegowa.execute("SELECT rok, suma_kontrolna FROM zamkniecie_roku WHERE rok = ?", (ROK,)).fetchone()
    assert wiersz is not None and wiersz[1] in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen") > przed
    assert list(ustawienia.cfg.sciezka("eksport").glob("*")), "eksport audytowy zamknięcia roku w dane/eksport"
    # Drugi POST z tym samym tokenem: bez drugiego zamknięcia, wynik pierwszego.
    drugi = klient.post(
        "/zamkniecia/rok",
        data={"csrf": csrf, "token_operacji": TOKEN, "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ ROK {ROK}"},
    )
    assert "nic nie zapisano drugi raz" in drugi.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_roku WHERE rok = ?", ROK) == 1


def test_ten_sam_token_z_innym_miesiacem_zamyka_kolejny_miesiac(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Skrót danych wiąże wynik z formularzem: inny miesiąc pod tym samym tokenem to kolejne zamknięcie, a nie powtórka.
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-02")
    csrf = zaloguj(klient, zegar)

    pierwszy = klient.post(
        "/zamkniecia/miesiac",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres": f"{ROK}-01", "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ {ROK}-01"},
    )
    drugi = klient.post(
        "/zamkniecia/miesiac",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres": f"{ROK}-02", "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ {ROK}-02"},
    )

    assert pierwszy.status_code == 200, pierwszy.text
    assert drugi.status_code == 200, drugi.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca") == 2


def test_odmowa_miesiaca_przed_startem_zwalnia_token_i_poprawiony_miesiac_sie_zamyka(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    # Miesiąc przed początkiem księgi odmawia bramką przed pieczięcią, więc poprawiony miesiąc z tym samym tokenem ma się zamknąć.
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    csrf = zaloguj(klient, zegar)
    zly = {
        "csrf": csrf,
        "token_operacji": TOKEN_2,
        "okres": f"{ROK - 1}-06",
        "rok": str(ROK - 1),
        "potwierdzenie": f"ZAMKNIJ {ROK - 1}-06",
    }

    odmowa = klient.post("/zamkniecia/miesiac", data=zly)

    assert odmowa.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca") == 0

    poprawiony = klient.post(
        "/zamkniecia/miesiac",
        data={**zly, "okres": f"{ROK}-01", "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ {ROK}-01"},
    )

    assert poprawiony.status_code == 200, poprawiony.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_miesiaca WHERE okres = ?", f"{ROK}-01") == 1


def test_zamkniecie_roku_wymaga_pisemnego_potwierdzenia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    rok_gotowy_do_zamkniecia(baza_ksiegowa)
    csrf = zaloguj(klient, zegar)
    for zle in ("", "ZAMKNIJ", f"zamknij rok {ROK}", f"ZAMKNIJ ROK {ROK + 1}"):
        odp = klient.post(
            "/zamkniecia/rok", data={"csrf": csrf, "token_operacji": TOKEN, "rok": str(ROK), "potwierdzenie": zle}
        )
        assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_roku") == 0


def test_zamkniecie_roku_niegotowego_odmawia_i_nic_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    wpis_kosztowy(baza_ksiegowa, f"{ROK}-01")
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/zamkniecia/rok",
        data={"csrf": csrf, "token_operacji": TOKEN, "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ ROK {ROK}"},
    )
    assert odp.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_roku") == 0


def test_odmowa_zamkniecia_roku_zwalnia_token_i_ten_sam_token_po_kompletnosci_zamyka_rok(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    # Niegotowy rok odmawia przed zapisem, więc token zostaje zwolniony. Po uzupełnieniu roku ten sam token ma zamknąć
    # rok, a nie oddać zapamiętaną odmowę. Pusta baza na start, bez wcześniejszego wpisu, żeby nie kolidować z `rok_gotowy_do_zamkniecia`.
    csrf = zaloguj(klient, zegar)
    dane = {"csrf": csrf, "token_operacji": TOKEN, "rok": str(ROK), "potwierdzenie": f"ZAMKNIJ ROK {ROK}"}

    odmowa = klient.post("/zamkniecia/rok", data=dane)

    assert odmowa.status_code == 409, odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_roku") == 0

    rok_gotowy_do_zamkniecia(baza_ksiegowa)
    poprawiony = klient.post("/zamkniecia/rok", data=dane)

    assert poprawiony.status_code == 200, poprawiony.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_roku WHERE rok = ?", ROK) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_tor_spolki_nie_ma_pieczeci_a_akcje_odpowiadaja_404(klient, konto, zegar, ustawienia, forma_prawna):
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/zamkniecia?rok={ROK}")
    assert strona.status_code == 200
    assert "księgi handlowe" in strona.text
    assert "Zamknij rok" not in strona.text and "Zamknij miesiąc" not in strona.text
    for sciezka, dane in (
        ("/zamkniecia/miesiac", {"okres": f"{ROK}-01", "potwierdzenie": f"ZAMKNIJ {ROK}-01"}),
        ("/zamkniecia/rok", {"potwierdzenie": f"ZAMKNIJ ROK {ROK}"}),
    ):
        odp = klient.post(sciezka, data={"csrf": csrf, "token_operacji": TOKEN, "rok": str(ROK), **dane})
        assert odp.status_code == 404
