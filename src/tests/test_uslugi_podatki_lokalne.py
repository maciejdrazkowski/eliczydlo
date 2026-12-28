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
from eliczydlo.podatki import koniec_lokalnych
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


RATY_2026 = "15.05.2026;100,00"


def _koniec(cfg, conn, *, od_roku: int = 2027, podatek: str = "nieruchomosci"):
    return uslugi_pl.zapisz_koniec(
        cfg, conn, podatek, od_roku, kontekst=kontekst_testowy("podatki lokalne: koniec obowiązku")
    )


def _liczba_ustan(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM podatek_lokalny_koniec").fetchone()[0]


def test_sprzedaz_przedmiotu_zdejmuje_brak_od_roku_ustania(jdg):
    """Decyzja za 2026, obowiązek ustał od 2027, dzisiaj 1.02.2027. Od roku ustania podatek nie jest pilnowany,
    więc `braki` jest puste. Bez zapisanego końca obowiązku byłby tu `Brak('nieruchomosci', 2027)`."""
    cfg, conn = jdg
    _zapisz(cfg, conn, RATY_2026, rok=2026)
    _koniec(cfg, conn)

    assert uslugi_pl.braki(conn, date(2027, 2, 1)) == ()


def test_ustanie_nie_zdejmuje_braku_przed_rokiem_ustania(jdg):
    """Decyzja za 2025, obowiązek ustaje od 2027. W 2026 podatek jeszcze obowiązuje, więc brak za 2026 zostaje
    (`Brak('nieruchomosci', 2026)`). Liczone ręcznie: 2026 < 2027."""
    cfg, conn = jdg
    _zapisz(cfg, conn, "15.05.2025;100,00", rok=2025)
    _koniec(cfg, conn)

    assert uslugi_pl.braki(conn, date(2026, 2, 1)) == (uslugi_pl.Brak("nieruchomosci", 2026),)


def test_nowa_decyzja_po_ustaniu_przywraca_pilnowanie(jdg):
    """Po ustaniu od 2027 pojawia się nowy przedmiot: decyzja za 2028. Za 2028 brak nie ma, a od 1.01.2029 brak
    za 2029 wraca, bo wpis za rok ustania albo późniejszy już jest."""
    cfg, conn = jdg
    _zapisz(cfg, conn, RATY_2026, rok=2026)
    _koniec(cfg, conn)
    _zapisz(cfg, conn, "15.05.2028;50,00", rok=2028)

    assert uslugi_pl.braki(conn, date(2028, 2, 1)) == ()
    assert uslugi_pl.braki(conn, date(2029, 1, 5)) == (uslugi_pl.Brak("nieruchomosci", 2029),)


def test_cofniecie_ustania_przywraca_brak(jdg):
    cfg, conn = jdg
    _zapisz(cfg, conn, RATY_2026, rok=2026)
    _koniec(cfg, conn)

    uslugi_pl.cofnij_koniec(cfg, conn, "nieruchomosci", kontekst=kontekst_testowy("podatki lokalne: cofnięcie"))

    assert uslugi_pl.braki(conn, date(2027, 2, 1)) == (uslugi_pl.Brak("nieruchomosci", 2027),)
    assert _liczba_ustan(conn) == 0


def test_ustanie_ma_numer_podmiotu_jak_sasiednie_tabele(jdg):
    """Tabela ustania dostaje `entity_id` z wyzwalacza, tak jak `podatek_lokalny_decyzja` (migracja 0187)."""
    cfg, conn = jdg
    _koniec(cfg, conn)

    podmiot = conn.execute("SELECT entity_id FROM podmiot").fetchone()[0]
    wpis = conn.execute("SELECT entity_id FROM podatek_lokalny_koniec").fetchone()[0]
    assert wpis == podmiot != ""


def test_ustanie_odmawia_gdy_jest_wpis_za_rok_ustania(jdg):
    """Za 2027 wpis już jest, więc obowiązek nie mógł ustać od 2027: program odmawia i nic nie zapisuje."""
    cfg, conn = jdg
    _zapisz(cfg, conn, RATY_2027)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _koniec(cfg, conn)

    assert blad.value.kod == "podatek_lokalny.wpis_od_roku_ustania"
    assert _liczba_ustan(conn) == 0


def test_drugie_ustanie_odmawia_i_zostawia_pierwsze(jdg):
    cfg, conn = jdg
    _koniec(cfg, conn, od_roku=2027)

    with pytest.raises(NieprawidloweDaneError) as blad:
        _koniec(cfg, conn, od_roku=2028)

    assert blad.value.kod == "podatek_lokalny.koniec_istnieje"
    assert conn.execute("SELECT od_roku FROM podatek_lokalny_koniec").fetchone()[0] == 2027


def test_cofniecie_bez_ustania_odmawia(jdg):
    cfg, conn = jdg

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_pl.cofnij_koniec(cfg, conn, "nieruchomosci", kontekst=kontekst_testowy("cofnięcie bez ustania"))

    assert blad.value.kod == "podatek_lokalny.brak_konca"


@pytest.mark.parametrize(
    ("podatek", "od_roku", "kod"),
    [
        ("rolny", 2027, "podatek_lokalny.nieznany_podatek"),
        ("nieruchomosci", 1999, "podatek_lokalny.nieprawidlowy_rok"),
    ],
)
def test_ustanie_odmawia_przy_nieznanym_podatku_lub_roku(jdg, podatek, od_roku, kod):
    cfg, conn = jdg

    with pytest.raises(NieprawidloweDaneError) as blad:
        _koniec(cfg, conn, podatek=podatek, od_roku=od_roku)

    assert blad.value.kod == kod
    assert _liczba_ustan(conn) == 0


def test_ustanie_spolki_z_oo_odmawia(spolka):
    cfg, conn = spolka

    with pytest.raises(KsiegiError) as blad:
        _koniec(cfg, conn)

    assert blad.value.kod == "podatek_lokalny.tylko_kpir"
    assert _liczba_ustan(conn) == 0


def test_ustanie_zapisuje_wpis_dziennika(jdg):
    cfg, conn = jdg
    _koniec(cfg, conn)

    wpisy = [w for w in dziennik.wpisy(conn, encja=uslugi_pl.ENCJA) if w["operacja"] == uslugi_pl.OPERACJA_KONIEC]
    assert json.loads(wpisy[-1]["dane_po"]) == {"podatek": "nieruchomosci", "od_roku": 2027}


def test_zapisane_konce_zwracaja_wpisane_ustania(jdg):
    """Okno, strona i `stan` pokazują zapisane ustanie z usługi. Bez zapisu lista jest pusta; po zapisie od 2027
    jest jeden wpis."""
    cfg, conn = jdg
    assert uslugi_pl.zapisane_konce(conn) == ()

    _koniec(cfg, conn)

    assert uslugi_pl.zapisane_konce(conn) == (uslugi_pl.KoniecObowiazku(podatek="nieruchomosci", od_roku=2027),)


def test_nowy_przedmiot_po_ustaniu_zastepuje_nieaktualne_ustanie(jdg):
    """Ustanie od 2027, potem nowy pojazd z decyzją za 2029 (ustanie od 2027 jest nieaktualne), sprzedaż w 2030:
    ustanie od 2031 jest przyjęte i zastępuje stare. Dziennik niesie poprzedni stan w `dane_przed`.
    Decyzja za 2029 czyni ustanie od 2027 nieaktualnym, więc zapis od 2031 je zastępuje, a `dane_przed` niesie rok 2027."""
    cfg, conn = jdg
    _koniec(cfg, conn, od_roku=2027)
    _zapisz(cfg, conn, "15.05.2029;50,00", rok=2029)

    _koniec(cfg, conn, od_roku=2031)

    assert uslugi_pl.zapisane_konce(conn) == (uslugi_pl.KoniecObowiazku(podatek="nieruchomosci", od_roku=2031),)
    wpisy = [w for w in dziennik.wpisy(conn, encja=uslugi_pl.ENCJA) if w["operacja"] == uslugi_pl.OPERACJA_KONIEC]
    assert json.loads(wpisy[-1]["dane_przed"]) == {"podatek": "nieruchomosci", "od_roku": 2027}
    assert json.loads(wpisy[-1]["dane_po"]) == {"podatek": "nieruchomosci", "od_roku": 2031}


def test_sprzedaz_w_roku_wymaga_decyzji_za_ten_rok_a_koniec_od_nastepnego(jdg):
    """Sprzedaż w trakcie 2027 r. kończy obowiązek od miesiąca sprzedaży, a podatek za 2027 r. liczy się
    proporcjonalnie (art. 6 ust. 4 i 5 ustawy o podatkach i opłatach lokalnych). Dlatego wpis za 2027 r. ma być
    pierwszy, a koniec zapisuje się od 2028: ustanie od 2027 jest odrzucane (`wpis_od_roku_ustania`), od 2028 przyjęte."""
    cfg, conn = jdg
    _zapisz(cfg, conn, "15.05.2027;100,00", rok=2027)
    with pytest.raises(NieprawidloweDaneError) as blad:
        _koniec(cfg, conn, od_roku=2027)
    assert blad.value.kod == "podatek_lokalny.wpis_od_roku_ustania"

    _koniec(cfg, conn, od_roku=2028)

    assert uslugi_pl.braki(conn, date(2027, 6, 1)) == ()
    assert uslugi_pl.braki(conn, date(2028, 1, 5)) == ()


def test_wskazowka_konca_rozdziela_sprzedaz_przed_rokiem_i_w_roku():
    """Ta sama treść idzie do karty skrzynki, strony, okna i pomocy CLI. Sprzedaż przed 1 stycznia daje koniec od tego
    roku, a sprzedaż w roku daje decyzję za ten rok i koniec od następnego."""
    tekst = koniec_lokalnych.wskazowka_konca(2027)

    assert koniec_lokalnych.ZASADA_KONCA in tekst
    assert "Sprzedaż przed 1 stycznia 2027 r.: koniec od 2027 r." in tekst
    assert "Sprzedaż w 2027 r.: najpierw wpisz albo skoryguj decyzję lub deklarację za 2027 r." in tekst
    assert "korekta, jeśli wpis już jest" in tekst
    assert "potem koniec od 2028 r." in tekst


def test_karta_braku_podaje_cudzyslow_przy_racie_i_polecenie_konca(jdg):
    """Karta braku: argument `--rata` ujęty w cudzysłów, bez średnika przyklejonego do wzoru, a polecenie konca
    z `--od-roku RRRR` i wskazówką o roku. Wzór raty to `RRRR-MM-DD;KWOTA` bez końcowego średnika."""
    cfg, conn = jdg
    _zapisz(cfg, conn, RATY_2026, rok=2026)

    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 5)).pozycje
    (naprawa,) = [p.naprawa for p in pozycje if p.zrodlo == "Podatki lokalne"]

    assert '--rata "RRRR-MM-DD;KWOTA".' in naprawa
    assert "KWOTA;" not in naprawa
    assert koniec_lokalnych.ZASADA_KONCA in naprawa
    assert "podatki-lokalne koniec --podatek nieruchomosci --od-roku RRRR" in naprawa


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
