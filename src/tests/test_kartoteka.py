"""Kartoteka: pozycje faktur, kontrahent zapisany ręcznie, szablony
faktur cyklicznych, plany do zatwierdzenia (`plan_faktury`) i ścieżka
`faktury wystaw-z-planu`.

Nic w tym module nie wystawia samo. Pozycja i szablon to
tylko dane; `podobna` i `cykliczne uruchom` kończą się WIERSZEM
`plan_faktury` w stanie `czeka` — bez numeru i bez wiersza w
`faktura_sprzedazy`; wysyłka biegnie wyłącznie przez adapter
`klienci.polecenia.wystaw_fakture_z_planu`, czyli tę samą ścieżkę
formularza co `faktury wystaw`, i tylko raz na plan (stan `wystawiona`
blokuje powtórne polecenie — nigdy druga taka sama faktura).

Testy pilnują między innymi: odmowy nieaktywnej pozycji, odczytu
istniejących planów przy cyklicznych, braku numeru przy planie, liczby dni
terminu płatności, odmowy daty wstecznej, statusu VAT kontrahenta, dnia
szablonu 1-28, netto i VAT w sumach oraz zamkniętego miesiąca przychodu.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from cryptography.hazmat.primitives.asymmetric import ec

from eliczydlo.__main__ import main
from eliczydlo.bledy import FakturyError, KsiegiError, NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.sekrety import CertyfikatOffline
from eliczydlo.faktury import kartoteka as fak_kartoteka
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PodmiotTrzeci, PozycjaFaktury
from eliczydlo.uslugi import kartoteka as uslugi_kartoteka
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import (
    NIP_TESTOWY,
    kontekst_testowy,
    oznacz_podmiot,
    wstaw_rachunek_wlasny_domyslny,
)
from tests.test_cli_ksef_rozstrzyganie import _KSEF_NUMBER, _mock_metadanych
from tests.test_uslugi_ksiegi_dokumenty import spolka

NIP_NABYWCY = "5250001009"
IBAN_WLASNY = "PL61109010140000071219812874"


def _cfg(tmp_path: Path, **sekcje) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        "sciezki": {
            "baza_danych": "dane/eliczydlo.db",
            "eksport": "dane/eksport",
            "biezace": "20_BIEZACE",
        },
    }
    dane.update(sekcje)
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _wiersz(nazwa: str = "Najem biura", cena: str = "3000.00", stawka: str = "zw") -> dict:
    return {
        "nazwa": nazwa,
        "ilosc": "1",
        "jm": "mies",
        "cena_netto": cena,
        "stawka_vat": stawka,
        "zalacznik_15": False,
        "towar_zal15": None,
    }


def _szablon(conn, **nadpisania):
    parametry = dict(
        nazwa="Najem biura",
        nabywca_nip=NIP_NABYWCY,
        nabywca_nazwa="Najemca Sp. z o.o.",
        nabywca_adres_l1="ul. Najemcy 2",
        nabywca_adres_l2="00-002 Warszawa",
        tryb_vat="zwolniony_113",
        miejsce_wystawienia="Warszawa",
        sprzedawca_adres_l1="ul. Własna 1",
        sprzedawca_adres_l2="00-001 Warszawa",
        termin_platnosci_dni=7,
        pozycje=(_wiersz(),),
        co_ile_miesiecy=1,
        dzien_wystawienia=5,
        od=date(2026, 1, 5),
        # Odpowiedzi na JST i GV są wymagane: „nie” bez podmiotu to odpowiedź, a brak odpowiedzi to odmowa.
        jst=False,
        jst_nip=None,
        jst_nazwa=None,
        gv=False,
        gv_nip=None,
        gv_nazwa=None,
        # Znaczniki usługi nie mają wartości domyślnych w usłudze, więc test podaje je wprost.
        tp=False,
        usluga_budowlana=False,
        usluga_art19a_5pkt4=False,
        usluga_okresowa=False,
    )
    parametry.update(nadpisania)
    return uslugi_kartoteka.dodaj_szablon(conn, kontekst=kontekst_testowy("szablon"), **parametry)


# ---------------------------------------------------------------------
# Pozycje kartoteki
# ---------------------------------------------------------------------


def test_pozycja_dodana_z_dziennikiem_a_lista_od_najnowszych(conn):
    uslugi_kartoteka.dodaj_pozycje(
        conn, nazwa="Hosting", jm="mies", cena_netto="50.00", stawka_vat="23",
        zalacznik_15=False, kontekst=kontekst_testowy("dodaj"),
    )
    stara = uslugi_kartoteka.dodaj_pozycje(
        conn, nazwa="Szkolenie", jm="godz", cena_netto="200,00", stawka_vat="23",
        zalacznik_15=False, kontekst=kontekst_testowy("dodaj"),
    )

    pozycje = uslugi_kartoteka.lista_pozycji(conn)

    assert [p.id for p in pozycje] == [stara, 1]
    assert pozycje[0].nazwa == "Szkolenie" and pozycje[0].cena_netto == Decimal("200.00")
    wpisy = conn.execute(
        "SELECT operacja, encja FROM dziennik_zdarzen ORDER BY id"
    ).fetchall()
    assert wpisy[0][0] == "pozycja_kartoteki_dodana" and wpisy[0][1] == "pozycja_kartoteki"


@pytest.mark.parametrize(
    "pole, wartosc, komunikat",
    [
        ("nazwa", "  ", "nazwa"),
        ("jm", "", "jednostka miary"),
        ("cena_netto", "nie jest kwotą", "cena netto"),
        ("stawka_vat", "33", "Nieobsługiwana stawka"),
    ],
)
def test_pozycja_odmowa_dla_zlych_danych_bez_zapisu(conn, pole, wartosc, komunikat):
    dane = dict(
        nazwa="Hosting", jm="mies", cena_netto="50.00", stawka_vat="23", zalacznik_15=False
    )
    dane[pole] = wartosc

    with pytest.raises(ValueError, match=komunikat):
        uslugi_kartoteka.dodaj_pozycje(
            conn, kontekst=kontekst_testowy("dodaj"), **dane
        )
    assert uslugi_kartoteka.lista_pozycji(conn) == ()


def test_cena_i_stan_pozycji_z_dziennikiem_i_odmowy(conn):
    pozycja_id = uslugi_kartoteka.dodaj_pozycje(
        conn, nazwa="Hosting", jm="mies", cena_netto="50.00", stawka_vat="23",
        zalacznik_15=False, kontekst=kontekst_testowy("dodaj"),
    )
    kontekst = kontekst_testowy("cena")

    nowa = uslugi_kartoteka.ustaw_cene(conn, pozycja_id, "65,50", kontekst=kontekst)
    assert nowa.cena_netto == Decimal("65.50")
    wpis = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'pozycja_kartoteki_cena'"
    ).fetchone()
    assert json.loads(wpis[0]) == {"cena_netto": "50.00"}
    assert json.loads(wpis[1]) == {"cena_netto": "65.50"}

    with pytest.raises(FakturyError, match="Nie ma pozycji nr 999"):
        uslugi_kartoteka.ustaw_cene(conn, 999, "70.00", kontekst=kontekst)

    wycofana = uslugi_kartoteka.zmien_stan_pozycji(
        conn, pozycja_id, aktywna=False, kontekst=kontekst
    )
    assert wycofana.aktywna is False
    with pytest.raises(FakturyError, match="już nieaktywna"):
        uslugi_kartoteka.zmien_stan_pozycji(conn, pozycja_id, aktywna=False, kontekst=kontekst)
    przywrocona = uslugi_kartoteka.zmien_stan_pozycji(
        conn, pozycja_id, aktywna=True, kontekst=kontekst
    )
    assert przywrocona.aktywna is True


def test_uzywcie_pozycji_z_kartoteki_to_migawka_ceny(conn):
    pozycja_id = uslugi_kartoteka.dodaj_pozycje(
        conn, nazwa="Hosting", jm="mies", cena_netto="50.00", stawka_vat="23",
        zalacznik_15=False, kontekst=kontekst_testowy("dodaj"),
    )

    wiersz = fak_kartoteka.wiersz_pozycji_z_kartoteki(conn, pozycja_id, "3")

    # Cena idzie w formacie formularza z przecinkiem: str(Decimal("50.00")) = "50.00", po zamianie kropki na przecinek "50,00".
    assert wiersz == {
        "nazwa": "Hosting", "ilosc": "3", "jm": "mies",
        "cena_netto": "50,00", "stawka_vat": "23", "zalacznik_15": False, "towar_zal15": None,
    }
    # Nowe odczytanie bierze cenę z kartoteki. Migawkę w szablonie i w planie sprawdza
    # `test_szablon_z_kartoteki_wozi_cene_z_chwili_zapisu`.
    uslugi_kartoteka.ustaw_cene(conn, pozycja_id, "99.00", kontekst=kontekst_testowy("cena"))
    # 99.00 zapisane jako 99,00 (przecinek, jak w formularzu): str(Decimal("99.00")) = "99.00" -> "99,00".
    assert fak_kartoteka.wiersz_pozycji_z_kartoteki(conn, pozycja_id, "3")["cena_netto"] == "99,00"

    uslugi_kartoteka.zmien_stan_pozycji(
        conn, pozycja_id, aktywna=False, kontekst=kontekst_testowy("stan")
    )
    # M1: nieaktywna definicja to ODMOWA użycia, nie cisza.
    with pytest.raises(ValueError, match="nieaktywna"):
        fak_kartoteka.wiersz_pozycji_z_kartoteki(conn, pozycja_id, "3")
    with pytest.raises(ValueError, match="Nie ma pozycji nr 77"):
        fak_kartoteka.wiersz_pozycji_z_kartoteki(conn, 77, "3")
    # Po przywróceniu do użycia kolejna odmowa to już ZŁA ILOŚĆ, nie stan.
    uslugi_kartoteka.zmien_stan_pozycji(
        conn, pozycja_id, aktywna=True, kontekst=kontekst_testowy("stan")
    )
    with pytest.raises(ValueError, match="nie jest poprawną kwotą"):
        fak_kartoteka.wiersz_pozycji_z_kartoteki(conn, pozycja_id, "dużo")


# ---------------------------------------------------------------------
# Szablony cykliczne
# ---------------------------------------------------------------------


@pytest.mark.parametrize("dzien", [29, 30, 31])
def test_szablon_odmawia_dnia_29_31_i_rozjazdu_z_data_pierwszego_terminu(conn, dzien):
    with pytest.raises(ValueError, match="1 do 28"):
        _szablon(conn, dzien_wystawienia=dzien, od=date(2026, 1, 29))
    with pytest.raises(ValueError, match="pierwszym terminem"):
        _szablon(conn, dzien_wystawienia=5, od=date(2026, 1, 7))


def test_szablon_odmawia_zlego_trybu_cyklu_terminu_i_gtu(conn):
    with pytest.raises(ValueError, match="Tryb VAT"):
        _szablon(conn, tryb_vat="22")
    with pytest.raises(ValueError, match="liczbą miesięcy"):
        _szablon(conn, co_ile_miesiecy=0)
    with pytest.raises(ValueError, match="liczbą dni"):
        _szablon(conn, termin_platnosci_dni=-3)
    with pytest.raises(ValueError, match="GTU"):
        _szablon(conn, gtu="01,99")


def test_szablon_regula_okresu_bez_uslugi_okresowej_to_odmowa_z_obiema_podstawami(conn):
    with pytest.raises(ValueError, match="art. 19a ust. 3 i 4 albo ust. 5 pkt 4"):
        _szablon(conn, okres_regula="miesiac_sprzedazy")


def test_szablon_gtu_normalizuje_kody_a_tp_i_budowlana_ida_do_szablonu(conn):
    sz_id = _szablon(conn, gtu="12,01", tp=True, usluga_budowlana=True)
    szablon = fak_kartoteka.szablon_po_id(conn, sz_id)
    assert szablon is not None
    assert szablon.gtu == "01,12"
    assert szablon.tp is True and szablon.usluga_budowlana is True


def test_szablon_pozycje_wymagaja_ksztaltu_formularza(conn):
    wiersz = _wiersz()
    wiersz["kolor"] = "zielony"
    with pytest.raises(ValueError, match="nieznane pola"):
        _szablon(conn, pozycje=(wiersz,))
    with pytest.raises(ValueError, match="nie jest szablonem"):
        _szablon(conn, pozycje=())
    with pytest.raises(ValueError, match="nie jest poprawną kwotą"):
        _szablon(conn, pozycje=(_wiersz(cena="dużo"),))
    sz_id = _szablon(conn, pozycje=(_wiersz(), _wiersz(nazwa="Media", cena="150,00")))
    szablon = fak_kartoteka.szablon_po_id(conn, sz_id)
    assert szablon is not None
    assert [w["cena_netto"] for w in szablon.pozycje] == ["3000.00", "150,00"]


@pytest.mark.parametrize("stawka", ["0 WDT", "0 EX", "np I", "np II"])
def test_szablon_odmawia_wszystkich_stawek_zagranicznych(conn, stawka):
    """Plan z szablonu idzie zawsze do nabywcy z Polski (NIP), a stawka zagraniczna wymaga nabywcy spoza kraju,
    więc każdy taki plan odmówiłby przy zatwierdzeniu. Odmowa przy zapisie szablonu, bez zapisu. Bez poprawki
    szablon z `0 EX` albo `np II` przechodzi i zapisuje się."""
    with pytest.raises(ValueError, match="Pozycja 2 szablonu: stawka"):
        _szablon(conn, pozycje=(_wiersz(), _wiersz(nazwa="Eksport", stawka=stawka)))
    assert conn.execute("SELECT count(*) FROM szablon_cykliczny").fetchone()[0] == 0


@pytest.mark.parametrize("ilosc", ["0", "-1", "-0,5"])
def test_szablon_odmawia_ilosci_zero_i_ujemnej_z_numerem_pozycji(conn, ilosc):
    """Ilość 0 albo ujemna to odmowa usługi z numerem wiersza; szablon nie trafia do bazy."""
    z_bledna_ilascia = {**_wiersz(nazwa="Media", cena="150,00"), "ilosc": ilosc}
    with pytest.raises(ValueError, match="Pozycja 2 szablonu: Ilość pozycji musi być dodatnia"):
        _szablon(conn, pozycje=(_wiersz(), z_bledna_ilascia))
    assert conn.execute("SELECT count(*) FROM szablon_cykliczny").fetchone()[0] == 0


def test_szablon_przyjmuje_ilosc_ulamkowa_dodatnia(conn):
    sz_id = _szablon(conn, pozycje=({**_wiersz(), "ilosc": "0,5"},))
    szablon = fak_kartoteka.szablon_po_id(conn, sz_id)
    assert szablon is not None
    assert [w["ilosc"] for w in szablon.pozycje] == ["0,5"]


def test_terminy_szablonu_krok_miesieczny_i_granica_do_dnia(conn):
    sz_id = _szablon(conn, co_ile_miesiecy=3)
    szablon = fak_kartoteka.szablon_po_id(conn, sz_id)
    assert szablon is not None

    assert fak_kartoteka.terminy_szablonu(szablon, date(2026, 6, 30)) == (
        date(2026, 1, 5), date(2026, 4, 5),
    )
    # Granica do_dnia jest włączająca.
    assert fak_kartoteka.terminy_szablonu(szablon, date(2026, 4, 5))[-1] == date(2026, 4, 5)


# ---------------------------------------------------------------------
# Plany cykliczne: przygotowanie i brzeg UNIQUE
# ---------------------------------------------------------------------


def test_przygotowanie_planow_wiersze_stan_i_powtorne_uruchomienie(conn):
    sz_id = _szablon(conn, termin_platnosci_dni=7)

    wyniki = uslugi_kartoteka.przygotuj_plany_cykliczne(
        conn, do_dnia=date(2026, 3, 31), kontekst=kontekst_testowy("uruchom")
    )

    assert [(w.szablon_id, w.plany) for w in wyniki] == [
        (
            sz_id,
            (
                (date(2026, 1, 5), 1),
                (date(2026, 2, 5), 2),
                (date(2026, 3, 5), 3),
            ),
        )
    ]
    plan = fak_kartoteka.plan_po_id(conn, 1)
    assert plan is not None
    assert plan.zrodlo == "cykliczna" and plan.status == "czeka"
    assert plan.numer is None and plan.faktura_id is None
    assert plan.pola["data_wystawienia"] == "2026-01-05"
    assert plan.pola["data_sprzedazy"] == "2026-01-05"
    assert plan.pola["tryb_vat"] == "zwolniony_113"
    assert plan.termin_platnosci_dni == 7
    assert plan.pozycje == (_wiersz(),)
    wpisy = conn.execute(
        "SELECT operacja FROM dziennik_zdarzen WHERE operacja = 'plan_faktury_wstawiony'"
    ).fetchall()
    assert len(wpisy) == 3

    # M2: powtórne uruchomienie NIE przygotowuje tych samych terminów
    # drugi raz — brzegiem jest tabela planów (`UNIQUE szablon_id+termin`).
    assert uslugi_kartoteka.przygotuj_plany_cykliczne(
        conn, do_dnia=date(2026, 3, 31), kontekst=kontekst_testowy("uruchom")
    ) == ()
    nastepny = uslugi_kartoteka.przygotuj_plany_cykliczne(
        conn, do_dnia=date(2026, 4, 5), kontekst=kontekst_testowy("uruchom")
    )
    assert [w.plany for w in nastepny] == [((date(2026, 4, 5), 4),)]

    # Plan w stanie `porzucona` na dany termin JEST brzegiem: porzucenie
    # nie przywraca terminu do przygotowania.
    uslugi_kartoteka.porzuc_plan(conn, 4, kontekst=kontekst_testowy("odrzuc"))
    assert uslugi_kartoteka.przygotuj_plany_cykliczne(
        conn, do_dnia=date(2026, 4, 5), kontekst=kontekst_testowy("uruchom")
    ) == ()


def test_zatrzymany_szablon_jest_pomijany_a_odmowy_stanu_sa_jawne(conn):
    sz_id = _szablon(conn)
    kontekst = kontekst_testowy("stan")

    zatrzymany = uslugi_kartoteka.zatrzymaj_szablon(conn, sz_id, kontekst=kontekst)
    assert zatrzymany.aktywny is False
    with pytest.raises(FakturyError, match="już zatrzymany"):
        uslugi_kartoteka.zatrzymaj_szablon(conn, sz_id, kontekst=kontekst)
    with pytest.raises(FakturyError, match="Nie ma szablonu cyklicznego nr 9"):
        uslugi_kartoteka.zatrzymaj_szablon(conn, 9, kontekst=kontekst)

    assert uslugi_kartoteka.przygotuj_plany_cykliczne(
        conn, do_dnia=date(2026, 3, 31), kontekst=kontekst_testowy("uruchom")
    ) == ()

    wznowiony = uslugi_kartoteka.wznow_szablon(conn, sz_id, kontekst=kontekst)
    assert wznowiony.aktywny is True
    with pytest.raises(FakturyError, match="już aktywny"):
        uslugi_kartoteka.wznow_szablon(conn, sz_id, kontekst=kontekst)


# ---------------------------------------------------------------------
# Sumy planu i odmowy „podobnej”
# ---------------------------------------------------------------------


def test_suma_wierszy_liczy_jak_xml_a_zla_pozycja_ma_numer(conn):
    wiersze = (
        _wiersz(cena="1000.00", stawka="23"),
        _wiersz(nazwa="Media", cena="364,80", stawka="8"),
    )
    netto, vat, brutto = uslugi_kartoteka.suma_planu(wiersze, date(2026, 8, 25))
    # 1000 netto + 230 VAT = 1230; 364,80 netto + 29,184 -> zaokrąglone
    # 29,18 VAT = 393,98 brutto.
    assert (netto, vat, brutto) == (
        Decimal("1364.80"), Decimal("259.18"), Decimal("1623.98")
    )

    zle = _wiersz(nazwa="Zła stawka", cena="10.00", stawka="18")
    with pytest.raises(ValueError, match="Pozycja 1"):
        uslugi_kartoteka.suma_planu((zle, _wiersz(nazwa="Dobra", cena="10.00", stawka="23")), date(2026, 8, 25))


def test_plan_podobnej_odmawia_braku_faktury_i_korekty(conn):
    kontekst = kontekst_testowy("podobna")

    with pytest.raises(FakturyError, match="Nie ma faktury sprzedaży o numerze FV/2026/1"):
        uslugi_kartoteka.plan_podobnej(
            conn, numer_zrodlowy="FV/2026/1",
            data_wystawienia=date(2026, 8, 1), data_sprzedazy=date(2026, 8, 1),
            jst=False, jst_nip=None, jst_nazwa=None, gv=False, gv_nip=None, gv_nazwa=None,
            kontekst=kontekst,
        )
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria, status) "
        "VALUES ('FV/2026/9', 2026, 9, 'FV', 'przyjeta')"
    )
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, seria, status, "
        "koryguje_fakture_id, typ_korekty) "
        "VALUES ('FK/2026/1', 2026, 1, 'FK', 'przyjeta', 1, 1)"
    )
    with pytest.raises(FakturyError, match="faktura korygująca"):
        uslugi_kartoteka.plan_podobnej(
            conn, numer_zrodlowy="FK/2026/1",
            data_wystawienia=date(2026, 8, 1), data_sprzedazy=date(2026, 8, 1),
            jst=False, jst_nip=None, jst_nazwa=None, gv=False, gv_nip=None, gv_nazwa=None,
            kontekst=kontekst,
        )

def test_podobna_gtu_tp_przy_zapisie_planu(repo, capsys):
    """M8: GTU i TP to decyzje księgowe podane przy zapisie planu
    „podobnej” (nie przechodzą ze źródła), a zła lista GTU to ODMOWA
    zapisu — bez wiersza w `plan_faktury`. Przy zapisie przechodzi
    normalizacja kodów: `--gtu 12,01` zapisuje plan jako `01,12`."""
    _baza_do_wystawienia(repo, capsys)

    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1",
        "--data", "2026-07-01", "--jst", "nie", "--gv", "nie", "--gtu", "12,zle",
    ) == 1
    wydruk = capsys.readouterr().out
    assert "ODMOWA" in wydruk and "Kody GTU" in wydruk
    assert _zapytaj(repo, "SELECT id FROM plan_faktury") == []

    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1",
        "--data", "2026-07-01", "--jst", "nie", "--gv", "nie", "--gtu", "12,01", "--tp",
    ) == 0
    capsys.readouterr()
    plan = _zapytaj(repo, "SELECT gtu, tp, usluga_budowlana FROM plan_faktury")[0]
    assert plan["gtu"] == "01,12" and plan["tp"] == 1
    # usluga_budowlana to cecha usługi ze źródła, nie decyzja księgowa.
    assert plan["usluga_budowlana"] == 0


def test_podobna_usluga_budowlana_przechodzi_ze_zrodla_do_planu(repo, capsys):
    """Cecha usługi budowlanej ze źródła trafia do planu „podobnej” i do
    kolumny (pokazywanej w podglądzie na stronie, w oknie i w CLI), i do
    `pola`, z których formularz buduje fakturę — podgląd nie może pokazywać
    których formularz buduje fakturę — podgląd nie może pokazywać innej
    treści, którą użytkownik zatwierdza."""
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(
        repo, "faktury", "wystaw", "--rok", "2026", "--data", "2026-06-20",
        "--miejsce", "Warszawa", "--sprzedawca-adres-l1", "ul. Własna 1",
        "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--nip", NIP_NABYWCY, "--nazwa", "Budująca Sp. z o.o.",
        "--adres-l1", "ul. Budowy 4", "--adres-l2", "00-003 Warszawa",
        "--pozycja", "Remont dachu:1:kpl:50000.00:23",
        "--jst", "nie", "--gv", "nie", "--tryb-vat", "vat", "--tryb", "offline", "--usluga-budowlana",
    ) == 0
    capsys.readouterr()

    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/2",
        "--data", "2026-07-02", "--jst", "nie", "--gv", "nie",
    ) == 0
    capsys.readouterr()
    plan = _zapytaj(repo, "SELECT usluga_budowlana, pola FROM plan_faktury")[0]
    assert plan["usluga_budowlana"] == 1
    assert json.loads(plan["pola"])["usluga_budowlana"] is True

# ---------------------------------------------------------------------
# Kontrahent zapisany ręcznie
# ---------------------------------------------------------------------


def test_zapis_kontrahenta_reczny_zachowuje_status_vat_i_dziennik(conn):
    from eliczydlo.kontrahenci import cache as kontrahenci_cache
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    # Wpis pochodzący ze sprawdzenia białej listy: ma status VAT.
    kontrahenci_cache.zapisz(
        conn, nip=NIP_NABYWCY, nazwa="Stara Nazwa", adres="Stary adres",
        na_dzien=date(2026, 5, 1), status_vat="Czynny",
    )

    nowy = uslugi_kontrahenci.zapisz_kontrahenta(
        conn, nip=NIP_NABYWCY, nazwa="Najemca Sp. z o.o.", adres="ul. Najemcy 2",
        kontekst=kontekst_testowy("dodaj"), dzisiaj=date(2026, 6, 1),
    )
    # M6: poprawienie nazwy i adresu NIE kasuje ostatnio znanego statusu VAT.
    assert nowy.status_vat == "Czynny"
    assert nowy.nazwa == "Najemca Sp. z o.o."
    # Data zapisu opisuje status VAT z 2026-05-01: poprawka adresu nie przesuwa jej na dzień poprawki (2026-06-01).
    assert nowy.data_zapisu == "2026-05-01"
    wpis = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
        "WHERE operacja = 'kontrahent_zapisany_recznie'"
    ).fetchone()
    assert json.loads(wpis[0])["nazwa"] == "Stara Nazwa"
    assert json.loads(wpis[1]) == {"nazwa": "Najemca Sp. z o.o.", "adres": "ul. Najemcy 2"}

    with pytest.raises(ValueError, match="Nazwa kontrahenta"):
        uslugi_kontrahenci.zapisz_kontrahenta(
            conn, nip="1111111111", nazwa="  ", adres="adres",
            kontekst=kontekst_testowy("dodaj"),
        )
    with pytest.raises(ValueError, match="NIP kontrahenta"):
        uslugi_kontrahenci.zapisz_kontrahenta(
            conn, nip="", nazwa="X", adres="adres", kontekst=kontekst_testowy("dodaj")
        )


@pytest.mark.parametrize("nip", ["526-000-12-46", " 526 000 12 46 "])
def test_zapis_kontrahenta_zdejmuje_kreski_i_spacje_z_nip(conn, nip):
    """MEDIUM 7: NIP z ręki trafia do cache pod tym samym kluczem co NIP z białej
    listy (10 cyfr), inaczej K_5B nie znajdzie adresu."""
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    uslugi_kontrahenci.zapisz_kontrahenta(
        conn, nip=nip, nazwa="Najemca", adres="ul. Najemcy 2", kontekst=kontekst_testowy("dodaj"),
    )
    assert [w[0] for w in conn.execute("SELECT nip FROM kontrahenci_cache").fetchall()] == ["5260001246"]


@pytest.mark.parametrize("nip", ["52600012", "526000124A", "PL5260001246"])
def test_zapis_kontrahenta_odmawia_nip_inny_niz_dziesiec_cyfr(conn, nip):
    from eliczydlo.uslugi import kontrahenci as uslugi_kontrahenci

    with pytest.raises(ValueError, match="dziesięć cyfr"):
        uslugi_kontrahenci.zapisz_kontrahenta(
            conn, nip=nip, nazwa="Najemca", adres="ul. Najemcy 2",
            kontekst=kontekst_testowy("dodaj"),
        )
    assert conn.execute("SELECT COUNT(*) FROM kontrahenci_cache").fetchone()[0] == 0


# ---------------------------------------------------------------------
# CLI: main(argv), ta sama usługa co wiersz poleceń.
# ---------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "config.toml").write_text(
        f'[baza]\nmigracja_przy_starcie = true\n\n[harmonogram]\nsystem = "schtasks"\n\n[firma]\nnip = "{NIP_TESTOWY}"\nnazwa = "Testowa"\nforma_prawna = "jdg"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-07-14\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n',
        encoding="utf-8",
    )
    return tmp_path


def _uruchom(repo: Path, *argv: str) -> int:
    return main(["--config", str(repo / "config.toml"), *argv])


def _zapytaj(repo: Path, sql: str, *parametry: object) -> list[sqlite3.Row]:
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    polaczenie.row_factory = sqlite3.Row
    try:
        return polaczenie.execute(sql, parametry).fetchall()
    finally:
        polaczenie.close()


def test_pozycje_przez_cli_z_dziennikiem(repo, capsys):
    assert _uruchom(
        repo, "pozycje", "dodaj", "--nazwa", "Hosting", "--jm", "mies",
        "--cena", "50.00", "--stawka", "23",
    ) == 0
    assert _uruchom(
        repo, "pozycje", "cena", "--id", "1", "--cena", "65,50",
    ) == 0
    assert "65.50" in capsys.readouterr().out
    assert _uruchom(repo, "pozycje", "lista") == 0
    wydruk = capsys.readouterr().out
    assert "Hosting" in wydruk and "65.50" in wydruk
    assert len(_zapytaj(repo, "SELECT id FROM pozycja_kartoteki")) == 1
    assert len(
        _zapytaj(repo, "SELECT id FROM dziennik_zdarzen WHERE operacja = 'pozycja_kartoteki_cena'")
    ) == 1

    assert _uruchom(repo, "pozycje", "dezaktywuj", "--id", "1") == 0
    capsys.readouterr()
    assert _uruchom(repo, "pozycje", "lista", "--aktywne") == 0
    assert "Hosting" not in capsys.readouterr().out
    assert _uruchom(repo, "pozycje", "aktywuj", "--id", "1") == 0

    # Odmowy idą na terminal i NIE zapisują.
    assert _uruchom(
        repo, "pozycje", "dodaj", "--nazwa", "Zła", "--jm", "szt",
        "--cena", "abc", "--stawka", "23",
    ) == 1
    assert len(_zapytaj(repo, "SELECT id FROM pozycja_kartoteki")) == 1
    assert _uruchom(repo, "pozycje", "cena", "--id", "999", "--cena", "1.00") == 1


def test_kontrahenci_dodaj_i_lista_przez_cli(repo, capsys):
    assert _uruchom(
        repo, "kontrahenci", "dodaj", "--nip", NIP_NABYWCY,
        "--nazwa", "Najemca Sp. z o.o.", "--adres", "ul. Najemcy 2",
    ) == 0
    assert _uruchom(repo, "kontrahenci", "lista") == 0
    wydruk = capsys.readouterr().out
    assert "Najemca Sp. z o.o." in wydruk
    assert "status VAT nieznany" in wydruk

    assert _uruchom(
        repo, "kontrahenci", "dodaj", "--nip", NIP_NABYWCY,
        "--nazwa", "  ", "--adres", "adres",
    ) == 1
    with pytest.raises(SystemExit):
        _uruchom(repo, "kontrahenci", "dodaj", "--nip", NIP_NABYWCY)


def test_plan_z_faktury_art19a_nie_przenosi_okresu_i_odmawia_przed_numerem(repo, capsys):
    """Plan `podobna` z faktury usługi z art. 19a ust. 5 pkt 4 nie niesie okresu rozliczeniowego: daty planu są nowe,
    a okres podaje człowiek przy wystawieniu. Bez okresu `wystaw-z-planu` odmawia przed rezerwacją numeru: plan
    zostaje `czeka` bez numeru, a w bazie jest tylko faktura źródłowa. Źródło ma okres 01.06.2026 do 30.06.2026
    (koniec okresu = data sprzedaży), więc jego XML niesie OkresFa, a plan tego okresu nie kopiuje."""
    assert _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa",
        "--iban", IBAN_WLASNY, "--domyslny",
    ) == 0
    assert _uruchom(
        repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
        "--wartosc", "0", "--spis-pusty",
    ) == 0
    assert _uruchom(
        repo, "faktury", "wystaw", "--rok", "2026", "--data", "2026-06-01", "--data-sprzedazy", "2026-06-30",
        "--miejsce", "Warszawa", "--sprzedawca-adres-l1", "ul. Własna 1",
        "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--nip", NIP_NABYWCY, "--nazwa", "Najemca Sp. z o.o.",
        "--adres-l1", "ul. Najemcy 2", "--adres-l2", "00-002 Warszawa",
        "--pozycja", "Najem biura:1:mies:3000.00:23",
        "--tryb-vat", "vat", "--usluga-art19a-5pkt4", "--jst", "nie", "--gv", "nie",
        "--okres-od", "2026-06-01", "--okres-do", "2026-06-30",
        "--termin", "2026-06-15", "--tryb", "offline",
    ) == 0
    capsys.readouterr()

    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    (plan,) = _zapytaj(repo, "SELECT pola, status, numer FROM plan_faktury")
    pola = json.loads(plan["pola"])
    assert pola["usluga_art19a_5pkt4"] is True
    assert pola.get("okres_od") is None and pola.get("okres_do") is None
    assert (plan["status"], plan["numer"]) == ("czeka", None)

    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    ) == 1
    assert "okresu" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy")) == 1
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "czeka"


def test_plan_z_faktury_art19a_ust3_4_wystawia_sie_z_okresem_podanym_przy_zatwierdzeniu(repo, capsys):
    """Plan „podobnej” z usługi z art. 19a ust. 3 i 4 nie niesie okresu. Bez okresu zatwierdzenie odmawia przed numerem
    i mówi, gdzie go podać (`--okres-od`, `--okres-do`), a plan zostaje `czeka`. Z okresem przechodzi: okres 01.06.2026
    do 30.06.2026 idzie na fakturę FV/2026/2 razem z flagą, a koniec okresu jest datą sprzedaży podaną przy zatwierdzeniu."""
    assert _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa",
        "--iban", IBAN_WLASNY, "--domyslny",
    ) == 0
    assert _uruchom(
        repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
        "--wartosc", "0", "--spis-pusty",
    ) == 0
    assert _uruchom(
        repo, "faktury", "wystaw", "--rok", "2026", "--data", "2026-06-01", "--data-sprzedazy", "2026-06-30",
        "--miejsce", "Warszawa", "--sprzedawca-adres-l1", "ul. Własna 1",
        "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--nip", NIP_NABYWCY, "--nazwa", "Najemca Sp. z o.o.",
        "--adres-l1", "ul. Najemcy 2", "--adres-l2", "00-002 Warszawa",
        "--pozycja", "Najem biura:1:mies:3000.00:23",
        "--tryb-vat", "vat", "--usluga-art19a-ust3-4", "--jst", "nie", "--gv", "nie",
        "--okres-od", "2026-06-01", "--okres-do", "2026-06-30",
        "--termin", "2026-06-15", "--tryb", "offline",
    ) == 0
    capsys.readouterr()

    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    (plan,) = _zapytaj(repo, "SELECT pola FROM plan_faktury")
    assert json.loads(plan["pola"])["usluga_art19a_ust3_4"] is True

    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    ) == 1
    wydruk = capsys.readouterr().out
    assert "--okres-od" in wydruk and "--okres-do" in wydruk
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "czeka"
    assert len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy")) == 1

    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-07-01", "--data-sprzedazy", "2026-06-30",
        "--okres-od", "2026-06-01", "--okres-do", "2026-06-30", "--tryb", "offline",
    ) == 0
    capsys.readouterr()
    (faktura,) = _zapytaj(
        repo, "SELECT numer, okres_od, okres_do, usluga_art19a_ust3_4 FROM faktura_sprzedazy WHERE numer = 'FV/2026/2'"
    )
    assert (faktura["okres_od"], faktura["okres_do"], faktura["usluga_art19a_ust3_4"]) == ("2026-06-01", "2026-06-30", 1)
    (plan_po,) = _zapytaj(repo, "SELECT status, numer FROM plan_faktury")
    assert (plan_po["status"], plan_po["numer"]) == ("wystawiona", "FV/2026/2")


def _baza_do_wystawienia(repo: Path, capsys) -> None:
    """Rachunek domyślny + pusty remanent + faktura źródłowa offline:
    warunek wstępny księgowania przez CLI w świeżej bazie (wzorzec
    `test_cli_faktury_wystaw_ostrzezenie_bialej_listy`)."""
    assert _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa",
        "--iban", IBAN_WLASNY, "--domyslny",
    ) == 0
    assert _uruchom(
        repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
        "--wartosc", "0", "--spis-pusty",
    ) == 0
    assert _uruchom(
        repo, "faktury", "wystaw", "--rok", "2026", "--data", "2026-06-01",
        "--miejsce", "Warszawa", "--sprzedawca-adres-l1", "ul. Własna 1",
        "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--nip", NIP_NABYWCY, "--nazwa", "Najemca Sp. z o.o.",
        "--adres-l1", "ul. Najemcy 2", "--adres-l2", "00-002 Warszawa",
        "--pozycja", "Najem biura:2:mies:3000.00:23",
        "--pozycja", "Media:1:mies:150.00:8",
        "--jst", "nie", "--gv", "nie", "--tryb-vat", "vat", "--termin", "2026-06-15",
        "--tryb", "offline",
    ) == 0
    capsys.readouterr()


def _faktura_spolki_bez_ksiegowania(conn: sqlite3.Connection, *, data: date) -> int:
    """Faktura spółki `offline` z pozycją i dowodem, bez dekretu i bez
    rejestru VAT — stan, w jakim przerwane wystawienie planu zostawia bazę:
    `wystaw` zarezerwował numer i zapisał wiersz, a transakcja z dekretacją
    się nie dokonała. GTU i TP są zapisane jak przy każdym wystawieniu (bez GTU i bez TP),
    więc dokończenie nie prosi o oznaczenia, których faktura nigdy nie miała."""
    cur = conn.execute(
        """
        INSERT INTO faktura_sprzedazy (
            numer, rok, nr_w_roku, data_wystawienia, data_sprzedazy,
            sprzedawca_nip, nabywca_nip, nabywca_nazwa, tryb_vat,
            netto, vat, brutto, status, tryb_wystawienia, sciezka_xml, gtu, tp
        ) VALUES (?, 2027, 1, ?, ?, ?, ?, ?, 'vat', ?, ?, ?, 'offline', 'offline', ?, '', 0)
        """,
        (
            "FV/2027/1",
            data.isoformat(),
            data.isoformat(),
            NIP_TESTOWY,
            NIP_TESTOWY,
            "Najemca Sp. z o.o.",
            "6000.00",
            "1380.00",
            "7380.00",
            "20_BIEZACE/2027/sprzedaz/FV_2027_1.xml",
        ),
    )
    faktura_id = int(cur.lastrowid or 0)
    conn.execute(
        """
        INSERT INTO pozycja_faktury_sprzedazy (
            faktura_id, lp, nazwa, ilosc, jm, cena_netto, wartosc_netto,
            stawka_vat, kwota_vat, wartosc_brutto
        ) VALUES (?, 1, 'Najem biura', '2', 'mies', '3000.00', '6000.00',
                  '23', '1380.00', '7380.00')
        """,
        (faktura_id,),
    )
    conn.execute(
        """
        INSERT INTO dokument (
            rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu,
            kwota_brutto, sciezka, zrodlo, encja_typ, encja_id
        ) VALUES ('faktura_sprzedazy', 'FV/2027/1', ?, ?, ?, ?, 'wystawienie',
                  'faktura_sprzedazy', ?)
        """,
        (
            NIP_TESTOWY,
            data.isoformat(),
            "7380.00",
            "20_BIEZACE/2027/sprzedaz/FV_2027_1.xml",
            faktura_id,
        ),
    )
    conn.commit()
    return faktura_id


def _plan_spolki(conn: sqlite3.Connection, *, data: date) -> int:
    """Plan faktury spółki na `data`: pola w kształcie, który zostawia
    `faktury podobna` — formularz przy zatwierdzeniu wymaga też waluty,
    kodu kraju i rodzaju identyfikatora nabywcy."""
    return fak_kartoteka.wstaw_plan(
        conn,
        zrodlo="podobna",
        szablon_id=None,
        numer_zrodlowy="FV/2027/1",
        termin=None,
        nabywca_nip=NIP_TESTOWY,
        pola={
            "data_wystawienia": data.isoformat(),
            "data_sprzedazy": data.isoformat(),
            "miejsce_wystawienia": "Warszawa",
            "sprzedawca_adres_l1": "ul. Testowa 1",
            "sprzedawca_adres_l2": "00-001 Warszawa",
            "nabywca_nazwa": "Najemca Sp. z o.o.",
            "nabywca_adres_l1": "ul. Najemcy 2",
            "nabywca_adres_l2": "00-002 Warszawa",
            "tryb_vat": "vat",
            "usluga_budowlana": False,
            "waluta": "PLN",
            "nabywca_kod_kraju": "PL",
            "nabywca_rodzaj_id": "nip",
            "jst": False,
            "gv": False,
        },
        pozycje=[
            {
                "nazwa": "Najem biura",
                "ilosc": "2",
                "jm": "mies",
                "cena_netto": "3000.00",
                "stawka_vat": "23",
                "zalacznik_15": False,
            }
        ],
        termin_platnosci_dni=14,
        gtu="",
        tp=False,
        usluga_budowlana=False,
    )


def test_plan_kpir_z_przychodem_po_zakonczeniu_odmawia_przed_numerem(tmp_path, conn):
    """Plan na KPiR z datą sprzedaży i wystawienia 1.10.2027 po zakończeniu działalności (30.09.2027)
    odmawia PRZED numerem kodem `kpir.po_zakonczeniu`. Przychód to wcześniejsza z obu dat (1.10.2027),
    więc bramka ma odmówić. Bez tej bramki predykat zatrzymałby się wcześniej na braku remanentu
    roku 2027, a faktura z planu po wysyłce do KSeF dostałaby odmowę księgowania."""
    from eliczydlo.bledy import KpirError

    cfg = _cfg(
        tmp_path,
        dzialalnosc={"data_rozpoczecia": date(2026, 1, 1), "data_zakonczenia": date(2027, 9, 30)},
    )
    with pytest.raises(KpirError) as blad:
        uslugi_kartoteka.wymagaj_ksiegowania_przychodu_przed_numerem(
            cfg, conn, data_sprzedazy=date(2027, 10, 1), data_wystawienia=date(2027, 10, 1), okresowa=False
        )
    assert blad.value.kod == "kpir.po_zakonczeniu"


def _zapisz_ryczalt(conn: sqlite3.Connection, *, od: date) -> None:
    from eliczydlo.podatki import profil as podatki_profil

    podatki_profil.zapisz(
        conn,
        obowiazuje_od=od,
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )


def test_plan_ryczaltowca_bez_remanentu_nie_odmawia_przed_numerem(tmp_path, conn):
    """Ryczałt nie prowadzi KPiR, więc brak remanentu początkowego 2027 nie blokuje planu: przychód idzie do
    ewidencji ryczałtu. Ten sam plan bez profilu ryczałtu odmawia `kpir.remanent_wymagany`, więc o odmowie
    decyduje forma, a nie stan remanentu. Bez poprawki plan ryczałtowca odmawiał przed numerem."""
    from eliczydlo.bledy import KpirError

    cfg = _cfg(tmp_path)
    data = date(2027, 3, 10)
    with pytest.raises(KpirError) as blad:
        uslugi_kartoteka.wymagaj_ksiegowania_przychodu_przed_numerem(
            cfg, conn, data_sprzedazy=data, data_wystawienia=data, okresowa=False
        )
    assert blad.value.kod == "kpir.remanent_wymagany"

    _zapisz_ryczalt(conn, od=date(2026, 1, 1))
    uslugi_kartoteka.wymagaj_ksiegowania_przychodu_przed_numerem(
        cfg, conn, data_sprzedazy=data, data_wystawienia=data, okresowa=False
    )


def test_plan_ryczaltowca_po_zakonczeniu_odmawia_przed_numerem(tmp_path, conn):
    """Bramka końca działalności obowiązuje też ryczałtowca: przychód 1.10.2027 po zakończeniu 30.09.2027
    odmawia `kpir.po_zakonczeniu`, mimo że dla ryczałtu remanent i miesiąc KPiR nie są sprawdzane."""
    from eliczydlo.bledy import KpirError

    cfg = _cfg(
        tmp_path,
        dzialalnosc={"data_rozpoczecia": date(2026, 1, 1), "data_zakonczenia": date(2027, 9, 30)},
    )
    _zapisz_ryczalt(conn, od=date(2026, 1, 1))
    with pytest.raises(KpirError) as blad:
        uslugi_kartoteka.wymagaj_ksiegowania_przychodu_przed_numerem(
            cfg, conn, data_sprzedazy=date(2027, 10, 1), data_wystawienia=date(2027, 10, 1), okresowa=False
        )
    assert blad.value.kod == "kpir.po_zakonczeniu"


def test_plan_na_ksiegach_handlowych_odmawia_w_zamknietym_okresie(spolka):
    """Zamknięty okres obrotowy spółki pyta na drodze planów TEN SAM predykat
    co reszta programu (`uslugi.zamkniecie_okresu.czy_miesiac_zamkniety`),
    PRZED rezerwacją numeru: dekretacja odmawia w zamkniętym okresie dopiero
    po numerze i wysyłce (`ksiegi.okres_zamkniety`). Plan zostaje w stanie
    czeka i nie powstaje wiersz faktury."""
    from eliczydlo.klienci import polecenia

    cfg, conn = spolka
    data = date(2027, 3, 10)
    plan_id = _plan_spolki(conn, data=data)
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety'")
    conn.commit()

    with pytest.raises(FakturyError) as blad:
        polecenia.wystaw_fakture_z_planu(
            cfg,
            conn,
            kontekst=kontekst_testowy("plan spółki w zamkniętym okresie"),
            plan_id=plan_id,
            data_wystawienia_nadpisana=data,
        )
    assert blad.value.kod == "kartoteka.plan_okres_zamkniety"
    assert conn.execute(
        "SELECT status FROM plan_faktury WHERE id = ?", (plan_id,)
    ).fetchone()[0] == "czeka"
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_plan_na_ksiegach_handlowych_wystawia_dekretuje_i_zasila_rejestr_vat(spolka):
    """Zatwierdzenie planu na spółce biegnie tą samą ścieżką co `faktury
    wystaw` w tym torze: numer, DEKRET, rozrachunek i rejestr VAT; plan
    kończy jako `wystawiona` ze swoim numerem. Plany na spółce nie są
    odsyłane w całości — o zamkniętym okresie odpytuje predykat przed
    numerem (patrz test wyżej)."""
    from eliczydlo.klienci import polecenia
    from eliczydlo.ksiegi import dziennik as ksiegi_dziennik

    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    data = date(2027, 3, 10)
    plan_id = _plan_spolki(conn, data=data)

    wynik = polecenia.wystaw_fakture_z_planu(
        cfg,
        conn,
        kontekst=kontekst_testowy("plan spółki w otwartym okresie"),
        plan_id=plan_id,
        tryb="offline",
        data_wystawienia_nadpisana=data,
    )

    # 2 × 3000.00 netto przy 23% = 6000.00 netto, VAT 1380.00, brutto 7380.00.
    zapisy = ksiegi_dziennik.pozycje_dekretu(conn, wynik.dekret_id)
    assert [(p.konto_numer, p.strona, p.kwota) for p in zapisy] == [
        (f"200.{NIP_TESTOWY}", "Wn", Decimal("7380.00")),
        ("700", "Ma", Decimal("6000.00")),
        ("221", "Ma", Decimal("1380.00")),
    ]
    # Rozrachunek na koncie 200 niesie termin z planu (10.03 + 14 dni) i kwotę brutto 7380.00 (738000 groszy).
    assert wynik.rozrachunek_id is not None
    termin, kwota_grosze = conn.execute(
        "SELECT r.termin, z.kwota_grosze FROM rozrachunek AS r JOIN zapis AS z ON z.id = r.zapis_id "
        "WHERE r.id = ?",
        (wynik.rozrachunek_id,),
    ).fetchone()
    assert (termin, kwota_grosze) == ("2027-03-24", 738000)
    assert wynik.rejestr_vat_id > 0
    status, numer = conn.execute(
        "SELECT status, numer FROM plan_faktury WHERE id = ?", (plan_id,)
    ).fetchone()
    assert status == "wystawiona" and numer == wynik.wystawienie.numer


def test_wznow_planu_spolki_dokoncza_dekretacje(spolka, monkeypatch):
    """Wznowienie planu spółki domyka księgowanie TOREM KSIĄG: dekret,
    rozrachunek i rejestr VAT zamiast wpisu KPiR (szóste rozgałęzienie
    adapterów po torze). Stan przerwanego wystawienia: plan `wystawiana`
    z fakturą `offline`, która nie dostała dekretu ani rejestru, bo
    transakcja z dekretacją się nie dokonała. Termin rozrachunku liczy
    `termin_z_planu` od daty faktury: 10.03 + 14 dni = 24.03.2027.

    Scena nie ma XML na dysku ani certyfikatu KOD II, więc odświeżenie PDF-u i eksport po zapisie dekretu odmówiłyby
    i wynik zostałby `wystawiana`. Te dwa kroki są wyłączone: test dotyczy dekretu, rozrachunku i rejestru VAT."""
    from eliczydlo.klienci import polecenia
    from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
    from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
    from eliczydlo.uslugi import faktury as uslugi_faktury
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

    monkeypatch.setattr(
        uslugi_faktury, "odswiez_pdf_po_zatwierdzeniu", lambda *_a, **_k: uslugi_faktury.OdswiezenieWizualizacji()
    )
    monkeypatch.setattr(uslugi_ksiegi_dokumenty, "eksportuj_po_zmianie", lambda *_a: [])

    cfg, conn = spolka
    data = date(2027, 3, 10)
    faktura_id = _faktura_spolki_bez_ksiegowania(conn, data=data)
    plan_id = _plan_spolki(conn, data=data)
    conn.execute(
        "UPDATE plan_faktury SET status = 'wystawiana', faktura_id = ?, "
        "numer = 'FV/2027/1', zaktualizowano_ts = '2026-12-08T07:00:00Z' "
        "WHERE id = ?",
        (faktura_id, plan_id),
    )
    conn.commit()

    wynik = polecenia.wznow_plan_faktury(
        cfg, conn, plan_id, kontekst=kontekst_testowy("wznowienie planu spółki")
    )

    assert wynik.stan == "wystawiona"
    status, numer = conn.execute(
        "SELECT status, numer FROM plan_faktury WHERE id = ?", (plan_id,)
    ).fetchone()
    assert status == "wystawiona" and numer == "FV/2027/1"
    # Dekret powstaje podpięty pod dowód faktury i jest zbilansowany
    # kwotami faktury (2 × 3000.00 przy 23%).
    dokument_id = int(
        conn.execute(
            "SELECT id FROM dokument WHERE encja_typ = 'faktura_sprzedazy' "
            "AND encja_id = ?",
            (faktura_id,),
        ).fetchone()[0]
    )
    dekret = ksiegi_dekretacja.dekret_dokumentu(conn, dokument_id)
    assert dekret is not None
    zapisy = ksiegi_dziennik.pozycje_dekretu(conn, int(dekret["id"]))
    assert [(p.konto_numer, p.strona, p.kwota) for p in zapisy] == [
        (f"200.{NIP_TESTOWY}", "Wn", Decimal("7380.00")),
        ("700", "Ma", Decimal("6000.00")),
        ("221", "Ma", Decimal("1380.00")),
    ]
    assert conn.execute(
        "SELECT count(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?",
        (faktura_id,),
    ).fetchone()[0] == 1
    # Termin rozrachunku z wznowienia: 10.03.2027 + 14 dni = 24.03.2027, kwota 7380.00 (738000 groszy).
    termin, kwota_grosze = conn.execute(
        "SELECT r.termin, z.kwota_grosze FROM rozrachunek AS r JOIN zapis AS z ON z.id = r.zapis_id "
        "WHERE z.dekret_id = ?",
        (int(dekret["id"]),),
    ).fetchone()
    assert (termin, kwota_grosze) == ("2027-03-24", 738000)


def test_podobna_przygotowuje_plan_a_wystaw_z_planu_wystawia_i_ksieguje(repo, capsys):
    """M4: podobna zapisuje termin źródła jako LICZBĘ DNI (faktura
    1.06 -> termin 15.06 = 14 dni), a przy zatwierdzeniu liczony jest od
    daty, która faktycznie idzie na fakturę. Plan NIE tworzy wiersza
    `faktura_sprzedazy`; wystaw-z-planu biegnie tą samą ścieżką księgową
    co `faktury wystaw` i plan kończy jako `wystawiona` z numerem."""
    _baza_do_wystawienia(repo, capsys)

    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie",
    ) == 0
    wydruk = capsys.readouterr().out
    assert "Plan nr 1 zapisany" in wydruk
    assert "Nic nie wysłano" in wydruk
    plany = _zapytaj(repo, "SELECT * FROM plan_faktury")
    assert len(plany) == 1
    assert plany[0]["status"] == "czeka" and plany[0]["numer"] is None
    assert plany[0]["zrodlo"] == "podobna"
    assert plany[0]["numer_zrodlowy"] == "FV/2026/1"
    # M4: 14 dni, NIE bezwzględna data 2026-06-15 ze źródła.
    assert plany[0]["termin_platnosci_dni"] == 14
    pola = json.loads(plany[0]["pola"])
    assert pola["data_wystawienia"] == "2026-07-01"
    assert pola["sprzedawca_adres_l1"] == "ul. Własna 1"
    assert json.loads(plany[0]["pozycje"]) == [
        {"nazwa": "Najem biura", "ilosc": "2", "jm": "mies",
         "cena_netto": "3000.00", "stawka_vat": "23", "zalacznik_15": False, "towar_zal15": None},
        {"nazwa": "Media", "ilosc": "1", "jm": "mies",
         "cena_netto": "150.00", "stawka_vat": "8", "zalacznik_15": False, "towar_zal15": None},
    ]
    assert len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy")) == 1

    # M5: plan z datą inną niż dziś jest ODMAWIANY bez jawnego
    # --data-wystawienia — i nie rezerwuje numeru.
    assert _uruchom(repo, "faktury", "wystaw-z-planu", "--plan", "1", "--tryb", "offline") == 1
    assert "datę wystawienia 2026-07-01" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy")) == 1
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "czeka"

    # Zatwierdzenie z jawną datą: 1.07 + 14 dni = 15.07.
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    ) == 0
    wydruk = capsys.readouterr().out
    assert "Wystawiono fakturę FV/2026/2" in wydruk
    assert "plan nr 1 oznaczony" in wydruk
    faktury = _zapytaj(
        repo, "SELECT numer, data_wystawienia, data_sprzedazy, "
        "tryb_wystawienia FROM faktura_sprzedazy ORDER BY id"
    )
    assert [(w["numer"], w["data_wystawienia"], w["tryb_wystawienia"]) for w in faktury] == [
        ("FV/2026/1", "2026-06-01", "offline"),
        ("FV/2026/2", "2026-07-01", "offline"),
    ]
    assert faktury[1]["data_sprzedazy"] == "2026-07-01"
    # Termin liczony przy zatwierdzeniu od daty, która faktycznie idzie
    # na fakturę: 1.07 + 14 dni = 15.07 (widoczny w XML faktury).
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    oznacz_podmiot(polaczenie)
    try:
        from eliczydlo.faktury import odtworz as faktury_odtworz

        dane = faktury_odtworz.odtworz_z_bazy(polaczenie, 2)
    finally:
        polaczenie.close()
    assert dane.termin_platnosci == date(2026, 7, 15)
    pozycje = _zapytaj(
        repo, "SELECT f.numer, p.nazwa, p.ilosc, p.cena_netto FROM "
        "pozycja_faktury_sprzedazy p JOIN faktura_sprzedazy f ON f.id = p.faktura_id "
        "ORDER BY f.id, p.id"
    )
    assert [(w["nazwa"], w["ilosc"], w["cena_netto"]) for w in pozycje if w["numer"] == "FV/2026/2"] == [
        ("Najem biura", "2", "3000.00"), ("Media", "1", "150.00"),
    ]
    # Ta sama ścieżka księgowa co `faktury wystaw`.
    assert len(
        _zapytaj(repo, "SELECT id FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy'")
    ) == 2
    assert len(_zapytaj(repo, "SELECT id FROM rejestr_vat_sprzedaz")) == 2
    plan = _zapytaj(repo, "SELECT status, numer, faktura_id FROM plan_faktury")[0]
    assert plan["status"] == "wystawiona" and plan["numer"] == "FV/2026/2"
    assert plan["faktura_id"] == 2

    # M9: powtórne zatwierdzenie wystawionego planu to ODMOWA — nigdy
    # druga taka sama faktura.
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    ) == 1
    assert "już wystawiony jako FV/2026/2" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy")) == 2


def test_drugi_plan_podobnej_z_ta_sama_data_i_nabywca_odmawia(repo, capsys):
    """LOW 12: ponowienie `faktury podobna` z tym samym źródłem, datą i nabywcą,
    gdy pierwszy plan jeszcze czeka, to odmowa i brak drugiego wiersza planu."""
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie",
    ) == 0
    capsys.readouterr()
    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie",
    ) == 1
    assert "już czeka" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM plan_faktury")) == 1


def test_wystaw_z_planu_odmawia_zamknietego_miesiaca_przed_numerem(repo, capsys):
    """M10: miesiąc przychodu planu zamknięty -> odmowa PRZED rezerwacją
    numeru (na zwykłej drodze ta odmowa przychodzi dopiero po KSeF)."""
    from eliczydlo.kpir import zamkniecie as kpir_zamkniecie

    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie",
    ) == 0
    capsys.readouterr()
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    oznacz_podmiot(polaczenie)
    try:
        kpir_zamkniecie.zamknij_miesiac(polaczenie, "2026-07")
    finally:
        polaczenie.close()

    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    ) == 1
    wydruk = capsys.readouterr().out
    assert "zamknięty" in wydruk
    assert len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy")) == 1
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "czeka"


def test_wystaw_z_planu_zablokowany_art_9a_przed_numerem(repo, capsys):
    """Art. 9a: nabywca z listy pracodawców blokuje plan PRZED rezerwacją
    numeru i PRZED oznaczeniem planu. Plan zostaje `czeka` (nie `wystawiana`
    bez wyniku) i nie powstaje wiersz faktury; ponowienie wymaga
    `--potwierdz-9a`, jak przy `faktury wystaw`. Ponowienie z flagą przechodzi
    i daje `wystawiona`."""
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie",
    ) == 0
    capsys.readouterr()
    with (repo / "config.toml").open("a", encoding="utf-8") as plik:
        plik.write(f'\n[podatki]\nnip_pracodawcow = ["{NIP_NABYWCY}"]\n')

    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01",
        "--tryb", "offline",
    ) == 1
    assert "ZABLOKOWANE" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "czeka"
    assert len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy")) == 1

    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01",
        "--tryb", "offline", "--potwierdz-9a",
    ) == 0
    assert "Wystawiono fakturę FV/2026/2" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "wystawiona"


def test_plan_w_trakcie_blokuje_a_odrzuc_rozstrzyga(repo, capsys):
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie",
    ) == 0
    capsys.readouterr()

    # `wystawiana` bez wyniku blokuje ponowne zatwierdzenie...
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    oznacz_podmiot(polaczenie)
    from eliczydlo.core.kontekst import Kontekst

    try:
        uslugi_kartoteka.oznacz_wystawiana(
            polaczenie, 1,
            kontekst=Kontekst.nowy(entity_id=NIP_TESTOWY, source="test", reason="test"),
        )
    finally:
        polaczenie.close()
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    ) == 1
    assert "wystawianie w toku" in capsys.readouterr().out

    # ...a jawne odrzucenie rozstrzyga i blokuje plan na zawsze.
    assert _uruchom(repo, "faktury", "plan", "odrzuc", "--id", "1") == 0
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    ) == 1
    assert "w stanie 'porzucona'" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy")) == 1


def test_plan_lista_podglad_odrzuc_przez_cli(repo, capsys):
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie",
    ) == 0
    capsys.readouterr()

    assert _uruchom(repo, "faktury", "plan", "lista") == 0
    wydruk = capsys.readouterr().out
    assert "[czeka]" in wydruk and "podobna z FV/2026/1" in wydruk

    assert _uruchom(repo, "faktury", "plan", "podgląd", "--id", "1") == 0
    wydruk = capsys.readouterr().out
    assert "14 dni od daty wystawienia -> 2026-07-15" in wydruk
    assert "Najem biura x 2 mies @ 3000.00 netto (VAT 23)" in wydruk
    assert "wystawienie: faktury wystaw-z-planu --plan 1" in wydruk

    assert _uruchom(repo, "faktury", "plan", "odrzuc", "--id", "1") == 0
    assert _uruchom(repo, "faktury", "plan", "lista") == 0
    assert "[czeka]" not in capsys.readouterr().out
    assert _uruchom(repo, "faktury", "plan", "lista", "--wszystkie") == 0
    assert "[porzucona]" in capsys.readouterr().out
    # Porzucony drugi raz to odmowa.
    assert _uruchom(repo, "faktury", "plan", "odrzuc", "--id", "1") == 1


def test_cykliczne_dodaj_uruchom_wysyla_tylko_przez_plan(repo, capsys):
    assert _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa",
        "--iban", IBAN_WLASNY, "--domyslny",
    ) == 0
    assert _uruchom(
        repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
        "--wartosc", "0", "--spis-pusty",
    ) == 0
    assert _uruchom(
        repo, "pozycje", "dodaj", "--nazwa", "Media wspólne", "--jm", "mies",
        "--cena", "120.00", "--stawka", "23",
    ) == 0

    assert _uruchom(
        repo, "faktury", "cykliczne", "dodaj", "--nazwa", "Najem biura",
        "--nip", NIP_NABYWCY, "--nazwa-nabywcy", "Najemca Sp. z o.o.",
        "--adres-l1", "ul. Najemcy 2", "--adres-l2", "00-002 Warszawa",
        "--tryb-vat", "vat", "--miejsce", "Warszawa",
        "--sprzedawca-adres-l1", "ul. Własna 1", "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--termin-dni", "7", "--gtu", "12,01", "--tp",
        "--z-kartoteki", "1:1",
        "--pozycja", "Najem biura:1:mies:3000.00:23",
        "--co-ile-miesiecy", "1", "--dzien", "5", "--od", "2026-02-05", "--jst", "nie", "--gv", "nie",
    ) == 0
    # M7: dzień poza 1-28 jest odmawiany.
    assert _uruchom(
        repo, "faktury", "cykliczne", "dodaj", "--nazwa", "Zły dzień",
        "--nip", NIP_NABYWCY, "--nazwa-nabywcy", "N",
        "--adres-l1", "a", "--adres-l2", "b",
        "--tryb-vat", "vat", "--miejsce", "Warszawa",
        "--sprzedawca-adres-l1", "c", "--sprzedawca-adres-l2", "d",
        "--pozycja", "Najem:1:mies:3000.00:23",
        "--co-ile-miesiecy", "1", "--dzien", "31", "--od", "2026-01-31", "--jst", "nie", "--gv", "nie",
    ) == 1
    capsys.readouterr()
    # Ilość 0 i ujemna z kartoteki to odmowa usługi, a nie zapis szablonu (ta sama odmowa co w oknie i na stronie).
    for ilosc in ("0", "-1"):
        assert _uruchom(
            repo, "faktury", "cykliczne", "dodaj", "--nazwa", f"Ilość {ilosc}",
            "--nip", NIP_NABYWCY, "--nazwa-nabywcy", "Najemca Sp. z o.o.",
            "--adres-l1", "ul. Najemcy 2", "--adres-l2", "00-002 Warszawa",
            "--tryb-vat", "vat", "--miejsce", "Warszawa",
            "--sprzedawca-adres-l1", "ul. Własna 1", "--sprzedawca-adres-l2", "00-001 Warszawa",
            "--termin-dni", "7",
            "--z-kartoteki", f"1:{ilosc}",
            "--co-ile-miesiecy", "1", "--dzien", "5", "--od", "2026-02-05", "--jst", "nie", "--gv", "nie",
        ) == 1
        assert "ODMOWA: Pozycja 1 szablonu: Ilość pozycji musi być dodatnia." in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT count(*) AS n FROM szablon_cykliczny")[0]["n"] == 1

    assert _uruchom(repo, "faktury", "cykliczne", "uruchom", "--do", "2026-03-31") == 0
    wydruk = capsys.readouterr().out
    assert "plan nr 1" in wydruk and "plan nr 2" in wydruk
    assert "Nic nie wysłano" in wydruk
    # Termin 2026-02-05 sprzed marca nie ma planu przed tym uruchomieniem, więc
    # wydruk ostrzega przed zapisem (zaległe, a nie tylko bieżące terminy).
    assert "UWAGA: szablon nr" in wydruk
    assert "zaległe terminy bez planu: 1 (sprzed 2026-03-01, najstarszy 2026-02-05)" in wydruk
    plany = _zapytaj(repo, "SELECT * FROM plan_faktury ORDER BY id")
    assert [w["termin"] for w in plany] == ["2026-02-05", "2026-03-05"]
    # Pozycja podana wprost, potem migawka z kartoteki z chwili zapisu
    # szablonu; GTU z szablonu przechodzi do planu. Ceny mają przecinek, jak w formularzu.
    assert json.loads(plany[0]["pozycje"]) == [
        {"nazwa": "Najem biura", "ilosc": "1", "jm": "mies",
         "cena_netto": "3000,00", "stawka_vat": "23", "zalacznik_15": False, "towar_zal15": None},
        {"nazwa": "Media wspólne", "ilosc": "1", "jm": "mies",
         "cena_netto": "120,00", "stawka_vat": "23", "zalacznik_15": False, "towar_zal15": None},
    ]
    assert plany[0]["gtu"] == "01,12" and plany[0]["tp"] == 1

    # Zatwierdzenie planu cyklicznego: 5.02 + 7 dni = 12.02; GTU 01 idzie
    # do rejestru VAT (kolumna gtu_01), TP ustawione.
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1",
        "--data-wystawienia", "2026-02-05", "--tryb", "offline",
    ) == 0
    assert "Wystawiono fakturę FV/2026/1" in capsys.readouterr().out
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    oznacz_podmiot(polaczenie)
    try:
        from eliczydlo.faktury import odtworz as faktury_odtworz

        dane = faktury_odtworz.odtworz_z_bazy(polaczenie, 1)
    finally:
        polaczenie.close()
    # 5.02 + 7 dni = 12.02 — liczba dni planu od daty wystawienia.
    assert dane.termin_platnosci == date(2026, 2, 12)
    rejestr = _zapytaj(repo, "SELECT gtu_01, gtu_12, tp FROM rejestr_vat_sprzedaz")[0]
    assert rejestr["gtu_01"] == 1 and rejestr["gtu_12"] == 1 and rejestr["tp"] == 1

    # M2 od strony CLI: drugie uruchomienie NIE duplikuje planów.
    assert _uruchom(repo, "faktury", "cykliczne", "uruchom", "--do", "2026-03-31") == 0
    assert "Brak terminów" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM plan_faktury")) == 2

    assert _uruchom(repo, "faktury", "cykliczne", "zatrzymaj", "--id", "1") == 0
    assert _uruchom(repo, "faktury", "cykliczne", "zatrzymaj", "--id", "1") == 1
    capsys.readouterr()
    assert _uruchom(repo, "faktury", "cykliczne", "lista", "--aktywne") == 0
    assert "Najem biura" not in capsys.readouterr().out
    assert _uruchom(repo, "faktury", "cykliczne", "wznow", "--id", "1") == 0


def _liczniki_przed_numerem(repo: Path) -> tuple[int, int, int]:
    """Wiersze faktur, prób wysyłki i oznaczeń planu w dzienniku. Odmowa
    przed numerem i KSeF nie może zmienić żadnego z nich."""
    return (
        len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy")),
        len(_zapytaj(repo, "SELECT id FROM proba_wysylki_ksef")),
        len(_zapytaj(
            repo, "SELECT id FROM dziennik_zdarzen WHERE operacja = 'plan_faktury_wystawianie'"
        )),
    )


@pytest.mark.parametrize("przypadek", ["rachunek", "faktura_w_configu", "proba_otwarta", "remanent"])
def test_odmowa_przed_numerem_zostawia_plan_czekajacy(repo, capsys, przypadek):
    """Każda odmowa, która dawniej padała PO oznaczeniu
    planu albo PO wysyłce do KSeF, pada teraz przed rezerwacją numeru. Plan
    zostaje `czeka`, nie ma wiersza faktury, próby wysyłki ani oznaczenia."""
    from eliczydlo.core.transakcja import transakcja
    from eliczydlo.faktury import numeracja
    from eliczydlo.ksef import proba as ksef_proba

    data = "2027-01-05" if przypadek == "remanent" else "2026-07-01"
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", data, "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()

    if przypadek == "rachunek":
        polaczenie = sqlite3.connect(repo / "dane" / "k.db")
        try:
            # Ograniczenie CHECK wymaga, by domyślny rachunek był też nieaktywny.
            polaczenie.execute("UPDATE rachunek_bankowy SET aktywny = 0, domyslny = 0")
            polaczenie.commit()
        finally:
            polaczenie.close()
    elif przypadek == "faktura_w_configu":
        with (repo / "config.toml").open("a", encoding="utf-8") as plik:
            plik.write('\n[faktura]\nkolory = ["zielony"]\n')
    elif przypadek == "proba_otwarta":
        polaczenie = sqlite3.connect(repo / "dane" / "k.db")
        oznacz_podmiot(polaczenie)
        try:
            with transakcja(polaczenie):
                szkic = numeracja.zarezerwuj_numer(polaczenie, 2026, "FV")
                ksef_proba.otworz_probe(polaczenie, szkic.id, szkic.numer, "test")
        finally:
            polaczenie.close()
    # `remanent`: plan z datą 2027, a remanent początkowy jest tylko za 2026.

    przed = _liczniki_przed_numerem(repo)
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", data,
        "--tryb", "offline",
    ) == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "czeka"
    assert _liczniki_przed_numerem(repo) == przed


def test_awaria_po_wysylce_zostawia_plan_wystawiana(repo, capsys, monkeypatch):
    """Awaria PO tym, jak faktura już istnieje (offline, status `offline`),
    zostawia plan `wystawiana` do jawnego rozstrzygnięcia: powtórzenie
    wystawienia wydrukowałoby drugą taką samą fakturę."""
    from eliczydlo.bledy import KpirError
    from eliczydlo.uslugi import faktury as uslugi_faktury

    def zaksieguj_padnie(*_argumenty, **_nadpisania):
        raise KpirError("test: zaksięgowanie przychodu padło po wystawieniu")

    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    monkeypatch.setattr(uslugi_faktury, "zaksieguj_przychod_z_faktury", zaksieguj_padnie)
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01",
        "--tryb", "offline",
    ) == 1
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "wystawiana"
    assert len(_zapytaj(repo, "SELECT id FROM faktura_sprzedazy WHERE status = 'offline'")) == 2


def test_awaria_przed_wysylka_cofa_plan_do_czekajacego(repo, capsys, monkeypatch):
    """Awaria PRZED wysyłką, po rezerwacji numeru (szkic `robocza`): plan wraca
    do `czeka`, a ponowne wystawienie wznawia TEN SAM numer, bez dziury."""
    from eliczydlo.kontrahenci import bialalista

    def weryfikacja_padnie(*_argumenty, **_nadpisania):
        raise RuntimeError("test: awaria przed KSeF")

    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    monkeypatch.setattr(bialalista, "sprawdz", weryfikacja_padnie)
    with pytest.raises(RuntimeError, match="awaria przed KSeF"):
        _uruchom(
            repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01",
            "--tryb", "offline",
        )
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "czeka"
    assert len(_zapytaj(repo, "SELECT id FROM proba_wysylki_ksef")) == 0
    assert [w["numer"] for w in _zapytaj(repo, "SELECT numer FROM faktura_sprzedazy WHERE status = 'robocza'")] == [
        "FV/2026/2"
    ]

    monkeypatch.undo()
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01",
        "--tryb", "offline",
    ) == 0
    assert "Wystawiono fakturę FV/2026/2" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "wystawiona"


def test_wystaw_z_planu_drukuje_kazde_ostrzezenie_dokladnie_raz(repo, capsys, monkeypatch):
    """Wydruk `faktury wystaw-z-planu` ma komplet ostrzeżeń z wystawienia (biała lista, sekrety, VAT UE, termin,
    limit zwolnienia, plik UPO), tak jak `faktury wystaw`, i każde tylko raz. Wynik usługi to atrapa z jedną treścią
    na ostrzeżenie: sprawdzamy wydruk, a nie wystawienie."""
    from types import SimpleNamespace

    from eliczydlo.klienci import polecenia as klienci_polecenia

    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    wystawienie = SimpleNamespace(
        numer="FV/2026/2",
        status="wystawiona",
        nr_ksef=None,
        # Wydruk czyta z bazy termin dosyłki, więc id musi wskazywać istniejącą fakturę (tu FV/2026/1).
        faktura_id=1,
        sciezka_upo=None,
        ostrzezenia_bialej_listy=("BIALA-LISTA-1",),
        ostrzezenia_bezpieczenstwa=("SEKRET-1",),
        ostrzezenia_vat_ue=("VATUE-1",),
        ostrzezenia_terminu=("TERMIN-1",),
        ostrzezenia_limitu_vat=("LIMIT-1",),
        ostrzezenie_pliku_upo="UPO-1",
    )
    wynik = SimpleNamespace(
        wystawienie=wystawienie,
        sciezka_pdf=None,
        odmowa_kpir=None,
        nie_dokonczono=None,
        dekret_id=None,
        rejestr_vat_id=None,
        rozrachunek_id=None,
    )
    monkeypatch.setattr(klienci_polecenia, "wystaw_fakture_z_planu", lambda *_a, **_k: wynik)

    _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    )
    wyjscie = capsys.readouterr().out
    for tekst in ("BIALA-LISTA-1", "SEKRET-1", "VATUE-1", "TERMIN-1", "LIMIT-1", "UPO-1"):
        assert wyjscie.count(tekst) == 1, tekst


def _wznow(repo: Path, plan_id: int = 1) -> int:
    return _uruchom(repo, "faktury", "plan", "wznow", "--id", str(plan_id))


def _konfiguracja_ksef(repo: Path) -> None:
    """Adres środowiska testowego, którego wymaga zapytanie o metadane przy
    rozstrzyganiu. Sieci nie ma: `_mock_metadanych` ją zaślepia."""
    with (repo / "config.toml").open("a", encoding="utf-8") as plik:
        plik.write('[sekrety]\nzrodlo = "dpapi"\nkatalog = "sekrety"\n[ksef.srodowiska.test]\nbase_url = "https://mock-ksef.test/api/v2"\n')


def _postarz_otwarta_probe(repo: Path) -> None:
    """Próba starsza niż karencja rozstrzygania (30 min), jak po przerwie w
    pracy. Świeża próba dostaje `nierozstrzygniete`, nie `nie_doszla`."""
    stara = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        polaczenie.execute(
            "UPDATE proba_wysylki_ksef SET rozpoczeto_ts = ? WHERE zakonczono_ts IS NULL",
            (stara,),
        )
        polaczenie.commit()
    finally:
        polaczenie.close()


def _postarz_plan(repo: Path) -> None:
    """Plan `wystawiana` zmieniony dwie godziny temu: poza karencją, więc wystawienie
    nie może już trwać i wznowienie bez próby go przyjmuje."""
    stara = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        polaczenie.execute("UPDATE plan_faktury SET zaktualizowano_ts = ?", (stara,))
        polaczenie.commit()
    finally:
        polaczenie.close()


def _przerwana_wysylka_planu(
    repo: Path, capsys, monkeypatch, *, data_sprzedazy: str = "2026-07-01", data_wystawienia: str = "2026-07-01"
) -> None:
    """Plan 1 w `wystawiana` po zerwaniu połączenia z KSeF w trakcie żądania:
    próba otwarta, faktura `robocza` z numerem FV/2026/2. Daty sprzedaży i wystawienia
    można rozdzielić (plan cykliczny: sprzedaż w jednym miesiącu, wystawienie w następnym)."""
    from eliczydlo.ksef import auth as ksef_auth
    from eliczydlo.ksef import wyslij as ksef_wyslij

    def zerwanie(*_argumenty, **_nadpisania):
        raise RuntimeError("test: zerwanie połączenia z KSeF")

    _konfiguracja_ksef(repo)
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    monkeypatch.setattr(ksef_auth, "uwierzytelnij", lambda *_a, **_k: object())
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(zerwanie))
    with pytest.raises(RuntimeError, match="zerwanie"):
        _uruchom(
            repo, "faktury", "wystaw-z-planu", "--plan", "1",
            "--data-wystawienia", data_wystawienia, "--data-sprzedazy", data_sprzedazy,
        )
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "wystawiana"
    assert _zapytaj(repo, "SELECT status FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]["status"] == "robocza"
    assert len(_zapytaj(repo, "SELECT id FROM proba_wysylki_ksef WHERE zakonczono_ts IS NULL")) == 1
    _postarz_otwarta_probe(repo)
    capsys.readouterr()


def _metadane_naszej_faktury(repo: Path) -> list[dict]:
    """Odpowiedź KSeF o FV/2026/2 ze skrótem naszego XML (`invoiceHash`, base64 z SHA-256). Bez zgodnego skrótu
    program nie uznaje faktury za naszą i zostawia próbę nierozstrzygniętą."""
    faktura = _zapytaj(repo, "SELECT sciezka_xml FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]
    skrot = base64.b64encode(hashlib.sha256(Path(faktura["sciezka_xml"]).read_bytes()).digest()).decode("ascii")
    return [
        {
            "invoiceNumber": "FV/2026/2",
            "ksefNumber": _KSEF_NUMBER,
            "seller": {"nip": NIP_TESTOWY},
            "invoiceHash": skrot,
        }
    ]


def test_wznow_odmawia_planu_spoza_wystawiana(repo, capsys):
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    assert _wznow(repo) == 1
    assert "wystawiana" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "czeka"


def test_wznow_offline_domyka_ksiegi_bez_wysylki(repo, capsys, monkeypatch):
    """Awaria po wysyłce offline: faktura `offline` już istnieje, zaksięgowanie
    przychodu padło, więc plan zostaje `wystawiana`. Wznowienie domyka księgi tej
    samej faktury, plan dostaje jej numer i nic nie idzie do KSeF."""
    from eliczydlo.bledy import KpirError
    from eliczydlo.ksef import wyslij as ksef_wyslij
    from eliczydlo.uslugi import faktury as uslugi_faktury

    def zaksieguj_padnie(*_argumenty, **_nadpisania):
        raise KpirError("test: zaksięgowanie przychodu padło po wystawieniu")

    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    monkeypatch.setattr(uslugi_faktury, "zaksieguj_przychod_z_faktury", zaksieguj_padnie)
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01",
        "--tryb", "offline",
    ) == 1
    capsys.readouterr()
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "wystawiana"
    monkeypatch.undo()
    _postarz_plan(repo)
    # PDF offline bez numeru KSeF wymaga certyfikatu KOD II (`pdf_bez_kodu_ii`). Scena go wczytuje przed
    # wznowieniem, więc domknięcie kończy się PDF-em, a nie odmową. Przed wystawieniem certyfikatu nie było.
    monkeypatch.setattr(
        uslugi_faktury, "wczytaj_certyfikat_offline_ksef",
        lambda _cfg, _srodowisko: CertyfikatOffline(
            klucz=ec.generate_private_key(ec.SECP256R1()), numer_seryjny="5EF1A2B3"
        ),
    )

    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 0
    assert wyslano == []
    assert "Plan nr 1 (stan: wystawiona)" in capsys.readouterr().out
    plan = _zapytaj(repo, "SELECT status, faktura_id, numer FROM plan_faktury")[0]
    faktura = _zapytaj(repo, "SELECT id, status FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]
    assert plan["status"] == "wystawiona" and plan["numer"] == "FV/2026/2"
    assert plan["faktura_id"] == faktura["id"]
    assert faktura["status"] == "offline"
    assert len(_zapytaj(
        repo,
        "SELECT id FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
        faktura["id"],
    )) == 1


def test_wznow_robocza_bez_proby_wraca_do_czeka_z_tym_samym_numerem(repo, capsys, monkeypatch):
    """Przerwanie po rezerwacji numeru, przed próbą KSeF: szkic `robocza` ma numer
    przydzielony trwale. Wznowienie cofa plan do `czeka` bez zmiany numeru i nie
    wysyła nic."""
    from eliczydlo.kontrahenci import bialalista
    from eliczydlo.ksef import wyslij as ksef_wyslij

    def weryfikacja_padnie(*_argumenty, **_nadpisania):
        raise RuntimeError("test: awaria przed KSeF")

    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    monkeypatch.setattr(bialalista, "sprawdz", weryfikacja_padnie)
    with pytest.raises(RuntimeError, match="awaria przed KSeF"):
        _uruchom(
            repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01",
            "--tryb", "offline",
        )
    monkeypatch.undo()
    # Stan po przerwaniu między powiązaniem a próbą: plan `wystawiana` z fakturą
    # szkicu, bez otwartej próby.
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        uslugi_kartoteka.oznacz_wystawiana(polaczenie, 1, kontekst=kontekst_testowy("test"))
        uslugi_kartoteka.zwiaz_plan_z_faktura(polaczenie, 1, "FV/2026/2")
    finally:
        polaczenie.close()
    _postarz_plan(repo)

    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 0
    assert wyslano == []
    assert "nie dotarła do KSeF" in capsys.readouterr().out
    plan = _zapytaj(repo, "SELECT status, faktura_id FROM plan_faktury")[0]
    assert plan["status"] == "czeka" and plan["faktura_id"] is None
    assert [w["numer"] for w in _zapytaj(repo, "SELECT numer FROM faktura_sprzedazy WHERE status = 'robocza'")] == [
        "FV/2026/2"
    ]
    assert len(_zapytaj(repo, "SELECT id FROM proba_wysylki_ksef")) == 0


def test_wznow_nie_doszla_zostaje_wystawiana_ze_szkicem_bez_wysylki(repo, capsys, monkeypatch):
    """KSeF nie zna faktury z przerwanej próby (wynik nie_doszla). Faktura zostaje `robocza` z tym samym numerem.
    Plan z próbą wysyłki nie wraca do `czeka` (82e12ac27): powrót odpięłby fakturę i pozwoliłby wystawić drugą
    sprzedaż tego planu. Plan zostaje `wystawiana` z tą fakturą, nic nie idzie do KSeF, a ponowienie wysyłki
    domyka plan bez nowego numeru."""
    from eliczydlo.ksef import wyslij as ksef_wyslij

    _przerwana_wysylka_planu(repo, capsys, monkeypatch)
    _mock_metadanych(monkeypatch, [])
    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 0
    assert wyslano == []
    faktura = _zapytaj(repo, "SELECT id, status, nr_ksef FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]
    assert faktura["status"] == "robocza" and faktura["nr_ksef"] is None
    plan = _zapytaj(repo, "SELECT status, faktura_id FROM plan_faktury")[0]
    assert plan["status"] == "wystawiana" and plan["faktura_id"] == faktura["id"]
    assert _zapytaj(repo, "SELECT wynik FROM proba_wysylki_ksef")[0]["wynik"] == "blad"


def test_wznow_doszla_domyka_ksiegi_bez_wysylki(repo, capsys, monkeypatch):
    """KSeF ma fakturę z przerwanej próby (wynik doszla). Wznowienie zapisuje numer
    KSeF i domyka księgi (KPiR i rejestr VAT). Plan dostaje numer, faktury nie
    wysyła ponownie."""
    from eliczydlo.ksef import wyslij as ksef_wyslij

    _przerwana_wysylka_planu(repo, capsys, monkeypatch)
    _mock_metadanych(monkeypatch, _metadane_naszej_faktury(repo))
    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 0
    assert wyslano == []
    plan = _zapytaj(repo, "SELECT status, numer FROM plan_faktury")[0]
    assert plan["status"] == "wystawiona" and plan["numer"] == "FV/2026/2"
    faktura = _zapytaj(repo, "SELECT id, status, nr_ksef FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]
    assert faktura["status"] == "przyjeta" and faktura["nr_ksef"] == _KSEF_NUMBER
    assert len(_zapytaj(
        repo,
        "SELECT id FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
        faktura["id"],
    )) == 1
    assert len(_zapytaj(
        repo, "SELECT id FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", faktura["id"]
    )) == 1


def test_wznow_domyka_przychod_w_miesiacu_sprzedazy_nie_wystawienia(repo, capsys, monkeypatch):
    """HIGH 1: plan cykliczny za listopad wystawiony 2 grudnia. Przychód PIT to dzień
    sprzedaży (art. 14 ust. 1c), więc wznowienie zapisuje wpis KPiR w LISTOPADZIE, tak jak
    zwykłe wystawienie, a nie w miesiącu wystawienia. Wysyłki nie ma."""
    from eliczydlo.ksef import wyslij as ksef_wyslij

    _przerwana_wysylka_planu(
        repo, capsys, monkeypatch, data_sprzedazy="2026-11-30", data_wystawienia="2026-12-02"
    )
    _mock_metadanych(monkeypatch, _metadane_naszej_faktury(repo))
    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 0
    assert wyslano == []
    faktura = _zapytaj(repo, "SELECT id FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]
    wpis = _zapytaj(
        repo,
        "SELECT miesiac, data_zdarzenia FROM kpir_wpis WHERE zrodlo_typ = 'faktura_sprzedazy' AND zrodlo_id = ?",
        faktura["id"],
    )
    assert len(wpis) == 1
    assert wpis[0]["miesiac"] == "2026-11"
    assert wpis[0]["data_zdarzenia"] == "2026-11-30"


def test_wznow_odmowa_ksiegowania_po_ksef_wraca_wynikiem_bez_wysylki(repo, capsys, monkeypatch):
    """MEDIUM 4: KSeF ma fakturę (doszła), ale miesiąc przychodu jest zamknięty. Odmowa
    księgowania wraca WYNIKIEM (reguła 6), a nie wyjątkiem. Faktura jest w KSeF, więc plan
    zostaje `wystawiana`, a wynik podaje polecenie i nie wysyła ponownie."""
    from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
    from eliczydlo.ksef import wyslij as ksef_wyslij

    _przerwana_wysylka_planu(
        repo, capsys, monkeypatch, data_sprzedazy="2026-07-01", data_wystawienia="2026-07-01"
    )
    _mock_metadanych(monkeypatch, _metadane_naszej_faktury(repo))
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        kpir_zamkniecie.zamknij_miesiac(polaczenie, "2026-07")
    finally:
        polaczenie.close()
    _postarz_plan(repo)
    wpisy_przed = len(_zapytaj(repo, "SELECT id FROM kpir_wpis"))
    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 0
    assert wyslano == []
    # Odmowa niesie dzień przychodu w nawiasie, więc sprawdzam część stałą zdania, a nie cały ciąg.
    wynik = capsys.readouterr().out
    assert "miesiąc 2026-07 (dzień przychodu " in wynik
    assert "jest zamknięty i nie przyjmie nowego wpisu" in wynik
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "wystawiana"
    faktura = _zapytaj(repo, "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]
    assert faktura["status"] == "przyjeta" and faktura["nr_ksef"] == _KSEF_NUMBER
    assert len(_zapytaj(repo, "SELECT id FROM kpir_wpis")) == wpisy_przed


def test_wznow_nierozstrzygniete_zostawia_plan_i_nie_wysyla(repo, capsys, monkeypatch):
    """Świeża próba w karencji (KSeF nie zna faktury jeszcze, ale może znać za chwilę).
    Rozstrzyganie zwraca `nierozstrzygniete`, więc wznowienie odmawia: nie wie, czy faktura
    wyszła, a druga wysyłka byłaby duplikatem. Plan zostaje `wystawiana`."""
    from eliczydlo.ksef import wyslij as ksef_wyslij

    _przerwana_wysylka_planu(repo, capsys, monkeypatch)
    _mock_metadanych(monkeypatch, [])
    # _przerwana_wysylka_planu postarza próbę; cofamy, żeby została w karencji.
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        polaczenie.execute("UPDATE proba_wysylki_ksef SET rozpoczeto_ts = ?", (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),))
        polaczenie.commit()
    finally:
        polaczenie.close()
    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 1
    assert wyslano == []
    assert "zostaje `wystawiana`" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "wystawiana"
    assert _zapytaj(repo, "SELECT status FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]["status"] == "robocza"


def test_wznow_wyslana_bez_numeru_w_sesji_zostawia_plan_i_nie_wysyla(repo, capsys, monkeypatch):
    """Faktura `wyslana` bez numeru KSeF, a sesja nie zna numeru: brak numeru nie dowodzi,
    że faktura nie doszła, więc plan zostaje `wystawiana`. Wysyłki nie ma."""
    from eliczydlo.ksef import wyslij as ksef_wyslij

    _przerwana_wysylka_planu(repo, capsys, monkeypatch)
    _mock_metadanych(monkeypatch, [])
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        # Próba zamknięta (nie otwarta): wznowienie nie rozstrzyga, tylko czyta numer z sesji.
        polaczenie.execute("UPDATE proba_wysylki_ksef SET zakonczono_ts = rozpoczeto_ts, wynik = 'blad'")
        polaczenie.execute("UPDATE faktura_sprzedazy SET status = 'wyslana', ksef_session_ref = 'SESJA-TESTOWA' WHERE numer = 'FV/2026/2'")
        polaczenie.commit()
    finally:
        polaczenie.close()
    zapytano_sesje: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "nr_ksef_z_sesji", lambda *a, **k: zapytano_sesje.append(a) or None)
    # Plan świeży (karencja) odmówiłby wcześniej, zanim dojdzie do pytania sesji; postarzamy go jak w
    # sąsiednich testach, żeby sprawdzana gałąź `nr_ksef is None` faktycznie się wykonała.
    _postarz_plan(repo)
    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 1
    assert zapytano_sesje, "wznowienie nie zapytało sesji KSeF o numer"
    assert wyslano == []
    assert "KSeF nie podał numeru" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "wystawiana"
    faktura = _zapytaj(repo, "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]
    assert faktura["status"] == "wyslana" and faktura["nr_ksef"] is None


def test_wznow_wyslana_z_numerem_z_sesji_domyka_bez_wysylki(repo, capsys, monkeypatch):
    """Faktura `wyslana` bez numeru w bazie, sesja KSeF zna numer: wznowienie zapisuje
    numer, domyka księgi i plan dostaje numer. Wysyłki nie ma."""
    from eliczydlo.ksef import wyslij as ksef_wyslij

    _przerwana_wysylka_planu(repo, capsys, monkeypatch)
    _mock_metadanych(monkeypatch, [])
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        # Próba zamknięta jako `wyslana` (tak zostawia wysyłkę faktura w stanie `wyslana`): wznowienie nie rozstrzyga,
        # tylko czyta numer z sesji, a środowisko PDF-u bierze z tej próby.
        polaczenie.execute("UPDATE proba_wysylki_ksef SET zakonczono_ts = rozpoczeto_ts, wynik = 'wyslana'")
        polaczenie.execute("UPDATE faktura_sprzedazy SET status = 'wyslana', ksef_session_ref = 'SESJA-TESTOWA' WHERE numer = 'FV/2026/2'")
        polaczenie.commit()
    finally:
        polaczenie.close()
    monkeypatch.setattr(ksef_wyslij, "nr_ksef_z_sesji", lambda *a, **k: _KSEF_NUMBER)
    _postarz_plan(repo)
    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 0
    assert wyslano == []
    plan = _zapytaj(repo, "SELECT status, numer FROM plan_faktury")[0]
    assert plan["status"] == "wystawiona" and plan["numer"] == "FV/2026/2"
    faktura = _zapytaj(repo, "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]
    assert faktura["nr_ksef"] == _KSEF_NUMBER


def test_wznow_bez_sieci_przy_wyslana_daje_odmowe_a_nie_slad_stosu(repo, capsys, monkeypatch):
    """LOW 7: faktura `wyslana` bez numeru, a KSeF nieosiągalny (brak sieci). Wznowienie
    kończy się `ODMOWĄ:` i kodem 1, a nie śladem stosu. Stan planu i faktury nietknięty,
    nic nie idzie do KSeF."""
    import httpx

    from eliczydlo.ksef import wyslij as ksef_wyslij

    _przerwana_wysylka_planu(repo, capsys, monkeypatch)
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        polaczenie.execute("UPDATE proba_wysylki_ksef SET zakonczono_ts = rozpoczeto_ts, wynik = 'blad'")
        polaczenie.execute("UPDATE faktura_sprzedazy SET status = 'wyslana', ksef_session_ref = 'SESJA-TESTOWA' WHERE numer = 'FV/2026/2'")
        polaczenie.commit()
    finally:
        polaczenie.close()

    def brak_sieci(*_argumenty, **_nadpisania):
        raise httpx.ConnectError("test: brak sieci")

    _mock_metadanych(monkeypatch, [])
    monkeypatch.setattr(ksef_wyslij, "nr_ksef_z_sesji", brak_sieci)
    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    # Świeży plan odmówiłby wcześniej (karencja), zanim dojdzie do pytania sesji; postarzamy go jak w sąsiednich testach.
    _postarz_plan(repo)
    capsys.readouterr()
    assert _wznow(repo) == 1
    wydruk = capsys.readouterr().out
    assert wydruk.startswith("ODMOWA:")
    assert "Nie udało się zapytać KSeF" in wydruk
    assert "Traceback" not in wydruk
    assert wyslano == []
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "wystawiana"
    faktura = _zapytaj(repo, "SELECT status, nr_ksef FROM faktura_sprzedazy WHERE numer = ?", "FV/2026/2")[0]
    assert faktura["status"] == "wyslana" and faktura["nr_ksef"] is None


def test_wznow_odrzucona_przez_ksef_zostawia_plan_odrzucona_bez_wysylki(repo, capsys, monkeypatch):
    """KSeF odrzucił fakturę (status `odrzucona`). Wznowienie oznacza plan `odrzucona`
    i nie wysyła ponownie: odrzucenie to wynik urzędu, drugie zgłoszenie to duplikat."""
    from eliczydlo.ksef import wyslij as ksef_wyslij

    _przerwana_wysylka_planu(repo, capsys, monkeypatch)
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        polaczenie.execute("UPDATE proba_wysylki_ksef SET zakonczono_ts = rozpoczeto_ts, wynik = 'odrzucona'")
        polaczenie.execute("UPDATE faktura_sprzedazy SET status = 'odrzucona' WHERE numer = 'FV/2026/2'")
        polaczenie.commit()
    finally:
        polaczenie.close()
    _postarz_plan(repo)
    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 0
    assert wyslano == []
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "odrzucona"


def test_wznow_swieza_wystawiana_bez_proby_odmawia_zanim_wystawienie_przerwie_sie(repo, capsys, monkeypatch):
    """MEDIUM 3: plan `wystawiana` z fakturą i bez próby, zmieniony przed chwilą. Wystawienie
    może wciąż trwać (numer, XML, biała lista), więc wznowienie odmawia bez wysyłki."""
    from eliczydlo.ksef import wyslij as ksef_wyslij

    _przerwana_wysylka_planu(repo, capsys, monkeypatch)
    # Stan przed otwarciem próby: faktura `robocza` jest, próby nie ma, plan jest świeży.
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        polaczenie.execute("DELETE FROM proba_wysylki_ksef")
        polaczenie.commit()
    finally:
        polaczenie.close()
    wyslano: list[object] = []
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(lambda *a, **k: wyslano.append(a)))
    assert _wznow(repo) == 1
    assert wyslano == []
    assert "wystawienie może wciąż trwać" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "wystawiana"


def test_zwiazanie_planu_z_faktura_drugi_raz_nie_dopisuje_dziennika(repo, capsys, monkeypatch):
    """LOW 9: `zbuduj_dane` jest wołane dwa razy przy jednym wystawieniu, więc wiązanie planu
    z fakturą idzie dwa razy. Drugie wywołanie na tej samej fakturze ma być bez skutku: jeden
    wpis dziennika, jedno powiązanie."""
    _przerwana_wysylka_planu(repo, capsys, monkeypatch)
    polaczenie = db.polacz(repo / "dane" / "k.db")
    try:
        uslugi_kartoteka.zwiaz_plan_z_faktura(polaczenie, 1, "FV/2026/2")
        uslugi_kartoteka.zwiaz_plan_z_faktura(polaczenie, 1, "FV/2026/2")
    finally:
        polaczenie.close()
    assert len(_zapytaj(
        repo, "SELECT id FROM dziennik_zdarzen WHERE operacja = 'plan_faktury_powiazany'"
    )) == 1


def test_data_wystawienia_nie_przesuwa_daty_sprzedazy(repo, capsys):
    """MEDIUM 6: spóźnione wystawienie zostawia datę sprzedaży z planu (art. 14
    ust. 1c PIT liczy przychód z wcześniejszej daty). Przesuwa ją dopiero jawne
    --data-sprzedazy."""
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-03",
        "--tryb", "offline",
    ) == 0
    # Plan 1 jest już wystawiony, więc drugi plan z tą samą fakturą jest dozwolony.
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "2", "--data-wystawienia", "2026-07-03",
        "--data-sprzedazy", "2026-07-02", "--tryb", "offline",
    ) == 0
    faktury = _zapytaj(repo, "SELECT data_wystawienia, data_sprzedazy FROM faktura_sprzedazy ORDER BY id")
    assert [(w["data_wystawienia"], w["data_sprzedazy"]) for w in faktury][1:] == [
        ("2026-07-03", "2026-07-01"),
        ("2026-07-03", "2026-07-02"),
    ]


def test_zla_data_w_argumencie_to_blad_bez_planu(repo, capsys):
    """MEDIUM 3: zła data w `--data` / `--data-wystawienia` to komunikat BŁĄD,
    kod 1, bez śladu stosu i bez wiersza planu."""
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-13-01") == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-02-31",
        "--tryb", "offline",
    ) == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM plan_faktury")) == 1
    assert _zapytaj(repo, "SELECT status FROM plan_faktury")[0]["status"] == "czeka"
    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data-sprzedazy", "2026-13-01", "--jst", "nie", "--gv", "nie",
    ) == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert _uruchom(repo, "faktury", "cykliczne", "uruchom", "--do", "2026-13-01") == 1
    assert "BŁĄD" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM plan_faktury")) == 1


def test_drugi_plan_na_ta_sama_fakture_odmawia_dopoki_pierwszy_czeka(repo, capsys):
    """Ponowienie `faktury podobna` z tym samym źródłem i datą wystawienia
    dałoby drugi plan tej samej faktury; odmowa zostawia jeden plan."""
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    capsys.readouterr()
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 1
    assert "już czeka" in capsys.readouterr().out
    assert len(_zapytaj(repo, "SELECT id FROM plan_faktury")) == 1


def test_plan_dostaje_entity_id_z_podmiotu_przez_trigger_0054(repo, capsys):
    """Migracja 0054 dodaje trzy triggery `entity_id`; plan wstawiony przez CLI
    ma znacznik podmiotu, a nie pusty tekst."""
    _baza_do_wystawienia(repo, capsys)
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        triggery = {w[0] for w in polaczenie.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
        podmiot = polaczenie.execute("SELECT entity_id FROM podmiot").fetchone()[0]
    finally:
        polaczenie.close()
    assert {
        "trg_pozycja_kartoteki_entity_id",
        "trg_szablon_cykliczny_entity_id",
        "trg_plan_faktury_entity_id",
    } <= triggery
    assert podmiot
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 0
    assert _zapytaj(repo, "SELECT entity_id FROM plan_faktury")[0]["entity_id"] == podmiot


def test_plan_podobnej_od_faktury_sme_niesie_panstwo_sme():
    # Źródło SME (DE, EX z P_19C) przechodzi do planu: wystawienie z planu wtedy
    # sprawdza zwolnienie SME na nowy dzień, a nie wystawia podstawy krajowej.
    zrodlo = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2027/1",
        data_wystawienia=date(2027, 3, 10),
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=NIP_TESTOWY, nazwa="Testowa", adres_l1="ul. A 1", adres_l2="00-001 A"),
        nabywca=Podmiot(nip=NIP_NABYWCY, nazwa="Nabywca", adres_l1="ul. B 2", adres_l2="00-002 B"),
        tryb_vat="zwolniony_113",
        zwolnienie_sme_kraj="DE",
        zwolnienie_sme_ex="PL123456EX",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usluga", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("5000.00"), stawka_vat="zw"
            ),
        ),
    )

    pola = uslugi_kartoteka._plan_z_danych(
        zrodlo, data_wystawienia=date(2027, 6, 1), data_sprzedazy=date(2027, 6, 1)
    )

    assert pola["zwolnienie_sme_kraj"] == "DE"
    assert pola["tryb_vat"] == "zwolniony_113"


def test_plan_podobnej_od_faktury_bez_sme_ma_pusty_kraj_sme():
    zrodlo = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2027/2",
        data_wystawienia=date(2027, 3, 10),
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=NIP_TESTOWY, nazwa="Testowa", adres_l1="ul. A 1", adres_l2="00-001 A"),
        nabywca=Podmiot(nip=NIP_NABYWCY, nazwa="Nabywca", adres_l1="ul. B 2", adres_l2="00-002 B"),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usluga", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("100.00"), stawka_vat="zw"
            ),
        ),
    )

    pola = uslugi_kartoteka._plan_z_danych(
        zrodlo, data_wystawienia=date(2027, 6, 1), data_sprzedazy=date(2027, 6, 1)
    )

    assert pola["zwolnienie_sme_kraj"] is None


@pytest.mark.parametrize(
    ("stawka", "rozlicza", "posrednik"), [("np I", True, None), ("0 WDT", None, False), ("23", None, None)]
)
def test_plan_podobnej_niesie_odpowiedzi_wymagane_przez_formularz(stawka, rozlicza, posrednik):
    # Formularz odmawia np I bez „nabywca rozlicza podatek” i WDT bez „pośrednik”, a przy 23 % odmawia ich podania.
    zrodlo = DaneFaktury(
        jst=False, gv=False,
        numer="FV/2027/3",
        data_wystawienia=date(2027, 3, 10),
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=NIP_TESTOWY, nazwa="Testowa", adres_l1="ul. A 1", adres_l2="00-001 A"),
        nabywca=Podmiot(
            nip="136695976", nazwa="Abnehmer", adres_l1="Str. 2", adres_l2="10115 Berlin", kod_kraju="DE",
            rodzaj_id="vat_ue",
        )
        if stawka != "23"
        else Podmiot(nip=NIP_NABYWCY, nazwa="Nabywca", adres_l1="ul. B 2", adres_l2="00-002 B"),
        tryb_vat="vat",
        nabywca_rozlicza_podatek=rozlicza,
        pozycje=(
            PozycjaFaktury(
                nazwa="Pozycja", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("100.00"), stawka_vat=stawka
            ),
        ),
    )

    pola = uslugi_kartoteka._plan_z_danych(
        zrodlo, data_wystawienia=date(2027, 6, 1), data_sprzedazy=date(2027, 6, 1)
    )

    assert pola["nabywca_rozlicza_podatek"] is rozlicza
    assert pola["vat_ue_posrednik"] is posrednik


def test_plan_podobnej_nie_niesie_jst_i_gv_ze_zrodla():
    # Stara faktura ma w XML „nie” wpisane przez program bez pytania, więc plan nie kopiuje odpowiedzi ani Podmiot3.
    # Odpowiedź podaje właściciel przy zapisie planu (test_kartoteka_znaczniki_podobnej).
    zrodlo = DaneFaktury(
        jst=True, gv=True,
        podmiot3=(
            PodmiotTrzeci(rola=8, nip="1234563218", nazwa="Szkoła Gminna"),
            PodmiotTrzeci(rola=10, nip="1234567890", nazwa="Członek"),
        ),
        numer="FV/2027/4",
        data_wystawienia=date(2027, 3, 10),
        data_sprzedazy=date(2027, 3, 10),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(nip=NIP_TESTOWY, nazwa="Testowa", adres_l1="ul. A 1", adres_l2="00-001 A"),
        nabywca=Podmiot(nip=NIP_NABYWCY, nazwa="Gmina", adres_l1="ul. B 2", adres_l2="00-002 B"),
        tryb_vat="vat",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usluga", ilosc=Decimal("1"), jm="szt", cena_netto=Decimal("100.00"), stawka_vat="23"
            ),
        ),
    )

    pola = uslugi_kartoteka._plan_z_danych(
        zrodlo, data_wystawienia=date(2027, 6, 1), data_sprzedazy=date(2027, 6, 1)
    )

    assert not {"jst", "jst_nip", "jst_nazwa", "gv", "gv_nip", "gv_nazwa"} & set(pola)


def test_cena_ujemna_pozycji_odmowa_bez_zmiany_kartoteki_i_dziennika(conn):
    """Ujemna cena z `pozycje cena` nie wchodzi do kartoteki: ta sama granica co przy dodaniu pozycji.
    Cena 50,00 zostaje, a w dzienniku nie ma wpisu zmiany ceny."""
    pozycja_id = uslugi_kartoteka.dodaj_pozycje(
        conn, nazwa="Hosting", jm="mies", cena_netto="50.00", stawka_vat="23",
        zalacznik_15=False, kontekst=kontekst_testowy("dodaj"),
    )
    with pytest.raises(ValueError, match="Cena netto nie może być ujemna"):
        uslugi_kartoteka.ustaw_cene(conn, pozycja_id, "-50", kontekst=kontekst_testowy("cena"))
    assert fak_kartoteka.pozycja_po_id(conn, pozycja_id).cena_netto == Decimal("50.00")
    assert conn.execute(
        "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'pozycja_kartoteki_cena'"
    ).fetchone()[0] == 0


def test_szablon_zapisuje_nip_dziesiecioma_cyframi_i_odmawia_zlego_trybu(conn):
    """Szablon z NIP-em z kreskami zapisuje się jako 5260001246 (dziesięć cyfr: 526-000-12-46).
    NIP o złej długości, zwolnienie z art. 113 z pozycją 23 i tryb vat z pozycją zw to odmowa
    zapisu, bez wiersza w szablon_cykliczny."""
    szablon_id = _szablon(conn, nabywca_nip="526-000-12-46")
    assert fak_kartoteka.szablon_po_id(conn, szablon_id).nabywca_nip == "5260001246"
    with pytest.raises(ValueError, match="10 cyfr"):
        _szablon(conn, nabywca_nip="12345")
    with pytest.raises(ValueError, match="stawkę 'zw'"):
        _szablon(conn, pozycje=(_wiersz(stawka="23"),))
    with pytest.raises(ValueError, match="nie może mieć pozycji ze stawką 'zw'"):
        _szablon(conn, tryb_vat="vat", pozycje=(_wiersz(stawka="zw"),))
    assert conn.execute("SELECT count(*) FROM szablon_cykliczny").fetchone()[0] == 1


def test_plan_podobnej_z_faktury_w_walucie_albo_oss_odmawia_zapisu(repo, capsys):
    """C214#5: waluta i OSS czytane z tabel faktury, nie z XML (`odtworz` nie niesie waluty, więc
    bez tego sprawdzenia plan z faktury w euro wystawiłby złotówki z kwotami w euro). Faktura w EUR
    i faktura z pozycją OSS to odmowa zapisu przed numerem planu: zero wierszy w `plan_faktury`."""
    _baza_do_wystawienia(repo, capsys)
    capsys.readouterr()
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        polaczenie.execute("UPDATE faktura_sprzedazy SET waluta = 'EUR' WHERE numer = 'FV/2026/1'")
        polaczenie.commit()
    finally:
        polaczenie.close()
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 1
    assert "walucie obcej albo w procedurze OSS" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT count(*) AS n FROM plan_faktury")[0]["n"] == 0

    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        polaczenie.execute("UPDATE faktura_sprzedazy SET waluta = 'PLN' WHERE numer = 'FV/2026/1'")
        polaczenie.execute(
            "UPDATE pozycja_faktury_sprzedazy SET oss_rodzaj = 'wsto' "
            "WHERE faktura_id = (SELECT id FROM faktura_sprzedazy WHERE numer = 'FV/2026/1')"
        )
        polaczenie.commit()
    finally:
        polaczenie.close()
    assert _uruchom(repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie") == 1
    assert "walucie obcej albo w procedurze OSS" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT count(*) AS n FROM plan_faktury")[0]["n"] == 0


def test_szablon_z_kartoteki_wozi_cene_z_chwili_zapisu(repo, capsys):
    """Migawka ceny: szablon z `--z-kartoteki` zapisuje cenę z chwili zapisu. Zmiana ceny w kartotece
    po zapisie nie wchodzi do planu z `cykliczne uruchom`, a na fakturę idzie cena z planu.
    Oczekiwane liczone ręcznie: pozycja z kartoteki 120,00 netto, ilość 1, plan ma 120,00, a nie 99,00."""
    assert _uruchom(
        repo, "bank", "rachunek", "dodaj", "--waluta", "PLN", "--nazwa", "Firma Testowa",
        "--iban", IBAN_WLASNY, "--domyslny",
    ) == 0
    assert _uruchom(
        repo, "kpir", "remanent", "--rok", "2026", "--data", "2026-01-01",
        "--wartosc", "0", "--spis-pusty",
    ) == 0
    assert _uruchom(
        repo, "pozycje", "dodaj", "--nazwa", "Media wspólne", "--jm", "mies",
        "--cena", "120.00", "--stawka", "23",
    ) == 0
    assert _uruchom(
        repo, "faktury", "cykliczne", "dodaj", "--nazwa", "Najem biura",
        "--nip", NIP_NABYWCY, "--nazwa-nabywcy", "Najemca Sp. z o.o.",
        "--adres-l1", "ul. Najemcy 2", "--adres-l2", "00-002 Warszawa",
        "--tryb-vat", "vat", "--miejsce", "Warszawa",
        "--sprzedawca-adres-l1", "ul. Własna 1", "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--termin-dni", "7", "--gtu", "12,01", "--tp",
        "--z-kartoteki", "1:1",
        "--pozycja", "Najem biura:1:mies:3000.00:23",
        "--co-ile-miesiecy", "1", "--dzien", "5", "--od", "2026-02-05", "--jst", "nie", "--gv", "nie",
    ) == 0
    assert _uruchom(repo, "pozycje", "cena", "--id", "1", "--cena", "99.00") == 0
    capsys.readouterr()

    assert _uruchom(repo, "faktury", "cykliczne", "uruchom", "--do", "2026-03-31") == 0
    plany = _zapytaj(repo, "SELECT pozycje FROM plan_faktury ORDER BY id")
    assert len(plany) == 2
    pozycje = json.loads(plany[0]["pozycje"])
    assert pozycje[1]["nazwa"] == "Media wspólne"
    assert pozycje[1]["cena_netto"] == "120,00"


def test_plan_spolki_bez_okresu_odmawia_przed_numerem(spolka):
    """Data sprzedaży poza każdym okresem obrotowym (księgi mają tylko 2027) odmawia PRZED numerem.
    Bez tej odmowy dekretacja odmówiłaby `ksiegi.okres_nieznany` dopiero po wysyłce do KSeF. Plan zostaje
    `czeka`, a faktura nie powstaje."""
    from eliczydlo.klienci import polecenia

    cfg, conn = spolka
    data = date(2028, 3, 10)
    plan_id = _plan_spolki(conn, data=data)

    with pytest.raises(KsiegiError) as blad:
        polecenia.wystaw_fakture_z_planu(
            cfg,
            conn,
            kontekst=kontekst_testowy("plan spółki bez okresu"),
            plan_id=plan_id,
            tryb="offline",
            data_wystawienia_nadpisana=data,
        )
    assert blad.value.kod == "ksiegi.okres_nieznany"
    assert conn.execute(
        "SELECT status FROM plan_faktury WHERE id = ?", (plan_id,)
    ).fetchone()[0] == "czeka"
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0


def test_inny_plan_nie_przejmuje_szkicu_planu_w_wystawianiu(spolka):
    """Szkic związany z planem w `wystawiana` (FV/2027/1) należy do tego planu. Drugi plan nie podejmuje go
    z nową treścią: odmowa `faktury.szkic_planu` przed zapisem, plan drugi wraca do `czeka`, a szkic zostaje
    `robocza`. Bez poprawki wystawienie offline zmieniłoby szkic na `offline` pod numerem pierwszego planu."""
    from eliczydlo.faktury import numeracja
    from eliczydlo.klienci import polecenia

    cfg, conn = spolka
    wstaw_rachunek_wlasny_domyslny(
        conn, iban="PL27114020040000300201355387", nazwa_banku="mBank",
        wlasciciel_nazwa="Testowa sp. z o.o.",
    )
    data = date(2027, 3, 10)
    plan_a = _plan_spolki(conn, data=data)
    plan_b = _plan_spolki(conn, data=data)
    szkic = numeracja.zarezerwuj_numer(conn, 2027, "FV")
    uslugi_kartoteka.oznacz_wystawiana(conn, plan_a, kontekst=kontekst_testowy("plan A w wystawianiu"))
    uslugi_kartoteka.zwiaz_plan_z_faktura(conn, plan_a, szkic.numer)

    with pytest.raises(FakturyError) as blad:
        polecenia.wystaw_fakture_z_planu(
            cfg,
            conn,
            kontekst=kontekst_testowy("plan B przejmuje szkic"),
            plan_id=plan_b,
            tryb="offline",
            data_wystawienia_nadpisana=data,
        )
    assert blad.value.kod == "faktury.szkic_planu"
    statusy = dict(conn.execute("SELECT id, status FROM plan_faktury").fetchall())
    assert statusy == {plan_a: "wystawiana", plan_b: "czeka"}
    assert conn.execute(
        "SELECT status FROM faktura_sprzedazy WHERE id = ?", (szkic.id,)
    ).fetchone()[0] == "robocza"


def test_wznow_planu_spolki_zostaje_wystawiana_gdy_dekretacja_nie_jest_pelna(spolka, monkeypatch):
    """Dekretacja faktury offline przeszła, ale eksport po zapisie nie. Wynik `dokoncz_dekretacje` niesie
    `nie_dokonczono`, więc wznowienie zostawia plan `wystawiana` z treścią zastrzeżenia, jak tor KPiR.
    Bez poprawki polecenie zapisywało `wystawiona` i zdanie o domkniętych księgach, a błąd eksportu nie
    trafiał do użytkownika."""
    from types import SimpleNamespace

    from eliczydlo.klienci import polecenia
    from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

    cfg, conn = spolka
    data = date(2027, 3, 10)
    faktura_id = _faktura_spolki_bez_ksiegowania(conn, data=data)
    plan_id = _plan_spolki(conn, data=data)
    conn.execute(
        "UPDATE plan_faktury SET status = 'wystawiana', faktura_id = ?, "
        "numer = 'FV/2027/1', zaktualizowano_ts = '2026-12-08T07:00:00Z' "
        "WHERE id = ?",
        (faktura_id, plan_id),
    )
    conn.commit()
    wywolania: list[object] = []

    def dokoncz_z_zastrzezeniem(cfg_, conn_, faktura_id_, *, kontekst, termin):
        wywolania.append(termin)
        return SimpleNamespace(nie_dokonczono="Eksport audytowy nie przeszedł: test.")

    monkeypatch.setattr(uslugi_ksiegi_dokumenty, "dokoncz_dekretacje", dokoncz_z_zastrzezeniem)

    wynik = polecenia.wznow_plan_faktury(
        cfg, conn, plan_id, kontekst=kontekst_testowy("wznowienie planu spółki z niepełnym zapisem")
    )

    assert wywolania, "dekretacja nie została wywołana"
    assert wynik.stan == "wystawiana"
    assert "jest wystawiona offline" in wynik.opis
    assert "zapis nie jest pełny" in wynik.opis
    assert "Eksport audytowy nie przeszedł: test." in wynik.opis
    assert conn.execute(
        "SELECT status FROM plan_faktury WHERE id = ?", (plan_id,)
    ).fetchone()[0] == "wystawiana"


def test_wznow_planu_spolki_w_zamknietym_okresie_podaje_odmowe_bez_terminu(spolka):
    """Dekretacja faktury offline z zamkniętego okresu odmawia (`ksiegi.okres_zamkniety`), a wynik wznowienia
    niesie treść tej odmowy. Nie radzi `dokoncz-ksiegowanie --termin`: to polecenie dekretuje za datę
    sprzedaży, więc odmówi w tym samym okresie. Bez poprawki wynik miał radę z `--termin` i bez treści odmowy."""
    from eliczydlo.klienci import polecenia

    cfg, conn = spolka
    data = date(2027, 3, 10)
    faktura_id = _faktura_spolki_bez_ksiegowania(conn, data=data)
    plan_id = _plan_spolki(conn, data=data)
    conn.execute(
        "UPDATE plan_faktury SET status = 'wystawiana', faktura_id = ?, "
        "numer = 'FV/2027/1', zaktualizowano_ts = '2026-12-08T07:00:00Z' "
        "WHERE id = ?",
        (faktura_id, plan_id),
    )
    conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety'")
    conn.commit()

    wynik = polecenia.wznow_plan_faktury(
        cfg, conn, plan_id, kontekst=kontekst_testowy("wznowienie planu spółki w zamkniętym okresie")
    )

    assert wynik.stan == "wystawiana"
    assert "jest zamknięty" in wynik.opis
    assert "--termin" not in wynik.opis
    assert "jest wystawiona offline" in wynik.opis
    assert conn.execute(
        "SELECT count(*) FROM rejestr_vat_sprzedaz WHERE faktura_sprzedazy_id = ?", (faktura_id,)
    ).fetchone()[0] == 0


# ---------------------------------------------------------------------
# Rodzaj towar/usługa z załącznika nr 15 w kartotece, szablonie, planie i wierszu poleceń
# (art. 99 ust. 3a pkt 2 ustawy o VAT: próg 50 000 zł liczy się z dostaw towarów z tego załącznika)
# ---------------------------------------------------------------------


def test_pozycja_kartoteki_niesie_rodzaj_zal15_do_uzycia(conn):
    """Towar z załącznika nr 15 zapisany w kartotece wraca z definicją i trafia do wiersza użycia
    z tym samym rodzajem. Bez poprawki kartoteka nie ma kolumny `towar_zal15`, a zapis z rodzajem
    odpada na `TypeError` przy dodaniu."""
    pozycja_id = uslugi_kartoteka.dodaj_pozycje(
        conn,
        nazwa="Stal zbrojeniowa",
        jm="kg",
        cena_netto="10.00",
        stawka_vat="23",
        zalacznik_15=True,
        towar_zal15="towar",
        kontekst=kontekst_testowy("dodaj"),
    )

    pozycja = fak_kartoteka.pozycja_po_id(conn, pozycja_id)
    assert pozycja is not None
    assert pozycja.towar_zal15 == "towar"
    wiersz = fak_kartoteka.wiersz_pozycji_z_kartoteki(conn, pozycja_id, "3")
    assert wiersz["towar_zal15"] == "towar"
    assert wiersz["zalacznik_15"] is True


def test_rodzaj_zal15_przy_pozycji_spoza_zalacznika_odmawia_bez_zapisu(conn):
    """Rodzaj towar/usługa przy pozycji spoza załącznika nr 15 to odmowa i zero wierszy w kartotece.
    Bez poprawki odmowy nie ma wcale: zapis z rodzajem nie istnieje."""
    with pytest.raises(NieprawidloweDaneError, match="załącznikiem nr 15"):
        uslugi_kartoteka.dodaj_pozycje(
            conn,
            nazwa="Hosting",
            jm="mies",
            cena_netto="50.00",
            stawka_vat="23",
            zalacznik_15=False,
            towar_zal15="usluga",
            kontekst=kontekst_testowy("dodaj"),
        )
    assert uslugi_kartoteka.lista_pozycji(conn) == ()


def test_szablon_i_plan_z_szablonu_niosa_rodzaj_zal15(conn):
    """Szablon zapisuje rodzaj towar przy pozycji z załącznikiem nr 15, a plan z szablonu przepisuje go
    do wiersza. Bez poprawki szablon odmawia kluczem `towar_zal15` jako nieznanym polem."""
    pozycja = {**_wiersz(nazwa="Stal", cena="1000.00", stawka="23"), "zalacznik_15": True, "towar_zal15": "towar"}
    sz_id = _szablon(conn, tryb_vat="vat", pozycje=(pozycja,))

    szablon = fak_kartoteka.szablon_po_id(conn, sz_id)
    assert szablon is not None
    assert szablon.pozycje[0]["towar_zal15"] == "towar"

    uslugi_kartoteka.przygotuj_plany_cykliczne(
        conn, do_dnia=date(2026, 1, 31), kontekst=kontekst_testowy("uruchom")
    )
    plan = fak_kartoteka.plan_po_id(conn, 1)
    assert plan is not None
    assert plan.pozycje[0]["towar_zal15"] == "towar"


def test_szablon_odmawia_rodzaju_spoza_towar_usluga_z_numerem_pozycji(conn):
    """Wartość rodzaju inna niż `towar`, `usluga` albo brak to odmowa z numerem wiersza; szablon nie
    trafia do bazy. Program nie zgaduje rodzaju."""
    zly = {**_wiersz(nazwa="Stal", cena="1000.00", stawka="23"), "zalacznik_15": True, "towar_zal15": "hurt"}
    with pytest.raises(NieprawidloweDaneError, match="Pozycja 1 szablonu"):
        _szablon(conn, pozycje=(zly,))
    assert conn.execute("SELECT COUNT(*) FROM szablon_cykliczny").fetchone()[0] == 0


def test_rodzaj_usluga_w_zapisie_pozycji_przyjmuja_szablon_i_zaliczka_w_wierszu_polecen():
    """Klucz `rodzaj=usluga` w `--pozycja` działa tak samo poza wystawieniem (szablon, zaliczka, rozliczenie).
    Bez poprawki `_parsuj_pozycje` odmawia go, gdy nie wystawia faktury (`z_rodzajem=False`)."""
    from eliczydlo.__main__ import _parsuj_pozycje

    (pozycja,) = _parsuj_pozycje(["nazwa=Doradztwo ilosc=2 jm=godz cena=100,00 vat=23 zalacznik15=tak rodzaj=usluga"])
    assert pozycja.zalacznik_15 is True
    assert pozycja.towar_zal15 is False
    assert pozycja.wartosc_netto == Decimal("200.00")


def test_plan_podobnej_zapisuje_ilosc_i_cene_z_kropka_jako_dane():
    """Ilość 1.500 i cena 6.459 w planie zapisane jako dane: kropka, bez przecinka. Przecinek jest tylko w formularzu
    i tam go dokłada wystawienie z planu."""
    pozycje = (
        PozycjaFaktury(
            nazwa="Stal", ilosc=Decimal("1.500"), jm="t", cena_netto=Decimal("6.459"), stawka_vat="23",
        ),
    )

    wiersz = uslugi_kartoteka._wiersze_planu_z_pozycji(pozycje)[0]

    assert wiersz["ilosc"] == "1.500"
    assert wiersz["cena_netto"] == "6.459"


def test_wystaw_z_planu_z_kropka_w_danych_liczy_ilosc_razy_cena(repo, capsys):
    """Plan z pozycją 1.500 t po 6.459 zł netto, zapisaną z kropką, wystawia się z tymi wartościami. Czytnik formularza
    odmawia kwoty z kropką i trzema cyframi po niej jako dwuznacznej (1.500, 6.459), więc bez zamiany na tekst
    formularza wystawienie z planu by się nie udało. Ręcznie: 1,500 × 6,459 = 9,6885 zł netto."""
    _baza_do_wystawienia(repo, capsys)
    assert _uruchom(
        repo, "faktury", "podobna", "--faktura", "FV/2026/1", "--data", "2026-07-01", "--jst", "nie", "--gv", "nie",
    ) == 0
    capsys.readouterr()
    pozycja_planu = {
        "nazwa": "Stal", "ilosc": "1.500", "jm": "t", "cena_netto": "6.459", "stawka_vat": "23",
        "zalacznik_15": False, "towar_zal15": None,
    }
    polaczenie = sqlite3.connect(repo / "dane" / "k.db")
    try:
        polaczenie.execute("UPDATE plan_faktury SET pozycje = ? WHERE id = 1", (json.dumps([pozycja_planu]),))
        polaczenie.commit()
    finally:
        polaczenie.close()

    assert _uruchom(
        repo, "faktury", "wystaw-z-planu", "--plan", "1", "--data-wystawienia", "2026-07-01", "--tryb", "offline",
    ) == 0
    pozycje = _zapytaj(
        repo, "SELECT p.ilosc, p.cena_netto, p.wartosc_netto FROM pozycja_faktury_sprzedazy p "
        "JOIN faktura_sprzedazy f ON f.id = p.faktura_id WHERE f.numer = 'FV/2026/2'",
    )
    assert len(pozycje) == 1
    assert Decimal(pozycje[0]["ilosc"]) == Decimal("1.500")
    assert Decimal(pozycje[0]["cena_netto"]) == Decimal("6.459")
    # 1,500 × 6,459 = 9,6885 zł, po zaokrągleniu do grosza (ROUND_HALF_UP) 9,69 zł.
    assert Decimal(pozycje[0]["wartosc_netto"]) == Decimal("9.69")


def test_plan_podobnej_niesie_rodzaj_zal15_z_pozycji_zrodla():
    """Plan z faktury (`faktury podobna`) przepisuje rodzaj towar/usługa z pozycji źródła; brak rodzaju zostaje
    „nie podano”. Bez poprawki wiersz planu nie ma klucza `towar_zal15`, a rodzaj z faktury źródłowej przepada."""
    pozycje = (
        PozycjaFaktury(
            nazwa="Stal", ilosc=Decimal("2"), jm="t", cena_netto=Decimal("30000.00"), stawka_vat="23",
            zalacznik_15=True, towar_zal15=True,
        ),
        PozycjaFaktury(
            nazwa="Montaż", ilosc=Decimal("1"), jm="usł", cena_netto=Decimal("500.00"), stawka_vat="23",
            zalacznik_15=True,
        ),
    )

    wiersze = uslugi_kartoteka._wiersze_planu_z_pozycji(pozycje)

    assert [w["towar_zal15"] for w in wiersze] == ["towar", None]
    assert [w["zalacznik_15"] for w in wiersze] == [True, True]
