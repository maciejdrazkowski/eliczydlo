"""Testy `uslugi.skrzynka` — wyliczana kolejka wyjątków
wymagających uwagi.

Cztery tematy dostają szczególną uwagę, bo tylko one bronią tezy, że
skrzynka jest CZYSTĄ FUNKCJĄ STANU BAZY, a nie kolejką z własnym
stanem:

1. **Zero mutacji.** `test_skrzynka_nie_mutuje_bazy` porównuje
   `conn.total_changes` przed i po. Skrzynka bez własnej tabeli
   „przeczytane" ma prawo istnieć tylko wtedy, gdy naprawdę niczego nie
   zapisuje — inaczej jest kolejką udającą widok.
2. **Pozycja pojawia się i znika za stanem.** Otwarta próba wysyłki KSeF
   wchodzi do skrzynki, a po rozstrzygnięciu znika — bez żadnego
   „odhaczania". To jest cała mechanika cyklu życia pozycji.
3. **Determinizm.** Dwa wywołania na niezmienionej bazie dają wynik
   IDENTYCZNY, razem z kolejnością. Ekran trzyma zaznaczenie po
   `identyfikator`, więc niestabilny porządek albo niestabilny klucz
   przestawiałby wiersz pod kursorem przy każdym odświeżeniu.
4. **Izolacja awarii źródła.** Padnięte źródło zostaje w
   `bledy_zrodel`, reszta liczy się dalej. Bez tego pusta skrzynka po
   awarii wygląda jak spokojny dzień — ten sam błąd, przed którym broni
   się `uslugi.diagnostyka.StanSystemu.automat_blad`."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import wplaty
from eliczydlo.kpir.stan import StanKsiegi, StanMiesiaca
from eliczydlo.uslugi import decyzje_organu
from eliczydlo.uslugi import diagnostyka as uslugi_diagnostyka
from eliczydlo.uslugi import harmonogram as uslugi_harmonogram
from eliczydlo.uslugi import nadplaty as uslugi_nadplaty
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat

DZISIAJ = date(2026, 8, 29)
OKRES = "2026-08"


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
    """Konfiguracja KOMPLETNA — bez braków w `config.toml`. Braki mają
    własny test (`test_brak_pola_config_daje_pozycje_zablokowana`) i
    zaśmiecałyby wszystkie pozostałe pięcioma pozycjami tła."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            # Wczytany config dostaje ścieżki z domyślnymi wartościami; ta konfiguracja składana wprost musi je mieć sama,
            # bo zgłoszenia ZWUA sprawdzają katalog eksportu (`[sciezki] eksport`).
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


def _identyfikatory(wynik: skrzynka.Skrzynka) -> set[str]:
    return {p.identyfikator for p in wynik.pozycje}


def _dodaj_wpis_kpir(conn: sqlite3.Connection, *, miesiac: str, lp: int = 1) -> None:
    conn.execute(
        """
        INSERT INTO kpir_wpis
            (rok, lp, miesiac, data_zdarzenia, kol8_opis, kol11_razem_przychod,
             zrodlo_typ)
        VALUES (?, ?, ?, ?, 'Przychód testowy', '1000.00', 'dowod_wewnetrzny')
        """,
        (int(miesiac[:4]), lp, miesiac, f"{miesiac}-15"),
    )
    conn.commit()


def _dodaj_otwarta_probe(conn: sqlite3.Connection, *, numer: str = "F/2026/08/1") -> int:
    faktura_id = int(
        conn.execute(
            """
            INSERT INTO faktura_sprzedazy
                (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
                 nabywca_adres, netto, vat, brutto, status)
            VALUES (?, 2026, 1, '2026-08-12', '2222222222', 'Nabywca',
                    'ul. Testowa 1', '100.00', '23.00', '123.00', 'wyslana')
            """,
            (numer,),
        ).lastrowid
        or 0
    )
    proba_id = int(
        conn.execute(
            """
            INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko, rozpoczeto_ts)
            VALUES (?, 'test', '2026-08-12T10:00:00.000Z')
            """,
            (faktura_id,),
        ).lastrowid
        or 0
    )
    conn.commit()
    return proba_id


def _rozstrzygnij_probe(conn: sqlite3.Connection, proba_id: int) -> None:
    conn.execute(
        "UPDATE proba_wysylki_ksef SET zakonczono_ts = '2026-08-13T10:00:00.000Z', "
        "wynik = 'przyjeta' WHERE id = ?",
        (proba_id,),
    )
    conn.commit()


def _dodaj_nieudana_operacje(
    conn: sqlite3.Connection, *, operacja: str = "backup_wyslij.nieudana"
) -> int:
    kursor = conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja, reason) "
        "VALUES ('2026-08-28T02:10:00.000Z', ?, 'backup', 'cel niedostępny')",
        (operacja,),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


# --- kształt wyniku ---------------------------------------------------------


def test_swieza_baza_daje_terminy_i_nic_nie_wybucha(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Pusta baza to normalny stan świeżej instalacji, nie awaria.
    Terminy skarbowe są jednak zawsze — nie zależą od zawartości bazy,
    tylko od kalendarza."""
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    assert wynik.bledy_zrodel == ()
    assert wynik.okres == OKRES
    assert wynik.rok == 2026
    terminy = [p for p in wynik.pozycje if p.kategoria == "Terminy"]
    assert len(terminy) >= 1
    assert all(p.termin is not None for p in terminy)


def test_liczniki_zgadzaja_sie_z_pozycjami(cfg: Konfiguracja, conn: sqlite3.Connection):
    """Kafle skrzynki czyta się wprost z `liczniki`; rozjazd między
    kaflem a listą (licznik przy Skrzynce pracy niezgodny z listą) jest
    dokładnie tym defektem, którego ma nie być."""
    _dodaj_otwarta_probe(conn)
    _dodaj_nieudana_operacje(conn)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    nazwy = [nazwa for nazwa, _ in wynik.liczniki]
    assert nazwy == ["Wszystkie", *skrzynka.KATEGORIE]

    liczby = dict(wynik.liczniki)
    assert liczby["Wszystkie"] == len(wynik.pozycje)
    for kategoria in skrzynka.KATEGORIE:
        assert liczby[kategoria] == sum(
            1 for p in wynik.pozycje if p.kategoria == kategoria
        )
    assert sum(liczby[k] for k in skrzynka.KATEGORIE) == liczby["Wszystkie"]


def test_kategoria_nowe_nie_istnieje(cfg: Konfiguracja, conn: sqlite3.Connection):
    """Zakładka `Nowe` wymagałaby stanu „przeczytane", czyli
    WŁASNEJ TABELI — a takiej tabeli program nie ma. Skrzynka jest czystą
    funkcją stanu bazy i to jest sprawdzalne strukturalnie."""
    assert "Nowe" not in skrzynka.KATEGORIE

    _dodaj_otwarta_probe(conn)
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    assert {p.kategoria for p in wynik.pozycje} <= set(skrzynka.KATEGORIE)


def test_kazda_pozycja_niesie_komplet_pol_dla_ekranu(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Kontrakt zadania: identyfikator, waga/termin, zdanie po polsku i
    wskazanie naprawy. Pozycja bez zdania albo bez naprawy zostawia
    właściciela z sygnałem, którego nie da się zdjąć."""
    _dodaj_otwarta_probe(conn)
    _dodaj_nieudana_operacje(conn)
    _dodaj_wpis_kpir(conn, miesiac="2026-07")

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    assert wynik.pozycje
    for pozycja in wynik.pozycje:
        assert pozycja.identyfikator
        assert pozycja.waga in ("Wysoki", "Średni", "Niski")
        assert pozycja.zdanie.strip()
        assert pozycja.naprawa.strip()
        assert pozycja.zrodlo.strip()
        if pozycja.termin is None:
            assert pozycja.termin_tekst == ""
        else:
            assert pozycja.termin_tekst


def test_identyfikatory_sa_unikalne(cfg: Konfiguracja, conn: sqlite3.Connection):
    """Ekran trzyma zaznaczenie po identyfikatorze — dwa wiersze o tym
    samym kluczu znaczą, że jeden z nich jest nieklikalny."""
    _dodaj_otwarta_probe(conn)
    _dodaj_nieudana_operacje(conn, operacja="backup_wyslij.nieudana")
    _dodaj_nieudana_operacje(conn, operacja="ksef_pull.nieudana")
    _dodaj_wpis_kpir(conn, miesiac="2026-07")

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    assert len(_identyfikatory(wynik)) == len(wynik.pozycje)


# --- pozycja pojawia się i znika za stanem ---------------------------------


def test_otwarta_proba_ksef_pojawia_sie_i_znika_po_rozstrzygnieciu(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Cały cykl życia pozycji, bez „odhaczania": stan powołuje pozycję,
    zmiana stanu ją zabiera."""
    przed = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    assert not any(p.identyfikator.startswith("ksef-proba:") for p in przed.pozycje)

    proba_id = _dodaj_otwarta_probe(conn)

    w_trakcie = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    pozycja = next(
        p for p in w_trakcie.pozycje if p.identyfikator == f"ksef-proba:{proba_id}"
    )
    assert pozycja.kategoria == "Zablokowane"
    assert pozycja.waga == "Wysoki"
    assert pozycja.zrodlo == "KSeF"
    assert "duplikat" in pozycja.zdanie
    assert f"--proba {proba_id}" in pozycja.naprawa

    _rozstrzygnij_probe(conn, proba_id)

    po = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    assert f"ksef-proba:{proba_id}" not in _identyfikatory(po)


def test_otwarta_proba_daje_JEDEN_wiersz_nie_dwa(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Ten sam fakt wnoszą dwa źródła: `uslugi.ksef.otwarte_proby` i
    `rozliczenie.Problem(kod='ksef_otwarta_proba')`. Jedna sytuacja ma
    dawać jeden wiersz — dwa wiersze o tej samej fakturze uczą, że
    skrzynkę można przewijać bez czytania.

    MUTACJA-DOWOD: celem jest strażnik `if problem.kod in
    _KODY_POKRYTE_INDZIEJ: continue` w `skrzynka._pozycje_rozliczenia`.
    Rozbrojony (`if False and …`) daje 2 wiersze zamiast 1 — ten jeden test czerwony, pozostałe zielone."""
    proba_id = _dodaj_otwarta_probe(conn)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    o_probie = [
        p
        for p in wynik.pozycje
        if p.identyfikator == f"ksef-proba:{proba_id}"
        or "ksef_otwarta_proba" in p.identyfikator
    ]
    assert len(o_probie) == 1
    assert o_probie[0].identyfikator == f"ksef-proba:{proba_id}"


def test_miesiac_gotowy_do_zamkniecia_pojawia_sie_i_znika_po_zamknieciu(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Jedyna kategoria `Do zatwierdzenia`. Znika, gdy miesiąc zostanie
    zamknięty — bez żadnej listy „załatwione"."""
    _dodaj_wpis_kpir(conn, miesiac="2026-07")

    przed = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in przed.pozycje if p.identyfikator == "zamkniecie:2026-07")
    assert pozycja.kategoria == "Do zatwierdzenia"
    assert pozycja.cel_nawigacji == "Zamknięcia"

    conn.execute(
        "INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir) "
        "VALUES ('2026-07', 'abc')"
    )
    conn.commit()

    po = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    assert "zamkniecie:2026-07" not in _identyfikatory(po)


def test_miesiac_biezacy_nie_jest_do_zatwierdzenia(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Miesiąc, który jeszcze trwa, nie jest „gotowy" — jest niedokończony.
    Bez tego warunku skrzynka co miesiąc namawiałaby do zapieczętowania
    księgi w połowie miesiąca."""
    _dodaj_wpis_kpir(conn, miesiac=OKRES)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    assert f"zamkniecie:{OKRES}" not in _identyfikatory(wynik)


def test_miesiac_bez_wpisow_nie_jest_do_zatwierdzenia(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """`WierszZamkniecia.liczba_wpisow` jest `None` dla KAŻDEGO miesiąca
    niezamkniętego (czyta się z wpisu dziennika o zamknięciu), więc
    warunek zbudowany na tym polu odrzucałby komplet kandydatów. Ten
    test i `test_miesiac_gotowy_...` razem trzymają obie strony: pusty
    miesiąc nie wchodzi, miesiąc z wpisami wchodzi."""
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    assert not any(p.identyfikator.startswith("zamkniecie:") for p in wynik.pozycje)


def test_nieudana_operacja_z_dziennika_staje_w_kolejce(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Nieudany backup niczego w programie nie blokuje — i właśnie
    dlatego nikt się o nim nie dowie, jeżeli nie stanie w kolejce."""
    wpis_id = _dodaj_nieudana_operacje(conn)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    pozycja = next(p for p in wynik.pozycje if p.identyfikator == f"nieudana:{wpis_id}")
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.zrodlo == "Dziennik"
    assert pozycja.cel_nawigacji == "Historia"
    assert "cel niedostępny" in pozycja.zdanie


def test_brak_pola_config_daje_pozycje_zablokowana(
    conn: sqlite3.Connection, tmp_path: Path
):
    """Braki `config.toml` blokują JPK i deklaracje — kategoria
    `Zablokowane`, źródło `JPK`."""
    niepelna = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "podatki": {},
            "jpk": {},
        },
    )

    wynik = skrzynka.skrzynka_pracy(niepelna, conn, dzisiaj=DZISIAJ)

    braki = [p for p in wynik.pozycje if p.identyfikator.startswith("konfiguracja:")]
    assert braki
    assert all(p.kategoria == "Zablokowane" for p in braki)
    assert all(p.zrodlo == "JPK" for p in braki)


def _cfg_od(cfg: Konfiguracja, tmp_path: Path, poczatek: date) -> Konfiguracja:
    """Ta sama konfiguracja z innym początkiem działalności, żeby miesiące sprzed pierwszego profilu weszły w zakres."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={**cfg.dane_surowe, "dzialalnosc": {"data_rozpoczecia": poczatek}},
    )


def test_miesiac_sprzed_pierwszego_profilu_daje_blokade_z_trescia_odmowy(
    cfg: Konfiguracja, conn: sqlite3.Connection, tmp_path: Path
):
    """Działalność od 1.06.2025, pierwszy profil od 1.01.2026 (fixture `conn`). Grudzień 2025 nie ma profilu, więc
    odmowa `podatki.brak_profilu` staje się blokadą tego miesiąca z treścią odmowy. Pozostałe pozycje skrzynki
    zostają, a źródło „Rozliczenie miesiąca” nie zgłasza błędu."""
    wczesny = _cfg_od(cfg, tmp_path, date(2025, 6, 1))

    wynik = skrzynka.skrzynka_pracy(wczesny, conn, dzisiaj=DZISIAJ, okres="2025-12")

    assert wynik.bledy_zrodel == ()
    blokady = [
        p for p in wynik.pozycje if p.identyfikator.startswith("problem:2025-12:rozliczenie.brak_profilu")
    ]
    assert len(blokady) == 1
    assert blokady[0].kategoria == "Zablokowane"
    assert "Żaden profil podatkowy nie obejmuje dnia 2025-12-01" in blokady[0].naprawa
    assert any(p.identyfikator == "automat:ksef-pull" for p in wynik.pozycje)
    assert any(p.kategoria == "Terminy" for p in wynik.pozycje)


def test_inny_podatki_error_nie_jest_polykany_przez_blokade_profilu(
    cfg: Konfiguracja, conn: sqlite3.Connection, tmp_path: Path, monkeypatch
):
    """Tylko odmowa `podatki.brak_profilu` zamienia się w blokadę. Każdy inny błąd profilu zostaje błędem źródła."""
    wczesny = _cfg_od(cfg, tmp_path, date(2025, 6, 1))

    def uszkodzony_profil(*_args, **_kwargs):
        raise PodatkiError("Wiersz profilu jest uszkodzony.", kod="podatki.uszkodzony_profil")

    monkeypatch.setattr(podatki_profil, "kod_urzedu_dla_okresu", uszkodzony_profil)

    wynik = skrzynka.skrzynka_pracy(wczesny, conn, dzisiaj=DZISIAJ, okres="2025-12")

    assert ("Rozliczenie miesiąca", "Wiersz profilu jest uszkodzony.") in wynik.bledy_zrodel
    assert not [p for p in wynik.pozycje if "rozliczenie.brak_profilu" in p.identyfikator]


def test_milczacy_automat_ksef_daje_pozycje(cfg: Konfiguracja, conn: sqlite3.Connection):
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    pozycja = next(p for p in wynik.pozycje if p.identyfikator == "automat:ksef-pull")
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.waga == "Wysoki"
    assert "ksef pull" in pozycja.naprawa


# --- terminy ----------------------------------------------------------------


def test_termin_bliski_ma_wage_wysoka_daleki_niska(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """`DNI_TERMIN_PILNY` dni przed terminem pozycja przestaje być tłem."""
    tuz_przed = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 8, 18))
    dawno_przed = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 8, 1))

    # Pozycje „Po terminie” (źródło Zaległości) to nie nadchodzące terminy —
    # mają własne testy w `test_uslugi_zaleglosci.py`.
    def nadchodzace(wynik):
        return (
            p
            for p in wynik.pozycje
            if p.kategoria == "Terminy" and not p.identyfikator.startswith("zalegle:")
        )

    najblizszy_pilny = next(nadchodzace(tuz_przed))
    najblizszy_spokojny = next(nadchodzace(dawno_przed))

    assert najblizszy_pilny.waga == "Wysoki"
    assert najblizszy_spokojny.waga == "Niski"


@pytest.mark.parametrize(
    ("dzisiaj", "oczekiwany"),
    [
        (date(2026, 8, 20), "Dziś"),
        (date(2026, 8, 19), "Jutro"),
        (date(2026, 8, 10), "20.08.2026"),
    ],
)
def test_termin_tekst_ma_oczekiwana_postac(dzisiaj: date, oczekiwany: str):
    assert skrzynka._termin_tekst(date(2026, 8, 20), dzisiaj) == oczekiwany


def test_termin_przesuniety_wyjasnia_przesuniecie_w_zdaniu(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """20.09.2026 wypada w niedzielę, więc termin faktyczny to 21.09 —
    art. 12 Ordynacji. Użytkownik patrzący na „21.09" musi wiedzieć,
    skąd ta data, bo w kalendarzu podatkowym stoi 20."""
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    przesuniete = [
        p
        for p in wynik.pozycje
        if p.kategoria == "Terminy" and "przesunięty z" in p.zdanie
    ]
    assert przesuniete
    assert all(p.termin is not None for p in przesuniete)


# --- kolejność i determinizm ------------------------------------------------


def test_pozycje_z_terminem_ida_przed_pozycjami_bez_terminu(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """`None` w terminie znaczy „bez daty", nie „na już"."""
    _dodaj_otwarta_probe(conn)
    _dodaj_nieudana_operacje(conn)

    pozycje = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ).pozycje
    z_terminem = [i for i, p in enumerate(pozycje) if p.termin is not None]
    bez_terminu = [i for i, p in enumerate(pozycje) if p.termin is None]

    assert z_terminem and bez_terminu
    assert max(z_terminem) < min(bez_terminu)


def test_dwa_wywolania_daja_wynik_identyczny(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Determinizm razem z KOLEJNOŚCIĄ — ekran trzyma zaznaczenie po
    identyfikatorze i przestawiony wiersz ucieka spod kursora."""
    _dodaj_otwarta_probe(conn)
    _dodaj_nieudana_operacje(conn, operacja="backup_wyslij.nieudana")
    _dodaj_nieudana_operacje(conn, operacja="ksef_pull.nieudana")
    _dodaj_wpis_kpir(conn, miesiac="2026-07")

    pierwsze = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    drugie = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    assert pierwsze == drugie
    assert [p.identyfikator for p in pierwsze.pozycje] == [
        p.identyfikator for p in drugie.pozycje
    ]


def test_identyfikator_pozycji_nie_zalezy_od_uruchomienia(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Skrót jest liczony `hashlib`, nie wbudowanym `hash` — ten drugi
    jest solony i dawałby inny identyfikator po każdym restarcie
    programu, czyli klucz wiersza ważny tylko do zamknięcia okna."""
    assert skrzynka._skrot("Remanent końcowy") == skrzynka._skrot("Remanent końcowy")
    assert skrzynka._skrot("a") != skrzynka._skrot("b")
    assert len(skrzynka._skrot("cokolwiek")) == 8


def test_okres_i_rok_dają_się_wskazać_jawnie(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Ekran ma u góry przełącznik okresu — skrzynka musi umieć pokazać
    miesiąc inny niż bieżący, nie ruszając zegara systemowego."""
    wynik = skrzynka.skrzynka_pracy(
        cfg, conn, dzisiaj=DZISIAJ, okres="2026-03", rok=2025
    )

    assert wynik.okres == "2026-03"
    assert wynik.rok == 2025


# --- izolacja awarii źródeł -------------------------------------------------


def test_awaria_jednego_zrodla_nie_gasi_pozostalych(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    """Bez `bledy_zrodel` pusta skrzynka po awarii wygląda jak spokojny
    dzień — ten sam błąd, przed którym broni się
    `diagnostyka.StanSystemu.automat_blad`."""

    def _wybuchnij(*args: object, **kwargs: object) -> object:
        raise RuntimeError("automat padł")

    monkeypatch.setattr(uslugi_harmonogram, "ostrzezenie_dla_pulpitu", _wybuchnij)
    _dodaj_otwarta_probe(conn)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    assert ("Automat KSeF", "automat padł") in wynik.bledy_zrodel
    assert "automat:ksef-pull" not in _identyfikatory(wynik)
    # Pozostałe źródła policzone mimo awarii jednego.
    assert any(p.identyfikator.startswith("ksef-proba:") for p in wynik.pozycje)
    assert any(p.kategoria == "Terminy" for p in wynik.pozycje)


def test_awaria_bazy_w_jednym_zrodle_nie_przerywa_agregacji(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
):
    def _wybuchnij(*args: object, **kwargs: object) -> object:
        raise sqlite3.OperationalError("no such table: proba_wysylki_ksef")

    monkeypatch.setattr(skrzynka.uslugi_ksef, "otwarte_proby", _wybuchnij)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    assert ("KSeF", "no such table: proba_wysylki_ksef") in wynik.bledy_zrodel
    assert any(p.kategoria == "Terminy" for p in wynik.pozycje)


def test_bez_awarii_lista_bledow_jest_pusta(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Dowód od strony przeciwnej: w normalnym biegu gałąź błędu w GUI
    nigdy nie odpala się bez powodu."""
    _dodaj_otwarta_probe(conn)
    _dodaj_wpis_kpir(conn, miesiac="2026-07")

    assert skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ).bledy_zrodel == ()


# --- zero mutacji -----------------------------------------------------------


def test_skrzynka_nie_mutuje_bazy(cfg: Konfiguracja, conn: sqlite3.Connection):
    """Dowód, nie deklaracja. Skrzynka bez własnej tabeli „przeczytane"
    ma prawo istnieć tylko wtedy, gdy naprawdę niczego nie zapisuje —
    inaczej jest kolejką udającą widok."""
    _dodaj_otwarta_probe(conn)
    _dodaj_nieudana_operacje(conn)
    _dodaj_wpis_kpir(conn, miesiac="2026-07")
    przed = conn.total_changes

    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ, okres="2026-07")

    assert conn.total_changes == przed


def test_skrzynka_nie_dopisuje_do_dziennika(cfg: Konfiguracja, conn: sqlite3.Connection):
    """Osobno od `total_changes`, bo to jest inne twierdzenie: otwarcie
    ekranu nie jest zdarzeniem księgowym i nie ma prawa zostawić wpisu
    audytowego."""
    _dodaj_nieudana_operacje(conn)
    przed = conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0]

    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)

    assert conn.execute("SELECT count(*) FROM dziennik_zdarzen").fetchone()[0] == przed


def test_identyfikator_nieustalonej_zaleglosci_nie_zalezy_od_tresci_powodu(
    conn, cfg, monkeypatch
):
    """Powód niesie treść wyjątku, która zmienia się między biegami —
    identyfikator pozycji ma być stały: okres i obowiązek."""
    from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci

    def wynik(powod: str) -> uslugi_zaleglosci.Zaleglosci:
        return uslugi_zaleglosci.Zaleglosci(
            na_dzien=date(2026, 10, 1),
            pozycje=(),
            nie_sprawdzono=(
                uslugi_zaleglosci.Nieustalone("2026-08", "wpłata VAT", powod),
            ),
        )

    identyfikatory = []
    for powod in ("wpłata VAT: brak kursu z 2026-08-03", "wpłata VAT: inny błąd"):
        monkeypatch.setattr(
            uslugi_zaleglosci, "zaleglosci", lambda *a, _p=powod, **k: wynik(_p)
        )
        (pozycja,) = skrzynka._pozycje_zaleglosci(cfg, conn, date(2026, 10, 1), z_kopii=False)
        identyfikatory.append(pozycja.identyfikator)

    assert identyfikatory == ["zalegle-nieustalone:2026-08:wpłata VAT"] * 2

def test_koniec_poza_ksef_w_grudniu_2026_i_znika_przed_i_po(cfg, conn):
    """Grudzień 2026 dostaje kartę o wygaśnięciu wyjątku na faktury poza
    KSeF BEZ dosyłki (art. 145m ustawy o VAT, termin 31.12.2026), a
    listopad i styczeń nie: w listopadzie karta byłaby szumem, a od
    stycznia tryb offline zostaje jako offline24 z dosyłką (art. 106nda
    ustawy o VAT) — mówią o tym --tryb i źródło „Dosyłki offline24"."""
    grudzien = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 10))
    pozycja = next(
        (p for p in grudzien.pozycje if p.identyfikator == "ksef-poza-systemem-koniec"),
        None,
    )
    assert pozycja is not None
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.termin is None
    assert "31.12.2026" in pozycja.tytul
    assert "art. 145m" in pozycja.zdanie
    assert pozycja.naprawa.strip()

    for dzien in (date(2026, 11, 20), date(2027, 1, 5)):
        wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien)
        assert not any(
            p.identyfikator == "ksef-poza-systemem-koniec" for p in wynik.pozycje
        ), dzien


def _dodaj_fakture_offline(
    conn: sqlite3.Connection,
    *,
    numer: str,
    data_wystawienia: str,
    offline_przypadek: str | None = None,
    offline_przypadek_zakonczono: str | None = None,
    nr_ksef: str | None = None,
) -> int:
    """Wiersz faktury sprzedaży w stanie 'offline' tak, jak zostawia go
    `faktury.wystaw` — wprost SQL-em, bo temat tego testu to kolumny
    `offline_przypadek`, `offline_przypadek_zakonczono` i `nr_ksef`
    widziane przez skrzynkę, nie droga
    wystawienia (tę prowadzą testy `test_faktury_wystaw.py`)."""
    kursor = conn.execute(
        "INSERT INTO faktura_sprzedazy (numer, rok, nr_w_roku, data_wystawienia, "
        "nabywca_nip, nabywca_nazwa, status, tryb_wystawienia, offline_przypadek, "
        "offline_przypadek_zakonczono, nr_ksef) VALUES (?, 2026, ?, ?, "
        "'1111111111', 'Gmina Testowa', 'offline', 'offline', ?, ?, ?)",
        (
            numer,
            int(numer.rsplit("/", 1)[1]),
            data_wystawienia,
            offline_przypadek,
            offline_przypadek_zakonczono,
            nr_ksef,
        ),
    )
    assert kursor.lastrowid is not None
    return int(kursor.lastrowid)


def test_offline24_niedoslana_po_terminie_daje_pozycje_z_data(cfg, conn):
    """Faktura offline24 (przypadek NULL) niedosłana do KSeF po
    następnym dniu roboczym od wystawienia (art. 106nda ust. 2 ustawy
    o VAT) dostaje pozycję z TĄ datą — liczoną z daty wystawienia,
    nie zgadniętą. Wystawiona 24.08.2026 (poniedziałek) ma termin
    wtorek 25.08.2026; „dziś" 29.08.2026 znaczy po terminie. Faktura
    z piątku 28.08.2026 ma termin poniedziałek 31.08.2026, więc jeszcze
    się mieści. Dosłana (numer KSeF w bazie) pozycji nie dostaje."""
    po_terminie = _dodaj_fakture_offline(
        conn, numer="FV/2026/1", data_wystawienia="2026-08-24"
    )
    _dodaj_fakture_offline(conn, numer="FV/2026/2", data_wystawienia="2026-08-28")
    _dodaj_fakture_offline(
        conn, numer="FV/2026/3", data_wystawienia="2026-08-24", nr_ksef="KS/1"
    )

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    trafione = [
        i
        for i in _identyfikatory(wynik)
        if i.startswith("ksef-dosylka-po-terminie:")
    ]
    assert trafione == [f"ksef-dosylka-po-terminie:{po_terminie}"]

    pozycja = next(
        p
        for p in wynik.pozycje
        if p.identyfikator == f"ksef-dosylka-po-terminie:{po_terminie}"
    )
    assert pozycja.kategoria == "Terminy"
    assert pozycja.termin == date(2026, 8, 25)
    assert pozycja.termin_tekst == "Po terminie od 4 dni"
    assert "art. 106nda" in pozycja.zdanie
    assert "ksef dosylka" in pozycja.naprawa

    # Dzień graniczny sam w sobie jeszcze nie jest „po terminie": dosyłka w dniu terminu jest na czas.
    # Faktura wisi w Skrzynce z terminem (pozycja „w terminie”), a „po terminie” pojawia się dopiero po tym dniu.
    wynik_dnia_terminu = skrzynka.skrzynka_pracy(
        cfg, conn, dzisiaj=date(2026, 8, 25)
    )
    assert not any(
        i.startswith("ksef-dosylka-po-terminie:")
        for i in _identyfikatory(wynik_dnia_terminu)
    )
    assert sorted(
        p.termin
        for p in wynik_dnia_terminu.pozycje
        if p.identyfikator.startswith("ksef-dosylka-w-terminie:")
    ) == [date(2026, 8, 25), date(2026, 8, 31)]


def test_offline24_przed_terminem_jest_w_skrzynce_z_terminem(cfg, conn):
    """Faktura offline24 wystawiona w poniedziałek 24.08.2026 ma termin dosyłki we wtorek 25.08.2026
    (art. 106nda ust. 2 ustawy o VAT). Od dnia wystawienia jest w Skrzynce z tym terminem, a tytuł
    zmienia się na „po terminie” dopiero po 25.08.2026."""
    faktura = _dodaj_fakture_offline(conn, numer="FV/2026/1", data_wystawienia="2026-08-24")

    for dzien in (date(2026, 8, 24), date(2026, 8, 25)):
        wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien)
        pozycje = [
            p
            for p in wynik.pozycje
            if p.identyfikator == f"ksef-dosylka-w-terminie:{faktura}"
        ]
        assert len(pozycje) == 1, dzien
        assert pozycje[0].kategoria == "Terminy"
        assert pozycje[0].termin == date(2026, 8, 25)
        assert "po terminie" not in pozycje[0].tytul
        assert not any(
            p.identyfikator == f"ksef-dosylka-po-terminie:{faktura}" for p in wynik.pozycje
        )

    wynik_po = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 8, 26))
    po = [
        p
        for p in wynik_po.pozycje
        if p.identyfikator == f"ksef-dosylka-po-terminie:{faktura}"
    ]
    assert len(po) == 1
    assert po[0].tytul == "Dosyłka faktury FV/2026/1 do KSeF po terminie"
    assert not any(
        p.identyfikator == f"ksef-dosylka-w-terminie:{faktura}" for p in wynik_po.pozycje
    )


def test_awaria_i_niedostepnosc_pozycja_otwarta_oraz_po_terminie(cfg, conn):
    """Zadeklarowana awaria albo niedostępność BEZ daty zakończenia
    dostaje pozycję BEZ terminu w kategorii „Do decyzji": bieg terminu
    rusza od dnia zakończenia przyczyny z komunikatu MF (art. 106ne
    ust. 1 i 4 ustawy o VAT), którego program nie zna, więc prosi o datę
    zamiast milczeć (przemilczony obowiązek to kara z art. 106ni
    ust. 1 pkt 3 od 1.01.2028). Z datą zakończenia: awaria z 10.08.2026
    (poniedziałek) ma termin w SIÓDMYM dniu roboczym, czyli 19.08.2026
    (11-14.08 to wtorek-piątek, 15-16.08 weekend, 17-19.08 to
    poniedziałek-środa), a 29.08.2026 jest już po nim; niedostępność
    zakończona 27.08.2026 (czwartek) ma termin 28.08.2026 (piątek,
    art. 106nh ust. 2) i też jest po nim; trzecia awaria ma termin
    3.09.2026 (zakończona we wtorek 25.08.2026; 26-28.08 cztery dni
    robocze, 29-30.08 weekend, 31.08-2.09 trzy dni robocze, 3.09 siódmy), więc jeszcze nie
    jest po terminie i pozycji nie dostaje."""
    awaria_otwarta = _dodaj_fakture_offline(
        conn,
        numer="FV/2026/5",
        data_wystawienia="2026-08-10",
        offline_przypadek="awaria",
    )
    niedostepnosc_otwarta = _dodaj_fakture_offline(
        conn,
        numer="FV/2026/6",
        data_wystawienia="2026-08-10",
        offline_przypadek="niedostepnosc",
    )

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    otwarte = {
        p.identyfikator: p
        for p in wynik.pozycje
        if p.identyfikator.startswith("ksef-dosylka-otwarta:")
    }
    assert set(otwarte) == {
        f"ksef-dosylka-otwarta:{awaria_otwarta}",
        f"ksef-dosylka-otwarta:{niedostepnosc_otwarta}",
    }
    for pozycja in otwarte.values():
        assert pozycja.kategoria == "Do decyzji"
        assert pozycja.termin is None
        assert pozycja.termin_tekst == ""
        assert "art. 106ni" in pozycja.zdanie
        assert "01.01.2028" in pozycja.zdanie
        assert "1.01.2027" not in pozycja.zdanie
        assert "ksef przypadek" in pozycja.naprawa
        assert "--zakonczono" in pozycja.naprawa

    awaria_po_terminie = _dodaj_fakture_offline(
        conn,
        numer="FV/2026/7",
        data_wystawienia="2026-08-10",
        offline_przypadek="awaria",
        offline_przypadek_zakonczono="2026-08-10",
    )
    niedostepnosc_po_terminie = _dodaj_fakture_offline(
        conn,
        numer="FV/2026/8",
        data_wystawienia="2026-08-10",
        offline_przypadek="niedostepnosc",
        offline_przypadek_zakonczono="2026-08-27",
    )
    _dodaj_fakture_offline(
        conn,
        numer="FV/2026/9",
        data_wystawienia="2026-08-10",
        offline_przypadek="awaria",
        offline_przypadek_zakonczono="2026-08-25",
    )
    # Komunikat w środkach przekazu (art. 106ng) dosyłki nie ma wcale —
    # żadnej pozycji (ani otwartej, ani po terminie) dostawać nie może.
    _dodaj_fakture_offline(
        conn,
        numer="FV/2026/10",
        data_wystawienia="2026-08-10",
        offline_przypadek="komunikat",
    )

    wynik_po_terminach = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    otwarte_2 = sorted(
        i
        for i in _identyfikatory(wynik_po_terminach)
        if i.startswith("ksef-dosylka-otwarta:")
    )
    assert otwarte_2 == sorted(
        {
            f"ksef-dosylka-otwarta:{awaria_otwarta}",
            f"ksef-dosylka-otwarta:{niedostepnosc_otwarta}",
        }
    )
    pozycja_awarii = next(
        p
        for p in wynik_po_terminach.pozycje
        if p.identyfikator == f"ksef-dosylka-po-terminie:{awaria_po_terminie}"
    )
    assert pozycja_awarii.kategoria == "Terminy"
    assert pozycja_awarii.termin == date(2026, 8, 19)
    assert "art. 106nf" in pozycja_awarii.zdanie
    assert "od 01.01.2028 grozi" in pozycja_awarii.zdanie
    assert "1.01.2027" not in pozycja_awarii.zdanie
    pozycja_niedostepnosci = next(
        p
        for p in wynik_po_terminach.pozycje
        if p.identyfikator
        == f"ksef-dosylka-po-terminie:{niedostepnosc_po_terminie}"
    )
    assert pozycja_niedostepnosci.termin == date(2026, 8, 28)
    assert pozycja_niedostepnosci.termin_tekst == "Po terminie od wczoraj"
    assert "art. 106nh" in pozycja_niedostepnosci.zdanie
    assert not any(
        i.startswith("ksef-dosylka-po-terminie:")
        and i != f"ksef-dosylka-po-terminie:{awaria_po_terminie}"
        and i != f"ksef-dosylka-po-terminie:{niedostepnosc_po_terminie}"
        for i in _identyfikatory(wynik_po_terminach)
    )


# --- źródło 13: rozjazdy sald wyciągów (migracja 0059) ----------------------


def _zaladuj_rozjazd_sald(conn: sqlite3.Connection) -> None:
    """Dwa wyciągi jednego rachunku z rozjazdem łańcucha: pierwszy zamyka się na
    870,00, drugi otwiera na 900,00, różnica 30,00. Taką samą drogą co import MT940:
    pozycje, potem wyciągi z saldami."""
    from eliczydlo.bank import model as bank_model

    pozycje = tuple(
        bank_model.PozycjaWyciagu(
            rachunek_wlasny="PL61109010140000071219812874",
            data_waluty="2026-09-15",
            kwota=kwota,
            opis="pozycja syntetyczna",
            zrodlo_pliku="test.sta",
            typ_zrodla="mt940",
        )
        for kwota in (Decimal("370.00"), Decimal("50.00"))
    )
    bank_model.importuj(conn, list(pozycje))
    bank_model.zapisz_wyciagi(
        conn,
        [
            bank_model.WyciagBankowy(
                rachunek_wlasny="PL61109010140000071219812874",
                numer="STMT1",
                saldo_otwarcia=Decimal("500.00"),
                saldo_zamkniecia=Decimal("870.00"),
                data_otwarcia="2026-08-01",
                data_zamkniecia="2026-08-31",
                pozycje=pozycje[:1],
                zrodlo_pliku="test.sta",
            ),
            bank_model.WyciagBankowy(
                rachunek_wlasny="PL61109010140000071219812874",
                numer="STMT2",
                saldo_otwarcia=Decimal("900.00"),
                saldo_zamkniecia=Decimal("950.00"),
                data_otwarcia="2026-09-01",
                data_zamkniecia="2026-09-30",
                pozycje=pozycje[1:],
                zrodlo_pliku="test.sta",
            ),
        ],
    )


def test_rozjazd_sald_wyciagu_daje_pozycje_z_kwota_roznicy(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    przed = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    assert not any(p.identyfikator.startswith("saldo:") for p in przed.pozycje)

    _zaladuj_rozjazd_sald(conn)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    pozycja = next(p for p in wynik.pozycje if p.identyfikator.startswith("saldo:"))
    assert pozycja.kategoria == "Do decyzji"
    assert pozycja.waga == "Wysoki"
    assert pozycja.zrodlo == "Bank"
    assert pozycja.cel_nawigacji == "Bank"
    assert "30,00" in pozycja.zdanie

    po = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    assert "30,00" in next(
        p for p in po.pozycje if p.identyfikator.startswith("saldo:")
    ).zdanie


def _ma_termin(terminy, fragment: str, data: date) -> bool:
    return any(t.data == data and fragment in t.opis for t in terminy)


DRA_MIESIECZNA = "ZUS DRA i składka zdrowotna za poprzedni miesiąc"


def test_jdg_zakonczona_zostawia_dra_za_miesiac_zakonczenia_a_nastepnej_nie_rodzi(
    cfg: Konfiguracja, conn: sqlite3.Connection, tmp_path: Path
):
    """Działalność kończy się 15.06.2027: DRA za czerwiec (termin 20.07.2027) zostaje,
    a DRA za lipiec (termin 20.08.2027) nie powstaje. Bez daty zakończenia DRA za lipiec
    jest w zestawie, więc test pokazuje, że to zakończenie go wycina."""
    zakonczona = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            **cfg.dane_surowe,
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1), "data_zakonczenia": date(2027, 6, 15)},
        },
    )
    # DRA za maj (termin 20.06, przesunięty na 21.06) jest najbliższy do 21.06; za czerwiec od 22.06.
    assert _ma_termin(skrzynka.terminy_podmiotu(zakonczona, conn, date(2027, 6, 22)), DRA_MIESIECZNA, date(2027, 7, 20))
    po = skrzynka.terminy_podmiotu(zakonczona, conn, date(2027, 7, 21))
    assert not any(t.opis.startswith(DRA_MIESIECZNA) for t in po)
    assert any(t.opis.startswith("Zeznanie PIT-36L za 2027") for t in po)
    assert _ma_termin(skrzynka.terminy_podmiotu(cfg, conn, date(2027, 7, 21)), DRA_MIESIECZNA, date(2027, 8, 20))


def test_jdg_zakonczona_nie_zalega_za_miesiace_po_zakonczeniu(
    cfg: Konfiguracja, conn: sqlite3.Connection, tmp_path: Path
):
    """Zaległości liczą się od początku działalności do dziś. Bez daty zakończenia DRA za
    lipiec 2027 zalega (kontrola). Z zakończeniem 15.06.2027 zalega już tylko to, co przypadało
    do tego dnia: DRA za czerwiec zostaje, za lipiec znika."""
    zakonczona = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            **cfg.dane_surowe,
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1), "data_zakonczenia": date(2027, 6, 15)},
        },
    )
    dzisiaj = date(2027, 9, 1)

    # DRA za lipiec (termin 20.08) jest po terminie 1.09; za sierpień (termin 20.09) jeszcze nie.
    kontrola = [p.tytul for p in skrzynka._pozycje_zaleglosci(cfg, conn, dzisiaj, z_kopii=False)]
    assert any("ZUS DRA" in tytul and "za 2027-07" in tytul for tytul in kontrola), kontrola

    tytuly = [p.tytul for p in skrzynka._pozycje_zaleglosci(zakonczona, conn, dzisiaj, z_kopii=False)]
    assert any("ZUS DRA" in tytul and "za 2027-06" in tytul for tytul in tytuly), tytuly
    assert not any("za 2027-07" in tytul for tytul in tytuly), tytuly


def test_rozliczenie_roczne_w_skrzynce_pyta_o_rok_zakonczony(cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch):
    """Braki rozliczenia rocznego dotyczą roku, który się skończył. Z 15.02.2027 to 2026 (PIT do 30.04.2027),
    a nie 2027, którego remanent i grudzień są jeszcze przed nami. Z 29.08.2026 to 2025. Jawny rok
    przeszły zostaje jak podano."""
    wywolania: list[int] = []

    def pozycje_roczne(_cfg, _conn, rok, _dzisiaj):
        wywolania.append(rok)
        return ()

    monkeypatch.setattr(skrzynka, "_pozycje_roczne", pozycje_roczne)
    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 2, 15))
    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ)
    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 2, 15), rok=2025)
    assert wywolania == [2026, 2025, 2025]


def test_zablokowany_grudzien_widac_w_styczniu_bez_wybranego_okresu(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch
):
    """Atrapa wyniku `stan_miesiaca`: grudzień 2026 ma problem blokujący (np. faktura bez wpisu), styczeń nic.
    Z 10.01.2027 bez wybranego okresu problem grudnia musi być na liście z miesiącem w tytule. Przy jawnie
    wybranym stycznia już nie, bo ekran pokazuje wtedy tylko ten miesiąc. Problem w grudniu, już zamkniętym,
    byłby pominięty; tu grudzień jest otwarty (brak wpisu w `zamkniecie_miesiaca`)."""

    def problemy(_cfg, _conn, okres: str, *, z_brakami_konfiguracji: bool = True):
        if okres != "2026-12":
            return ()
        return (
            skrzynka.PozycjaSkrzynki(
                identyfikator=f"problem:{okres}:faktura-bez-wpisu",
                kategoria="Zablokowane",
                waga="Wysoki",
                tytul="Faktura bez wpisu",
                zdanie="Faktura zakupu za grudzień nie jest zaksięgowana.",
                termin=None,
                termin_tekst="",
                zrodlo="Rozliczenie miesiąca",
                cel_nawigacji="Rozliczenie miesiąca",
                naprawa="Zaksięguj fakture.",
            ),
        )

    monkeypatch.setattr(skrzynka, "_pozycje_rozliczenia", problemy)
    domyslna = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 10))
    assert domyslna.bledy_zrodel == ()
    widoczne = [p for p in domyslna.pozycje if p.identyfikator == "problem:2026-12:faktura-bez-wpisu"]
    assert len(widoczne) == 1
    assert widoczne[0].tytul == "Faktura bez wpisu (2026-12)"
    assert widoczne[0].kategoria == "Zablokowane"

    jawna = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 10), okres="2027-01")
    assert not [p for p in jawna.pozycje if p.identyfikator == "problem:2026-12:faktura-bez-wpisu"]


def test_grudzien_gotowy_do_zamkniecia_zostaje_w_zatwierdzeniu_w_styczniu(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch
):
    """Atrapy odczytu ksiąg: grudzień 2026 ma wpisy, przeszedł sprawdzenia i nie jest zamknięty.
    Z 10.01.2027 ma być w „Do zatwierdzenia”, zarówno przy domyślnym okresie (rok 2027), jak przy
    jawnie wybranym grudniu 2026. Bez poprawki rok 2027 nie niesie grudnia, a jawny grudzień odcina
    sam siebie jako „bieżący” miesiąc."""

    def wpisy(_conn, rok: int):
        miesiace = (
            (StanMiesiaca(miesiac="2026-12", zamkniety=False, przychod=Decimal("0"), koszty=Decimal("0")),)
            if rok == 2026
            else ()
        )
        return StanKsiegi(rok=rok, remanent_istnieje=False, miesiace=miesiace)

    def stan(_cfg, _conn, okres: str):
        return SimpleNamespace(
            problemy=(),
            braki_konfiguracji=(),
            poza_zakresem_ksiegi=False,
            mozna_zamknac=okres == "2026-12",
            krok7=SimpleNamespace(status="Oczekuje"),
        )

    monkeypatch.setattr(skrzynka, "stan_ksiegi", wpisy)
    monkeypatch.setattr(skrzynka.uslugi_rozliczenie, "bramka_miesiaca", stan)

    domyslna = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 10))
    # Awaria źródła znika z pozycji i trafia tu, więc brak pozycji ma pokazać przyczynę, nie tylko jej brak.
    assert domyslna.bledy_zrodel == (), domyslna.bledy_zrodel
    assert "zamkniecie:2026-12" in [p.identyfikator for p in domyslna.pozycje]

    grudniowa = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 1, 10), okres="2026-12", rok=2026)
    assert grudniowa.bledy_zrodel == (), grudniowa.bledy_zrodel
    assert "zamkniecie:2026-12" in [p.identyfikator for p in grudniowa.pozycje]


def test_rata_decyzji_w_skrzynce_z_kwota_terminem_i_zniknieciem_po_zaplacie(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Decyzja VAT za 2026-12 na 4000,00 zł, dwie raty po 2000,00 zł. Rata 1: 20.03.2027 to sobota,
    więc termin to poniedziałek 22.03.2027 (art. 12 § 5 OP). Rata 2: 20.04.2027, wtorek. Z 10.03.2027
    do 22.03.2027 jest 12 dni, więc waga „Średni”. Po wpłacie raty 1 w skrzynce zostaje rata 2."""
    decyzja_id = decyzje_organu.dodaj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        zobowiazanie="vat",
        okres="2026-12",
        rodzaj="podatek",
        data_decyzji="2027-03-01",
        doreczono=None,
        kwota="4000",
        raty=[("2027-03-20", "2000"), ("2027-04-20", "2000")],
    )
    dzisiaj = date(2027, 3, 10)
    rata_1 = f"rata-decyzji:{decyzja_id}:1"
    rata_2 = f"rata-decyzji:{decyzja_id}:2"

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    (pozycja,) = [p for p in wynik.pozycje if p.identyfikator == rata_1]
    assert pozycja.tytul.startswith("Rata 1 z 2: ")
    assert pozycja.tytul.endswith(" za 2026-12")
    assert "2000,00 zł" in pozycja.zdanie
    assert pozycja.termin == date(2027, 3, 22)
    assert pozycja.waga == "Średni"
    assert rata_2 in _identyfikatory(wynik)

    decyzje_organu.zaplac(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        decyzja_id=decyzja_id,
        rata_nr=1,
        data_wplaty="2027-03-21",
        kwota="2000",
    )
    po_zaplacie = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    assert rata_1 not in _identyfikatory(po_zaplacie)
    assert rata_2 in _identyfikatory(po_zaplacie)


def test_nadplata_z_korekty_jest_w_skrzynce_z_kwota_i_terminem(
    cfg: Konfiguracja, conn: sqlite3.Connection
):
    """Za 2026-12 wpłacono 2000,00 zł VAT, korekta (złożona 10.02.2027, po terminie 25.01.2027) ma
    P_51 = 800,00 zł odnotowane przy złożeniu: nadpłata 1200,00 zł. Korekta po terminie złożona od 1.10.2026 zwraca się
    w 2 miesiące od jej złożenia (art. 77 § 1 pkt 6 lit. a OP, art. 35 ustawy Dz.U. 2026 poz. 846). Dolnej granicy
    3 miesięcy od deklaracji dla VAT nie ma. 10.04.2027 to sobota, więc zwrot 12.04.2027 (art. 12 § 5 OP). Ten sam
    wynik co w test_decyzje_organu.py."""
    for dzien, kwota in (("2027-01-25", None), ("2027-02-10", "800")):
        conn.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo, kwota) "
            "VALUES ('inny', 'JPK_V7M', '2026-12', ?, 'przyjete', 'recznie', ?)",
            (dzien, kwota),
        )
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-12', 'v7m.xml', '0', '0', '0', '800', '0', '0')"
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2027, 1, 20),
        okres="2026-12",
        kwota=Decimal("2000"),
        uwagi=None,
        dokument_id=None,
        dekret_id=None,
        kpir_wpis_id=None,
    )

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 3, 1))
    (pozycja,) = [p for p in wynik.pozycje if p.identyfikator.startswith("nadplata:")]
    assert pozycja.identyfikator == "nadplata:2026-12:2027-02-10"
    assert pozycja.tytul == "Zwrot nadpłaty VAT za 2026-12: 1200,00 zł"
    assert pozycja.termin == date(2027, 4, 12)


def _scena_nadplaty_2026_12(conn: sqlite3.Connection) -> None:
    """Ta sama scena co w teście karty nadpłaty: VAT 2000,00 zł za 2026-12, korekta z P_51 800,00 zł."""
    for dzien, kwota in (("2027-01-25", None), ("2027-02-10", "800")):
        conn.execute(
            "INSERT INTO zlozenie (kanal, rodzaj, okres, zlozono, status, zrodlo, kwota) "
            "VALUES ('inny', 'JPK_V7M', '2026-12', ?, 'przyjete', 'recznie', ?)",
            (dzien, kwota),
        )
    conn.execute(
        "INSERT INTO jpk_v7m_deklaracja (okres, sciezka_xml, p_37_suma_podstaw, p_38_podatek_nalezny, "
        "p_48_podatek_naliczony, p_51_do_zaplaty, p_53_nadwyzka_naliczonego, p_62_do_przeniesienia) "
        "VALUES ('2026-12', 'v7m.xml', '0', '0', '0', '800', '0', '0')"
    )
    wplaty.zapisz(
        conn,
        rodzaj=wplaty.RODZAJ_VAT,
        data_wplaty=date(2027, 1, 20),
        okres="2026-12",
        kwota=Decimal("2000"),
        uwagi=None,
        dokument_id=None,
        dekret_id=None,
        kpir_wpis_id=None,
    )


def _karty_nadplat(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[skrzynka.PozycjaSkrzynki]:
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 3, 1))
    return [p for p in wynik.pozycje if p.identyfikator.startswith("nadplata:")]


def test_zwrot_nadplaty_zmniejsza_karte_i_pelny_zwrot_ja_zdejmuje(cfg: Konfiguracja, conn: sqlite3.Connection):
    """Nadpłata 2000,00 − 800,00 = 1200,00 zł. Zwrot 500,00 zł zostawia na karcie 700,00 zł (1200 − 500).
    Drugi zwrot 700,00 zł zjada resztę (700 − 700 = 0), więc karty nie ma.
    Przed poprawką `odnotuj_zwrot` nie istnieje (AttributeError), a karta zostaje na 1200,00 zł."""
    _scena_nadplaty_2026_12(conn)

    uslugi_nadplaty.odnotuj_zwrot(
        conn, kontekst_testowy(), rodzaj="JPK_V7M", okres="2026-12", data=date(2027, 3, 2),
        kwota=Decimal("500"), sposob="zwrot",
    )
    (karta,) = _karty_nadplat(cfg, conn)
    assert karta.tytul == "Zwrot nadpłaty VAT za 2026-12: 700,00 zł"

    uslugi_nadplaty.odnotuj_zwrot(
        conn, kontekst_testowy(), rodzaj="JPK_V7M", okres="2026-12", data=date(2027, 3, 4),
        kwota=Decimal("700"), sposob="zwrot",
    )
    assert _karty_nadplat(cfg, conn) == []


def test_wplata_pit_nie_wstawia_miesiaca_sprzed_rozpoczecia_dzialalnosci(
    cfg: Konfiguracja, conn: sqlite3.Connection, tmp_path: Path
):
    """Działalność zaczyna się 1.12.2026, dziś 10.12.2026. Zaliczka za listopad (termin 21.12.2026, bo
    20.12.2026 to niedziela) nie istnieje, bo firmy wtedy nie było. Jedyna wpłata to zaliczka za grudzień
    z terminem 20.01.2027 (sroda, dzień roboczy, bez przesunięcia). Profil z 1.01.2026 w fixture jest
    liniowy, więc zaliczka idzie z trybem miesięcznym."""
    cfg_start = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={**cfg.dane_surowe, "dzialalnosc": {"data_rozpoczecia": date(2026, 12, 1)}},
    )
    terminy, brak, odmowa = skrzynka._wplaty_pit_i_ryczaltu(cfg_start, conn, date(2026, 12, 10))
    assert brak is None
    assert odmowa is None
    assert [t.data for t in terminy] == [date(2027, 1, 20)]


def test_udane_powtorzenie_zdejmuje_nieudana_operacje_z_kolejki(cfg: Konfiguracja, conn: sqlite3.Connection):
    """Nieudany zrzut kopii (27.08.2026, 02:10) jest w Skrzynce jako jedna pozycja. Udany zrzut tej samej
    operacji na tej samej encji `backup` (28.08.2026, 03:00) zdejmuje ją. Liczba pozycji: 1, potem 0."""
    _dodaj_nieudana_operacje(conn)
    assert len(skrzynka._pozycje_nieudanych(conn)) == 1

    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja) VALUES ('2026-08-28T03:00:00.000Z', 'backup_wyslij', 'backup')"
    )
    conn.commit()
    assert skrzynka._pozycje_nieudanych(conn) == ()


def test_pierwsze_pobranie_w_toku_nie_jest_milczeniem_automatu(conn):
    """Start pobrania minutę przed `teraz` (09:00 UTC), bez żadnego udanego pobrania. Program dopiero zaczyna,
    więc karta „Automat pobierania faktur z KSeF milczy” z poleceniem `ksef pull` nie może się pojawić.
    Strzażka kontrolna: start dwie godziny wcześniej bez końca to przerwanie i karta nadal ma być.

    MUTACJA-DOWOD: powrót do `_pozycje_automatu` bez sprawdzenia `trwa` daje jedną pozycję w pierwszym przypadku."""
    teraz = datetime(2026, 8, 29, 9, 0, tzinfo=UTC)
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja) VALUES (?, 'ksef_pull_start', 'ksef_pull')",
        ("2026-08-29T08:59:00.000Z",),
    )
    conn.commit()

    assert skrzynka._pozycje_automatu(conn, teraz=teraz) == ()

    conn.execute("DELETE FROM dziennik_zdarzen WHERE operacja = 'ksef_pull_start'")
    conn.execute(
        "INSERT INTO dziennik_zdarzen (ts, operacja, encja) VALUES (?, 'ksef_pull_start', 'ksef_pull')",
        ("2026-08-29T07:00:00.000Z",),
    )
    conn.commit()

    pozycje = skrzynka._pozycje_automatu(conn, teraz=teraz)
    assert [p.identyfikator for p in pozycje] == ["automat:ksef-pull"]


def test_certyfikat_offline_wygasa_osobna_pozycja(cfg: Konfiguracja, conn, tmp_path: Path, monkeypatch):
    """Uwierzytelniający wygasa 29.08.2027, poza oknem 30 dni: pozycji nie ma. Offline (KOD II) wygasa
    1.09.2026, a dziś 29.08.2026: 3 dni, więc pozycja „Wysoki” z terminem 1.09.2026 i poleceniem
    wniosku offline."""
    cfg_ksef = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={**cfg.dane_surowe, "ksef": {"srodowisko_domyslne": "test"}},
    )
    stan = uslugi_diagnostyka.StanSekretow(
        certyfikat_obecny=True,
        certyfikat_srodowisko="test",
        certyfikat_wygasa_tekst="2027-08-29",
        certyfikat_dni_do_wygasniecia=365,
        haslo_p12_zaszyfrowane=None,
        haslo_p12_format="",
        offline_wygasa_tekst="2026-09-01",
    )
    monkeypatch.setattr(skrzynka.uslugi_diagnostyka, "stan_sekretow", lambda _cfg, _srodowisko: stan)

    (pozycja,) = skrzynka._pozycje_certyfikatu_ksef(cfg_ksef, conn, DZISIAJ)

    assert pozycja.identyfikator == "certyfikat-ksef-offline:test"
    assert pozycja.waga == "Wysoki"
    assert pozycja.termin == date(2026, 9, 1)
    assert pozycja.naprawa == "python -m eliczydlo ksef certyfikat-wniosek --typ offline"


def test_bez_certyfikatu_zrodlo_zglasza_niesprawdzone_i_nie_czyta_sekretow(cfg: Konfiguracja, conn, monkeypatch):
    """Liczenie na kopii (`certyfikat_sprawdzony=False`) nie czyta sekretów serwera. Źródło certyfikatu
    trafia do `bledy_zrodel` z powodem, a nie znika po cichu: brak pozycji certyfikatu nie dowodzi tu, że
    certyfikatu nie ma."""

    def nie_czytaj_sekretow(_cfg, _srodowisko):
        raise AssertionError("na kopii nie czytamy sekretów serwera")

    monkeypatch.setattr(skrzynka.uslugi_diagnostyka, "stan_sekretow", nie_czytaj_sekretow)

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ, certyfikat_sprawdzony=False)

    (powod,) = [powod for nazwa, powod in wynik.bledy_zrodel if nazwa == "Certyfikat KSeF"]
    assert powod == skrzynka.POWOD_CERTYFIKAT_NIESPRAWDZONY


def test_wyrejestrowanie_vat_liczy_koniec_z_wpisu_przeksztalcenia_nie_z_configu(tmp_path, conn, monkeypatch):
    # ZK3 w skrzynce: jeden koniec podmiotu. Config podaje koniec 30.09.2027, a koniec JDG (podmieniony odczyt, jak wpis
    # przekształcenia) to 30.06.2027. Pozycja wyrejestrowania VAT (od 2027 CEIDG-1) niesie datę końca z identyfikatora,
    # więc ma być `wyrejestrowanie-vat:CEIDG-1:2027-06-30`. Przed poprawką czytała config i dawała 2027-09-30.
    from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci

    monkeypatch.setattr(
        uslugi_zaleglosci.uslugi_okres_dzialalnosci, "koniec_jdg", lambda _cfg, _conn: date(2027, 6, 30)
    )
    cfg = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "dzialalnosc": {
                "data_rozpoczecia": date(2026, 7, 14),
                "data_zakonczenia": date(2027, 9, 30),
                "status_vat": "czynny",
            },
            "sciezki": {"eksport": "eksport", "biezace": "biezace"},
            "jpk": {},
        },
    )

    skrzynka_wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 7, 1))

    wyrejestrowanie = [p.identyfikator for p in skrzynka_wynik.pozycje if p.identyfikator.startswith("wyrejestrowanie-vat:")]
    assert wyrejestrowanie == ["wyrejestrowanie-vat:CEIDG-1:2027-06-30"]


def test_na_kopii_korekta_89b_zglasza_niepoliczona_zamiast_zniknac(cfg: Konfiguracja, conn):
    """Kopia nie ma XML faktur zakupu, z których bierze się termin korekty art. 89b. Skrzynka czytana z kopii
    nie liczy tej korekty i mówi to w `bledy_zrodel`, a nie milczy jak przy braku pliku na laptopie."""
    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=DZISIAJ, certyfikat_sprawdzony=False)

    (powod,) = [powod for nazwa, powod in wynik.bledy_zrodel if nazwa == "Korekta art. 89b"]
    assert powod == skrzynka.POWOD_KOREKTA_NIESPRAWDZONA
    assert not [p for p in wynik.pozycje if p.identyfikator.startswith("korekta-89b:")]


def test_zakup_bez_xml_na_kopii_nie_kladzie_skrzynki_a_pozostale_zrodla_sie_licza(cfg: Konfiguracja, conn, tmp_path):
    """Reguła dla skrzynki z kopii: zakup, którego XML wpisany w bazie nie istnieje (tak jest na laptopie), nie
    przerywa skrzynki. Źródło, które czyta XML, trafia do `bledy_zrodel` z nazwą i powodem, a pozostałe źródła
    dalej zwracają wynik. Wynik to obiekt `Skrzynka`, a nie wyjątek."""
    from eliczydlo.rejestr_vat import model as rv  # noqa: PLC0415 — test potrzebuje wpisu rejestru zakupu
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu  # noqa: PLC0415

    # `conn` zakłada profil niezarejestrowany od 1.01.2026; scena VAT czynnego zastępuje go, bo drugi otwarty profil nachodzi.
    conn.execute("DELETE FROM profil_podatkowy")
    conn.commit()
    oznacz_profil_vat(conn)
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2027-01-04", przyjecie_ksef="2027-01-04")
    rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")
    conn.execute("UPDATE faktura_zakupu SET sciezka_xml = ? WHERE id = ?", (str(tmp_path / "brak.xml"), faktura))
    conn.commit()

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2027, 4, 15), certyfikat_sprawdzony=False)

    assert isinstance(wynik, skrzynka.Skrzynka)
    nazwy_bledow = {nazwa for nazwa, _ in wynik.bledy_zrodel}
    assert "Certyfikat KSeF" in nazwy_bledow
    assert "Korekta art. 89b" in nazwy_bledow
    assert not [p for p in wynik.pozycje if p.identyfikator.startswith("korekta-89b:")]
    assert wynik.liczniki[0][0] == "Wszystkie"


@pytest.mark.parametrize(
    ("ile", "oczekiwane"),
    [
        (1, "1 pozycja czeka"),
        (2, "2 pozycje czekają"),
        (4, "4 pozycje czekają"),
        (5, "5 pozycji czeka"),
        (12, "12 pozycji czeka"),
        (14, "14 pozycji czeka"),
        (22, "22 pozycje czekają"),
        (24, "24 pozycje czekają"),
        (25, "25 pozycji czeka"),
    ],
)
def test_liczba_pozycji_czeka_odmienia_sie_po_polsku(ile, oczekiwane):
    """Zdanie nad listą skrzynki. Liczba 22 bierze formy mnogie („22 pozycje czekają”), a 12 i 25
    dopełniacz mnogi („pozycji czeka”), więc sama ostatnia cyfra nie rozstrzyga o formie."""
    assert skrzynka.liczba_pozycji_czeka(ile) == oczekiwane


@pytest.mark.parametrize(
    ("waga", "napis"),
    [("Wysoki", "Wysoka"), ("Średni", "Średnia"), ("Niski", "Niska")],
)
def test_waga_napis_idzie_w_rodzaju_slowa_waga(waga, napis):
    """Ekran, strona i CLI pokazują `waga_napis`, a klucz `waga` zostaje męski: po nim sortuje się i
    dobiera kolor. „Waga” jest rodzaju żeńskiego, więc napis też."""
    pozycja = skrzynka.PozycjaSkrzynki(
        identyfikator="test:waga",
        kategoria="Do decyzji",
        waga=waga,
        tytul="Sztuczna pozycja",
        zdanie="Zdanie.",
        termin=None,
        termin_tekst="",
        zrodlo="Bank",
        cel_nawigacji="Bank",
        naprawa="",
    )
    assert pozycja.waga_napis == napis
    assert pozycja.waga == waga


@pytest.mark.parametrize(
    ("nazwa", "zdanie"),
    [
        ("2026", "Okres „2026” zaczyna się w 2026 r."),
        ("Rok obrotowy 2026", "Okres „Rok obrotowy 2026” zaczyna się w 2026 r."),
    ],
)
def test_zdanie_o_okresie_cytuje_nazwe_zamiast_wplatac_ja_w_zdanie(nazwa, zdanie):
    """Nazwa okresu to tekst wpisany przez użytkownika. Wplecona w zdanie bez cudzysłowu
    daje „Okres Rok obrotowy 2026 zaczyna się”, czyli zdanie nie po polsku."""
    brak = skrzynka._brak_metody_vat_jpk_kr_pd(nazwa, "Uzupełnij kartotekę.")
    assert brak.zdanie.startswith(zdanie)
    assert brak.tytul == f"Nie wiadomo, czy okres „{nazwa}” ma przesłać JPK_KR_PD"
    assert brak.naprawa == "Uzupełnij kartotekę."


def test_config_bez_ksef_nie_ma_pozycji_certyfikatu(tmp_path, conn):
    """Config bez `[ksef]` oznacza program bez KSeF: odmowa właściwości zamienia się w brak pozycji, jak przed zmianą."""
    cfg = Konfiguracja(katalog_glowny=tmp_path, dane_surowe={})

    assert skrzynka._pozycje_certyfikatu_ksef(cfg, conn, date(2026, 12, 23)) == ()


def test_miesiac_liczony_raz_na_skrzynke_i_tak_samo_bez_pamieci(cfg, conn, monkeypatch):
    """Skrzynka pyta o ten sam miesiąc z kilku źródeł (rozliczenie wstecz i zamknięcia). Przez `core.odczyt`
    każdy taki miesiąc liczy się raz w jednym wywołaniu. Bez pamięci liczy się co najmniej dwa razy, a pozycje,
    liczniki i błędy źródeł są takie same w obu przebiegach."""
    from eliczydlo.core import odczyt  # noqa: PLC0415 (test podmienia odczyt.raz)
    from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie  # noqa: PLC0415

    _dodaj_wpis_kpir(conn, miesiac="2026-10", lp=1)
    _dodaj_wpis_kpir(conn, miesiac="2026-11", lp=2)
    wywolania: dict[str, int] = {}
    oryginal = uslugi_rozliczenie._problemy_dokumenty

    def _policz(cfg_: Konfiguracja, conn_: sqlite3.Connection, okres: str, rok: int):
        wywolania[okres] = wywolania.get(okres, 0) + 1
        return oryginal(cfg_, conn_, okres, rok)

    monkeypatch.setattr(uslugi_rozliczenie, "_problemy_dokumenty", _policz)
    dzisiaj = date(2026, 12, 10)

    z_pamiecia = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)

    assert wywolania["2026-10"] == 1
    assert wywolania["2026-11"] == 1

    wywolania.clear()
    monkeypatch.setattr(odczyt, "raz", lambda _klucz, licz: licz())
    bez_pamieci = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)

    assert wywolania["2026-10"] >= 2
    assert wywolania["2026-11"] >= 2
    assert z_pamiecia.pozycje == bez_pamieci.pozycje
    assert z_pamiecia.liczniki == bez_pamieci.liczniki
    assert z_pamiecia.bledy_zrodel == bez_pamieci.bledy_zrodel


def test_termin_zakupu_z_xml_najwyzej_raz_na_fakture_w_skrzynce(cfg, conn, monkeypatch):
    """Pięć zakupów z KSeF w trzech miesiącach 2026. Korekty art. 89b czytają termin z XML w każdym miesiącu, ale
    w jednej skrzynce najwyżej raz na fakturę. Pozycje i błędy źródeł są takie same jak bez `jeden_odczyt`."""
    import contextlib  # noqa: PLC0415

    from eliczydlo.uslugi import korekty_vat  # noqa: PLC0415 (test podmienia korekty_vat._zaplaty_zakupu_pelne_z_bazy)

    from eliczydlo.core import odczyt  # noqa: PLC0415 (test podmienia odczyt.jeden_odczyt)
    from eliczydlo.faktury import odtworz as faktury_odtworz  # noqa: PLC0415
    from eliczydlo.rejestr_vat import model as rv  # noqa: PLC0415
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu  # noqa: PLC0415

    conn.execute("DELETE FROM profil_podatkowy")
    conn.commit()
    oznacz_profil_vat(conn)
    for i, data in enumerate(["2026-08-05", "2026-08-20", "2026-09-03", "2026-09-17", "2026-10-06"], start=1):
        faktura = _dodaj_fakture_zakupu(
            conn, nr_ksef=f"9999999999-20260905-ABCDEF0000{i:02d}-A1", netto="1000.00", vat="230.00", data=data
        )
        rv.zasilanie_zakup(conn, faktura, prawo_do_odliczenia="pelne")

    wywolania: dict[int, int] = {}

    def _termin(_conn: sqlite3.Connection, faktura_id: int) -> date:
        wywolania[faktura_id] = wywolania.get(faktura_id, 0) + 1
        return date(2026, 9, 15)

    monkeypatch.setattr(faktury_odtworz, "termin_platnosci_zakupu_z_xml", _termin)
    zaplaty: dict[int, int] = {}
    oryginal_zaplaty = korekty_vat._zaplaty_zakupu_pelne_z_bazy

    def _zaplaty_licz(conn_: sqlite3.Connection, faktura_id: int, brutto: Decimal):
        zaplaty[faktura_id] = zaplaty.get(faktura_id, 0) + 1
        return oryginal_zaplaty(conn_, faktura_id, brutto)

    monkeypatch.setattr(korekty_vat, "_zaplaty_zakupu_pelne_z_bazy", _zaplaty_licz)
    dzisiaj = date(2026, 12, 10)

    z_blokiem = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)

    assert wywolania, "termin z XML nie został przeczytany, więc test nic nie sprawdza"
    assert max(wywolania.values()) <= 1
    assert zaplaty, "zapłaty zakupu nie zostały przeczytane, więc test nic nie sprawdza"
    assert max(zaplaty.values()) <= 1
    korekty = [p for p in z_blokiem.pozycje if p.identyfikator.startswith("korekta-89b:2026-12:")]
    assert korekty, "korekta art. 89b za 2026-12 nie weszła do skrzynki"

    monkeypatch.setattr(odczyt, "jeden_odczyt", lambda _conn: contextlib.nullcontext())
    bez_bloku = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)

    assert z_blokiem.pozycje == bez_bloku.pozycje
    assert z_blokiem.bledy_zrodel == bez_bloku.bledy_zrodel


def test_zaksiegowana_jedyna_niezaksiegowana_faktura_znika_ze_skrzynki(cfg, conn):
    """Regresja, która działa już dziś: jedyna niezaksięgowana faktura zakupu miesiąca jest pozycją skrzynki
    (`zakup_niezaksiegowany`). Po zaksięgowaniu w KPiR kolejne wywołanie jej nie pokazuje."""
    from eliczydlo.kpir import model as kpir_model  # noqa: PLC0415
    from eliczydlo.uslugi import kpir as uslugi_kpir  # noqa: PLC0415
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu  # noqa: PLC0415

    conn.execute("DELETE FROM profil_podatkowy")
    conn.commit()
    oznacz_profil_vat(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"))
    faktura = _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-08-10")
    dzisiaj = date(2026, 9, 5)
    prefiks = "problem:2026-08:zakup_niezaksiegowany:"

    przed = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    assert any(p.identyfikator.startswith(prefiks) for p in przed.pozycje)

    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, faktura, kontekst=kontekst_testowy(), miesiac="2026-08", kolumna_kosztu="15",
        odliczenie="pelne"
    )

    po = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzisiaj)
    assert not any(p.identyfikator.startswith(prefiks) for p in po.pozycje)

def _licznik_wywolan(monkeypatch, modul, nazwa: str, okres_z_argumentow) -> list:
    """Podmienia funkcję modułu na licznik, który dalej woła oryginał. Zwraca listę okresów z kolejnych wywołań."""
    oryginal = getattr(modul, nazwa)
    wywolania: list = []

    def licznik(*args, **kwargs):
        wywolania.append(okres_z_argumentow(args, kwargs))
        return oryginal(*args, **kwargs)

    monkeypatch.setattr(modul, nazwa, licznik)
    return wywolania

def _zamknij_miesiac(conn: sqlite3.Connection, okres: str) -> None:
    conn.execute(
        "INSERT INTO zamkniecie_miesiaca (okres, suma_kontrolna_kpir) VALUES (?, 'abc')", (okres,)
    )
    conn.commit()

def test_pozycje_zamkniec_nie_czytaja_dane_zamkniec_i_bramka_tylko_dla_miesiaca_z_wpisami(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch
):
    """Wpisy w lipcu (skończony miesiąc) i w sierpniu (bieżący). Bramka liczy się raz, dla lipca, a `dane_zamkniec`
    nie jest czytane wcale: liczy blokady bieżącego miesiąca i sumy roku, a skrzynka potrzebuje tylko flagi `zamkniety`.
    Bez poprawki `dane_zamkniec` zostaje wywołane i test pada na asercji w atrapie."""
    _dodaj_wpis_kpir(conn, miesiac="2026-07")
    _dodaj_wpis_kpir(conn, miesiac=OKRES, lp=2)

    def zakaz_dane_zamkniec(*_args, **_kwargs):
        raise AssertionError("_pozycje_zamkniec nie czyta dane_zamkniec")

    monkeypatch.setattr(skrzynka.uslugi_kpir, "dane_zamkniec", zakaz_dane_zamkniec)
    wywolania: list[str] = []
    oryginal = skrzynka.uslugi_rozliczenie.bramka_miesiaca

    def bramka(cfg_, conn_, okres):
        wywolania.append(okres)
        return oryginal(cfg_, conn_, okres)

    monkeypatch.setattr(skrzynka.uslugi_rozliczenie, "bramka_miesiaca", bramka)

    pozycje = skrzynka._pozycje_zamkniec(cfg, conn, 2026, OKRES)

    assert wywolania == ["2026-07"]
    assert [p.identyfikator for p in pozycje] == ["zamkniecie:2026-07"]

def test_domkniecie_spolki_pomija_miekko_domkniety_miesiac_bez_bramki(
    cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch
):
    """Księgi spółki: marzec 2026 ma już miękkie domknięcie, kwiecień nie. Bramka liczy się tylko dla kwietnia, a karta
    jest jedna. Bez poprawki bramka liczy się także dla marca, bo domknięcie sprawdza się dopiero po bramce."""
    monkeypatch.setattr(
        skrzynka.ksiegi_model, "okresy", lambda _conn: [SimpleNamespace(status="otwarty", nazwa="2026")]
    )
    monkeypatch.setattr(skrzynka, "_miesiace_z_dekretami", lambda _conn, _okres: ("2026-03", "2026-04"))
    monkeypatch.setattr(
        skrzynka.uslugi_rozliczenie,
        "domkniecie_miekkie_ts",
        lambda _conn, okres: "2026-07-01T10:00:00" if okres == "2026-03" else "",
    )
    wywolania: list[str] = []

    def bramka(_cfg, _conn, okres):
        wywolania.append(okres)
        return SimpleNamespace(
            poza_zakresem_ksiegi=False, mozna_zamknac=True, krok7=SimpleNamespace(status="Oczekuje")
        )

    monkeypatch.setattr(skrzynka.uslugi_rozliczenie, "bramka_miesiaca", bramka)

    pozycje = skrzynka._pozycje_domkniec_spolki(cfg, conn, OKRES)

    assert wywolania == ["2026-04"]
    assert [p.identyfikator for p in pozycje] == ["domkniecie:2026-04"]

def test_zakup_z_zamknietego_miesiaca_wraca_jako_pozycja_ze_wskazaniem_otwartego(cfg, conn):
    """JDG: listopad 2026 zamknięty, zakup wystawiony 30.11.2026 nigdzie niezaksięgowany, dziś 12.12.2026. Skrzynka
    pokazuje dokładnie jedną kartę zakupu z miesiącem w tytule, a naprawa wskazuje pierwszy otwarty miesiąc
    roku wystawienia (grudzień). Bez poprawki pętla wstecz pomija zamknięty listopad i karty nie ma."""
    from eliczydlo.kpir import model as kpir_model  # noqa: PLC0415
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu  # noqa: PLC0415

    conn.execute("DELETE FROM profil_podatkowy")
    conn.commit()
    oznacz_profil_vat(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _dodaj_fakture_zakupu(conn, netto="1000.00", vat="230.00", data="2026-11-30")
    _zamknij_miesiac(conn, "2026-11")

    wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 12))

    karty = [p for p in wynik.pozycje if p.identyfikator.startswith("problem:2026-11:zakup_niezaksiegowany:")]
    assert len(karty) == 1
    assert "(2026-11)" in karty[0].tytul
    assert "--miesiac 2026-12" in karty[0].naprawa

def test_zamkniety_miesiac_po_koncu_dzialalnosci_nie_zbiera_dowodow(cfg, conn, tmp_path):
    """Działalność kończy się 15.10.2026. Zakup z 30.11.2026 w zamkniętym listopadzie nie wraca jako pozycja, bo po
    końcu podmiotu nie ma czego naprawiać. Zakup z 5.10.2026 w zamkniętym październiku, czyli przed końcem, wraca."""
    from eliczydlo.kpir import model as kpir_model  # noqa: PLC0415
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu  # noqa: PLC0415

    cfg_koniec = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            **cfg.dane_surowe,
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1), "data_zakonczenia": date(2026, 10, 15)},
        },
    )
    conn.execute("DELETE FROM profil_podatkowy")
    conn.commit()
    oznacz_profil_vat(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _dodaj_fakture_zakupu(conn, nr_ksef="KSEF-KONIEC-LIS", netto="1000.00", vat="230.00", data="2026-11-30")
    _dodaj_fakture_zakupu(conn, nr_ksef="KSEF-KONIEC-PAZ", netto="500.00", vat="115.00", data="2026-10-05")
    _zamknij_miesiac(conn, "2026-11")
    _zamknij_miesiac(conn, "2026-10")

    wynik = skrzynka.skrzynka_pracy(cfg_koniec, conn, dzisiaj=date(2026, 12, 12))

    identyfikatory = [p.identyfikator for p in wynik.pozycje]
    assert not [i for i in identyfikatory if i.startswith("problem:2026-11:zakup_niezaksiegowany:")]
    assert [i for i in identyfikatory if i.startswith("problem:2026-10:zakup_niezaksiegowany:")]


def test_zamkniecia_nie_zgladaja_miesiecy_przed_startem_dzialalnosci(cfg, conn, tmp_path, monkeypatch):
    """Działalność od 1.06.2026. Miesiąc 2026-03 z wpisami i bez zamknięcia, gotowy do zamknięcia według bramki, nie
    dostaje karty, bo leży przed startem. Miesiąc 2026-07 po starcie dostaje."""
    cfg_start = Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={**cfg.dane_surowe, "dzialalnosc": {"data_rozpoczecia": date(2026, 6, 1)}},
    )

    def wpisy(_conn, rok: int):
        miesiace = (
            (
                StanMiesiaca(miesiac="2026-03", zamkniety=False, przychod=Decimal("0"), koszty=Decimal("0")),
                StanMiesiaca(miesiac="2026-07", zamkniety=False, przychod=Decimal("0"), koszty=Decimal("0")),
            )
            if rok == 2026
            else ()
        )
        return StanKsiegi(rok=rok, remanent_istnieje=False, miesiace=miesiace)

    def stan(_cfg, _conn, okres: str):
        return SimpleNamespace(poza_zakresem_ksiegi=False, mozna_zamknac=True)

    monkeypatch.setattr(skrzynka, "stan_ksiegi", wpisy)
    monkeypatch.setattr(skrzynka.uslugi_rozliczenie, "bramka_miesiaca", stan)

    pozycje = skrzynka._pozycje_zamkniec(cfg_start, conn, 2026, "2026-08")

    assert [p.identyfikator for p in pozycje] == ["zamkniecie:2026-07"]


def test_dowody_po_zamknieciu_zwraca_pary_miesiac_problem_raz(cfg, conn, monkeypatch):
    """`dowody_po_zamknieciu` dostaje listę zamkniętych miesięcy i zwraca pary (miesiąc, Problem). Zakup z innego
    miesiąca niż zamknięty się nie zgłasza, a odczyt zakupów roku idzie raz na wywołanie, nie raz na miesiąc.
    Bez poprawki funkcja nie istnieje."""
    from eliczydlo.kpir import model as kpir_model  # noqa: PLC0415
    from eliczydlo.uslugi import rozliczenie as rozl  # noqa: PLC0415
    from tests.test_rejestr_vat_model import _dodaj_fakture_zakupu  # noqa: PLC0415

    conn.execute("DELETE FROM profil_podatkowy")
    conn.commit()
    oznacz_profil_vat(conn)
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _dodaj_fakture_zakupu(conn, nr_ksef="KSEF-ZAM-LIS", netto="1000.00", vat="230.00", data="2026-11-30")
    _dodaj_fakture_zakupu(conn, nr_ksef="KSEF-ZAM-PAZ", netto="500.00", vat="115.00", data="2026-10-05")
    _zamknij_miesiac(conn, "2026-11")
    _zamknij_miesiac(conn, "2026-10")
    odczyty = _licznik_wywolan(monkeypatch, rozl, "_zakupy_roku", lambda a, k: a[1])

    pary = rozl.dowody_po_zamknieciu(cfg, conn, ["2026-11", "2026-10"])

    assert [m for m, _ in pary] == ["2026-11", "2026-10"]
    assert [p.kod for _, p in pary] == ["zakup_niezaksiegowany", "zakup_niezaksiegowany"]
    assert len(odczyty) == 1

def test_skrzynka_liczy_zaleglosci_i_korekty_raz_na_otwarcie(cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch):
    """JDG od 2026-01, dwa niezamknięte miesiące z wpisami, dziś 15.03.2026. Zaległości liczą się raz na otwarcie
    (`_zalegle_zgloszenia_zus`), a korekty art. 89b raz na każdy okres (`_zakup_zle_dlugi`). Bez pamięci zaległości
    liczą się dwa razy (`_pozycje_zaleglosci` i `_okresy_vat_z_zaleglascia`), a korekty bieżącego okresu co najmniej
    dwa razy. Test pada na starym kodzie na asercji o długości listy."""
    from eliczydlo.uslugi import korekty_vat as uslugi_korekty  # noqa: PLC0415

    _dodaj_wpis_kpir(conn, miesiac="2026-01")
    _dodaj_wpis_kpir(conn, miesiac="2026-02", lp=2)
    zus = _licznik_wywolan(monkeypatch, skrzynka.uslugi_zaleglosci, "_zalegle_zgloszenia_zus", lambda a, k: 1)
    zakup = _licznik_wywolan(monkeypatch, uslugi_korekty, "_zakup_zle_dlugi", lambda a, k: a[1])

    skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 3, 15))

    assert len(zus) == 1
    assert sorted(zakup) == sorted(set(zakup)), f"okres liczony więcej niż raz: {zakup}"

def test_skrzynka_z_pamiecia_rowna_sie_zwyklemu_wywolaniu(cfg: Konfiguracja, conn: sqlite3.Connection, monkeypatch):
    """Pozycje i `bledy_zrodel` przy pamięci odczytu są te same co przy zwykłym wywołaniu każdej funkcji."""
    from eliczydlo.core import odczyt  # noqa: PLC0415 (test podmienia odczyt.raz)

    _dodaj_wpis_kpir(conn, miesiac="2026-01")
    _dodaj_wpis_kpir(conn, miesiac="2026-02", lp=2)
    z_pamiecia = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 3, 15))
    monkeypatch.setattr(odczyt, "raz", lambda _klucz, licz: licz())
    bez_pamieci = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 3, 15))

    assert z_pamiecia.pozycje == bez_pamieci.pozycje
    assert z_pamiecia.bledy_zrodel == bez_pamieci.bledy_zrodel
