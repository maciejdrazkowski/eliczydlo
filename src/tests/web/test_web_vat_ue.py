"""Ekran „VAT-UE” na stronie: okres i formularze, odmowy i skutek każdego zapisu.

Dowody skutku czytają bazę po POST-cie (wiersz informacji, zlozenie_id), a nie kod
odpowiedzi. Plik XML nie jest wysyłany nigdzie: test nie dotyka sieci.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.rejestr_vat import nabycie
from eliczydlo.uslugi import vat_ue as uslugi_vat_ue
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze import zaloguj

TOKEN = "token-vat-ue-0123456789abcdef"
# Każde POST-owane polecenie ma własny token, żeby powtórka tokenu nie wyglądała na ponowienie.
TOKEN_GENERUJ = "token-vat-ue-generuj-0123456789"
TOKEN_ODNOTUJ = "token-vat-ue-odnotuj-0123456789"
TOKEN_KOREKTA = "token-vat-ue-korekta-0123456789"


def _wdt(conn, nr: int, *, data: str = "2026-09-15") -> int:
    """Faktura WDT z numerem VAT UE nabywcy, zasilona rejestrem jak w produkcji."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, nabywca_adres,
            tryb_vat, netto, vat, brutto, status, nr_ksef,
            nabywca_kod_kraju, nabywca_rodzaj_id, vat_ue_posrednik
        ) VALUES (?, 2026, ?, ?, ?, '1122003017', '123456789', 'Kontrahent', 'ul. Testowa 1',
                  'vat', '0', '0', '0', 'przyjeta', ?, 'DE', 'vat_ue', 0)
        """,
        (f"FV/2026/{nr}", nr, data, data, f"KSEF-{nr}"),
    )
    faktura_id = db.wymagany_lastrowid(cur)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Usługa', '1', 'szt', '1000.00', '1000.00', '0 WDT', '0', '1000.00')
        """,
        (faktura_id,),
    )
    conn.commit()
    rv.zasilanie_sprzedaz(conn, faktura_id)
    return faktura_id


def test_strona_vat_ue_pokazuje_okres_i_wszystkie_formularze(klient, konto, zegar):
    zaloguj(klient, zegar)
    odp = klient.get("/vat-ue?okres=2026-09")
    assert odp.status_code == 200
    assert "Informacje za 2026-09" in odp.text
    assert re.search(r'action="/vat-ue/generuj[?"]', odp.text)
    assert re.search(r'action="/vat-ue/odnotuj[?"]', odp.text)
    assert re.search(r'action="/vat-ue/nabycie-wnt[?"]', odp.text)
    assert re.search(r'action="/vat-ue/nabycie-import[?"]', odp.text)
    assert re.search(r'action="/vat-ue/dowod-wdt[?"]', odp.text)


def test_strona_pokazuje_pozycje_wywozu_faktury_do_wpisu_stawki(klient, konto, zegar, ustawienia, baza_ksiegowa):
    zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    pozycja_id = baza_ksiegowa.execute(
        "SELECT id FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?", (faktura_id,)
    ).fetchone()[0]
    odp = klient.get(f"/vat-ue?okres=2026-09&faktura={faktura_id}")
    assert odp.status_code == 200
    assert f"id={pozycja_id} | Usługa | netto 1000.00 PLN | brak stawki" in odp.text


@pokrywa_mutacje("zapisz_vat_ue")
def test_generuj_bez_transakcji_nie_zapisuje_informacji(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/generuj",
        data={"csrf": csrf, "token_operacji": TOKEN, "okres": "2026-09", "rodzaj": "VAT-UE"},
    )
    assert "nie ma pozycji do informacji VAT-UE: informacja nie powstaje" in odp.text
    liczba = baza_ksiegowa.execute("SELECT COUNT(*) FROM vat_ue_informacja").fetchone()[0]
    assert liczba == 0, "odmowa nie może zostawić wiersza informacji"


@pokrywa_mutacje("zapisz_vat_ue")
def test_generuj_wdt_zapisuje_wybrany_rodzaj_i_plik_z_wpisem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Udana generacja: wiersz informacji niesie okres, rodzaj z formularza, skrót pliku i plik na dysku z tym
    rodzajem w KodFormularza. Trasa przekazuje rodzaj z formularza; stała "VAT-UE" zamiast pola zapisałaby zwykłą
    informację zamiast korekty, a żaden test strony tego dotąd nie wykrywał. Kwoty: DE WDT 1000,00 zł (VAT-UE), potem drugie 1000,00 zł: BYŁO 1000, JEST 2000."""
    csrf = zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    nabycie.zapisz_dowod(
        baza_ksiegowa,
        faktura_sprzedazy_id=faktura_id,
        rodzaj="WDT",
        data_otrzymania=date(2026, 10, 20),
        dokument="CMR 2026",
    )
    baza_ksiegowa.commit()

    klient.post(
        "/vat-ue/generuj",
        data={"csrf": csrf, "token_operacji": TOKEN_GENERUJ, "okres": "2026-09", "rodzaj": "VAT-UE"},
    )
    (wiersz,) = baza_ksiegowa.execute(
        "SELECT rodzaj, sha256, sciezka_xml FROM vat_ue_informacja WHERE okres = '2026-09'"
    ).fetchall()
    rodzaj, sha, sciezka = wiersz
    assert rodzaj == "VAT-UE"
    plik = Path(sciezka).read_bytes()
    assert hashlib.sha256(plik).hexdigest() == sha
    assert re.search(rb"KodFormularza[^>]*>VAT-UE<", plik)

    klient.post(
        "/vat-ue/odnotuj",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN_ODNOTUJ,
            "okres": "2026-09",
            "sha256": sha,
            "zlozono": "2026-10-05",
            "identyfikator": "",
        },
    )

    drugi_id = _wdt(baza_ksiegowa, 2)
    nabycie.zapisz_dowod(
        baza_ksiegowa,
        faktura_sprzedazy_id=drugi_id,
        rodzaj="WDT",
        data_otrzymania=date(2026, 10, 20),
        dokument="CMR 2026",
    )
    baza_ksiegowa.commit()
    klient.post(
        "/vat-ue/generuj",
        data={"csrf": csrf, "token_operacji": TOKEN_KOREKTA, "okres": "2026-09", "rodzaj": "VAT-UEK"},
    )
    wiersze = baza_ksiegowa.execute(
        "SELECT rodzaj, sciezka_xml FROM vat_ue_informacja WHERE okres = '2026-09' ORDER BY id"
    ).fetchall()
    assert [w[0] for w in wiersze] == ["VAT-UE", "VAT-UEK"]
    xml_uek = Path(wiersze[1][1]).read_bytes()
    assert re.search(rb"KodFormularza[^>]*>VAT-UEK<", xml_uek)
    assert re.search(rb"P_DBc>1000<", xml_uek)
    assert re.search(rb"P_DJc>2000<", xml_uek)


def _token_odnowiony(odpowiedz) -> str:
    """Nowy token generowania z odpowiedzi (OOB `odnow` z `uruchom`). Brak pola to brak wyniku w tej odpowiedzi."""
    (token,) = re.findall(
        r'id="tok-vat-ue-generuj" name="token_operacji" value="([^"]+)" hx-swap-oob="true"', odpowiedz.text
    )
    return token


def test_formularz_generowania_ma_pole_tokenu_i_blokade_dwukliku(klient, konto, zegar):
    """Pole tokenu generowania ma id, pod którym odpowiedź odnawia token po udanym zapisie, a formularz ma
    `hx-sync="this:drop"`, więc drugie kliknięcie w trakcie pracy się nie wysyła. Odnotowanie tego nie ma."""
    zaloguj(klient, zegar)
    odp = klient.get("/vat-ue?okres=2026-09")
    (generuj,) = re.findall(r'<form[^>]*action="/vat-ue/generuj[?"][^>]*>', odp.text)
    (odnotuj,) = re.findall(r'<form[^>]*action="/vat-ue/odnotuj[?"][^>]*>', odp.text)
    assert 'hx-sync="this:drop"' in generuj
    assert 'id="tok-vat-ue-generuj"' in odp.text
    assert "hx-sync" not in odnotuj


@pokrywa_mutacje("zapisz_vat_ue")
def test_generuj_po_odmowie_i_dopisaniu_dowodu_tym_samym_tokenem_daje_plik(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Odmowa (WDT bez dowodu wywozu) nic nie zapisuje i zwalnia token. Po dopisaniu dowodu ten sam formularz
    z tym samym tokenem wytwarza plik, a nie powtórkę starej odmowy."""
    csrf = zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    dane = {"csrf": csrf, "token_operacji": TOKEN_GENERUJ, "okres": "2026-09", "rodzaj": "VAT-UE"}

    odmowa = klient.post("/vat-ue/generuj", data=dane)
    assert "bez dowodu wywozu" in odmowa.text
    assert "hx-swap-oob" not in odmowa.text, "odmowa nie odnawia tokenu: poprawiony formularz wysyła ten sam"
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM vat_ue_informacja").fetchone()[0] == 0

    nabycie.zapisz_dowod(
        baza_ksiegowa,
        faktura_sprzedazy_id=faktura_id,
        rodzaj="WDT",
        data_otrzymania=date(2026, 10, 20),
        dokument="CMR 2026",
    )
    baza_ksiegowa.commit()

    odp = klient.post("/vat-ue/generuj", data=dane)
    assert _token_odnowiony(odp) != TOKEN_GENERUJ, "udany zapis odnawia token formularza"
    (wiersz,) = baza_ksiegowa.execute(
        "SELECT rodzaj, sciezka_xml, sha256 FROM vat_ue_informacja WHERE okres = '2026-09'"
    ).fetchall()
    rodzaj, sciezka, sha = wiersz
    assert rodzaj == "VAT-UE"
    assert hashlib.sha256(Path(sciezka).read_bytes()).hexdigest() == sha


@pokrywa_mutacje("zapisz_vat_ue")
def test_generuj_po_dopisaniu_wnt_nowym_tokenem_daje_nowa_informacje_a_dwuklik_jedna(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Po udanym generowaniu formularz ma nowy token. WNT dopisany potem zmienia stan okresu, więc korekta VAT-UEK
    z nowym tokenem daje drugą informację. Drugie wysłanie z tym samym tokenem i danymi (dwuklik) to powtórka
    i nie dokłada trzeciej."""
    csrf = zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    nabycie.zapisz_dowod(
        baza_ksiegowa,
        faktura_sprzedazy_id=faktura_id,
        rodzaj="WDT",
        data_otrzymania=date(2026, 10, 20),
        dokument="CMR 2026",
    )
    baza_ksiegowa.commit()
    odp_generuj = klient.post(
        "/vat-ue/generuj",
        data={"csrf": csrf, "token_operacji": TOKEN_GENERUJ, "okres": "2026-09", "rodzaj": "VAT-UE"},
    )
    token_po_sukcesie = _token_odnowiony(odp_generuj)
    sha = baza_ksiegowa.execute("SELECT sha256 FROM vat_ue_informacja WHERE okres = '2026-09'").fetchone()[0]
    klient.post(
        "/vat-ue/odnotuj",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN_ODNOTUJ,
            "okres": "2026-09",
            "sha256": sha,
            "zlozono": "2026-10-05",
            "identyfikator": "",
        },
    )

    klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 1

    korekta = {"csrf": csrf, "token_operacji": token_po_sukcesie, "okres": "2026-09", "rodzaj": "VAT-UEK"}
    odp_korekta = klient.post("/vat-ue/generuj", data=korekta)
    assert _token_odnowiony(odp_korekta) != token_po_sukcesie
    klient.post("/vat-ue/generuj", data=korekta)  # dwuklik: ten sam token i dane, powtórka bez nowego wpisu
    wiersze = baza_ksiegowa.execute(
        "SELECT rodzaj FROM vat_ue_informacja WHERE okres = '2026-09' ORDER BY id"
    ).fetchall()
    assert [w[0] for w in wiersze] == ["VAT-UE", "VAT-UEK"]


@pokrywa_mutacje("odnotuj_zlozenie_vat_ue")
def test_odnotuj_zapisuje_zlozenie_i_wiaze_je_z_informacja(
    klient, konto, zegar, ustawienia, baza_ksiegowa, tmp_path
):
    csrf = zaloguj(klient, zegar)
    plik = tmp_path / "VAT-UE_2026-09.xml"
    plik.write_bytes(b"<informacja/>")
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    baza_ksiegowa.execute(
        "INSERT INTO vat_ue_informacja (okres, rodzaj, sciezka_xml, sha256) VALUES ('2026-09', 'VAT-UE', ?, ?)",
        (str(plik), sha),
    )
    baza_ksiegowa.commit()

    klient.post(
        "/vat-ue/odnotuj",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres": "2026-09",
            "sha256": sha,
            "zlozono": "2026-10-05",
            "identyfikator": "",
        },
    )

    zlozenie_id = baza_ksiegowa.execute("SELECT zlozenie_id FROM vat_ue_informacja").fetchone()[0]
    assert zlozenie_id is not None, "odnotowanie musi wiązać informację z wpisem rejestru złożeń"
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM zlozenie WHERE id = ?", (zlozenie_id,)).fetchone()[0] == 1


def _zloz_vat_ue_w_bazie(klient, csrf, baza_ksiegowa, tmp_path) -> None:
    plik = tmp_path / "VAT-UE_2026-09.xml"
    plik.write_bytes(b"<informacja/>")
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    baza_ksiegowa.execute(
        "INSERT INTO vat_ue_informacja (okres, rodzaj, sciezka_xml, sha256) VALUES ('2026-09', 'VAT-UE', ?, ?)",
        (str(plik), sha),
    )
    baza_ksiegowa.commit()
    klient.post(
        "/vat-ue/odnotuj",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "okres": "2026-09",
            "sha256": sha,
            "zlozono": "2026-10-05",
            "identyfikator": "",
        },
    )


def _pozycja_call_off_znika_z_rejestru(baza) -> None:
    """Złożona informacja niesie wysyłkę, której rejestr już nie zna: lista pokaże ją jako zniknęła."""
    baza.execute(
        "INSERT INTO vat_ue_informacja_pozycja (informacja_id, grupa, kraj, nr_vat, flaga, kwota) "
        "SELECT id, 'CO', 'FR', '555666777', 1, 1 FROM vat_ue_informacja"
    )
    baza.commit()


def _kod_listy(baza) -> str:
    return uslugi_vat_ue.lista_call_off(baza, "2026-09").kod


@pokrywa_mutacje("odnotuj_korekte_call_off_vat_ue")
def test_odnotuj_call_off_bez_potwierdzenia_odmawia_i_nic_nie_zapisuje(
    klient, konto, zegar, ustawienia, baza_ksiegowa, tmp_path
):
    csrf = zaloguj(klient, zegar)
    _zloz_vat_ue_w_bazie(klient, csrf, baza_ksiegowa, tmp_path)
    _pozycja_call_off_znika_z_rejestru(baza_ksiegowa)

    # Kod listy jest w formularzu, ale bez zaznaczonego potwierdzenia usługa nie dostaje kodu i odmawia.
    odp = klient.post(
        "/vat-ue/odnotuj-call-off",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN_KOREKTA,
            "okres": "2026-09",
            "kod": _kod_listy(baza_ksiegowa),
        },
    )

    assert "Potwierdź, że korekta grupy 4 została złożona poza programem" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM vat_ue_informacja_pozycja WHERE grupa = 'CO'").fetchone()[0] == 1
    assert (
        baza_ksiegowa.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'vat_ue_call_off_odnotowana'"
        ).fetchone()[0]
        == 0
    )


@pokrywa_mutacje("odnotuj_korekte_call_off_vat_ue")
def test_odnotuj_call_off_z_potwierdzeniem_zapisuje_i_zostawia_slad(
    klient, konto, zegar, ustawienia, baza_ksiegowa, tmp_path
):
    csrf = zaloguj(klient, zegar)
    _zloz_vat_ue_w_bazie(klient, csrf, baza_ksiegowa, tmp_path)
    _pozycja_call_off_znika_z_rejestru(baza_ksiegowa)
    kod = _kod_listy(baza_ksiegowa)

    # Strona pokazuje listę i kod, który potwierdzenie zatwierdza.
    strona = klient.get("/vat-ue?okres=2026-09")
    assert "FR 555666777 (wysyłka): zniknęła" in strona.text
    assert kod in strona.text

    odp = klient.post(
        "/vat-ue/odnotuj-call-off",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN_KOREKTA,
            "okres": "2026-09",
            "kod": kod,
            "potwierdzam": "tak",
        },
    )

    assert "Odnotowano korektę call-off za 2026-09. Zmienione pozycje: 1." in odp.text
    assert "FR 555666777 (wysyłka): zniknęła" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM vat_ue_informacja_pozycja WHERE grupa = 'CO'").fetchone()[0] == 0
    assert (
        baza_ksiegowa.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'vat_ue_call_off_odnotowana'"
        ).fetchone()[0]
        == 1
    )


@pokrywa_mutacje("wycofaj_nabycie_ue")
def test_wycofanie_nabycia_ze_strony_zostawia_wpis_ze_sladem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    odp = klient.post(
        "/vat-ue/nabycie-wycofaj",
        data={
            "csrf": csrf,
            "token_operacji": "token-vat-ue-wycofanie-0123456789",
            "nabycie_id": "1",
            "uzasadnienie": "zły numer VAT UE",
        },
    )
    assert "Wycofano nabycie id=1 za 2026-09." in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT wycofane_dnia, wycofane_uzasadnienie FROM rejestr_vat_nabycie_towarow WHERE id = 1"
    ).fetchone()
    assert wiersz[0] is not None
    assert wiersz[1] == "zły numer VAT UE"


@pokrywa_mutacje("wycofaj_dowod_ue")
def test_wycofanie_dowodu_ze_strony_zostawia_wpis_ze_sladem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    klient.post(
        "/vat-ue/dowod-wdt",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "faktura_id": str(faktura_id),
            "rodzaj": "WDT",
            "data_otrzymania": "2026-10-20",
            "dokument": "CMR 17/2026",
        },
    )
    odp = klient.post(
        "/vat-ue/dowod-wycofaj",
        data={
            "csrf": csrf,
            "token_operacji": "token-vat-ue-dowod-wycofanie-0123456789",
            "faktura_id": str(faktura_id),
            "uzasadnienie": "CMR z innej dostawy",
        },
    )
    assert f"Wycofano dowód WDT faktury id={faktura_id}." in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT wycofane_dnia, wycofane_uzasadnienie FROM dowod_wdt_eksportu WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    ).fetchone()
    assert wiersz[0] is not None
    assert wiersz[1] == "CMR z innej dostawy"


def _pola_wnt(**zmiany: str) -> dict[str, str]:
    pola = {
        "dowod": "DE-FV/2026/9",
        "dostawca": "Muster GmbH",
        "kraj": "DE",
        "nr_vat": "DE123456789",
        "data_dostawy": "2026-09-10",
        "data_wystawienia": "2026-09-10",
        "waluta": "EUR",
        "kwota": "1000",
        "stawka": "23",
        "odliczenie": "pelne",
        "kurs": "4,30",
        "tabela": "173/A/NBP/2026",
        "srodek_trwaly": "nie",
    }
    pola.update(zmiany)
    return pola


@pokrywa_mutacje("zapisz_wnt_ue")
def test_wnt_z_formularza_zapisuje_wiersz_1000_eur_po_430(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/nabycie-wnt",
        data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()},
    )
    assert "WNT zapisany w okresie 2026-09" in odp.text
    assert "Id nabycia: " in odp.text
    # 1000 EUR x 4,30 = 4300,00 zł; 23 % = 989,00 zł (K_23/K_24, K_42/K_43).
    wiersz = baza_ksiegowa.execute(
        "SELECT rodzaj, nr_kontrahenta, netto_pln, podatek_pln FROM rejestr_vat_nabycie_towarow"
    ).fetchone()
    assert tuple(wiersz) == ("WNT", "123456789", "4300.00", "989.00")


@pokrywa_mutacje("zapisz_wnt_ue")
def test_wnt_bez_wyboru_prawa_do_odliczenia_odmawia_i_nie_pisze(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    pola = _pola_wnt()
    del pola["odliczenie"]
    odp = klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **pola})
    assert "Wybierz prawo do odliczenia VAT" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_wnt_ue")
def test_wnt_bez_numeru_vat_ue_odmawia_i_nie_pisze(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/nabycie-wnt",
        data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt(kraj="US", nr_vat="US123456789")},
    )
    assert "nie jest takim państwem" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_import_ue")
def test_import_z_formularza_zapisuje_k25_k26(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/nabycie-import",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "dowod": "23PL123456789012ABC",
            "dostawca": "Shenzhen Parts Ltd",
            "data_dopuszczenia": "2026-09-05",
            "kwota": "7400",
            "stawka": "23",
            "odliczenie": "pelne",
            "srodek_trwaly": "nie",
        },
    )
    # Podstawa 7400,00 zł z dokumentu celnego; 23 % = 1702,00 zł.
    assert "Import zapisany w okresie 2026-09: podstawa 7400.00 zł, VAT 1702.00 zł, do odliczenia 1702.00 zł (K_43)." in odp.text
    assert "Id nabycia: " in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT rodzaj, netto_pln, podatek_pln FROM rejestr_vat_nabycie_towarow"
    ).fetchone()
    assert tuple(wiersz) == ("IMP", "7400.00", "1702.00")


@pokrywa_mutacje("zapisz_dowod_wdt_ue")
def test_dowod_wdt_zapisuje_dowod_dla_faktury(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    odp = klient.post(
        "/vat-ue/dowod-wdt",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "faktura_id": str(faktura_id),
            "rodzaj": "WDT",
            "data_otrzymania": "2026-10-20",
            "dokument": "CMR 17/2026",
        },
    )
    assert f"Dowód wywozu zapisany dla faktury {faktura_id}." in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT rodzaj, data_otrzymania, dokument FROM dowod_wdt_eksportu WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    ).fetchone()
    assert tuple(wiersz) == ("WDT", "2026-10-20", "CMR 17/2026")


@pokrywa_mutacje("zapisz_dowod_wdt_ue")
def test_dowod_bez_numeru_faktury_to_odmowa(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/dowod-wdt",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "faktura_id": "abc",
            "rodzaj": "WDT",
            "data_otrzymania": "2026-10-20",
            "dokument": "CMR",
        },
    )
    assert "Podaj numer id faktury sprzedaży" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM dowod_wdt_eksportu").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_stawke_krajowa_ue")
def test_stawka_krajowa_zapisuje_stawke_dla_faktury(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    odp = klient.post(
        "/vat-ue/stawka-krajowa",
        data={"csrf": csrf, "token_operacji": TOKEN, "faktura_id": str(faktura_id), "stawka": "8", "cena": "netto"},
    )
    assert f"Stawka krajowa 8 zapisana dla faktury {faktura_id}." in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT s.stawka_vat FROM stawka_krajowa_pozycji s "
        "JOIN pozycja_faktury_sprzedazy p ON p.id = s.pozycja_faktury_id WHERE p.faktura_id = ?",
        (faktura_id,),
    ).fetchone()
    assert wiersz[0] == "8"


@pokrywa_mutacje("zapisz_stawke_krajowa_ue")
def test_stawka_krajowa_z_pola_pozycji_zapisuje_stawke_tej_pozycji(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    pozycja_id = baza_ksiegowa.execute(
        "SELECT id FROM pozycja_faktury_sprzedazy WHERE faktura_id = ?", (faktura_id,)
    ).fetchone()[0]
    odp = klient.post(
        "/vat-ue/stawka-krajowa",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "faktura_id": str(faktura_id),
            "stawka": "",
            "cena": "brutto",
            "stawki_pozycji": f"{pozycja_id}=5",
        },
    )
    assert f"Stawki krajowe zapisane dla pozycji faktury {faktura_id}." in odp.text
    wiersze = baza_ksiegowa.execute("SELECT pozycja_faktury_id, stawka_vat FROM stawka_krajowa_pozycji").fetchall()
    assert [tuple(w) for w in wiersze] == [(pozycja_id, "5")]


@pokrywa_mutacje("zapisz_stawke_krajowa_ue")
def test_stawka_krajowa_bez_numeru_faktury_to_odmowa(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/stawka-krajowa",
        data={"csrf": csrf, "token_operacji": TOKEN, "faktura_id": "abc", "stawka": "23"},
    )
    assert "Podaj numer id faktury sprzedaży" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_stawke_krajowa_ue")
def test_stawka_krajowa_po_odmowie_poprawiona_faktura_z_tym_samym_tokenem_zapisuje_stawke(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Brak numeru faktury to odmowa przed zapisem, więc ten sam token wykonuje poprawione wysłanie. Ponowne
    wysłanie tych samych danych nie zapisuje drugiego wiersza stawki ani drugiego wpisu dziennika."""
    csrf = zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    token = "token-vat-ue-stawka-po-odmowie-0123"
    # Scena `_wdt` ma pozycję netto (cena_netto 1000,00 zł), więc cena to „netto”; bez niej program nic nie zapisuje.
    dane = {"csrf": csrf, "token_operacji": token, "stawka": "8", "cena": "netto"}

    odmowa = klient.post("/vat-ue/stawka-krajowa", data={**dane, "faktura_id": ""})
    assert "Podaj numer id faktury sprzedaży" in odmowa.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 0

    poprawka = klient.post("/vat-ue/stawka-krajowa", data={**dane, "faktura_id": str(faktura_id)})
    assert f"Stawka krajowa 8 zapisana dla faktury {faktura_id}." in poprawka.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 1

    klient.post("/vat-ue/stawka-krajowa", data={**dane, "faktura_id": str(faktura_id)})
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 1
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_stawka_krajowa'"
    ).fetchone()[0] == 1


@pokrywa_mutacje("ustaw_odliczenie_nabycia_ue")
def test_odliczenie_nabycia_z_formularza_uzupelnia_wiersz_bez_prawa(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    csrf = zaloguj(klient, zegar)
    # Wiersz sprzed wyboru prawa do odliczenia (kolumny NULL, jak po migracji 0206).
    klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    baza_ksiegowa.execute(
        "UPDATE rejestr_vat_nabycie_towarow SET prawo_do_odliczenia = NULL, vat_do_odliczenia_pln = NULL"
    )
    baza_ksiegowa.commit()

    odp = klient.post(
        "/vat-ue/nabycie-odliczenie",
        data={"csrf": csrf, "token_operacji": "token-odliczenie-0123456789abcdef", "nabycie_id": "1", "odliczenie": "brak", "srodek_trwaly": "nie"},
    )
    assert "Prawo do odliczenia zapisane dla nabycia 1." in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT prawo_do_odliczenia, vat_do_odliczenia_pln FROM rejestr_vat_nabycie_towarow"
    ).fetchone()
    assert tuple(wiersz) == ("brak", None)


def test_odliczenie_nabycia_bez_numeru_to_odmowa(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/nabycie-odliczenie",
        data={"csrf": csrf, "token_operacji": "token-odliczenie-0123456789abcdef", "nabycie_id": "", "odliczenie": "pelne", "srodek_trwaly": "nie"},
    )
    assert "Podaj id nabycia" in odp.text


@pokrywa_mutacje("zapisz_wnt_ue")
def test_wnt_z_formularza_zapisuje_date_zaplaty(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/nabycie-wnt",
        data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt(data_zaplaty="2026-09-30")},
    )
    assert "WNT zapisany w okresie 2026-09" in odp.text
    wiersz = baza_ksiegowa.execute("SELECT rodzaj, data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchone()
    assert tuple(wiersz) == ("WNT", "2026-09-30")


@pokrywa_mutacje("zapisz_wnt_ue")
def test_wnt_z_pusta_data_zaplaty_zapisuje_null(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/nabycie-wnt",
        data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt(data_zaplaty="")},
    )
    assert "WNT zapisany w okresie 2026-09" in odp.text
    assert baza_ksiegowa.execute("SELECT data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchone()[0] is None


@pokrywa_mutacje("zapisz_import_ue")
def test_import_z_formularza_zapisuje_date_zaplaty(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    odp = klient.post(
        "/vat-ue/nabycie-import",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN,
            "dowod": "23PL123456789012ABC",
            "dostawca": "Shenzhen Parts Ltd",
            "data_dopuszczenia": "2026-09-05",
            "kwota": "7400",
            "stawka": "23",
            "odliczenie": "pelne",
            "srodek_trwaly": "nie",
            "data_zaplaty": "2026-09-30",
        },
    )
    assert "Import zapisany w okresie 2026-09" in odp.text
    wiersz = baza_ksiegowa.execute("SELECT rodzaj, data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchone()
    assert tuple(wiersz) == ("IMP", "2026-09-30")


@pokrywa_mutacje("ustaw_odliczenie_nabycia_ue")
def test_zmiana_prawa_z_formularza_dopisuje_date_zaplaty(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    # Wiersz bez prawa do odliczenia (kolumny NULL, jak po migracji 0206), zmieniany formularzem.
    baza_ksiegowa.execute(
        "UPDATE rejestr_vat_nabycie_towarow SET prawo_do_odliczenia = NULL, vat_do_odliczenia_pln = NULL"
    )
    baza_ksiegowa.commit()

    odp = klient.post(
        "/vat-ue/nabycie-odliczenie",
        data={
            "csrf": csrf,
            "token_operacji": "token-odliczenie-0123456789abcdef",
            "nabycie_id": "1",
            "odliczenie": "pelne",
            "srodek_trwaly": "nie",
            "data_zaplaty": "2026-09-30",
        },
    )
    assert "Prawo do odliczenia zapisane dla nabycia 1." in odp.text
    wiersz = baza_ksiegowa.execute("SELECT prawo_do_odliczenia, data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchone()
    assert tuple(wiersz) == ("pelne", "2026-09-30")


@pokrywa_mutacje("ustaw_odliczenie_nabycia_ue")
def test_ponowne_wyslanie_zmiany_prawa_z_tym_samym_tokenem_zapisuje_nowy_stan(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Trzy wysłania z tym samym tokenem: pełne, brak, pełne. Ostatnie to nowy zapis, a nie powtórka wyniku
    pierwszego wysłania, więc w bazie zostaje „pełne”, a dziennik ma trzy zmiany prawa."""
    csrf = zaloguj(klient, zegar)
    klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    baza_ksiegowa.execute(
        "UPDATE rejestr_vat_nabycie_towarow SET prawo_do_odliczenia = NULL, vat_do_odliczenia_pln = NULL"
    )
    baza_ksiegowa.commit()

    for odliczenie in ("pelne", "brak", "pelne"):
        klient.post(
            "/vat-ue/nabycie-odliczenie",
            data={
                "csrf": csrf,
                "token_operacji": "token-odliczenie-0123456789abcdef",
                "nabycie_id": "1",
                "odliczenie": odliczenie,
                "srodek_trwaly": "nie",
                "data_zaplaty": "2026-09-30",
            },
        )
    wiersz = baza_ksiegowa.execute("SELECT prawo_do_odliczenia FROM rejestr_vat_nabycie_towarow").fetchone()
    assert tuple(wiersz) == ("pelne",)
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'rejestr_vat_nabycie_odliczenie'"
    ).fetchone()[0] == 3


@pokrywa_mutacje("zapisz_korekte_nabycia_ue")
def test_korekta_nabycia_z_formularza_zapisuje_wiersz_ujemny_w_okresie_nabycia(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    # WNT 1000 EUR po 4,30 to 4300,00 zł netto w 2026-09. Korekta 400 EUR idzie kursem nabycia pierwotnego:
    # 400 x 4,30 = 1720,00 zł. Pomyłka od początku (przyczyna od wystawienia), więc okres korekty to 2026-09.
    csrf = zaloguj(klient, zegar)
    klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})

    odp = klient.post(
        "/vat-ue/korekta-nabycia",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN_KOREKTA,
            "nabycie_id": "1",
            "dowod": "DE-KOR/2026/9",
            "data_wystawienia": "2026-09-20",
            "kwota": "400",
            "przyczyna_od_wystawienia": "tak",
            "data_przyczyny": "",
            "potwierdzam_korekte_jpk": "",
        },
    )
    assert "Korekta zapisana w okresie 2026-09" in odp.text
    wiersz = baza_ksiegowa.execute(
        "SELECT okres, netto_pln, koryguje_id FROM rejestr_vat_nabycie_towarow WHERE koryguje_id = 1"
    ).fetchone()
    assert tuple(wiersz) == ("2026-09", "-1720.00", 1)


@pokrywa_mutacje("usun_nabycie_ue")
def test_usuniecie_nabycia_z_formularza_kasuje_wiersz(klient, konto, zegar, ustawienia, baza_ksiegowa):
    csrf = zaloguj(klient, zegar)
    klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 1

    odp = klient.post(
        "/vat-ue/nabycie-usun",
        data={"csrf": csrf, "token_operacji": "token-usun-nabycie-0123456789abcdef", "nabycie_id": "1"},
    )
    assert "Usunięto nabycie 1 za" in odp.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0


def test_formularze_korekty_usuniecia_i_wycofania_wysylaja_hx_post_z_celem_poza_formularzem(klient, konto, zegar):
    """Przerobione formularze idą przez makro `formularz`: `hx-post` i `hx-target`, a div wyniku stoi poza `<form>`.
    Wtedy HTMX podmienia tylko wynik, a wpisane pola zostają w przeglądarce (odmowa nie kasuje danych)."""
    zaloguj(klient, zegar)
    html = klient.get("/vat-ue?okres=2026-09").text
    for akcja, cel in (
        ("/vat-ue/korekta-nabycia", "vat-ue-korekta-nabycia-wynik"),
        ("/vat-ue/nabycie-usun", "vat-ue-usun-nabycie-wynik"),
        ("/vat-ue/nabycie-wycofaj", "vat-ue-wycofaj-nabycie-wynik"),
        ("/vat-ue/dowod-wycofaj", "vat-ue-wycofaj-dowod-wynik"),
    ):
        assert re.search(rf'hx-post="{re.escape(akcja)}[?"]', html), akcja
        assert f'hx-target="#{cel}"' in html, cel
        # div wyniku stoi za zamknięciem formularza, nie w jego środku
        formularz = html[re.search(rf'hx-post="{re.escape(akcja)}[?"]', html).start() :]
        assert formularz.index(f'id="{cel}"') > formularz.index("</form>"), cel


@pytest.mark.parametrize(
    ("akcja", "cel"),
    [
        ("/vat-ue/generuj", "vat-ue-generuj-wynik"),
        ("/vat-ue/odnotuj", "vat-ue-odnotuj-wynik"),
        ("/vat-ue/nabycie-odliczenie", "vat-ue-odliczenie-wynik"),
        ("/vat-ue/nabycie-wnt", "vat-ue-wnt-wynik"),
        ("/vat-ue/nabycie-import", "vat-ue-import-wynik"),
        ("/vat-ue/dowod-wdt", "vat-ue-dowod-wynik"),
        ("/vat-ue/stawka-krajowa", "vat-ue-stawka-wynik"),
    ],
)
def test_formularz_zapisu_wysyla_hx_post_z_celem_poza_formularzem(klient, konto, zegar, akcja, cel):
    """Każdy z siedmiu zwykłych formularzy zapisu idzie przez makro `formularz`: `hx-post` na swoją trasę i div
    wyniku za `</form>`. Po odmowie HTMX podmienia tylko wynik, a wpisane pola zostają w przeglądarce."""
    zaloguj(klient, zegar)
    html = klient.get("/vat-ue?okres=2026-09").text
    assert re.search(rf'hx-post="{re.escape(akcja)}[?"]', html), akcja
    assert f'hx-target="#{cel}"' in html, cel
    formularz = html[re.search(rf'hx-post="{re.escape(akcja)}[?"]', html).start() :]
    assert formularz.index(f'id="{cel}"') > formularz.index("</form>"), cel


@pokrywa_mutacje("zapisz_korekte_nabycia_ue")
def test_korekta_po_odmowie_zapisuje_sie_poprawiona_tym_samym_tokenem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Odmowa (zła kwota) zwalnia token: poprawiony formularz z tym samym tokenem zapisuje korektę bez przeładowania."""
    csrf = zaloguj(klient, zegar)
    klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    dane = {
        "csrf": csrf,
        "token_operacji": TOKEN_KOREKTA,
        "nabycie_id": "1",
        "dowod": "DE-KOR/2026/9",
        "data_wystawienia": "2026-09-20",
        "przyczyna_od_wystawienia": "tak",
        "data_przyczyny": "",
        "potwierdzam_korekte_jpk": "",
    }
    odmowa = klient.post("/vat-ue/korekta-nabycia", data={**dane, "kwota": "5000"})
    assert "przekracza" in odmowa.text

    dobra = klient.post("/vat-ue/korekta-nabycia", data={**dane, "kwota": "400"})
    assert "Korekta zapisana w okresie 2026-09" in dobra.text
    assert baza_ksiegowa.execute(
        "SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow WHERE koryguje_id = 1"
    ).fetchone()[0] == 1


@pokrywa_mutacje("usun_nabycie_ue")
def test_dwa_usuniecia_z_tym_samym_tokenem_wykonuja_sie_oba(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """`skrot_danych` wiąże token z danymi formularza: inne nabycie pod tym samym tokenem to nowe kasowanie,
    a nie powtórka wyniku pierwszego usunięcia."""
    csrf = zaloguj(klient, zegar)
    klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt(dowod="DE-FV/2026/10")})
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 2

    token = "token-usun-dwa-0123456789abcdef"
    klient.post("/vat-ue/nabycie-usun", data={"csrf": csrf, "token_operacji": token, "nabycie_id": "1"})
    klient.post("/vat-ue/nabycie-usun", data={"csrf": csrf, "token_operacji": token, "nabycie_id": "2"})

    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0


@pokrywa_mutacje("zapisz_wnt_ue")
def test_wnt_po_odmowie_zapisuje_jeden_wiersz_tym_samym_tokenem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Odmowa (brak prawa do odliczenia) nic nie zapisuje i zwalnia token. Poprawione wysłanie z tym samym tokenem
    zapisuje dokładnie jeden wiersz, a powtórka tych samych danych nie dokłada drugiego."""
    csrf = zaloguj(klient, zegar)
    bez_prawa = _pola_wnt()
    del bez_prawa["odliczenie"]
    odmowa = klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **bez_prawa})
    assert "Wybierz prawo do odliczenia VAT" in odmowa.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0

    poprawne = klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    assert "WNT zapisany w okresie 2026-09" in poprawne.text
    wiersze = baza_ksiegowa.execute("SELECT rodzaj, netto_pln FROM rejestr_vat_nabycie_towarow").fetchall()
    assert [tuple(w) for w in wiersze] == [("WNT", "4300.00")]

    powtorka = klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 1


@pokrywa_mutacje("zapisz_import_ue")
def test_import_po_odmowie_zapisuje_jeden_wiersz_tym_samym_tokenem(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Odmowa (brak prawa do odliczenia) nic nie zapisuje i zwalnia token. Poprawione wysłanie z tym samym tokenem
    zapisuje dokładnie jeden wiersz importu, a powtórka tych samych danych nie dokłada drugiego."""
    csrf = zaloguj(klient, zegar)
    pola = {
        "dowod": "23PL123456789012ABC",
        "dostawca": "Shenzhen Parts Ltd",
        "data_dopuszczenia": "2026-09-05",
        "kwota": "7400",
        "stawka": "23",
        "srodek_trwaly": "nie",
    }
    odmowa = klient.post("/vat-ue/nabycie-import", data={"csrf": csrf, "token_operacji": TOKEN, **pola})
    assert "Wybierz prawo do odliczenia VAT" in odmowa.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0

    dane = {**pola, "odliczenie": "pelne"}
    poprawne = klient.post("/vat-ue/nabycie-import", data={"csrf": csrf, "token_operacji": TOKEN, **dane})
    assert "Import zapisany w okresie 2026-09" in poprawne.text
    wiersze = baza_ksiegowa.execute("SELECT rodzaj, netto_pln FROM rejestr_vat_nabycie_towarow").fetchall()
    assert [tuple(w) for w in wiersze] == [("IMP", "7400.00")]

    powtorka = klient.post("/vat-ue/nabycie-import", data={"csrf": csrf, "token_operacji": TOKEN, **dane})
    assert "nic nie zapisano drugi raz" in powtorka.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 1


@pokrywa_mutacje("zapisz_dowod_wdt_ue")
def test_dowod_po_odmowie_zapisuje_jeden_wiersz_tym_samym_tokenem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Odmowa (pusty dokument) nic nie zapisuje i zwalnia token: poprawiony dowód z tym samym tokenem wchodzi raz."""
    csrf = zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    pola = {
        "csrf": csrf,
        "token_operacji": TOKEN,
        "faktura_id": str(faktura_id),
        "rodzaj": "WDT",
        "data_otrzymania": "2026-10-20",
    }
    odmowa = klient.post("/vat-ue/dowod-wdt", data={**pola, "dokument": ""})
    assert "Podaj opis dowodu" in odmowa.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM dowod_wdt_eksportu").fetchone()[0] == 0

    poprawne = klient.post("/vat-ue/dowod-wdt", data={**pola, "dokument": "CMR 17/2026"})
    assert f"Dowód wywozu zapisany dla faktury {faktura_id}." in poprawne.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM dowod_wdt_eksportu").fetchone()[0] == 1


@pokrywa_mutacje("zapisz_stawke_krajowa_ue")
def test_stawka_po_odmowie_zapisuje_jeden_wiersz_tym_samym_tokenem(klient, konto, zegar, ustawienia, baza_ksiegowa):
    """Odmowa (brak ceny netto albo brutto) nic nie zapisuje i zwalnia token.
    Poprawiona stawka z tym samym tokenem wchodzi raz."""
    csrf = zaloguj(klient, zegar)
    faktura_id = _wdt(baza_ksiegowa, 1)
    pola = {"csrf": csrf, "token_operacji": TOKEN, "faktura_id": str(faktura_id), "stawka": "8"}
    odmowa = klient.post("/vat-ue/stawka-krajowa", data={**pola, "cena": ""})
    assert "Podaj, czy cena pozycji jest netto czy brutto" in odmowa.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 0

    poprawne = klient.post("/vat-ue/stawka-krajowa", data={**pola, "cena": "netto"})
    assert f"Stawka krajowa 8 zapisana dla faktury {faktura_id}." in poprawne.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM stawka_krajowa_pozycji").fetchone()[0] == 1


@pokrywa_mutacje("zapisz_wnt_ue")
def test_wnt_bez_daty_na_metodzie_kasowej_po_odmowie_zapisuje_jeden_wiersz_z_data(
    klient, konto, zegar, ustawienia, baza_ksiegowa
):
    """Metoda kasowa: WNT bez daty zapłaty jest odmawiany i nic nie zapisuje, a token wraca. Ponowienie tym samym tokenem
    z datą zapłaty w tym samym kwartale (30.09.2026 przy WNT z 10.09.2026) zapisuje dokładnie jeden wiersz z tą datą."""
    podatki_profil.zapisz(
        baza_ksiegowa,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="kwartalna",
        metoda_kasowa=True,
        kod_urzedu_skarbowego="1471",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    csrf = zaloguj(klient, zegar)

    odmowa = klient.post("/vat-ue/nabycie-wnt", data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt()})
    assert "Nie wpisuję tego zakupu" in odmowa.text
    assert baza_ksiegowa.execute("SELECT COUNT(*) FROM rejestr_vat_nabycie_towarow").fetchone()[0] == 0

    poprawne = klient.post(
        "/vat-ue/nabycie-wnt",
        data={"csrf": csrf, "token_operacji": TOKEN, **_pola_wnt(data_zaplaty="2026-09-30")},
    )
    assert "WNT zapisany w okresie 2026-09" in poprawne.text
    wiersze = baza_ksiegowa.execute("SELECT rodzaj, data_zaplaty FROM rejestr_vat_nabycie_towarow").fetchall()
    assert [tuple(w) for w in wiersze] == [("WNT", "2026-09-30")]
