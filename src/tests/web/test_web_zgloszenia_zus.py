"""Zgłoszenia ZUS w KEDU 5.7 na stronie (ekran „Osoby i umowy”, sekcja „Zgłoszenia ZUS”).

`POST /kartoteka-placowa/zgloszenie-zus` woła ten sam adapter co okno (`zapisz_zgloszenie_zus`), a przez niego usługę
`zgloszenie_zus`, którą wołają też CLI `zus zgloszenie`, `zus wyrejestrowanie`, `zus zgloszenie-wspolnika`. Plik leży w `dane/eksport/`; wydruk pokazuje SHA-256 bez PESEL-u i nazwiska. Każdy zapisany
plik ma wpis `zgloszenie_zus_zapisane` w dzienniku. `POST /kartoteka-placowa/zgloszenie-zus/pobierz` oddaje plik
zapisany na nowo; inny SHA-256 niż na wydruku to 409. PESEL płatnika jest zmyślony (dane testowe ZUS).

Forma prawna: ZUA właściciela tylko w JDG, ZUA pracownika z umowy w obu formach. ZPA nie ma w programie.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from tests.dane_zgloszenia import SQL_DANE_OSOBY
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import liczba_dziennika
from tests.web.pomocnicze_miesiaca import TOKEN, tekst_strony, uruchom_cli
from tests.web.test_web_kartoteka_placowa import PESEL, _id_umowy, _umowa

PESEL_TESTOWY = "44051401458"
TOKEN_2 = "c" * 32
URL = "/kartoteka-placowa"
URL_ZGLOSZENIA = "/kartoteka-placowa/zgloszenie-zus"


@pytest.fixture(autouse=True)
def _data_urodzenia_z_peselu(podmiot_web: Path, forma_prawna: str) -> None:
    """Data urodzenia zgodna z PESEL-em testowym właściciela JDG (generator sprawdza je razem).
    Spółka nie ma właściciela w configu, więc jej config nie ma tej linii."""
    import re

    if forma_prawna != "jdg":
        return
    tekst = podmiot_web.read_bytes().decode("utf-8")
    tekst, ile = re.subn(r'(?m)^data_urodzenia = "[^"]*"', 'data_urodzenia = "1944-05-14"', tekst)
    assert ile == 1
    podmiot_web.write_bytes(tekst.encode("utf-8"))


def _platnik(conn, *, zakres: tuple[str, ...] = ("zdrowotne",)) -> None:
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Platnikowy", pesel=PESEL_TESTOWY, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu="05 10 00",
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        zakres_skladek=zakres,
        podstawa_deklarowana=None,
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn,
        ubezpieczony_id=uid,
        miesiac_od="2026-07",
        miesiac_do=None,
        kwota=Decimal("5000.00"),
    )
    conn.commit()


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(sciezka, data={"csrf": csrf, "token_operacji": token, **pola})


def _bez_danych_osobowych(tekst: str) -> None:
    assert PESEL_TESTOWY not in tekst and "Platnikowy" not in tekst


@pokrywa_mutacje("zapisz_zgloszenie_zus")
def test_zua_wlasciciela_na_stronie_pokazuje_plik_sha256_i_wydruk_jak_w_cli(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, podmiot_web, capsys
):
    # Właściciel ze składkami społecznymi zgłasza się ZUA; sama zdrowotna dałaby ZZA.
    _platnik(baza_ksiegowa, zakres=("emerytalne", "rentowe", "wypadkowe", "zdrowotne"))
    baza_ksiegowa.execute(SQL_DANE_OSOBY)
    baza_ksiegowa.commit()

    odp = _post(klient, csrf_sesji, URL_ZGLOSZENIA, rodzaj="ZUA", osoba="wlasciciel")

    assert odp.status_code == 200, odp.text
    plik = ustawienia.cfg.sciezka("eksport") / "ZUA-wlasciciel-2026-07-14-051000.xml"
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    tekst = tekst_strony(odp)
    assert sha in tekst and str(plik) in tekst
    assert "Plik zapisany i zwalidowany schematem XSD KEDU 5.7" in tekst
    assert "kod tytułu 05 10 00" in tekst and "termin zgłoszenia: 2026-07-21" in tekst
    _bez_danych_osobowych(odp.text)
    assert liczba_dziennika(ustawienia, "zgloszenie_zus_zapisane") == 1

    # Ten sam plik co w wierszu poleceń.
    plik.unlink()
    kod, wyjscie = uruchom_cli(podmiot_web, capsys, "zus", "zgloszenie", "--rodzaj", "ZUA")
    assert kod == 0, wyjscie
    assert hashlib.sha256(plik.read_bytes()).hexdigest() == sha


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_zua_pracownika_z_umowy_zapisuje_plik_i_wpis_w_obu_formach(
    klient, csrf_sesji, ustawienia, baza_ksiegowa, forma_prawna
):
    _umowa(klient, csrf_sesji)
    baza_ksiegowa.execute(SQL_DANE_OSOBY)
    baza_ksiegowa.commit()
    umowa = _id_umowy(ustawienia)

    odp = _post(klient, csrf_sesji, URL_ZGLOSZENIA, rodzaj="ZUA", osoba=str(umowa))

    assert odp.status_code == 200, odp.text
    plik = ustawienia.cfg.sciezka("eksport") / f"ZUA-umowa-{umowa}-2026-01-01-011000.xml"
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    tekst = tekst_strony(odp)
    assert sha in tekst and "kod tytułu 01 10 00" in tekst
    assert PESEL not in odp.text and "Testowa" not in tekst
    assert liczba_dziennika(ustawienia, "zgloszenie_zus_zapisane") == 1


def test_zpa_w_spolce_odmawia_z_nip8_bez_pliku_i_wpisu(klient, csrf_sesji, ustawienia):
    odp = _post(
        klient, csrf_sesji, URL_ZGLOSZENIA,
        rodzaj="ZPA", data_wpisu="2027-03-01", organ="Sąd Rejonowy", data_skladek="2027-03-01",
    )

    assert odp.status_code == 409
    assert "NIP-8" in tekst_strony(odp)
    assert not any(ustawienia.cfg.sciezka("eksport").glob("ZPA-*"))
    assert liczba_dziennika(ustawienia, "zgloszenie_zus_zapisane") == 0


def test_pobranie_oddaje_plik_i_odmawia_przy_innym_sha256(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _platnik(baza_ksiegowa, zakres=("emerytalne", "rentowe", "wypadkowe", "zdrowotne"))
    baza_ksiegowa.execute(SQL_DANE_OSOBY)
    baza_ksiegowa.commit()
    assert _post(klient, csrf_sesji, URL_ZGLOSZENIA, rodzaj="ZUA", osoba="wlasciciel").status_code == 200
    plik = ustawienia.cfg.sciezka("eksport") / "ZUA-wlasciciel-2026-07-14-051000.xml"
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()

    odp = _post(
        klient, csrf_sesji, f"{URL_ZGLOSZENIA}/pobierz",
        token=TOKEN_2, rodzaj="ZUA", osoba="wlasciciel", sha256=sha,
    )
    assert odp.status_code == 200
    assert "attachment" in odp.headers["content-disposition"]
    assert "ZUA-wlasciciel-2026-07-14-051000.xml" in odp.headers["content-disposition"]
    assert odp.content == plik.read_bytes()

    inny = _post(
        klient, csrf_sesji, f"{URL_ZGLOSZENIA}/pobierz",
        token=TOKEN, rodzaj="ZUA", osoba="wlasciciel", sha256="0" * 64,
    )
    assert inny.status_code == 409
    assert "inny SHA-256" in tekst_strony(inny) and sha in tekst_strony(inny)
    assert inny.headers["content-type"].startswith("text/html")


def test_zwua_bez_daty_konca_tytulu_to_409_bez_pliku(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    _platnik(baza_ksiegowa)

    odp = _post(klient, csrf_sesji, URL_ZGLOSZENIA, rodzaj="ZWUA", osoba="wlasciciel", kod_przyczyny="100")

    assert odp.status_code == 409
    tekst = tekst_strony(odp)
    assert "Zgłoszenie nie powstało" in tekst and "nie ma daty końca" in tekst
    assert "Pobierz plik KEDU" not in tekst
    assert not any(ustawienia.cfg.sciezka("eksport").glob("ZWUA-*"))
    assert liczba_dziennika(ustawienia, "zgloszenie_zus_zapisane") == 0


@pytest.mark.parametrize("forma_prawna", ["jdg", "sp_zoo"])
def test_formularz_zgloszen_jest_na_ekranie_osoby_i_umowy_bez_zpa(klient, csrf_sesji, forma_prawna):
    odp = klient.get(URL)

    assert odp.status_code == 200
    assert f'action="{URL_ZGLOSZENIA}"' in odp.text
    assert 'name="rodzaj"' in odp.text and 'name="kod_przyczyny"' in odp.text
    assert 'value="ZPA"' not in odp.text
    assert 'name="data_wpisu"' not in odp.text
    assert "ZPA (zgłoszenie płatnika spółki)" not in odp.text


def test_lista_przyczyn_wyrejestrowania_pokazuje_znaczenie_kodu(klient, csrf_sesji):
    """Kod 500 to zgon, a 100 to ustanie tytułu: opcja niesie znaczenie, żeby nikt nie wysłał zgonu zamiast
    ustania tytułu. Przed poprawką opcja miała tylko numer („kod 500”), więc te napisy nie istniały."""
    odp = klient.get(URL)

    assert odp.status_code == 200
    assert '<option value="500">kod 500: zgon</option>' in odp.text
    assert '<option value="100">kod 100: ustanie tytułu</option>' in odp.text


def test_podatki_nie_maja_juz_formularza_zgloszen(klient, csrf_sesji):
    """Jedna droga do zgłoszenia ZUS: ekran Podatki nie pokazuje formularza z dawnego adresu."""
    assert 'action="/podatki/zgloszenie-zus"' not in klient.get("/podatki?karta=skladka").text


def test_zwua_bez_kodu_przyczyny_to_odmowa_a_program_nie_wybiera_kodu(klient, csrf_sesji, ustawienia, baza_ksiegowa):
    """Przyczynę wyrejestrowania wybiera człowiek: pusty wybór to odmowa z wykazu, nie domyślny kod."""
    _platnik(baza_ksiegowa)
    baza_ksiegowa.execute("UPDATE okres_ubezpieczenia SET obowiazuje_do = '2026-12-31'")
    baza_ksiegowa.commit()

    odp = _post(klient, csrf_sesji, URL_ZGLOSZENIA, rodzaj="ZWUA", osoba="wlasciciel", kod_przyczyny="")

    assert odp.status_code == 409
    assert "nie jest w wykazie z załącznika nr 24" in tekst_strony(odp)
    assert not any(ustawienia.cfg.sciezka("eksport").glob("ZWUA-*"))
