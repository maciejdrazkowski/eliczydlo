"""Testy `uslugi.pulpit` — kompozycja danych Pulpitu GUI."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import pulpit as uslugi_pulpit
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from tests.conftest import kontekst_testowy, oznacz_podmiot


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    yield polaczenie
    polaczenie.close()


def _cfg(*, podatnik=None, podatki=None, jpk=None, start: date = date(2026, 7, 14)) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Test", "nip": "1111111111", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy", **(podatnik or {})},
        "dzialalnosc": {"data_rozpoczecia": start},
        "podatki": podatki or {},
        "jpk": jpk or {},
    }
    return Konfiguracja(katalog_glowny=Path("."), dane_surowe=dane)


#: Pakiet „KSeF od 2027" ma stałe daty 31.12.2026 i 1.01.2027 i pojawia się tylko
#: w grudniu 2026, więc jego dzień przed terminem, dzień terminu i dzień po nim
#: sprawdzają się bez reguł cyklicznych i bez zależności od dnia biegu.
_OPISY_PAKIETU_KSEF = (
    "Koniec wyjątku faktur poza KSeF",
    "Kary za faktury poza KSeF",
    "Numer KSeF w tytule przelewu",
)
_KONIEC_WYJATKU = date(2026, 12, 31)


@pytest.mark.parametrize(
    ("dzisiaj", "etykieta"),
    [
        (date(2026, 12, 30), "Jutro"),  # dzień przed terminem
        (date(2026, 12, 31), "Dziś"),  # dzień terminu
        (date(2027, 1, 1), None),  # dzień po terminie: pakiet znika z obu ekranów
    ],
)
def test_termin_pakietu_ksef_ten_sam_na_pulpicie_i_w_skrzynce(conn, dzisiaj, etykieta):
    cfg = _cfg()
    pulpit = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2026, dzisiaj=dzisiaj)
    skrzynka = uslugi_skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)

    daty_pulpitu = {t.data for t in pulpit.terminy if t.opis.startswith(_OPISY_PAKIETU_KSEF)}
    pozycje = [p for p in skrzynka.pozycje if p.zrodlo == "KSeF od 2027"]
    assert {p.termin for p in pozycje} == daty_pulpitu
    if etykieta is None:
        assert pozycje == []
    else:
        assert any(p.termin == _KONIEC_WYJATKU and p.termin_tekst == etykieta for p in pozycje)


def test_dane_pulpitu_brak_remanentu_i_wszystkie_blokady(conn):
    cfg = _cfg()
    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2026, dzisiaj=date(2026, 8, 26))
    assert wynik.rok == 2026
    assert wynik.stan.remanent_istnieje is False
    assert len(wynik.terminy) >= 2
    assert "2026-07" in wynik.miesiace_bez_wpisow
    assert "2026-08" in wynik.miesiace_bez_wpisow
    # cztery pola config + brak nip_pracodawcow = 5 blokad
    assert len(wynik.blokady) == 5


def test_dane_pulpitu_wszystko_uzupelnione_brak_blokad(conn):
    cfg = _cfg(
        podatnik={"data_urodzenia": date(1990, 1, 1), "email": "a@b.pl"},
        podatki={"nip_pracodawcow": ["2222222222"]},
        jpk={"kod_urzedu_skarbowego": "2207", "kwota_przychodu_2024": "50000"},
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2026, dzisiaj=date(2026, 7, 14))
    assert wynik.stan.remanent_istnieje is True
    assert wynik.blokady == ()
    assert wynik.miesiace_bez_wpisow == ()


def test_nowy_podmiot_tylko_bez_zapisow_w_kazdym_roku(conn):
    """Remanent 2026 wystarcza, żeby pusty rok 2027 nie był „pierwszym uruchomieniem”."""
    assert uslugi_pulpit.dane_pulpitu(_cfg(), conn, 2027, dzisiaj=date(2027, 1, 2)).nowy_podmiot is True
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    assert uslugi_pulpit.dane_pulpitu(_cfg(), conn, 2027, dzisiaj=date(2027, 1, 2)).nowy_podmiot is False


def test_dane_pulpitu_rok_zakonczony_liczy_luki_rok_przyszly_nie(conn):
    """Rok zakończony liczy luki do grudnia, rok bieżący do dziś, rok przyszły wcale."""
    cfg = _cfg(start=date(2025, 1, 1))
    zakonczony = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2025, dzisiaj=date(2026, 8, 26))
    assert zakonczony.miesiace_liczone is True
    assert uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2026, dzisiaj=date(2026, 8, 26)).miesiace_liczone is True
    przyszly = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2027, dzisiaj=date(2026, 8, 26))
    # Pusta lista to „nie liczono”: flaga mówi ekranom, żeby nie pisały „Brak luk do dziś.”
    assert przyszly.miesiace_bez_wpisow == ()
    assert przyszly.miesiace_liczone is False


def test_ryczaltowiec_liczy_luki_z_ewidencji_a_nie_z_pustej_kpir(conn):
    """Ryczałt nie prowadzi KPiR, więc luki liczą się z ewidencji przychodów (`ryczalt_przychod`).
    Profil ryczałtu od 1.01.2027, start działalności 14.07.2026, jeden przychód z 15.01.2027, dziś 15.02.2027.
    Zakres to 2027-01 i 2027-02 (2 miesiące), przychód jest w styczniu (1 miesiąc z wpisem),
    więc bez wpisu zostaje luty: ('2027-02',).
    Przed poprawką luki liczyły się z pustej KPiR, czyli ('2027-01', '2027-02'), a pola `ryczalt` nie było."""
    cfg = _cfg()
    oznacz_podmiot(conn, nip="1111111111")
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2027, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        metoda_kasowa=False,
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
    )
    uslugi_ryczalt.dodaj_przychod(
        cfg,
        conn,
        kontekst=kontekst_testowy(nip="1111111111"),
        data_uzyskania=date(2027, 1, 15),
        kwota=Decimal("1000"),
        punkt="1",
        numer_dowodu="FV/1/2027",
        data_wpisu=date(2027, 1, 15),
        dzisiaj=date(2027, 2, 15),
    )

    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2027, dzisiaj=date(2027, 2, 15))

    assert wynik.ryczalt is True
    assert wynik.miesiace_bez_wpisow == ("2027-02",)
    assert (wynik.miesiace_w_zakresie, wynik.miesiace_z_dekretami) == (2, 1)


def test_awaria_zaleglosci_nie_kladzie_pulpitu_i_nie_milczy(conn, monkeypatch):
    """Wyjątek źródła zaległości trafia do `nie_sprawdzono` z powodem —
    ani nie przerywa `dane_pulpitu`, ani nie zamienia się w `None`
    („nie liczono”) czy pustą listę („nic nie zalega”)."""

    def awaria(cfg, conn, *, dzisiaj=None, z_kopii=False):
        raise RuntimeError("baza zablokowana")

    monkeypatch.setattr("eliczydlo.uslugi.zaleglosci.zaleglosci", awaria)

    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=_cfg(), rok=2026, dzisiaj=date(2026, 8, 26))

    assert wynik.zaleglosci is not None
    assert wynik.zaleglosci.pozycje == ()
    assert wynik.zaleglosci.nie_sprawdzono == (
        uslugi_zaleglosci.Nieustalone(
            "2026-07–2026-08",
            "zaległości",
            "zaległości nie zostały policzone: baza zablokowana",
        ),
    )
    assert wynik.zaleglosci_nie_ustalono == (
        "Nie ustalono za 2026-07–2026-08: zaległości nie zostały policzone: baza zablokowana",
    )


def test_awaria_terminow_nie_kladzie_pulpitu_i_nie_milczy(conn, monkeypatch):
    """Wyjątek `terminy_podmiotu` daje pustą listę i uwagę z powodem —
    Pulpit się buduje, a pusta lista nie udaje „brak terminów”."""

    def awaria(cfg, conn, dzisiaj):
        raise RuntimeError("baza zablokowana")

    monkeypatch.setattr("eliczydlo.uslugi.skrzynka.terminy_podmiotu", awaria)

    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=_cfg(), rok=2026, dzisiaj=date(2026, 8, 26))

    assert wynik.terminy == ()
    assert wynik.terminy_uwaga == "Terminów nie policzono: RuntimeError: baza zablokowana"
    assert wynik.zaleglosci is not None


def test_zaleglosci_nie_ustalono_puste_gdy_nie_liczono():
    dane = uslugi_pulpit.DanePulpitu(
        rok=2026,
        stan=None,
        terminy=(),
        miesiace_bez_wpisow=(),
        blokady=(),
        automat_pobierania=None,
        rodzaj_ksiegi="kpir",
    )
    assert dane.zaleglosci is None
    assert dane.zaleglosci_nie_ustalono == ()


def test_dane_pulpitu_rok_sprzed_startu_nie_liczy_luk(conn):
    """Firma założona 14.07.2026: cofnięcie na 2025 nie daje luk ani zachęty do zakładania okresu wstecz.
    Porównanie idzie z rokiem 2026 tego samego dnia: różnią się tylko luki i powody roku, reszta zależy od dnia."""
    cfg = _cfg(start=date(2026, 7, 14))
    dzisiaj = date(2026, 8, 26)
    wynik = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2025, dzisiaj=dzisiaj)
    biezacy = uslugi_pulpit.dane_pulpitu(conn=conn, cfg=cfg, rok=2026, dzisiaj=dzisiaj)
    assert wynik.miesiace_bez_wpisow == ()
    assert wynik.miesiace_liczone is False
    assert "2026-07-14" in wynik.powod_nieliczenia
    # Wspólne składniki (blokady, terminy, zaległości) nie zależą od roku. Rok 2026 dokłada swoje luki i ewentualny
    # powód, a rok sprzed startu dokłada tylko swój powód.
    wspolne = biezacy.do_sprawdzenia - len(biezacy.miesiace_bez_wpisow) - (1 if biezacy.powod_nieliczenia else 0)
    assert wynik.do_sprawdzenia == wspolne + 1
