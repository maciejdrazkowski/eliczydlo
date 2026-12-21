"""Ekran „OSS” na stronie: próg, rejestracja, kurs EBC, deklaracja VIU-DO i odnotowanie złożenia.

Dowody skutku czytają bazę po POST-cie (`oss_rejestracja`, `oss_kurs_ebc`, `zlozenie`), a nie
kod odpowiedzi. Deklaracja to odczyt: test sprawdza kwoty w euro z faktury WSTO w bazie.
Liczby policzono ręcznie: 2000,00 EUR netto x 19 % = 380,00 EUR VAT.

MUTACJA-DOWOD: w `web/trasy/oss.py::kurs_ebc` usunięcie `zrodlo` z wywołania → czerwony
`test_kurs_ebc_zapisuje_kurs_dnia`; w `web/trasy/oss.py::zloz` usunięcie sprawdzenia roku →
czerwony `test_zlozenie_bez_roku_odmawia_i_nic_nie_zapisuje`.
"""

from __future__ import annotations

from eliczydlo.core import db
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj

TOKEN = "token-oss-0123456789abcdef"


def _wsto(conn, nr: int, *, data: str = "2027-02-10", netto: str = "2000.00") -> int:
    """Faktura WSTO do konsumenta z UE (brak numeru VAT UE), w EUR, z pozycją `np I` i stawką państwa."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef,
            nabywca_kod_kraju, nabywca_rodzaj_id, waluta, kurs_nbp
        ) VALUES (?, 2027, ?, ?, ?, '1122003017', '', 'Klient', 'Berlin 1', 'vat', '0', '0', '0',
                  'przyjeta', ?, 'DE', 'brak_id', 'EUR', '4.30')
        """,
        (f"FV/2027/{nr}", nr, data, data, f"KSEF-OSS-{nr}"),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto, oss_rodzaj, oss_stawka_panstwa, oss_zrodlo_stawki
        ) VALUES (?, 1, 'Towar', '1', 'szt', ?, ?, 'np I', '0', ?, 'wsto', '19', 'DE: 19 %')
        """,
        (faktura_id, netto, netto, netto),
    )
    conn.commit()
    return faktura_id


def test_strona_oss_pokazuje_prog_i_wszystkie_formularze(klient, konto, zegar):
    zaloguj(klient, zegar)
    odp = klient.get("/oss")
    assert odp.status_code == 200
    assert "Próg 10 000 euro i rejestracja" in odp.text
    assert 'action="/oss/rejestracja"' in odp.text
    assert 'action="/oss/kurs-ebc"' in odp.text
    assert 'action="/oss/zloz"' in odp.text
    assert 'action="/oss"' in odp.text  # deklaracja i stan są odczytem GET


@pokrywa_mutacje("zarejestruj_oss")
def test_rejestracja_zapisuje_date_i_drugi_raz_odmawia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/rejestracja",
        data={"csrf": csrf, "token_operacji": TOKEN, "data_rejestracji": "2026-12-01"},
    )
    assert "Rejestracja w OSS od 2026-12-01 zapisana." in odp.text
    assert baza_ksiegowa.execute("SELECT data_rejestracji FROM oss_rejestracja").fetchall() == [("2026-12-01",)]

    odp = klient.post(
        "/oss/rejestracja",
        data={"csrf": csrf, "token_operacji": "token-oss-drugi-0123456789", "data_rejestracji": "2027-01-01"},
    )
    assert "Podatnik jest już zarejestrowany w OSS" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM oss_rejestracja").fetchone()[0] == 1


@pokrywa_mutacje("ustaw_kurs_ebc_oss")
def test_kurs_ebc_zapisuje_kurs_dnia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/kurs-ebc",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "dzien": "2027-03-31",
            "kurs": "4,25",
            "zrodlo": "EBC, kurs referencyjny",
        },
    )
    assert "Kurs EBC z 2027-03-31 zapisany." in odp.text
    wiersz = baza_ksiegowa.execute("SELECT dzien, kurs_pln, zrodlo FROM oss_kurs_ebc").fetchone()
    assert tuple(wiersz) == ("2027-03-31", "4.25", "EBC, kurs referencyjny")


@pokrywa_mutacje("ustaw_kurs_ebc_oss")
def test_kurs_ebc_bez_zrodla_odmawia_i_nic_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/kurs-ebc",
        data={"csrf": csrf, "token_operacji": "token-oss-kurs-bez-zrodla", "dzien": "2027-03-31", "kurs": "4,25", "zrodlo": " "},
    )
    assert "Kurs EBC wymaga źródła" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM oss_kurs_ebc").fetchone()[0] == 0


@pokrywa_mutacje("zloz_viu_do")
def test_zlozenie_odnotowuje_viu_do_za_kwartal(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/zloz",
        data={
            "csrf": csrf,
            "token_operacji": "token-oss-zloz-0123456789abcdef",
            "rok": "2027",
            "kwartal": "1",
            "zlozono": "2027-04-20",
            "identyfikator": "",
        },
    )
    assert "Złożenie VIU-DO odnotowane: wpis rejestru złożeń id=" in odp.text
    wiersz = baza_ksiegowa.execute("SELECT rodzaj, okres, kanal FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()
    assert tuple(wiersz) == ("VIU-DO", "2027-03", "inny")


@pokrywa_mutacje("zloz_viu_do")
def test_zlozenie_bez_roku_odmawia_i_nic_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/zloz",
        data={
            "csrf": csrf,
            "token_operacji": "token-oss-zloz-bez-roku-0123",
            "rok": "",
            "kwartal": "1",
            "zlozono": "2027-04-20",
            "identyfikator": "",
        },
    )
    assert "Podaj rok deklaracji VIU-DO" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


def test_deklaracja_pokazuje_kwoty_w_euro_z_faktury_wsto(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    _wsto(baza_ksiegowa, 1)
    odp = klient.get("/oss?rok=2027&kwartal=1")
    assert odp.status_code == 200
    assert 'id="oss-deklaracja"' in odp.text
    assert "VIU-DO za 1. kwartał 2027" in odp.text
    assert "DE, stawka 19%: netto 2000.00 EUR, VAT 380.00 EUR" in odp.text
    assert "Kwota podatku należnego ogółem: 380.00 EUR." in odp.text


def test_stan_progu_podaje_prog_w_zlotych_i_euro(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    odp = klient.get("/oss?na_dzien=2027-03-31")
    assert odp.status_code == 200
    assert 'id="oss-stan"' in odp.text
    assert "równowartość 10 000 euro" in odp.text
    assert "Próg przekroczony: nie" in odp.text


def test_zla_data_stanu_to_odmowa_na_stronie(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    odp = klient.get("/oss?na_dzien=31.03.2027")
    assert odp.status_code == 200
    assert "RRRR-MM-DD" in odp.text
