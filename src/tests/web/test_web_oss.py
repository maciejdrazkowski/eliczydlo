"""Ekran „OSS” na stronie: próg, rejestracja, kurs EBC, deklaracja VIU-DO i odnotowanie złożenia.

Dowody skutku czytają bazę po POST-cie (`oss_rejestracja`, `oss_kurs_ebc`, `zlozenie`), a nie
kod odpowiedzi. Deklaracja to odczyt: test sprawdza kwoty w euro z faktury WSTO w bazie.
Liczby policzono ręcznie: 2000,00 EUR netto x 19 % = 380,00 EUR VAT.

MUTACJA-DOWOD: w `web/trasy/oss.py::kurs_ebc` usunięcie `zrodlo` z wywołania → czerwony
`test_kurs_ebc_zapisuje_kurs_dnia`; w `web/trasy/oss.py::zloz` usunięcie sprawdzenia roku →
czerwony `test_zlozenie_bez_roku_odmawia_i_nic_nie_zapisuje`.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from eliczydlo.core import db
from eliczydlo.rejestr_vat import model as rejestr_vat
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


_FORMULARZE_ZAPISU = (
    ("/oss/rejestracja", "wynik-oss-rejestracja"),
    ("/oss/korekta", "wynik-oss-korekta"),
    ("/oss/przelicz-wiersze", "wynik-oss-przelicz"),
    ("/oss/kurs-ebc", "wynik-oss-kurs"),
    ("/oss/kwota-spoza-faktur", "wynik-oss-kwota-spoza"),
    ("/oss/kwota-spoza-faktur-usun", "wynik-oss-kwota-usun"),
    ("/oss/zloz", "wynik-oss-zloz"),
    ("/oss/ioss-zgloszenie", "wynik-oss-ioss-zgloszenie"),
    ("/oss/ioss-koniec", "wynik-oss-ioss-koniec"),
    ("/oss/ioss-zestawienie-dodaj", "wynik-oss-ioss-zestawienie-dodaj"),
    ("/oss/ioss-brak-sprzedazy", "wynik-oss-ioss-brak-sprzedazy"),
    ("/oss/ioss-brak-sprzedazy-cofnij", "wynik-oss-ioss-brak-sprzedazy-cofnij"),
    ("/oss/ioss-zloz", "wynik-oss-ioss-zloz"),
)


def test_formularze_zapisu_oss_ida_przez_htmx_do_wyniku_na_stronie(klient, konto, zegar):
    """Zwykły POST zwraca sam fragment `_wynik.html` bez menu i stylów. Każdy formularz zapisu idzie przez
    HTMX do własnego pola wyniku i niesie token operacji. Token się nie odnawia: inne dane z tym samym tokenem to
    nowy zapis, a te same to powtórka."""
    zaloguj(klient, zegar)
    tekst = klient.get("/oss").text
    for sciezka, cel in _FORMULARZE_ZAPISU:
        assert f'hx-post="{sciezka}" hx-target="#{cel}"' in tekst, sciezka
        assert f'id="{cel}"' in tekst, cel
        formularz = tekst.split(f'hx-post="{sciezka}"', 1)[1].split("</form>", 1)[0]
        assert re.search(r'name="token_operacji" value="[^"]+"', formularz), sciezka


def _rejestracja_w_bazie(baza_ksiegowa, data: str = "2026-12-01") -> None:
    baza_ksiegowa.execute("INSERT INTO oss_rejestracja (id, data_rejestracji) VALUES (1, ?)", (data,))
    baza_ksiegowa.commit()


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
        data={
            "csrf": csrf, "token_operacji": TOKEN, "data_rejestracji": "2026-12-01",
            "potwierdzenie": "ZAREJESTRUJ OSS OD 2026-12-01",
        },
    )
    assert "Rejestracja w OSS od 2026-12-01 zapisana." in odp.text
    assert baza_ksiegowa.execute("SELECT data_rejestracji FROM oss_rejestracja").fetchall() == [("2026-12-01",)]

    odp = klient.post(
        "/oss/rejestracja",
        data={
            "csrf": csrf, "token_operacji": "token-oss-drugi-0123456789", "data_rejestracji": "2027-01-01",
            "potwierdzenie": "ZAREJESTRUJ OSS OD 2027-01-01",
        },
    )
    assert "Podatnik jest już zarejestrowany w OSS" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM oss_rejestracja").fetchone()[0] == 1


@pokrywa_mutacje("zarejestruj_oss")
def test_rejestracja_bez_potwierdzenia_odmawia_i_poprawiona_wykonuje_sie(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Brak potwierdzenia i potwierdzenie z inną datą to odmowa bez zapisu. Ta sama operacja (ten sam token)
    po poprawieniu wykonuje się: odmowa nie zamyka tokenu."""
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/rejestracja",
        data={"csrf": csrf, "token_operacji": TOKEN, "data_rejestracji": "2027-01-01", "potwierdzenie": ""},
    )
    assert "Potwierdzenie nie zgadza się" in odp.text
    odp = klient.post(
        "/oss/rejestracja",
        data={
            "csrf": csrf, "token_operacji": TOKEN, "data_rejestracji": "2027-01-01",
            "potwierdzenie": "ZAREJESTRUJ OSS OD 2026-01-01",
        },
    )
    assert "Potwierdzenie nie zgadza się" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM oss_rejestracja").fetchone()[0] == 0
    odp = klient.post(
        "/oss/rejestracja",
        data={
            "csrf": csrf, "token_operacji": TOKEN, "data_rejestracji": "2027-01-01",
            "potwierdzenie": "ZAREJESTRUJ OSS OD 2027-01-01",
        },
    )
    assert "Rejestracja w OSS od 2027-01-01 zapisana." in odp.text
    assert baza_ksiegowa.execute("SELECT data_rejestracji FROM oss_rejestracja").fetchall() == [("2027-01-01",)]


@pokrywa_mutacje("korekta_rejestracji_oss")
def test_korekta_poprawia_date_rejestracji_i_zakonczenie(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    klient.post(
        "/oss/rejestracja",
        data={
            "csrf": csrf, "token_operacji": TOKEN, "data_rejestracji": "2026-12-01",
            "potwierdzenie": "ZAREJESTRUJ OSS OD 2026-12-01",
        },
    )
    odp = klient.post(
        "/oss/korekta",
        data={
            "csrf": csrf, "token_operacji": "token-oss-korekta-0123456789",
            "data_rejestracji": "2027-01-01", "data_zakonczenia": "2027-07-01",
            "potwierdzenie": "POPRAW REJESTRACJE OSS",
        },
    )
    assert "Data rejestracji i zakończenia w OSS poprawiona." in odp.text
    assert baza_ksiegowa.execute("SELECT data_rejestracji, data_zakonczenia FROM oss_rejestracja").fetchall() == [
        ("2027-01-01", "2027-07-01")
    ]


@pokrywa_mutacje("korekta_rejestracji_oss")
def test_korekta_ponowny_zapis_po_innym_zakonczeniu_zostawia_pierwsze(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """A, B, A z jednym tokenem. Trzecia korekta to nowy zapis, a nie powtórka wyniku B, więc w bazie zostaje A.

    Bez `ustawia_stan` trzecia korekta dostaje zapamiętany wynik pierwszej, a w bazie zostaje B."""
    csrf = zaloguj(klient, zegar)
    klient.post(
        "/oss/rejestracja",
        data={
            "csrf": csrf, "token_operacji": TOKEN, "data_rejestracji": "2026-12-01",
            "potwierdzenie": "ZAREJESTRUJ OSS OD 2026-12-01",
        },
    )
    for zakonczenie in ("2027-07-01", "2027-08-01", "2027-07-01"):
        odp = klient.post(
            "/oss/korekta",
            data={
                "csrf": csrf, "token_operacji": "token-oss-korekta-0123456789",
                "data_rejestracji": "2027-01-01", "data_zakonczenia": zakonczenie,
                "potwierdzenie": "POPRAW REJESTRACJE OSS",
            },
        )
        assert odp.status_code == 200 and "Data rejestracji i zakończenia w OSS poprawiona." in odp.text, odp.text
    assert baza_ksiegowa.execute("SELECT data_rejestracji, data_zakonczenia FROM oss_rejestracja").fetchall() == [
        ("2027-01-01", "2027-07-01")
    ]


@pokrywa_mutacje("przelicz_wiersze_oss")
def test_przelicz_wiersze_na_stronie_przenosi_stary_wiersz_do_procedury(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Wiersz sprzed migracji 0343 ma flagę OSS 0 i 1000,00 zł w K_11, choć sprzedaż z 10.02.2027 idzie w procedurze.
    Po kliknięciu na stronie K_11 jest puste, flaga OSS ma 1, a dziennik ma jeden wpis o przeliczeniu."""
    csrf = zaloguj(klient, zegar)
    _rejestracja_w_bazie(baza_ksiegowa)
    faktura_id = _wsto(baza_ksiegowa, 1, netto="1000.00")
    baza_ksiegowa.execute(
        "UPDATE faktura_sprzedazy SET waluta = 'PLN', kurs_nbp = NULL, gtu = '', tp = 0 WHERE id = ?", (faktura_id,)
    )
    rejestr_vat.zasilanie_sprzedaz(baza_ksiegowa, faktura_id)
    baza_ksiegowa.execute(
        "UPDATE rejestr_vat_sprzedaz SET oss_procedura = 0, k_11 = '1000.00' WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    )
    baza_ksiegowa.commit()
    odp = klient.post(
        "/oss/przelicz-wiersze",
        data={"csrf": csrf, "token_operacji": "token-oss-przelicz-0123456789"},
    )
    assert "Przeliczono wierszy rejestru VAT: 1." in odp.text
    k_11, oss = baza_ksiegowa.execute(
        "SELECT k_11, oss_procedura FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()
    assert Decimal(k_11 or "0") == 0
    assert oss == 1
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_sprzedaz_przeliczona_oss' AND encja_id = ?",
        (faktura_id,),
    ).fetchone()[0] == 1


def test_przelicz_wiersze_na_stronie_bez_zmian_gdy_rejestr_zgodny(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    _rejestracja_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/przelicz-wiersze",
        data={"csrf": csrf, "token_operacji": "token-oss-przelicz-0123456789"},
    )
    assert odp.status_code == 200
    assert "Wiersze rejestru VAT zgadzają się z datami rejestracji OSS: nic do przeliczenia." in odp.text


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


@pokrywa_mutacje("zapisz_kwote_spoza_faktur_oss")
def test_kwota_spoza_faktur_zapisuje_kwote_do_dnia(klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch):
    # Dzień z zegara programu 31.03.2027: do_dnia 28.02.2027 już minął.
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 31, 10, 0, tzinfo=UTC))
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/kwota-spoza-faktur",
        data={"csrf": csrf, "token_operacji": TOKEN, "rok": "2027", "kwota": "41000,00", "do_dnia": "2027-02-28"},
    )
    assert "Kwota spoza faktur za 2027 zapisana, obejmuje sprzedaż do 2027-02-28." in odp.text
    rok, kwota, do_dnia = baza_ksiegowa.execute("SELECT rok, kwota, do_dnia FROM oss_kwota_spoza_faktur").fetchone()
    assert (rok, Decimal(kwota), do_dnia) == (2027, Decimal("41000"), "2027-02-28")


@pokrywa_mutacje("usun_kwote_spoza_faktur_oss")
def test_kwota_spoza_faktur_usun_cofa_wpis_za_dzien(klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch):
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 31, 10, 0, tzinfo=UTC))
    csrf = zaloguj(klient, zegar)
    baza_ksiegowa.execute("INSERT INTO oss_kwota_spoza_faktur (rok, do_dnia, kwota) VALUES (2027, '2027-02-28', '41000.00')")
    baza_ksiegowa.commit()
    odp = klient.post(
        "/oss/kwota-spoza-faktur-usun",
        data={"csrf": csrf, "token_operacji": TOKEN, "rok": "2027", "do_dnia": "2027-02-28"},
    )
    assert "Wpis kwoty spoza faktur za 2027-02-28 cofnięty." in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM oss_kwota_spoza_faktur").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_kwote_spoza_faktur_oss")
def test_kwota_spoza_faktur_zla_data_odmawia_i_nic_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/kwota-spoza-faktur",
        data={"csrf": csrf, "token_operacji": "token-oss-kwota-zla-data", "rok": "2027", "kwota": "41000,00",
              "do_dnia": "2026-12-31"},
    )
    assert "nie leży w roku 2027" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM oss_kwota_spoza_faktur").fetchone()[0] == 0


@pokrywa_mutacje("ustaw_kurs_ebc_oss")
def test_kurs_ebc_bez_zrodla_odmawia_i_nic_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/kurs-ebc",
        data={"csrf": csrf, "token_operacji": "token-oss-kurs-bez-zrodla", "dzien": "2027-03-31", "kurs": "4,25", "zrodlo": " "},
    )
    assert "Kurs EBC wymaga źródła" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM oss_kurs_ebc").fetchone()[0] == 0


@pokrywa_mutacje("ustaw_kurs_ebc_oss")
def test_kurs_ebc_odmowa_zwalnia_token_i_poprawiony_zapis_sie_wykonuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Po odmowie (brak źródła) poprawiony formularz z tym samym tokenem zapisuje kurs, a nie zwraca starą
    odmowę."""
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/kurs-ebc",
        data={
            "csrf": csrf, "token_operacji": "token-oss-kurs-poprawka-01", "dzien": "2027-03-31",
            "kurs": "4,25", "zrodlo": " ",
        },
    )
    assert "Kurs EBC wymaga źródła" in odp.text
    odp = klient.post(
        "/oss/kurs-ebc",
        data={
            "csrf": csrf, "token_operacji": "token-oss-kurs-poprawka-01", "dzien": "2027-03-31",
            "kurs": "4,25", "zrodlo": "EBC, kurs referencyjny",
        },
    )
    assert "Kurs EBC z 2027-03-31 zapisany." in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM oss_kurs_ebc").fetchone()[0] == 1


@pokrywa_mutacje("zloz_viu_do")
def test_zlozenie_odnotowuje_viu_do_za_kwartal(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Zegar strony za koniec kwartału i po złożeniu (20.04.2027): inaczej złożenie jest z przyszłości i odmawia.
    zegar.teraz = datetime(2027, 4, 25, 10, 0, 0, tzinfo=UTC)
    csrf = zaloguj(klient, zegar)
    _rejestracja_w_bazie(baza_ksiegowa)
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
    assert "Złożenie VIU-DO odnotowane za 1. kwartał 2027 r.: wpis rejestru złożeń id=" in odp.text
    wiersz = baza_ksiegowa.execute("SELECT rodzaj, okres, kanal FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()
    assert tuple(wiersz) == ("VIU-DO", "2027-03", "inny")


@pokrywa_mutacje("zloz_viu_do")
def test_zlozenie_z_przyszlosci_odmawia_i_nic_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Zegar strony 25.04.2027: złożenie z 26.04.2027 jest z przyszłości. Odmowa z komunikatem, zapisu nie ma.
    zegar.teraz = datetime(2027, 4, 25, 10, 0, 0, tzinfo=UTC)
    csrf = zaloguj(klient, zegar)
    _rejestracja_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/zloz",
        data={
            "csrf": csrf,
            "token_operacji": "token-oss-zloz-przyszlosc-0123456789",
            "rok": "2027",
            "kwartal": "1",
            "zlozono": "2027-04-26",
            "identyfikator": "",
        },
    )
    assert "Złożenie 2027-04-26 jest późniejsze niż dziś (2027-04-25)." in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


@pokrywa_mutacje("zloz_viu_do")
def test_zlozenie_przed_koncem_kwartalu_odmawia_wg_zegara_strony(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Zegar strony 15.03.2027: kwartał trwa do 31.03, więc złożenie nie jest odnotowywane, zanim się skończy.
    zegar.teraz = datetime(2027, 3, 15, 10, 0, 0, tzinfo=UTC)
    csrf = zaloguj(klient, zegar)
    _rejestracja_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/zloz",
        data={
            "csrf": csrf,
            "token_operacji": "token-oss-zloz-przed-koncem-0123456789",
            "rok": "2027",
            "kwartal": "1",
            "zlozono": "2027-04-01",
            "identyfikator": "",
        },
    )
    assert "Okres kwartału kończy się 2027-03-31, a dziś jest 2027-03-15." in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


@pokrywa_mutacje("zloz_viu_do")
def test_zlozenie_bez_pola_kwartal_odmawia_i_nic_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Formularz bez pola `kwartal` to odmowa, a nie zapis za I kwartał (domyślna wartość była "1")."""
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/zloz",
        data={
            "csrf": csrf,
            "token_operacji": "token-oss-zloz-bez-kwartalu-0123",
            "rok": "2027",
            "zlozono": "2027-04-20",
            "identyfikator": "",
        },
    )
    assert "Kwartał to 1, 2, 3 albo 4." in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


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


@pokrywa_mutacje("zloz_viu_do")
def test_zlozenie_bez_rejestracji_odmawia_i_nic_nie_zapisuje(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/zloz",
        data={
            "csrf": csrf,
            "token_operacji": "token-oss-zloz-bez-rejestracji-0123",
            "rok": "2027",
            "kwartal": "1",
            "zlozono": "2027-04-20",
            "identyfikator": "",
        },
    )
    assert "Podatnik nie jest zarejestrowany w OSS" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0


def test_deklaracja_pokazuje_kwoty_w_euro_z_faktury_wsto(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    _rejestracja_w_bazie(baza_ksiegowa)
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


@pokrywa_mutacje("zarejestruj_ioss")
def test_zgloszenie_ioss_zapisuje_numer_im_wielkimi_literami(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Potwierdzenie to napis z numerem IM i dniem, wpisany tak samo jak w polach: bez tego zgłoszenie nie idzie.
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/ioss-zgloszenie",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "numer_im": "im123456789k",
            "data_zgloszenia": "2026-12-01",
            "posrednik": "",
            "potwierdzenie": "ZGŁOS IOSS IM123456789K OD 2026-12-01",
        },
    )
    assert "Zgłoszenie IOSS z numerem IM IM123456789K zapisane." in odp.text
    assert baza_ksiegowa.execute("SELECT numer_im, data_zgloszenia FROM ioss_rejestracja").fetchall() == [
        ("IM123456789K", "2026-12-01")
    ]


@pokrywa_mutacje("zarejestruj_ioss")
@pytest.mark.parametrize(
    "potwierdzenie",
    ["", "ZGŁOS IOSS IM123456789K OD 2026-12-02", "ZGŁOS IOSS IM999999999Z OD 2026-12-01"],
)
def test_zgloszenie_ioss_bez_zgodnej_frazy_odmawia_i_nic_nie_zapisuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa, potwierdzenie
):
    # Zgłoszenia nie da się zmienić ani powtórzyć, więc brak frazy albo fraza z innym numerem lub dniem to odmowa
    # przed zapisem. Odmowa wraca w fragmencie strony (jak przy korekcie i rejestracji), a nie jako 400.
    # MUTACJA: usuń wywołanie `potwierdz` z `ioss_zgloszenie` — test czerwienieje.
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/oss/ioss-zgloszenie",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "numer_im": "IM123456789K",
            "data_zgloszenia": "2026-12-01",
            "posrednik": "",
            "potwierdzenie": potwierdzenie,
        },
    )
    assert "Potwierdzenie nie zgadza się z wymaganym napisem. Wpisz dokładnie: ZGŁOS IOSS IM123456789K OD 2026-12-01" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM ioss_rejestracja").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_date_zakonczenia_ioss")
def test_koniec_ioss_zapisuje_date_i_wpis_w_dzienniku(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Zgłoszenie z 1.12.2026, koniec 31.05.2027: data w rejestracji i wpis w dzienniku z tą samą operacją co CLI.
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/ioss-koniec",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "data_zakonczenia": "2027-05-31",
            "potwierdzenie": "KONIEC IOSS OD 2027-05-31",
        },
    )
    assert "Koniec identyfikacji IOSS ustawiony na 2027-05-31." in odp.text
    assert baza_ksiegowa.execute("SELECT data_zakonczenia FROM ioss_rejestracja").fetchone()[0] == "2027-05-31"
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ioss_koniec_zapisany'"
    ).fetchone()[0] == 1


@pokrywa_mutacje("zapisz_date_zakonczenia_ioss")
@pytest.mark.parametrize("potwierdzenie", ["", "KONIEC IOSS OD 2027-06-01"])
def test_koniec_ioss_bez_zgodnej_frazy_odmawia_i_nic_nie_zapisuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa, potwierdzenie
):
    # Koniec wpływa na karty deklaracji, więc bez frazy z tym samym dniem to odmowa przed zapisem.
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/ioss-koniec",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "data_zakonczenia": "2027-05-31",
            "potwierdzenie": potwierdzenie,
        },
    )
    assert (
        "Potwierdzenie nie zgadza się z wymaganym napisem. Wpisz dokładnie: KONIEC IOSS OD 2027-05-31" in odp.text
    )
    assert baza_ksiegowa.execute("SELECT data_zakonczenia FROM ioss_rejestracja").fetchone()[0] is None


@pokrywa_mutacje("cofnij_date_zakonczenia_ioss")
def test_cofnij_koniec_ioss_czysci_date(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Po cofnięciu identyfikacja trwa, więc data wraca do pustej wartości, a dziennik ma wpis o cofnięciu.
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE ioss_rejestracja SET data_zakonczenia = '2027-05-31' WHERE id = 1")
    baza_ksiegowa.commit()
    odp = klient.post(
        "/oss/ioss-koniec",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "cofnij": "1",
            "potwierdzenie": "COFNIJ KONIEC IOSS",
        },
    )
    assert "Koniec identyfikacji IOSS cofnięty, identyfikacja trwa." in odp.text
    assert baza_ksiegowa.execute("SELECT data_zakonczenia FROM ioss_rejestracja").fetchone()[0] is None
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'ioss_koniec_cofniety'"
    ).fetchone()[0] == 1


def test_strona_oss_bez_domyslnego_miesiaca_ioss(klient, konto, zegar, ustawienia):
    # Wiersz miesiąca bez wyboru: pierwsza pozycja listy jest pusta, a nie "1". Program nie zgaduje miesiąca deklaracji.
    # MUTACJA: przywróć `ioss_miesiac: str = "1"` w `oss()` albo usuń pustą opcję z selectu — test czerwienieje.
    zaloguj(klient, zegar)
    odp = klient.get("/oss")
    assert odp.status_code == 200
    assert re.search(r'<select id="ioss-miesiac" name="ioss_miesiac">\s*<option value="">', odp.text)
    # Tylko lista miesiąca: lista kwartału w podglądzie VIU-DO ma własne zaznaczenie.
    lista_miesiecy = odp.text.split('<select id="ioss-miesiac"', 1)[1].split("</select>", 1)[0]
    assert " selected" not in lista_miesiecy


@pokrywa_mutacje("zloz_ioss")
def test_zlozenie_ioss_odnotowuje_viosdo_za_miesiac(klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch):
    # Zegar strony po końcu marca, zegar programu w marcu: odnotowanie wolno dzięki zegarowi strony.
    zegar.teraz = datetime(2027, 4, 20, 10, 0, tzinfo=UTC)
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 3, 20, 10, 0, tzinfo=UTC))
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    _wpis_zestawienia_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/ioss-zloz",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "rok": "2027",
            "miesiac": "3",
            "zlozono": "2027-04-20",
            "identyfikator": "",
        },
    )
    assert "Złożenie VIOSS-DO odnotowane: wpis rejestru złożeń id=" in odp.text
    wiersz = baza_ksiegowa.execute("SELECT rodzaj, okres, kanal FROM zlozenie WHERE rodzaj = 'VIOSS-DO'").fetchone()
    assert tuple(wiersz) == ("VIOSS-DO", "2027-03", "inny")


@pokrywa_mutacje("zloz_ioss")
def test_zlozenie_ioss_przed_koncem_miesiaca_odmawia_bez_wiersza(klient, konto, zegar, ustawienia, baza_ksiegowa, monkeypatch):
    # Zegar strony 20.03.2027: marzec się jeszcze nie skończył, więc odnotowanie złożenia za marzec to odmowa.
    # Zegar programu już po końcu marca: odmowę ma dać zegar strony, nie zegar programu.
    zegar.teraz = datetime(2027, 3, 20, 10, 0, tzinfo=UTC)
    monkeypatch.setattr("eliczydlo.core.zegar.teraz", lambda: datetime(2027, 4, 20, 10, 0, tzinfo=UTC))
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    _wpis_zestawienia_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/ioss-zloz",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "rok": "2027",
            "miesiac": "3",
            "zlozono": "2027-03-20",
            "identyfikator": "",
        },
    )
    assert "można odnotować dopiero po jej końcu (2027-03-31)" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIOSS-DO'").fetchone()[0] == 0


def test_deklaracja_ioss_na_stronie_kwoty_z_bazy_za_marzec(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    _wpis_zestawienia_w_bazie(baza_ksiegowa)
    odp = klient.get("/oss", params={"ioss_co": "deklaracja", "ioss_rok": "2027", "ioss_miesiac": "3"})
    assert odp.status_code == 200
    # 120,00 EUR x 19 % = 22,80 EUR VAT; termin: koniec kwietnia 2027 (piątek).
    assert "Termin złożenia: 2027-04-30" in odp.text
    assert "DE, stawka 19%: netto 120.00 EUR, VAT 22.80 EUR" in odp.text


def test_ewidencja_ioss_na_stronie_pokazuje_zestawienie_jako_pomocnicze(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    _wpis_zestawienia_w_bazie(baza_ksiegowa)
    odp = klient.get("/oss", params={"ioss_co": "ewidencja", "ioss_rok": "2027"})
    assert "zestawienie 03.2027, DE, stawka 19%: netto 120.00 EUR" in odp.text
    assert "pomocnicze, nie ewidencja z art. 138h" in odp.text


def _zgloszenie_ioss_w_bazie(baza_ksiegowa) -> None:
    baza_ksiegowa.execute(
        "INSERT INTO ioss_rejestracja (id, numer_im, data_zgloszenia) VALUES (1, 'IM123456789K', '2026-12-01')"
    )
    baza_ksiegowa.commit()


def _ustaw_status_vat_podmiotu(plik_config, status: str) -> None:
    """Status VAT zapisany w `config.toml` podmiotu. Strona czyta config przy każdym żądaniu."""
    tekst = plik_config.read_text(encoding="utf-8")
    zmieniony = tekst.replace('status_vat = "niezarejestrowany"', f'status_vat = "{status}"', 1)
    assert zmieniony != tekst, "w config podmiotu nie ma pola status_vat do ustawienia"
    plik_config.write_text(zmieniony, encoding="utf-8")


def _wpis_zestawienia_w_bazie(baza_ksiegowa) -> None:
    baza_ksiegowa.execute(
        "INSERT INTO ioss_zestawienie (rok, miesiac, kraj, stawka_panstwa, netto, waluta) "
        "VALUES (2027, 3, 'DE', '19', '120.00', 'EUR')"
    )
    baza_ksiegowa.commit()


@pokrywa_mutacje("zapisz_zestawienie_ioss")
def test_zestawienie_ioss_zapisuje_wpis_za_miesiac(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Od 1.01.2027 status VAT z configu decyduje o wpisie: podmiot testowy jest czynnym podatnikiem jawnie.
    _ustaw_status_vat_podmiotu(ustawienia.cfg.plik_config, "czynny")
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/ioss-zestawienie-dodaj",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "rok": "2027",
            "miesiac": "3",
            "kraj": "de",
            "stawka": "19",
            "netto": "120,00",
            "waluta": "EUR",
            "kurs": "",
        },
    )
    assert "Zestawienie IOSS: wpis nr 1 za 03.2027 zapisany." in odp.text
    assert baza_ksiegowa.execute(
        "SELECT rok, miesiac, kraj, stawka_panstwa, netto, waluta, kurs_pln FROM ioss_zestawienie"
    ).fetchall() == [(2027, 3, "DE", "19", "120.00", "EUR", None)]


@pokrywa_mutacje("usun_zestawienie_ioss")
def test_zestawienie_ioss_usuwa_wpis_po_numerze(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    _wpis_zestawienia_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/ioss-zestawienie-usun",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "id_wpisu": "1",
            "pokazany_opis": "wpis nr 1: 03.2027, DE, stawka 19, netto 120.00 EUR",
            "potwierdzenie": "USU\u0143 WPIS IOSS 1",
        },
    )
    # Wynik niesie opis usuniętego wpisu: miesiąc, kraj, stawkę i netto (120,00 EUR z `_wpis_zestawienia_w_bazie`).
    assert "Zestawienie IOSS: usuni\u0119to wpis nr 1: 03.2027, DE, stawka 19, netto 120.00 EUR." in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0] == 0


@pokrywa_mutacje("usun_zestawienie_ioss")
def test_zestawienie_ioss_bez_frazy_nie_usuwa_wpisu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Usunięcie idzie tylko po wpisaniu frazy z numerem wpisu; bez niej odmowa i wpis zostaje.
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    _wpis_zestawienia_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/ioss-zestawienie-usun",
        data={"csrf": csrf, "token_operacji": TOKEN, "id_wpisu": "1", "potwierdzenie": "USU\u0143"},
    )
    assert "Wpisz dok\u0142adnie: USU\u0143 WPIS IOSS 1" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0] == 1


def test_usuniecie_ioss_najpierw_pokazuje_opis_bez_usuwania(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Pierwszy krok pokazuje miesiąc, kraj, stawkę i netto wpisu, a wpis zostaje. Usuwa dopiero formularz z frazą.
    Ręcznie: wpis z `_wpis_zestawienia_w_bazie` to 03.2027, DE, stawka 19, netto 120,00 EUR."""
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    _wpis_zestawienia_w_bazie(baza_ksiegowa)
    odp = klient.post("/oss/ioss-zestawienie-usun/podglad", data={"csrf": csrf, "id_wpisu": "1"})

    assert odp.status_code == 200, odp.text
    assert "wpis nr 1: 03.2027, DE, stawka 19, netto 120.00 EUR" in odp.text
    assert 'action="/oss/ioss-zestawienie-usun"' in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0] == 1


def test_usuniecie_ioss_z_innym_opisem_niz_pokazany_odmawia(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Opis z formularza, który nie zgadza się z wpisem w bazie (tu: kraj PL zamiast DE), odmawia przed usunięciem.
    Usuwa to usługa, a nie trasa, więc odmowa idzie tak samo z okna i z CLI."""
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    _wpis_zestawienia_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/ioss-zestawienie-usun",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "id_wpisu": "1",
            "pokazany_opis": "wpis nr 1: 03.2027, PL, stawka 19, netto 120.00 EUR",
            "potwierdzenie": "USU\u0143 WPIS IOSS 1",
        },
    )

    assert "nie jest tym, który pokazano" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM ioss_zestawienie").fetchone()[0] == 1


@pokrywa_mutacje("potwierdz_brak_sprzedazy_ioss")
def test_brak_sprzedazy_ioss_potwierdza_miesiac(klient, konto, zegar, ustawienia, baza_ksiegowa):
    # Zegar strony 2.04.2027: potwierdzenie za marzec jest z dnia po końcu miesiąca i nie z przyszłości.
    zegar.teraz = datetime(2027, 4, 2, 10, 0, 0, tzinfo=UTC)
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/ioss-brak-sprzedazy",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "rok": "2027",
            "miesiac": "3",
            "potwierdzono": "2027-04-02",
        },
    )
    assert "Brak sprzedaży IOSS za 03.2027 potwierdzony 2027-04-02." in odp.text
    assert baza_ksiegowa.execute("SELECT rok, miesiac, potwierdzono FROM ioss_brak_sprzedazy").fetchall() == [
        (2027, 3, "2027-04-02")
    ]


@pokrywa_mutacje("potwierdz_brak_sprzedazy_ioss")
def test_brak_sprzedazy_ioss_odmawia_gdy_zegar_strony_przed_koncem_miesiaca(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    # Zegar strony 5.03.2027: data 31.03 z formularza nie wystarcza, a zapis nie wchodzi do bazy.
    zegar.teraz = datetime(2027, 3, 5, 10, 0, 0, tzinfo=UTC)
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    odp = klient.post(
        "/oss/ioss-brak-sprzedazy",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "rok": "2027",
            "miesiac": "3",
            "potwierdzono": "2027-03-31",
        },
    )
    assert "dopiero po końcu miesiąca" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM ioss_brak_sprzedazy").fetchone()[0] == 0


@pokrywa_mutacje("cofnij_brak_sprzedazy_ioss")
def test_cofnij_brak_sprzedazy_ioss_usuwa_potwierdzenie(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zegar.teraz = datetime(2027, 4, 2, 10, 0, 0, tzinfo=UTC)
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    baza_ksiegowa.execute(
        "INSERT INTO ioss_brak_sprzedazy (rok, miesiac, potwierdzono) VALUES (2027, 3, '2027-04-02')"
    )
    odp = klient.post(
        "/oss/ioss-brak-sprzedazy-cofnij",
        data={"csrf": csrf, "token_operacji": TOKEN, "rok": "2027", "miesiac": "3"},
    )
    assert "Potwierdzenie braku sprzedaży IOSS za 03.2027 cofnięte." in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM ioss_brak_sprzedazy").fetchone()[0] == 0


def test_zestawienie_ioss_na_stronie_pokazuje_wpisy_miesiaca(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    _wpis_zestawienia_w_bazie(baza_ksiegowa)
    odp = klient.get("/oss", params={"ioss_co": "zestawienie", "ioss_rok": "2027", "ioss_miesiac": "3"})
    assert odp.status_code == 200
    assert "Zestawienie miesi\u0119czne IOSS za 03.2027, kwoty netto w walucie wpisu." in odp.text
    assert "  nr 1: DE, stawka 19%: netto 120.00 EUR" in odp.text


@pytest.mark.parametrize(
    ("adres", "dane", "zapytanie", "oczekiwane"),
    [
        (
            "/oss/ioss-zestawienie-dodaj",
            {"rok": "2027", "kraj": "DE", "stawka": "19", "netto": "120,00", "waluta": "EUR", "kurs": ""},
            "SELECT COUNT(*) FROM ioss_zestawienie",
            1,
        ),
        (
            "/oss/ioss-brak-sprzedazy",
            {"rok": "2027", "potwierdzono": "2027-04-20"},
            "SELECT COUNT(*) FROM ioss_brak_sprzedazy",
            0,
        ),
        (
            "/oss/ioss-brak-sprzedazy-cofnij",
            {"rok": "2027"},
            "SELECT COUNT(*) FROM ioss_brak_sprzedazy",
            0,
        ),
        (
            "/oss/ioss-zloz",
            {"rok": "2027", "zlozono": "2027-04-20", "identyfikator": ""},
            "SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIOSS-DO'",
            0,
        ),
    ],
)
def test_zapis_ioss_bez_miesiaca_odmawia_i_nic_nie_zapisuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa, adres, dane, zapytanie, oczekiwane
):
    # Zegar strony po końcu kwietnia 2027: data nie jest powodem odmowy, odmawia brak miesiąca.
    # Wpis zestawienia z fixture (marzec) zostaje jedynym: bez wymagania miesiąca trasa wpisałaby styczeń.
    zegar.teraz = datetime(2027, 4, 20, 10, 0, tzinfo=UTC)
    csrf = zaloguj(klient, zegar)
    _zgloszenie_ioss_w_bazie(baza_ksiegowa)
    _wpis_zestawienia_w_bazie(baza_ksiegowa)
    odp = klient.post(adres, data={"csrf": csrf, "token_operacji": TOKEN, **dane})
    assert "Wybierz miesiąc (1-12)." in odp.text
    assert baza_ksiegowa.execute(zapytanie).fetchone()[0] == oczekiwane


@pokrywa_mutacje("ustaw_kurs_ebc_oss")
def test_kurs_ebc_ten_sam_token_inne_dane_daja_nowy_zapis(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Skrót danych formularza w kluczu operacji: ten sam token z innym kursem to nowy zapis, a nie powtórka."""
    csrf = zaloguj(klient, zegar)
    dane = {"csrf": csrf, "token_operacji": TOKEN, "dzien": "2027-03-31", "zrodlo": "EBC, kurs referencyjny"}
    klient.post("/oss/kurs-ebc", data={**dane, "kurs": "4,25"})
    assert baza_ksiegowa.execute("SELECT kurs_pln FROM oss_kurs_ebc WHERE dzien = '2027-03-31'").fetchone()[0] == "4.25"
    klient.post("/oss/kurs-ebc", data={**dane, "kurs": "4,30"})
    assert baza_ksiegowa.execute("SELECT kurs_pln FROM oss_kurs_ebc WHERE dzien = '2027-03-31'").fetchone()[0] == "4.30"


@pokrywa_mutacje("ustaw_kurs_ebc_oss")
def test_kurs_ebc_ten_sam_token_te_same_dane_to_powtorka_bez_zapisu(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Ten sam token i te same dane to powtórka wyniku pierwszego wysłania: drugi POST nic nie zapisuje."""
    csrf = zaloguj(klient, zegar)
    dane = {"csrf": csrf, "token_operacji": TOKEN, "dzien": "2027-03-31", "kurs": "4,25", "zrodlo": "EBC, kurs referencyjny"}
    klient.post("/oss/kurs-ebc", data=dane)
    baza_ksiegowa.execute("UPDATE oss_kurs_ebc SET kurs_pln = '4.99' WHERE dzien = '2027-03-31'")
    baza_ksiegowa.commit()
    klient.post("/oss/kurs-ebc", data=dane)
    assert baza_ksiegowa.execute("SELECT kurs_pln FROM oss_kurs_ebc WHERE dzien = '2027-03-31'").fetchone()[0] == "4.99"


@pokrywa_mutacje("zloz_viu_do")
def test_zlozenie_po_odmowie_poprawione_dane_z_tym_samym_tokenem_zapisuja_sie(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Odmowa bez roku zwalnia token: poprawiony formularz z tym samym tokenem odnotowuje złożenie."""
    # Zegar strony po złożeniu (20.04.2027) i rejestracja w OSS: bez nich poprawione dane też są odmową.
    zegar.teraz = datetime(2027, 4, 25, 10, 0, 0, tzinfo=UTC)
    csrf = zaloguj(klient, zegar)
    _rejestracja_w_bazie(baza_ksiegowa)
    token = "token-oss-zloz-po-odmowie-0123"
    dane = {"csrf": csrf, "token_operacji": token, "kwartal": "1", "zlozono": "2027-04-20", "identyfikator": ""}
    odp = klient.post("/oss/zloz", data={**dane, "rok": ""})
    assert "Podaj rok deklaracji VIU-DO" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 0
    odp = klient.post("/oss/zloz", data={**dane, "rok": "2027"})
    assert "Złożenie VIU-DO odnotowane za 1. kwartał 2027 r." in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zlozenie WHERE rodzaj = 'VIU-DO'").fetchone()[0] == 1


def test_formularze_zapisu_ioss_zaczynaja_sie_od_pustego_wyboru_miesiaca(klient, konto, zegar, ustawienia):
    zaloguj(klient, zegar)
    odp = klient.get("/oss")
    assert odp.status_code == 200
    for pole in ("ioss-zest-miesiac", "ioss-brak-miesiac", "ioss-brak-cofnij-miesiac", "ioss-zloz-miesiac"):
        assert re.search(rf'<select id="{pole}" name="miesiac" required>\s*<option value="">', odp.text), pole
