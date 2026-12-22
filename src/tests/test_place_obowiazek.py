"""Obowiązek płatnika składek: terminy DRA i RCA w skrzynce i zaległościach
oraz odmowa starej DRA właściciela, gdy kartoteka płacowa ma osoby zgłoszone.

Prawo: płatnikiem składek jest podmiot, za którego ubezpieczonych oblicza,
potrąca i opłaca składki (art. 4 pkt 2 ustawy o systemie ubezpieczeń
społecznych, t.j. Dz.U. 2026 poz. 1474, sprawdzone w ELI; tekst jednolity
poz. 199 wygasł 8.11.2026) — spółka bez osób zgłoszonych nie
jest płatnikiem i żadnej deklaracji nie składa. Członek zarządu z powołania
bez wynagrodzenia nie ma tytułu do ubezpieczeń u tego płatnika, więc nie
tworzy obowiązku. Termin deklaracji (art. 47 ust. 1): pkt 3 — „do 15 dnia
następnego miesiąca – dla płatników składek posiadających osobowość
prawną”, pkt 4 — „do 20 dnia następnego miesiąca – dla pozostałych
płatników składek”; dzień wolny przesuwa termin na najbliższy dzień
roboczy (art. 12 § 5 OP przez art. 31 i art. 32 ust. 1 u.s.u.s.).

Daty z kalendarza 2026/2027: 15.12.2026 to wtorek, 15.01.2027 piątek (obie
bez przesunięcia), 15.11.2026 niedziela (→ poniedziałek 16.11), a 20.12.2026
to niedziela, więc termin toru 20-dniowego za 2026-11 wypada 21.12.2026
(poniedziałek). Dane fikcyjne, PESEL-e z poprawną cyfrą kontrolną.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import zus as uslugi_zus
from tests.conftest import oznacz_profil_vat, NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_pit36l_xml import _config

PESEL_PRACOWNIK = "90010100009"
PESEL_WLASCICIELA = "44051401458"  # dane testowe ZUS, urodzony 1944-05-14
_DZISIAJ_GRUDZIEN = date(2026, 12, 7)
_DZISIAJ_PO_TERMINIE = date(2026, 12, 16)
_OKRES_LISTOPAD = "2026-11"


def _cfg(tmp_path: Path, forma: str = "sp_zoo") -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": forma},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        },
    )


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()


def _umowa(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst,
    *,
    pesel: str = PESEL_PRACOWNIK,
    rodzaj: str = "umowa_o_prace",
    od: str = "2026-11-01",
) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=pesel,
        rodzaj=rodzaj,
        obowiazuje_od_tekst=od,
        obowiazuje_do_tekst=None,
        wynagradzany=True,
        kod_tytulu={"umowa_o_prace": "011000", "umowa_zlecenia": "041100"}[rodzaj],
        kup={"umowa_o_prace": "podstawowe", "umowa_zlecenia": "procent20"}[rodzaj],
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1" if rodzaj == "umowa_o_prace" else None,
    )


def _terminy_dra(terminy) -> list:
    # Pozycje deklaracji rozliczeniowej: „ZUS DRA i…” zaczyna się tak i w
    # torze KPiR (DRA właściciela), i w torze ksiąg (DRA i RCA płatnika).
    # Roczne rozliczenie składki zdrowotnej („Roczne rozliczenie … w ZUS
    # DRA za kwiecień…”) tylko wypowiada się o DRA — nie jest to ta pozycja.
    return [t for t in terminy if t.opis.startswith("ZUS DRA i")]


def _zalegle_dra(zaleglosci):
    return [p for p in zaleglosci.pozycje if p.obowiazek == "ZUS DRA"]


# --- kryterium 1: spółka bez umów — żadnej pozycji DRA ---------------------


def test_spolka_bez_umow_nie_ma_pozycji_dra(tmp_path, conn):
    cfg = _cfg(tmp_path)
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj=_DZISIAJ_GRUDZIEN)
    assert _terminy_dra(terminy) == [], [t.opis for t in terminy]
    zaleglosci = uslugi_zaleglosci.zaleglosci(
        cfg, conn, dzisiaj=_DZISIAJ_PO_TERMINIE
    )
    assert _zalegle_dra(zaleglosci) == []
    assert not place_kartoteka.czy_platnik_skladek(conn, _OKRES_LISTOPAD)


# --- kryterium 2: powołanie bez wynagrodzenia — nadal żadnej pozycji -------


def test_spolka_z_powlaniem_bez_wynagrodzenia_nie_ma_pozycji_dra(
    tmp_path, conn, kontekst
):
    cfg = _cfg(tmp_path)
    uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Adam",
        nazwisko="Niewynagradzany",
        pesel="85051200005",
        rodzaj="powolanie",
        zarzad_inny_platnik=False,
        obowiazuje_od_tekst="2026-11-01",
        obowiazuje_do_tekst=None,
        wynagradzany=False,
        kod_tytulu=None,
        kup="brak",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
    )
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj=_DZISIAJ_GRUDZIEN)
    assert _terminy_dra(terminy) == [], [t.opis for t in terminy]
    zaleglosci = uslugi_zaleglosci.zaleglosci(
        cfg, conn, dzisiaj=_DZISIAJ_PO_TERMINIE
    )
    assert _zalegle_dra(zaleglosci) == []
    assert not place_kartoteka.czy_platnik_skladek(conn, _OKRES_LISTOPAD)


# --- kryterium 3: spółka z pracownikiem — termin 15., zaległość, złożenie --


def test_spolka_z_pracownikiem_termin_15_i_zaleglosc(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _umowa(cfg, conn, kontekst, od="2026-11-01")

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj=_DZISIAJ_GRUDZIEN)
    dra = _terminy_dra(terminy)
    assert [(t.data, t.data_ustawowa) for t in dra] == [
        # 15.12.2026 to wtorek — dzień roboczy, bez przesunięcia (art. 47
        # ust. 1 pkt 3 u.s.u.s., przesunięcie z art. 12 § 5 OP).
        (date(2026, 12, 15), date(2026, 12, 15))
    ], [t.opis for t in dra]

    # Po 15 grudnia terminem najbliższym jest 15.01.2027 (piątek) — DRA za
    # grudzień, a za listopad urósł już obowiązek złożenia.
    terminy_styczen = uslugi_skrzynka.terminy_podmiotu(
        cfg, conn, dzisiaj=_DZISIAJ_PO_TERMINIE
    )
    dra_styczen = _terminy_dra(terminy_styczen)
    assert [(t.data, t.data_ustawowa) for t in dra_styczen] == [
        (date(2027, 1, 15), date(2027, 1, 15))
    ], [t.opis for t in dra_styczen]

    zaleglosci = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=_DZISIAJ_PO_TERMINIE)
    zalegle = _zalegle_dra(zaleglosci)
    assert [
        (p.okres, p.czego_brak, p.termin, p.termin_ustawowy, p.dni_po_terminie)
        for p in zalegle
    ] == [("2026-11", "złożenie", date(2026, 12, 15), date(2026, 12, 15), 1)]
    assert "zus dra-rca-kedu-zlozenie" in zalegle[0].naprawa and "2026-11" in zalegle[0].naprawa

    # Skrzynka pokazuje tę samą prawdę z tego samego źródła.
    pozycje = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=_DZISIAJ_PO_TERMINIE)
    zalegle_skrzynki = [p for p in pozycje.pozycje if p.identyfikator.startswith("zalegle:ZUS DRA")]
    assert [p.termin for p in zalegle_skrzynki] == [date(2026, 12, 15)]

    # Odnotowane złożenie (kanał zus_dra) zdejmuje zaległość.
    uslugi_zlozenia.odnotuj(
        conn,
        kontekst=kontekst_testowy("złożenie DRA", nip=NIP_TESTOWY),
        kanal="zus_dra",
        rodzaj="ZUS DRA",
        okres=_OKRES_LISTOPAD,
        zlozono="2026-12-15",
    )
    po_zlozeniu = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=_DZISIAJ_PO_TERMINIE)
    assert _zalegle_dra(po_zlozeniu) == []


# --- kryterium 3b: umowa zakończona przed miesiącem — pozycja znika --------


def test_spolka_po_koncu_umowy_nie_ma_dalszej_pozycji_dra(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_PRACOWNIK,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst="2026-10-01",
        obowiazuje_do_tekst="2026-11-30",
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=False,
        ppk="nie_uczestniczy",
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
    )
    # DRA za listopad (termin 15.12.2026) jeszcze obowiązuje…
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj=_DZISIAJ_GRUDZIEN)
    assert [(t.data) for t in _terminy_dra(terminy)] == [date(2026, 12, 15)]
    # …a od 16 grudnia najbliższy termin (15.01.2027, za grudzień) już nie
    # dotyczy: umowa kończy się 30.11 i nikt nie jest zgłoszony w grudniu.
    terminy_styczen = uslugi_skrzynka.terminy_podmiotu(
        cfg, conn, dzisiaj=_DZISIAJ_PO_TERMINIE
    )
    assert _terminy_dra(terminy_styczen) == [], [t.opis for t in terminy_styczen]


# --- kryterium 3c: umowa skończona przed wypłatą — termin za miesiąc wypłaty zostaje ---


def test_spolka_bez_umowy_z_wyplata_po_jej_koncu_ma_termin_dra_za_miesiac_wyplaty(tmp_path, conn, kontekst):
    """Jedyna umowa kończy się 30.11, a lista za listopad wypłacona 10.12 niesie składki z kodem tytułu. Płatnik nie
    ma już żadnej umowy, ale DRA i RCA za grudzień (miesiąc wypłaty) są wymagane, więc termin 15.01.2027 zostaje.
    Ten sam predykat co DRA (`czy_platnik_skladek`) decyduje o terminie, więc Skrzynka i odmowa DRA się zgadzają."""
    cfg = _cfg(tmp_path)
    umowa_id = _umowa(cfg, conn, kontekst, od="2026-10-01")
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )
    lista_id = uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst="2026-11",
        data_wyplaty_tekst="2026-12-10",
        numer_tekst="11/2026",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="6000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=lista_id, dzisiaj=date(2026, 12, 10))
    uslugi_place.zakoncz_umowe_placowa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, obowiazuje_do_tekst="2026-11-30"
    )

    assert place_kartoteka.czy_platnik_skladek(conn, "2026-12") is True
    assert place_kartoteka.czy_platnik_skladek(conn, "2027-01") is False
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj=_DZISIAJ_PO_TERMINIE)
    # 15.01.2027 to piątek: termin za grudzień bez przesunięcia.
    assert [t.data for t in _terminy_dra(terminy)] == [date(2027, 1, 15)], [t.opis for t in terminy]


# --- kryterium 4: JDG z pracownikiem — dzień 20. i odmowa starej DRA -------


def test_jdg_z_pracownikiem_termin_20_i_odmowa_starej_dra(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path, forma="jdg")
    _umowa(cfg, conn, kontekst, od="2026-11-01")

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj=_DZISIAJ_GRUDZIEN)
    dra = _terminy_dra(terminy)
    assert [(t.data, t.data_ustawowa) for t in dra] == [
        # 20.12.2026 to niedziela — art. 12 § 5 OP przesuwa na poniedziałek
        # 21.12.2026 (art. 47 ust. 1 pkt 4 u.s.u.s. dla pozostałych płatników).
        (date(2026, 12, 21), date(2026, 12, 20))
    ], [t.opis for t in dra]

    # Stara DRA właściciela odmawia z kodem; pliku nie ma.
    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_zus.dra_kedu(cfg, conn, _OKRES_LISTOPAD, dzis=_DZISIAJ_GRUDZIEN)
    assert blad.value.kod == "zus.dra_kedu_osoby"
    assert "płatnika" in str(blad.value)
    assert not (
        cfg.sciezka("biezace") / "2026" / "zus" / f"{_OKRES_LISTOPAD}-dra-01-kedu.xml"
    ).exists()


def test_jdg_z_ksiegami_rachunkowymi_dostaje_dzien_20(
    monkeypatch: pytest.MonkeyPatch, tmp_path, conn, kontekst
):
    """Dzień DRA wynika z OSOBOWOŚCI PRAWNEJ (art. 47 ust. 1 pkt 3 i 4
    u.s.u.s.), nie z toru księgowego. Konfiguracja nie zna dziś podmiotu
    „działalność gospodarcza prowadząca księgi rachunkowe", więc taka
    kombinacja powstaje tu przez podmianę mapy forma → księga: to podmiot
    toru ksiąg, którego formą prawną jest osoba fizyczna. Jeśli dobór dnia
    zacznie pytać o tor księgi zamiast o formę prawną, ten podmiot dostanie
    termin 15-dniowy zamiast swoich 20-dniowych i ten test się wywróci."""
    monkeypatch.setitem(core_config.RODZAJ_KSIEGI, "jdg", "ksiegi_handlowe")
    cfg = _cfg(tmp_path, forma="jdg")
    _umowa(cfg, conn, kontekst, od="2026-11-01")

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj=_DZISIAJ_GRUDZIEN)
    dra = _terminy_dra(terminy)
    assert [(t.data, t.data_ustawowa) for t in dra] == [
        (date(2026, 12, 21), date(2026, 12, 20))
    ], [t.opis for t in dra]

    # Zaległość liczy się po dnie 21.12: mierzone 22.12 (wczoraj = dzień
    # terminu po przesunięciu z niedzieli 20.12).
    zaleglosci = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2026, 12, 22))
    zalegle = _zalegle_dra(zaleglosci)
    assert [p.termin for p in zalegle] == [date(2026, 12, 21)]
    assert [p.okres for p in zalegle] == [_OKRES_LISTOPAD]


# --- kryterium 4b: wcześniejszy plik DRA dostaje nazwę …nieaktualny --------


def test_wczesniejszy_plik_dra_dostaje_nazwe_nieaktualny(tmp_path, kontekst):
    plik_config = _config(tmp_path)
    # Zgodność PESEL-u z datą urodzenia w configu (DRA sprawdza zgodność):
    # PESEL testowy ZUS 44051401458 koduje 1944-05-14.
    plik_config.write_text(
        plik_config.read_text(encoding="utf-8").replace(
            'data_urodzenia = "1990-01-01"', 'data_urodzenia = "1944-05-14"'
        ),
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    # NIP w configu z `_config` to ten sam NIP_TESTOWY, co domyślnik
    # oznaczenia podmiotu: warstwa usług odmawia pracy na nieoznaczonej bazie.
    oznacz_podmiot(conn)
    oznacz_profil_vat(conn)
    try:
        uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
            conn,
            imie="Jan",
            nazwisko="Testowy",
            pesel=PESEL_WLASCICIELA,
            rola="wlasciciel",
        )
        podatki_ubezpieczenie.zapisz_okres(
            conn,
            ubezpieczony_id=uid,
            kod_tytulu="05 10 00",
            obowiazuje_od=date(2026, 7, 14),
            obowiazuje_do=None,
            podstawa_zdrowotnej="dochod",
            zakres_skladek=("zdrowotne",),
            podstawa_deklarowana=None,
        )
        podatki_ubezpieczenie.zapisz_podstawe_etatu(
            conn, ubezpieczony_id=uid, miesiac_od="2026-07", miesiac_do=None,
            kwota=Decimal("5000.00"),
        )
        wynik = uslugi_zus.dra_kedu(cfg, conn, _OKRES_LISTOPAD, dzis=date(2026, 12, 1))
        assert wynik.sciezka.is_file()

        # Umowa o pracę od 1 listopada sprawia, że deklaracja właściciela nie
        # opisuje już całości obowiązku: odmowa, a wczesniejszy plik schodzi
        # z bieżącej nazwy, żeby nie wyglądał na aktualny.
        _umowa(cfg, conn, kontekst, od="2026-11-01")
        with pytest.raises(NieprawidloweDaneError) as blad:
            uslugi_zus.dra_kedu(cfg, conn, _OKRES_LISTOPAD, dzis=date(2026, 12, 1))
        assert blad.value.kod == "zus.dra_kedu_osoby"
        assert not wynik.sciezka.exists()
        assert wynik.sciezka.with_name(wynik.sciezka.name + ".nieaktualny").is_file()
    finally:
        conn.close()
