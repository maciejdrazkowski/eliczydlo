"""Skrzynka pokazuje certyfikat KSeF, gdy do końca ważności zostaje 30 dni albo mniej.
Stan sekretów podstawiony: test czyta datę ważności z odpowiedzi, nie z pliku p12.
Testy przez `skrzynka_pracy` sprawdzają, że pozycja naprawdę trafia do skrzynki, a nie
tylko że prywatna funkcja źródła ją zwraca."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.core import db, dziennik
from eliczydlo.bledy import SekretyError
from eliczydlo.core.config import Konfiguracja

from eliczydlo.ksef import pull as ksef_pull
from eliczydlo.ksef.pull import WynikPull
from eliczydlo.uslugi import ksef as uslugi_ksef
from eliczydlo.uslugi import diagnostyka as uslugi_diagnostyka
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat


def _stan_sekretow(
    *, wygasa: str, offline: str = "", niesprawdzono: bool = False, srodowisko: str = "test"
) -> uslugi_diagnostyka.StanSekretow:
    """Prawdziwy stan sekretów. Atrapa bez pól (np. `niesprawdzono_w_procesie`) rozjeżdżała się z typem."""
    return uslugi_diagnostyka.StanSekretow(
        certyfikat_obecny=bool(wygasa),
        certyfikat_srodowisko=srodowisko,
        certyfikat_wygasa_tekst=wygasa,
        certyfikat_dni_do_wygasniecia=None,
        haslo_p12_zaszyfrowane=None,
        haslo_p12_format="",
        niesprawdzono_w_procesie=niesprawdzono,
        offline_wygasa_tekst=offline,
    )


def _cfg() -> SimpleNamespace:
    return SimpleNamespace(ksef_srodowisko_domyslne="test")


def _podstaw_stan(monkeypatch, wygasa: str, *, niesprawdzono: bool = False) -> None:
    # `offline_wygasa_tekst` czyta `_pozycje_certyfikatu_ksef` zawsze, więc atrapa ma je mieć (pusta = brak certyfikatu offline).
    stan = _stan_sekretow(wygasa=wygasa, offline="", niesprawdzono=niesprawdzono)
    monkeypatch.setattr(skrzynka.uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    oznacz_profil_vat(polaczenie, status_vat="niezarejestrowany")
    yield polaczenie
    polaczenie.close()


def _cfg_ksef(tmp_path: Path) -> Konfiguracja:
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
            "podatki": {"kod_urzedu_skarbowego": "2213", "nip_pracodawcow": ["9999999999"]},
            "jpk": {"kwota_przychodu_2024": "1000"},
            "ksef": {"srodowisko_domyslne": "test"},
        },
    )


def _pozycje_skrzynki(cfg: Konfiguracja, conn, dzisiaj: date) -> dict:
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    # `skrzynka_pracy` łapie wyjątek źródła i zapisuje go w `bledy_zrodel`: bez tej kontroli
    # brak pozycji wyglądałby jak brak certyfikatu w sekretach.
    assert "Certyfikat KSeF" not in [nazwa for nazwa, _ in wynik.bledy_zrodel]
    return {p.identyfikator: p for p in wynik.pozycje}


def test_certyfikat_ksef_30_dni_przed_koncem_daje_pozycje(monkeypatch):
    _podstaw_stan(monkeypatch, "2027-05-01")

    pozycje = skrzynka._pozycje_certyfikatu_ksef(_cfg(), None, date(2027, 4, 1))

    assert len(pozycje) == 1
    assert pozycje[0].termin == date(2027, 5, 1)
    assert pozycje[0].termin_tekst == "01.05.2027"
    assert pozycje[0].kategoria == "Terminy"
    assert pozycje[0].naprawa == "python -m eliczydlo ksef certyfikat-wniosek"


def test_certyfikat_ksef_31_dni_przed_koncem_nie_daje_pozycji(monkeypatch):
    _podstaw_stan(monkeypatch, "2027-05-01")

    assert skrzynka._pozycje_certyfikatu_ksef(_cfg(), None, date(2027, 3, 31)) == ()


def test_brak_certyfikatu_w_sekretach_nie_daje_pozycji(monkeypatch):
    _podstaw_stan(monkeypatch, "")

    assert skrzynka._pozycje_certyfikatu_ksef(_cfg(), None, date(2027, 4, 1)) == ()


def test_certyfikat_ksef_trafia_do_skrzynki_pracy(monkeypatch, tmp_path, conn):
    """Certyfikat wygasa 1.05.2027, dziś 1.04.2027: 30 dni, pozycja „Terminy” o identyfikatorze
    `certyfikat-ksef:test` z terminem 1.05.2027. Usunięcie źródła „Certyfikat KSeF” z listy go wykrywa."""
    _podstaw_stan(monkeypatch, "2027-05-01")

    pozycja = _pozycje_skrzynki(_cfg_ksef(tmp_path), conn, date(2027, 4, 1))["certyfikat-ksef:test"]

    assert pozycja.termin == date(2027, 5, 1)
    assert pozycja.termin_tekst == "01.05.2027"
    assert pozycja.kategoria == "Terminy"
    assert pozycja.naprawa == "python -m eliczydlo ksef certyfikat-wniosek"


def test_certyfikat_ksef_po_wygasnieciu_zostaje_w_skrzynce(monkeypatch, tmp_path, conn):
    """Certyfikat wygasł 31.03.2027, dziś 1.04.2027. Pozycja nie znika: ma termin w przeszłości,
    wagę „Wysoki” i zdanie z datą wygaśnięcia. Wtedy uwierzytelnienie już się nie uda."""
    _podstaw_stan(monkeypatch, "2027-03-31")

    pozycja = _pozycje_skrzynki(_cfg_ksef(tmp_path), conn, date(2027, 4, 1))["certyfikat-ksef:test"]

    assert pozycja.termin == date(2027, 3, 31)
    assert pozycja.termin_tekst == "Po terminie od wczoraj"
    assert pozycja.waga == "Wysoki"
    assert pozycja.tytul == "Certyfikat KSeF (test) wygasł"
    assert "wygasł 2027-03-31" in pozycja.zdanie
    assert "wygasa" not in pozycja.zdanie


def _podstaw_stan_prod(monkeypatch, wygasa: str, offline_wygasa: str = "") -> None:
    stan = _stan_sekretow(wygasa=wygasa, offline=offline_wygasa, niesprawdzono=False, srodowisko="prod")
    monkeypatch.setattr(skrzynka.uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)


def _cfg_prod() -> SimpleNamespace:
    return SimpleNamespace(ksef_srodowisko_domyslne="prod")


def test_certyfikat_prod_przed_terminem_nie_wskazuje_polecenia_ktore_odmawia(monkeypatch):
    """Dla prod `ksef certyfikat-wniosek` zawsze odmawia. Certyfikat wygasa 1.05.2027, dziś 1.04.2027: pozycja jest,
    a naprawa mówi o aplikacji KSeF i pliku ksef-prod.p12, bo polecenie wniosku dla prod odmawia."""
    _podstaw_stan_prod(monkeypatch, "2027-05-01")

    (pozycja,) = skrzynka._pozycje_certyfikatu_ksef(_cfg_prod(), None, date(2027, 4, 1))

    assert pozycja.identyfikator == "certyfikat-ksef:prod"
    assert "certyfikat-wniosek" not in pozycja.naprawa
    assert "w aplikacji KSeF" in pozycja.naprawa and "ksef-prod.p12" in pozycja.naprawa
    assert "w aplikacji KSeF" in pozycja.zdanie
    assert "certyfikat-wniosek" not in pozycja.zdanie


def test_certyfikat_offline_prod_nie_wskazuje_polecenia_ktore_odmawia(monkeypatch):
    """Offline dla prod też nie składa się programem: naprawa wskazuje plik ksef-offline-prod.p12."""
    _podstaw_stan_prod(monkeypatch, "", offline_wygasa="2027-05-01")

    (pozycja,) = skrzynka._pozycje_certyfikatu_ksef(_cfg_prod(), None, date(2027, 4, 1))

    assert pozycja.identyfikator == "certyfikat-ksef-offline:prod"
    assert "certyfikat-wniosek" not in pozycja.naprawa
    assert "ksef-offline-prod.p12" in pozycja.naprawa
    assert "bez hasła" in pozycja.naprawa


def _podstaw_stan_niesprawdzony(monkeypatch) -> None:
    """Proces web: certyfikat leży na workerze, więc tu go nie ma i nie da się go sprawdzić."""
    _podstaw_stan(monkeypatch, "", niesprawdzono=True)


def test_niesprawdzony_certyfikat_bez_wpisu_dziennika_trafia_do_bledow(monkeypatch, tmp_path, conn):
    """Proces web bez pliku .p12 i bez wpisu w dzienniku: nie wiadomo, kiedy certyfikat wygasa. Źródło nie daje
    pozycji i zgłasza się w `bledy_zrodel` jako „Certyfikat KSeF”. Bez poprawki stan bez daty daje ciszę:
    puste `bledy_zrodel` i brak karty."""
    _podstaw_stan_niesprawdzony(monkeypatch)

    wynik = skrzynka.skrzynka_pracy(_cfg_ksef(tmp_path), conn, dzisiaj=date(2027, 4, 1))

    assert "Certyfikat KSeF" in [nazwa for nazwa, _ in wynik.bledy_zrodel]
    assert not any(p.identyfikator.startswith("certyfikat-ksef") for p in wynik.pozycje)


def test_niesprawdzony_certyfikat_bierze_date_z_ostatniego_wpisu_dla_srodowiska(monkeypatch, tmp_path, conn):
    """Wpisy w dzienniku: test 2027-03-01, test 2027-04-20, prod 2027-06-01. Dla testu ma wejść 2027-04-20:
    ostatni wpis tego środowiska, a nie pierwszy i nie cudzy prod. Dziś 1.04.2027 daje 19 dni, waga „Średni”.
    Bez poprawki wpisy nie są czytane i pozycji nie ma."""
    _podstaw_stan_niesprawdzony(monkeypatch)
    for srodowisko, wygasa in (("test", "2027-03-01"), ("test", "2027-04-20"), ("prod", "2027-06-01")):
        dziennik.zapisz(
            conn,
            operacja="ksef_certyfikat_wazny",
            encja="ksef_certyfikat",
            dane_po={"srodowisko": srodowisko, "wygasa": wygasa, "offline_wygasa": ""},
        )
    conn.commit()

    pozycja = _pozycje_skrzynki(_cfg_ksef(tmp_path), conn, date(2027, 4, 1))["certyfikat-ksef:test"]

    assert pozycja.termin == date(2027, 4, 20)
    assert pozycja.kategoria == "Terminy"
    assert pozycja.waga == "Średni"


def test_zapis_stanu_certyfikatu_do_dziennika_czyta_ostatni_wpis(monkeypatch, conn):
    """Pobranie na workerze zapisuje datę ważności z pliku .p12 do dziennika; skrzynka web czyta ją stamtąd.
    Bez poprawki żadnego wpisu nie ma, więc odczyt zwraca None."""
    stan = _stan_sekretow(wygasa="2027-04-20", offline="2027-05-01", niesprawdzono=False)
    monkeypatch.setattr(skrzynka.uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)

    skrzynka.uslugi_diagnostyka.zapisz_certyfikat_do_dziennika(conn, _cfg(), "test")
    conn.commit()

    zapis = skrzynka.uslugi_diagnostyka.ostatni_zapis_certyfikatu(conn, "test")
    assert zapis is not None
    assert (zapis.wygasa, zapis.offline_wygasa) == ("2027-04-20", "2027-05-01")
    assert skrzynka.uslugi_diagnostyka.ostatni_zapis_certyfikatu(conn, "prod") is None


def _stan_test(wygasa: str, offline: str = "") -> uslugi_diagnostyka.StanSekretow:
    return _stan_sekretow(wygasa=wygasa, offline=offline)


def test_zapis_certyfikatu_pisze_do_dziennika_tylko_gdy_data_sie_zmienila(monkeypatch, conn):
    """Pierwszy zapis pisze wpis, powtórka z tą samą datą nie pisze nowego, zmiana daty pisze kolejny. Bez poprawki
    każde pobranie dopisuje wpis, więc po dwóch pobraniach z tą samą datą są dwa wpisy zamiast jednego."""
    stan = _stan_test("2027-04-20")
    monkeypatch.setattr(skrzynka.uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)
    cfg = SimpleNamespace()

    skrzynka.uslugi_diagnostyka.zapisz_certyfikat_do_dziennika(conn, cfg, "test")
    skrzynka.uslugi_diagnostyka.zapisz_certyfikat_do_dziennika(conn, cfg, "test")
    assert len(dziennik.wpisy(conn, encja="ksef_certyfikat")) == 1

    stan = _stan_test("2027-05-01")
    skrzynka.uslugi_diagnostyka.zapisz_certyfikat_do_dziennika(conn, cfg, "test")
    assert len(dziennik.wpisy(conn, encja="ksef_certyfikat")) == 2
    assert skrzynka.uslugi_diagnostyka.ostatni_zapis_certyfikatu(conn, "test").wygasa == "2027-05-01"


def test_nieczytelny_certyfikat_nie_przerywa_pobrania_i_zostawia_ostrzezenie(monkeypatch, conn):
    """Plik .p12 nie daje się odczytać. Pobranie faktur idzie dalej, wynik niesie ostrzeżenie z przyczyną
    i nie ma wpisu daty w dzienniku. Bez poprawki wyjątek z `stan_sekretow` przerywa `pull_i_zapisz`, a `pull`
    w ogóle nie rusza."""
    def uszkodzony(_cfg, _srodowisko):
        raise SekretyError("plik ksef-test.p12 jest uszkodzony")

    monkeypatch.setattr(skrzynka.uslugi_diagnostyka, "stan_sekretow", uszkodzony)
    wywolania: list[str] = []

    def fals_pull(_cfg, _conn, **kwargs):
        wywolania.append(kwargs["srodowisko"])
        return WynikPull(srodowisko="test", okno_od=datetime(2027, 3, 1, tzinfo=UTC),
                         okno_do=datetime(2027, 4, 1, tzinfo=UTC))

    monkeypatch.setattr(ksef_pull, "pull", fals_pull)

    wynik = uslugi_ksef.pull_i_zapisz(SimpleNamespace(), conn, kontekst=kontekst_testowy(), srodowisko="test")

    assert wywolania == ["test"]
    assert any("Nie udało się odczytać daty certyfikatu KSeF (środowisko test)" in ostrzezenie
               and "uszkodzony" in ostrzezenie for ostrzezenie in wynik.ostrzezenia_bezpieczenstwa)
    assert dziennik.wpisy(conn, encja="ksef_certyfikat") == []
