"""Ekran „Płace — PIT-4R i PIT-11" na stronie (`web/trasy/deklaracje_place.py`).

Czynności idą przez te same adaptery co okno. Test skutku sprawdza plik na dysku
i wiersz w rejestrze złożeń (`zlozenie`), a nie tylko napis odpowiedzi. Zegar
adaptera zapisu PIT-4R jest podstawiony na datę przed końcem roku, żeby test nie
zależał od dnia uruchomienia.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import kontekst_testowy
from tests.estonski_pomocnicze import ryczalt_z_podzialem_2027
from tests.test_place_lista import PESEL_PRACOWNIK, PESEL_ZLECENIUSZ, _lista, _stopa
from tests.test_place_lista import _umowa as _umowa_placowa
from tests.test_place_pit11 import _adres_pracownika, _wyplata_60000_z_zasilkiem, zasiej_osobe_blokowana_ppk
from tests.web.mapa_pokrycia import pokrywa_mutacje
from tests.web.pomocnicze_ekranow import TOKEN, bez_nowego_tokenu, liczba_dziennika, tekst_widoczny, wiersze

URL = "/deklaracje-place"
KARTOTEKA = "/kartoteka-placowa"
PESEL = "90010100009"
PESEL_B = "44051401458"  # druga osoba w kartotece, z własnym adresem
XML_PIT4R = b'<?xml version="1.0" encoding="UTF-8"?><Deklaracja KodFormularza="PIT-4R"/>'


class _DzisiajPrzedKoncemRoku(date):
    @classmethod
    def today(cls) -> date:
        return date(2026, 12, 9)


class _DzisiajPoKoncuRoku(date):
    @classmethod
    def today(cls) -> date:
        return date(2027, 1, 15)


def _post(klient, csrf, sciezka, token=TOKEN, **pola):
    return klient.post(f"{URL}{sciezka}", data={"csrf": csrf, "token_operacji": token, **pola})


def _umowa_zlecenia_jdg(ustawienia, conn) -> tuple[int, int]:
    """Zleceniobiorca JDG: stopa i umowa zlecenia, bez listy. Zwraca numer umowy i numer osoby z kartoteki."""
    cfg = ustawienia.cfg
    kontekst = kontekst_testowy(reason="zasiew strony PIT-4R", nip=cfg.firma_nip)
    _stopa(cfg, conn, kontekst)
    umowa_id = _umowa_placowa(
        cfg, conn, kontekst, pesel=PESEL_ZLECENIUSZ, rodzaj="umowa_zlecenia", naleznosc_umowy_tekst="200,00",
    )
    osoba_id = int(conn.execute("SELECT ubezpieczony_id FROM umowa_placowa WHERE id = ?", (umowa_id,)).fetchone()[0])
    return umowa_id, osoba_id


def _zatwierdz_liste_zlecenia_2026(ustawienia, conn, umowa_id: int) -> None:
    """Zlecenie 200 zł wypłacone 20.11.2026 na zatwierdzonej liście: płatnik ma wypłatę w roku 2026."""
    cfg = ustawienia.cfg
    kontekst = kontekst_testowy(reason="zasiew strony PIT-4R", nip=cfg.firma_nip)
    lista_id = _lista(cfg, conn, kontekst, miesiac="2026-11", data_wyplaty="2026-11-20", numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id,
        brutto_tekst="200,00", godziny_tekst="4",
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id)


def _zatwierdzona_lista_zlecenia_2026(ustawienia, conn) -> None:
    """Zlecenie 200 zł wypłacone 20.11.2026 na zatwierdzonej liście: płatnik ma wypłatę w roku 2026."""
    umowa_id, _ = _umowa_zlecenia_jdg(ustawienia, conn)
    _zatwierdz_liste_zlecenia_2026(ustawienia, conn, umowa_id)


def _umowa(klient, csrf) -> None:
    odp = klient.post(
        f"{KARTOTEKA}/umowa",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "u",
            "imie": "Anna",
            "nazwisko": "Testowa",
            "pesel": PESEL,
            "rodzaj": "umowa_o_prace",
            "wymiar_etatu": "1/1",
            "odplatnosc": "tak",
            "kod_tytulu": "011000",
            "kup": "podstawowe",
            "pit2": "tak",
            "pit2_platnikow": "1",
            "wniosek_31c": "nie",
            "ppk": "nie_uczestniczy",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
        },
    )
    assert "Zapisano umowę" in odp.text, odp.text


def test_strona_bez_roku_nie_pokazuje_deklaracji(klient, konto, csrf_sesji):
    odp = klient.get(URL)

    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert "Podaj rok podatkowy" in tekst
    assert "PIT-4R za" not in tekst


def test_strona_z_rokiem_pokazuje_pit4r_i_pit11(klient, konto, csrf_sesji):
    odp = klient.get(f"{URL}?rok=2026")

    assert odp.status_code == 200
    tekst = tekst_widoczny(odp.text)
    assert "PIT-4R za 2026" in tekst
    assert "PIT-11 za 2026" in tekst
    assert "Brak osób z zatwierdzonymi wypłatami" in tekst


@pokrywa_mutacje("zapisz_pit4r")
def test_zapis_pit4r_przed_koncem_roku_to_odmowa_bez_pliku(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    # Zatwierdzona lista za 2026 jest, więc jedyną przyczyną odmowy jest koniec roku (1.01.2027).
    _zatwierdzona_lista_zlecenia_2026(ustawienia, baza_ksiegowa)
    monkeypatch.setattr(polecenia, "date", _DzisiajPrzedKoncemRoku)

    odp = _post(klient, csrf_sesji, "/pit4r/zapisz", rok="2026")

    assert "komunikat-blad" in odp.text, odp.text
    assert "się nie skończył" in tekst_widoczny(odp.text)
    assert not list(ustawienia.cfg.sciezka("biezace").rglob("PIT-4R*.xml"))
    assert wiersze(ustawienia, "SELECT count(*) FROM zlozenie") == [(0,)]
    assert liczba_dziennika(ustawienia, "pit4r_zapisany") == 0


@pokrywa_mutacje("zapisz_pit4r")
def test_zapis_pit4r_ze_strony_zostawia_plik_i_wpis_dziennika(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    _zatwierdzona_lista_zlecenia_2026(ustawienia, baza_ksiegowa)
    monkeypatch.setattr(polecenia, "date", _DzisiajPoKoncuRoku)

    odp = _post(klient, csrf_sesji, "/pit4r/zapisz", rok="2026")

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text, odp.text
    assert "Zapisano PIT-4R za 2026 r." in tekst_widoczny(odp.text)
    pliki = list(ustawienia.cfg.sciezka("biezace").glob("2026/pit4r/*-PIT-4R_2026.xml"))
    assert len(pliki) == 1
    xml = pliki[0].read_bytes()
    wpisy = wiersze(ustawienia, "SELECT dane_po FROM dziennik_zdarzen WHERE operacja = 'pit4r_zapisany'")
    assert [json.loads(w[0])["sha256"] for w in wpisy] == [hashlib.sha256(xml).hexdigest()]


@pokrywa_mutacje("odnotuj_pit4r", "odnotuj_pit4r_z_bajtow")
def test_odnotowanie_pit4r_z_wgranego_pliku_zapisuje_plik_i_wpis(
    klient, konto, csrf_sesji, ustawienia
):
    odp = klient.post(
        f"{URL}/pit4r/odnotuj",
        data={
            "csrf": csrf_sesji,
            "token_operacji": TOKEN + "o",
            "rok": "2026",
            "zlozono": "2027-01-20 10:15",
        },
        files={"plik": ("PIT-4R_2026.xml", XML_PIT4R, "application/xml")},
    )

    assert odp.status_code == 200, odp.text
    assert "Odnotowano złożenie PIT-4R za 2026" in tekst_widoczny(odp.text)
    katalog = ustawienia.cfg.sciezka("biezace") / "2026" / "pit4r"
    pliki = list(katalog.glob("*-PIT-4R_2026.xml"))
    assert len(pliki) == 1 and pliki[0].read_bytes() == XML_PIT4R
    assert wiersze(ustawienia, "SELECT rodzaj, okres, kanal, zrodlo FROM zlozenie") == [
        ("PIT-4R", "2026", "inny", "recznie")
    ]


@pokrywa_mutacje("ustaw_adres_pit11")
def test_adres_pit11_bez_miejscowosci_to_odmowa(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)

    odp = _post(
        klient,
        csrf_sesji,
        "/pit11/adres",
        pesel=PESEL,
        miejscowosc="",
        kod_pocztowy="00-950",
        kod_urzedu="0202",
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert "miejscowość" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT count(*) FROM ubezpieczony WHERE adres_miejscowosc IS NOT NULL") == [(0,)]


@pokrywa_mutacje("ustaw_adres_pit11")
def test_adres_pit11_zapisuje_adres_osoby(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)

    odp = _post(
        klient,
        csrf_sesji,
        "/pit11/adres",
        pesel=PESEL,
        miejscowosc="Warszawa",
        kod_pocztowy="00-950",
        kod_urzedu="0202",
        ulica="Testowa",
        nr_domu="1",
    )

    assert odp.status_code == 200, odp.text
    assert "Zapisano adres zamieszkania" in tekst_widoczny(odp.text)
    assert "komunikat-blad" not in odp.text
    assert wiersze(
        ustawienia,
        "SELECT adres_miejscowosc, adres_kod_pocztowy, kod_urzedu_skarbowego FROM ubezpieczony "
        "WHERE adres_miejscowosc IS NOT NULL",
    ) == [("Warszawa", "00-950", "0202")]


@pokrywa_mutacje("ustaw_adres_pit11")
def test_adres_pit11_pominiete_pole_zostaje_a_puste_czysci(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)
    _zapisz_adres_z_ulica(klient, csrf_sesji, ulica="Testowa", nr_domu="1")
    zapisany = "SELECT adres_ulica, adres_nr_domu FROM ubezpieczony WHERE adres_miejscowosc IS NOT NULL"

    # Przeglądarka wysyła wszystkie pola formularza. Adres wczytany (`pesel_wczytany`): zmienia się tylko numer domu.
    odp = _zapisz_adres_z_ulica(klient, csrf_sesji, ulica="Testowa", nr_domu="2", pesel_wczytany=PESEL)
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, zapisany) == [("Testowa", "2")]

    # Pole przyszło puste: wyczyszczone na pusto, więc ulica znika z zapisu.
    odp = _zapisz_adres_z_ulica(klient, csrf_sesji, ulica="", nr_domu="2", pesel_wczytany=PESEL)
    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, zapisany) == [(None, "2")]


def _umowa_osoby_b(ustawienia, klient, csrf) -> None:
    odp = klient.post(
        f"{KARTOTEKA}/umowa",
        data={
            "csrf": csrf,
            "token_operacji": TOKEN + "b",
            "imie": "Beata",
            "nazwisko": "Druga",
            "pesel": PESEL_B,
            "rodzaj": "umowa_o_prace",
            "wymiar_etatu": "1/1",
            "odplatnosc": "tak",
            "kod_tytulu": "011000",
            "kup": "podstawowe",
            "pit2": "tak",
            "pit2_platnikow": "1",
            "wniosek_31c": "nie",
            "ppk": "nie_uczestniczy",
            "obowiazuje_od": "2026-01-01",
            "obowiazuje_do": "",
        },
    )
    assert "Zapisano umowę" in odp.text, odp.text


def _zapisz_adres_z_ulica(klient, csrf_sesji, pesel=PESEL, **pola):
    return _post(
        klient, csrf_sesji, "/pit11/adres", pesel=pesel, miejscowosc="Warszawa", kod_pocztowy="00-950",
        kod_urzedu="0202", **pola,
    )


@pokrywa_mutacje("ustaw_adres_pit11")
def test_adres_pit11_zapis_bez_wczytania_odmawia_i_ulica_zostaje(klient, konto, csrf_sesji, ustawienia):
    """Osoba ma już adres. Zapis bez wczytania (brak ukrytego `pesel_wczytany`) z pustą ulicą to odmowa z
    kodem `place.adres`, a ulica i numer w bazie zostają."""
    _umowa(klient, csrf_sesji)
    _zapisz_adres_z_ulica(klient, csrf_sesji, ulica="Polna", nr_domu="5")
    zapisany = "SELECT adres_ulica, adres_nr_domu FROM ubezpieczony WHERE adres_miejscowosc IS NOT NULL"

    odp = _zapisz_adres_z_ulica(klient, csrf_sesji, ulica="", nr_domu="5")

    assert "Najpierw wczytaj go przyciskiem" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, zapisany) == [("Polna", "5")]


@pokrywa_mutacje("ustaw_adres_pit11")
def test_adres_pit11_wczytany_adres_zmiana_kodu_urzedu_zostawia_ulice(klient, konto, csrf_sesji, ustawienia):
    """Wczytanie po PESEL-u, zmiana samego kodu urzędu, zapis z tym samym PESEL-em w ukrytym polu: ulica i numer
    zostają, zmienia się kod urzędu."""
    _umowa(klient, csrf_sesji)
    _zapisz_adres_z_ulica(klient, csrf_sesji, ulica="Polna", nr_domu="5")
    wczytany = klient.post(f"{URL}/pit11/adres/wczytaj", data={"csrf": csrf_sesji, "rok": "2026", "dane_pesel": PESEL})
    assert 'name="pesel_wczytany" value="' + PESEL + '"' in wczytany.text

    odp = _post(
        klient, csrf_sesji, "/pit11/adres", pesel=PESEL, miejscowosc="Warszawa", kod_pocztowy="00-950",
        kod_urzedu="0202", pesel_wczytany=PESEL,
    )

    assert odp.status_code == 200, odp.text
    assert wiersze(
        ustawienia,
        "SELECT adres_ulica, adres_nr_domu, kod_urzedu_skarbowego FROM ubezpieczony WHERE adres_miejscowosc IS NOT NULL",
    ) == [("Polna", "5", "0202")]


@pokrywa_mutacje("ustaw_adres_pit11")
def test_adres_pit11_wczytany_adres_osoby_a_zapis_na_osobe_b_odmawia(klient, konto, csrf_sesji, ustawienia):
    """Wczytano adres osoby A, a w polu PESEL wpisano osobę B. Ukryte pole niesie PESEL A, więc zapis dla B to
    odmowa, a B nie dostaje ulicy A. Osoba B ma własny adres, którego nie wolno nadpisać."""
    _umowa(klient, csrf_sesji)
    _zapisz_adres_z_ulica(klient, csrf_sesji, ulica="Polna", nr_domu="5")
    _umowa_osoby_b(ustawienia, klient, csrf_sesji)
    _zapisz_adres_z_ulica(klient, csrf_sesji, pesel=PESEL_B, ulica="Lipowa", nr_domu="7")

    odp = _post(
        klient, csrf_sesji, "/pit11/adres", pesel=PESEL_B, miejscowosc="Warszawa", kod_pocztowy="00-950",
        kod_urzedu="0202", pesel_wczytany=PESEL, ulica="", nr_domu="5",
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert wiersze(
        ustawienia,
        "SELECT pesel, adres_ulica, adres_nr_domu FROM ubezpieczony WHERE adres_miejscowosc IS NOT NULL ORDER BY pesel",
    ) == [(PESEL_B, "Lipowa", "7"), (PESEL, "Polna", "5")]  # ORDER BY pesel sortuje tekstowo: 44… przed 90…


def test_adres_pit11_wczytuje_zapisany_adres_do_formularza(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)
    _post(
        klient, csrf_sesji, "/pit11/adres", pesel=PESEL, miejscowosc="Warszawa", kod_pocztowy="00-950",
        kod_urzedu="0202", ulica="Testowa", nr_domu="1",
    )

    odp = klient.post(f"{URL}/pit11/adres/wczytaj", data={"csrf": csrf_sesji, "rok": "2026", "dane_pesel": PESEL})

    assert odp.status_code == 200, odp.text
    assert 'name="ulica" value="Testowa"' in odp.text
    assert 'name="nr_domu" value="1"' in odp.text
    assert 'name="kod_urzedu" value="0202"' in odp.text
    assert f'name="pesel" value="{PESEL}"' in odp.text
    assert "komunikat-blad" not in odp.text


def test_adres_pit11_pusty_pesel_nie_czyta_adresu(klient, konto, csrf_sesji, ustawienia):
    _umowa(klient, csrf_sesji)
    _post(
        klient, csrf_sesji, "/pit11/adres", pesel=PESEL, miejscowosc="Warszawa", kod_pocztowy="00-950",
        kod_urzedu="0202", ulica="Testowa", nr_domu="1",
    )

    odp = klient.post(f"{URL}/pit11/adres/wczytaj", data={"csrf": csrf_sesji, "rok": "2026", "dane_pesel": ""})

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text
    assert 'name="ulica" value=""' in odp.text


@pokrywa_mutacje("wystaw_pit11")
def test_wystawienie_pit11_bez_zatwierdzonych_wyplat_nie_zapisuje_plikow(
    klient, konto, csrf_sesji, ustawienia
):
    odp = _post(klient, csrf_sesji, "/pit11/wystaw", rok="2026", pesel="")

    assert odp.status_code == 200, odp.text
    assert not list(ustawienia.cfg.sciezka("biezace").rglob("*.xml"))
    assert wiersze(ustawienia, "SELECT count(*) FROM informacja_pit11_wydana") == [(0,)]


@pokrywa_mutacje("wystaw_pit11")
def test_wystawienie_pit11_pokazuje_zablokowana_osobe_obok_wystawionej(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Strona wypisuje osobę zablokowaną z powodem i PESEL-em zamaskowanym, a pozostała osoba dostaje plik."""
    zasiej_osobe_blokowana_ppk(ustawienia.cfg, baza_ksiegowa, kontekst_testowy())
    baza_ksiegowa.execute(
        "INSERT INTO wniosek_pit11 (rok, ubezpieczony_id, data_wniosku) SELECT 2026, id, '2026-12-20' FROM ubezpieczony"
    )
    baza_ksiegowa.commit()

    odp = _post(klient, csrf_sesji, "/pit11/wystaw", rok="2026", pesel="")

    assert odp.status_code == 200, odp.text
    tekst = tekst_widoczny(odp.text)
    assert "Wystawiono PIT-11 za 2026 r.: 1 plik(ów)." in tekst
    assert (
        "Nie wystawiono PIT-11 dla Jan Drugi (PESEL 850202" + "•" * 5 + "): PIT-11 za 2026 r. dla tej osoby nie powstaje"
        in tekst
    )
    assert len(list((ustawienia.cfg.sciezka("biezace") / "2026" / "pit11").glob("PIT-11_2026_*.xml"))) == 1


@pokrywa_mutacje("wystaw_pit11")
def test_wystawienie_pit11_bez_nikogo_do_wystawienia_to_komunikat_bledu(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Gdy jedyna osoba z wypłatą jest zablokowana, strona pokazuje błąd, a nie wynik bez plików."""
    zasiej_osobe_blokowana_ppk(ustawienia.cfg, baza_ksiegowa, kontekst_testowy(), z_pracownikiem=False)

    odp = _post(klient, csrf_sesji, "/pit11/wystaw", rok="2026", pesel="")

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" in odp.text
    assert "żadnej osobie" in tekst_widoczny(odp.text)
    assert not list(ustawienia.cfg.sciezka("biezace").rglob("*.xml"))
    assert wiersze(ustawienia, "SELECT count(*) FROM informacja_pit11_wydana") == [(0,)]


@pokrywa_mutacje("zapisz_wniosek_pit11")
def test_wniosek_pit11_zapisuje_date_i_podaje_termin(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # Wypłata za 2026 musi istnieć, inaczej wniosek to odmowa. Termin: 14 dni od 20.11.2026 = 04.12.2026.
    _wyplata_60000_z_zasilkiem(ustawienia.cfg, baza_ksiegowa, kontekst_testowy(), kod="313")

    odp = _post(
        klient,
        csrf_sesji,
        "/pit11/wniosek",
        rok="2026",
        pesel=PESEL_PRACOWNIK,
        data_wniosku="2026-11-20",
    )

    assert odp.status_code == 200, odp.text
    assert "Informacja do 04.12.2026" in tekst_widoczny(odp.text)
    assert "komunikat-blad" not in odp.text
    assert wiersze(ustawienia, "SELECT rok, data_wniosku FROM wniosek_pit11") == [(2026, "2026-11-20")]


@pokrywa_mutacje("zapisz_wniosek_pit11")
def test_wniosek_pit11_zla_data_to_komunikat_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/pit11/wniosek",
        rok="2026",
        pesel=PESEL_PRACOWNIK,
        data_wniosku="3.03.2027",
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert "data wniosku" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT count(*) FROM wniosek_pit11") == [(0,)]


@pokrywa_mutacje("zapisz_wniosek_pit11")
def test_wniosek_pit11_po_koncu_roku_jest_przyjety_z_terminem_od_daty_wniosku(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    # Wypłata za 2026 jest. Wniosek z 8.01.2027 jest po końcu roku, ale art. 39 ust. 2 wiąże 14 dni z datą wniosku:
    # termin 22.01.2027. Odmowa po końcu roku została usunięta w 62f5b1348 (ten sam wzorzec co test_place_pit11.py).
    # Zegar 10.01.2027, żeby wniosek nie był z przyszłości.
    class _DzisiajPoWniosku(date):
        @classmethod
        def today(cls) -> date:
            return date(2027, 1, 10)

    _wyplata_60000_z_zasilkiem(ustawienia.cfg, baza_ksiegowa, kontekst_testowy(), kod="313")
    monkeypatch.setattr(uslugi_place, "date", _DzisiajPoWniosku)

    odp = _post(
        klient,
        csrf_sesji,
        "/pit11/wniosek",
        rok="2026",
        pesel=PESEL_PRACOWNIK,
        data_wniosku="2027-01-08",
    )

    assert odp.status_code == 200, odp.text
    assert "Informacja do 22.01.2027" in tekst_widoczny(odp.text)
    assert "komunikat-blad" not in odp.text
    assert wiersze(ustawienia, "SELECT rok, data_wniosku FROM wniosek_pit11") == [(2026, "2027-01-08")]


@pokrywa_mutacje("wystaw_pit11")
def test_wystawienie_pit11_bez_rodzaju_pozycji_odmawia_z_poleceniem(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    # Jedyna osoba ma pozycję bez rodzaju umowy, więc nie zostaje nikt do wystawienia: odmowa z poleceniem, bez pliku.
    _wyplata_60000_z_zasilkiem(ustawienia.cfg, baza_ksiegowa, kontekst_testowy(), kod="313")
    _adres_pracownika(ustawienia.cfg, baza_ksiegowa, kontekst_testowy())
    baza_ksiegowa.execute("UPDATE pozycja_listy_plac SET rodzaj_umowy = NULL")
    baza_ksiegowa.commit()

    odp = _post(klient, csrf_sesji, "/pit11/wystaw", rok="2026", pesel="")

    assert "place lista pozycja-rodzaj --id" in odp.text
    assert not list(ustawienia.cfg.sciezka("biezace").rglob("*.xml"))


@pokrywa_mutacje("wystaw_pit11")
def test_wystawienie_pit11_zapisuje_plik_i_wpis_rejestru(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    _wyplata_60000_z_zasilkiem(ustawienia.cfg, baza_ksiegowa, kontekst_testowy(), kod="313")
    _adres_pracownika(ustawienia.cfg, baza_ksiegowa, kontekst_testowy())
    baza_ksiegowa.execute(
        "INSERT INTO wniosek_pit11 (rok, ubezpieczony_id, data_wniosku) SELECT 2026, id, '2026-12-20' FROM ubezpieczony"
    )
    baza_ksiegowa.commit()

    odp = _post(klient, csrf_sesji, "/pit11/wystaw", rok="2026", pesel="")

    assert odp.status_code == 200, odp.text
    assert "Wystawiono PIT-11 za 2026 r.: 1 plik(ów)." in tekst_widoczny(odp.text)
    pliki = list((ustawienia.cfg.sciezka("biezace") / "2026" / "pit11").glob("PIT-11_2026_*.xml"))
    assert len(pliki) == 1
    assert wiersze(ustawienia, "SELECT count(*) FROM informacja_pit11_wydana WHERE rok = 2026") == [(1,)]

    osoba = str(wiersze(ustawienia, "SELECT ubezpieczony_id FROM informacja_pit11_wydana")[0][0])
    pobrany = _post(klient, csrf_sesji, "/pit11/pobierz", rok="2026", osoba=osoba)
    assert pobrany.status_code == 200
    assert pobrany.content == pliki[0].read_bytes()


@pokrywa_mutacje("zapisz_dywidende")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dywidenda_zapisuje_wiersz_z_podatkiem_i_terminem(klient, konto, csrf_sesji, ustawienia):
    # Uchwała 30.06.2027, wypłata 15.07.2027, 10 000 zł: PIT 1 900 zł, wpłata do 20.08.2027.
    odp = _post(
        klient,
        csrf_sesji,
        "/dywidenda/zapisz",
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2026",
        uchwala="2027-06-30",
        dzien_dywidendy="2027-07-01",
        kwota="10000",
        wyplata="2027-07-15",
    )

    assert odp.status_code == 200, odp.text
    tekst = tekst_widoczny(odp.text)
    assert "podatek 19 % 1900 zł" in tekst
    assert "wpłata do 20.08.2027" in tekst
    assert "wpis nr 1" in tekst
    assert "komunikat-blad" not in odp.text
    assert wiersze(ustawienia, "SELECT pit_grosze, termin_wplaty FROM dywidenda") == [(190000, "2027-08-20")]


@pokrywa_mutacje("zapisz_dywidende")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dywidenda_pokazuje_okres_roku_obrotowego_innego_niz_kalendarzowy(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Okres 1.07.2026 do 30.06.2027 wpisany jako rok 2026. Uchwała 1.07.2027 (dzień po końcu okresu) zapisuje
    wypłatę i strona podaje, za który okres. Ta sama usługa co okno i CLI."""
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=kontekst_testowy("okres"), nazwa="2026/2027",
        data_od=date(2026, 7, 1), data_do=date(2027, 6, 30),
    )
    baza_ksiegowa.commit()

    odp = _post(
        klient,
        csrf_sesji,
        "/dywidenda/zapisz",
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2026",
        uchwala="2027-07-01",
        dzien_dywidendy="2027-07-01",
        kwota="10000",
        wyplata="2027-07-15",
    )

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text
    assert "Rok obrotowy 2026 to okres od 01.07.2026 do 30.06.2027." in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT rok_obrotowy, pit_grosze FROM dywidenda") == [(2026, 190000)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_nazywa_rok_obrotowy_rokiem_konca_okresu(klient, konto, csrf_sesji, ustawienia):
    odp = klient.get(f"{URL}?rok=2026")

    assert odp.status_code == 200
    assert "Rok, w którym kończy się rok obrotowy" in tekst_widoczny(odp.text)


@pokrywa_mutacje("zapisz_dywidende")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dywidenda_po_odmowie_zapisuje_sie_tym_samym_tokenem(klient, konto, csrf_sesji, ustawienia):
    """Brak daty wypłaty to odmowa przed zapisem: poprawiona data z tym samym tokenem daje wiersz.
    Uchwała 30.06.2027, wypłata 15.07.2027, 10 000 zł: PIT 19 % = 1 900 zł. Bez flagi odmowy token zostaje
    zamknięty i poprawka dostaje tę samą odmowę."""
    pola = {
        "rodzaj": "dywidenda",
        "wspolnik": "Wspólnik Pierwszy",
        "rok_obrotowy": "2026",
        "uchwala": "2027-06-30",
        "dzien_dywidendy": "2027-07-01",
        "kwota": "10000",
    }
    bez_daty = _post(klient, csrf_sesji, "/dywidenda/zapisz", **pola)
    assert "komunikat-blad" in bez_daty.text, bez_daty.text
    dobra = _post(klient, csrf_sesji, "/dywidenda/zapisz", wyplata="2027-07-15", **pola)
    assert "komunikat-blad" not in dobra.text, dobra.text
    assert "podatek 19 % 1900 zł" in tekst_widoczny(dobra.text)
    assert wiersze(ustawienia, "SELECT pit_grosze FROM dywidenda") == [(190000,)]


@pokrywa_mutacje("zapisz_dywidende")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dywidenda_bez_daty_wyplaty_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/dywidenda/zapisz",
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2026",
        uchwala="2027-06-30",
        dzien_dywidendy="2027-07-01",
        kwota="10000",
        wyplata="",
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert "Brak daty wypłaty" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT count(*) FROM dywidenda") == [(0,)]


@pokrywa_mutacje("cofnij_dywidende")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_cofniecie_dywidendy_ze_strony_kasuje_wpis_i_zapisuje_dziennik(klient, konto, csrf_sesji, ustawienia):
    # Dywidenda 10 000 zł z wypłatą 15.07.2027 (PIT 1 900 zł), potem cofnięta ze strony po jej numerze.
    _post(
        klient, csrf_sesji, "/dywidenda/zapisz", rodzaj="dywidenda", wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2026", uchwala="2027-06-30", dzien_dywidendy="2027-07-01", kwota="10000", wyplata="2027-07-15",
    )
    (nr,) = wiersze(ustawienia, "SELECT id FROM dywidenda")

    odp = _post(klient, csrf_sesji, "/dywidenda/cofnij", token="token-cofnij-dywidende-0123456789", nr=str(nr[0]))

    assert odp.status_code == 200, odp.text
    assert wiersze(ustawienia, "SELECT id FROM dywidenda") == []
    assert len(wiersze(ustawienia, "SELECT id FROM dziennik_zdarzen WHERE operacja = 'wyplata_wspolnika_usuniecie'")) == 1


@pokrywa_mutacje("cofnij_dywidende")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_cofniecie_w_zlozonym_pit8ar_to_odmowa_bez_zmiany(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    # PIT-8AR za 2027 złożony: wypłata z 2027 roku nie może zniknąć ze strony, a odmowa idzie komunikatem.
    _post(
        klient, csrf_sesji, "/dywidenda/zapisz", rodzaj="dywidenda", wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2026", uchwala="2027-06-30", dzien_dywidendy="2027-07-01", kwota="10000", wyplata="2027-07-15",
    )
    zlozenia_model.zapisz(
        baza_ksiegowa, kanal="inny", rodzaj="PIT-8AR", okres="2027", zlozono="2028-01-20", status="przyjete"
    )
    baza_ksiegowa.commit()
    (nr,) = wiersze(ustawienia, "SELECT id FROM dywidenda")

    odp = _post(klient, csrf_sesji, "/dywidenda/cofnij", token="token-cofnij-dywidende-0123456789", nr=str(nr[0]))

    assert "komunikat-blad" in odp.text, odp.text
    assert "złożonego PIT-8AR za 2027" in tekst_widoczny(odp.text)
    assert len(wiersze(ustawienia, "SELECT id FROM dywidenda")) == 1


@pokrywa_mutacje("usun_wpis_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_usuniecie_wyplaty_wspolnika_zostawia_slad_i_usuwa_wiersz(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/dywidenda/zapisz",
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2026",
        uchwala="2027-06-30",
        dzien_dywidendy="2027-07-01",
        kwota="10000",
        wyplata="2027-07-15",
    )
    assert odp.status_code == 200, odp.text
    numer = wiersze(ustawienia, "SELECT id FROM dywidenda")[0][0]

    odp = _post(klient, csrf_sesji, "/wyplata/usun", tabela="dywidenda", wpis=str(numer))

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text
    # Wynik to samo potwierdzenie, więc widok przeładowuje się: lista wpisów i token formularza są nowe.
    assert odp.headers.get("HX-Refresh") == "true"
    assert wiersze(ustawienia, "SELECT count(*) FROM dywidenda") == [(0,)]
    assert wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'wyplata_wspolnika_usuniecie'") == [(1,)]


def _likwidacja_otwarta_30_09_2026(ustawienia, baza_ksiegowa) -> None:
    """Okres 2026, polityka i otwarcie likwidacji 30.09.2026, wpisane tą samą usługą co CLI."""
    kontekst = kontekst_testowy("przygotowanie likwidacji")
    uslugi_ksiegi.otworz_okres_obrotowy(
        baza_ksiegowa, kontekst=kontekst, nazwa="2026", data_od=date(2026, 1, 1), data_do=date(2026, 12, 31)
    )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        baza_ksiegowa,
        kontekst=kontekst,
        obowiazuje_od=date(2026, 1, 1),
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
    )
    uslugi_likwidacja.otworz(
        ustawienia.cfg,
        baza_ksiegowa,
        kontekst,
        data_tekst="2026-09-30",
        podstawa="uchwała 1/2026",
    )


@pokrywa_mutacje("zapisz_dywidende")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dywidenda_w_likwidacji_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    """Likwidacja otwarta 30.09.2026, wypłata 1.12.2026: odmowa z cytatem KSH art. 275 § 2 i zero wierszy."""
    _likwidacja_otwarta_30_09_2026(ustawienia, baza_ksiegowa)
    odp = _post(
        klient,
        csrf_sesji,
        "/dywidenda/zapisz",
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2025",
        uchwala="2026-09-01",
        dzien_dywidendy="2026-09-10",
        kwota="10000",
        wyplata="2026-12-01",
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert "art. 275 § 2" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT count(*) FROM dywidenda") == [(0,)]


@pokrywa_mutacje("zapisz_dywidende")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dywidenda_na_ryczalcie_z_podzialem_i_udzialem_pomniejsza_pit(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    # Podział 100 000 zł, ryczałt 10 000 zł. Wypłata 100 000 zł: PIT 19 % = 19 000 zł, pomniejszony o 90 %
    # ryczałtu (9 000 zł) daje 10 000 zł, czyli 1 000 000 groszy.
    podzial = ryczalt_z_podzialem_2027(baza_ksiegowa)
    odp = _post(
        klient,
        csrf_sesji,
        "/dywidenda/zapisz",
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2026",
        uchwala="2027-06-30",
        dzien_dywidendy="2027-07-01",
        kwota="100000",
        wyplata="2027-07-15",
        podzial=str(podzial),
        udzial="100",
    )

    assert odp.status_code == 200
    assert "komunikat-blad" not in odp.text, odp.text
    assert wiersze(
        ustawienia, "SELECT pit_grosze, pomniejszenie_grosze, podzial_id, udzial_bps FROM dywidenda"
    ) == [(1000000, 900000, podzial, 10000)]


@pokrywa_mutacje("zapisz_dywidende")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dywidenda_na_ryczalcie_bez_podzialu_to_odmowa_bez_wiersza(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    ryczalt_z_podzialem_2027(baza_ksiegowa)
    odp = _post(
        klient,
        csrf_sesji,
        "/dywidenda/zapisz",
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2026",
        uchwala="2027-06-30",
        dzien_dywidendy="2027-07-01",
        kwota="100000",
        wyplata="2027-07-15",
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert "wymaga podziału" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT count(*) FROM dywidenda") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_strona_pokazuje_podzialy_zysku_z_ryczaltu_do_wyboru(klient, konto, csrf_sesji, ustawienia, baza_ksiegowa):
    podzial = ryczalt_z_podzialem_2027(baza_ksiegowa)

    odp = klient.get(f"{URL}?rok=2027")

    assert odp.status_code == 200
    assert f"nr {podzial}, uchwała 2027-06-30, zysk 100000,00 zł" in tekst_widoczny(odp.text)


@pokrywa_mutacje("zapisz_odsetki_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odsetki_wspolnika_zapisuja_19_procent(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/odsetki/zapisz",
        wspolnik="Wspólnik Pierwszy",
        kwota="5000",
        wyplata="2027-03-10",
    )

    assert odp.status_code == 200, odp.text
    assert "podatek 19 % 950.00 zł" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT pit_grosze FROM odsetki_wspolnika") == [(95000,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odsetki_od_odbiorcy_z_certyfikatem_pokazuja_ostrzezenie_o_stawce_z_umowy(
    klient, konto, csrf_sesji, ustawienia
):
    # Certyfikat 10.01.2026 do 9.01.2027 obejmuje wypłatę 15.07.2026: stawkę z umowy ustala człowiek.
    odp_rezydencji = _post(
        klient,
        csrf_sesji,
        "/rezydencja/zapisz",
        token=TOKEN + "r",
        odbiorca="Wspólnik Pierwszy",
        osoba="fizyczna",
        kraj="DE",
        cert_data="2026-01-10",
        cert_wazny_do="2027-01-09",
    )
    assert odp_rezydencji.status_code == 200, odp_rezydencji.text

    odp = _post(
        klient,
        csrf_sesji,
        "/odsetki/zapisz",
        token=TOKEN + "o",
        wspolnik="Wspólnik Pierwszy",
        kwota="5000",
        wyplata="2026-07-15",
    )

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text, odp.text
    tekst = tekst_widoczny(odp.text)
    assert "UWAGA: Odbiorca Wspólnik Pierwszy ma certyfikat rezydencji z kraju DE" in tekst
    assert "program liczy ustawową stawkę 19 %" in tekst



@pokrywa_mutacje("zapisz_pozyczke_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_pozyczka_od_wspolnika_zapisuje_wiersz_i_komunikat_zwolnienia(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/pozyczka/zapisz",
        kierunek="od_wspolnika",
        wspolnik="Wspólnik Pierwszy",
        data="2027-03-10",
        kwota="20000",
    )

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text
    assert "zwolniona z PCC" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT kierunek, kwota_grosze FROM pozyczka_wspolnika") == [("od_wspolnika", 2000000)]


@pokrywa_mutacje("zapisz_pozyczke_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_pozyczka_dla_wspolnika_mowi_ze_placi_wspolnik(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/pozyczka/zapisz",
        kierunek="dla_wspolnika",
        wspolnik="Wspólnik Pierwszy",
        data="2027-03-10",
        kwota="50000,50",
        oprocentowana="nie",
    )

    assert odp.status_code == 200, odp.text
    assert "płaci wspólnik" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT kierunek, kwota_grosze FROM pozyczka_wspolnika") == [("dla_wspolnika", 5000050)]


@pokrywa_mutacje("zapisz_pozyczke_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_pozyczka_dla_wspolnika_oprocentowana_jest_zwolniona_przy_100_000_zl(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/pozyczka/zapisz",
        kierunek="dla_wspolnika",
        wspolnik="Wspólnik Pierwszy",
        data="2027-03-10",
        kwota="100000",
        oprocentowana="tak",
    )

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text
    assert "nie podlega PCC" in tekst_widoczny(odp.text)
    assert "płaci wspólnik" not in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT kierunek, kwota_grosze FROM pozyczka_wspolnika") == [("dla_wspolnika", 10000000)]


@pokrywa_mutacje("zapisz_pozyczke_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_pozyczka_dla_wspolnika_bez_oprocentowania_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/pozyczka/zapisz",
        kierunek="dla_wspolnika",
        wspolnik="Wspólnik Pierwszy",
        data="2027-03-10",
        kwota="50000,50",
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert "Podaj, czy pożyczka dla wspólnika jest oprocentowana" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT count(*) FROM pozyczka_wspolnika") == [(0,)]


@pokrywa_mutacje("usun_pozyczke_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_usuniecie_pozyczki_ze_strony_znika_z_listy_i_zostawia_slad(klient, konto, csrf_sesji, ustawienia):
    _post(
        klient,
        csrf_sesji,
        "/pozyczka/zapisz",
        kierunek="od_wspolnika",
        wspolnik="Wspólnik Pierwszy",
        data="2027-03-10",
        kwota="20000",
    )
    assert "nr 1: od_wspolnika, wspólnik Wspólnik Pierwszy, z 10.03.2027, 20000.00 zł" in tekst_widoczny(
        klient.get(URL).text
    )

    odp = _post(klient, csrf_sesji, "/pozyczka/usun", wpis_id="1")

    assert odp.status_code == 200, odp.text
    assert "Usunięto pożyczkę nr 1." in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT count(*) FROM pozyczka_wspolnika") == [(0,)]
    assert wiersze(ustawienia, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'pozyczka_wspolnika_usuniecie'") == [(1,)]


@pokrywa_mutacje("zapisz_pozyczke_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_pozyczka_nieznany_kierunek_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/pozyczka/zapisz",
        kierunek="kto_wie",
        wspolnik="Wspólnik Pierwszy",
        data="2027-03-10",
        kwota="20000",
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert "Nieznany kierunek" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT count(*) FROM pozyczka_wspolnika") == [(0,)]


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_spolka_widzi_sekcje_dywidendy_i_pozyczki_wspolnika(klient, konto, csrf_sesji):
    odp = klient.get(f"{URL}?rok=2026")

    assert "Dywidenda albo zaliczka" in tekst_widoczny(odp.text)


def test_jdg_nie_widzi_sekcji_wspolnika(klient, konto, csrf_sesji):
    odp = klient.get(f"{URL}?rok=2026")

    assert odp.status_code == 200
    assert "Dywidenda albo zaliczka" not in tekst_widoczny(odp.text)


_WSPOLNIK_U_JDG = [
    (
        "/dywidenda/zapisz",
        {
            "rodzaj": "dywidenda",
            "wspolnik": "Wspólnik Pierwszy",
            "rok_obrotowy": "2026",
            "uchwala": "2027-06-30",
            "dzien_dywidendy": "2027-07-01",
            "kwota": "10000",
            "wyplata": "2027-07-15",
        },
        "dywidenda",
    ),
    (
        "/odsetki/zapisz",
        {"wspolnik": "Wspólnik Pierwszy", "kwota": "5000", "wyplata": "2027-03-10"},
        "odsetki_wspolnika",
    ),
    (
        "/pozyczka/zapisz",
        {"kierunek": "od_wspolnika", "wspolnik": "Wspólnik Pierwszy", "data": "2027-03-10", "kwota": "20000"},
        "pozyczka_wspolnika",
    ),
]


@pokrywa_mutacje("zapisz_rezydencje_odbiorcy")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_rezydencja_nierezydenta_zapisuje_wiersz_i_pokazuje_ift_w_zestawieniu(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/rezydencja/zapisz",
        odbiorca="Wspólnik Pierwszy",
        osoba="fizyczna",
        kraj="DE",
        cert_data="2026-01-10",
        cert_wazny_do="2027-01-09",
    )

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text
    assert wiersze(ustawienia, "SELECT odbiorca, osoba, kraj FROM rezydencja_odbiorcy") == [
        ("Wspólnik Pierwszy", "fizyczna", "DE")
    ]
    odsetki = _post(klient, csrf_sesji, "/odsetki/zapisz", wspolnik="Wspólnik Pierwszy", kwota="10000",
                    wyplata="2026-03-10")
    assert "komunikat-blad" not in odsetki.text

    strona = klient.get(f"{URL}?rok=2026")
    assert strona.status_code == 200, strona.text
    assert "IFT-1R za 2026 r." in tekst_widoczny(strona.text)
    widoczny = tekst_widoczny(strona.text)
    assert "kwota 10000 zł" in widoczny and "podatek 1900 zł" in widoczny


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_ponowny_zapis_bez_dat_nie_kasuje_certyfikatu(klient, konto, csrf_sesji, ustawienia):
    """Ten sam odbiorca, osoba i kraj DE, drugi zapis bez dat. Certyfikat z pierwszego zapisu
    (2026-01-10 do 2027-01-09) zostaje w bazie, a komunikat podaje go wprost.
    Przed poprawką daty kasowały się do NULL, a komunikat nie wspominał o certyfikacie."""
    _post(
        klient,
        csrf_sesji,
        "/rezydencja/zapisz",
        odbiorca="Wspólnik Drugi",
        osoba="fizyczna",
        kraj="DE",
        cert_data="2026-01-10",
        cert_wazny_do="2027-01-09",
    )
    odp = _post(klient, csrf_sesji, "/rezydencja/zapisz", odbiorca="Wspólnik Drugi", osoba="fizyczna", kraj="DE")

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text
    assert wiersze(ustawienia, "SELECT cert_data, cert_wazny_do FROM rezydencja_odbiorcy") == [
        ("2026-01-10", "2027-01-09")
    ]
    assert "certyfikat od 2026-01-10 do 2027-01-09" in tekst_widoczny(odp.text)


@pokrywa_mutacje("zapisz_rezydencje_odbiorcy")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_rezydencja_odrzuca_numer_kartoteki_bez_liczby(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/rezydencja/zapisz",
        odbiorca="Wspólnik Drugi",
        osoba="fizyczna",
        kraj="DE",
        ubezpieczony="trzy",
    )

    assert "komunikat-blad" in odp.text
    assert "numer osoby z kartoteki" in odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM rezydencja_odbiorcy") == [(0,)]


@pytest.mark.parametrize("sciezka, pola, tabela", _WSPOLNIK_U_JDG)
def test_wspolnik_u_jdg_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia, sciezka, pola, tabela):
    odp = _post(klient, csrf_sesji, sciezka, **pola)

    assert "komunikat-blad" in odp.text, odp.text
    assert "dotyczą spółki z o.o." in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, f"SELECT count(*) FROM {tabela}") == [(0,)]


@pokrywa_mutacje("zapisz_rezydencje_odbiorcy")
def test_rezydencja_jdg_bez_numeru_osoby_odmawia_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _post(klient, csrf_sesji, "/rezydencja/zapisz", odbiorca="Anna Testowa", osoba="fizyczna", kraj="DE")

    assert "komunikat-blad" in odp.text, odp.text
    assert "Jednoosobowa działalność nie ma wspólników" in tekst_widoczny(odp.text)
    assert wiersze(ustawienia, "SELECT count(*) FROM rezydencja_odbiorcy") == [(0,)]


@pokrywa_mutacje("zapisz_rezydencje_odbiorcy")
def test_jdg_ustawia_rezydencje_zleceniobiorcy_i_widzi_ift1r_za_rok(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    # Rezydencja idzie przed listą: podstawa zaliczki zapisuje się przy pozycji, więc późniejsza rezydencja
    # zostawiłaby wypłatę w rozbieżnościach zamiast w IFT-1R.
    umowa_id, osoba_id = _umowa_zlecenia_jdg(ustawienia, baza_ksiegowa)
    odp = _post(
        klient,
        csrf_sesji,
        "/rezydencja/zapisz",
        odbiorca="Anna Testowa",
        osoba="fizyczna",
        kraj="DE",
        ubezpieczony=str(osoba_id),
    )

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text
    assert wiersze(ustawienia, "SELECT odbiorca, osoba, kraj, ubezpieczony_id FROM rezydencja_odbiorcy") == [
        ("Anna Testowa", "fizyczna", "DE", osoba_id)
    ]
    _zatwierdz_liste_zlecenia_2026(ustawienia, baza_ksiegowa, umowa_id)

    strona = klient.get(f"{URL}?rok=2026")

    assert strona.status_code == 200, strona.text
    widoczny = tekst_widoczny(strona.text)
    assert "Zestawienie IFT za 2026 r." in widoczny
    assert "IFT-1R za 2026 r." in widoczny
    assert "kraj DE" in widoczny
    # Dywidenda i odsetki zostają tylko dla spółki, także na stronie.
    assert "Odsetki od pożyczki wspólnika" not in widoczny


def test_jdg_lista_przed_rezydencja_pokazuje_pytanie_o_wyplate_z_umowy(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    # Scenariusz z uwagi: lista zatwierdzona bez wpisu rezydencji. Strona pokazuje zestawienie i pytanie o wypłatę.
    _zatwierdzona_lista_zlecenia_2026(ustawienia, baza_ksiegowa)

    strona = klient.get(f"{URL}?rok=2026")

    assert strona.status_code == 200, strona.text
    widoczny = tekst_widoczny(strona.text)
    assert "Zestawienie IFT za 2026 r." in widoczny
    assert "Wypłaty z umów zlecenia, dzieła albo powołania bez wpisanej rezydencji w 2026 r." in widoczny


# Wynik z wydrukiem, SHA-256 albo podatkiem nie przeładowuje widoku (inaczej ginie w odpowiedzi), a formularz
# zostaje przy tym samym tokenie, a kolejne wysłanie z innymi danymi jest nowym zapisem (skrót danych).


def test_zapis_pit4r_bez_przeladowania_daje_wydruk_i_nowy_token(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa, monkeypatch
):
    _zatwierdzona_lista_zlecenia_2026(ustawienia, baza_ksiegowa)
    monkeypatch.setattr(polecenia, "date", _DzisiajPoKoncuRoku)

    odp = _post(klient, csrf_sesji, "/pit4r/zapisz", rok="2026")

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "Zapisano PIT-4R za 2026 r." in tekst_widoczny(odp.text)
    bez_nowego_tokenu(odp.text)


def test_wystawienie_pit11_bez_przeladowania_daje_wynik_i_nowy_token(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    _wyplata_60000_z_zasilkiem(ustawienia.cfg, baza_ksiegowa, kontekst_testowy(), kod="313")
    _adres_pracownika(ustawienia.cfg, baza_ksiegowa, kontekst_testowy())
    baza_ksiegowa.execute(
        "INSERT INTO wniosek_pit11 (rok, ubezpieczony_id, data_wniosku) SELECT 2026, id, '2026-12-20' FROM ubezpieczony"
    )
    baza_ksiegowa.commit()

    odp = _post(klient, csrf_sesji, "/pit11/wystaw", rok="2026", pesel="")

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "Wystawiono PIT-11 za 2026 r.: 1 plik(ów)." in tekst_widoczny(odp.text)
    bez_nowego_tokenu(odp.text)


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_dywidenda_bez_przeladowania_pokazuje_podatek_i_nowy_token(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/dywidenda/zapisz",
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2026",
        uchwala="2027-06-30",
        dzien_dywidendy="2027-07-01",
        kwota="10000",
        wyplata="2027-07-15",
    )

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "podatek 19 % 1900 zł" in tekst_widoczny(odp.text)
    assert "wpłata do 20.08.2027" in tekst_widoczny(odp.text)
    bez_nowego_tokenu(odp.text)


@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_odsetki_bez_przeladowania_pokazuja_podatek_i_nowy_token(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/odsetki/zapisz",
        wspolnik="Wspólnik Pierwszy",
        kwota="5000",
        wyplata="2027-03-10",
    )

    assert odp.status_code == 200, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "podatek 19 % 950.00 zł" in tekst_widoczny(odp.text)
    bez_nowego_tokenu(odp.text)


@pokrywa_mutacje("zapisz_pozyczke_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_pozyczka_od_wspolnika_przechodzi_bez_pola_oprocentowana(klient, konto, csrf_sesji, ustawienia):
    # Pytanie o oprocentowanie dotyczy tylko pożyczki dla wspólnika, więc od wspólnika formularz przechodzi bez niego.
    odp = _post(
        klient,
        csrf_sesji,
        "/pozyczka/zapisz",
        kierunek="od_wspolnika",
        wspolnik="Wspólnik Pierwszy",
        data="2027-03-10",
        kwota="20000",
    )

    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text, odp.text
    assert "HX-Refresh" not in odp.headers
    assert "zwolniona z PCC" in tekst_widoczny(odp.text)
    bez_nowego_tokenu(odp.text)
    assert wiersze(ustawienia, "SELECT kierunek, kwota_grosze FROM pozyczka_wspolnika") == [("od_wspolnika", 2000000)]


@pokrywa_mutacje("zapisz_dywidende")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_poprawiony_formularz_dywidendy_po_odmowie_zapisuje_bez_starej_odmowy(
    klient, konto, csrf_sesji, ustawienia, baza_ksiegowa
):
    """Odmowa „wymaga podziału” nie zamyka tokenu: ten sam token z podziałem i udziałem zapisuje wypłatę.
    Bez `odmowa_zwalnia_token` druga odpowiedź byłaby tą samą odmową i zero wierszy. Liczby: 100 000 zł, PIT 19 000 zł
    minus 90 % z ryczałtu 9 000 zł = 10 000 zł, czyli 1 000 000 groszy."""
    podzial = ryczalt_z_podzialem_2027(baza_ksiegowa)
    pola = dict(
        rodzaj="dywidenda",
        wspolnik="Wspólnik Pierwszy",
        rok_obrotowy="2026",
        uchwala="2027-06-30",
        dzien_dywidendy="2027-07-01",
        kwota="100000",
        wyplata="2027-07-15",
    )
    odp = _post(klient, csrf_sesji, "/dywidenda/zapisz", **pola)
    assert "wymaga podziału" in tekst_widoczny(odp.text)

    odp = _post(klient, csrf_sesji, "/dywidenda/zapisz", **pola, podzial=str(podzial), udzial="100")

    assert "komunikat-blad" not in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT pit_grosze, podzial_id FROM dywidenda") == [(1000000, podzial)]


@pokrywa_mutacje("zapisz_odsetki_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_druga_wyplata_odsetek_na_stronie_wymaga_potwierdzenia_i_idzie_z_tym_samym_formularzem(
    klient, konto, csrf_sesji, ustawienia
):
    """Odsetki 5 000 zł, wypłata 10.03.2027, PIT 950 zł. Ten sam wpis bez potwierdzenia to odmowa z tokenem zwolnionym,
    więc poprawiony formularz z tym samym wysłaniem i polem „tak” zapisuje drugą, odrębną wypłatę."""
    pola = dict(wspolnik="Wspólnik Pierwszy", kwota="5000", wyplata="2027-03-10")
    odp = _post(klient, csrf_sesji, "/odsetki/zapisz", token=TOKEN, **pola)
    assert odp.status_code == 200, odp.text
    assert "komunikat-blad" not in odp.text, odp.text

    odp = _post(klient, csrf_sesji, "/odsetki/zapisz", token=f"{TOKEN}-2", **pola)
    assert "komunikat-blad" in odp.text
    assert "już jest w rejestrze" in tekst_widoczny(odp.text)

    odp = _post(klient, csrf_sesji, "/odsetki/zapisz", token=f"{TOKEN}-2", druga_wyplata="tak", **pola)

    assert "komunikat-blad" not in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT pit_grosze FROM odsetki_wspolnika ORDER BY id") == [(95000,), (95000,)]


@pokrywa_mutacje("zapisz_odsetki_wspolnika")
@pytest.mark.parametrize("forma_prawna", ["sp_zoo"])
def test_druga_wyplata_odsetek_pole_z_innym_napisem_to_odmowa_bez_wiersza(klient, konto, csrf_sesji, ustawienia):
    odp = _post(
        klient,
        csrf_sesji,
        "/odsetki/zapisz",
        wspolnik="Wspólnik Pierwszy",
        kwota="5000",
        wyplata="2027-03-10",
        druga_wyplata="chyba",
    )

    assert "komunikat-blad" in odp.text, odp.text
    assert wiersze(ustawienia, "SELECT count(*) FROM odsetki_wspolnika") == [(0,)]
