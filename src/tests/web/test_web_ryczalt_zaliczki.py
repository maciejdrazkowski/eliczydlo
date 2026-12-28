"""Ekran „Ryczałt" na stronie: zaliczka za miesiąc, składka zdrowotna za miesiąc i roczne
rozliczenie składki zdrowotnej (te same usługi co CLI `ryczalt zaliczka|zdrowotna|zdrowotna-roczna`),
oraz flaga podmiotu powiązanego przy dopisaniu przychodu.

Wartości liczone ręcznie z przepisu: pkt 2b 12 % (art. 12 ust. 1 pkt 2b); składka zdrowotna za
miesiąc z przychodem narastająco 1 000 zł: 9 228,64 zł × 60 % = 5 537,18 zł (grosz), × 9 % = 498,35 zł
(art. 81 ust. 2e pkt 1 i 2f pkt 1); roczna przy 10 000 zł i 12 miesiącach: 9 228,64 zł × 60 % × 12
= 66 446,21 zł podstawa (grosz), × 9 % = 5 980,16 zł.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import kontekst_testowy, zasiej_zus_wlasciciela

TOKEN_ZALICZKA = "token-zaliczka-0123456789abcdef"
TOKEN_ZDROWOTNA = "token-zdrowotna-0123456789abcdef"
TOKEN_ROCZNA = "token-roczna-0123456789abcdef"
TOKEN_PRZYCHOD = "token-przychod-0123456789abcdef"
TOKEN_KWARTALNA = "token-kwartalna-0123456789abcdef"


@pytest.fixture(autouse=True)
def profil_ryczalt(baza_ksiegowa):
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )


def _przychod_2026(cfg, baza_ksiegowa, *, kwota: str, punkt: str = "2b", dowod: str = "FV/1") -> None:
    uslugi_ryczalt.dodaj_przychod(
        cfg,
        baza_ksiegowa,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 1),
        kwota=Decimal(kwota),
        punkt=punkt,
        numer_dowodu=dowod,
        data_wpisu=date(2026, 3, 1),
        dzisiaj=date(2027, 1, 10),
    )


def test_strona_pokazuje_trzy_nowe_formularze(klient, csrf_sesji):
    odp = klient.get("/ryczalt")
    assert odp.status_code == 200
    assert re.search(r'action="/ryczalt/zaliczka(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert re.search(r'action="/ryczalt/zdrowotna(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert re.search(r'action="/ryczalt/zdrowotna-roczna(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert 'name="podmiot_powiazany"' in odp.text


def test_strona_pokazuje_formularz_zaliczki_kwartalnej(klient, csrf_sesji):
    odp = klient.get("/ryczalt")
    assert re.search(r'action="/ryczalt/zaliczka-kwartalna(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)
    assert 'name="kurs_euro"' in odp.text


def test_zaliczka_kwartalna_przy_profilu_miesiecznym_pokazuje_odmowe(klient, csrf_sesji):
    # Profil z fixture `profil_ryczalt` ma miesięczne wpłaty (art. 21 ust. 1), więc kwartał odmawia.
    odp = klient.post(
        "/ryczalt/zaliczka-kwartalna",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_KWARTALNA,
            "rok": "2026",
            "kwartal": "1",
            "kurs_euro": "",
        },
    )
    assert odp.status_code == 200
    assert "wpłaty ryczałtu miesięczne" in odp.text


def test_zaliczka_kwartalna_zla_liczba_pokazuje_odmowe_bez_500(klient, csrf_sesji):
    odp = klient.post(
        "/ryczalt/zaliczka-kwartalna",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_KWARTALNA, "rok": "x", "kwartal": "1", "kurs_euro": ""},
    )
    assert odp.status_code == 200
    assert "musi być liczbą" in odp.text


def test_zaliczka_za_miesiac_liczy_12_procent_z_ewidencji(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _przychod_2026(ustawienia.cfg, baza_ksiegowa, kwota="1000")
    odp = klient.post(
        "/ryczalt/zaliczka",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_ZALICZKA, "miesiac": "2026-03"},
    )
    assert odp.status_code == 200
    # 1 000 zł × 12 % = 120,00 zł; bez składki zdrowotnej w 2026 r. odliczenie wynosi 0.
    assert "zaliczka 120,00" in odp.text
    assert "odliczenie 50 % składki zdrowotnej" in odp.text


def test_zaliczka_pokazuje_udzial_odliczenia_z_rejestru(klient, csrf_sesji, baza_ksiegowa, ustawienia, monkeypatch):
    """Procent na stronie idzie z rejestru reguł: zmieniona wartość w rejestrze zmienia tekst strony."""
    from dataclasses import replace

    from eliczydlo.podatki import rejestr_regul

    zmienione = tuple(
        replace(r, wartosc=Decimal("0.4")) if r.klucz == rejestr_regul.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)
    _przychod_2026(ustawienia.cfg, baza_ksiegowa, kwota="1000")
    odp = klient.post(
        "/ryczalt/zaliczka",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_ZALICZKA, "miesiac": "2026-03"},
    )
    assert odp.status_code == 200
    assert "odliczenie 40 % składki zdrowotnej" in odp.text


def test_strona_ryczaltu_czyta_udzial_odliczenia_z_rejestru(klient, csrf_sesji, monkeypatch):
    """Zdanie o zaliczce na stronie podaje procent z rejestru: zmieniony wpis zmienia tekst strony."""
    from dataclasses import replace

    from eliczydlo.podatki import rejestr_regul

    odp = klient.get("/ryczalt")
    assert odp.status_code == 200
    assert "po odliczeniu 50 % składki zdrowotnej" in odp.text

    zmienione = tuple(
        replace(r, wartosc=Decimal("0.4")) if r.klucz == rejestr_regul.RYCZALT_ZDROWOTNA_ODLICZENIE_UDZIAL else r
        for r in rejestr_regul.REGULY
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", zmienione)
    odp = klient.get("/ryczalt")
    assert odp.status_code == 200
    assert "po odliczeniu 40 % składki zdrowotnej" in odp.text


def test_skladka_zdrowotna_miesieczna_z_przychodu_narastajaco(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _przychod_2026(ustawienia.cfg, baza_ksiegowa, kwota="1000")
    odp = klient.post(
        "/ryczalt/zdrowotna",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_ZDROWOTNA, "miesiac": "2026-03"},
    )
    assert odp.status_code == 200
    assert "498,35" in odp.text


def test_rozliczenie_roczne_zdrowotnej_pokazuje_dopłate(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    # Ręcznie: przychód 10 000 zł, składka roczna 5 980,16 zł (jak w docstringu pliku), zapłacono 1 000,00 zł
    # za styczeń, dopłata 5 980,16 minus 1 000,00 = 4 980,16 zł. Fragmenty z separatorem tysięcy i walutą.
    _przychod_2026(ustawienia.cfg, baza_ksiegowa, kwota="10000")
    wplaty.zapisz(
        baza_ksiegowa,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 2, 20),
        okres="2026-01",
        kwota=Decimal("1000.00"),
    )
    odp = klient.post(
        "/ryczalt/zdrowotna-roczna",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_ROCZNA,
            "rok": "2026",
            "miesiace": "12",
        },
    )
    assert odp.status_code == 200
    assert "składka roczna 5\u202f980,16 zł" in odp.text
    assert "zapłacono w roku 1\u202f000,00 zł" in odp.text
    assert "dopłata 4\u202f980,16 zł" in odp.text


def test_zaliczka_zla_miesiac_pokazuje_odmowe_bez_500(klient, csrf_sesji):
    odp = klient.post(
        "/ryczalt/zaliczka",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_ZALICZKA, "miesiac": "2026-13"},
    )
    assert odp.status_code == 200
    assert "01 do 12" in odp.text


def test_punkt_1b_bez_flagi_odmawia_i_nie_zapisuje(klient, csrf_sesji, baza_ksiegowa):
    odp = klient.post(
        "/ryczalt/przychod",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_PRZYCHOD,
            "data": "2026-03-01",
            "kwota": "1000,00",
            "punkt": "1b",
            "dowod": "FV/1b",
        },
    )
    assert odp.status_code == 200
    assert "Zaznacz flagę podmiotu powiązanego" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM ryczalt_przychod").fetchone()[0] == 0


def test_punkt_1b_z_flaga_przed_2027_odmawia_z_data_obowiazywania(klient, csrf_sesji, baza_ksiegowa):
    odp = klient.post(
        "/ryczalt/przychod",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_PRZYCHOD,
            "data": "2026-03-01",
            "kwota": "1000,00",
            "punkt": "1b",
            "dowod": "FV/1b",
            "podmiot_powiazany": "on",
        },
    )
    assert odp.status_code == 200
    assert "obowiązuje od 1.01.2027" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM ryczalt_przychod").fetchone()[0] == 0


TOKEN_PIT28 = "token-pit28-0123456789abcdef"


def test_strona_pokazuje_formularz_wydruku_pit28(klient, csrf_sesji):
    odp = klient.get("/ryczalt")
    assert re.search(r'action="/ryczalt/pit28(?:\?okres=[0-9]{4}-[0-9]{2})"', odp.text)


def test_wydruk_pit28_pokazuje_sumy_z_ewidencji_i_symbol_ppe(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _przychod_2026(ustawienia.cfg, baza_ksiegowa, kwota="10000")
    zasiej_zus_wlasciciela(baza_ksiegowa, rok=2026)
    odp = klient.post(
        "/ryczalt/pit28",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_PIT28, "rok": "2026"},
    )
    assert odp.status_code == 200
    assert "Przychód roku: 10000,00 zł" in odp.text
    # 10 000 zł × 12 % = 1 200,00 zł, bez odliczenia składki w 2026 r.
    assert "suma 12 miesięcy: 1200,00 zł" in odp.text
    assert "PPE" in odp.text


def test_wydruk_pit28_zla_liczba_pokazuje_odmowe_bez_500(klient, csrf_sesji):
    odp = klient.post(
        "/ryczalt/pit28",
        data={"csrf": csrf_sesji, "token_operacji": TOKEN_PIT28, "rok": "x"},
    )
    assert odp.status_code == 200
    assert "musi być liczbą" in odp.text


def test_zaliczka_kwartalna_na_stronie_pokazuje_kwote_termin_i_podstawe(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    # Profil kwartalny od 1.01.2026 zamyka miesięczny z fixture (art. 21 ust. 1a). Ręcznie, pkt 2b, 12 %:
    # sty 10 000 zł = 1 200,00 zł, lut 2 500,50 zł = 300,06 zł, razem 1 500,06 zł, do pełnych złotych 1 500 zł
    # (art. 63 § 1 Ordynacji). Termin 20.04.2026 (art. 21 ust. 1a). Rok 2026 to rok rozpoczęcia działalności w
    # konfiguracji testowej, więc limit 200 000 euro nie dotyczy; kurs 4,2345 idzie formularzem.
    # Fixture zakłada otwarty profil miesięczny od 2025. Profil od 1.01.2026 nie może na niego nachodzić, więc
    # poprzedni okres domykamy datą zakończenia, tak jak wymaga program (`podatki.nakladanie_okresow_profilu`).
    baza_ksiegowa.execute("UPDATE profil_podatkowy SET obowiazuje_do = ? WHERE obowiazuje_do IS NULL", ("2025-12-31",))
    baza_ksiegowa.commit()
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
        wplaty_ryczaltu="kwartalna",
    )
    for dzien, kwota, dowod in ((date(2026, 1, 10), "10000", "FV/KW1"), (date(2026, 2, 10), "2500.50", "FV/KW2")):
        uslugi_ryczalt.dodaj_przychod(
            ustawienia.cfg,
            baza_ksiegowa,
            kontekst=kontekst_testowy(),
            data_uzyskania=dzien,
            kwota=Decimal(kwota),
            punkt="2b",
            numer_dowodu=dowod,
            data_wpisu=dzien,
            dzisiaj=date(2027, 1, 10),
        )
    odp = klient.post(
        "/ryczalt/zaliczka-kwartalna",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN_KWARTALNA,
            "rok": "2026",
            "kwartal": "1",
            "kurs_euro": "4,2345",
        },
    )
    assert odp.status_code == 200
    assert "zaliczka 1\u202f500,00 zł, termin 2026-04-20" in odp.text
    assert "rozpoczęcie działalności w 2026 r." in odp.text
    assert "Tytuł przelewu: PPE" in odp.text


def test_odmowa_miesiaca_zaliczki_zwalnia_token_i_poprawiony_miesiac_sie_wykonuje(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _przychod_2026(ustawienia.cfg, baza_ksiegowa, kwota="1000")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN_ZALICZKA}
    odmowa = klient.post("/ryczalt/zaliczka", data={**dane, "miesiac": "2026-13"})
    assert "01 do 12" in odmowa.text
    odp = klient.post("/ryczalt/zaliczka", data={**dane, "miesiac": "2026-03"})
    assert odp.status_code == 200
    assert "Za 2026-03: przychód" in odp.text


def test_odmowa_miesiaca_zdrowotnej_zwalnia_token_i_poprawiony_miesiac_sie_wykonuje(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _przychod_2026(ustawienia.cfg, baza_ksiegowa, kwota="1000")
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN_ZDROWOTNA}
    odmowa = klient.post("/ryczalt/zdrowotna", data={**dane, "miesiac": "2026-13"})
    assert odmowa.status_code == 200 and "498,35" not in odmowa.text
    odp = klient.post("/ryczalt/zdrowotna", data={**dane, "miesiac": "2026-03"})
    assert "498,35" in odp.text


def test_odmowa_roku_zdrowotnej_rocznej_zwalnia_token_i_poprawka_sie_wykonuje(klient, csrf_sesji, baza_ksiegowa, ustawienia):
    _przychod_2026(ustawienia.cfg, baza_ksiegowa, kwota="10000")
    wplaty.zapisz(
        baza_ksiegowa,
        rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
        data_wplaty=date(2026, 2, 20),
        okres="2026-01",
        kwota=Decimal("1000.00"),
    )
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN_ROCZNA, "rok": "2026"}
    odmowa = klient.post("/ryczalt/zdrowotna-roczna", data={**dane, "miesiace": "x"})
    assert "musi być liczbą" in odmowa.text
    odp = klient.post("/ryczalt/zdrowotna-roczna", data={**dane, "miesiace": "12"})
    assert odp.status_code == 200
    assert "dopłata 4\u202f980,16 zł" in odp.text


def test_zla_liczba_kwartalnej_zwalnia_token_i_poprawiona_odpowiedz_sie_wykonuje(klient, csrf_sesji):
    dane = {"csrf": csrf_sesji, "token_operacji": TOKEN_KWARTALNA}
    zla = klient.post("/ryczalt/zaliczka-kwartalna", data={**dane, "rok": "x", "kwartal": "1", "kurs_euro": ""})
    assert zla.status_code == 200 and "musi być liczbą" in zla.text
    # Bez zwolnienia ta odpowiedź dostałaby 409 (token zamknięty), a nie kolejną odmowę domeny.
    poprawna = klient.post("/ryczalt/zaliczka-kwartalna", data={**dane, "rok": "2026", "kwartal": "1", "kurs_euro": ""})
    assert poprawna.status_code == 200
    assert "wpłaty ryczałtu miesięczne" in poprawna.text
