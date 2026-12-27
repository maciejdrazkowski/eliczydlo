"""Lista spraw urzędu (`uslugi.sprawy_urzedu`) i podgląd raty przed zapisem: pisma, kontrole, raty, interpretacje,
MDR i pełnomocnictwa w jednej liście z terminem. Daty i kwoty liczone ręcznie w komentarzach."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import decyzje_organu
from eliczydlo.uslugi import ordynacja as uslugi_ordynacja
from eliczydlo.uslugi import postepowania
from eliczydlo.uslugi import skrzynka
from eliczydlo.uslugi import sprawy_urzedu
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat

DZISIAJ = date(2026, 11, 5)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie, status_vat="niezarejestrowany")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    """Konfiguracja kompletna, jak w testach skrzynki korespondencji, żeby skrzynka nie zgłaszała braków."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": date(1980, 1, 1),
                "email": "jan@testowy.pl",
            },
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatki": {
                "kod_urzedu_skarbowego": "2213",
                "nip_pracodawcow": ["9999999999"],
            },
            "jpk": {"kwota_przychodu_2024": "1000"},
        },
    )


def _zasiej(cfg, conn) -> int:
    """Pismo, kontrola i decyzja z ratą. Zwraca id pisma."""
    # Doręczenie bezpośrednie 02.11.2026 + 7 dni = 09.11.2026 (poniedziałek).
    pismo = uslugi_ordynacja.zapisz_pismo_organu(
        conn, kontekst_testowy(), kierunek="od_organu", organ="Urząd Skarbowy w Testowie", znak="WSO.1",
        sposob="bezposrednio", data_zdarzenia="2026-11-02", termin_rodzaj="dni", termin_liczba=7,
    )
    # Kontrola bez daty zakończenia: pozycja bez terminu.
    postepowania.dodaj(
        conn, kontekst_testowy(), rodzaj="kontrola", organ="Urząd Skarbowy w Testowie", podatek="VAT",
        okres_od="2026-08", okres_do="2026-09", data_wszczecia="2026-10-01",
    )
    # Rata 20.12.2026 to niedziela, więc termin przesuwa się na poniedziałek 21.12.2026.
    decyzja_organu = decyzje_organu.dodaj(
        cfg, conn, kontekst=kontekst_testowy(), zobowiazanie="vat", okres="2026-10", rodzaj="podatek",
        data_decyzji="2026-11-03", doreczono=None, kwota="1000,00", raty=[("2026-12-20", "1000,00")],
    )
    assert decyzja_organu > 0
    return pismo


def test_lista_otwarte_z_terminem_rosnaco_potem_bez_terminu(cfg, conn):
    _zasiej(cfg, conn)
    sprawy = sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ)
    assert [(s.rodzaj, s.termin) for s in sprawy] == [
        ("pismo", date(2026, 11, 9)),
        ("rata", date(2026, 12, 21)),
        ("kontrola", None),
    ]
    assert sprawy_urzedu.rodzaje(sprawy) == (("pismo", 1), ("kontrola", 1), ("rata", 1))


def test_termin_pisma_rowny_terminowi_pozycji_skrzynki(cfg, conn):
    pismo = _zasiej(cfg, conn)
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    assert "Korespondencja z urzędem" not in [nazwa for nazwa, _ in wynik.bledy_zrodel]
    pozycja = {p.identyfikator: p for p in wynik.pozycje}[f"korespondencja:pismo:{pismo}:odpowiedz"]
    sprawa = next(s for s in sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ) if s.rodzaj == "pismo")
    assert sprawa.termin == pozycja.termin == date(2026, 11, 9)


def test_czynnosci_tylko_te_ktorych_usluga_nie_odmowi(cfg, conn):
    _zasiej(cfg, conn)
    czynnosci = {s.rodzaj: s.czynnosci for s in sprawy_urzedu.lista(cfg, conn, dzisiaj=DZISIAJ)}
    # Pismo doręczone bezpośrednio nie ma odbioru (dotyczy awizo, e-doręczeń i e-US), a odpowiedź,
    # załatwienie i unieważnienie są otwarte.
    assert czynnosci["pismo"] == ("odpowiedz", "zalatwione", "uniewaznij")
    assert czynnosci["kontrola"] == ("zakonczenie",)
    assert czynnosci["rata"] == ("zaplac_rate", "usun_decyzje")


def test_podglad_rat_suma_roznica_i_zgodnosc():
    # Trzy raty po 1000,00 dają 3000,00. Kwota dokumentu 3100,00, więc różnica 100,00 i raty nie są zgodne.
    wynik = decyzje_organu.podglad_rat(
        kwota="3 100,00",
        raty=[("2027-01-15", "1 000,00"), ("2027-02-15", "1 000,00"), ("2027-03-15", "1 000,00")],
    )
    assert wynik.suma_tekst == "3000,00"
    assert wynik.roznica_tekst == "100,00"
    assert wynik.zgodne is False
