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

import dataclasses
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
from eliczydlo.place import lista as place_lista
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi import zlozenia as uslugi_zlozenia
from eliczydlo.uslugi import zus as uslugi_zus
from tests.stare_fikstury import oznacz_profil_vat, NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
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


# --- przychod PPK po ustaniu umowy i liste robocza (uwagi 2 i 3 recenzji W02, runda 2) ---


@pytest.fixture
def rejestr_2027(monkeypatch):
    """Stawki FP, FS i FGSP od 1.01.2027 (wartosci z 2026, tylko na potrzeby testu)."""
    kopie = tuple(
        dataclasses.replace(regula, obowiazuje_od=date(2027, 1, 1), obowiazuje_do=None)
        for regula in rejestr_regul.REGULY
        if regula.klucz in (rejestr_regul.FP_STAWKA, rejestr_regul.FS_STAWKA, rejestr_regul.FGSP_STAWKA)
    )
    monkeypatch.setattr(rejestr_regul, "REGULY", rejestr_regul.REGULY + kopie)


def _umowa_do(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst,
    *,
    obowiazuje_od: str,
    obowiazuje_do: str | None,
    ppk: str = "nie_uczestniczy",
    pit2: bool = False,
    wniosek_31c: bool = False,
) -> int:
    return uslugi_place.zapisz_umowe_placowa(
        cfg,
        conn,
        kontekst=kontekst,
        imie="Anna",
        nazwisko="Testowa",
        pesel=PESEL_PRACOWNIK,
        rodzaj="umowa_o_prace",
        obowiazuje_od_tekst=obowiazuje_od,
        obowiazuje_do_tekst=obowiazuje_do,
        wynagradzany=True,
        kod_tytulu="011000",
        kup="podstawowe",
        pit2=pit2,
        ppk=ppk,
        dobrowolne_chorobowe=False,
        wymiar_etatu="1/1",
        wniosek_31c=wniosek_31c,
    )


def _lista_do(cfg: Konfiguracja, conn: sqlite3.Connection, kontekst, *, miesiac: str, wyplata: str, numer: str) -> int:
    return uslugi_place.utworz_liste_plac(
        cfg,
        conn,
        kontekst=kontekst,
        miesiac_tekst=miesiac,
        data_wyplaty_tekst=wyplata,
        numer_tekst=numer,
    )


def _stopa_do(cfg: Konfiguracja, conn: sqlite3.Connection, kontekst) -> None:
    uslugi_place.zapisz_stope_wypadkowa(
        cfg,
        conn,
        kontekst=kontekst,
        obowiazuje_od_tekst="2026-01-01",
        obowiazuje_do_tekst=None,
        stopa_tekst="1,67",
        podstawa="art. 28 ust. 1 ustawy wypadkowej",
    )


@pytest.mark.parametrize(
    "obowiazuje_do, brutto, natura, ppk, oczekiwane",
    [
        # Umowa do 31.12.2026, przekazanie PPK 150 zl w styczniu 2027: sam przychod PPK, bez wynagrodzenia.
        (date(2026, 12, 31), "0", "0", "150", True),
        # Prawdziwa wyplata po ustaniu umowy: brutto ponad 0, zostaje zwykly obowiazek DRA.
        (date(2026, 12, 31), "1000", "0", "150", False),
        # Natura to przychod, od ktorego placi sie skladki, wiec nie jest to sam przychod PPK.
        (date(2026, 12, 31), "0", "300", "150", False),
        # Bez przychodu PPK to zwykla pozycja bez wynagrodzenia, nie ta regula.
        (date(2026, 12, 31), "0", "0", "0", False),
        # Umowa jeszcze obejmuje miesiąc należności (do 31.01.2027): reguła nie dotyczy.
        (date(2027, 1, 31), "0", "0", "150", False),
        # Bez daty końca umowy nie widać, że skończyła się przed miesiącem należności.
        (None, "0", "0", "150", False),
    ],
)
def test_predykat_przychodu_ppk_po_ustaniu_umowy(obowiazuje_do, brutto, natura, ppk, oczekiwane):
    wynik = place_kartoteka.przychod_ppk_po_ustaniu_umowy(
        obowiazuje_do,
        date(2027, 1, 1),
        brutto=Decimal(brutto),
        natura=Decimal(natura),
        ppk_przychod=Decimal(ppk),
    )
    assert wynik is oczekiwane


def test_przychod_ppk_po_ustaniu_nie_czyni_platnikiem_ani_nie_wchodzi_do_rca(
    tmp_path, conn, kontekst, rejestr_2027
):
    """Umowa do 31.12.2026 z PIT-2 i wnioskiem z art. 31c. Grudniowa wyplata 10 000 zl, wplata PPK pracodawcy
    1,5 % = 150 zl przekazana 10.01.2027 wchodzi do listy stycznia jako przychod PPK pozycji z brutto 0.
    Od 1.01.2027 nie ma juz umowy ani wynagrodzenia: DRA za styczen nie jest wymagana, Skrzynka nie ma terminu
    15.02.2027, a RCA nie ma osoby, bo 150 zl przychodu PPK nie tworzy skladek."""
    cfg = _cfg(tmp_path)
    _stopa_do(cfg, conn, kontekst)
    umowa_id = _umowa_do(
        cfg, conn, kontekst, obowiazuje_od="2026-01-01", obowiazuje_do="2026-12-31",
        ppk="uczestniczy", pit2=True, wniosek_31c=True,
    )
    grudzien = _lista_do(cfg, conn, kontekst, miesiac="2026-12", wyplata="2026-12-31", numer="12/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=grudzien, umowa_id=umowa_id, brutto_tekst="10000"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=grudzien, dzisiaj=date(2026, 12, 31))
    uslugi_place.ustaw_przekazanie_ppk_listy(
        cfg, conn, kontekst=kontekst, lista_id=grudzien, data_tekst="2027-01-10"
    )
    styczen = _lista_do(cfg, conn, kontekst, miesiac="2027-01", wyplata="2027-01-29", numer="1/2027")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=styczen, umowa_id=umowa_id, brutto_tekst="0"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=styczen, dzisiaj=date(2027, 1, 29))

    assert place_kartoteka.czy_platnik_skladek(conn, "2027-01") is False
    assert uslugi_zus.wymog_dra_rca(conn, "2027-01").wymagana is False
    assert uslugi_zus.dra_za_okres(cfg, conn, "2027-01") is False
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj=date(2027, 1, 16))
    assert _terminy_dra(terminy) == [], [t.opis for t in terminy]
    zbiory, fp_fs, fgsp = uslugi_zus._zbierz_osoby(conn, [place_lista.odczytaj_liste(conn, styczen)])
    assert zbiory == {}
    assert (fp_fs, fgsp) == (Decimal("0"), Decimal("0"))
    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2027-01", dzis=date(2027, 2, 1))
    assert odmowa.value.kod == "zus.dra_rca_brak_osob"
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2027-01").exists()


def test_lista_robocza_z_wyplata_po_ustaniu_umowy_daje_termin_i_odmowe_dra(
    tmp_path, conn, kontekst, rejestr_2027
):
    """Umowa skonczyla sie 31.12.2026. Lista za grudzien z wyplata 10.01.2027 jest jeszcze robocza i niesie
    6000 zl brutto. Wyplata w styczniu wymaga DRA za styczen, wiec w Skrzynce jest termin 15.02.2027 (poniedzialek),
    a DRA odmawia z powodem, ze lista jest robocza. Predykat dla zatwierdzonych list (domyslny) nadal daje False,
    wiec kwoty i zalegloci z zatwierdzonych list sie nie zmieniaja."""
    cfg = _cfg(tmp_path)
    _stopa_do(cfg, conn, kontekst)
    umowa_id = _umowa_do(cfg, conn, kontekst, obowiazuje_od="2026-10-01", obowiazuje_do="2026-12-31")
    grudzien = _lista_do(cfg, conn, kontekst, miesiac="2026-12", wyplata="2027-01-10", numer="12/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=grudzien, umowa_id=umowa_id, brutto_tekst="6000,00"
    )

    assert place_kartoteka.czy_platnik_skladek(conn, "2027-01") is False
    assert place_kartoteka.czy_platnik_skladek(conn, "2027-01", z_roboczymi=True) is True
    assert uslugi_zus.dra_za_okres(cfg, conn, "2027-01") is False
    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj=date(2027, 1, 16))
    assert [t.data for t in _terminy_dra(terminy)] == [date(2027, 2, 15)], [t.opis for t in terminy]
    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.dra_rca_kedu_platnika(cfg, conn, "2027-01", dzis=date(2027, 2, 1))
    assert odmowa.value.kod == "zus.dra_rca_lista_robocza"
    assert "robocza" in str(odmowa.value)
    assert not uslugi_zus.sciezka_pliku_platnika(cfg, "2027-01").exists()


def test_dra_z_samym_rsa_zostaje_w_terminach_i_zaleglosciach_bez_wplaty(tmp_path, conn, kontekst):
    """Spolka, jedna osoba: lista za listopad wyplacona 30.11.2026, caly grudzien na zasilku z ZUS, listy z wyplata w grudniu nie ma.
    DRA za grudzien niesie sama RSA i zero do zaplaty. Termin 15.01.2027 (piatek) jest w Skrzynce, po nim jest zaleglosc
    zlozenia, a zaleglosci wplaty nie ma. Odnotowane zlozenie zdejmuje pozycje."""
    cfg = _cfg(tmp_path)
    _stopa_do(cfg, conn, kontekst)
    umowa_id = _umowa_do(cfg, conn, kontekst, obowiazuje_od="2026-11-01", obowiazuje_do=None)
    listopad = _lista_do(cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-11-30", numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=listopad, umowa_id=umowa_id, brutto_tekst="6000,00"
    )
    uslugi_place.zatwierdz_liste_plac(cfg, conn, kontekst=kontekst, lista_id=listopad, dzisiaj=date(2026, 11, 30))
    uslugi_place.dodaj_nieobecnosc_zus_rsa(
        cfg, conn, kontekst=kontekst, umowa_id=umowa_id, miesiac_naleznosci="2026-12", kod_swiadczenia="313",
        okres_od_tekst="2026-12-01", okres_do_tekst="2026-12-31", przyczyna_100="brak",
    )

    terminy = uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzisiaj=date(2027, 1, 5))
    assert [t.data for t in _terminy_dra(terminy)] == [date(2027, 1, 15)], [t.opis for t in terminy]

    def zalegle_za_grudzien() -> list[str]:
        wynik = uslugi_zaleglosci.zaleglosci(cfg, conn, dzisiaj=date(2027, 1, 18))
        return [p.czego_brak for p in _zalegle_dra(wynik) if p.okres == "2026-12"]

    assert zalegle_za_grudzien() == ["złożenie"]
    uslugi_zlozenia.odnotuj(
        conn, kontekst=kontekst, kanal=uslugi_zus.KANAL_ZLOZENIA, rodzaj=uslugi_zus.RODZAJ_ZLOZENIA,
        zlozono="2027-01-15", okres="2026-12",
    )
    assert zalegle_za_grudzien() == []


def test_dra_wlasciciela_jdg_odmawia_przy_roboczej_liscie_platnika(tmp_path, conn, kontekst):
    """JDG: umowa skonczyla sie 30.11.2026, a lista za listopad (wyplata 10.12.2026) jest robocza z 6000 zl brutto.
    Predykat dla zatwierdzonych list jest False, a robocza lista czyni DRA platnika wymagana, wiec deklaracja
    wlasciciela za grudzien odmawia z kodem listy roboczej, zamiast wysylac plik bez osob z tej listy."""
    cfg = _cfg(tmp_path, forma="jdg")
    _stopa_do(cfg, conn, kontekst)
    umowa_id = _umowa_do(cfg, conn, kontekst, obowiazuje_od="2026-10-01", obowiazuje_do="2026-11-30")
    listopad = _lista_do(cfg, conn, kontekst, miesiac="2026-11", wyplata="2026-12-10", numer="11/2026")
    uslugi_place.dodaj_pozycje_listy_plac(
        cfg, conn, kontekst=kontekst, lista_id=listopad, umowa_id=umowa_id, brutto_tekst="6000,00"
    )
    assert place_kartoteka.czy_platnik_skladek(conn, "2026-12") is False
    with pytest.raises(NieprawidloweDaneError) as odmowa:
        uslugi_zus.dra_kedu(cfg, conn, "2026-12", dzis=date(2026, 12, 21))
    assert odmowa.value.kod == "zus.dra_rca_lista_robocza"
    assert not (
        cfg.sciezka("biezace") / "2026" / "zus" / "2026-12-dra-01-kedu.xml"
    ).exists()
