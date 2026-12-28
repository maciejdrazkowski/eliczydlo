"""Dwie otwarte próby wysyłki na jedną fakturę — stan, którego program
nie powinien umieć osiągnąć.

`ksef.proba.odmow_gdy_otwarta` sprawdza, czy faktura nie ma już próby bez
wyniku. Do tej pory sprawdzenie i zapis nowej próby leżały w DWÓCH
rozłącznych transakcjach, a między nimi program szedł budować XML albo
uwierzytelniać się w KSeF. Dwóch pisarzy (GUI i zadanie Harmonogramu,
albo dwa okna terminala) mogło więc przejść sprawdzenie jednocześnie i
dopisać po jednej próbie — klasyczne TOCTOU.

Te testy odtwarzają to interleavingiem na prawdziwych wątkach i
prawdziwych, osobnych połączeniach do JEDNEGO pliku bazy. Bariera stoi
dokładnie w oknie między sprawdzeniem a zapisem: w `zbuduj_dane` (dla
`faktury.wystaw`) i w uwierzytelnieniu (dla `ksef.dosylka`) — czyli
tam, gdzie w prawdziwym przebiegu leży budowa XML i runda HTTP.

Obrona siedzi w schemacie bazy (migracja 0025, częściowy indeks unikalny
`uq_proba_wysylki_ksef_otwarta`), więc odmowa nie zależy od tego, który
moduł woła INSERT. `ksef.proba.otworz_probe` tylko tłumaczy surowy
`IntegrityError` na tę samą, wykonalną instrukcję, którą właściciel firmy
dostaje przy zwykłej odmowie.
"""

from __future__ import annotations

import shutil
import sqlite3
import threading
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import BladProgramuError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.faktury import fa3 as faktury_fa3
from eliczydlo.faktury import wystaw as faktury_wystaw
from eliczydlo.faktury.model import DaneFaktury, Podmiot, PozycjaFaktury
from eliczydlo.kontrahenci import bialalista
from eliczydlo.ksef import auth as ksef_auth
from eliczydlo.ksef import dosylka as ksef_dosylka
from eliczydlo.ksef import proba as ksef_proba
from eliczydlo.ksef import wyslij as ksef_wyslij
from tests.atrapy_ksef import atrapa_wysylki
from tests.conftest import wstaw_rachunek_wlasny_domyslny

#: Limit czekania na barierę. Gdyby ułożenie wątków było inne, niż ten
#: test zakłada, ma paść po sekundach, a nie wisieć do końca przebiegu.
_LIMIT_BARIERY_S = 30.0


class _ZamrozonyCzas(datetime):
    """`DataWytworzeniaFa` idzie z zegara. Stoi on w miejscu, żeby oba wątki zbudowały bajt w bajt ten sam XML;
    inaczej drugi wątek odmówiłby z `faktury.szkic_zajety` przez zmianę treści, a nie przez wyścig prób."""

    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 8, 25, 10, 0, 0, tzinfo=timezone.utc)

class _ProcesZabityWTrakcieZadania(RuntimeError):
    """Stand-in za timeout / zerwane połączenie / zabity proces: wyjątek
    PO zapisie zamiaru wysyłki, a przed poznaniem wyniku. Zostawia próbę
    otwartą — dokładnie ten stan, którego dotyczy cały mechanizm."""

@pytest.fixture(autouse=True)
def _biala_lista_bez_sieci(monkeypatch):
    """Biała lista VAT jest tu bez znaczenia — `wystaw` traktuje jej wynik
    wyłącznie jako ostrzeżenie i nigdy na nim nie blokuje. Podstawiamy
    odpowiedź, bo domyślny bieg pytest jest offline (blokada sieci w
    `conftest`), a te testy chodzą po `wystaw` z dwóch wątków naraz."""

    def _bez_zapytania(nip: str, na_dzien: date, client: object = None):
        return bialalista.WynikWeryfikacji(
            nip=nip,
            data_sprawdzenia=na_dzien,
            znaleziony=False,
            status_vat=None,
            nazwa=None,
            adres=None,
            rachunki=(),
            blad="test offline — biała lista nie była pytana",
        )

    monkeypatch.setattr(bialalista, "sprawdz", _bez_zapytania)

@pytest.fixture
def sciezka_bazy(tmp_path) -> Path:
    """Plik bazy, nie połączenie — każdy wątek otwiera własne."""
    sciezka = tmp_path / "wyscig.db"
    polaczenie = db.polacz(sciezka)
    db.migruj(polaczenie)
    wstaw_rachunek_wlasny_domyslny(polaczenie)
    polaczenie.close()
    return sciezka

@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "kowalski.example Jan Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                # BEZ "xsd": Konfiguracja.sciezka("xsd") ma domyślną wartość (spakowany katalog schem), a ten test jej nie nadpisuje.
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
        },
    )

def _dane_faktury(numer: str) -> DaneFaktury:
    return DaneFaktury(
        jst=False, gv=False,
        numer=numer,
        data_wystawienia=date(2026, 8, 25),
        data_sprzedazy=date(2026, 8, 25),
        miejsce_wystawienia="Warszawa",
        sprzedawca=Podmiot(
            nip="1122003017",
            nazwa="kowalski.example",
            adres_l1="ul. Testowa 1",
            adres_l2="00-001 Warszawa",
        ),
        nabywca=Podmiot(
            nip="1111111111",
            nazwa="Gmina Testowa",
            adres_l1="ul. Urzędowa 5",
            adres_l2="00-002 Testowo",
        ),
        tryb_vat="zwolniony_113",
        pozycje=(
            PozycjaFaktury(
                nazwa="Usługa",
                ilosc=Decimal("1"),
                jm="szt",
                cena_netto=Decimal("500.00"),
                stawka_vat="zw",
            ),
        ),
    )

def _otwarte_proby(sciezka: Path, faktura_id: int) -> list[sqlite3.Row]:
    conn = db.polacz(sciezka)
    try:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT * FROM proba_wysylki_ksef "
            "WHERE faktura_id = ? AND zakonczono_ts IS NULL ORDER BY id",
            (faktura_id,),
        ).fetchall()
    finally:
        conn.close()

def _zbierz(cel, liczba: int) -> list[BaseException | None]:
    """Puszcza `liczba` wątków na `cel(indeks)` i zwraca wyjątek z
    każdego (albo `None`, gdy przeszedł). Wyjątek w wątku nie przewraca
    testu sam z siebie, więc musi tu wrócić jawnie."""
    awarie: list[BaseException | None] = [None] * liczba
    watki = []

    def _opakowanie(indeks: int) -> None:
        try:
            cel(indeks)
        except BaseException as awaria:  # noqa: BLE001 — wynik testu, nie obsługa
            awarie[indeks] = awaria

    for indeks in range(liczba):
        watek = threading.Thread(target=_opakowanie, args=(indeks,))
        watek.start()
        watki.append(watek)
    for watek in watki:
        watek.join(timeout=_LIMIT_BARIERY_S + 30.0)
        assert not watek.is_alive(), "wątek nie skończył — zakleszczenie?"
    return awarie

# --------------------------------------------------------------------------
# Ścieżka 1: `faktury.wystaw` (online)
# --------------------------------------------------------------------------

def test_dwa_rownolegle_wystawienia_nie_otwieraja_dwoch_prob(
    sciezka_bazy, cfg, monkeypatch
):
    """Dwa procesy wystawiają fakturę w tym samym momencie.

    Obaj podejmują TEN SAM niedokończony szkic (numer rezerwuje pierwszy,
    drugi go wznawia — normalne, zamierzone zachowanie `numeracja`), obaj
    przechodzą `odmow_gdy_otwarta`, bo w tej chwili żadnej próby jeszcze
    nie ma. Pierwsza bariera stoi w budowie XML (`zbuduj_dane`), druga w
    uwierzytelnieniu, czyli między sprawdzeniem a zapisem zamiaru
    (`otworz_probe`). Obaj przechodzą sprawdzenie, a odmowę wydaje indeks
    z migracji 0025 jako `ksef.nierozstrzygnieta_wysylka` — nie `szkic_zajety`."""
    bariera = threading.Barrier(2)

    def _zbuduj_z_bariera(numer: str) -> DaneFaktury:
        dane = _dane_faktury(numer)
        bariera.wait(timeout=_LIMIT_BARIERY_S)
        return dane

    def _wysylka_pada(*_args: object, **_kwargs: object) -> object:
        # Zamiar wysyłki jest już zapisany, wynik nieznany — próba
        # zostaje otwarta, tak jak przy zabitym procesie.
        raise _ProcesZabityWTrakcieZadania("połączenie z KSeF zerwane")

    bariera_zapisu = threading.Barrier(2)

    def _uwierzytelnij_z_bariera_zapisu(*_a: object, **_k: object) -> object:
        bariera_zapisu.wait(timeout=_LIMIT_BARIERY_S)
        return object()

    monkeypatch.setattr(ksef_auth, "uwierzytelnij", _uwierzytelnij_z_bariera_zapisu)
    monkeypatch.setattr(faktury_fa3, "datetime", _ZamrozonyCzas)
    monkeypatch.setattr(faktury_wystaw.ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wysylka_pada))

    def _wystaw(_indeks: int) -> None:
        conn = db.polacz(sciezka_bazy)
        try:
            faktury_wystaw.wystaw(
                cfg,
                conn,
                zbuduj_dane=_zbuduj_z_bariera,
                rok=2026,
                nabywca_nip="1111111111",
                tryb="online",
                srodowisko="test",
            )
        finally:
            conn.close()

    awarie = _zbierz(_wystaw, 2)

    conn = db.polacz(sciezka_bazy)
    try:
        faktura_id = conn.execute("SELECT id FROM faktura_sprzedazy").fetchone()[0]
        assert (
            conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 1
        ), "oba wątki miały podjąć TEN SAM szkic — inaczej test nie mierzy wyścigu"
    finally:
        conn.close()

    proby = _otwarte_proby(sciezka_bazy, faktura_id)
    assert len(proby) == 1, (
        f"powstało {len(proby)} otwartych prób na jedną fakturę — "
        "stan, w którym program nie wie, ile razy faktura poszła do KSeF"
    )

    # Jeden wątek zapisał zamiar i padł na wysyłce. Drugi dostał odmowę: albo o otwartej próbie, albo o szkicu,
    # którego treść nadpisał w międzyczasie pierwszy. Kolejność wątków decyduje, która z nich padnie.
    padly = [a for a in awarie if isinstance(a, _ProcesZabityWTrakcieZadania)]
    odmowy = [a for a in awarie if isinstance(a, BladProgramuError)]
    assert (len(padly), len(odmowy)) == (1, 1), awarie
    assert odmowy[0].kod == "ksef.nierozstrzygnieta_wysylka"

# --------------------------------------------------------------------------
# Migracja 0025 na bazie, w której już coś jest
# --------------------------------------------------------------------------

_SQL_0025 = db.MIGRACJE_DIR / "0025_jedna_otwarta_proba_ksef.sql"

def _indeks_istnieje(conn: sqlite3.Connection) -> bool:
    return (
        conn.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type = 'index' AND name = 'uq_proba_wysylki_ksef_otwarta'"
        ).fetchone()[0]
        == 1
    )

def _baza_przed_0025(tmp_path, cfg, monkeypatch) -> tuple[sqlite3.Connection, int]:
    """Baza zmigrowana do 0024 włącznie — czyli taka, jaką ma dziś
    właściciel — z prawdziwą fakturą w środku. Zwraca otwarte połączenie
    i id tej faktury.

    Migracje kopiujemy do katalogu tymczasowego bez pliku 0025, zamiast
    stosować je do numeru: `db.migruj` bierze katalog, nie zakres, a test
    ma sprawdzić TĘ migrację na zastanym stanie, a nie własną atrapę
    schematu."""
    katalog = tmp_path / "migracje-do-0024"
    katalog.mkdir()
    for plik in db.dostepne_migracje():
        if plik.name != _SQL_0025.name:
            shutil.copy2(plik, katalog / plik.name)

    sciezka = tmp_path / "przed-0025.db"
    conn = db.polacz(sciezka)
    db.migruj(conn, katalog)
    assert _indeks_istnieje(conn) is False, "0025 miała NIE być zastosowana"
    wstaw_rachunek_wlasny_domyslny(conn)

    monkeypatch.chdir(tmp_path)
    wynik = faktury_wystaw.wystaw(
        cfg,
        conn,
        zbuduj_dane=_dane_faktury,
        rok=2026,
        nabywca_nip="1111111111",
        tryb="offline",
    )
    return conn, wynik.faktura_id

# --------------------------------------------------------------------------
# Ścieżka 2: `ksef.dosylka` (offline24)
# --------------------------------------------------------------------------

def _wystaw_offline(cfg, sciezka_bazy: Path) -> int:
    conn = db.polacz(sciezka_bazy)
    try:
        wynik = faktury_wystaw.wystaw(
            cfg,
            conn,
            zbuduj_dane=_dane_faktury,
            rok=2026,
            nabywca_nip="1111111111",
            tryb="offline",
        )
    finally:
        conn.close()
    assert wynik.status == "offline"
    return wynik.faktura_id

def test_dwie_rownolegle_dosylki_nie_otwieraja_dwoch_prob(
    sciezka_bazy, cfg, monkeypatch
):
    """Dwie dosyłki tej samej faktury offline24, puszczone równolegle.

    Bariera stoi w uwierzytelnieniu — czyli dokładnie między strażą
    `odmow_gdy_otwarta` (przed pętlą, dla całej partii) a zapisem zamiaru
    (w pętli, per faktura)."""
    faktura_id = _wystaw_offline(cfg, sciezka_bazy)
    bariera = threading.Barrier(2)

    def _uwierzytelnij_z_bariera(*_args: object, **_kwargs: object) -> object:
        bariera.wait(timeout=_LIMIT_BARIERY_S)
        return object()  # sesja nie jest używana przed zapisem zamiaru

    def _wyslij_pada(*_args: object, **_kwargs: object) -> object:
        raise _ProcesZabityWTrakcieZadania("połączenie z KSeF zerwane")

    monkeypatch.setattr(ksef_auth, "uwierzytelnij", _uwierzytelnij_z_bariera)
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij_pada))

    def _dosylka(_indeks: int) -> None:
        conn = db.polacz(sciezka_bazy)
        try:
            ksef_dosylka.dosylka(cfg, conn, srodowisko="test")
        finally:
            conn.close()

    awarie = _zbierz(_dosylka, 2)

    proby = _otwarte_proby(sciezka_bazy, faktura_id)
    assert len(proby) == 1, (
        f"powstało {len(proby)} otwartych prób na jedną fakturę offline24 — "
        "dosyłka nie wie, ile razy faktura poszła do KSeF"
    )

    rodzaje = sorted(type(a).__name__ for a in awarie)
    assert rodzaje == [
        "KsefError",
        "_ProcesZabityWTrakcieZadania",
    ], rodzaje

def test_migracja_0025_odmawia_na_bazie_z_dwiema_otwartymi_probami(
    tmp_path, cfg, monkeypatch
):
    """Baza właściciela mogła już złapać ten wyścig, zanim powstała
    obrona. Migracja ma wtedy ODMÓWIĆ z instrukcją — nie skasować jednej
    z prób. Każda jest śladem realnego wyjścia do KSeF i tylko KSeF wie,
    która faktura u niego jest."""
    conn, faktura_id = _baza_przed_0025(tmp_path, cfg, monkeypatch)
    try:
        # Dwie otwarte próby — stan sprzed migracji 0025, wtedy osiągalny
        # (dowodzą tego dwa testy wyżej).
        for _ in range(2):
            conn.execute(
                "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')",
                (faktura_id,),
            )

        with pytest.raises(sqlite3.IntegrityError) as odmowa:
            conn.executescript(_SQL_0025.read_text(encoding="utf-8"))

        tresc = str(odmowa.value)
        assert "ksef proby" in tresc, tresc
        assert "ksef rozstrzygnij" in tresc, tresc
        assert "NIE KASUJE" in tresc, tresc

        # Nic nie zniknęło i nic się nie zamknęło po cichu.
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM proba_wysylki_ksef "
                "WHERE faktura_id = ? AND zakonczono_ts IS NULL",
                (faktura_id,),
            ).fetchone()[0]
            == 2
        )
        # Indeks NIE powstał — migracja nie przeszła w połowie.
        assert _indeks_istnieje(conn) is False

        # Po rozstrzygnięciu jednej z prób migracja przechodzi.
        conn.execute(
            "UPDATE proba_wysylki_ksef SET "
            "zakonczono_ts = '2026-08-26T10:00:00.000Z', wynik = 'blad' "
            "WHERE id = (SELECT MIN(id) FROM proba_wysylki_ksef)"
        )
        conn.executescript(_SQL_0025.read_text(encoding="utf-8"))
        assert _indeks_istnieje(conn) is True
    finally:
        conn.close()

def test_migracja_0025_przechodzi_na_bazie_z_danymi(tmp_path, cfg, monkeypatch):
    """Migracja idzie na bazę, która już ma faktury i historię prób —
    zamknięte próby zostają nietknięte i wolno ich mieć wiele na jedną
    fakturę (tabela jest append-only śladem WSZYSTKICH prób)."""
    conn, faktura_id = _baza_przed_0025(tmp_path, cfg, monkeypatch)
    try:
        for wynik in ("blad", "odrzucona"):
            conn.execute(
                "INSERT INTO proba_wysylki_ksef "
                "(faktura_id, srodowisko, zakonczono_ts, wynik) "
                "VALUES (?, 'test', '2026-08-26T10:00:00.000Z', ?)",
                (faktura_id, wynik),
            )
        conn.execute(
            "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')",
            (faktura_id,),
        )

        conn.executescript(_SQL_0025.read_text(encoding="utf-8"))

        assert _indeks_istnieje(conn) is True
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM proba_wysylki_ksef WHERE faktura_id = ?",
                (faktura_id,),
            ).fetchone()[0]
            == 3
        ), "migracja nie ma prawa niczego skasować"

        # Po migracji dołożenie drugiej otwartej próby jest niemożliwe —
        # i to na poziomie bazy, bez udziału kodu aplikacji.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO proba_wysylki_ksef (faktura_id, srodowisko) VALUES (?, 'test')",
                (faktura_id,),
            )
        # ...a kolejna ZAMKNIĘTA nadal wchodzi.
        conn.execute(
            "INSERT INTO proba_wysylki_ksef "
            "(faktura_id, srodowisko, zakonczono_ts, wynik) "
            "VALUES (?, 'test', '2026-08-26T11:00:00.000Z', 'blad')",
            (faktura_id,),
        )
    finally:
        conn.close()

def test_dosylka_po_przerwanej_dosylce_odmawia_sekwencyjnie(
    sciezka_bazy, cfg, monkeypatch
):
    """Kontrola dla powyższego: bez żadnej równoległości przerwana
    dosyłka zostawia otwartą próbę, a następne wywołanie odmawia już na
    `odmow_gdy_otwarta`, przed uwierzytelnieniem. Ten test przechodził i
    przed migracją 0025 — pilnuje, żeby obrona w bazie nie zjadła
    starszej, czytelniejszej ścieżki odmowy."""
    _wystaw_offline(cfg, sciezka_bazy)

    def _uwierzytelnij(*_args: object, **_kwargs: object) -> object:
        return object()

    def _wyslij_pada(*_args: object, **_kwargs: object) -> object:
        raise _ProcesZabityWTrakcieZadania("połączenie z KSeF zerwane")

    monkeypatch.setattr(ksef_auth, "uwierzytelnij", _uwierzytelnij)
    monkeypatch.setattr(ksef_wyslij, "wyslij_fakture", atrapa_wysylki(_wyslij_pada))

    conn = db.polacz(sciezka_bazy)
    try:
        with pytest.raises(_ProcesZabityWTrakcieZadania):
            ksef_dosylka.dosylka(cfg, conn, srodowisko="test")

        with pytest.raises(
            ksef_proba.KsefError, match="ksef rozstrzygnij"
        ):
            ksef_dosylka.dosylka(cfg, conn, srodowisko="test")
    finally:
        conn.close()
