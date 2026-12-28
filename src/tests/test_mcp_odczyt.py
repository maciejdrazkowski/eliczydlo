"""Serwer MCP `eliczydlo mcp`: wyłącznie odczyty.

Rejestr narzędzi, odmowy i zamiana wyniku na JSON nie potrzebują pakietu
`mcp`, bo serwer importuje go dopiero w `uruchom`. Testy stdio uruchamiają
serwer tak, jak robi to klient MCP (`python -m eliczydlo --config ... mcp`),
i rozmawiają z nim przez protokół MCP. Pakiet `mcp` jest wymagany: w CI jego
brak to błąd importu, a nie cicho pominięty test protokołu.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

import anyio
import pytest

from eliczydlo.bledy import BazaError, BladProgramuError, KonfiguracjaError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.faktury import widok as faktury_widok
from eliczydlo.klienci import polecenia, sesja, zdalne
from eliczydlo.mcp import serwer
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import (
    NIP_TESTOWY,
    NIP_TESTOWY_SPOLKA,
    oznacz_podmiot,
    oznacz_profil_vat,
    zasiej_zbieg_tytulow,
)

MIESIAC = "2026-03"
ROK = 2026
#: Kontrahent fikcyjny z rachunkiem sprawdzonym na białej liście (suma kontrolna NIP-u zgodna).
NIP_KONTRAHENTA = "1234563218"
RACHUNEK_KONTRAHENTA = "61109010140000071219812874"

#: Argumenty testowe. Wywołanie bezpośrednie dostaje je pozycyjnie, serwer
#: dostaje je jako słownik z nazwami argumentów z rejestru.
ARGUMENTY = {
    "pulpit": (ROK,),
    "kpir_wiersze": (ROK,),
    "vat_sprzedaz": (ROK,),
    "vat_zakup": (ROK,),
    "podatki_zaliczka": (MIESIAC,),
    "skrzynka_pracy": (MIESIAC,),
    "kontrahenci": (),
}


def _zapisz_config(katalog: Path, *, nip: str = NIP_TESTOWY, forma: str = "jdg", dodatek: str = "") -> Path:
    (katalog / "dane").mkdir(exist_ok=True)
    (katalog / "biezace").mkdir(exist_ok=True)
    config = katalog / "config.toml"
    config.write_text(
        f'[firma]\nnip = "{nip}"\nnazwa = "Testowa"\nforma_prawna = "{forma}"\n'
        "[podatnik]\n"
        'imie = "Jan"\nnazwisko = "Kowalski"\n'
        'data_urodzenia = "1990-01-01"\nemail = "test@example.com"\n'
        "[dzialalnosc]\ndata_rozpoczecia = 2026-01-01\n"
        '[sciezki]\nbaza_danych = "dane/k.db"\neksport = "dane/eksport"\n'
        'biezace = "biezace"\n'
        '[ksef]\nsrodowisko_domyslne = "test"\n'
        '[jpk]\nkod_urzedu_skarbowego = "0202"\n'
        "[baza]\nmigracja_przy_starcie = true\n"
        '[sekrety]\nzrodlo = "dpapi"\n'
        '[harmonogram]\nsystem = "schtasks"\n' + dodatek,
        encoding="utf-8",
        newline="\n",
    )
    return config


def _skrot(sciezka: Path) -> str:
    return hashlib.sha256(sciezka.read_bytes()).hexdigest()


def _dane_fikcyjne(conn: sqlite3.Connection, katalog: Path) -> None:
    """Fikcyjne wiersze: faktura sprzedaży, faktura zakupu, profil podatkowy i zbieg
    tytułów dla zaliczki (bez profilu zaliczka odmawia). Ścieżki plików leżą pod
    `katalog`, żeby test mógł sprawdzić, że do wyniku nie wychodzą."""
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, status, "
        "data_wystawienia, sprzedawca_nip, nabywca_nip, nabywca_nazwa, brutto, "
        "sciezka_pdf) VALUES ('FV/2026/1', ?, 1, 'przyjeta', '2026-03-10', ?, ?, "
        "'Fikcyjny Odbiorca', '123.00', ?)",
        (ROK, NIP_TESTOWY, NIP_TESTOWY_SPOLKA, str(katalog / "pdf" / "FV-2026-1.pdf")),
    )
    # Wpis KPiR na przychód 1000,00 zł (kol. 11) z marca: jedyny wiersz księgi roku.
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa, "
        "kol7_adres, kol8_opis, kol9_wartosc_sprzedanych_towarow, kol10_pozostale_przychody, "
        "kol11_razem_przychod, zrodlo_typ, miesiac_zamkniety) VALUES "
        "(?, 1, '2026-03', '2026-03-10', 'RECZNY/1', 'Fikcyjny Odbiorca', 'ul. Fikcyjna 1', "
        "'Usługa fikcyjna', '0.00', '1000.00', '1000.00', 'dowod_wewnetrzny', 0)",
        (ROK,),
    )
    # Kartoteka kontrahentów z rachunkiem, który na białej liście jest przypisany do NIP-u.
    conn.execute(
        "INSERT INTO kontrahenci_cache (nip, nazwa, adres, data_zapisu, status_vat) VALUES "
        "(?, 'Fikcyjny Kontrahent', 'ul. Fikcyjna 2, 00-001 Testowo', '2026-03-10', 'Czynny')",
        (NIP_KONTRAHENTA,),
    )
    conn.execute(
        "INSERT INTO weryfikacja_rachunku (nip, rachunek, rachunek_znormalizowany, data_sprawdzenia, "
        "przypisany, request_id, request_datetime) VALUES (?, ?, ?, '2026-03-10', 1, "
        "'REQ-FIKCYJNY-1', '2026-03-10T10:00:00+01:00')",
        (NIP_KONTRAHENTA, RACHUNEK_KONTRAHENTA, RACHUNEK_KONTRAHENTA),
    )
    # Faktura zakupu w kwarantannie: nie przeszła walidacji XSD, więc nie wchodzi do rejestru.
    conn.execute(
        "INSERT INTO faktura_zakupu (nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, "
        "nabywca_nip, data_wystawienia, data_przyjecia_ksef, data_nadania_numeru, "
        "data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml, status_walidacji_xsd, "
        "bledy_walidacji_xsd) VALUES ('KSEF-FIKCYJNY-2', 'ZK/2', ?, 'Fikcyjny Dostawca', ?, "
        "'2026-03-06', '2026-03-06', '2026-03-06', '2026-03-06', '100.00', '23.00', '123.00', "
        "'PLN', ?, 'blad', 'Fikcyjny błąd XSD')",
        (NIP_TESTOWY_SPOLKA, NIP_TESTOWY, str(katalog / "xml" / "ZK-2.xml")),
    )
    conn.execute(
        "INSERT INTO faktura_zakupu (nr_ksef, numer_faktury, sprzedawca_nip, "
        "sprzedawca_nazwa, nabywca_nip, data_wystawienia, data_przyjecia_ksef, "
        "data_nadania_numeru, data_trwalego_zapisu, netto, vat, brutto, waluta, "
        "sciezka_xml, status_walidacji_xsd) VALUES ('KSEF-FIKCYJNY-1', 'ZK/1', ?, 'Fikcyjny Dostawca', ?, "
        "'2026-03-05', '2026-03-05', '2026-03-05', '2026-03-05', '100.00', '23.00', "
        "'123.00', 'PLN', ?, 'ok')",
        (NIP_TESTOWY_SPOLKA, NIP_TESTOWY, str(katalog / "xml" / "ZK-1.xml")),
    )
    oznacz_profil_vat(conn, kod_urzedu_skarbowego="0202", nazwa_urzedu="Urząd Skarbowy w Bolesławcu")
    zasiej_zbieg_tytulow(conn)


def _dopisz_fakture(conn: sqlite3.Connection, numer: str, nr_w_roku: int, pdf: Path) -> None:
    """Faktura sprzedaży o tej samej postaci co w `_dane_fikcyjne`, z innym numerem."""
    conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, status, "
        "data_wystawienia, sprzedawca_nip, nabywca_nip, nabywca_nazwa, brutto, "
        "sciezka_pdf) VALUES (?, ?, ?, 'przyjeta', '2026-03-10', ?, ?, "
        "'Fikcyjny Odbiorca', '123.00', ?)",
        (numer, ROK, nr_w_roku, NIP_TESTOWY, NIP_TESTOWY_SPOLKA, str(pdf)),
    )


def _zaloz_baze(cfg: Konfiguracja, *, z_danymi: bool) -> Path:
    """Baza podmiotu z configu, zakładana jak po `eliczydlo serwis migruj`.
    Serwer MCP bazy nie zakłada, więc testy zakładają ją tutaj."""
    sciezka = cfg.sciezka("baza_danych")
    conn = db.polacz(sciezka)
    try:
        db.migruj(conn)
        oznacz_podmiot(conn, NIP_TESTOWY)
        if z_danymi:
            _dane_fikcyjne(conn, sciezka.parent)
    finally:
        conn.close()
    return sciezka


def _cfg_z_baza(tmp_path: Path, *, z_danymi: bool = False) -> Konfiguracja:
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    _zaloz_baze(cfg, z_danymi=z_danymi)
    return cfg


def test_rejestr_zawiera_tylko_odczyty_lokalne():
    opisy = serwer.opis_narzedzi()
    assert opisy, "Lista narzędzi MCP nie może być pusta"
    assert {opis["name"] for opis in opisy} == {n.nazwa for n in serwer.NARZEDZIA}
    for narzedzie in serwer.NARZEDZIA:
        assert narzedzie.adapter in zdalne.ODCZYTY_LOKALNE
        assert narzedzie.adapter not in zdalne.ZAPISY


def test_adapter_spoza_odczytow_odmawia_przed_funkcja():
    with pytest.raises(BladProgramuError) as odmowa:
        serwer._adapter_odczytu("dodaj_rachunek")
    assert odmowa.value.kod == "mcp.adapter_poza_odczytami"


def test_nieznane_narzedzie_odmawia_z_lista_dostepnych():
    with pytest.raises(BladProgramuError) as odmowa:
        serwer._narzedzie("zapisz_fakture")
    assert odmowa.value.kod == "mcp.narzedzie_nieznane"
    assert "pulpit" in str(odmowa.value)


def test_argumenty_odmawiaja_nadmiarowe_brakujace_i_zle_typy():
    pulpit = serwer._narzedzie("pulpit")
    assert serwer._argumenty(pulpit, {"rok": 2026}) == [2026]
    with pytest.raises(NieprawidloweDaneError) as nadmiar:
        serwer._argumenty(pulpit, {"rok": 2026, "zapis": 1})
    assert nadmiar.value.kod == "mcp.argument_nadmiarowy"
    with pytest.raises(NieprawidloweDaneError) as zly_typ:
        serwer._argumenty(pulpit, {"rok": "2026"})
    assert zly_typ.value.kod == "mcp.argument_typ"
    with pytest.raises(NieprawidloweDaneError) as brak:
        serwer._argumenty(pulpit, None)
    assert brak.value.kod == "mcp.argument_brak"


def test_kwota_wychodzi_jako_napis_a_nie_liczba():
    assert serwer._do_json(Decimal("1234.50")) == "1234.50"
    with pytest.raises(BladProgramuError) as odmowa:
        serwer._do_json(Decimal("NaN"))
    assert odmowa.value.kod == "mcp.wynik_kwota"


def test_wynik_niesie_nazwe_pliku_a_nie_sciezke():
    wiersz = faktury_widok.WierszFaktury(
        id=1,
        numer="FV/2026/1",
        data_wystawienia="2026-03-10",
        nabywca_nazwa=None,
        nabywca_nip=None,
        brutto=None,
        status="przyjeta",
        status_opis="przyjęta",
        nr_ksef=None,
        sciezka_pdf="/srv/ksiegi/pdf/FV-2026-1.pdf",
    )
    wynik = serwer._do_json(wiersz)
    assert wynik["sciezka_pdf"] == "FV-2026-1.pdf"
    assert wynik["numer"] == "FV/2026/1"


def test_komunikat_odmowy_nie_niesie_sciezek(tmp_path):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    odmowa = BazaError(
        "Plik bazy nie ma: /srv/ksiegi/dane/k.db. Sprawdź C:\\Ksiegi\\config.toml.",
        kod="baza.baza_nieprzygotowana",
    )
    tekst = serwer._komunikat_odmowy(odmowa, serwer._korzenie(cfg))
    assert tekst.startswith("baza.baza_nieprzygotowana: ")
    assert "/srv" not in tekst
    assert "C:" not in tekst
    assert tekst.count("<ścieżka>") == 2


@pytest.mark.parametrize(
    ("wejscie", "oczekiwane"),
    [
        (
            "Plik C:\\Users\\Jan Kowalski\\Ksiegi\\dane\\k.db nie istnieje",
            "Plik <ścieżka> nie istnieje",
        ),
        ("Brak /home/jan kowalski/k.db", "Brak <ścieżka>"),
        ("Plik .\\dane\\k.db nie istnieje", "Plik <ścieżka> nie istnieje"),
        ("Plik ./dane/k.db nie istnieje", "Plik <ścieżka> nie istnieje"),
        ("Plik ~/ksiegi/k.db nie istnieje", "Plik <ścieżka> nie istnieje"),
        (
            "Plik \\\\serwer\\udział\\k.db nie istnieje",
            "Plik <ścieżka> nie istnieje",
        ),
    ],
)
def test_sciezka_ze_spacja_wzgledna_i_unc_znika_bez_znanego_korzenia(wejscie, oczekiwane):
    assert serwer._bez_sciezek(wejscie) == oczekiwane


def test_sciezka_z_katalogiem_ze_spacja_znika_razem_z_korzeniem(tmp_path):
    """Nazwa konta w katalogu configu (`Jan Kowalski`) nie wychodzi do komunikatu:
    korzeń z configu zjada całą ścieżkę z ogonem, a reguła kształtu nie zostawia
    nazwiska w ogonie."""
    katalog = tmp_path / "Jan Kowalski" / "Ksiegi"
    katalog.mkdir(parents=True)
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(katalog))
    tekst = serwer._bez_sciezek(
        f"Plik bazy nie ma: {katalog / 'dane' / 'k.db'} nie istnieje.",
        serwer._korzenie(cfg),
    )
    assert tekst == "Plik bazy nie ma: <ścieżka> nie istnieje."
    assert "Kowalski" not in tekst
    assert str(tmp_path) not in tekst


def test_numer_faktury_z_ukosnikiem_nie_jest_sciezka():
    assert (
        serwer._bez_sciezek("Faktura FV/2026/1 jest odrzucona")
        == "Faktura FV/2026/1 jest odrzucona"
    )


@pytest.mark.parametrize(
    ("wejscie", "oczekiwane"),
    [
        ("FA/(1)/2026", "FA/(1)/2026"),
        ("VAT 23%/8%", "VAT 23%/8%"),
        ("FV 12 /2026", "FV 12 /2026"),
        ("Brak: /srv/ksiegi/k.db", "Brak: <ścieżka>"),
    ],
)
@pytest.mark.parametrize(
    ("wejscie", "oczekiwane"),
    [
        ("Brak //nas/udział/k.db", "Brak <ścieżka>"),
        ("Brak file:///srv/ksiegi/k.db", "Brak file:<ścieżka>"),
    ],
)
def test_sciezka_z_wieloma_ukosnikami_na_poczatku_znika(wejscie, oczekiwane):
    """Ścieżka sieciowa `//serwer/udział/...` i zapis `file:///...` zaczynają się od kilku ukośników. Dziś drugi
    ukośnik blokuje dopasowanie, więc cała ścieżka wycieka do komunikatu MCP. Po poprawce znika razem z ogonem."""
    assert serwer._bez_sciezek(wejscie) == oczekiwane


def test_ukosnik_po_nawiasie_procencie_i_spacji_nie_jest_sciezka(wejscie, oczekiwane):
    """Numer z ukośnikiem po nawiasie, stawce w procentach albo spacji to nie ścieżka, więc zostaje w komunikacie.
    Ścieżka bezwzględna z kilkoma segmentami po spacji nadal znika. Dziś trzy pierwsze dostają <ścieżka>."""
    assert serwer._bez_sciezek(wejscie) == oczekiwane


def test_odmowa_domenowa_wychodzi_z_kodem_i_bez_sciezki(tmp_path, monkeypatch):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))

    def odmowa(cfg, nazwa, argumenty):
        raise BazaError(
            f"Plik {tmp_path / 'k.db'} nie jest bazą programu.",
            kod="baza.nieczytelna",
        )

    monkeypatch.setattr(serwer, "_wykonaj_narzedzie", odmowa)
    with pytest.raises(ValueError) as blad:
        anyio.run(serwer._odczyt_dla_klienta, cfg, "pulpit", {"rok": ROK})
    assert str(blad.value).startswith("baza.nieczytelna: ")
    assert str(tmp_path) not in str(blad.value)


def test_nieznany_wyjatek_daje_ogolny_komunikat_bez_sciezki(tmp_path, monkeypatch):
    def zepsuty(cfg, nazwa, argumenty):
        raise OSError(f"Brak uprawnień do {tmp_path / 'k.db'}")

    monkeypatch.setattr(serwer, "_wykonaj_narzedzie", zepsuty)
    with pytest.raises(RuntimeError) as blad:
        anyio.run(serwer._odczyt_dla_klienta, None, "pulpit", {"rok": ROK})
    assert str(tmp_path) not in str(blad.value)
    assert "stderr" in str(blad.value)


def test_brak_pliku_bazy_odmawia_i_nie_zaklada_pliku(tmp_path):
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    with pytest.raises(BazaError) as odmowa:
        serwer._wykonaj_narzedzie(cfg, "pulpit", {"rok": ROK})
    assert odmowa.value.kod == "baza.baza_nieprzygotowana"
    assert not cfg.sciezka("baza_danych").exists()


def test_baza_w_starszej_wersji_odmawia_bez_migracji(tmp_path):
    cfg = _cfg_z_baza(tmp_path)
    sciezka = cfg.sciezka("baza_danych")
    conn = db.polacz(sciezka)
    try:
        ostatnia = max(db.zastosowane_migracje(conn))
        conn.execute("DELETE FROM schema_migrations WHERE wersja = ?", (ostatnia,))
    finally:
        conn.close()
    przed = _skrot(sciezka)
    with pytest.raises(BazaError) as odmowa:
        serwer._wykonaj_narzedzie(cfg, "pulpit", {"rok": ROK})
    assert odmowa.value.kod == "baza.baza_nieprzygotowana"
    assert ostatnia in str(odmowa.value)
    assert _skrot(sciezka) == przed


def test_baza_nowsza_niz_program_odmawia(tmp_path, monkeypatch):
    monkeypatch.delenv(db.ZMIENNA_OTWORZ_NOWSZA_BAZE_MIMO_TO, raising=False)
    cfg = _cfg_z_baza(tmp_path)
    sciezka = cfg.sciezka("baza_danych")
    conn = db.polacz(sciezka)
    try:
        conn.execute("INSERT INTO schema_migrations (wersja) VALUES ('9999_przyszla')")
    finally:
        conn.close()
    przed = _skrot(sciezka)
    with pytest.raises(BazaError) as odmowa:
        serwer._wykonaj_narzedzie(cfg, "pulpit", {"rok": ROK})
    assert odmowa.value.kod == "baza.nowsza_niz_program"
    assert _skrot(sciezka) == przed


def test_polaczenie_serwera_odrzuca_zapis_nawet_po_zdjeciu_query_only(tmp_path):
    """Zapis odrzuca `mode=ro` w URI, a nie tylko `PRAGMA query_only`: test
    zdejmuje pragmę i dalej oczekuje błędu zapisu."""
    cfg = _cfg_z_baza(tmp_path)
    conn = sesja.otworz_baze_do_odczytu(cfg)
    try:
        conn.execute("PRAGMA query_only = 0")
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute("UPDATE podmiot SET nazwa = 'Zmieniona' WHERE id = 1")
    finally:
        conn.close()


#: Oczekiwany wynik każdego narzędzia na danych `_dane_fikcyjne` (rok 2026,
#: miesiąc 2026-03): `"wynik"` albo kod odmowy programu. Narzędzie, które nie
#: daje ani wyniku, ani oczekiwanej odmowy, nie przechodzi testu.
OCZEKIWANE_WYNIKI: dict[str, str] = {
    "pulpit": "wynik",
    "kpir_wiersze": "wynik",
    "vat_sprzedaz": "wynik",
    "vat_zakup": "wynik",
    "podatki_zaliczka": "wynik",
    "skrzynka_pracy": "wynik",
    "kontrahenci": "wynik",
}


def test_skrzynka_pracy_z_mcp_liczy_z_kopii_i_mowi_ze_certyfikat_niesprawdzony(tmp_path):
    # MCP działa na tym komputerze i czyta kopię ksiąg bez sekretów serwera, więc certyfikat KSeF nie jest sprawdzony.
    # Powód w `bledy_zrodel` to ten sam tekst, co w pasie okna bez połączenia: musi być prawdziwy w obu.
    cfg = _cfg_z_baza(tmp_path, z_danymi=True)
    wynik = json.loads(serwer._wykonaj_narzedzie(cfg, "skrzynka_pracy", {"okres": MIESIAC}))
    powody = [powod for nazwa, powod in wynik["bledy_zrodel"] if nazwa == "Certyfikat KSeF"]
    assert powody == [uslugi_skrzynka.POWOD_CERTYFIKAT_NIESPRAWDZONY]


@pytest.mark.parametrize("narzedzie", serwer.NARZEDZIA, ids=lambda n: n.nazwa)
def test_kazde_narzedzie_daje_oczekiwany_wynik_jak_wywolanie_bezposrednie(tmp_path, narzedzie):
    cfg = _cfg_z_baza(tmp_path, z_danymi=True)
    sciezka = cfg.sciezka("baza_danych")
    wartosci = ARGUMENTY[narzedzie.nazwa]
    argumenty = {
        argument.nazwa: wartosc
        for argument, wartosc in zip(narzedzie.argumenty, wartosci, strict=True)
    }
    oczekiwany = OCZEKIWANE_WYNIKI[narzedzie.nazwa]
    korzenie = serwer._korzenie(cfg)

    przed = _skrot(sciezka)
    tekst: str | None = None
    odmowa_serwera: BladProgramuError | None = None
    try:
        tekst = serwer._wykonaj_narzedzie(cfg, narzedzie.nazwa, argumenty)
    except BladProgramuError as odmowa:
        odmowa_serwera = odmowa
    assert _skrot(sciezka) == przed, "wywołanie narzędzia zmieniło plik bazy"

    if oczekiwany == "wynik":
        assert odmowa_serwera is None, (
            f"oczekiwano wyniku, narzędzie odmawia: {odmowa_serwera.kod}"
        )
        assert tekst is not None
        assert str(tmp_path) not in tekst
    else:
        assert odmowa_serwera is not None, "oczekiwano odmowy, narzędzie dało wynik"
        assert odmowa_serwera.kod == oczekiwany
        assert str(tmp_path) not in serwer._komunikat_odmowy(odmowa_serwera, korzenie)

    conn = sesja.otworz_baze(cfg, zrodlo="cli", tryb_migracji="wedlug_configu")
    try:
        kontekst = Kontekst.nowy(entity_id=cfg.firma_nip, source="cli", reason="test mcp")
        adapter = getattr(polecenia, narzedzie.adapter)
        wynik = adapter(cfg, conn, *wartosci, kontekst=kontekst)
    except BladProgramuError as odmowa_bezposrednia:
        assert odmowa_serwera is not None, (
            f"serwer nie odmówił, wywołanie bezpośrednie tak: {odmowa_bezposrednia}"
        )
        assert odmowa_serwera.kod == odmowa_bezposrednia.kod
        assert str(odmowa_serwera) == str(odmowa_bezposrednia)
        return
    finally:
        conn.close()
    assert odmowa_serwera is None, f"serwer odmówił, wywołanie bezpośrednie nie: {odmowa_serwera}"
    # Udany wynik MCP idzie przez usuwanie ścieżek (`_bez_sciezek_w_wyniku`), więc porównanie z wywołaniem
    # bezpośrednim musi przejść tę samą drogę; surowy wynik niesie ścieżkę zapisu, której klient nie dostaje.
    assert tekst == json.dumps(serwer._bez_sciezek_w_wyniku(serwer._do_json(wynik), korzenie), ensure_ascii=False)


@pytest.mark.parametrize(
    ("narzedzie", "plik"),
    [("vat_sprzedaz", "FV-2026-1.pdf"), ("vat_zakup", "ZK-1.xml")],
)
def test_rejestr_vat_wypuszcza_nazwe_pliku_bez_katalogu(tmp_path, narzedzie, plik):
    cfg = _cfg_z_baza(tmp_path, z_danymi=True)
    tekst = serwer._wykonaj_narzedzie(cfg, narzedzie, {"rok": ROK})
    assert plik in tekst
    assert str(tmp_path) not in tekst


def test_odczyt_ro_przy_otwartym_pisarzu_wal_widzi_zapis_i_pisarz_pisze_dalej(tmp_path):
    """Pisarz (jak okno) trzyma bazy w WAL, a serwer czyta obok. Czytelnik widzi
    zatwierdzone zapisy, nie widzi niezatwierdzonej transakcji pisarza, a po jego
    zamknięciu pisarz dalej pisze. Puste `-wal` i `-shm` obok bazy to zapisany
    skutek, opisany w docs/MCP-ODCZYT.md; test pilnuje, że nie blokują pisarza."""
    cfg = _cfg_z_baza(tmp_path, z_danymi=True)
    sciezka = cfg.sciezka("baza_danych")
    pdf = tmp_path / "pdf" / "FV.pdf"

    pisarz = db.polacz(sciezka)
    try:
        _dopisz_fakture(pisarz, "FV/2026/2", 2, pdf)
        tekst = serwer._wykonaj_narzedzie(cfg, "vat_sprzedaz", {"rok": ROK})
        assert "FV/2026/2" in tekst

        pisarz.execute("BEGIN IMMEDIATE")
        _dopisz_fakture(pisarz, "FV/2026/3", 3, pdf)
        tekst = serwer._wykonaj_narzedzie(cfg, "vat_sprzedaz", {"rok": ROK})
        assert "FV/2026/3" not in tekst, "czytelnik zobaczył niezatwierdzoną transakcję"
        pisarz.execute("COMMIT")

        tekst = serwer._wykonaj_narzedzie(cfg, "vat_sprzedaz", {"rok": ROK})
        assert "FV/2026/3" in tekst
    finally:
        pisarz.close()

    pisarz = db.polacz(sciezka)
    try:
        _dopisz_fakture(pisarz, "FV/2026/4", 4, pdf)
        zapisane = {
            wiersz[0]
            for wiersz in pisarz.execute("SELECT numer FROM faktura_sprzedazy")
        }
    finally:
        pisarz.close()
    assert {"FV/2026/2", "FV/2026/3", "FV/2026/4"} <= zapisane


@pytest.mark.parametrize(
    ("przygotuj", "kod"),
    [
        ("przeniesiono", "baza.baza_przeniesiona"),
        ("nieczytelna", "baza.nieczytelna"),
        ("brak_podmiotu", "baza.brak_podmiotu"),
        ("niezgodny_podmiot", "baza.niezgodny_podmiot"),
    ],
)
def test_odmowa_bazy_na_prawdziwym_pliku_ma_kod_i_nie_zaklada_pliku(tmp_path, przygotuj, kod):
    """Każda gałąź odmowy z dokumentu działa na prawdziwym pliku bazy (albo na jego braku
    w configu), nie na atrapie, i nie zmienia pliku bazy."""
    if przygotuj == "przeniesiono":
        cfg = core_config.wczytaj(
            sciezka_config=_zapisz_config(
                tmp_path, dodatek='\n[tryb]\nprzeniesiono_na = "https://eliczydlo.example"\n'
            )
        )
        sciezka = cfg.sciezka("baza_danych")
        _zaloz_baze(cfg, z_danymi=False)
    elif przygotuj == "nieczytelna":
        cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
        sciezka = cfg.sciezka("baza_danych")
        sciezka.write_text("to nie jest baza programu\n", encoding="utf-8")
    elif przygotuj == "brak_podmiotu":
        cfg = _cfg_z_baza(tmp_path)
        sciezka = cfg.sciezka("baza_danych")
        conn = db.polacz(sciezka)
        try:
            conn.execute("DELETE FROM podmiot")
        finally:
            conn.close()
    else:
        # Baza należy do NIP-u testowego, config opisuje inną firmę.
        cfg = _cfg_z_baza(tmp_path)
        sciezka = cfg.sciezka("baza_danych")
        cfg = core_config.wczytaj(
            sciezka_config=_zapisz_config(tmp_path, nip=NIP_TESTOWY_SPOLKA)
        )
    przed = _skrot(sciezka)

    with pytest.raises(BazaError) as odmowa:
        serwer._wykonaj_narzedzie(cfg, "pulpit", {"rok": ROK})
    assert odmowa.value.kod == kod
    assert _skrot(sciezka) == przed


def test_kpir_kontrahenci_i_kwarantanna_maja_wartosci_z_danych_fikcyjnych(tmp_path):
    """Wartości policzone ręcznie z `_dane_fikcyjne`: jeden wpis KPiR na 1000,00 zł przychodu
    (kol. 11 i narastająco, bo to jedyny wiersz roku), jeden kontrahent z rachunkiem
    `zweryfikowany` na dzień 2026-03-10, faktura zakupu `blad` w kwarantannie. Gdyby serwer
    zwracał pustą listę albo gubił wiersz, asercje na konkretne wartości padają."""
    cfg = _cfg_z_baza(tmp_path, z_danymi=True)

    kpir = json.loads(serwer._wykonaj_narzedzie(cfg, "kpir_wiersze", {"rok": ROK}))
    assert len(kpir) == 1
    assert kpir[0]["kol11_razem_przychod"] == "1000.00"
    assert kpir[0]["przychod_narastajaco"] == "1000.00"
    assert kpir[0]["kol8_opis"] == "Usługa fikcyjna"

    kontrahenci = json.loads(serwer._wykonaj_narzedzie(cfg, "kontrahenci", {}))
    assert [k["nip"] for k in kontrahenci] == [NIP_KONTRAHENTA]
    assert kontrahenci[0]["nazwa"] == "Fikcyjny Kontrahent"
    assert kontrahenci[0]["rachunki"] == [
        {"rachunek": RACHUNEK_KONTRAHENTA, "stan": "zweryfikowany", "data_sprawdzenia": "2026-03-10"}
    ]

    zakupy = json.loads(serwer._wykonaj_narzedzie(cfg, "vat_zakup", {"rok": ROK}))
    kwarantanna = [z for z in zakupy if z["nr_ksef"] == "KSEF-FIKCYJNY-2"]
    assert len(kwarantanna) == 1
    assert kwarantanna[0]["status_walidacji_xsd"] == "blad"
    assert kwarantanna[0]["brutto"] == "123.00"


def test_spolka_odmawia_kpir_zamiast_pustej_listy(tmp_path):
    """Spółka z o.o. nie ma KPiR: odczyt wierszy KPiR ma odmówić (`KonfiguracjaError`), a nie
    zwrócić pustą listę, którą test porównałby z pustą listą."""
    cfg = core_config.wczytaj(
        sciezka_config=_zapisz_config(tmp_path, nip=NIP_TESTOWY_SPOLKA, forma="sp_zoo")
    )
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        db.migruj(conn)
        oznacz_podmiot(conn, NIP_TESTOWY_SPOLKA)
    finally:
        conn.close()
    with pytest.raises(KonfiguracjaError):
        serwer._wykonaj_narzedzie(cfg, "kpir_wiersze", {"rok": ROK})


def test_brak_pakietu_mcp_daje_komunikat_o_dodatku(tmp_path, monkeypatch, capsys):
    _zapisz_config(tmp_path)
    for nazwa in [n for n in sys.modules if n == "mcp" or n.startswith("mcp.")]:
        monkeypatch.setitem(sys.modules, nazwa, None)
    monkeypatch.setitem(sys.modules, "mcp", None)

    kod = serwer.uruchom(str(tmp_path / "config.toml"))

    assert kod == 1
    blad = capsys.readouterr().err
    assert "wymaga pakietu `mcp`" in blad
    assert "uszkodzona" not in blad and "nie daje się" not in blad


def test_uszkodzona_instalacja_mcp_nie_jest_brakiem_pakietu(tmp_path, monkeypatch, capsys):
    """Pakiet na miejscu, ale bez oczekiwanego elementu: błąd importu z `from ... import`,
    nie `ModuleNotFoundError`. Komunikat ma mówić o zepsutej instalacji, nie o dodatku."""
    import types

    _zapisz_config(tmp_path)
    monkeypatch.setitem(sys.modules, "mcp", types.ModuleType("mcp"))
    monkeypatch.setitem(sys.modules, "mcp.types", types.ModuleType("mcp.types"))
    monkeypatch.setitem(
        sys.modules, "mcp.server.lowlevel", types.ModuleType("mcp.server.lowlevel")
    )

    kod = serwer.uruchom(str(tmp_path / "config.toml"))

    assert kod == 1
    blad = capsys.readouterr().err
    assert "nie daje się z niego wczytać" in blad
    assert "wymaga pakietu" not in blad


def _mcp_wymagany():
    """W CI brak pakietu `mcp` to błąd importu, a nie pominięty test protokołu."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        return importlib.import_module("mcp")
    return pytest.importorskip("mcp")


def _parametry_serwera(config: Path):
    from mcp import StdioServerParameters

    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "eliczydlo", "--config", str(config), "mcp"],
        env=dict(os.environ),
    )


async def _rozmowa(parametry):
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client

    async with stdio_client(parametry) as (odczyt, zapis):
        async with ClientSession(odczyt, zapis) as klient:
            await klient.initialize()
            lista = await klient.list_tools()
            wynik = await klient.call_tool("kpir_wiersze", {"rok": ROK})
            odmowa = await klient.call_tool("podatki_zaliczka", {"miesiac": MIESIAC})
            zapis_odmowa = await klient.call_tool("zapisz_fakture", {})
            return lista, wynik, odmowa, zapis_odmowa


async def _rozmowa_bez_bazy(parametry):
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client

    async with stdio_client(parametry) as (odczyt, zapis):
        async with ClientSession(odczyt, zapis) as klient:
            await klient.initialize()
            return await klient.call_tool("pulpit", {"rok": ROK})


def test_serwer_stdio_lista_bez_zapisow_i_odczyt_rowny_funkcji_z_polecenia(tmp_path):
    _mcp_wymagany()
    cfg = _cfg_z_baza(tmp_path)

    lista, wynik, odmowa, zapis_odmowa = anyio.run(
        _rozmowa, _parametry_serwera(tmp_path / "config.toml")
    )

    nazwy = {narzedzie.name for narzedzie in lista.tools}
    assert nazwy, "tools/list zwróciło pustą listę"
    assert nazwy == {n.nazwa for n in serwer.NARZEDZIA}
    for narzedzie in lista.tools:
        assert narzedzie.annotations is not None
        assert narzedzie.annotations.readOnlyHint is True

    assert not wynik.isError, wynik.content[0].text
    conn = sesja.otworz_baze(cfg, zrodlo="cli", tryb_migracji="wedlug_configu")
    try:
        kontekst = Kontekst.nowy(entity_id=cfg.firma_nip, source="cli", reason="test mcp")
        bezposrednio = polecenia.pobierz_wiersze_ksiegi(cfg, conn, ROK, kontekst=kontekst)
        with pytest.raises(BladProgramuError) as odmowa_bezposrednia:
            polecenia.pobierz_dane_zaliczki(cfg, conn, MIESIAC, kontekst=kontekst)
    finally:
        conn.close()
    assert wynik.content[0].text == json.dumps(
        serwer._do_json(bezposrednio), ensure_ascii=False
    )
    assert odmowa.isError
    assert odmowa.content[0].text == serwer._komunikat_odmowy(odmowa_bezposrednia.value)
    assert str(tmp_path) not in odmowa.content[0].text

    assert zapis_odmowa.isError
    assert "zapisz_fakture" in zapis_odmowa.content[0].text


def test_serwer_stdio_bez_bazy_odmawia_bez_sciezki_i_nie_zaklada_pliku(tmp_path):
    _mcp_wymagany()
    _zapisz_config(tmp_path)

    wynik = anyio.run(_rozmowa_bez_bazy, _parametry_serwera(tmp_path / "config.toml"))

    assert wynik.isError
    assert wynik.content[0].text.startswith("baza.baza_nieprzygotowana: ")
    assert str(tmp_path) not in wynik.content[0].text
    assert not (tmp_path / "dane" / "k.db").exists()


def test_udany_wynik_narzedzia_nie_niesie_sciezki_z_pola_tekstowego(tmp_path, monkeypatch):
    """Adapter zwraca w zwykłym polu tekstowym (jak `bledy_zrodel`) napis z pełną ścieżką pliku
    spod `tmp_path`. Filtr `_bez_sciezek_w_wyniku` w `_wykonaj_narzedzie` ma ją zamienić na
    `<ścieżka>`. Bez tego filtra w JSON zostaje katalog `tmp_path`, więc test pada, gdy filtr
    zostanie usunięty z `_wykonaj_narzedzie`."""
    cfg = _cfg_z_baza(tmp_path)
    plik = tmp_path / "kontoJana" / "rejestr.xml"

    def adapter_z_bledem(cfg_, conn, *pozycyjne, kontekst):
        return {"bledy_zrodel": f"Nie odczytano pliku {plik}"}

    monkeypatch.setattr(serwer, "_adapter_odczytu", lambda nazwa: adapter_z_bledem)

    tekst = serwer._wykonaj_narzedzie(cfg, "kpir_wiersze", {"rok": ROK})

    wynik = json.loads(tekst)
    assert wynik["bledy_zrodel"].startswith("Nie odczytano pliku ")
    assert "<ścieżka>" in wynik["bledy_zrodel"]
    assert str(tmp_path) not in tekst
    assert "kontoJana" not in tekst
