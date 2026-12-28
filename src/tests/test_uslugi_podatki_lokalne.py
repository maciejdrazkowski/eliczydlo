"""Podatki lokalne JDG: wpis decyzji albo deklaracji, raty jako terminy przesuwane,
brak wpisu na rok i odmowy. Program nie liczy stawek, więc kwoty w testach są wpisane wprost.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import BazaError, KsiegiError, NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db, dziennik
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import podatki_lokalne as uslugi_pl
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
RATY_2027 = "15.03.2027;100,00\n15.05.2027;200,50\n15.09.2027;200,50\n15.11.2027;200,50"


def _zaloz(tmp_path: Path, forma_prawna: str):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / forma_prawna,
        kontekst=kontekst_testowy("podatki lokalne: założenie podmiotu"),
        nip=NIP_TESTOWY,
        nazwa="Podatki lokalne",
        data_rozpoczecia=_START,
        forma_prawna=forma_prawna,
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    return cfg, conn


@pytest.fixture
def jdg(tmp_path: Path):
    cfg, conn = _zaloz(tmp_path, "jdg")
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka(tmp_path: Path):
    cfg, conn = _zaloz(tmp_path, "sp_zoo")
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka_cywilna(tmp_path: Path):
    cfg, conn = _zaloz(tmp_path, "sp_cywilna")
    yield cfg, conn
    conn.close()


def _zapisz(
    cfg, conn, raty: str, *, rok: int = 2027, podatek: str = "nieruchomosci", dokument: str = "decyzja",
    korekta: bool = False,
):
    return uslugi_pl.zapisz_decyzje(
        cfg, conn, rok, podatek, dokument, raty, kontekst=kontekst_testowy("podatki lokalne"), korekta=korekta
    )


def _liczba_decyzji(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM podatek_lokalny_decyzja").fetchone()[0]


def test_rata_15_05_2027_sobota_wypada_17_05_w_terminach_podmiotu(jdg):
    cfg, conn = jdg
    _zapisz(cfg, conn, RATY_2027)

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 5, 1))

    raty = [t for t in terminy if "Rata:" in t.opis and "200,50 zł" in t.opis]
    assert [t.data for t in raty] == [date(2027, 5, 17), date(2027, 9, 15), date(2027, 11, 15)]
    assert [t.data_ustawowa for t in raty] == [date(2027, 5, 15), date(2027, 9, 15), date(2027, 11, 15)]


def test_brak_wpisu_na_rok_po_roku_z_wpisem_to_pozycja_braku(jdg):
    cfg, conn = jdg
    _zapisz(cfg, conn, "15.05.2026;100,00", rok=2026)

    assert uslugi_pl.braki(conn, date(2027, 1, 5)) == (uslugi_pl.Brak("nieruchomosci", 2027),)
    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 5)).pozycje
    assert [p.identyfikator for p in pozycje if p.zrodlo == "Podatki lokalne"] == [
        "podatek-lokalny-brak:nieruchomosci:2027"
    ]

    _zapisz(cfg, conn, "15.05.2027;100,00")

    assert uslugi_pl.braki(conn, date(2027, 1, 5)) == ()


def test_brak_wpisu_bez_zadnego_wczesniejszego_wpisu_nie_zgaduje_podatku(jdg):
    cfg, conn = jdg

    assert uslugi_pl.braki(conn, date(2027, 1, 5)) == ()


@pytest.mark.parametrize(
    ("raty", "kod"),
    [
        ("15.05.2027;0", "podatek_lokalny.nieprawidlowa_kwota"),
        ("15.05.2027;", "kwoty.nieprawidlowa_kwota"),
        ("15.05.2027;100,001", "podatek_lokalny.nieprawidlowa_kwota"),
        ("15.05.2026;100", "podatek_lokalny.termin_poza_rokiem"),
        ("15.13.2027;100", "podatek_lokalny.nieprawidlowy_termin"),
        ("15.05.2027", "podatek_lokalny.nieprawidlowa_rata"),
        ("", "podatek_lokalny.brak_rat"),
        ("15.05.2027;100\n15.05.2027;50", "podatek_lokalny.powtorzony_termin"),
    ],
)
def test_odmowa_przy_braku_czegos_co_program_musi_znac(jdg, raty, kod):
    cfg, conn = jdg

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, raty)

    assert blad.value.kod == kod
    assert _liczba_decyzji(conn) == 0


@pytest.mark.parametrize(
    ("rok", "podatek", "dokument", "kod"),
    [
        (1999, "nieruchomosci", "decyzja", "podatek_lokalny.nieprawidlowy_rok"),
        (2027, "rolny", "decyzja", "podatek_lokalny.nieznany_podatek"),
        (2027, "nieruchomosci", "faktura", "podatek_lokalny.nieznany_dokument"),
    ],
)
def test_odmowa_przy_nieznanym_roku_podatku_lub_dokumencie(jdg, rok, podatek, dokument, kod):
    cfg, conn = jdg

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, "15.05.2027;100", rok=rok, podatek=podatek, dokument=dokument)

    assert blad.value.kod == kod
    assert _liczba_decyzji(conn) == 0


def test_drugi_wpis_za_ten_sam_podatek_bez_korekty_odmawia_i_zostawia_raty(jdg):
    """Raty za 2027 z RATY_2027: 100,00 + 200,50 + 200,50 + 200,50 = 701,50 zł, czyli 70150 groszy
    (liczone ręcznie). Druga decyzja za ten sam podatek i rok bez korekty ma odmawiać i zostawić
    4 raty pierwszej, zamiast po cichu je skasować."""
    cfg, conn = jdg
    _zapisz(cfg, conn, RATY_2027)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _zapisz(cfg, conn, "15.06.2027;50,00", dokument="deklaracja")

    assert blad.value.kod == "podatek_lokalny.decyzja_istnieje"
    assert _liczba_decyzji(conn) == 1
    wiersz = conn.execute("SELECT COUNT(*), SUM(kwota_grosze) FROM podatek_lokalny_rata").fetchone()
    assert (wiersz[0], wiersz[1]) == (4, 70150)


def test_korekta_zastepuje_wszystkie_raty_tylko_po_wskazaniu(jdg):
    """Po RATY_2027 korekta z jedną raą 50,00 zł zostawia tylko nią: 5000 groszy (ręcznie)."""
    cfg, conn = jdg
    _zapisz(cfg, conn, RATY_2027)

    nowa = _zapisz(cfg, conn, "15.06.2027;50,00", korekta=True)

    assert [str(r.kwota) for r in nowa.raty] == ["50.00"]
    assert _liczba_decyzji(conn) == 1
    assert conn.execute("SELECT SUM(kwota_grosze) FROM podatek_lokalny_rata").fetchone()[0] == 5000


def test_korekta_zastepuje_raty_a_dawny_stan_zostaje_w_dzienniku(jdg):
    cfg, conn = jdg
    _zapisz(cfg, conn, RATY_2027)

    nowa = _zapisz(cfg, conn, "15.05.2027;999,99", dokument="deklaracja", korekta=True)

    assert _liczba_decyzji(conn) == 1
    assert nowa.dokument == "deklaracja"
    assert [str(r.kwota) for r in nowa.raty] == ["999.99"]
    wpis = [
        w
        for w in dziennik.wpisy(conn, encja=uslugi_pl.ENCJA)
        if w["operacja"] == uslugi_pl.OPERACJA
    ][-1]
    assert json.loads(wpis["dane_przed"])["dokument"] == "decyzja"
    assert len(json.loads(wpis["dane_przed"])["raty"]) == 4


def test_spolka_z_oo_nie_dostaje_podatkow_lokalnych(spolka):
    cfg, conn = spolka

    with pytest.raises(KsiegiError) as blad:
        _zapisz(cfg, conn, "15.05.2027;100")

    assert blad.value.kod == "podatek_lokalny.tylko_kpir"
    assert _liczba_decyzji(conn) == 0


def test_spolka_cywilna_wpisuje_podatki_lokalne_jak_jdg(spolka_cywilna):
    """Spółka nieposiadająca osobowości prawnej jest podatnikiem podatku od nieruchomości (art. 3 ust. 1
    ustawy o podatkach i opłatach lokalnych) i od środków transportowych (art. 9 ust. 1), więc wpis
    przechodzi jak u JDG. Program nie liczy: raty i terminy są te, które wpisano (15.05 to sobota,
    więc przesunięcie na 17.05 jak u JDG)."""
    cfg, conn = spolka_cywilna

    _zapisz(cfg, conn, RATY_2027)

    assert _liczba_decyzji(conn) == 1
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, date(2027, 5, 1))
    raty = [t for t in terminy if "Rata:" in t.opis and "200,50 zł" in t.opis]
    assert [t.data for t in raty] == [date(2027, 5, 17), date(2027, 9, 15), date(2027, 11, 15)]


def test_parsuje_daty_iso_i_polskie_oraz_kwoty_z_przecinkiem_i_spacja():
    raty = uslugi_pl.parsuj_raty("15.05.2027;1234,56\n2027-09-15;1 234.50")

    assert raty == (
        uslugi_pl.Rata(termin=date(2027, 5, 15), kwota=Decimal("1234.56")),
        uslugi_pl.Rata(termin=date(2027, 9, 15), kwota=Decimal("1234.50")),
    )


def test_zapis_decyzji_wpisuje_polecenie_zrodlo_i_powod_do_dziennika(jdg):
    """Koperta z wywołania ma trafić do wpisu dziennika (command_id, source, reason), a nie zostać NULL-em."""
    cfg, conn = jdg
    kontekst = kontekst_testowy("raty z okna")

    uslugi_pl.zapisz_decyzje(cfg, conn, 2027, "nieruchomosci", "decyzja", RATY_2027, kontekst=kontekst)

    wpis = [w for w in dziennik.wpisy(conn, encja=uslugi_pl.ENCJA) if w["operacja"] == uslugi_pl.OPERACJA][-1]
    assert (wpis["command_id"], wpis["source"], wpis["reason"]) == (kontekst.command_id, "test", "raty z okna")


def test_zapis_decyzji_odmawia_bazy_innego_podmiotu(jdg):
    cfg, conn = jdg
    obcy_nip = "1111111111"

    with pytest.raises(BazaError):
        uslugi_pl.zapisz_decyzje(
            cfg, conn, 2027, "nieruchomosci", "decyzja", RATY_2027, kontekst=kontekst_testowy("obca baza", nip=obcy_nip)
        )

    assert _liczba_decyzji(conn) == 0


def test_usuniecie_wpisu_z_blednego_roku_zdejmuje_raty_i_zostawia_slad(jdg):
    """Decyzja za 2026 jest poprawna, a pomyłkowa wpisana pod 2028 (rata 15.05.2028, poniedziałek, 300,00 zł).
    Przed usunięciem rok 2028 jest w wpisach, więc braku nie ma. Po usunięciu raty znikają z terminów, a braki
    pokazują 2028 jako brak. W dzienniku zostają raty z `dane_przed`."""
    cfg, conn = jdg
    uslugi_pl.zapisz_decyzje(cfg, conn, 2026, "nieruchomosci", "decyzja", "15.05.2026;100,00", kontekst=kontekst_testowy("podatek lokalny: 2026"))
    zla = uslugi_pl.zapisz_decyzje(cfg, conn, 2028, "nieruchomosci", "decyzja", "15.05.2028;300,00", kontekst=kontekst_testowy("podatek lokalny: pomyłka"))
    dzisiaj = date(2028, 6, 1)
    assert uslugi_pl.braki(conn, dzisiaj) == ()
    assert [d for d, _ in uslugi_pl.terminy(conn) if d.year == 2028] == [date(2028, 5, 15)]

    uslugi_pl.usun(cfg, conn, zla.id, kontekst=kontekst_testowy("podatek lokalny: usunięcie pomyłki"))

    assert _liczba_decyzji(conn) == 1
    assert [d for d, _ in uslugi_pl.terminy(conn) if d.year == 2028] == []
    assert uslugi_pl.braki(conn, dzisiaj) == (uslugi_pl.Brak(podatek="nieruchomosci", rok=2028),)
    wpis = [w for w in dziennik.wpisy(conn, encja=uslugi_pl.ENCJA) if w["operacja"] == uslugi_pl.OPERACJA_USUNIECIA][-1]
    assert json.loads(wpis["dane_przed"])["raty"] == [{"termin": "2028-05-15", "kwota": "300.00"}]


def test_usuniecie_nieistniejacego_wpisu_odmawia_bez_zapisu(jdg):
    cfg, conn = jdg

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_pl.usun(cfg, conn, 999, kontekst=kontekst_testowy("podatek lokalny: brak wpisu"))

    assert blad.value.kod == "podatek_lokalny.brak_decyzji"
    assert [w for w in dziennik.wpisy(conn) if w["operacja"] == uslugi_pl.OPERACJA_USUNIECIA] == []
