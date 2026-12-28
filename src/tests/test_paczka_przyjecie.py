"""Przyjęcie paczki miesiąca: zapis zaznaczonych pozycji, odpowiedź na pytanie, odmowy i błędy po commicie.

Kwoty oczekiwane liczone ręcznie w komentarzach. Każdy test wchodzi przez usługę `uslugi.paczka` tą samą drogą co okno
i strona. Id faktur są jawne, bo klucz pozycji to `zakup:<id>`. Liczby wpisów KPiR liczy się różnicą względem stanu
sprzed wywołania, bo fixtura historii dokłada własny wpis (faktura 900). Kwoty w KPiR są tekstem w bazie, więc
porównuje się je przez `Decimal`, a nie przez literał liczbowy."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import eliczydlo.core.plik_wyniku as plik_wyniku
import pytest
from eliczydlo.bledy import BladProgramuError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.uslugi import bank as uslugi_bank
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import paczka as uslugi_paczka
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi.propozycje import model as propozycje_model
from tests.conftest import kontekst_testowy, oznacz_podmiot, oznacz_profil_vat
from tests.test_paczka_odczyt import _faktura, _historia, _regula

NIP_A = "1112223344"
NIP_B = "2223334455"
NIP_C = "3334445566"
OKRES = "2026-11"
PYTANIE_ZAMKNIETEGO = "Miesiąc faktury jest zamknięty. W którym miesiącu ująć koszt?"
PYTANIE_KOLUMNY = "W której kolumnie ująć koszt?"


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    kpir_model.zapisz_remanent_poczatkowy(polaczenie, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
            "kpir": {"prog_reguly_zakupu": 2},
        },
    )


def _zakupy_z_reguly(conn: sqlite3.Connection, ile: int) -> None:
    """`ile` zakupów po 100,00 od jednego sprzedawcy. Historia (100,00 w październiku) i reguła dają grupę z reguły."""
    oznacz_profil_vat(conn)
    _historia(conn, id_=900, nip=NIP_A, netto="100.00", kolumna="15")
    _regula(conn, NIP_A, "15")
    for id_ in range(1, ile + 1):
        _faktura(conn, id_=id_, nr=str(id_), nip=NIP_A, netto="100.00")


def _paczka(cfg: Konfiguracja, conn: sqlite3.Connection) -> dict[str, propozycje_model.PozycjaPaczki]:
    paczka = uslugi_paczka.paczka_miesiaca(cfg, conn, OKRES, kontekst=kontekst_testowy())
    return {p.klucz: p for p in paczka.pozycje}


def _liczba_wpisow_kpir(conn: sqlite3.Connection) -> int:
    """Wpisy zakupów KPiR. Remanent początkowy też jest wierszem `kpir_wpis` (pozycja 1 księgi), więc go pomijamy."""
    return int(
        conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_typ <> 'remanent_poczatkowy'").fetchone()[0]
    )


def _wpisy_kpir(conn: sqlite3.Connection) -> list[tuple[str, Decimal, Decimal]]:
    """(miesiąc, kolumna 12, kolumna 15) wpisów zakupów KPiR w kolejności zapisu, bez remanentu początkowego
    (ten ma miesiąc 2026-07 z daty spisu i zawsze idzie pierwszy). Pusta kwota w bazie to zero."""
    return [
        (str(miesiac), Decimal(k12 or "0"), Decimal(k15 or "0"))
        for miesiac, k12, k15 in conn.execute(
            "SELECT miesiac, kol12_zakup_towarow, kol15_pozostale_wydatki FROM kpir_wpis "
            "WHERE zrodlo_typ <> 'remanent_poczatkowy' ORDER BY id"
        ).fetchall()
    ]


def _liczba_wierszy(conn: sqlite3.Connection, sql: str, parametry: tuple[object, ...] = ()) -> int:
    return int(conn.execute(sql, parametry).fetchone()[0])


def _eksport_zapamietany(monkeypatch) -> list[tuple[int, ...]]:
    wywolania: list[tuple[int, ...]] = []

    def fake(cfg_, conn_, *lata):
        wywolania.append(lata)
        return []

    monkeypatch.setattr(uslugi_paczka, "eksportuj_po_zmianie", fake)
    return wywolania


def _zamknij_pazdziernik(monkeypatch) -> None:
    """Październik zamknięty atrapą. Prawdziwe zamknięcie wymaga pełnego rozliczenia miesiąca, a tu liczy się wybór miesiąca."""
    monkeypatch.setattr(
        zamkniecie_okresu, "czy_miesiac_zamkniety", lambda cfg_, conn_, miesiac: miesiac == "2026-10"
    )


def _reczna_pozycja(klucz: str) -> propozycje_model.PozycjaPaczki:
    """Pozycja rodzaju, który nie jest w `_RODZAJE` z produkcji: jej moduł podstawiają testy."""
    return propozycje_model.PozycjaPaczki(
        klucz=klucz,
        rodzaj="reczny",
        grupa="z_reguly",
        tytul="Pozycja ręczna",
        podstawa="test",
        operacja="reczna operacja",
        argumenty=(("id", "1"),),
        odcisk_danych="odcisk",
        zalezy_od=(),
        skutek=None,
        pytanie=None,
        warianty=(),
        powody=(),
        uwaga="",
        regula_id=None,
        kod="",
    )


def test_przyjecie_zapisuje_zgodne_pozycje_a_zmieniona_zostaje_nieaktualna(conn, cfg, tmp_path, monkeypatch):
    """20 zakupów z reguły po 100,00. Po odczycie paczki drugie połączenie księguje zakup:7, więc jego klucz znika
    z paczki i przyjęcie daje „nieaktualna”. Oczekiwane: 19 zapisanych, 19 nowych wpisów KPiR, jeden wpis
    `paczka_przyjeta`, eksport roku raz. Bez funkcji `przyjmij` test pada na braku atrybutu."""
    _zakupy_z_reguly(conn, 20)
    odczytane = [(p.klucz, p.kod) for p in _paczka(cfg, conn).values()]
    drugie = db.polacz(tmp_path / "test.db")
    try:
        uslugi_kpir.zaksieguj_zakup(cfg, drugie, 7, kontekst=kontekst_testowy(), miesiac=OKRES, kolumna_kosztu="15")
    finally:
        drugie.close()
    przed = _liczba_wpisow_kpir(conn)
    wywolania_eksportu = _eksport_zapamietany(monkeypatch)

    wynik = uslugi_paczka.przyjmij(cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=tuple(odczytane))

    stany = [w.stan for w in wynik.wyniki]
    assert stany.count("zapisana") == 19
    assert stany.count("nieaktualna") == 1
    assert _liczba_wpisow_kpir(conn) - przed == 19
    assert _liczba_wierszy(conn, "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'paczka_przyjeta'") == 1
    assert wywolania_eksportu == [(2026,)]


def test_odpowiedz_kolumna_15_daje_pozycje_do_sprawdzenia_a_przyjecie_zapisuje_koszt(conn, cfg, monkeypatch):
    """Zakup 500,00 bez reguły i historii to pytanie. Odpowiedź „Pozostałe koszty” zmienia pozycję na do sprawdzenia
    z kosztem 500,00, bez wpisu KPiR. Przyjęcie z nowym kodem zapisuje 1 wpis w listopadzie, kolumna 15 = 500,00,
    a decyzja przechodzi w stan wykonana. Bez `zapisz_decyzje` test pada na braku atrybutu."""
    oznacz_profil_vat(conn)
    _faktura(conn, id_=43, nr="43", nip=NIP_B, netto="500.00")
    _eksport_zapamietany(monkeypatch)
    pytanie = _paczka(cfg, conn)["zakup:43"]
    assert pytanie.grupa == "pytanie"

    po_odpowiedzi = uslugi_paczka.zapisz_decyzje(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        okres=OKRES,
        klucz="zakup:43",
        kod=pytanie.kod,
        powod="odpowiedz",
        tekst="",
        wariant="kolumna_15",
    )
    odpowiedziana = {p.klucz: p for p in po_odpowiedzi.pozycje}["zakup:43"]
    assert odpowiedziana.grupa == "do_sprawdzenia"
    assert odpowiedziana.skutek is not None
    assert odpowiedziana.skutek.koszt == Decimal("500.00")
    assert _liczba_wpisow_kpir(conn) == 0

    wynik = uslugi_paczka.przyjmij(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        okres=OKRES,
        pozycje=(("zakup:43", odpowiedziana.kod),),
    )

    assert [w.stan for w in wynik.wyniki] == ["zapisana"]
    assert _wpisy_kpir(conn) == [("2026-11", Decimal("0"), Decimal("500.00"))]
    assert conn.execute("SELECT stan FROM decyzja_paczki WHERE klucz = 'zakup:43'").fetchone()[0] == "wykonana"


def test_zla_pozycja_i_klucz_pytania_nie_zapisuja_nic(conn, cfg, monkeypatch):
    """Dwie próby zepsucia przy 20 zakupach z reguły i jednym pytaniu. Pozycja pytania bez odpowiedzi daje odmowę
    `paczka.pozycja_pytanie`, zły kod daje `zmieniona`. Obie: 0 nowych wpisów KPiR."""
    _zakupy_z_reguly(conn, 20)
    _faktura(conn, id_=43, nr="43", nip=NIP_B, netto="500.00")
    _eksport_zapamietany(monkeypatch)
    paczka = _paczka(cfg, conn)
    przed = _liczba_wpisow_kpir(conn)

    pytanie = uslugi_paczka.przyjmij(
        cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=(("zakup:43", paczka["zakup:43"].kod),)
    )
    zla_wersja = uslugi_paczka.przyjmij(
        cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=(("zakup:1", "zly"),)
    )

    assert pytanie.wyniki[0].stan == "odmowa"
    assert pytanie.wyniki[0].kod_bledu == "paczka.pozycja_pytanie"
    assert zla_wersja.wyniki[0].stan == "zmieniona"
    assert _liczba_wpisow_kpir(conn) == przed


def test_wyjatek_w_dziesiatej_pozycji_cofa_cala_paczke(conn, cfg, monkeypatch):
    """Błąd bazy (`sqlite3.IntegrityError`) przy 10. z 20 zakupów nie jest odmową pozycji: wyjątek wychodzi z przyjmij
    i cofa wszystko, więc po nim nie ma ani jednego nowego wpisu KPiR."""
    _zakupy_z_reguly(conn, 20)
    _eksport_zapamietany(monkeypatch)
    pozycje = tuple((p.klucz, p.kod) for p in _paczka(cfg, conn).values())
    przed = _liczba_wpisow_kpir(conn)
    oryginal = uslugi_kpir.zaksieguj_zakup
    licznik = {"n": 0}

    def psuj(*args, **kwargs):
        licznik["n"] += 1
        if licznik["n"] == 10:
            raise sqlite3.IntegrityError("test: 10. zapis")
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(uslugi_kpir, "zaksieguj_zakup", psuj)

    with pytest.raises(sqlite3.IntegrityError):
        uslugi_paczka.przyjmij(cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=pozycje)

    assert _liczba_wpisow_kpir(conn) == przed


def test_eksport_roku_po_zapisie_zostawia_wpisy_i_podaje_blad(conn, cfg, monkeypatch):
    """Eksport roku rzuca OSError po zapisie dwóch zakupów. Oba wpisy zostają (baza jest już zatwierdzona),
    a `blad_eksportu` mówi, że plik nie powstał."""
    _zakupy_z_reguly(conn, 2)
    pozycje = tuple((p.klucz, p.kod) for p in _paczka(cfg, conn).values())
    przed = _liczba_wpisow_kpir(conn)

    def rzuca(cfg_, conn_, *lata):
        raise OSError("dysk pełny")

    monkeypatch.setattr(uslugi_paczka, "eksportuj_po_zmianie", rzuca)

    wynik = uslugi_paczka.przyjmij(cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=pozycje)

    assert _liczba_wpisow_kpir(conn) - przed == 2
    assert wynik.blad_eksportu is not None
    assert wynik.blad_eksportu.startswith("Zapisano, ale plik nie powstał:")


def test_blad_zapisu_pliku_po_commicie_zostawia_pozycje_i_kolejke(conn, cfg, monkeypatch):
    """Zakup 100,00 z reguły i decyzja „Nie księguję” dla drugiej faktury. Zapis `faktury-zakup.csv` pada na OSError.
    Oczekiwane: obie pozycje zapisane, 1 nowy wpis KPiR, 1 wiersz pominięcia, 1 wiersz `plik_oczekujacy`, błąd
    eksportu niepusty i eksport roku wołany raz."""
    _zakupy_z_reguly(conn, 1)
    _faktura(conn, id_=2, nr="2", nip=NIP_B, netto="250.00")
    paczka = _paczka(cfg, conn)
    wywolania_eksportu = _eksport_zapamietany(monkeypatch)
    uslugi_paczka.zapisz_decyzje(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        okres=OKRES,
        klucz="zakup:2",
        kod=paczka["zakup:2"].kod,
        powod="odpowiedz",
        tekst="Nie ma takiej faktury w księdze.",
        wariant="nie_ksieguje",
    )
    po_decyzji = _paczka(cfg, conn)
    przed = _liczba_wpisow_kpir(conn)

    def rzuca(sciezka, bajty, *, tryb=None):
        raise OSError("zamknięty w Excelu")

    monkeypatch.setattr(plik_wyniku, "zapisz_atomowo", rzuca)

    wynik = uslugi_paczka.przyjmij(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        okres=OKRES,
        pozycje=(("zakup:1", paczka["zakup:1"].kod), ("zakup:2", po_decyzji["zakup:2"].kod)),
    )

    assert [w.stan for w in wynik.wyniki] == ["zapisana", "zapisana"]
    assert _liczba_wpisow_kpir(conn) - przed == 1
    assert _liczba_wierszy(conn, "SELECT COUNT(*) FROM pominiecie_faktury_zakupu") == 1
    assert _liczba_wierszy(conn, "SELECT COUNT(*) FROM plik_oczekujacy") == 1
    assert wynik.blad_eksportu is not None
    assert wywolania_eksportu == [(2026,)]


def test_odmowa_po_pominieciu_cofa_pominiecie_i_plik(conn, cfg, monkeypatch):
    """Pozycja „Nie księguję” wykonuje pominięcie, a zaraz potem domena odmawia. Odmowa cofa tylko tę pozycję, więc
    po przyjęciu nie ma wiersza pominięcia, wiersza `plik_oczekujacy` ani pliku `faktury-zakup.csv`."""
    _faktura(conn, id_=2, nr="2", nip=NIP_B, netto="250.00")
    oznacz_profil_vat(conn)
    _eksport_zapamietany(monkeypatch)
    paczka = _paczka(cfg, conn)
    uslugi_paczka.zapisz_decyzje(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        okres=OKRES,
        klucz="zakup:2",
        kod=paczka["zakup:2"].kod,
        powod="odpowiedz",
        tekst="Nie ma takiej faktury w księdze.",
        wariant="nie_ksieguje",
    )
    po_decyzji = _paczka(cfg, conn)
    oryginal = uslugi_ksef.pomin_fakture_zakupu

    def pomin_i_odmow(*args, **kwargs):
        oryginal(*args, **kwargs)
        raise BladProgramuError("Odmowa testowa.", kod="test.odmowa")

    monkeypatch.setattr(uslugi_ksef, "pomin_fakture_zakupu", pomin_i_odmow)

    wynik = uslugi_paczka.przyjmij(
        cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=(("zakup:2", po_decyzji["zakup:2"].kod),)
    )

    assert wynik.wyniki[0].stan == "odmowa"
    assert _liczba_wierszy(conn, "SELECT COUNT(*) FROM pominiecie_faktury_zakupu") == 0
    assert _liczba_wierszy(conn, "SELECT COUNT(*) FROM plik_oczekujacy") == 0
    assert not ksef_pull.sciezka_csv(cfg).exists()


def test_odpowiedz_reprezentacja_zeruje_koszt_i_zapisuje_znacznik_dopiero_przy_przyjeciu(conn, cfg, monkeypatch):
    """Zakup 500,00 + VAT 115,00 u czynnego podatnika, odpowiedź „Reprezentacja”. Sam podgląd nie zostawia znacznika
    w bazie. Po przyjęciu koszt 0,00 i znacznik reprezentacja = 1."""
    oznacz_profil_vat(conn)
    _faktura(conn, id_=43, nr="43", nip=NIP_C, netto="500.00")
    _eksport_zapamietany(monkeypatch)
    pytanie = _paczka(cfg, conn)["zakup:43"]

    odpowiedziana = uslugi_paczka.zapisz_decyzje(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        okres=OKRES,
        klucz="zakup:43",
        kod=pytanie.kod,
        powod="odpowiedz",
        tekst="",
        wariant="reprezentacja",
    )
    pozycja = {p.klucz: p for p in odpowiedziana.pozycje}["zakup:43"]
    assert conn.execute("SELECT reprezentacja FROM faktura_zakupu WHERE id = 43").fetchone()[0] == 0

    uslugi_paczka.przyjmij(cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=(("zakup:43", pozycja.kod),))

    assert conn.execute("SELECT reprezentacja FROM faktura_zakupu WHERE id = 43").fetchone()[0] == 1
    assert conn.execute("SELECT COALESCE(SUM(kol15_pozostale_wydatki), 0) FROM kpir_wpis").fetchone()[0] == 0


def test_regula_daje_kolumne_wariantom_miesiaca_i_jedna_odpowiedz_zapisuje(conn, cfg, monkeypatch):
    """Faktura z października, miesiąc zamknięty atrapą, reguła sprzedawcy daje kolumnę 15. Wariant „Ująć w 2026-12”
    niesie tę kolumnę, więc jedna odpowiedź zmienia pozycję w do sprawdzenia. Przyjęcie zapisuje wpis w grudniu,
    kolumna 15 = 100,00. Bez kolumny w wariancie usługa odmówiłaby przy przyjęciu z „Wybierz kolumnę kosztu.”,
    a ten test padłby na tej asercji."""
    _zamknij_pazdziernik(monkeypatch)
    oznacz_profil_vat(conn)
    _regula(conn, NIP_A, "15")
    _faktura(conn, id_=61, nr="61", nip=NIP_A, netto="100.00", data="2026-10-05")
    _eksport_zapamietany(monkeypatch)

    pytanie = _paczka(cfg, conn)["zakup:61"]
    assert pytanie.grupa == "pytanie"
    assert pytanie.pytanie == PYTANIE_ZAMKNIETEGO
    warianty = {w.kod: w for w in pytanie.warianty}
    assert warianty["miesiac_2026-12"].operacja == "kpir zaksieguj zakup"
    assert dict(warianty["miesiac_2026-12"].argumenty)["kolumna"] == "15"
    assert dict(warianty["miesiac_2026-12"].argumenty)["miesiac"] == "2026-12"

    odpowiedz = uslugi_paczka.zapisz_decyzje(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        okres=OKRES,
        klucz="zakup:61",
        kod=pytanie.kod,
        powod="odpowiedz",
        tekst="",
        wariant="miesiac_2026-12",
    )
    pozycja = {p.klucz: p for p in odpowiedz.pozycje}["zakup:61"]
    assert pozycja.grupa == "do_sprawdzenia"

    wynik = uslugi_paczka.przyjmij(
        cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=(("zakup:61", pozycja.kod),)
    )

    assert [w.stan for w in wynik.wyniki] == ["zapisana"]
    assert _wpisy_kpir(conn) == [("2026-12", Decimal("0"), Decimal("100.00"))]


def test_bez_propozycji_dwie_odpowiedzi_daja_miesiac_i_kolumne(conn, cfg, monkeypatch):
    """Faktura z października bez reguły i historii. Pierwsza odpowiedź („Ująć w 2026-12”) zapamiętuje miesiąc
    i zostawia pytanie o kolumnę z tym miesiącem w wariantach. Druga („Towar lub materiały”) daje pozycję do
    sprawdzenia. Przyjęcie zapisuje grudzień, kolumna 12 = 100,00. Bez zapamiętanego miesiąca druga odpowiedź nie
    miałaby dokąd zapisać, a stary kod odmawiał już przy przyjęciu."""
    _zamknij_pazdziernik(monkeypatch)
    oznacz_profil_vat(conn)
    _faktura(conn, id_=62, nr="62", nip=NIP_B, netto="100.00", data="2026-10-05")
    _eksport_zapamietany(monkeypatch)

    pytanie_o_miesiac = _paczka(cfg, conn)["zakup:62"]
    assert pytanie_o_miesiac.grupa == "pytanie"
    assert pytanie_o_miesiac.pytanie == PYTANIE_ZAMKNIETEGO
    assert {w.kod for w in pytanie_o_miesiac.warianty} == {"miesiac_2026-11", "miesiac_2026-12"}

    po_miesiacu = uslugi_paczka.zapisz_decyzje(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        okres=OKRES,
        klucz="zakup:62",
        kod=pytanie_o_miesiac.kod,
        powod="odpowiedz",
        tekst="",
        wariant="miesiac_2026-12",
    )
    zapamietana = conn.execute("SELECT operacja, argumenty FROM decyzja_paczki WHERE stan = 'czynna'").fetchone()
    assert zapamietana[0] == ""
    pytanie_o_kolumne = {p.klucz: p for p in po_miesiacu.pozycje}["zakup:62"]
    assert pytanie_o_kolumne.grupa == "pytanie"
    assert pytanie_o_kolumne.pytanie == PYTANIE_KOLUMNY
    warianty = {w.kod: w for w in pytanie_o_kolumne.warianty}
    assert dict(warianty["kolumna_12"].argumenty)["miesiac"] == "2026-12"

    po_kolumnie = uslugi_paczka.zapisz_decyzje(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        okres=OKRES,
        klucz="zakup:62",
        kod=pytanie_o_kolumne.kod,
        powod="odpowiedz",
        tekst="",
        wariant="kolumna_12",
    )
    gotowa = {p.klucz: p for p in po_kolumnie.pozycje}["zakup:62"]
    assert gotowa.grupa == "do_sprawdzenia"

    wynik = uslugi_paczka.przyjmij(
        cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=(("zakup:62", gotowa.kod),)
    )

    assert [w.stan for w in wynik.wyniki] == ["zapisana"]
    assert _wpisy_kpir(conn) == [("2026-12", Decimal("100.00"), Decimal("0"))]


def test_rodzaj_bez_uzycia_wola_po_przyjeciu_i_eksport_wyciagow(conn, cfg, monkeypatch):
    """Rodzaj zbudowany ręcznie, którego produkcja nie używa: `eksport_wyciagow=True`, `po_przyjeciu` i `eksport_roku`
    wyłączony. Przyjęcie ma wołać `po_przyjeciu` z kluczami zapisanych pozycji tego rodzaju i potem eksport wyciągów.
    Eksport roku dla tego rodzaju nie idzie. Pozycja nie ma prawdziwej operacji, więc wykonanie zwraca skutek z atrapy."""
    skutek = propozycje_model.Skutek(koszt=Decimal("12.00"), vat_odliczony=None, zaplata=None, zdania=("Ręczny",))
    po_przyjeciu_wywolania: list[tuple[str, ...]] = []
    wyciagi: list[str] = []
    eksport_roku: list[tuple[int, ...]] = []

    def po_przyjeciu(cfg_, conn_, kontekst_, klucze):
        po_przyjeciu_wywolania.append(tuple(klucze))
        return ()

    modul = SimpleNamespace(
        zbierz=lambda cfg_, conn_, okres_, decyzje, wczesniejsze: (_reczna_pozycja("reczny:1"),),
        wykonaj=lambda cfg_, conn_, *, kontekst, operacja, argumenty: skutek,
    )
    rodzaj = uslugi_paczka.Rodzaj(
        modul=modul,
        kolejnosc=10,
        eksport_roku=False,
        eksport_wyciagow=True,
        po_przyjeciu=po_przyjeciu,
    )
    monkeypatch.setattr(uslugi_paczka, "_RODZAJE", {"reczny": rodzaj})
    monkeypatch.setattr(uslugi_bank, "eksportuj_wyciagi", lambda cfg_, conn_: wyciagi.append("wyciagi") or [])
    monkeypatch.setattr(
        uslugi_paczka, "eksportuj_po_zmianie", lambda cfg_, conn_, *lata: eksport_roku.append(lata) or []
    )
    pozycje = tuple((p.klucz, p.kod) for p in _paczka(cfg, conn).values())

    wynik = uslugi_paczka.przyjmij(cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=pozycje)

    assert [w.stan for w in wynik.wyniki] == ["zapisana"]
    assert po_przyjeciu_wywolania == [("reczny:1",)]
    assert wyciagi == ["wyciagi"]
    assert eksport_roku == []
    assert wynik.blad_eksportu is None


def test_korekta_w_zamknietym_miesiacu_idzie_do_okna_bez_wyboru_miesiaca(conn, cfg, monkeypatch):
    """Korekta z KSeF w zamkniętym październiku. Plan każe korektę rozstrzygać w pełnym oknie księgowania, więc paczka
    nie proponuje ani miesiąca, ani kolumny. Pytanie ma jedną drogę: okno. Przyjęcie takiej pozycji odmawia z kodem
    `paczka.pozycja_pytanie` i nic nie zapisuje. Na kodzie sprzed poprawki pytanie o miesiąc ma warianty
    `miesiac_2026-11`, więc asercja na warianty pada."""
    _zamknij_pazdziernik(monkeypatch)
    oznacz_profil_vat(conn)
    _faktura(conn, id_=71, nr="71", nip=NIP_A, netto="100.00", data="2026-10-05", rodzaj="KOR")
    _eksport_zapamietany(monkeypatch)

    pozycja = _paczka(cfg, conn)["zakup:71"]

    assert pozycja.grupa == "pytanie"
    assert pozycja.pytanie == "To korekta. Podaj jej przyczynę w pełnym oknie księgowania."
    assert [w.kod for w in pozycja.warianty] == ["okno"]
    assert pozycja.warianty[0].otworz == "faktury_zakup"
    przed = _liczba_wpisow_kpir(conn)

    wynik = uslugi_paczka.przyjmij(
        cfg, conn, kontekst=kontekst_testowy(), okres=OKRES, pozycje=(("zakup:71", pozycja.kod),)
    )

    assert wynik.wyniki[0].stan == "odmowa"
    assert wynik.wyniki[0].kod_bledu == "paczka.pozycja_pytanie"
    assert _liczba_wpisow_kpir(conn) == przed
