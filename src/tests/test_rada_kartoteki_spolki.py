"""Rada „CO UZUPEŁNIĆ” kartoteki statusu VAT spółki: odmowa bramy JPK, wykonanie polecenia z rady i tekst bez „profil”.

Gdy rada podaje polecenie, test wykonuje je przez CLI (`main`, ta sama droga co u właściciela) i sprawdza, że brama
przechodzi. Wartości, których program nie zna (data, status, podstawa, powód, odpowiedzi JPK), podstawia test.
Gdy program nie wie, od kiedy spółka ma status, rada nie ma gotowego polecenia i test sprawdza jej słowa.
Tekst firmy jest sprawdzany osobno, żeby nie zmienił się bez zgody.
"""

from __future__ import annotations

import re
import shlex
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.bledy import NieprawidloweDaneError, VatJpkError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.jpk import v7k
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import jpk as uslugi_jpk
from eliczydlo.uslugi import vat_spolki as uslugi_vat_spolki
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_PODSTAWA = "VAT-R przyjęty 20.02.2027"
_POWOD = "test: kartoteka bez wpisu"


def _zaloz(tmp_path: Path, nazwa_katalogu: str, forma_prawna: str):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / nazwa_katalogu,
        kontekst=kontekst_testowy("rada kartoteki: założenie"),
        nip=NIP_TESTOWY,
        nazwa="Testowa",
        data_rozpoczecia=_START,
        forma_prawna=forma_prawna,
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    polaczenie = db.polacz(wynik.sciezka_bazy)
    return wynik.plik_config, cfg, polaczenie


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z pustym statusem VAT w configu i bez kartoteki (stan po założeniu przez program)."""
    plik, cfg, conn = _zaloz(tmp_path, "spolka", "sp_zoo")
    yield plik, cfg, conn
    conn.close()


@pytest.fixture
def jdg(tmp_path: Path):
    _, cfg, conn = _zaloz(tmp_path, "jdg", "jdg")
    yield cfg, conn
    conn.close()


def _odmowa(brama, conn, cfg, okres: str) -> str:
    with pytest.raises(VatJpkError) as blad:
        brama(conn, cfg, okres)
    return str(blad.value)


def _tokeny_z_rady(rada: str, status: str, *, od: str = "2027-02-01", czestotliwosc: str = "miesieczna") -> list[str]:
    """Polecenie z rady z podstawionymi wartościami. Przy statusie czynnym dopisuje flagi odpowiedzi JPK i metody,
    bo rada podaje je jako potrzebne tylko przy tym statusie (ustal bez wpisu ich nie ma w poleceniu)."""
    polecenie = re.search(r"`(vat-spolki [^`]+)`", rada).group(1)
    polecenie = polecenie.replace("<RRRR-MM-DD>", od).replace("<czynny|zwolniony|niezarejestrowany>", status)
    polecenie = polecenie.replace("miesieczna|kwartalna", czestotliwosc).replace("tak|nie", "nie")
    polecenie = polecenie.replace("'<skąd wiadomo>'", f"'{_PODSTAWA}'")
    polecenie = polecenie.replace("'<co było wpisane źle i dlaczego>'", f"'{_POWOD}'")
    tokeny = shlex.split(polecenie)
    if status == "czynny" and "--czestotliwosc-jpk" not in tokeny:
        tokeny += ["--czestotliwosc-jpk", czestotliwosc, "--metoda-kasowa", "nie"]
    return tokeny


def _wykonaj_z_cli(plik: Path, tokeny: list[str]) -> None:
    assert main(["--config", str(plik), *tokeny]) == 0


def _wpis_sprzed_migracji_0480(conn) -> None:
    """Wiersz czynny bez częstotliwości i metody (migracja 0480 nie uzupełniła go)."""
    conn.execute(
        "INSERT INTO profil_vat_spolki "
        "(obowiazuje_od, obowiazuje_do, status_vat, podstawa, czestotliwosc_jpk, metoda_kasowa) "
        "VALUES ('2027-01-01', NULL, 'czynny', 'VAT-R przed migracją', NULL, NULL)"
    )
    conn.commit()


def test_brak_wpisu_rada_ustal_wykonana_przechodzi(spolka):
    plik, cfg, conn = spolka
    okres = "2027-02"

    odmowa = _odmowa(uslugi_jpk._wymagaj_metody_miesiecznej, conn, cfg, okres)

    # Dzień, od którego spółka ma status, zna właściciel: rada podaje tylko najpóźniejszą datę (początek lutego).
    assert "vat-spolki ustal --od <RRRR-MM-DD> --status-vat <czynny|zwolniony|niezarejestrowany>" in odmowa
    assert "nie później niż 2027-02-01" in odmowa
    assert "profil" not in odmowa.lower()
    _wykonaj_z_cli(plik, _tokeny_z_rady(odmowa, "czynny"))
    uslugi_jpk._wymagaj_metody_miesiecznej(conn, cfg, okres)


def test_wpis_bez_czestotliwosci_rada_popraw_wykonana_przechodzi(spolka):
    plik, cfg, conn = spolka
    _wpis_sprzed_migracji_0480(conn)
    okres = "2027-03"

    odmowa = _odmowa(uslugi_jpk._wymagaj_metody_miesiecznej, conn, cfg, okres)

    assert "vat-spolki popraw --od 2027-01-01 --status-vat czynny" in odmowa
    assert "--powod '<co było wpisane źle i dlaczego>'" in odmowa
    assert "profil" not in odmowa.lower()
    _wykonaj_z_cli(plik, _tokeny_z_rady(odmowa, "czynny"))
    uslugi_jpk._wymagaj_metody_miesiecznej(conn, cfg, okres)


def _zloz_jpk_v7m(conn, okres: str) -> None:
    conn.execute(
        "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo) "
        "VALUES ('inny', 'JPK_V7M', ?, '2027-05-20', 'przyjete', 'recznie')",
        (okres,),
    )
    conn.commit()


def test_wpis_bez_czestotliwosci_przy_zlozonym_jpk_ma_w_radzie_zapisana_podstawe(spolka):
    """Uzupełnienie wpisu za rozliczony okres przechodzi tylko z zapisaną podstawą, więc rada ją podaje."""
    plik, cfg, conn = spolka
    _wpis_sprzed_migracji_0480(conn)
    _zloz_jpk_v7m(conn, "2027-02")
    okres = "2027-03"

    odmowa = _odmowa(uslugi_jpk._wymagaj_metody_miesiecznej, conn, cfg, okres)

    assert "--podstawa 'VAT-R przed migracją'" in odmowa
    _wykonaj_z_cli(plik, _tokeny_z_rady(odmowa, "czynny"))
    uslugi_jpk._wymagaj_metody_miesiecznej(conn, cfg, okres)


def test_rada_kwartalna_wskazuje_wpis_bez_odpowiedzi_a_nie_pierwszy(spolka):
    """Niezarejestrowany do 30.04, czynny bez odpowiedzi od 1.05. II kwartał obejmuje oba wpisy, a uzupełnienia
    wymaga tylko drugi. Po nim brama JPK_V7K za czerwiec przechodzi."""
    plik, cfg, conn = spolka
    conn.executemany(
        "INSERT INTO profil_vat_spolki (obowiazuje_od, obowiazuje_do, status_vat, podstawa) VALUES (?, ?, ?, ?)",
        [
            ("2027-01-01", "2027-04-30", "niezarejestrowany", "brak VAT-R"),
            ("2027-05-01", None, "czynny", "VAT-R"),
        ],
    )
    conn.commit()
    pierwszy, ostatni = uslugi_vat_spolki.zakres_jpk("2027-06", kwartalna=True, od_dzialalnosci=_START)

    rada = uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=pierwszy, ostatni=ostatni)

    assert "vat-spolki popraw --od 2027-05-01 --status-vat czynny" in rada
    _wykonaj_z_cli(plik, _tokeny_z_rady(rada, "czynny", czestotliwosc="kwartalna"))
    wpis = uslugi_vat_spolki.podatki_status_vat.kartoteka_spolki(conn)[-1]
    assert (wpis.obowiazuje_od, wpis.czestotliwosc_jpk, wpis.metoda_kasowa) == (date(2027, 5, 1), "kwartalna", False)


def test_wpis_za_pozno_rada_nazywa_dni_i_warunek_a_nie_podaje_gotowej_daty(spolka):
    """Wpis od 1.03, pytanie o luty. Program nie wie, czy spółka była w lutym podatnikiem, więc nie każe cofnąć daty:
    mówi, kiedy wolno to zrobić. Po złożeniu JPK za marzec daty nie da się już zmienić i rada mówi to wprost."""
    _, cfg, conn = spolka
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("rada kartoteki: wpis za późno"),
        obowiazuje_od=date(2027, 3, 1),
        status_vat="czynny",
        podstawa=_PODSTAWA,
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
    )
    okres = "2027-02"

    odmowa = _odmowa(uslugi_jpk._wymagaj_metody_miesiecznej, conn, cfg, okres)

    assert "nie obejmuje dni od 2027-02-01 do 2027-02-28" in odmowa
    assert "Jeżeli spółka miała ten status już wcześniej, a data we wpisie jest błędna" in odmowa
    assert "Jeżeli wcześniej status był inny, daty nie zmieniaj" in odmowa
    assert "--od 2027" not in odmowa
    assert "profil" not in odmowa.lower()

    _zloz_jpk_v7m(conn, "2027-03")
    po_zlozeniu = _odmowa(uslugi_jpk._wymagaj_metody_miesiecznej, conn, cfg, okres)
    assert "Program nie zmieni daty wpisu od 2027-03-01" in po_zlozeniu
    assert "--nowy-od" not in po_zlozeniu


def test_metoda_kasowa_przy_jpk_miesiecznym_odmawia_bez_slowa_profil(spolka):
    _, cfg, conn = spolka

    with pytest.raises(NieprawidloweDaneError) as blad:
        uslugi_vat_spolki.ustal(
            cfg,
            conn,
            kontekst=kontekst_testowy("rada kartoteki: sprzeczna odpowiedź"),
            obowiazuje_od=_START,
            status_vat="czynny",
            podstawa=_PODSTAWA,
            czestotliwosc_jpk="miesieczna",
            metoda_kasowa=True,
        )

    assert "--czestotliwosc-jpk kwartalna albo --metoda-kasowa nie" in str(blad.value)
    assert "profil" not in str(blad.value).lower()
    assert conn.execute("SELECT COUNT(*) FROM profil_vat_spolki").fetchone()[0] == 0


def test_przerwa_przed_niepierwszym_wpisem_mowi_ze_program_jej_nie_zamyka(spolka):
    """Dwa wpisy, przerwa przed drugim: `popraw --nowy-od` przesuwa tylko ostatni okres, więc rada nie
    podaje polecenia. Mówi, że JPK za ten okres, jeżeli się należy, przygotowuje się poza programem."""
    _, cfg, conn = spolka
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("rada kartoteki: pierwszy wpis"),
        obowiazuje_od=date(2027, 3, 1),
        status_vat="czynny",
        podstawa=_PODSTAWA,
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
    )
    uslugi_vat_spolki.ustal(
        cfg,
        conn,
        kontekst=kontekst_testowy("rada kartoteki: drugi wpis"),
        obowiazuje_od=date(2027, 6, 1),
        status_vat="czynny",
        podstawa=_PODSTAWA,
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
    )

    odmowa = _odmowa(uslugi_jpk._wymagaj_metody_miesiecznej, conn, cfg, "2027-02")

    assert "Program tych dni nie uzupełni" in odmowa
    assert "JPK za ten okres, jeżeli się należy, przygotowuje się poza programem" in odmowa
    assert "vat-spolki popraw --od" not in odmowa
    assert "vat-spolki ustal" not in odmowa
    assert "profil" not in odmowa.lower()


def test_rada_dla_zakresu_bez_dni_nie_rzuca_wyjatku(spolka):
    _, cfg, conn = spolka

    tekst = uslugi_vat_spolki.rada_metody_jpk(cfg, conn, pierwszy=date(2027, 1, 15), ostatni=date(2027, 1, 10))

    assert "nie ma dni" in tekst


def test_ostrzezenie_o_rejestracji_spolki_bez_wpisu_mowi_o_kartotece(spolka):
    _, cfg, conn = spolka

    tekst = v7k.ostrzezenie_kwartalne(cfg, conn, "2027-04", _START)

    assert "kartoteka statusu VAT spółki nie obejmuje dnia 2027-04-01" in tekst
    assert "profil" not in tekst.lower()


def test_skrzynka_spolki_bez_kartoteki_nie_mowi_o_profilu(spolka):
    """Skrzynka spółki bez wpisu VAT: żadna pozycja nie odsyła do profilu. Pozycje VAT dostają radę z kartoteki."""
    _, cfg, conn = spolka
    from eliczydlo.uslugi import skrzynka as uslugi_skrzynka

    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 4, 10), okres="2027-03", rok=2027)

    for pozycja in skrzynka.pozycje:
        tekst = f"{pozycja.tytul} {pozycja.zdanie} {pozycja.naprawa}"
        assert "profil" not in tekst.lower(), pozycja.identyfikator


def test_tekst_firmy_bez_wpisu_zostaje_przy_profilu(jdg):
    """Firma nie dostaje rady z kartoteki spółki: odmowa wskazuje profil, jak dotąd."""
    cfg, conn = jdg

    odmowa = _odmowa(uslugi_jpk._wymagaj_metody_miesiecznej, conn, cfg, "2027-02")

    assert "profil nie rozstrzyga statusu VAT tego okresu" in odmowa
    assert "vat-spolki" not in odmowa


def test_utrata_zwolnienia_spolki_bez_kartoteki_wskazuje_kartoteke(spolka, monkeypatch):
    """Spółka bez kartoteki po utracie zwolnienia (art. 113 ust. 5 ustawy o VAT): wysyłka JPK i płatności mówią o
    kartotece statusu VAT spółki, nie o profilu. Status z rejestru sprzedaży i dzień dotyczenia VAT podstawia monkeypatch,
    bo kartoteki w tym stanie nie ma; test sprawdza treść zdań, nie kwotę.

    MUTACJA-DOWOD: powrót do stałego `TEKST_VAT_UTRATA` w `tekst_vat_utrata` daje zdanie o profilu i test jest czerwony."""
    _, cfg, conn = spolka
    monkeypatch.setattr(podatki_profil, "jpk_dotyczy_okresu", lambda *a, **k: False)
    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda *a, **k: "utrata")
    okres = "2027-02"

    tekst = uslugi_rozliczenie.tekst_vat_utrata(cfg)
    assert "kartotekę statusu VAT spółki" in tekst
    assert "profil" not in tekst.lower()

    pozycja = uslugi_rozliczenie._pozycja_jpk(conn, cfg, okres)
    assert pozycja.podpis == "VAT należny: utrata zwolnienia"
    assert pozycja.powod_odmowy == tekst
    assert uslugi_rozliczenie._informacja_vat(conn, cfg, okres) == (tekst,)


def test_utrata_zwolnienia_firmy_bez_profilu_zostaje_przy_profilu(jdg, monkeypatch):
    """Ta sama sytuacja dla firmy: zdanie o utracie wskazuje profil podatkowy, jak dotad."""
    cfg, conn = jdg
    monkeypatch.setattr(podatki_profil, "jpk_dotyczy_okresu", lambda *a, **k: False)
    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda *a, **k: "utrata")
    okres = "2027-02"

    tekst = uslugi_rozliczenie.tekst_vat_utrata(cfg)
    assert tekst == uslugi_rozliczenie.TEKST_VAT_UTRATA
    assert "profil podatkowy" in tekst

    pozycja = uslugi_rozliczenie._pozycja_jpk(conn, cfg, okres)
    assert pozycja.powod_odmowy == tekst


def test_brak_metody_spolki_bez_kartoteki_nie_wskazuje_profilu(spolka, monkeypatch):
    """Spółka bez kartoteki i bez metody JPK: wysyłka dostaje radę z kartoteki, a tytuł przelewu VAT wskazuje kartotekę.
    Status VAT z rejestru sprzedaży w tytule podstawia monkeypatch (stan bez kartoteki nie ma pewnego odczytu)."""
    _, cfg, conn = spolka
    okres = "2027-02"

    pozycja = uslugi_rozliczenie._pozycja_jpk(conn, cfg, okres)
    assert pozycja.podpis == "Metoda rozliczenia VAT nieznana"
    assert "Kartoteka statusu VAT spółki nie rozstrzyga metody JPK za okres 2027-02" in pozycja.powod_odmowy
    assert "profil" not in pozycja.powod_odmowy.lower()

    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda *a, **k: "czynny")
    tytul = uslugi_rozliczenie._tytul_przelewu_vat(cfg, conn, okres, NIP_TESTOWY)
    assert "kartotekę statusu VAT spółki" in tytul
    assert "profil" not in tytul.lower()


def test_brak_metody_firmy_bez_profilu_wskazuje_profil(jdg, monkeypatch):
    """Firma bez profilu: tytuł przelewu i zdanie odmowy wskazują profil, nie kartotekę spółki."""
    cfg, conn = jdg
    monkeypatch.setattr(uslugi_zwolnienie_vat, "status_vat_na_dzien", lambda *a, **k: "czynny")
    okres = "2027-02"

    tytul = uslugi_rozliczenie._tytul_przelewu_vat(cfg, conn, okres, NIP_TESTOWY)
    assert "profil podatkowy" in tytul
    assert "statusu VAT spółki" not in tytul

    zdanie = uslugi_rozliczenie._brak_metody_za_okres(cfg, conn, okres)
    assert "Brak profilu podatkowego" in zdanie
    assert "statusu VAT spółki" not in zdanie
