"""Testy `uslugi.pulpit` dla spółki.

Wcześniej karta "Miesiące bez wpisów" liczyła się z `kpir_wpis`
(`kpir.stan.stan_ksiegi`, `uslugi/pulpit.py:14/15/100/101`), którego
spółka z o.o. nie ma i mieć nie powinna — skutkiem był Pulpit pokazujący
WSZYSTKIE miesiące roku jako "bez wpisu", nawet gdy dziennik księgowań
miał zatwierdzony dekret w danym miesiącu,
"Dla spółki karta 'miesiące bez wpisów' pokazuje więc
wszystkie miesiące roku — bo `kpir_wpis` spółki jest i ma być pusty.").

Trzy testy z dowodem mutacyjnym zamówione:
1. Miesiąc z zatwierdzonym dekretem NIE jest wykazany jako "bez wpisu".
2. JDG (para kontrolna) zachowuje się dokładnie jak dotąd — bez tej
   pary punkt 1 dowodziłby tylko, że coś się zmieniło, nie CO.
3. Terminy spółki nie zawierają "PIT-36L" — spina Pulpit ze Skrzynką
   i wyklucza rozjazd dwóch terminarzy (Ryzyko a, plan).

Podmiot jest SYNTETYCZNĄ SPÓŁKĄ założoną procedurą startu
(`uslugi.inicjacja.zaloz_podmiot(..., forma_prawna="sp_zoo")`), nie
ręcznie sklejoną `Konfiguracja` — ten sam powód, co w
`test_uslugi_rozliczenie_spolka.py`: gałąź `sp_zoo` szablonu
`config.toml` nie ma sekcji `[podatnik]`, więc test na ręcznej
konfiguracji przechodziłby tam, gdzie program się wywraca.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.ksiegi import osoba
from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from eliczydlo.uslugi import pulpit as uslugi_pulpit
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, potwierdz_stawke_cit_testowo

_START = date(2026, 1, 1)
_KONIEC = date(2026, 12, 31)
_DZIS = date(2026, 8, 26)
# Miesiąc z kryterium odbioru (zgodny z: `_OKRES = "2026-08"`).
_DEKRET_DATA = date(2026, 8, 10)


@pytest.fixture
def spolka(tmp_path: Path):
    """Spółka z o.o. z otwartym okresem obrotowym 2026, zasianym planem
    kont i kartoteką podatkową — podmiot, któremu wolno już zaksięgować
    dekret i za którego program umie policzyć termin zaliczki CIT.

    Kartoteka doszła z: od termin zaliczki CIT
    liczy się z `ProfilCit.czestotliwosc_zaliczek`, a nie z kalendarza,
    więc spółka bez kartoteki nie dostaje terminu (dostaje powód —
    `test_spolka_bez_kartoteki_ma_uwage_zamiast_terminu`)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START, data_do=_KONIEC
    )
    osoba.ustal(conn, nazwa="Anna Testowa", od=_START)
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START)
    uslugi_cit.ustal_profil(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START,
        status_podatnika="maly",
        czestotliwosc_zaliczek="miesieczna",
        podstawa="przychód 2025 poniżej limitu — protokół ZW nr 1/2026",
    )
    potwierdz_stawke_cit_testowo(conn)
    yield cfg, conn
    conn.close()


@pytest.fixture
def spolka_bez_okresu(tmp_path: Path):
    """Spółka tuż po `podmiot zaloz`: bez okresu obrotowego i bez
    kartoteki — stan, w którym Pulpit nie ma czego policzyć."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka-bez-okresu",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


@pytest.fixture
def jdg(tmp_path: Path):
    """Jednoosobowa działalność — druga gałąź tej samej funkcji."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "jdg",
        kontekst=kontekst_testowy("założenie JDG"),
        nip=NIP_TESTOWY,
        nazwa="Testowa działalność",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    yield cfg, conn
    conn.close()


def _zaksieguj_dekret_sierpnia(conn) -> None:
    """Jeden dekret zatwierdzony w sierpniu — dowód z bazy dla testu 1,
    ten sam wzorzec kont (130/700) co `test_uslugi_rozliczenie_spolka
    .py::test_dekret_roboczy_blokuje_wysylke_jpk_v7m`."""
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst_testowy("dekret sierpnia — dowód wpisu"),
        data_operacji=_DEKRET_DATA,
        data_zaksiegowania=_DEKRET_DATA,
        opis="Sprzedaż usługi testowej",
        pozycje=[
            PozycjaDekretu(konto_numer="130", strona="Wn", kwota=Decimal("500.00")),
            PozycjaDekretu(konto_numer="700", strona="Ma", kwota=Decimal("500.00")),
        ],
    )


def test_miesiac_z_dekretem_nie_jest_bez_wpisu(spolka) -> None:
    """Kryterium odbioru test 1.

    MUTACJA-DOWOD: cofnięcie rozgałęzienia w `dane_pulpitu`
    (powrót do `stan_ksiegi(conn, rok)` dla obu torów, jak przed)
    czerwieni ten test — sierpień wróciłby na listę "bez wpisu", bo
    `kpir_wpis` spółki jest i ma być pusty."""
    cfg, conn = spolka
    _zaksieguj_dekret_sierpnia(conn)

    wynik = uslugi_pulpit.dane_pulpitu(cfg, conn, rok=2026, dzisiaj=_DZIS)

    assert "2026-08" not in wynik.miesiace_bez_wpisow
    # Lipiec NADAL bez dekretu — dowód, że sierpień znika z powodu
    # dekretu, a nie dlatego, że lista w ogóle przestała się liczyć.
    assert "2026-07" in wynik.miesiace_bez_wpisow
    assert wynik.rodzaj_ksiegi == "ksiegi_handlowe"


def test_jdg_zachowuje_sie_jak_dotad(jdg) -> None:
    """Kryterium odbioru test 2 — para kontrolna testu 1.

    Bez tego testu punkt 1 dowodziłby tylko, że COŚ się zmieniło w
    `dane_pulpitu`, nie że zmiana trafiła wyłącznie w gałąź ksiąg
    rachunkowych. Tor KPiR (JDG) nie ma tu żadnego dekretu ani wpisu —
    oba miesiące od początku roku do dziś zostają "bez wpisu", tak jak
    przed."""
    cfg, conn = jdg

    wynik = uslugi_pulpit.dane_pulpitu(cfg, conn, rok=2026, dzisiaj=_DZIS)

    assert "2026-07" in wynik.miesiace_bez_wpisow
    assert "2026-08" in wynik.miesiace_bez_wpisow
    assert wynik.rodzaj_ksiegi == "kpir"


def test_terminy_spolki_bez_pit_36l(spolka) -> None:
    """Kryterium odbioru test 3.

    MUTACJA-DOWOD: usunięcie filtra terminów w gałęzi ksiąg
    rachunkowych (powrót do gołego `tuple(najblizsze(dzisiaj))` dla obu
    torów) czerwieni ten test — `terminarz.model.najblizsze` miesza dziś
    "Składka ZUS i zaliczka PIT-36L" (art. 44 ustawy o PIT, wyłącznie
    osoba fizyczna) z terminem JPK_V7 (wspólny) bez rozróżnienia formy
    prawnej. Spina Pulpit ze Skrzynką — oba ekrany mają pokazywać
    ten sam zestaw terminów temu samemu podmiotowi."""
    cfg, conn = spolka

    wynik = uslugi_pulpit.dane_pulpitu(cfg, conn, rok=2026, dzisiaj=_DZIS)

    assert wynik.rodzaj_ksiegi == "ksiegi_handlowe"
    assert not any("PIT-36L" in t.opis for t in wynik.terminy)
    # Termin JPK_V7 zostaje — wspólny obu formom, filtr nie ma czyścić
    # listy do zera.
    assert wynik.terminy
    # Styk Pulpit nie filtruje katalogu sam — bierze zestaw
    # spółki ze Skrzynki, więc widzi zaliczkę CIT i dokładnie te same
    # terminy, co ekran Skrzynki temu samemu podmiotowi tego samego dnia.
    assert any("CIT" in t.opis for t in wynik.terminy)
    assert [t.opis for t in wynik.terminy] == [
        t.opis for t in uslugi_skrzynka.terminy_podmiotu(cfg, conn, _DZIS)
    ]


# ---------------------------------------------------------------------
# Config bez pola formy prawnej
# ---------------------------------------------------------------------


def test_pulpit_liczy_sie_na_configu_bez_formy_prawnej(tmp_path: Path) -> None:
    """Config SPRZED pola `[firma] forma_prawna` (a taki ma każda
    baza założona, zanim to pole powstało) nie ma prawa zamknąć Pulpitu.

    MUTACJA-DOWOD: przywrócenie `rodzaj_ksiegi = cfg.rodzaj_ksiegi`
    w `uslugi.pulpit.dane_pulpitu` czerwieni WYŁĄCZNIE ten test —
    `KonfiguracjaError` leci z właściwości, zanim ktokolwiek zdąży
    zapytać `prowadzi_ksiegi_handlowe`. Dowodem jest tor: `rodzaj_ksiegi
    == "kpir"`, dokładnie ta odpowiedź, którą trzy linie niżej dawał
    `terminy_podmiotu`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "przed-d10",
        kontekst=kontekst_testowy("założenie podmiotu"),
        nip=NIP_TESTOWY,
        nazwa="Podmiot sprzed",
        data_rozpoczecia=_START,
        forma_prawna="jdg",
    )
    # Usunięcie klucza z pliku, nie podmiana obiektu: chodzi o config,
    # który NAPRAWDĘ leży na dysku u właściciela od czasu sprzed.
    tekst = wynik.plik_config.read_bytes().decode("utf-8")
    bez_formy = "\n".join(
        linia for linia in tekst.splitlines() if "forma_prawna" not in linia
    )
    wynik.plik_config.write_bytes((bez_formy + "\n").encode("utf-8"))

    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        with pytest.raises(KonfiguracjaError):
            _ = cfg.rodzaj_ksiegi
        dane = uslugi_pulpit.dane_pulpitu(cfg, conn, rok=2026, dzisiaj=_DZIS)
    finally:
        conn.close()

    assert dane.rodzaj_ksiegi == "kpir"
    # Bez formy prawnej program nie wie, jakiego wzoru zeznania i terminów użyć, więc nie liczy żadnego
    # terminu (odmowa `konfiguracja.forma_prawna_brak` zamiast zgadywania formy) i mówi to w uwadze.
    assert dane.terminy == ()
    assert "konfiguracja.forma_prawna_brak" in dane.terminy_uwaga


def test_spolka_bez_okresu_ma_uwage_terminow(spolka_bez_okresu) -> None:
    """ Pulpit spółki bez okresu obrotowego ma POWIEDZIEĆ, czego nie
    umie policzyć — pusta karta terminów wygląda jak „nic nie czeka".

    MUTACJA-DOWOD: ustawienie `terminy_uwaga=""` na stałe w
    `dane_pulpitu` czerwieni ten test na asercji `"CIT-8" in dane
    .terminy_uwaga`."""
    cfg, conn = spolka_bez_okresu

    dane = uslugi_pulpit.dane_pulpitu(cfg, conn, rok=2026, dzisiaj=_DZIS)

    assert dane.terminy_uwaga, dane
    assert "CIT-8" in dane.terminy_uwaga, dane.terminy_uwaga
    assert "okresu obrotowego" in dane.terminy_uwaga, dane.terminy_uwaga
    # To samo zdanie, co karta Skrzynki — jedno źródło, dwa ekrany.
    assert dane.terminy_uwaga == uslugi_skrzynka.uwaga_terminow(cfg, conn, _DZIS)


def test_spolka_bez_okresu_na_biezacy_rok_nie_liczy_luk(spolka_bez_okresu) -> None:
    """Spółka bez okresu obrotowego na bieżący rok: pusta lista miesięcy to nie „brak luk”, bo nic nie policzono.
    Kompletność jest nieliczona z powodem i drogą do założenia okresu. Po założeniu okresu liczy się normalnie.

    MUTACJA-DOWOD: usunięcie gałęzi `if not okresy_roku` z `dane_pulpitu` czerwieni asercje na `miesiace_liczone`
    i `powod_nieliczenia`."""
    cfg, conn = spolka_bez_okresu

    dane = uslugi_pulpit.dane_pulpitu(cfg, conn, rok=2026, dzisiaj=_DZIS)

    assert dane.miesiace_bez_wpisow == ()
    assert dane.miesiace_liczone is False
    assert dane.powod_nieliczenia == uslugi_pulpit.POWOD_BRAK_OKRESU.format(rok=2026)
    assert "Brak okresu obrotowego na 2026 rok" in dane.powod_nieliczenia
    assert "ksiegi okres otworz" in dane.powod_nieliczenia
    # Stopka liczy to jako rzecz do sprawdzenia: „nic nie wymaga uwagi” przy nieznanej kompletności byłoby nieprawdą.
    assert dane.do_sprawdzenia >= 1

    uslugi_ksiegi.otworz_okres_obrotowy(
        conn,
        kontekst=kontekst_testowy("okres roku 2026"),
        nazwa="2026",
        data_od=_START,
        data_do=_KONIEC,
    )
    po_okresie = uslugi_pulpit.dane_pulpitu(cfg, conn, rok=2026, dzisiaj=_DZIS)
    assert po_okresie.miesiace_liczone is True
    assert po_okresie.powod_nieliczenia == ""


def test_miesiace_bez_dekretow_nie_wychodza_poza_okres_obrotowy(
    tmp_path: Path,
) -> None:
    """ kandydatem na „miesiąc bez dekretu" jest wyłącznie miesiąc
    NALEŻĄCY do okresu obrotowego.

    Okres tej spółki trwa od 1 marca do 31 grudnia 2026, a księga ruszyła
    1 stycznia. Styczeń i luty nie są miesiącami zaniedbanymi — nie ma w
    nich czego księgować, bo nie należą do żadnego okresu.

    MUTACJA-DOWOD: powrót do `_miesiace_bez_wpisow(obecne, od_
    miesiaca, do_miesiaca)` dla gałęzi ksiąg czerwieni ten test na
    asercji `"2026-01" not in dane.miesiace_bez_wpisow`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka-okres-od-marca",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy("okres od marca"),
            nazwa="2026 od marca",
            data_od=date(2026, 3, 1),
            data_do=_KONIEC,
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(2026, 3, 1))
        dane = uslugi_pulpit.dane_pulpitu(cfg, conn, rok=2026, dzisiaj=_DZIS)
    finally:
        conn.close()

    assert "2026-01" not in dane.miesiace_bez_wpisow, dane.miesiace_bez_wpisow
    assert "2026-02" not in dane.miesiace_bez_wpisow, dane.miesiace_bez_wpisow
    # Marzec należy do okresu i dekretu nie ma — zostaje na liście, żeby
    # dowód nie polegał na wyczyszczeniu jej do zera.
    assert "2026-03" in dane.miesiace_bez_wpisow, dane.miesiace_bez_wpisow
    # Wrzesień jest po `dzisiaj` — lista mówi o zaległościach, nie o
    # przyszłości.
    assert "2026-09" not in dane.miesiace_bez_wpisow, dane.miesiace_bez_wpisow
