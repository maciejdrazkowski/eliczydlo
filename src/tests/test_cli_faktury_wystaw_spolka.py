"""Kryterium odbioru z wiersza poleceń — dowody Z BAZY
.

Wcześniej `faktury wystaw` na bazie spółki z o.o. kończyło się
WPISEM W KPiR (`uslugi.faktury.wystaw_i_zaksieguj` -> `kpir_wpis`) —
wierszem podatkowej księgi przychodów i rozchodów w bazie podmiotu,
który tej księgi nie prowadzi. To jest luka, a jej skutek jest
nieodwracalny inaczej niż przez storno, więc dowodem nie może być
komunikat na ekranie: każdy z trzech testów niżej czyta bazę SELECT-em.

1. Wpłata zaliczki CIT PRZECHODZI — (funkcje jawnie
   wspólne) działa; zbramkowanie ewidencji wpłat odebrałoby spółce
   jedyne miejsce zapisu wpłaty VAT i CIT.
2. `faktury wystaw` BEZ `--termin` na spółce odmawia i NIE zostawia
   faktury — reguła twarda 5: termin płatności wyznacza wymagalność
   rozrachunku i program go nie zgaduje.
3. Zły ZAPIS terminu też kończy się zdaniem, nie śladem stosu.
4. `faktury wystaw --termin` na spółce daje `dekret`, a `kpir_wpis`
   zostaje PUSTY.

Testy jadą przez `main(argv)`, tą samą drogą co właściciel — wzorzec
z `test_cli_ksiegi_amortyzacja.py`, razem z jego fixture spółki.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)
_TERMIN = "2027-03-24"
_NIP_NABYWCY = "1111111111"
_IBAN_WLASNY = "PL61109010140000071219812874"

@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka założona procedurą startu, z okresem obrotowym i planem
    kont zasianym przez CLI — ten sam kształt co w
    `test_cli_ksiegi_amortyzacja.py`."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    assert main(["--config", str(plik), "ksiegi", "okres", "otworz",
                 "--nazwa", "2027", "--od", _START.isoformat(),
                 "--do", _KONIEC.isoformat()]) == 0
    main(["--config", str(plik), "ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", _START.isoformat()])
    assert main(["--config", str(plik), "ksiegi", "konto", "zasiej",
                 "--od", _START.isoformat()]) == 0
    # Bez domyślnego rachunku własnego `faktury.wystaw` odmawia obu
    # formom prawnym (`FakturyError`, brak domyślnego rachunku) — warunek wstępny
    # wystawienia, bez związku z torem księgowym.
    assert main(["--config", str(plik), "bank", "rachunek", "dodaj", "--waluta", "PLN",
                 "--nazwa", "Testowa sp. z o.o.",
                 "--iban", _IBAN_WLASNY, "--domyslny"]) == 0
    return plik

def _baza(plik: Path) -> sqlite3.Connection:
    return db.polacz(plik.parent / "dane" / "eliczydlo.db")

def _ile(plik: Path, tabela: str) -> int:
    conn = _baza(plik)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0])
    finally:
        conn.close()

def _wystaw(plik: Path, *dodatkowe: str, pozycja: str = "Usługa testowa:1:szt:1000.00:23") -> int:
    return main([
        "--config", str(plik), "faktury", "wystaw",
        "--rok", "2027",
        "--data", "2027-03-10",
        "--miejsce", "Gdańsk",
        "--sprzedawca-adres-l1", "ul. Testowa 1",
        "--sprzedawca-adres-l2", "80-000 Gdańsk",
        "--nip", _NIP_NABYWCY,
        "--nazwa", "Kontrahent Testowy",
        "--adres-l1", "ul. Nabywcy 2",
        "--adres-l2", "80-002 Gdańsk",
        "--pozycja", pozycja,
        "--jst", "nie", "--gv", "nie", "--tryb-vat", "vat",
        "--tryb", "offline",
        # Od 1.01.2027 tryb offline z jawnym przypadkiem awaryjnym:
        # --awaria przyjmuje wartość awaria|niedostepnosc|komunikat,
        # bo każdy ma inną dosyłkę (art. 106nf, 106nh, 106ng ustawy
        # o VAT) — testowa data sprzedaży jest z 2027.
        "--awaria", "niedostepnosc",
        *dodatkowe,
    ])

def test_wplata_zaliczki_cit_przechodzi_i_zostawia_wiersz(spolka: Path, capsys) -> None:
    """Dowód 1: ewidencja wpłat jest JEDNA dla obu form prawnych
    (migracja 0037 dopuszcza `zaliczka_cit`), więc brama toru KPiR nie ma
    prawa jej spółce odebrać."""
    assert main([
        "--config", str(spolka), "podatki", "wplata", "dodaj",
        "--rodzaj", "zaliczka_cit",
        "--data", "2027-03-20",
        "--okres", "2027-02",
        "--kwota", "1000,00",
    ]) == 0
    capsys.readouterr()

    conn = _baza(spolka)
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM wplata WHERE rodzaj = 'zaliczka_cit'"
        ).fetchone()[0] == 1
    finally:
        conn.close()

def test_wystawienie_bez_terminu_odmawia_i_nie_zostawia_faktury(spolka: Path, capsys) -> None:
    """Dowód 2 (reguła twarda 5): brak terminu płatności to ZATRZYMANIE
    z komunikatem, nie podstawiony domyślnik — i odmowa pada, zanim
    powstanie jakikolwiek wiersz faktury."""
    kod = _wystaw(spolka)

    assert kod == 1
    assert "--termin" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 0
    assert _ile(spolka, "dekret") == 0

def test_zly_zapis_terminu_konczy_sie_komunikatem_nie_sladem_stosu(spolka: Path, capsys) -> None:
    """Literówka w dacie to też odpowiedź dla właściciela, nie awaria
    programu — `date.fromisoformat` rzuca `ValueError`, który
    nieprzechwycony wypisałby ślad stosu zamiast zdania."""
    kod = _wystaw(spolka, "--termin", "24.03.2027")

    assert kod == 1
    assert "RRRR-MM-DD" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 0

def test_wystawienie_z_terminem_daje_dekret_a_kpir_zostaje_pusty(spolka: Path, capsys) -> None:
    """Dowód 3: ta sama komenda co dla jednoosobowej
    działalności wybiera na spółce kompozycję ksiąg rachunkowych —
    `dekret` rośnie, `kpir_wpis` zostaje pusty."""
    assert _ile(spolka, "kpir_wpis") == 0

    kod = _wystaw(spolka, "--termin", _TERMIN)

    assert kod == 0
    wydruk = capsys.readouterr().out
    assert "zadekretowano w dzienniku księgowań" in wydruk
    assert "zaksięgowano w KPIR" not in wydruk
    assert _ile(spolka, "kpir_wpis") == 0
    assert _ile(spolka, "dekret") >= 1
    assert _ile(spolka, "rejestr_vat_sprzedaz") == 1


def test_wystawienie_w_nowym_zapisie_pozycji_zapisuje_pozycje_w_bazie(spolka: Path, capsys) -> None:
    """Jedno pełne wystawienie CLI w nowym zapisie `--pozycja`: pozycja z załącznikiem nr 15 i rodzajem usługi
    trafia do bazy z tymi wartościami (liczby i flagi wpisane ręcznie)."""
    kod = _wystaw(
        spolka,
        "--termin", _TERMIN,
        pozycja='nazwa="Audyt strony, etap 1" ilosc=1 jm=usł. cena=1000,00 vat=23 zalacznik15=tak rodzaj=usluga',
    )

    assert kod == 0
    assert "zadekretowano w dzienniku księgowań" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 1
    conn = _baza(spolka)
    try:
        pozycje = [tuple(w) for w in conn.execute(
            "SELECT nazwa, jm, stawka_vat, zalacznik_15, towar_zal15 FROM pozycja_faktury_sprzedazy"
        )]
    finally:
        conn.close()
    assert pozycje == [("Audyt strony, etap 1", "usł.", "23", 1, 0)]


def test_dawny_dlugi_zapis_w_cli_odmawia_bez_faktury(spolka: Path, capsys) -> None:
    """Dawny zapis z dwukropkami nie zostawia faktury i odmowa podaje tę samą pozycję w nowym zapisie."""
    kod = _wystaw(spolka, "--termin", _TERMIN, pozycja="Usługa testowa:1:szt:1000.00:23:tak")

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "dawny zapis z dwukropkami" in wyjscie
    assert "nazwa=" in wyjscie
    assert _ile(spolka, "faktura_sprzedazy") == 0

# ---------------------------------------------------------------------
# Dwa braki toru ksiąg, których nie mierzyła
# ---------------------------------------------------------------------

def _slad_srodowiska(plik: Path) -> tuple[str | None, str | None] | None:
    """Wiersz `ksef_srodowisko_jednorazowe` z dziennika zdarzeń — ślad po
    biegu na jawnym `--srodowisko` odbiegającym od `config.toml`
. Nazwa operacji jest OSOBNA od `ksef_zmiana_srodowiska`
    (trwałe przełączenie z okna Ustawienia), bo `config.toml` po tym
    biegu zostaje nietknięty."""
    conn = _baza(plik)
    try:
        wiersz = conn.execute(
            "SELECT dane_przed, dane_po FROM dziennik_zdarzen "
            "WHERE operacja = 'ksef_srodowisko_jednorazowe'"
        ).fetchone()
    finally:
        conn.close()
    return None if wiersz is None else (wiersz[0], wiersz[1])

def test_tor_ksiag_zapisuje_slad_jednorazowego_srodowiska(
    spolka: Path, capsys
) -> None:
    """MUTACJA-DOWOD: `_zapisz_slad_srodowiska_
    cli` stało WYŁĄCZNIE w gałęzi KPiR polecenia `faktury wystaw`.
    Faktura SPÓŁKI wysłana na jednorazowe `--srodowisko prod` kończyła
    się kodem 0 i pełnym epilogiem, a w `dziennik_zdarzen` nie zostawało
    po tym nic — na pytanie kontroli „dokąd poszła TA faktura" program
    nie miał czym odpowiedzieć.

    Usunięcie wywołania z `_wystaw_fakture_w_ksiegach` czerwieni
    dokładnie ten test i żaden inny."""
    kod = _wystaw(
        spolka,
        "--termin", _TERMIN,
        "--srodowisko", "prod",
        "--potwierdzam-srodowisko",
    )

    assert kod == 0
    assert "OSTRZEŻENIE" in capsys.readouterr().out
    slad = _slad_srodowiska(spolka)
    assert slad is not None, (
        "faktura spółki poszła na jednorazowe środowisko, a dziennik "
        "zdarzeń o tym nie wie"
    )
    dane_przed, dane_po = slad
    assert "test" in str(dane_przed), "ślad nie mówi, skąd program przełączył"
    assert "prod" in str(dane_po), "ślad nie mówi, dokąd program przełączył"
    # Wystawienie NAPRAWDĘ doszło do skutku — inaczej ślad świadczyłby o
    # przełączeniu, którego skutkiem nie była żadna faktura.
    assert _ile(spolka, "dekret") >= 1

def test_tor_ksiag_bez_jawnego_srodowiska_nie_zostawia_sladu(
    spolka: Path, capsys
) -> None:
    """Druga strona tej samej decyzji: bieg BEZ `--srodowisko` wpisu NIE
    zostawia. Bez tego testu poprzedni spełniłby kod piszący do dziennika
    przy każdym wystawieniu — a wtedy wpis przestałby znaczyć „tu
    przełączono środowisko” i stałby się szumem."""
    assert _wystaw(spolka, "--termin", _TERMIN) == 0
    capsys.readouterr()

    assert _slad_srodowiska(spolka) is None

def test_tor_ksiag_odmawia_potwierdzeniu_9a(spolka: Path, capsys) -> None:
    """MUTACJA-DOWOD: `--potwierdz-9a` na
    torze ksiąg to ODMOWA, nie ciche zignorowanie.

    Parser przyjmuje tę flagę dla obu torów, a gałąź ksiąg nie
    przekazywała jej nigdzie — właściciel dostawał kod 0 i przekonanie,
    że coś potwierdził. Art. 9a ust. 3 ustawy o PIT chroni prawo do
    podatku LINIOWEGO osoby fizycznej; podatnik CIT nie ma czego
    potwierdzać, więc program mówi to wprost (reguła twarda 5).

    Dowód z bazy, nie z komunikatu: odmowa pada PRZED kompozycją, więc
    numer faktury nie zostaje zużyty."""
    kod = _wystaw(spolka, "--termin", _TERMIN, "--potwierdz-9a")

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD:" in wydruk
    assert "9a" in wydruk
    assert "CIT" in wydruk
    assert "CO ZROBIĆ" in wydruk

    assert _ile(spolka, "faktura_sprzedazy") == 0
    assert _ile(spolka, "dekret") == 0


def test_spolka_waluta_obca_odmawia_w_cli_przed_numerem(spolka: Path, capsys) -> None:
    """Księgi handlowe nie przeliczają kwot na złote, więc faktura w EUR z CLI to odmowa przed numerem.
    Odmowa stoi w domenie (`wystaw_zadekretuj_i_zasil_rejestr`), więc obowiązuje też bez okna i strony.

    Dowód z bazy: brak faktury i dekretu, a nie tylko komunikat."""
    kod = main([
        "--config", str(spolka), "faktury", "wystaw",
        "--rok", "2027", "--data", "2027-03-10", "--miejsce", "Gdańsk",
        "--sprzedawca-adres-l1", "ul. Testowa 1", "--sprzedawca-adres-l2", "80-000 Gdańsk",
        "--nip", "1111111111", "--nazwa", "Muster GmbH",
        "--adres-l1", "Hauptstr. 1", "--adres-l2", "10115 Berlin",
        "--nabywca-kraj", "DE", "--nabywca-rodzaj-id", "vat_ue",
        "--waluta", "EUR",
        "--kurs-vat", "4.2500", "--tabela-vat", "171/A/NBP/2027", "--data-kursu-vat", "2027-03-09",
        "--kurs-pit", "4.2600", "--tabela-pit", "171/A/NBP/2027", "--data-kursu-pit", "2027-03-09",
        "--pozycja", "Dostawa towaru:1:szt:1000.00:0 WDT",
        "--vat-ue-posrednik", "nie",
        "--jst", "nie", "--gv", "nie", "--tryb-vat", "vat", "--tryb", "offline", "--awaria", "niedostepnosc",
        "--termin", _TERMIN,
    ])

    assert kod == 1
    wydruk = capsys.readouterr().out
    assert "BŁĄD:" in wydruk
    assert "księgach handlowych" in wydruk
    assert _ile(spolka, "faktura_sprzedazy") == 0
    assert _ile(spolka, "dekret") == 0


def test_plan_na_spolce_powstaje_a_zatwierdzenie_odmawia_w_zamknietym_okresie(
    spolka: Path, capsys
) -> None:
    """Plany na spółce POWSTAJĄ (`faktury podobna`), a zatwierdzenie
    (`faktury wystaw-z-planu`) pyta o zamknięty okres obrotowy tym samym
    predykatem co reszta programu
    (`uslugi.zamkniecie_okresu.czy_miesiac_zamkniety`), PRZED rezerwacją
    numeru. Komunikat sprawdzany osobno: sam kod 1 odróżnia odmowę od
    zwykłego błędu. Dowód z bazy: plan zostaje `czeka`, faktura jest jedna
    (źródłowa), dekretu brak."""
    assert _wystaw(spolka, "--termin", _TERMIN) == 0
    assert main([
        "--config", str(spolka), "faktury", "podobna",
        "--faktura", "FV/2027/1", "--data", "2027-03-01", "--jst", "nie", "--gv", "nie",
    ]) == 0
    assert _ile(spolka, "plan_faktury") == 1
    fakty = _ile(spolka, "faktura_sprzedazy")
    dekrety = _ile(spolka, "dekret")
    assert fakty == 1 and dekrety == 1

    conn = _baza(spolka)
    try:
        conn.execute("UPDATE okres_obrotowy SET status = 'zamkniety'")
        conn.commit()
    finally:
        conn.close()

    assert main([
        "--config", str(spolka), "faktury", "wystaw-z-planu",
        "--plan", "1", "--data-wystawienia", "2027-03-01",
    ]) == 1
    assert "zamkniętego okresu obrotowego" in capsys.readouterr().out

    conn = _baza(spolka)
    try:
        status, numer = conn.execute(
            "SELECT status, numer FROM plan_faktury WHERE id = 1"
        ).fetchone()
        assert status == "czeka" and numer is None
        assert conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == fakty
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == dekrety
    finally:
        conn.close()


def test_rachunek_w_innej_walucie_odmawia_na_torze_ksiag_po_ostrzezeniu(spolka: Path, capsys) -> None:
    """Rachunek domyślny w EUR przy fakturze w PLN: CLI najpierw pokazuje ostrzeżenie, a potem odmawia wystawienia.
    Odmowa `faktury.rachunek_w_innej_walucie` stoi przed numerem, więc na torze ksiąg rachunkowych nie powstaje ani
    faktura, ani dekret. Ostrzeżenie idzie przed rozgałęzieniem na tor KPiR i tor ksiąg, więc oba tory mówią to samo."""
    assert main(["--config", str(spolka), "bank", "rachunek", "dodaj", "--waluta", "EUR",
                 "--nazwa", "Konto walutowe", "--iban", "PL27114020040000300201355387", "--domyslny"]) == 0
    capsys.readouterr()

    kod = _wystaw(spolka, "--termin", _TERMIN)

    wydruk = capsys.readouterr().out
    assert "OSTRZEŻENIE (rachunek): Domyślny rachunek firmy jest w walucie EUR, a faktura w walucie PLN." in wydruk
    assert "BŁĄD:" in wydruk and "Nic nie zapisano." in wydruk
    assert kod == 1
    assert _ile(spolka, "faktura_sprzedazy") == 0
    assert _ile(spolka, "dekret") == 0
