"""Uzasadnienie korekty przy nadpłacie ponad próg z art. 81 § 2b OP.

Próg 10 000 zł z rejestru (DU/1997/926, art. 81 § 2b), obowiązuje od 1.10.2026 (art. 35
ustawy Dz.U. 2026 poz. 846). Przepis mówi „większej niż”, więc nadpłata 10 000,00 zł
przechodzi bez uzasadnienia, a 10 000,01 zł nie. Jedna funkcja `podatki.korekta.sprawdz` jest wołana dla zeznania PIT-36L
i dla JPK_V7M, więc testy idą przez wszystkie trzy wejścia."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from lxml import etree

from eliczydlo.jpk.dane import zapisz_nadwyzke_otwarcia as _zapisz_nadwyzke_otwarcia_testu
from eliczydlo.bledy import PodatkiError, VatJpkError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core import zegar
from eliczydlo.klienci import sesja as sesja_bazy
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.core.config import SCHEMATY_XSD_DOMYSLNE
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk import v7m
from eliczydlo.podatki import korekta, pit36l_roczny, pit36l_xml, rejestr_regul, zeznanie_plik
from eliczydlo.podatki.rejestr_regul import Podstawa
from eliczydlo.podatki.wzory_pit36l import wzor_dla_roku
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import oznacz_podmiot
from tests.test_pit36l_xml import _DZIS, _PODATNIK, _config, _dane, _zaliczki, _zbuduj_rok_2026

_DZIEN = date(2026, 12, 20)
_OKRES = "2026-10"
_WYTWORZONO = datetime(2026, 11, 20, 8, 0, 0)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def jdg(tmp_path: Path):
    cfg = core_config.wczytaj(sciezka_config=_config(tmp_path))
    polaczenie = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(polaczenie)
    # Zapis z podglądu idzie przez `operacja`, która odmawia bazy bez właściciela (jak w `test_uslugi_jpk`).
    oznacz_podmiot(polaczenie)
    yield cfg, polaczenie
    polaczenie.close()


def _wiersze_uzasadnien(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    return [
        tuple(w)
        for w in conn.execute(
            "SELECT rodzaj, okres, nadplata, uzasadnienie FROM uzasadnienie_korekty ORDER BY id"
        ).fetchall()
    ]


def _zloz_pit36l_2026(conn: sqlite3.Connection) -> None:
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-04-20",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
    )


def test_xml_korekty_ma_cel_2_przechodzi_xsd_i_zly_cel_odmowa():
    poz = pit36l_xml.pozycje(
        _dane(2026), _zaliczki(), stawka_pit=Decimal("0.19"), sposob_zaliczek="miesieczne"
    )
    xml = pit36l_xml.buduj_xml(
        poz,
        _PODATNIK,
        wzor_dla_roku(2026),
        katalog_xsd=SCHEMATY_XSD_DOMYSLNE,
        cel_zlozenia=2,
    )
    assert etree.fromstring(xml).find("{*}Naglowek/{*}CelZlozenia").text == "2"
    with pytest.raises(ValueError):
        pit36l_xml.buduj_xml(
            poz, _PODATNIK, wzor_dla_roku(2026), katalog_xsd=SCHEMATY_XSD_DOMYSLNE, cel_zlozenia=3
        )


@pytest.mark.parametrize(
    ("rok", "przestrzen_ordzu", "wersja_ordzu"),
    [
        (2026, "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/28/eD/ORDZU/", "12-0E"),
        (2025, "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/ORDZU/", "10-0E"),
    ],
)
def test_uzasadnienie_korekty_trafia_do_zalacznika_ord_zu_w_xml(
    rok: int, przestrzen_ordzu: str, wersja_ordzu: str
):
    """Urząd dostaje uzasadnienie w pliku: `Zalacznik_ORD-ZU/PozycjeSzczegolowe/P_13` (TTekstowy1,
    1-2000 znaków). Schemat ORD-ZU jest inny dla 2025 (v10) i 2026 (v12); XML walidowany XSD."""
    poz = pit36l_xml.pozycje(_dane(rok), _zaliczki(), stawka_pit=Decimal("0.19"), sposob_zaliczek="miesieczne")
    xml = pit36l_xml.buduj_xml(
        poz,
        _PODATNIK,
        wzor_dla_roku(rok),
        katalog_xsd=SCHEMATY_XSD_DOMYSLNE,
        cel_zlozenia=2,
        uzasadnienie="Pomyłka w poz. 47",
    )
    korzen = etree.fromstring(xml)
    zalacznik = korzen.find("{*}Zalaczniki/{*}Zalacznik_ORD-ZU")
    assert zalacznik is not None
    assert etree.QName(zalacznik).namespace == przestrzen_ordzu
    assert zalacznik.find("{*}Naglowek/{*}KodFormularza").attrib["wersjaSchemy"] == wersja_ordzu
    assert zalacznik.find("{*}PozycjeSzczegolowe/{*}P_13").text == "Pomyłka w poz. 47"
    # Zalacznik PIT/B stoi przed ORD-ZU w sekwencji Zalaczniki (wzor 2026 i 2025).
    assert [etree.QName(e).localname for e in korzen.find("{*}Zalaczniki")] == [
        "Zalacznik_PIT_B",
        "Zalacznik_ORD-ZU",
    ]


def test_xml_bez_uzasadnienia_nie_ma_zalacznika_ord_zu_i_uzasadnienie_przy_cel_1_odmowa():
    poz = pit36l_xml.pozycje(_dane(2026), _zaliczki(), stawka_pit=Decimal("0.19"), sposob_zaliczek="miesieczne")
    xml = pit36l_xml.buduj_xml(
        poz, _PODATNIK, wzor_dla_roku(2026), katalog_xsd=SCHEMATY_XSD_DOMYSLNE, cel_zlozenia=2
    )
    assert etree.fromstring(xml).find("{*}Zalaczniki/{*}Zalacznik_ORD-ZU") is None
    assert b"ORD-ZU" not in xml
    with pytest.raises(ValueError, match="tylko CelZlozenia 2"):
        pit36l_xml.buduj_xml(
            poz,
            _PODATNIK,
            wzor_dla_roku(2026),
            katalog_xsd=SCHEMATY_XSD_DOMYSLNE,
            cel_zlozenia=1,
            uzasadnienie="x",
        )


def test_prog_jest_z_rejestru_z_podstawa_art_81_par_2b():
    dzien = date(2026, 10, 1)
    assert rejestr_regul.wartosc(rejestr_regul.KOREKTA_PROG_UZASADNIENIA, dzien) == Decimal("10000")
    regula = rejestr_regul.obowiazujaca(rejestr_regul.KOREKTA_PROG_UZASADNIENIA, dzien)
    assert regula.podstawy == (Podstawa("DU/1997/926", "art. 81 § 2b"),)
    assert regula.zakres == rejestr_regul.ZAKRES_INFORMACYJNY


def test_usluga_prog_uzasadnienia_czyta_regule_na_dzien(jdg):
    """Okno i strona piszą ten próg przy polu; odczyt idzie z tego samego klucza co odmowa."""
    cfg, conn = jdg
    assert (
        uslugi_podatki.prog_uzasadnienia_korekty(cfg, conn, na_dzien=date(2026, 10, 1)) == Decimal("10000")
    )
    with pytest.raises(PodatkiError):
        uslugi_podatki.prog_uzasadnienia_korekty(cfg, conn, na_dzien=date(2025, 6, 1))


@pytest.mark.parametrize("dzien", [date(2025, 6, 1), date(2026, 9, 30)])
def test_przed_1_pazdziernika_2026_korekta_bez_uzasadnienia_przechodzi(dzien: date):
    """Art. 81 § 2b OP wchodzi 1.10.2026 (art. 35 ustawy Dz.U. 2026 poz. 846). Przed tą datą żaden
    przepis nie wymaga uzasadnienia, więc brak reguły na dzień nie jest powodem odmowy."""
    assert (
        korekta.sprawdz(cel_zlozenia=2, nadplata=Decimal("20000"), uzasadnienie=None, na_dzien=dzien)
        is None
    )


def test_nadplata_ponad_prog_30_wrzesnia_2026_bez_uzasadnienia_przechodzi():
    assert (
        korekta.sprawdz(
            cel_zlozenia=2,
            nadplata=Decimal("10000.01"),
            uzasadnienie=None,
            na_dzien=date(2026, 9, 30),
        )
        is None
    )


def test_nadplata_ponad_prog_1_pazdziernika_2026_bez_uzasadnienia_odmowa():
    with pytest.raises(PodatkiError, match="art. 81 § 2b") as blad:
        korekta.sprawdz(
            cel_zlozenia=2,
            nadplata=Decimal("10000.01"),
            uzasadnienie=None,
            na_dzien=date(2026, 10, 1),
        )
    assert blad.value.kod == "podatki.korekta_bez_uzasadnienia"


@pytest.mark.parametrize("nadplata", [Decimal("0"), Decimal("10000.00")])
def test_nadplata_do_progu_wlacznie_przechodzi_bez_uzasadnienia(nadplata: Decimal):
    assert (
        korekta.sprawdz(cel_zlozenia=2, nadplata=nadplata, uzasadnienie=None, na_dzien=_DZIEN)
        is None
    )


@pytest.mark.parametrize("uzasadnienie", [None, "", "   "])
def test_nadplata_powyzej_progu_bez_uzasadnienia_odmowa(uzasadnienie: str | None):
    with pytest.raises(PodatkiError, match="art. 81 § 2b") as blad:
        korekta.sprawdz(
            cel_zlozenia=2,
            nadplata=Decimal("10000.01"),
            uzasadnienie=uzasadnienie,
            na_dzien=_DZIEN,
        )
    assert blad.value.kod == "podatki.korekta_bez_uzasadnienia"


def test_nadplata_powyzej_progu_z_uzasadnieniem_przechodzi_bez_zbednych_spacji():
    tekst = korekta.sprawdz(
        cel_zlozenia=2,
        nadplata=Decimal("10000.01"),
        uzasadnienie="  Pomyłka w poz. 47\n",
        na_dzien=_DZIEN,
    )
    assert tekst == "Pomyłka w poz. 47"


def test_uzasadnienie_przy_zlozeniu_pierwotnym_odmowa():
    with pytest.raises(PodatkiError) as blad:
        korekta.sprawdz(cel_zlozenia=1, nadplata=Decimal("0"), uzasadnienie="x", na_dzien=_DZIEN)
    assert blad.value.kod == "podatki.uzasadnienie_bez_korekty"


def test_zlozenie_pierwotne_nie_ma_progu_uzasadnienia():
    assert (
        korekta.sprawdz(cel_zlozenia=1, nadplata=Decimal("50000"), uzasadnienie=None, na_dzien=_DZIEN)
        is None
    )


def test_baza_przechowuje_uzasadnienie_i_odrzuca_pusty_oraz_obcy_rodzaj(conn: sqlite3.Connection):
    korekta.zapisz(
        conn,
        rodzaj="PIT-36L",
        okres="2026",
        nadplata=Decimal("10000.01"),
        uzasadnienie="Pomyłka",
    )
    assert _wiersze_uzasadnien(conn) == [("PIT-36L", "2026", "10000.01", "Pomyłka")]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO uzasadnienie_korekty (rodzaj, okres, nadplata, uzasadnienie) "
            "VALUES ('PIT-36L', '2026', '1', '   ')"
        )
    with pytest.raises(ValueError):
        korekta.zapisz(
            conn, rodzaj="PIT-28", okres="2026", nadplata=Decimal("1"), uzasadnienie="x"
        )


def test_zeznanie_korekta_bez_zlozonego_zeznania_odmowa_bez_pliku(jdg):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    with pytest.raises(PodatkiError, match="złożonego zeznania") as blad:
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS, cel_zlozenia=2)
    assert blad.value.kod == "podatki.korekta_bez_zlozenia"
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje").exists()


def _zloz_plik_pit36l(conn: sqlite3.Connection, *, sha256: str | None, zobowiazanie: Decimal) -> None:
    """Pierwotny plik PIT-36L za 2026 z podatkiem należnym `zobowiazanie`, zapisany przy wygenerowaniu,
    i złożenie z jego skrótem. `sha256` None: złożenie bez pliku, więc zobowiązania nie ma skd wziąć."""
    if sha256 is not None:
        zeznanie_plik.zapisz(
            conn,
            rodzaj="PIT-36L",
            rok=2026,
            cel_zlozenia=1,
            sha256=sha256,
            zobowiazanie=zobowiazanie,
            zaliczki_nie_przez_podatnika=Decimal("0"),
        )
    zlozenia_model.zapisz(
        conn,
        kanal="inny",
        rodzaj="PIT-36L",
        zlozono="2027-04-20",
        status="przyjete",
        zrodlo="recznie",
        okres="2026",
        sha256_pliku=sha256,
    )


def test_zeznanie_korekta_nadplata_liczy_sie_od_zobowiazania_zlozonego_pliku(jdg):
    """Nadpłata to zobowiązanie złożonego pliku minus zobowiązanie korekty, nie kwota do dopłaty.
    Złożony plik miał podatek o 10 001 zł większy niż korekta policzona przez prawdziwe `wylicz`
    (dane z `_zbuduj_rok_2026`), więc nadpłata 10 001 zł przekracza próg i bez uzasadnienia korekty nie ma."""
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    zobowiazanie_korekty = pit36l_roczny.wylicz(
        conn, 2026, od_dzialalnosci=cfg.data_rozpoczecia
    ).podatek_nalezny_roczny
    _zloz_plik_pit36l(conn, sha256="d" * 64, zobowiazanie=zobowiazanie_korekty + Decimal("10001"))
    with pytest.raises(PodatkiError, match="art. 81 § 2b") as blad:
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS, cel_zlozenia=2)
    assert blad.value.kod == "podatki.korekta_bez_uzasadnienia"
    assert conn.execute("SELECT COUNT(*) FROM uzasadnienie_korekty").fetchone()[0] == 0
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l_korekta.xml").exists()


def test_nadplata_z_korekty_z_recenzji_50_000_minus_38_000_przekracza_prog(conn):
    """Przykład z recenzji: zeznanie pierwotne 50 000 zł podatku, korekta 38 000 zł. Zapłacona dopłata 15 000 zł
    nie zmienia tego, że nadpłata wynosi 50 000 − 38 000 = 12 000 zł, a to ponad próg 10 000 zł."""
    _zloz_plik_pit36l(conn, sha256="e" * 64, zobowiazanie=Decimal("50000"))
    nadplata = zeznanie_plik.nadplata_z_korekty(
        conn, rodzaj="PIT-36L", rok=2026, zobowiazanie_korekty=Decimal("38000")
    )
    assert nadplata == Decimal("12000")
    with pytest.raises(PodatkiError) as blad:
        korekta.sprawdz(cel_zlozenia=2, nadplata=nadplata, uzasadnienie=None, na_dzien=_DZIEN)
    assert blad.value.kod == "podatki.korekta_bez_uzasadnienia"


def test_zeznanie_korekta_bez_znanego_zobowiazania_zlozonego_wymaga_uzasadnienia(jdg):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    _zloz_plik_pit36l(conn, sha256=None, zobowiazanie=Decimal("0"))
    with pytest.raises(PodatkiError, match="nie zna kwoty") as blad:
        uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS, cel_zlozenia=2)
    assert blad.value.kod == "podatki.korekta_bez_uzasadnienia"
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l_korekta.xml").exists()


def test_pierwotne_zeznanie_zapisuje_skrot_i_zobowiazanie_do_pozniejszej_korekty(jdg):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    wynik = uslugi_podatki.zeznanie_pit36l_xml(cfg, conn, 2026, dzis=_DZIS)
    podatek_nalezny = pit36l_roczny.wylicz(conn, 2026, od_dzialalnosci=cfg.data_rozpoczecia).podatek_nalezny_roczny
    wiersze = conn.execute("SELECT rodzaj, rok, cel_zlozenia, sha256, zobowiazanie FROM zeznanie_pit_plik").fetchall()
    assert [tuple(w) for w in wiersze] == [("PIT-36L", 2026, 1, wynik.sha256, str(podatek_nalezny))]


def test_korekta_z_uzasadnieniem_niesie_je_w_zalaczniku_ord_zu(jdg):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    _zloz_pit36l_2026(conn)
    wynik = uslugi_podatki.zeznanie_pit36l_xml(
        cfg, conn, 2026, dzis=_DZIS, cel_zlozenia=2, uzasadnienie="  Pomyłka w poz. 47 "
    )
    korzen = etree.fromstring(wynik.xml)
    assert korzen.find(".//{*}Zalacznik_ORD-ZU/{*}PozycjeSzczegolowe/{*}P_13").text == "Pomyłka w poz. 47"
    assert korzen.find(".//{*}Zalacznik_ORD-ZU/{*}Naglowek/{*}KodFormularza").text == "ORD-ZU"


def test_zeznanie_korekta_z_uzasadnieniem_pisze_obok_zlozonego_i_zapisuje_wiersz(jdg):
    cfg, conn = jdg
    _zbuduj_rok_2026(conn)
    _zloz_pit36l_2026(conn)
    wynik = uslugi_podatki.zeznanie_pit36l_xml(
        cfg,
        conn,
        2026,
        dzis=_DZIS,
        cel_zlozenia=2,
        uzasadnienie="  Pomyłka w poz. 47 ",
    )
    katalog = cfg.sciezka("biezace") / "2026" / "deklaracje"
    assert wynik.sciezka == katalog / "2026-pit36l_korekta.xml"
    assert wynik.sciezka.read_bytes() == wynik.xml
    # Uzasadnienie musi być w pliku, który idzie do urzędu (przycięte spacje), nie tylko w bazie.
    p13 = etree.fromstring(wynik.sciezka.read_bytes()).find(
        "{*}Zalaczniki/{*}Zalacznik_ORD-ZU/{*}PozycjeSzczegolowe/{*}P_13"
    )
    assert p13.text == "Pomyłka w poz. 47"
    assert not (katalog / "2026-pit36l.xml").exists()
    assert [(r[0], r[1], r[3]) for r in _wiersze_uzasadnien(conn)] == [
        ("PIT-36L", "2026", "Pomyłka w poz. 47")
    ]


def _jpk_z_nadplata(conn, monkeypatch, zlozone_p_51: str | None, *, nadwyzka: Decimal = Decimal("0")) -> None:
    """Przyjęty JPK_V7M z P_51 = `zlozone_p_51` i korekta z P_51 = 0, więc nadpłata równa się tej kwocie.
    `nadwyzka` to P_39, czyli nadwyżka naliczonego przeniesiona z poprzedniego okresu: nadpłatą nie jest.
    Pola deklaracji są w pełnych złotych, więc kwota ponad progiem to 10 001 zł."""
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'x.xml', '0', '0', '0', '0', '0', '0')",
        (_OKRES,),
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, p_51_do_zaplaty) "
        "VALUES (?, 'dane_autoryzujace', 'prod', 'przetworzone', ?)",
        (_OKRES, zlozone_p_51),
    )
    conn.commit()
    dane = jpk_dane.DaneOkresuJPK(
        okres=_OKRES,
        sprzedaz=(),
        zakup=(),
        p_39_nadwyzka_z_poprzedniej=nadwyzka,
        cel_zlozenia=2,
    )
    monkeypatch.setattr(
        jpk_dane, "zbierz", lambda conn, okres, korekty=None, zwrot_termin=None, cfg=None, z_nadwyzka=True: dane
    )


def test_jpk_korekta_z_sama_nadwyzka_naliczonego_przechodzi_bez_uzasadnienia(jdg, monkeypatch):
    """Złożony plik miał P_51 = 0, korekta też, a nadwyżka 15 000 zł przechodzi dalej: nadpłaty nie ma."""
    cfg, conn = jdg
    _jpk_z_nadplata(conn, monkeypatch, "0", nadwyzka=Decimal("15000"))
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=_WYTWORZONO)
    assert wynik.sciezka_xml.exists()
    assert _wiersze_uzasadnien(conn) == []


def test_jpk_korekta_przy_nieznanej_kwocie_zlozonego_pliku_wymaga_uzasadnienia(jdg, monkeypatch):
    cfg, conn = jdg
    _jpk_z_nadplata(conn, monkeypatch, None)
    with pytest.raises(PodatkiError, match="nie zna kwoty") as blad:
        _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
        v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=_WYTWORZONO)
    assert blad.value.kod == "podatki.korekta_bez_uzasadnienia"


def test_jpk_korekta_powyzej_progu_bez_uzasadnienia_odmowa(jdg, monkeypatch):
    cfg, conn = jdg
    _jpk_z_nadplata(conn, monkeypatch, "10001")
    with pytest.raises(PodatkiError, match="art. 81 § 2b") as blad:
        _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
        v7m.generuj(conn, cfg, _OKRES, data_wytworzenia=_WYTWORZONO)
    assert blad.value.kod == "podatki.korekta_bez_uzasadnienia"
    assert conn.execute("SELECT COUNT(*) FROM uzasadnienie_korekty").fetchone()[0] == 0
    assert not (cfg.sciezka("biezace") / "2026" / "jpk" / "JPK_V7M_2026-10_korekta.xml").exists()


def test_jpk_korekta_z_uzasadnieniem_pisze_plik_i_zapisuje_wiersz(jdg, monkeypatch):
    cfg, conn = jdg
    _jpk_z_nadplata(conn, monkeypatch, "10001")
    _zapisz_nadwyzke_otwarcia_testu(conn, "2026-10", Decimal("0"))
    wynik = v7m.generuj(
        conn,
        cfg,
        _OKRES,
        data_wytworzenia=_WYTWORZONO,
        uzasadnienie=" Zawyżony podatek naliczony ",
    )
    assert wynik.sciezka_xml.name == "JPK_V7M_2026-10_korekta.xml"
    assert wynik.sciezka_xml.exists()
    ((rodzaj, okres, nadplata, tekst),) = _wiersze_uzasadnien(conn)
    assert (rodzaj, okres, tekst) == ("JPK_V7M", "2026-10", "Zawyżony podatek naliczony")
    assert Decimal(str(nadplata)) == Decimal("10001")


def _profil_miesieczny(conn) -> None:
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2026, 1, 1),
        forma_opodatkowania="liniowy",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )


def _zapis_z_podgladu(cfg, conn, *, data: datetime, sha256: str, uzasadnienie: str | None = None):
    return uslugi_jpk.generuj_v7m(
        cfg,
        conn,
        _OKRES,
        kontekst=sesja_bazy.nowy_kontekst(cfg.firma_nip, zrodlo="test", powod="test"),
        data_wytworzenia=data,
        uzasadnienie=uzasadnienie,
        oczekiwany_sha256=sha256,
    )


def test_zapis_z_podgladu_sprawdza_korekte_takze_na_dzis(jdg, monkeypatch):
    """Data wytworzenia z podglądu może być wsteczna. 30.09.2026 jest przed progiem, więc korekta z nadpłatą
    10 001 zł bez uzasadnienia przeszłaby tę kontrolę. Zapis sprawdza ją także na dzisiejszy dzień i odmawia przed plikiem."""
    cfg, conn = jdg
    _profil_miesieczny(conn)
    _jpk_z_nadplata(conn, monkeypatch, "10001")
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 12, 28, 10, 0, 0).astimezone())

    with pytest.raises(PodatkiError) as blad:
        _zapis_z_podgladu(cfg, conn, data=datetime(2026, 9, 30, 12, 0, 0), sha256="0" * 64)

    assert blad.value.kod == "podatki.korekta_bez_uzasadnienia"
    assert _wiersze_uzasadnien(conn) == []
    assert list(cfg.sciezka("biezace").rglob("*.xml")) == []


def test_zapis_z_podgladu_z_uzasadnieniem_przechodzi_kontrole_na_dzis(jdg, monkeypatch):
    """Z uzasadnieniem kontrola na dziś przechodzi, więc zapis dochodzi do porównania skrótu. Skrót z innych danych
    odmawia z kodem `jpk.podglad_nieaktualny`."""
    cfg, conn = jdg
    _profil_miesieczny(conn)
    _jpk_z_nadplata(conn, monkeypatch, "10001")
    monkeypatch.setattr(zegar, "teraz", lambda: datetime(2026, 12, 28, 10, 0, 0).astimezone())

    with pytest.raises(VatJpkError) as blad:
        _zapis_z_podgladu(
            cfg,
            conn,
            data=datetime(2026, 9, 30, 12, 0, 0),
            sha256="0" * 64,
            uzasadnienie=" Zawyżony podatek naliczony ",
        )

    assert blad.value.kod == "jpk.podglad_nieaktualny"
    assert _wiersze_uzasadnien(conn) == []
    assert list(cfg.sciezka("biezace").rglob("*.xml")) == []


def _przyjety_plik_v7m(conn, *, proba_p51: str | None, rejestr_p51: str | None) -> None:
    """Przyjęty JPK_V7M za `_OKRES` na prod: próba i wiersz rejestru z podanymi P_51 (`None` to NULL)."""
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES (?, 'x.xml', '0', '0', '0', '0', '0', '0')",
        (_OKRES,),
    )
    conn.execute(
        "INSERT INTO proba_wysylki_jpk (okres, srodowisko, tryb_autoryzacji, zakonczono_ts, wynik, p_51_do_zaplaty) "
        "VALUES (?, 'prod', 'dane_autoryzujace', '2026-11-20T08:00:00.000Z', 'przetworzone', ?)",
        (_OKRES, proba_p51),
    )
    conn.execute(
        "INSERT INTO jpk_v7m_wysylka (okres, tryb_autoryzacji, srodowisko, status, p_51_do_zaplaty, wyslano_ts) "
        "VALUES (?, 'dane_autoryzujace', 'prod', 'przetworzone', ?, '2026-11-20T08:00:00.000Z')",
        (_OKRES, rejestr_p51),
    )
    conn.commit()


def test_nadplata_bierze_p51_z_wiersza_rejestru_gdy_proba_go_nie_niesie(jdg):
    """Próba sprzed zapisu P_51 ma NULL, a wiersz rejestru tego samego przyjętego pliku ma 10 001 zł. Nadpłata
    idzie z rejestru, więc wynosi 10 001 zł, a nie `None`. Bez poprawki `nadplata_korekty` czytał próbę,
    dostawał NULL i oddawał `None` (program nie zna kwoty), więc ta asercja padała."""
    _cfg, conn = jdg
    _przyjety_plik_v7m(conn, proba_p51=None, rejestr_p51="10001")

    assert jpk_dane.nadplata_korekty(conn, _OKRES, Decimal("0")) == Decimal("10001")


def test_nadplata_nie_zgaduje_z_proby_gdy_wiersz_rejestru_nie_ma_p51(jdg):
    """Próba niesie 10 001 zł, a wiersz rejestru przyjętego pliku ma NULL: kwota złożonego pliku jest nieznana.
    Program nie zgaduje z próby, więc wynik to `None`. Bez poprawki próba dawała 10 001 zł, a ta asercja padała."""
    _cfg, conn = jdg
    _przyjety_plik_v7m(conn, proba_p51="10001", rejestr_p51=None)

    assert jpk_dane.nadplata_korekty(conn, _OKRES, Decimal("0")) is None
