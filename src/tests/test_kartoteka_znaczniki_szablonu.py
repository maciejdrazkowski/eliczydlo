"""Odpowiedzi szablonu cyklicznego na JST i GV (Podmiot3) przechodzą do faktury z planu.

Szablon bez odpowiedzi (sprzed migracji 0426) nie wystawia się: odmowa przychodzi PRZED rezerwacją numeru
i mówi, gdzie odpowiedź wpisać. Po uzupełnieniu ten sam plan wystawia się z Podmiot3 z właściwą rolą.
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from lxml import etree

from eliczydlo.bledy import BladFormularzaFakturyError, NieprawidloweDaneError
from eliczydlo.faktury import numeracja
from eliczydlo.faktury.fa3 import buduj_fa3
from eliczydlo.klienci import polecenia
from eliczydlo.uslugi import kartoteka as uslugi_kartoteka
from tests.conftest import kontekst_testowy

# Importy fixtur i pomocnych funkcji z testów szablonu: ta sama konfiguracja, baza i CLI co `test_kartoteka`.
from tests.test_kartoteka import NIP_NABYWCY, _cfg, _uruchom, _zapytaj, conn, repo  # noqa: F401

_POZYCJA = {
    "nazwa": "Najem biura",
    "ilosc": "1",
    "jm": "mies",
    "cena_netto": "3000.00",
    "stawka_vat": "zw",
    "zalacznik_15": False,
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
        pozycje=(dict(_POZYCJA),),
        co_ile_miesiecy=1,
        dzien_wystawienia=5,
        od=date(2026, 1, 5),
        jst=False,
        jst_nip=None,
        jst_nazwa=None,
        gv=False,
        gv_nip=None,
        gv_nazwa=None,
    )
    parametry.update(nadpisania)
    return uslugi_kartoteka.dodaj_szablon(conn, kontekst=kontekst_testowy("szablon"), **parametry)


def _plan_z_szablonu(conn, szablon_id: int) -> int:
    """Przygotowuje plan pierwszego terminu szablonu (5.01.2026) i zwraca jego id."""
    wynik = uslugi_kartoteka.przygotuj_plany_cykliczne(
        conn, do_dnia=date(2026, 1, 5), kontekst=kontekst_testowy("plan cykliczny")
    )
    plany = [plan for wynik_szablonu in wynik if wynik_szablonu.szablon_id == szablon_id for plan in wynik_szablonu.plany]
    assert len(plany) == 1
    return plany[0][1]


def _xml_faktury_z_planu(cfg, conn, plan_id: int) -> etree._Element:
    """XML faktury zbudowanej z planu tą samą drogą co wystawienie: nagłówek planu, odpowiedzi z szablonu,
    `DaneFaktury`, `buduj_fa3`. Numer jest wymagany przez XML, a nie rezerwowany."""
    plan = uslugi_kartoteka.plan_po_id(conn, plan_id)
    pola = uslugi_kartoteka.znaczniki_planu(conn, plan.szablon_id, dict(plan.pola))
    zbuduj_dane, _pozycje = polecenia._przygotuj_dane_z_formularza(
        cfg, nabywca_nip=plan.nabywca_nip, pola=pola, pozycje=list(plan.pozycje), termin=None
    )
    return etree.fromstring(buduj_fa3(zbuduj_dane("FV/2026/1")))


def test_szablon_z_jst_tak_daje_w_xml_podmiot3_z_rola_8(tmp_path, conn):
    cfg = _cfg(tmp_path)
    szablon_id = _szablon(conn, jst=True, jst_nip="1234563218", jst_nazwa="Gmina Testowa")
    plan_id = _plan_z_szablonu(conn, szablon_id)

    xml = _xml_faktury_z_planu(cfg, conn, plan_id)

    assert xml.find(".//{*}Podmiot2/{*}JST").text == "1"
    assert xml.find(".//{*}Podmiot2/{*}GV").text == "2"
    podmiot3 = xml.findall("{*}Podmiot3")
    assert len(podmiot3) == 1
    assert podmiot3[0].find("{*}Rola").text == "8"
    assert podmiot3[0].find("{*}DaneIdentyfikacyjne/{*}NIP").text == "1234563218"
    assert podmiot3[0].find("{*}DaneIdentyfikacyjne/{*}Nazwa").text == "Gmina Testowa"


def test_szablon_z_gv_tak_daje_w_xml_podmiot3_z_rola_10(tmp_path, conn):
    cfg = _cfg(tmp_path)
    szablon_id = _szablon(conn, gv=True, gv_nip="1234563218", gv_nazwa="Członek Grupy Sp. z o.o.")
    plan_id = _plan_z_szablonu(conn, szablon_id)

    xml = _xml_faktury_z_planu(cfg, conn, plan_id)

    assert xml.find(".//{*}Podmiot2/{*}GV").text == "1"
    assert xml.find(".//{*}Podmiot2/{*}JST").text == "2"
    assert xml.find("{*}Podmiot3/{*}Rola").text == "10"


def test_stary_szablon_bez_odpowiedzi_odmawia_przed_numerem_i_wskazuje_miejsce(tmp_path, conn):
    """Szablon sprzed migracji ma NULL w JST i GV. Wystawienie z jego planu odmawia, nie rezerwuje numeru
    i nie zmienia planu: zostaje `czeka`, a komunikat mówi, jaką komendą odpowiedź wpisać."""
    cfg = _cfg(tmp_path)
    szablon_id = _szablon(conn)
    conn.execute("UPDATE szablon_cykliczny SET jst = NULL, gv = NULL WHERE id = ?", (szablon_id,))
    plan_id = _plan_z_szablonu(conn, szablon_id)

    with pytest.raises(BladFormularzaFakturyError) as blad:
        polecenia.wystaw_fakture_z_planu(
            cfg,
            conn,
            kontekst=kontekst_testowy("wystawienie ze starego szablonu"),
            plan_id=plan_id,
            tryb="offline",
            data_wystawienia_nadpisana=date(2026, 1, 5),
        )

    komunikat = str(blad.value)
    assert "JST i GV" in komunikat
    assert f"faktury cykliczne znaczniki --id {szablon_id}" in komunikat
    assert "--jst tak|nie" in komunikat
    assert conn.execute("SELECT status FROM plan_faktury WHERE id = ?", (plan_id,)).fetchone()[0] == "czeka"
    assert conn.execute("SELECT count(*) FROM faktura_sprzedazy").fetchone()[0] == 0
    # Numer nie został zużyty: pierwszy zarezerwowany numer roku to ten sam, co przed odmową.
    assert numeracja.zarezerwuj_numer(conn, 2026, "FV").numer.endswith("/1")


def test_uzupelnienie_odpowiedzi_w_szablonie_odblokowuje_stary_plan(tmp_path, conn):
    """Odpowiedź dopisana do szablonu po przygotowaniu planu wystawia ten plan: `znaczniki_planu` bierze ją
    z szablonu, bo plan z chwili przygotowania jej nie miał."""
    cfg = _cfg(tmp_path)
    szablon_id = _szablon(conn)
    conn.execute("UPDATE szablon_cykliczny SET jst = NULL, gv = NULL WHERE id = ?", (szablon_id,))
    plan_id = _plan_z_szablonu(conn, szablon_id)

    uslugi_kartoteka.ustaw_znaczniki_szablonu(
        conn,
        szablon_id,
        jst=False,
        jst_nip=None,
        jst_nazwa=None,
        gv=True,
        gv_nip="1234563218",
        gv_nazwa="Członek Grupy Sp. z o.o.",
        kontekst=kontekst_testowy("uzupełnienie odpowiedzi"),
    )

    xml = _xml_faktury_z_planu(cfg, conn, plan_id)
    assert xml.find("{*}Podmiot3/{*}Rola").text == "10"


def test_zakladanie_szablonu_bez_odpowiedzi_na_jst_odmawia_bez_zapisu(conn):
    with pytest.raises(NieprawidloweDaneError, match="JST"):
        _szablon(conn, jst=None)
    assert conn.execute("SELECT count(*) FROM szablon_cykliczny").fetchone()[0] == 0


def test_tak_bez_nip_podmiotu_odmawia_przy_edycji_szablonu(conn):
    szablon_id = _szablon(conn)
    with pytest.raises(NieprawidloweDaneError, match="NIP"):
        uslugi_kartoteka.ustaw_znaczniki_szablonu(
            conn,
            szablon_id,
            jst=True,
            jst_nip="",
            jst_nazwa="Gmina Testowa",
            gv=False,
            gv_nip=None,
            gv_nazwa=None,
            kontekst=kontekst_testowy("edycja bez NIP"),
        )
    assert conn.execute("SELECT jst FROM szablon_cykliczny WHERE id = ?", (szablon_id,)).fetchone()[0] == 0


def test_czlonek_gv_z_nip_nabywcy_odmawia_przy_zakladaniu_i_edycji_szablonu(conn):
    """Nabywcą jest grupa VAT, więc członek ma inny NIP. Bez odmowy przy zapisie szablon wchodziłby do kartoteki,
    a każdy plan z niego odmawiałby dopiero przy wystawieniu."""
    with pytest.raises(NieprawidloweDaneError, match="NIP członka nie może być NIP nabywcy"):
        _szablon(conn, gv=True, gv_nip=NIP_NABYWCY, gv_nazwa="Członek Grupy Sp. z o.o.")
    assert conn.execute("SELECT count(*) FROM szablon_cykliczny").fetchone()[0] == 0

    szablon_id = _szablon(conn)
    with pytest.raises(NieprawidloweDaneError, match="NIP członka nie może być NIP nabywcy"):
        uslugi_kartoteka.ustaw_znaczniki_szablonu(
            conn,
            szablon_id,
            jst=False,
            jst_nip=None,
            jst_nazwa=None,
            gv=True,
            gv_nip=NIP_NABYWCY,
            gv_nazwa="Członek Grupy Sp. z o.o.",
            kontekst=kontekst_testowy("członek z NIP nabywcy"),
        )
    assert tuple(conn.execute("SELECT gv, gv_nip FROM szablon_cykliczny WHERE id = ?", (szablon_id,)).fetchone()) == (0, None)


def test_cli_znaczniki_zapisuje_odpowiedzi_i_dziennik(repo):
    assert _uruchom(
        repo, "faktury", "cykliczne", "dodaj", "--nazwa", "Najem biura",
        "--nip", NIP_NABYWCY, "--nazwa-nabywcy", "Najemca Sp. z o.o.",
        "--adres-l1", "ul. Najemcy 2", "--adres-l2", "00-002 Warszawa",
        "--tryb-vat", "vat", "--miejsce", "Warszawa",
        "--sprzedawca-adres-l1", "ul. Własna 1", "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--termin-dni", "7",
        "--pozycja", "Najem biura:1:mies:3000.00:23",
        "--co-ile-miesiecy", "1", "--dzien", "5", "--od", "2026-02-05",
        "--jst", "nie", "--gv", "nie",
    ) == 0

    assert _uruchom(
        repo, "faktury", "cykliczne", "znaczniki", "--id", "1",
        "--jst", "tak", "--jst-nip", "1234563218", "--jst-nazwa", "Gmina Testowa",
        "--gv", "nie",
    ) == 0

    assert tuple(_zapytaj(repo, "SELECT jst, jst_nip, jst_nazwa, gv, gv_nip FROM szablon_cykliczny")[0]) == (
        1, "1234563218", "Gmina Testowa", 0, None,
    )
    assert _zapytaj(repo, "SELECT count(*) AS n FROM dziennik_zdarzen WHERE operacja = 'szablon_cykliczny_znaczniki'")[0]["n"] == 1


def test_zmiana_samego_nip_jst_jest_w_dzienniku(conn):
    """Zmiana tylko NIP jednostki JST (odpowiedź „tak” i nazwa bez zmian) trafia do dziennika przed i po zapisie."""
    szablon_id = _szablon(conn, jst=True, jst_nip="1234563218", jst_nazwa="Gmina Testowa")
    uslugi_kartoteka.ustaw_znaczniki_szablonu(
        conn,
        szablon_id,
        jst=True,
        jst_nip="1234567890",
        jst_nazwa="Gmina Testowa",
        gv=False,
        gv_nip=None,
        gv_nazwa=None,
        kontekst=kontekst_testowy("zmiana samego NIP"),
    )

    przed, po = conn.execute(
        "SELECT dane_przed, dane_po FROM dziennik_zdarzen WHERE operacja = 'szablon_cykliczny_znaczniki'"
    ).fetchone()
    wspolne = {"jst": True, "jst_nazwa": "Gmina Testowa", "gv": False, "gv_nip": None, "gv_nazwa": None}
    assert json.loads(przed) == {**wspolne, "jst_nip": "1234563218"}
    assert json.loads(po) == {**wspolne, "jst_nip": "1234567890"}


def test_cli_znaczniki_bez_odpowiedzi_odmawia(repo, capsys):
    assert _uruchom(
        repo, "faktury", "cykliczne", "dodaj", "--nazwa", "Najem biura",
        "--nip", NIP_NABYWCY, "--nazwa-nabywcy", "Najemca Sp. z o.o.",
        "--adres-l1", "ul. Najemcy 2", "--adres-l2", "00-002 Warszawa",
        "--tryb-vat", "vat", "--miejsce", "Warszawa",
        "--sprzedawca-adres-l1", "ul. Własna 1", "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--termin-dni", "7",
        "--pozycja", "Najem biura:1:mies:3000.00:23",
        "--co-ile-miesiecy", "1", "--dzien", "5", "--od", "2026-02-05",
        "--jst", "nie", "--gv", "nie",
    ) == 0
    capsys.readouterr()

    assert _uruchom(repo, "faktury", "cykliczne", "znaczniki", "--id", "1", "--gv", "nie") == 1
    assert "ODMOWA" in capsys.readouterr().out
    assert _zapytaj(repo, "SELECT jst FROM szablon_cykliczny")[0]["jst"] == 0

