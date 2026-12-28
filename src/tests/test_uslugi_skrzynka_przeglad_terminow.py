"""Testy `uslugi.skrzynka` dla poprawek przeglądu: braki konfiguracji, terminy spółki na ryczałcie,
PIT-8AR, PIT-4R i PIT-11 przy zaprzestaniu działalności oraz rozstrzyganie złożeń dwóch okresów z jednego roku.

Daty liczone ręcznie z przepisów, nie z kodu usługi. Każdy test dotyczy skutku widocznego w skrzynce albo w terminarzu."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import osoba
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import place as uslugi_place
from eliczydlo.uslugi import prognoza_gotowki as uslugi_prognoza
from eliczydlo.uslugi import skrzynka
from eliczydlo.web.trasy import skrzynka as web_skrzynka
from eliczydlo.zlozenia import model as zlozenia_model
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_place_lista import PESEL_PRACOWNIK, _lista, _stopa, _umowa
from tests.test_uslugi_skrzynka_spolka import (
    _skrzynka_w_dniu,
    _spolka_po_pierwszym_roku,
    _ustal_kartoteke,
    _zaloz,
)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie, status_vat="niezarejestrowany")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def spolka_maly_2026(tmp_path: Path):
    """Spółka klasyczna: zamknięty 2025, otwarty 2026, kartoteka ze statusem małego podatnika od 2025."""
    yield from _spolka_po_pierwszym_roku(tmp_path, "przeglad-maly", "maly")


@pytest.fixture
def spolka_rok_obrotowy(tmp_path: Path):
    """Spółka z rokiem obrotowym 1.07.2026-30.06.2027 i jednym okresem, bez zamkniętych lat."""
    podmiot = _zaloz(tmp_path, "sp_zoo", "przeglad-rok-obrotowy", NIP_TESTOWY_SPOLKA)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.otworz_okres_obrotowy(
        podmiot.conn,
        kontekst=kontekst,
        nazwa="2026/2027",
        data_od=date(2026, 7, 1),
        data_do=date(2027, 6, 30),
    )
    osoba.ustal(podmiot.conn, nazwa="Anna Testowa", od=date(2026, 7, 1))
    uslugi_ksiegi.zasiej_plan_kont(podmiot.conn, kontekst=kontekst, obowiazuje_od=date(2026, 7, 1))
    yield podmiot
    podmiot.conn.close()


@pytest.fixture
def spolka_dwa_okresy_2026(tmp_path: Path):
    """Spółka z dwoma okresami w 2026 r.: 1.01-31.05 i 1.06-31.12 (otwarcie likwidacji 1.06.2026). Oba mają ten
    sam klucz rejestru złożeń, rok 2026."""
    podmiot = _zaloz(tmp_path, "sp_zoo", "przeglad-dwa-okresy", NIP_TESTOWY_SPOLKA)
    kontekst = kontekst_testowy("przygotowanie ksiąg", nip=NIP_TESTOWY_SPOLKA)
    uslugi_ksiegi.otworz_okres_obrotowy(
        podmiot.conn,
        kontekst=kontekst,
        nazwa="2026-a",
        data_od=date(2026, 1, 1),
        data_do=date(2026, 5, 31),
    )
    uslugi_ksiegi.otworz_okres_obrotowy(
        podmiot.conn,
        kontekst=kontekst,
        nazwa="2026-b",
        data_od=date(2026, 6, 1),
        data_do=date(2026, 12, 31),
    )
    osoba.ustal(podmiot.conn, nazwa="Anna Testowa", od=date(2026, 1, 1))
    uslugi_ksiegi.zasiej_plan_kont(podmiot.conn, kontekst=kontekst, obowiazuje_od=date(2026, 1, 1))
    yield podmiot
    podmiot.conn.close()


@pytest.fixture
def spolka_ryczalt_od_2025(tmp_path: Path):
    """Spółka na ryczałcie od 2025: zamknięty 2025, otwarty 2026, kartoteka ryczałtu od 2025."""
    yield from _spolka_po_pierwszym_roku(tmp_path, "przeglad-ryczalt", "ryczalt")


def _cfg_jdg(tmp_path: Path, *, podatnik: dict, data_rozpoczecia: date) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": podatnik,
            "dzialalnosc": {"data_rozpoczecia": data_rozpoczecia},
            "podatki": {"kod_urzedu_skarbowego": "2213", "nip_pracodawcow": ["9999999999"]},
            "jpk": {"kwota_przychodu_2024": "1000"},
        },
    )


def test_brak_konfiguracji_jest_raz_a_nie_za_kazdy_miesiac(tmp_path: Path, conn: sqlite3.Connection):
    """JDG bez e-maila podatnika, działalność od 2025 r., żaden miesiąc nie zamknięty. Brak e-maila nie zależy
    od miesiąca, więc w skrzynce jest jedna pozycja `konfiguracja:` (nie po jednej na każdy z 13 miesięcy).
    Dzisiaj 29.08.2026: bieżący miesiąc i 12 wcześniejszych, czyli 13 przebiegów `_pozycje_rozliczenia`."""
    cfg = _cfg_jdg(
        tmp_path,
        podatnik={"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": date(1980, 1, 1)},
        data_rozpoczecia=date(2025, 1, 1),
    )

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 8, 29))

    braki = [p for p in wynik.pozycje if p.identyfikator.startswith("konfiguracja:")]
    assert len(braki) == 1
    assert braki[0].kategoria == "Zablokowane"
    assert braki[0].tytul == "Brakuje danych w config.toml"


def test_dosylka_w_terminie_podaje_od_kiedy_kara(tmp_path: Path, conn: sqlite3.Connection):
    """Faktura offline24 z 21.12.2026 ma dosyłkę do 22.12.2026 (następny dzień roboczy, art. 106nda ust. 2). Pozycja
    w terminie mówi, od kiedy grozi kara za niedosłanie: od 1.01.2028 (KSEF_KARY_OD), tak samo jak pozycja po terminie."""
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             nabywca_adres, netto, vat, brutto, status)
        VALUES ('F/2026/12/1', 2026, 1, '2026-12-21', '2222222222', 'Nabywca',
                'ul. Testowa 1', '100.00', '23.00', '123.00', 'offline')
        """
    )
    conn.commit()
    cfg = _cfg_jdg(
        tmp_path,
        podatnik={
            "imie": "Jan",
            "nazwisko": "Testowy",
            "data_urodzenia": date(1980, 1, 1),
            "email": "jan@testowy.pl",
        },
        data_rozpoczecia=date(2026, 1, 1),
    )

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 21))

    pozycje = [p for p in wynik.pozycje if p.identyfikator.startswith("ksef-dosylka-w-terminie:")]
    assert len(pozycje) == 1
    assert "od 01.01.2028 za niedosłanie grozi kara z art. 106ni ust. 1 ustawy o VAT" in pozycje[0].zdanie


def test_zaliczka_za_grudzien_zostaje_gdy_spolka_od_2027_jest_na_ryczalcie(spolka_maly_2026):
    """Spółka klasyczna w 2026, na ryczałcie od 1.01.2027. Dnia 5.01.2027 zaliczka za grudzień 2026 płatna 20.01.2027
    (art. 25 ust. 1a ustawy o CIT) i CIT-8 za 2026 (31.03.2027) należą do spółki: status liczy się z ostatniego dnia
    okresu, którego dotyczy termin, a nie z dzisiaj."""
    _ustal_kartoteke(spolka_maly_2026, "miesieczna", obowiazuje_od=date(2027, 1, 1), status_podatnika="ryczalt")

    pozycje = _skrzynka_w_dniu(spolka_maly_2026, date(2027, 1, 5)).pozycje

    zaliczka = [p for p in pozycje if p.termin == date(2027, 1, 20) and "za 2026-12" in p.tytul]
    assert len(zaliczka) == 1
    cit8 = [p for p in pozycje if p.tytul.startswith("CIT-8 za okres obrotowy „2026”")]
    assert len(cit8) == 1
    assert cit8[0].termin == date(2027, 3, 31)


def test_odnotowane_zeznanie_nie_zdejmuje_zaliczki_za_ostatni_miesiac(spolka_maly_2026):
    """CIT-8 za 2026 złożony 10.01.2027, a podatek jeszcze nie zapłacony. Zaliczka za grudzień (termin 20.01.2027)
    zostaje, a jej zdanie podaje warunek z art. 25 ust. 1a ustawy o CIT: nie wpłaca się jej tylko przy złożeniu zeznania
    przed terminem i zapłacie podatku. Program zapłaty nie widzi, więc pozycja nie znika po samym złożeniu."""
    zlozenia_model.zapisz(
        spolka_maly_2026.conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-01-10", okres="2026"
    )

    pozycje = _skrzynka_w_dniu(spolka_maly_2026, date(2027, 1, 12)).pozycje

    zaliczka = [p for p in pozycje if p.termin == date(2027, 1, 20) and "za 2026-12" in p.tytul]
    assert len(zaliczka) == 1
    assert "art. 25 ust. 1a ustawy o CIT" in zaliczka[0].zdanie


def test_cit8_za_rok_ryczaltowy_nie_wraca_po_wyjsciu_z_ryczaltu(spolka_ryczalt_od_2025):
    """Spółka na ryczałcie w 2025 i 2026, klasyczna od 1.01.2027. Rok 2026 rozlicza ryczałt, więc dnia 5.01.2027
    Skrzynka nie pokazuje CIT-8 za 2026 ani zaliczki za grudzień 2026 (termin 20.01.2027), chociaż dziś spółka jest klasyczna."""
    _ustal_kartoteke(spolka_ryczalt_od_2025, "miesieczna", obowiazuje_od=date(2027, 1, 1), status_podatnika="maly")

    pozycje = _skrzynka_w_dniu(spolka_ryczalt_od_2025, date(2027, 1, 5)).pozycje

    assert not [p for p in pozycje if p.tytul.startswith("CIT-8 za okres obrotowy „2026”")]
    assert not [p for p in pozycje if p.termin == date(2027, 1, 20)]


def test_cit8e_za_rok_w_ryczalcie_zdejmuje_sie_po_zlozeniu(spolka_ryczalt_od_2025):
    """CIT-8E za 2025 (ryczałt, art. 28r ust. 1 ustawy o CIT) ma termin 31.03.2026. Złożenie odnotowane poleceniem
    `zlozenia dodaj --rodzaj CIT-8E --okres 2025` zdejmuje pozycję."""
    zlozenia_model.zapisz(
        spolka_ryczalt_od_2025.conn, kanal="inny", rodzaj="CIT-8E", zlozono="2026-03-20", okres="2025"
    )

    pozycje = _skrzynka_w_dniu(spolka_ryczalt_od_2025, date(2026, 2, 10)).pozycje

    assert not [p for p in pozycje if p.tytul.startswith("CIT-8E za 2025 r.")]


def test_ryczalt_niezaplacony_ma_termin_z_podstawy_i_znika_po_wplacie(spolka_ryczalt_od_2025):
    """Podział zysku 2025 na 100 000 zł daje ryczałt 10 % = 10 000 zł. Płaci się go do 31.03.2027 (art. 28t ust. 1 pkt 1
    ustawy o CIT). Dopóki wpłaty nie ma, pozycja jest w Skrzynce z tym terminem; po wpłacie 10 000 zł znika."""
    conn = spolka_ryczalt_od_2025.conn
    conn.execute(
        "INSERT INTO estonski_podstawa (rodzaj, data, rok_zysku, kwota_grosze, ryczalt_grosze, termin_wplaty, opis) "
        "VALUES ('podzielony_zysk', '2026-03-10', 2025, 10000000, 1000000, '2027-03-31', 'Podział zysku 2025')"
    )
    conn.commit()

    niezaplacone = [
        p
        for p in _skrzynka_w_dniu(spolka_ryczalt_od_2025, date(2027, 1, 10)).pozycje
        if p.identyfikator.startswith("ryczalt:niezaplacony:")
    ]
    assert len(niezaplacone) == 1
    assert niezaplacone[0].termin == date(2027, 3, 31)
    assert niezaplacone[0].kategoria == "Terminy"

    conn.execute("UPDATE estonski_podstawa SET zaplacono_grosze = 1000000")
    conn.commit()

    po_wplacie = [
        p
        for p in _skrzynka_w_dniu(spolka_ryczalt_od_2025, date(2027, 1, 10)).pozycje
        if p.identyfikator.startswith("ryczalt:niezaplacony:")
    ]
    assert po_wplacie == []


def test_cit8_okresu_do_30_06_2027_eksportuje_rok_konca_okresu(spolka_rok_obrotowy):
    """Rok obrotowy 1.07.2026-30.06.2027: `cit cit8 eksport` wybiera okres po roku jego końca, więc polecenie
    to `--rok 2027`. Klucz rejestru złożeń zostaje rokiem początku (2026), więc odnotowanie idzie z `--okres 2026`.
    Termin: koniec trzeciego miesiąca po 30.06.2027, czyli 30.09.2027 (art. 27 ust. 1 ustawy o CIT)."""
    pozycje = _skrzynka_w_dniu(spolka_rok_obrotowy, date(2027, 8, 10)).pozycje

    cit8 = [p for p in pozycje if p.tytul.startswith("CIT-8 za okres obrotowy „2026/2027”")]
    assert len(cit8) == 1
    assert cit8[0].termin == date(2027, 9, 30)
    assert "`python -m eliczydlo cit cit8 eksport --rok 2027`" in cit8[0].zdanie
    assert "--okres 2026" in cit8[0].naprawa


def test_zlozenie_za_rok_zalicza_sie_do_jednego_okresu(spolka_dwa_okresy_2026):
    """Dwa okresy 2026 mają jeden klucz rejestru (`--okres 2026`). Jedno złożenie CIT-8 z 8.01.2027 zamyka okres,
    którego koniec (31.05.2026) jest wcześniejszy. Okres 1.06-31.12.2026 dalej ma CIT-8 do 31.03.2027 i sprawozdanie."""
    podmiot = spolka_dwa_okresy_2026
    zlozenia_model.zapisz(
        podmiot.conn, kanal="inny", rodzaj="CIT-8", zlozono="2027-01-08", okres="2026"
    )

    pozycje = _skrzynka_w_dniu(podmiot, date(2027, 1, 10)).pozycje

    cit8 = [p for p in pozycje if p.tytul.startswith("CIT-8 za okres obrotowy „2026-b”")]
    assert len(cit8) == 1
    assert cit8[0].termin == date(2027, 3, 31)
    sprawozdanie = [p for p in pozycje if p.tytul.startswith("Sprawozdanie finansowe za okres obrotowy „2026-b”")]
    assert len(sprawozdanie) == 1
    assert not [p for p in pozycje if p.tytul.startswith("CIT-8 za okres obrotowy „2026-a”")]


def test_odnotowane_pit4r_i_pit11_do_urzedu_znikaja_z_terminow(spolka_maly_2026, monkeypatch):
    """Lista płac z wypłatą za 2026 r.: PIT-4R do 31.01.2027 (art. 38 ust. 1a ustawy o PIT) i PIT-11 do urzędu
    (art. 42g ust. 1 pkt 1). Dziś 10.01.2027, więc oba terminy są przed nami i w zestawie. Odnotowane złożenie
    zdejmuje oba wpisy. PIT-11 do podatnika (art. 42g ust. 1 pkt 2) zostaje: rejestr złożeń nie ma jego złożenia.

    Stary kod nie patrzył w rejestr złożeń dla PIT-4R i PIT-11, więc po odnotowaniu oba wpisy zostawały i pierwsza
    asercja `not [...]` padała."""
    monkeypatch.setattr(skrzynka, "_lata_wyplat_zatwierdzonych", lambda _conn: {2026})
    podmiot = spolka_maly_2026
    dzisiaj = date(2027, 1, 10)

    def opisy() -> list[str]:
        return [t.opis for t in skrzynka.terminy_podmiotu(podmiot.cfg, podmiot.conn, dzisiaj)]

    przed = opisy()
    assert [o for o in przed if o.startswith("PIT-4R za 2026 r.")]
    assert [o for o in przed if o.startswith("PIT-11 za 2026 r.") and "do urzędu skarbowego" in o]
    assert [o for o in przed if o.startswith("PIT-11 za 2026 r.") and "do podatnika" in o]

    zlozenia_model.zapisz(podmiot.conn, kanal="inny", rodzaj="PIT-4R", zlozono="2027-01-08", okres="2026")
    zlozenia_model.zapisz(podmiot.conn, kanal="inny", rodzaj="PIT-11", zlozono="2027-01-08", okres="2026")

    po = opisy()
    assert not [o for o in po if o.startswith("PIT-4R za 2026 r.")]
    assert not [o for o in po if o.startswith("PIT-11 za 2026 r.") and "do urzędu skarbowego" in o]
    assert [o for o in po if o.startswith("PIT-11 za 2026 r.") and "do podatnika" in o]


def test_pit4r_i_pit11_do_urzedu_po_terminie_znikaja_po_zlozeniu(spolka_maly_2026, monkeypatch):
    """Zatwierdzona lista 2026 z wypłatą, bez złożeń. Termin PIT-4R i PIT-11 do urzędu to 31.01.2027, niedziela, więc
    termin po przesunięciu to 1.02.2027 (art. 12 § 5 Ordynacji podatkowej). Dzisiaj 2.02.2027: oba terminy minęły i są
    na liście jako „Po terminie” z poleceniem odnotowania. Złożony PIT-4R zdejmuje tylko PIT-4R; PIT-11 do urzędu zostaje.

    Stary kod nie wpisuje rocznych PIT po terminie, więc pierwsza asercja pada na pustej liście."""
    monkeypatch.setattr(skrzynka, "_lata_wyplat_zatwierdzonych", lambda _conn: {2026})
    podmiot = spolka_maly_2026
    _zatwierdz_liste_ze_skala(podmiot, NIP_TESTOWY_SPOLKA, 2026)
    dzisiaj = date(2027, 2, 2)

    def zalegle() -> list:
        return [
            t
            for t in skrzynka.terminy_podmiotu(podmiot.cfg, podmiot.conn, dzisiaj)
            if t.opis.startswith("Po terminie: PIT")
        ]

    assert [t.data for t in zalegle() if t.opis.startswith("Po terminie: PIT-4R za 2026 r.")] == [date(2027, 2, 1)]
    assert [
        t.data
        for t in zalegle()
        if t.opis.startswith("Po terminie: PIT-11 za 2026 r.") and "do urzędu skarbowego" in t.opis
    ] == [date(2027, 2, 1)]

    zlozenia_model.zapisz(podmiot.conn, kanal="inny", rodzaj="PIT-4R", zlozono="2027-01-29", okres="2026")

    po = zalegle()
    assert not [t for t in po if t.opis.startswith("Po terminie: PIT-4R")]
    assert [t for t in po if t.opis.startswith("Po terminie: PIT-11 za 2026 r.") and "do urzędu skarbowego" in t.opis]


def _zatwierdz_liste_ze_skala(podmiot, nip: str, rok: int) -> None:
    """Zatwierdzona lista roku `rok` z jedną umową o pracę na 5000 zł brutto. Taka pozycja wchodzi do PIT-4R i PIT-11,
    więc rok ma co wykazać. Ręcznie: 5000 zł brutto. Ten test patrzy na istnienie pozycji, a nie na kwotę zaliczki."""
    kontekst = kontekst_testowy("lista płau przeglad", nip=nip)
    _stopa(podmiot.cfg, podmiot.conn, kontekst)
    umowa_id = _umowa(podmiot.cfg, podmiot.conn, kontekst, pesel=PESEL_PRACOWNIK, od=f"{rok}-01-01")
    lista_id = _lista(
        podmiot.cfg, podmiot.conn, kontekst,
        miesiac=f"{rok}-11", data_wyplaty=f"{rok}-12-10", numer=f"11/{rok}",
    )
    uslugi_place.dodaj_pozycje_listy_plac(
        podmiot.cfg, podmiot.conn, kontekst=kontekst, lista_id=lista_id, umowa_id=umowa_id, brutto_tekst="5000,00",
    )
    uslugi_place.zatwierdz_liste_plac(podmiot.cfg, podmiot.conn, kontekst=kontekst, lista_id=lista_id)


@pytest.fixture
def jdg_przeglad(tmp_path: Path):
    """JDG z zatwierdzoną listą za 2026 z zaliczką skali, bez złożeń PIT-4R i PIT-11."""
    podmiot = _zaloz(tmp_path, "jdg", "przeglad-jdg", NIP_TESTOWY)
    _zatwierdz_liste_ze_skala(podmiot, NIP_TESTOWY, 2026)
    yield podmiot
    podmiot.conn.close()


def test_jdg_zalegly_pit4r_i_pit11_do_urzedu_maja_pozycje_po_terminie(jdg_przeglad):
    """JDG z zaliczką skali za 2026 bez złożeń. Termin PIT-4R i PIT-11 do urzędu to 31.01.2027, niedziela, więc
    1.02.2027 (art. 12 § 5 Ordynacji podatkowej). Dzisiaj 2.02.2027: obie pozycje są „Po terminie”, a PIT-11 niesie zdanie,
    że złożenie odnotowuje się dopiero po wysłaniu wszystkim osobom. Bez pozycji skali za rok tych pozycji by nie było."""
    zalegle = [
        t
        for t in skrzynka.terminy_podmiotu(jdg_przeglad.cfg, jdg_przeglad.conn, date(2027, 2, 2))
        if t.opis.startswith("Po terminie: PIT")
    ]

    assert [t.data for t in zalegle if t.opis.startswith("Po terminie: PIT-4R za 2026 r.")] == [date(2027, 2, 1)]
    do_urzedu = [
        t for t in zalegle
        if t.opis.startswith("Po terminie: PIT-11 za 2026 r.") and "do urzędu skarbowego" in t.opis
    ]
    assert [t.data for t in do_urzedu] == [date(2027, 2, 1)]
    assert "Odnotuj złożenie dopiero po wysłaniu PIT-11 wszystkim osobom." in do_urzedu[0].opis


def test_jdg_zalegly_pit8ar_ma_pozycje_po_terminie(jdg_przeglad, monkeypatch):
    """Rok z podatkiem zryczałtowanym bez złożenia PIT-8AR: termin 31.01.2027 przesuwa się na 1.02.2027, a dzisiaj
    2.02.2027, więc pozycja jest „Po terminie”. Lata ryczałtu zastępuje monkeypatch, bo zlecenie z ryczałtem 12 %
    nie jest w tej fixturze; asercja dotyczy zaległości PIT-8AR, a nie tego, jak lata ryczałtu się wyznacza."""
    monkeypatch.setattr(skrzynka, "_lata_pit8ar", lambda _conn: [2026])

    zalegle = [
        t
        for t in skrzynka.terminy_podmiotu(jdg_przeglad.cfg, jdg_przeglad.conn, date(2027, 2, 2))
        if t.opis.startswith("Po terminie: PIT-8AR")
    ]

    assert [t.data for t in zalegle] == [date(2027, 2, 1)]


def test_prognoza_nie_wlicza_terminow_po_terminie(jdg_przeglad, monkeypatch):
    """Prognoza gotówki pyta o terminy z `po_terminie=False`, więc zaległość z tego podmiotu (PIT-4R za 2026) nie
    wchodzi do prognozy jako pozycja „Po terminie”. Asercja sprawdza przekazanie parametru: każde pytanie prognozy
    o terminy ma `po_terminie=False`."""
    wywolania: list[dict] = []
    oryginal = skrzynka.terminy_podmiotu

    def sledzony(*args, **kwargs):
        wywolania.append(kwargs)
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(skrzynka, "terminy_podmiotu", sledzony)

    uslugi_prognoza.prognoza_gotowki(jdg_przeglad.cfg, jdg_przeglad.conn, dzisiaj=date(2027, 2, 2))

    assert wywolania
    assert all(k.get("po_terminie") is False for k in wywolania)


def test_cit8e_zalegly_ma_po_terminie_i_znika_po_zlozeniu(spolka_ryczalt_od_2025):
    """CIT-8E za 2025 (ryczałt, art. 28r ust. 1 ustawy o CIT) ma termin 31.03.2026, wtorek. Dzisiaj 1.04.2026 termin
    minął, więc pozycja zostaje jako „Po terminie” z poleceniem `zlozenia dodaj --rodzaj CIT-8E --okres 2025`.
    Złożenie zdejmuje pozycję.

    Stary kod odrzucał termin przed dzisiaj, więc lista miała zero wpisów i pierwsza asercja padała."""
    podmiot = spolka_ryczalt_od_2025

    def zalegle() -> list:
        return [
            t
            for t in skrzynka.terminy_podmiotu(podmiot.cfg, podmiot.conn, date(2026, 4, 1))
            if t.opis.startswith("Po terminie: CIT-8E za 2025 r.")
        ]

    zal = zalegle()
    assert [t.data for t in zal] == [date(2026, 3, 31)]
    assert "--rodzaj CIT-8E --okres 2025" in zal[0].naprawa

    zlozenia_model.zapisz(podmiot.conn, kanal="inny", rodzaj="CIT-8E", zlozono="2026-03-20", okres="2025")

    assert zalegle() == []


def _wyplata_odsetek_2026(conn: sqlite3.Connection) -> None:
    """Odsetki wspólnika z wypłatą 10.06.2026 i pobranym PIT 19 % (190 zł od 1000 zł): rok 2026 ma podatek zryczałtowany."""
    conn.execute(
        "INSERT INTO odsetki_wspolnika (wspolnik, kwota_grosze, data_wyplaty, pit_grosze, termin_wplaty) "
        "VALUES ('Anna Testowa', 100000, '2026-06-10', 19000, '2026-07-20')"
    )
    conn.commit()


def test_ryczalt_niezaplacony_wskazuje_ekran_estonskiego_cit_nie_vat(spolka_ryczalt_od_2025):
    """Podział zysku 2025 na 100 000 zł daje ryczałt 10 % = 10 000 zł, bez wpłaty. Przejście z karty ma otwierać
    ekran „Estoński CIT” (klucz `estonski`), a nie VAT i JPK. Przed poprawką cel to „Podatki i deklaracje”, czyli dla
    ksiąg handlowych klucz `vat_jpk`, więc asercja na kluczu padała."""
    conn = spolka_ryczalt_od_2025.conn
    conn.execute(
        "INSERT INTO estonski_podstawa (rodzaj, data, rok_zysku, kwota_grosze, ryczalt_grosze, termin_wplaty, opis) "
        "VALUES ('podzielony_zysk', '2026-03-10', 2025, 10000000, 1000000, '2027-03-31', 'Podział zysku 2025')"
    )
    conn.commit()

    niezaplacone = [
        p
        for p in _skrzynka_w_dniu(spolka_ryczalt_od_2025, date(2027, 1, 10)).pozycje
        if p.identyfikator.startswith("ryczalt:niezaplacony:")
    ]
    assert len(niezaplacone) == 1
    assert web_skrzynka.klucz_celu(niezaplacone[0].cel_nawigacji, handlowe=True, spolka_cywilna=False) == "estonski"


def test_pit8ar_roczny_za_rok_z_podatkiem_zryczaltowanym_ma_termin_po_przesunieciu(spolka_maly_2026):
    """Rok 2026 z odsetkami wspólnika, od których pobrano PIT (art. 30a ust. 1 pkt 1 ustawy o PIT). Roczny PIT-8AR
    do 31.01.2027 (art. 42 ust. 1a). Ten dzień to niedziela, więc termin to 1.02.2027 (art. 12 § 5 Ordynacji)."""
    _wyplata_odsetek_2026(spolka_maly_2026.conn)

    pozycje = _skrzynka_w_dniu(spolka_maly_2026, date(2027, 1, 10)).pozycje

    pit8ar = [p for p in pozycje if p.tytul.startswith("PIT-8AR za 2026 r.")]
    assert len(pit8ar) == 1
    assert pit8ar[0].termin == date(2027, 2, 1)
    assert "przesunięty z 31.01.2027" in pit8ar[0].zdanie


def test_pit8ar_roczny_znika_po_zlozeniu(spolka_maly_2026):
    _wyplata_odsetek_2026(spolka_maly_2026.conn)
    zlozenia_model.zapisz(
        spolka_maly_2026.conn, kanal="inny", rodzaj="PIT-8AR", zlozono="2027-01-29", okres="2026"
    )

    pozycje = _skrzynka_w_dniu(spolka_maly_2026, date(2027, 1, 10)).pozycje

    assert not [p for p in pozycje if p.tytul.startswith("PIT-8AR za 2026 r.")]


def test_zaprzestanie_w_marcu_zostawia_niezlozone_pit_po_terminie(conn, monkeypatch):
    """JDG kończy działalność 31.03.2027 z wypłatami w 2027 r. Przy zaprzestaniu PIT-4R, PIT-11 i PIT-8AR mają dzień
    zaprzestania jako termin (art. 38 ust. 1b, art. 42g ust. 2 ustawy o PIT). Od 1.04.2027 niezłożone zostają jako
    „Po terminie” i znikają dopiero po odnotowaniu złożenia; PIT-11 złożony znika, a dwa pozostałe zostają."""
    monkeypatch.setattr(skrzynka, "_lata_wyplat_zatwierdzonych", lambda _conn: {2027})
    monkeypatch.setattr(skrzynka, "_lata_pit8ar", lambda _conn: [2027])
    koniec = date(2027, 3, 31)

    dzien_zaprzestania = skrzynka._terminy_zaprzestania_po_terminie(conn, koniec, koniec)
    assert dzien_zaprzestania == []

    po_terminie = skrzynka._terminy_zaprzestania_po_terminie(conn, koniec, date(2027, 4, 1))
    opisy = sorted(t.opis.split(" za ")[0] for t in po_terminie)
    assert opisy == ["Po terminie: PIT-11", "Po terminie: PIT-4R", "Po terminie: PIT-8AR"]
    assert all(t.data == koniec for t in po_terminie)
    assert all(t.naprawa and "zlozenia dodaj" in t.naprawa for t in po_terminie)

    zlozenia_model.zapisz(conn, kanal="inny", rodzaj="PIT-11", zlozono="2027-04-02", okres="2027")

    po_terminie = skrzynka._terminy_zaprzestania_po_terminie(conn, koniec, date(2027, 4, 1))
    opisy = sorted(t.opis.split(" za ")[0] for t in po_terminie)
    assert opisy == ["Po terminie: PIT-4R", "Po terminie: PIT-8AR"]


def test_pit8ar_przy_zaprzestaniu_w_oknie_pit4r_nie_ma_zwyklego_terminu(conn, monkeypatch):
    """Zaprzestanie 31.01.2027 jest w oknie PIT-4R za 2026 (art. 38 ust. 1b), więc PIT-8AR za 2026 ma dzień zaprzestania,
    a zwykły termin 1.02.2027 znika. Zaprzestanie 1.02.2027 jest już po terminie ustawowym i zwykły termin zostaje."""
    monkeypatch.setattr(skrzynka, "_lata_pit8ar", lambda _conn: [2026])

    w_oknie = skrzynka._terminy_pit8ar_roczne(conn, date(2027, 1, 31))
    assert w_oknie == []
    przy = [
        d
        for d, opis, _polecenie in skrzynka._terminy_pit_przy_zaprzestaniu(conn, date(2027, 1, 31))
        if opis.startswith("PIT-8AR za 2026 r.")
    ]
    assert przy == [date(2027, 1, 31)]

    po_ustawowym = skrzynka._terminy_pit8ar_roczne(conn, date(2027, 2, 1))
    assert [d for d, _opis in po_ustawowym] == [date(2027, 1, 31)]
