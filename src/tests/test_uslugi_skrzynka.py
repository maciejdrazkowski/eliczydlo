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
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import harmonogram as uslugi_harmonogram
from eliczydlo.uslugi import skrzynka
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

DZISIAJ = date(2026, 8, 29)
OKRES = "2026-08"


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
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
        (pozycja,) = skrzynka._pozycje_zaleglosci(cfg, conn, date(2026, 10, 1))
        identyfikatory.append(pozycja.identyfikator)

    assert identyfikatory == ["zalegle-nieustalone:2026-08:wpłata VAT"] * 2

def test_koniec_poza_ksef_w_grudniu_2026_i_znika_przed_i_po(cfg, conn):
    """Grudzień 2026 dostaje kartę o wygaśnięciu wyjątku na faktury poza
    KSeF (art. 145m ustawy o VAT, termin 31.12.2026), a listopad i
    styczeń nie: w listopadzie karta byłaby szumem, w styczniu odmowa
    trybu offline w `faktury wystaw` mówi o tym sama."""
    grudzien = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=date(2026, 12, 10))
    pozycja = next(
        (p for p in grudzien.pozycje if p.identyfikator == "ksef-poza-systemem-koniec"),
        None,
    )
    assert pozycja is not None
    assert pozycja.kategoria == "Terminy"
    assert pozycja.termin is None
    assert "31.12.2026" in pozycja.tytul
    assert "art. 145m" in pozycja.zdanie
    assert pozycja.naprawa.strip()

    for dzien in (date(2026, 11, 20), date(2027, 1, 5)):
        wynik = skrzynka.skrzynka_pracy(cfg, conn, dzisiaj=dzien)
        assert not any(
            p.identyfikator == "ksef-poza-systemem-koniec" for p in wynik.pozycje
        ), dzien
