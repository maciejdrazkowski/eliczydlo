"""Okres obrotowy spółki na stronie „Zamknięcia" (tylko księgi handlowe).

Strona woła te same funkcje co okno i CLI (`polecenia.otworz_okres_obrotowy`,
`zamknij_okres`, `rozlicz_wynik_finansowy`). Dowody: po POST wiersz okresu, wiersz
`zamkniecie_okresu` z pieczęcią widoczną na stronie, dekret wyniku na 801 pod datą uchwały;
odmowa domeny bez zapisu; pisemne potwierdzenie zamknięcia; dla KPiR wszystkie trzy akcje 404.
"""

from __future__ import annotations

import re
from datetime import date

import pytest

from eliczydlo.klienci import polecenia
from tests.conftest import NIP_TESTOWY, kontekst_testowy
from tests.web.dane_ekranow import ROK, liczba
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj
from tests.web.pomocnicze_ekranow import zasiej_ksiegi

TOKEN = "token-okres-0123456789abcdef"
TOKEN_2 = "token-okres-drugi-0123456789"
TOKEN_3 = "token-okres-trzeci-0123456789"


def _kontekst():
    return kontekst_testowy("okres obrotowy w teście strony", nip=NIP_TESTOWY)


def _id_okresu(baza, nazwa: str) -> int:
    return int(baza.execute("SELECT id FROM okres_obrotowy WHERE nazwa = ?", (nazwa,)).fetchone()[0])


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_spolki_pokazuje_okres_i_trzy_formularze(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    zaloguj(klient, zegar)
    odp = klient.get(f"/zamkniecia?rok={ROK}")
    assert odp.status_code == 200
    assert re.search(r'action="/zamkniecia/okres-otworz(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert re.search(r'action="/zamkniecia/okres-zamknij(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert re.search(r'action="/zamkniecia/wynik-rozlicz(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert f"{ROK} ({ROK}-01-01" in odp.text
    # Odczyt nic nie zamyka i nic nie zakłada.
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_okresu") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("otworz_okres_obrotowy")
def test_otwarcie_okresu_zapisuje_wiersz_raz(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    csrf = zaloguj(klient, zegar)
    dane = {"csrf": csrf, "token_operacji": TOKEN, "nazwa": str(ROK + 1), "od": f"{ROK + 1}-01-01", "do": f"{ROK + 1}-12-31"}

    odp = klient.post("/zamkniecia/okres-otworz", data=dane)
    assert odp.status_code == 200
    assert f"Okres „{ROK + 1}” (id 2) otwarty" in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE nazwa = ? AND status = 'otwarty'", str(ROK + 1)) == 1

    # Ponowne wysłanie tym samym tokenem to powtórka wyniku, nie drugi okres.
    powtorka = klient.post("/zamkniecia/okres-otworz", data=dane)
    assert powtorka.status_code == 200
    assert f"Okres „{ROK + 1}” (id 2) otwarty" in powtorka.text
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy") == 2


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odmowa_za_dlugiego_okresu_bez_podstawy_zwalnia_token_i_poprawiony_okres_sie_otwiera(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    # Okres dłuższy niż 12 miesięcy bez podstawy odmawia przed zapisem, więc poprawiony okres z tym samym tokenem ma się otworzyć.
    # Oba okresy zaczynają się dzień po końcu okresu 2026, żeby odmowa dotyczyła długości, a nie luki między okresami.
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    csrf = zaloguj(klient, zegar)
    zly = {"csrf": csrf, "token_operacji": TOKEN_2, "nazwa": "2027", "od": "2027-01-01", "do": "2028-06-30"}

    odmowa = klient.post("/zamkniecia/okres-otworz", data=zly)

    assert odmowa.status_code == 409
    assert "przylegać bez luki" not in odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE nazwa = '2027'") == 0

    poprawiony = klient.post("/zamkniecia/okres-otworz", data={**zly, "do": "2027-12-31"})

    assert poprawiony.status_code == 200, poprawiony.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE nazwa = '2027'") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odmowa_zamkniecia_przed_koncem_okresu_zwalnia_token_i_zamkniecie_po_koncu_sie_zapisuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna, monkeypatch
):
    # Okres 2026 jeszcze trwa, więc zamknięcie odmawia przed zapisem i zwalnia token. Po dniu bilansowym ten sam
    # token ma zamknąć okres, a nie oddać zapamiętaną odmowę. Konftest zamraża `_dzis` na przyszłość; tu przywracam
    # dzień przed końcem okresu tylko na czas tego testu.
    from datetime import date as _data

    from eliczydlo.uslugi import ksiegi as uslugi_ksiegi_modul

    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    okres_id = baza_ksiegowa.execute("SELECT id FROM okres_obrotowy WHERE nazwa = '2026'").fetchone()[0]
    csrf = zaloguj(klient, zegar)
    dane = {
        "csrf": csrf,
        "token_operacji": TOKEN,
        "okres_id": str(okres_id),
        "potwierdzenie": f"ZAMKNIJ OKRES {okres_id}",
        "zatwierdzono": "2028-02-01",
    }

    monkeypatch.setattr(uslugi_ksiegi_modul, "_dzis", lambda: _data(2026, 6, 30))
    odmowa = klient.post("/zamkniecia/okres-zamknij", data=dane)

    assert odmowa.status_code == 409, odmowa.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_okresu") == 0

    monkeypatch.setattr(uslugi_ksiegi_modul, "_dzis", lambda: _data(2027, 1, 15))
    poprawiony = klient.post("/zamkniecia/okres-zamknij", data=dane)

    assert poprawiony.status_code == 200, poprawiony.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_okresu") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_ten_sam_token_z_innymi_datami_otwiera_kolejny_okres(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    # Skrót danych wiąże wynik z formularzem: inne daty pod tym samym tokenem to kolejny okres, a nie powtórka.
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    csrf = zaloguj(klient, zegar)

    pierwszy = klient.post(
        "/zamkniecia/okres-otworz",
        data={"csrf": csrf, "token_operacji": TOKEN, "nazwa": "2027", "od": "2027-01-01", "do": "2027-12-31"},
    )
    drugi = klient.post(
        "/zamkniecia/okres-otworz",
        data={"csrf": csrf, "token_operacji": TOKEN, "nazwa": "2028", "od": "2028-01-01", "do": "2028-12-31"},
    )

    assert pierwszy.status_code == 200, pierwszy.text
    assert drugi.status_code == 200, drugi.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE nazwa IN ('2027', '2028')") == 2


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_otwarcie_okresu_odmawia_zlych_dat_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/zamkniecia/okres-otworz",
        data={"csrf": csrf, "token_operacji": TOKEN, "nazwa": "x", "od": "2027-13-45", "do": "2027-12-31"},
    )
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy") == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("zamknij_okres")
def test_zamkniecie_okresu_pokazuje_pieczec_i_zapisuje_wiersz(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    okres_id = _id_okresu(baza_ksiegowa, str(ROK))
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/zamkniecia/okres-zamknij",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "potwierdzenie": f"ZAMKNIJ OKRES {okres_id}",
            "zatwierdzono": "2028-02-01",
        },
    )
    assert odp.status_code == 200
    # Po zamknięciu strona mówi, że data jest w dzienniku jako uchwała, i podaje termin KRS.
    assert "jest w dzienniku zdarzeń jako uchwała" in odp.text
    assert "15 dni na złożenie sprawozdania w KRS" in odp.text
    pieczec = baza_ksiegowa.execute(
        "SELECT suma_kontrolna, dekret_wyniku_id FROM zamkniecie_okresu WHERE okres_id = ?", (okres_id,)
    ).fetchone()
    assert pieczec is not None
    assert pieczec[0].startswith("sha256=")
    # Pieczęć jest na stronie w całości: to ją właściciel zapisuje, zanim ruszy kontrola.
    assert pieczec[0] in odp.text
    # Wynik schodzi na 860 jednym dekretem, nie zostaje na kontach wynikowych.
    assert pieczec[1] is not None
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM zapis z WHERE z.dekret_id = ? AND z.konto_numer = '860'",
        pieczec[1],
    ) == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE id = ? AND status = 'zamkniety'", okres_id) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zamkniecie_okresu_wymaga_pisemnego_potwierdzenia(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    okres_id = _id_okresu(baza_ksiegowa, str(ROK))
    csrf = zaloguj(klient, zegar)

    for potwierdzenie in ("ZAMKNIJ", f"ZAMKNIJ OKRES {okres_id + 1}", ""):
        odp = klient.post(
            "/zamkniecia/okres-zamknij",
            data={
                "csrf": csrf,
                "token_operacji": TOKEN_2,
                "okres_id": str(okres_id),
                "potwierdzenie": potwierdzenie,
                "zatwierdzono": "2028-02-01",
            },
        )
        assert odp.status_code == 400, potwierdzenie
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_okresu") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("rozlicz_wynik_finansowy")
def test_rozliczenie_wyniku_przenosi_saldo_na_801_pod_data_uchwaly(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    okres_2026 = _id_okresu(baza_ksiegowa, str(ROK))
    kontekst = _kontekst()
    polecenia.zamknij_okres(
        ustawienia.cfg, baza_ksiegowa, okres_2026, data_zatwierdzenia=date(ROK + 2, 2, 1), kontekst=kontekst
    )
    polecenia.otworz_okres_obrotowy(
        ustawienia.cfg,
        baza_ksiegowa,
        str(ROK + 1),
        date(ROK + 1, 1, 1),
        date(ROK + 1, 12, 31),
        kontekst=kontekst,
    )
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/zamkniecia/wynik-rozlicz",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "data": f"{ROK + 1}-06-30",
            "konto": "801",
            "opis": "Uchwała nr 1/2027, zysk na kapitał zapasowy",
        },
    )
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        """
        SELECT count(*) FROM zapis z JOIN dekret d ON d.id = z.dekret_id
        WHERE z.konto_numer = '801' AND d.data_operacji = ?
        """,
        f"{ROK + 1}-06-30",
    ) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_rozliczenie_wyniku_odmawia_nieznanego_konta_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    okres_2026 = _id_okresu(baza_ksiegowa, str(ROK))
    kontekst = _kontekst()
    polecenia.zamknij_okres(
        ustawienia.cfg, baza_ksiegowa, okres_2026, data_zatwierdzenia=date(ROK + 2, 2, 1), kontekst=kontekst
    )
    polecenia.otworz_okres_obrotowy(
        ustawienia.cfg, baza_ksiegowa, str(ROK + 1), date(ROK + 1, 1, 1), date(ROK + 1, 12, 31), kontekst=kontekst
    )
    csrf = zaloguj(klient, zegar)
    dekrety_przed = liczba(baza_ksiegowa, "SELECT count(*) FROM dekret")

    odp = klient.post(
        "/zamkniecia/wynik-rozlicz",
        data={"csrf": csrf, "token_operacji": TOKEN_2, "data": f"{ROK + 1}-06-30", "konto": "999", "opis": "Podział"},
    )
    assert odp.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM dekret") == dekrety_przed
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zapis WHERE konto_numer = '999'") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_rozliczenie_wyniku_bez_konta_to_400(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/zamkniecia/wynik-rozlicz",
        data={"csrf": csrf, "token_operacji": TOKEN, "data": f"{ROK + 1}-06-30", "konto": "", "opis": "Podział"},
    )
    assert odp.status_code == 400


def test_tor_kpir_nie_ma_okresu_obrotowego_i_akcje_odpowiadaja_404(klient, konto, zegar, ustawienia):
    csrf = zaloguj(klient, zegar)
    strona = klient.get(f"/zamkniecia?rok={ROK}")
    assert strona.status_code == 200
    assert not re.search(r'action="/zamkniecia/okres-zamknij(?:\?[^"]*)?"', strona.text)
    for sciezka, dane in (
        ("/zamkniecia/okres-otworz", {"nazwa": "x", "od": "2027-01-01", "do": "2027-12-31"}),
        ("/zamkniecia/okres-zamknij", {"okres_id": "1", "potwierdzenie": "ZAMKNIJ OKRES 1"}),
        ("/zamkniecia/wynik-rozlicz", {"data": "2027-06-30", "konto": "801", "opis": "Podział"}),
    ):
        odp = klient.post(sciezka, data={"csrf": csrf, "token_operacji": TOKEN, **dane})
        assert odp.status_code == 404, sciezka


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zamkniecie_okresu_bez_daty_zatwierdzenia_odmawia_400_bez_zapisu(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Data zatwierdzenia sprawozdania jest wymagana. Pusta albo błędna data to 400 i żadne wiersz
    pieczęci nie powstaje, nawet gdy fraza potwierdzenia jest dobra."""
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    okres_id = _id_okresu(baza_ksiegowa, str(ROK))
    csrf = zaloguj(klient, zegar)
    dane = {"csrf": csrf, "token_operacji": TOKEN, "okres_id": str(okres_id), "potwierdzenie": f"ZAMKNIJ OKRES {okres_id}"}

    for numer, zatwierdzono in enumerate(("", "31.12.2026")):
        odp = klient.post(
            "/zamkniecia/okres-zamknij",
            data={**dane, "zatwierdzono": zatwierdzono, "token_operacji": f"{TOKEN_3}-{numer}"},
        )
        assert odp.status_code == 400, zatwierdzono
        assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_okresu") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_zamkniecia_okresu_podaje_zdania_o_zatwierdzeniu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Formularz podaje zdanie o zdarzeniach po sprawozdaniu i zapowiada zapis uchwały z terminem KRS. Ma osobne pole
    zamknięcia bez daty dla okresu przed likwidacją albo upadłością."""
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    zaloguj(klient, zegar)
    odp = klient.get(f"/zamkniecia?rok={ROK}")
    assert odp.status_code == 200
    assert "Jeżeli przed zatwierdzeniem, a po sporządzeniu sprawozdania" in odp.text
    assert "Jeśli w dzienniku nie ma uchwały za ten rok, program zapisze tę datę jako uchwałę" in odp.text
    assert 'name="zatwierdzono"' in odp.text
    assert 'name="bez_zatwierdzenia"' in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zamkniecie_zwyklego_okresu_z_zamknieciem_bez_daty_odmawia_409(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Zamknięcie bez daty dotyczy tylko okresu przed likwidacją albo upadłością. Zwykły okres z zaznaczeniem
    dostaje 409 bez zapisu, nawet gdy fraza potwierdzenia jest dobra."""
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    okres_id = _id_okresu(baza_ksiegowa, str(ROK))
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/zamkniecia/okres-zamknij",
        data={
            "csrf": csrf,
            "token_operacji": "token-okres-bez-zatwierdzenia-0123456789",
            "okres_id": str(okres_id),
            "potwierdzenie": f"ZAMKNIJ OKRES {okres_id}",
            "bez_zatwierdzenia": "1",
        },
    )
    # Odmowa domenowa (usługa), więc 409 jak przy innych odmowach zamknięcia. Formularz 400 jest tylko dla złej daty.
    assert odp.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM zamkniecie_okresu") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_zamkniecie_okresu_bierze_numer_potwierdzenia_z_tresci_strony(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Fraza „ZAMKNIJ OKRES <numer>” składa się z samej strony: numer okresu stoi przy nim na liście."""
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    okres_id = _id_okresu(baza_ksiegowa, str(ROK))
    csrf = zaloguj(klient, zegar)

    strona = klient.get(f"/zamkniecia?rok={ROK}")
    znaleziony = re.search(r'<option value="(\d+)">[^<]*numer (\d+)</option>', strona.text)
    assert znaleziony is not None
    numer = znaleziony.group(1)
    assert numer == znaleziony.group(2) == str(okres_id)

    odp = klient.post(
        "/zamkniecia/okres-zamknij",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres_id": numer,
            "potwierdzenie": f"ZAMKNIJ OKRES {numer}",
            "zatwierdzono": "2028-02-01",
        },
    )
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE id = ? AND status = 'zamkniety'", okres_id) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("popraw_okres_obrotowy")
def test_poprawa_okresu_bez_powiazan_zmienia_wiersz_i_zostawia_slad_w_dzienniku(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    kontekst = _kontekst()
    polecenia.otworz_okres_obrotowy(
        ustawienia.cfg, baza_ksiegowa, str(ROK + 1), date(ROK + 1, 1, 1), date(ROK + 1, 12, 31), kontekst=kontekst
    )
    okres_id = _id_okresu(baza_ksiegowa, str(ROK + 1))
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/zamkniecia/okres-popraw",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "nazwa": str(ROK + 1),
            "od": f"{ROK + 1}-01-01",
            "do": f"{ROK + 1}-06-30",
        },
    )
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE id = ? AND data_do = ?", okres_id, f"{ROK + 1}-06-30") == 1
    # Dziennik niesie stan przed (koniec 31.12) i po (koniec 30.06).
    (dane_przed, dane_po) = baza_ksiegowa.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'poprawa_okresu_obrotowego'"
    ).fetchone()
    assert f'"data_do": "{ROK + 1}-12-31"' in dane_przed
    assert f'"data_do": "{ROK + 1}-06-30"' in dane_po


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_poprawa_strony_zdejmuje_bledna_flage_razem_z_koncem(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Okres 1.01.2027–30.06.2028 z flagą po zmianie roku (18 miesięcy) wraca do 31.12.2027 bez flagi."""
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    kontekst = _kontekst()
    polecenia.otworz_okres_obrotowy(
        ustawienia.cfg, baza_ksiegowa, str(ROK + 1), date(ROK + 1, 1, 1), date(ROK + 2, 6, 30),
        kontekst=kontekst, podstawa="zmiana roku obrotowego (test)", pierwszy_po_zmianie_roku=True,
    )
    okres_id = _id_okresu(baza_ksiegowa, str(ROK + 1))
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/zamkniecia/okres-popraw",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "nazwa": str(ROK + 1),
            "od": f"{ROK + 1}-01-01",
            "do": f"{ROK + 1}-12-31",
            "pierwszy_po_zmianie_roku": "0",
        },
    )
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM okres_obrotowy WHERE id = ? AND data_do = ? AND pierwszy_po_zmianie_roku = 0",
        okres_id,
        f"{ROK + 1}-12-31",
    ) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("usun_okres_obrotowy")
def test_usuniecie_okresu_bez_powiazan_wymaga_potwierdzenia_i_zapisuje_dziennik(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    kontekst = _kontekst()
    polecenia.otworz_okres_obrotowy(
        ustawienia.cfg, baza_ksiegowa, str(ROK + 1), date(ROK + 1, 1, 1), date(ROK + 1, 12, 31), kontekst=kontekst
    )
    okres_id = _id_okresu(baza_ksiegowa, str(ROK + 1))
    csrf = zaloguj(klient, zegar)

    # Bez frazy z numerem okresu nic nie znika.
    odp = klient.post(
        "/zamkniecia/okres-usun",
        data={"csrf": csrf, "token_operacji": TOKEN_2, "okres_id": str(okres_id), "potwierdzenie": "USUN OKRES"},
    )
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE id = ?", okres_id) == 1

    odp = klient.post(
        "/zamkniecia/okres-usun",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres_id": str(okres_id), "potwierdzenie": f"USUN OKRES {okres_id}"},
    )
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE id = ?", okres_id) == 0
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_okresu_obrotowego'"
    ) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_okres_do_polowy_miesiaca_z_podstawa_zapisuje_ja_w_bazie_i_dzienniku(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    csrf = zaloguj(klient, zegar)
    nazwa = f"{ROK + 1} do przekształcenia"
    odp = klient.post(
        "/zamkniecia/okres-otworz",
        data={
            "csrf": csrf, "token_operacji": TOKEN, "nazwa": nazwa,
            "od": f"{ROK + 1}-01-01", "do": f"{ROK + 1}-06-14", "podstawa_zamkniecia": "przeksztalcenie",
        },
    )
    assert odp.status_code == 200
    okres_id = _id_okresu(baza_ksiegowa, nazwa)
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM okres_obrotowy WHERE id = ? AND data_do = ? AND podstawa_zamkniecia = 'przeksztalcenie'",
        okres_id,
        f"{ROK + 1}-06-14",
    ) == 1
    dane_po = baza_ksiegowa.execute(
        "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'otwarcie_okresu_obrotowego' ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert '"podstawa_zamkniecia": "przeksztalcenie"' in dane_po


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_okres_do_polowy_miesiaca_bez_podstawy_i_z_nieznana_odmawia_409_bez_zapisu(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    csrf = zaloguj(klient, zegar)
    okresy_przed = liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy")
    dane = {"csrf": csrf, "nazwa": f"{ROK + 1} do połowy", "od": f"{ROK + 1}-01-01", "do": f"{ROK + 1}-06-14"}

    odp = klient.post("/zamkniecia/okres-otworz", data={**dane, "token_operacji": TOKEN})
    assert odp.status_code == 409
    odp = klient.post(
        "/zamkniecia/okres-otworz",
        data={**dane, "token_operacji": TOKEN_2, "podstawa_zamkniecia": "fuzja_z_wiatrem"},
    )
    assert odp.status_code == 409
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy") == okresy_przed


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_poprawa_strony_ustawia_i_zdejmuje_podstawe_zamkniecia(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    polecenia.otworz_okres_obrotowy(
        ustawienia.cfg, baza_ksiegowa, str(ROK + 1), date(ROK + 1, 1, 1), date(ROK + 1, 12, 31),
        kontekst=_kontekst(),
    )
    okres_id = _id_okresu(baza_ksiegowa, str(ROK + 1))
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/zamkniecia/okres-popraw",
        data={
            "csrf": csrf, "token_operacji": TOKEN, "okres_id": str(okres_id), "nazwa": str(ROK + 1),
            "od": f"{ROK + 1}-01-01", "do": f"{ROK + 1}-06-14", "podstawa_zamkniecia": "przeksztalcenie",
        },
    )
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM okres_obrotowy WHERE id = ? AND podstawa_zamkniecia = 'przeksztalcenie'",
        okres_id,
    ) == 1
    odp = klient.post(
        "/zamkniecia/okres-popraw",
        data={
            "csrf": csrf, "token_operacji": TOKEN_2, "okres_id": str(okres_id), "nazwa": str(ROK + 1),
            "od": f"{ROK + 1}-01-01", "do": f"{ROK + 1}-12-31", "bez_podstawy_zamkniecia": "1",
        },
    )
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM okres_obrotowy WHERE id = ? AND data_do = ? AND podstawa_zamkniecia IS NULL",
        okres_id,
        f"{ROK + 1}-12-31",
    ) == 1


# 41 znaków: strona nie może ucinać nazwy okresu do 40 (okno też nie ucina).
NAZWA_41_STRONA = "Okres obrotowy 2027 spolki testowej dlugi"


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_nie_ucina_nazwy_okresu_do_40_znakow(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    assert len(NAZWA_41_STRONA) == 41
    polecenia.otworz_okres_obrotowy(
        ustawienia.cfg,
        baza_ksiegowa,
        NAZWA_41_STRONA,
        date(ROK + 1, 1, 1),
        date(ROK + 1, 6, 30),
        kontekst=_kontekst(),
    )
    okres_id = _id_okresu(baza_ksiegowa, NAZWA_41_STRONA)
    csrf = zaloguj(klient, zegar)
    odp = klient.get(f"/zamkniecia?rok={ROK}")
    assert odp.status_code == 200
    assert 'maxlength="40"' not in odp.text
    odp = klient.post(
        "/zamkniecia/okres-popraw",
        data={
            "csrf": csrf, "token_operacji": TOKEN, "okres_id": str(okres_id), "nazwa": NAZWA_41_STRONA,
            "od": f"{ROK + 1}-01-01", "do": f"{ROK + 1}-07-31",
        },
    )
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa,
        "SELECT count(*) FROM okres_obrotowy WHERE id = ? AND nazwa = ? AND data_do = ?",
        okres_id,
        NAZWA_41_STRONA,
        f"{ROK + 1}-07-31",
    ) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_pokazuje_podstawe_zamkniecia_w_tabeli_okresow(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    nazwa = f"{ROK + 1} do przeksztalcenia"
    polecenia.otworz_okres_obrotowy(
        ustawienia.cfg,
        baza_ksiegowa,
        nazwa,
        date(ROK + 1, 1, 1),
        date(ROK + 1, 6, 14),
        kontekst=_kontekst(),
        podstawa_zamkniecia="przeksztalcenie",
    )
    okres_id = _id_okresu(baza_ksiegowa, nazwa)
    zaloguj(klient, zegar)
    odp = klient.get(f"/zamkniecia?rok={ROK}")
    assert odp.status_code == 200
    # Etykieta okresu w tabeli niesie krótką nazwę podstawy zaraz przed numerem, po którym idzie potwierdzenie.
    assert f"zamknięcie: przekształcenie), numer {okres_id}" in odp.text


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_poprawa_okresu_po_odmowie_zapisuje_poprawione_dane_a_powtorka_nie_zapisuje_drugi_raz(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    polecenia.otworz_okres_obrotowy(
        ustawienia.cfg, baza_ksiegowa, str(ROK + 1), date(ROK + 1, 1, 1), date(ROK + 1, 12, 31), kontekst=_kontekst()
    )
    okres_id = _id_okresu(baza_ksiegowa, str(ROK + 1))
    csrf = zaloguj(klient, zegar)
    dane = {
        "csrf": csrf,
        "token_operacji": TOKEN,
        "okres_id": str(okres_id),
        "nazwa": str(ROK + 1),
        "od": f"{ROK + 1}-01-01",
        "do": f"{ROK + 1}-06-15",
    }
    slady = "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'poprawa_okresu_obrotowego'"

    # Koniec w połowie miesiąca bez przyczyny zamknięcia: odmowa bez zapisu.
    odmowa = klient.post("/zamkniecia/okres-popraw", data=dane)
    assert odmowa.status_code == 409
    assert liczba(baza_ksiegowa, slady) == 0

    poprawione = {**dane, "do": f"{ROK + 1}-06-30"}
    odp = klient.post("/zamkniecia/okres-popraw", data=poprawione)
    assert odp.status_code == 200
    assert liczba(
        baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE id = ? AND data_do = ?", okres_id, f"{ROK + 1}-06-30"
    ) == 1

    powtorka = klient.post("/zamkniecia/okres-popraw", data=poprawione)
    assert powtorka.status_code == 200
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert liczba(baza_ksiegowa, slady) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_usuniecie_okresu_po_odmowie_usuwa_poprawnie_wybrany_a_powtorka_nie_usuwa_drugi_raz(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    for rok in (ROK + 1, ROK + 2):
        polecenia.otworz_okres_obrotowy(
            ustawienia.cfg, baza_ksiegowa, str(rok), date(rok, 1, 1), date(rok, 12, 31), kontekst=_kontekst()
        )
    srodkowy = _id_okresu(baza_ksiegowa, str(ROK + 1))
    ostatni = _id_okresu(baza_ksiegowa, str(ROK + 2))
    csrf = zaloguj(klient, zegar)
    slady = "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'usuniecie_okresu_obrotowego'"

    def dane(okres_id: int) -> dict[str, str]:
        return {
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres_id": str(okres_id),
            "potwierdzenie": f"USUN OKRES {okres_id}",
        }

    # Okres między dwoma innymi: odmowa bez zapisu.
    odmowa = klient.post("/zamkniecia/okres-usun", data=dane(srodkowy))
    assert odmowa.status_code == 409
    assert liczba(baza_ksiegowa, slady) == 0

    odp = klient.post("/zamkniecia/okres-usun", data=dane(ostatni))
    assert odp.status_code == 200
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE id = ?", ostatni) == 0

    powtorka = klient.post("/zamkniecia/okres-usun", data=dane(ostatni))
    assert powtorka.status_code == 200
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert liczba(baza_ksiegowa, slady) == 1
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM okres_obrotowy WHERE id = ?", srodkowy) == 1


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("wycen_zobowiazania_walutowe")
def test_wycena_zleca_zadanie_kolejki_z_numerem_okresu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Strona nie ma sieci: wycena idzie zadaniem `wycena_zobowiazan_walutowych` z numerem okresu, a nie wołaniem adaptera."""
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    okres_id = _id_okresu(baza_ksiegowa, str(ROK))
    csrf = zaloguj(klient, zegar)

    odp = klient.post(
        "/zamkniecia/wycena",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres_id": str(okres_id)},
    )
    assert odp.status_code == 200, odp.text
    zadania = baza_ksiegowa.execute("SELECT rodzaj, parametry FROM kolejka_zadan").fetchall()
    assert [(r, p) for r, p in zadania] == [("wycena_zobowiazan_walutowych", f'{{"okres_id": {okres_id}}}')]
    # Zadanie niczego jeszcze nie zapisało: wycena to zapis dopiero w workerze.
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM wycena_zobowiazania") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("wycen_zobowiazania_walutowe")
def test_wycena_bez_okresu_odmawia_bez_zadania(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    csrf = zaloguj(klient, zegar)
    odp = klient.post("/zamkniecia/wycena", data={"csrf": csrf, "token_operacji": TOKEN, "okres_id": ""})
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM kolejka_zadan") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_lista_wycen_okresu_jest_na_stronie_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Wybór okresu na stronie pokazuje listę wycen (pustą, bo nic nie wyceniono) i nic nie zapisuje."""
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    okres_id = _id_okresu(baza_ksiegowa, str(ROK))
    zaloguj(klient, zegar)
    odp = klient.get(f"/zamkniecia?rok={ROK}&okres_wycen={okres_id}")
    assert odp.status_code == 200
    assert "Brak wycen na dzień bilansowy tego okresu." in odp.text
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM wycena_zobowiazania") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
@pokrywa_mutacje("cofnij_wycene_zobowiazania")
def test_cofniecie_wyceny_bez_numeru_odmawia_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna):
    """Cofnięcie bierze numer wyceny z listy: pusty numer nie przechodzi, a odmowa domeny nie zostawia śladu."""
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/zamkniecia/wycena-cofnij",
        data={"csrf": csrf, "token_operacji": TOKEN_2, "wycena_id": ""},
    )
    assert odp.status_code == 400
    assert liczba(baza_ksiegowa, "SELECT count(*) FROM wycena_zobowiazania") == 0


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_cofniecie_nieistniejacej_wyceny_daje_odmowe_domeny_i_zwalnia_token(
    klient, konto, zegar, ustawienia, baza_ksiegowa, forma_prawna
):
    """Odmowa domeny (brak wyceny o tym numerze) zwalnia token: poprawione wysłanie tym samym tokenem się wykona."""
    zasiej_ksiegi(baza_ksiegowa, NIP_TESTOWY)
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/zamkniecia/wycena-cofnij",
        data={"csrf": csrf, "token_operacji": TOKEN_2, "wycena_id": "999"},
    )
    # Odmowa domeny to 409 dla każdego formularza (`web.wynik_strony.widok_wyniku`), także przy zwolnionym tokenie.
    assert odp.status_code == 409, odp.text[:300]
    assert "Nie ma wyceny o numerze 999" in odp.text
    # Token zwolniony: ten sam token z tym samym numerem nie trafia w „wynik zakończony”, tylko znów odmawia domeny.
    ponownie = klient.post(
        "/zamkniecia/wycena-cofnij",
        data={"csrf": csrf, "token_operacji": TOKEN_2, "wycena_id": "999"},
    )
    assert "Nie ma wyceny o numerze 999" in ponownie.text
    assert "nic nie zapisano drugi raz" not in ponownie.text
