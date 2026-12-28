"""Testy `uslugi.kalendarz`: eksport terminów podmiotu do .ics.

Sześć rzeczy:

1. **Zakres i kompletność** (`terminy_w_okresie`): dla JDG bez profilu
   podatkowego (config mówi „niezarejestrowany", więc VAT nie dotyczy i
   reguły JPK nie ma) okres 2026-09-01 do 2026-12-31 daje DOKŁADNIE 10
   terminów policzonych ręcznie (poniżej), bez powtórek i bez terminu
   spoza okresu; baza nie jest mutowana.
2. **Pętla kończy pracę**: próbkowanie z `+ 1 dzień` za najbliższą
   datą jest jedyną rzeczą, która nie pozwala pętli stanąć na terminie,
   który w dniu swojej daty nadal jest „nieminiony”. Test biegnie w
   osobnym procesie z limitem czasu, bo pętla bez skoku nigdy nie
   wraca.
3. **Zgodność ze Skrzynką**: każdy termin `terminy_podmiotu` z datą w
   okresie jest w wyniku, dla trzech dni pomiaru.
4. **Zapis**: plik pod `sciezka_pliku`, `sha256` policzone z bajtów na
   dysku, liczba wydarzeń równa liczbie `VEVENT`.
5. **Odmowy** (`od` po `do`, zły napis daty) bez pliku.
6. **Spółka** nie dostaje DRA ani PIT-36L, a przy configu
   „niezarejestrowany" nie dostaje też reguły JPK (VAT nie dotyczy);
   `opis_wyniku` ma okres, liczbę, ścieżkę i skrót.

Liczby w teście 1 są policzone RĘCZNIE i sprawdzane względem
`przesun_na_dzien_roboczy` i świąt z `terminarz.swieta` (Boże
Narodzenie 25.12.2026 to piątek), nie odgadnięte z wyniku.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
import textwrap
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.terminarz import ics as terminarz_ics
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import decyzje_organu
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import kalendarz as uslugi_kalendarz
from eliczydlo.uslugi import oss as uslugi_oss
from eliczydlo.uslugi import skrzynka as uslugi_skrzynka
from tests.conftest import NIP_TESTOWY, NIP_TESTOWY_SPOLKA, kontekst_testowy, oznacz_podmiot
from tests.test_jpk_v7m import _zapisz_config
from tests.test_uslugi_skrzynka_spolka import _spolka_po_pierwszym_roku
from tests.test_vat_ue import _zestaw_wrzesniowy

SRC = Path(__file__).resolve().parents[1]

_OD = date(2026, 9, 1)
_DO = date(2026, 12, 31)

_WYTWORZONE = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)

#: Terminy okresu, po dacie EFEKTYWNEJ i USTAWOWEJ. Dni
#: 20. w 2026 r. oraz ich przesunięcia (weekend):
#:
#: - 20.09 niedziela -> 21.09 poniedziałek (DRA i zaliczka PIT-36L),
#: - 20.10 wtorek,
#: - 20.11 piątek,
#: - 20.12 niedziela -> 21.12 poniedziałek,
#: - 31.12 czwartek: spis z natury, NIEPRZESUWANY (stan na dzień, nie
#:   termin podatkowy), oraz koniec wyjątku faktur poza KSeF (art. 145m
#:   ustawy o VAT, grudzień 2026, również nieprzesuwany). Pozostałe
#:   roczne terminy (PIT-36L 30.04.2027, DRA 20.05.2027, wycena
#:   14.01.2027, JPK_PKPiR 30.04.2027) leżą poza okresem. TPR: brak
#:   wiersza ze znacznikiem TP, więc go nie ma.
#:
#: Razem: 4 DRA + 4 zaliczki + 1 spis + 1 koniec wyjątku KSeF
#: (wejście kar 1.01.2027 jest POZA okresem) = 10; osiem pozycji ma
#: datę ustawową 20., dwie 31. Reguły JPK tu nie ma: config mówi
#: „niezarejestrowany", więc VAT nie dotyczy (`_reguly_jpk`).
_OCZEKIWANE_DATY: list[tuple[date, date]] = [
    (date(2026, 9, 21), date(2026, 9, 20)),
    (date(2026, 9, 21), date(2026, 9, 20)),
    (date(2026, 10, 20), date(2026, 10, 20)),
    (date(2026, 10, 20), date(2026, 10, 20)),
    (date(2026, 11, 20), date(2026, 11, 20)),
    (date(2026, 11, 20), date(2026, 11, 20)),
    (date(2026, 12, 21), date(2026, 12, 20)),
    (date(2026, 12, 21), date(2026, 12, 20)),
    (date(2026, 12, 31), date(2026, 12, 31)),
    (date(2026, 12, 31), date(2026, 12, 31)),
]


def _przygotuj(katalog: Path) -> tuple[Konfiguracja, sqlite3.Connection]:
    """Świeżo zmigrowana baza JDG i KOMPLETNA konfiguracja (jak w
    `test_uslugi_skrzynka.py`, z `sciezki.biezace`, bo eksport zapisuje
    plik). Używana przez fixture'y i przez proces z limitem czasu."""
    polaczenie = db.polacz(katalog / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    # Zaliczka nosi nazwę wg formy z profilu; bez profilu skrzynka zgłasza brak, a nie termin.
    # Fikstury `cfg` i `conn` budują tę samą bazę, więc profil zakłada się tylko raz.
    if podatki_profil.na_dzien_albo_brak(polaczenie, date(2026, 1, 1)) is None:
        podatki_profil.zapisz(
            polaczenie,
            obowiazuje_od=date(2026, 1, 1),
            status_vat="niezarejestrowany",
            forma_opodatkowania="liniowy",
            czestotliwosc_jpk="miesieczna",
            kod_urzedu_skarbowego="2213",
            nazwa_urzedu="Urząd Skarbowy Testowy",
            adres_urzedu="ul. Testowa 1, 00-001 Warszawa",
        )
    cfg = Konfiguracja(
        katalog_glowny=katalog,
        dane_surowe={
            "sciezki": {"biezace": "20_BIEZACE"},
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
    return cfg, polaczenie


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return _przygotuj(tmp_path)[0]


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = _przygotuj(tmp_path)[1]
    yield polaczenie
    polaczenie.close()


def test_jdg_cztery_miesiace_terminow_dokladnie_bez_powtorek(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> None:
    """Liczby z komentarza przy `_OCZEKIWANE_DATY`: 10 terminów, 8 z
    datą ustawową 20., 2 z 31., 1 spis, 1 koniec wyjątku offline24
    (KSeF); nic poza okresem, bez powtórek `(data_ustawowa, opis)`,
    baza nietykalna."""
    przed = conn.total_changes
    terminy = uslugi_kalendarz.terminy_w_okresie(cfg, conn, _OD, _DO)
    assert conn.total_changes == przed

    assert [(t.data, t.data_ustawowa) for t in terminy] == _OCZEKIWANE_DATY
    opisy = [t.opis for t in terminy]
    # Każdy miesiąc: DRA i zaliczka (ta sama data, porządek alfabetyczny
    # opisu); na końcu (po dacie i opisie) koniec wyjątku KSeF
    # i spis z natury. Reguły JPK nie ma: config mówi „niezarejestrowany”,
    # więc VAT nie dotyczy.
    assert opisy[:2] == [
        terminarz_model.REGULA_DRA[1],
        "Zaliczka PIT-36L za poprzedni miesiąc",
    ]
    assert opisy[2:8] == opisy[:2] * 3
    assert opisy[8].startswith("Koniec wyjątku faktur poza KSeF")
    assert opisy[9].startswith("Spis z natury")
    assert sum(1 for t in terminy if t.data_ustawowa.day == 20) == 8
    assert sum(1 for t in terminy if t.opis == terminarz_model.REGULA_JPK_VAT[1]) == 0
    assert all(_OD <= t.data <= _DO for t in terminy)
    assert len({(t.data_ustawowa, t.opis) for t in terminy}) == len(terminy) == 10
    assert [t.data for t in terminy] == sorted(t.data for t in terminy)


def test_petla_konczy_prace_gdy_termin_jest_najblizszy_w_dniu_swojej_daty(
    tmp_path: Path,
) -> None:
    """Bez `+ 1 dzień` pętla staje w miejscu na 21.09: DRA i zaliczka
    mają datę równą dniowi próbkowania i w tym dniu nadal są
    „nieminione”, więc ten sam terminarz wraca w nieskończoność. Proces
    z limitem czasu jest jedynym dowodem, że funkcja wraca."""
    kod = textwrap.dedent(
        """
        import sys
        from datetime import date
        from pathlib import Path
        from eliczydlo.uslugi import kalendarz
        from tests.test_uslugi_kalendarz import _przygotuj
        cfg, conn = _przygotuj(Path(sys.argv[1]))
        terminy = kalendarz.terminy_w_okresie(cfg, conn, date(2026, 9, 21), date(2026, 12, 31))
        print(len(terminy))
        """
    )
    wynik = subprocess.run(
        [sys.executable, "-c", kod, str(tmp_path)],
        env={**os.environ, "PYTHONPATH": str(SRC)},
        check=False,
        timeout=120,
        capture_output=True,
        text=True,
    )
    assert wynik.returncode == 0, wynik.stderr
    assert wynik.stdout.strip() == "10"


def test_kazdy_termin_skrzynki_z_okresu_jest_w_wyniku(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> None:
    """Ten sam wynik co Skrzynka w każdym dniu okresu: kalendarz liczy
    okres raz, od `_OD`, a dla każdego dnia X z okresu każdy termin
    `terminy_podmiotu(cfg, conn, X)` o `data <= _DO` ma być w wyniku.

    Poprzednia wersja brała jeden dzień startu X i liczyła okres od X.
    Pierwsze wywołanie pętli to dokładnie `terminy_podmiotu(X)`, więc po
    usunięciu pętli próbkującej test nadal przechodził. Termin widoczny
    dopiero w grudniu (31.12.2026, koniec wyjątku faktur poza KSeF,
    `_terminy_zmian_ksef`) musi wejść do wyniku liczonego od 1.09, a to
    wymaga próbki z grudnia."""
    wynik = uslugi_kalendarz.terminy_w_okresie(cfg, conn, _OD, _DO)
    assert wynik
    assert all(_OD <= t.data <= _DO for t in wynik)
    dzien = _OD
    while dzien <= _DO:
        for termin in uslugi_skrzynka.terminy_podmiotu(cfg, conn, dzien):
            if termin.data <= _DO:
                assert termin in wynik, (dzien.isoformat(), termin)
        dzien += timedelta(days=1)


def test_zapisz_kalendarz_zapisuje_plik_i_liczy_skrot_z_jego_bajtow(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> None:
    wynik = uslugi_kalendarz.zapisz_kalendarz(
        cfg,
        conn,
        "2026-09-01",
        "2026-12-31",
        kontekst=kontekst_testowy(),
        wytworzone=_WYTWORZONE,
    )
    assert wynik.od == _OD and wynik.do == _DO
    assert wynik.sciezka == uslugi_kalendarz.sciezka_pliku(cfg, _OD, _DO)
    assert wynik.sciezka == (
        cfg.sciezka("biezace") / "2026" / "kalendarz" / "terminy-2026-09-01_2026-12-31.ics"
    )
    bajty = wynik.sciezka.read_bytes()
    assert bajty.startswith(b"BEGIN:VCALENDAR\r\n")
    assert hashlib.sha256(bajty).hexdigest() == wynik.sha256
    assert bajty.count(b"BEGIN:VEVENT\r\n") == wynik.liczba_wydarzen == 10
    assert len(wynik.uids) == len(set(wynik.uids)) == 10
    assert all(uid.endswith("@eliczydlo.pl") for uid in wynik.uids)
    # Jawny moment wytworzenia trafia do DTSTAMP, nie zegar z wnętrza.
    assert b"DTSTAMP:20261206T080000Z" in bajty
    assert not wynik.sciezka.with_name(wynik.sciezka.name + ".tmp").exists()


def test_zapisz_kalendarz_odmawia_bez_pliku(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> None:
    katalog_eksportu = cfg.sciezka("biezace")
    with pytest.raises(ValueError, match="późniejszy") as blad:
        uslugi_kalendarz.zapisz_kalendarz(
            cfg, conn, "2026-12-31", "2026-09-01", kontekst=kontekst_testowy()
        )
    assert "2026-12-31" in str(blad.value) and "2026-09-01" in str(blad.value)
    assert not katalog_eksportu.exists()

    with pytest.raises(ValueError, match="RRRR-MM-DD") as zly:
        uslugi_kalendarz.zapisz_kalendarz(
            cfg, conn, "2026-13-01", "2026-12-31", kontekst=kontekst_testowy()
        )
    assert "'2026-13-01'" in str(zly.value)
    assert not katalog_eksportu.exists()


def test_spolka_bez_rejestracji_vat_nie_ma_jpk_ni_dra_ni_pit36l(tmp_path: Path) -> None:
    """Spółka założona procedurą startu (jak w
    `test_uslugi_skrzynka_spolka.py`): bez okresu obrotowego i bez
    kartoteki CIT. Szablon startu zostawia status VAT pusty (do uzupełnienia,
    `uslugi.inicjacja`), więc test ustawia w configu „niezarejestrowany”: dopiero
    wtedy VAT nie dotyczy i reguły JPK nie ma. Pusty status to nieznany
    obowiązek, a program go nie zgaduje (zamiast terminu JPK jest brak z powodem, `uslugi.skrzynka._brak_jpk_vat`). DRA i PIT-36L spółka nie ma z natury.
    Reguła KSeF z 31.12 (`_terminy_zmian_ksef`) jest uwiązana na grudzień,
    więc pętla musi próbkować każdy miesiąc okresu, żeby ją zobaczyć.

    Jedyny termin okresu to koniec wyjątku faktur poza KSeF, 31.12.2026
    (art. 145m ustawy o VAT). Termin 1.01.2027 leży poza okresem. Wcześniej
    pętla kończyła się na pierwszej, pustej próbce (1.09) i plik był pusty,
    choć termin ustawowy istnieje (R034#2)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    plik.write_text(
        plik.read_text(encoding="utf-8").replace('status_vat = ""', 'status_vat = "niezarejestrowany"', 1),
        encoding="utf-8",
    )
    cfg = core_config.wczytaj(sciezka_config=plik)
    assert cfg.rodzaj_ksiegi == "ksiegi_handlowe"
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        terminy = uslugi_kalendarz.terminy_w_okresie(cfg, conn, _OD, _DO)
    finally:
        conn.close()
    # Jedna pozycja: 31.12.2026, nieprzesuwalna data ustawowa (art. 145m, koniec wyjątku).
    assert [(t.data, t.data_ustawowa) for t in terminy] == [(date(2026, 12, 31), date(2026, 12, 31))]
    assert "art. 145m" in terminy[0].opis


def test_spolka_bez_statusu_vat_nie_dostaje_jpk_w_kalendarzu(tmp_path: Path) -> None:
    """Pusty status VAT w configu bez profilu: kalendarz dostaje ten sam zestaw co Skrzynka, czyli bez
    zgadniętego JPK_V7. W okresie 2026-09..2026-12 zostaje tylko koniec wyjątku KSeF (zob. test wyżej)."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie podmiotu", nip=NIP_TESTOWY_SPOLKA),
        nip=NIP_TESTOWY_SPOLKA,
        nazwa="Testowa spółka",
        data_rozpoczecia=date(2026, 1, 1),
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        terminy = uslugi_kalendarz.terminy_w_okresie(cfg, conn, _OD, _DO)
    finally:
        conn.close()
    assert not any("JPK_V7" in t.opis for t in terminy), [t.opis for t in terminy]


# --- terminy z zapisów: VAT-UE, VIU-DO i raty decyzji (Skrzynka pokazuje je jako pozycje) ---


@pytest.fixture
def cfg_zapisow(tmp_path: Path):
    """JDG z NIP-em, na który `test_vat_ue` wystawia faktury sprzedaży (zapis w `_zapisz_config`)."""
    cfg = core_config.wczytaj(sciezka_config=_zapisz_config(tmp_path))
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    yield cfg, conn
    conn.close()


def _wydarzenia(bajty: bytes) -> list[str]:
    """Bloki VEVENT pliku po rozwinięciu linii złamanych w 75 oktetach (RFC 5545 par. 3.1)."""
    tekst = bajty.decode("utf-8").replace("\r\n ", "")
    return tekst.split("BEGIN:VEVENT\r\n")[1:]


def test_plik_ma_vat_ue_za_wrzesien_z_terminem_po_dniu_wolnym(cfg_zapisow) -> None:
    """Faktury WDT z września 2026 (`_zestaw_wrzesniowy`) dają obowiązek VAT-UE za 2026-09.
    Termin ustawowy 25.10.2026 to niedziela, więc przypada na poniedziałek 26.10.2026
    (art. 12 § 5 OP). Plik ma to wydarzenie z dniem 26.10 i datą ustawową 25.10."""
    cfg, conn = cfg_zapisow
    _zestaw_wrzesniowy(conn)
    wynik = uslugi_kalendarz.zapisz_kalendarz(
        cfg, conn, "2026-10-01", "2026-12-31", kontekst=kontekst_testowy(), wytworzone=_WYTWORZONE
    )
    vat = [w for w in _wydarzenia(wynik.sciezka.read_bytes()) if "VAT-UE za 2026-09" in w]
    assert len(vat) == 1
    assert ":20261026T" in vat[0]
    assert "Data ustawowa 2026-10-25" in vat[0]


def test_plik_ma_viu_do_za_trzeci_kwartal_od_zgloszenia_oss(cfg_zapisow) -> None:
    """Rejestracja OSS od 1.01.2026: kwartały 1-3 są zakończone przed 1.10.2026, a bez złożenia
    obowiązek VIU-DO trwa. Termin 3. kwartału to 31.10.2026 (sobota) i nie przesuwa się
    (art. 130c ust. 3 ustawy o VAT). Kwartały 1 i 2 mają terminy przed okresem: 30.04 i 31.07."""
    cfg, conn = cfg_zapisow
    uslugi_oss.zarejestruj(conn, kontekst=kontekst_testowy(), data_rejestracji=date(2026, 1, 1))
    wynik = uslugi_kalendarz.zapisz_kalendarz(
        cfg, conn, "2026-10-01", "2026-12-31", kontekst=kontekst_testowy(), wytworzone=_WYTWORZONE
    )
    viu = [w for w in _wydarzenia(wynik.sciezka.read_bytes()) if "VIU-DO" in w]
    assert len(viu) == 1
    assert "VIU-DO za 3. kwartał 2026" in viu[0]
    assert ":20261031T" in viu[0]


def test_plik_ma_raty_decyzji_w_dniach_terminu(cfg_zapisow) -> None:
    """Decyzja z dwiema ratami po 2000 zł: 16.11.2026 (poniedziałek) i 15.12.2026 (wtorek).
    Obie daty są dniami roboczymi, więc bez przesunięcia."""
    cfg, conn = cfg_zapisow
    decyzje_organu.dodaj(
        cfg,
        conn,
        kontekst=kontekst_testowy(),
        zobowiazanie="doplata-zeznania",
        okres="2026",
        rodzaj="podatek",
        data_decyzji="2026-09-01",
        doreczono=None,
        kwota="4000",
        raty=[("2026-11-16", "2000"), ("2026-12-15", "2000")],
    )
    wynik = uslugi_kalendarz.zapisz_kalendarz(
        cfg, conn, "2026-10-01", "2026-12-31", kontekst=kontekst_testowy(), wytworzone=_WYTWORZONE
    )
    raty = [w for w in _wydarzenia(wynik.sciezka.read_bytes()) if "Rata " in w]
    assert len(raty) == 2
    assert any("Rata 1 z 2" in w and ":20261116T" in w for w in raty)
    assert any("Rata 2 z 2" in w and ":20261215T" in w for w in raty)


def test_eksport_roku_nie_ma_zdublowanych_uid(cfg_zapisow) -> None:
    """Pełny rok terminow z eksportu: każdy wpis ma swój UID. Dwa terminy o tej samej dacie ustawowej i tej samej
    pierwszej linii opisu zlewałyby się w jeden wpis, więc test pilnuje realnego zestawu za 2026 r."""
    cfg, conn = cfg_zapisow
    _zestaw_wrzesniowy(conn)
    uslugi_oss.zarejestruj(conn, kontekst=kontekst_testowy(), data_rejestracji=date(2026, 1, 1))
    wynik = uslugi_kalendarz.zapisz_kalendarz(
        cfg, conn, "2026-01-01", "2026-12-31", kontekst=kontekst_testowy(), wytworzone=_WYTWORZONE
    )
    uidy = [
        linia.split(":", 1)[1]
        for wydarzenie in _wydarzenia(wynik.sciezka.read_bytes())
        for linia in wydarzenie.split("\r\n")
        if linia.startswith("UID:")
    ]
    assert len(uidy) >= 2
    assert len(set(uidy)) == len(uidy)


def test_pit4_z_pozycja_bez_rodzaju_ma_uid_terminu_bez_komunikatu(monkeypatch) -> None:
    """Termin PIT-4 za miesiąc z pozycją bez rodzaju dostaje komunikat po nowej linii. Gdy pozycja dostanie rodzaj,
    kolejny eksport ma zaktualizować ten sam wpis, a nie dodać drugiego, więc UID nie zależy od komunikatu."""
    monkeypatch.setattr(uslugi_skrzynka.place_lista, "zaliczki_pit4_po_miesiacu_wyplaty", lambda conn: {})
    monkeypatch.setattr(uslugi_skrzynka.place_lista, "okresy_bez_rodzaju", lambda conn: {"2026-12": (1,)})
    monkeypatch.setattr(
        uslugi_skrzynka.place_lista, "komunikat_bez_rodzaju", lambda okres, pozycje: "Podaj rodzaj umowy."
    )
    ((data, opis),) = uslugi_skrzynka._terminy_pit4(None)
    bazowy = terminarz_model.termin_pit4("2026-12")
    assert "Podaj rodzaj umowy." in opis
    assert terminarz_ics.uid_dla(replace(bazowy, opis=opis)) == terminarz_ics.uid_dla(bazowy)
    assert data == bazowy.data_ustawowa


def test_opis_wyniku_ma_okres_liczbe_sciezke_i_skrot() -> None:
    wynik = uslugi_kalendarz.KalendarzIcs(
        od=_OD,
        do=_DO,
        sciezka=Path("20_BIEZACE") / "2026" / "kalendarz" / "terminy-2026-09-01_2026-12-31.ics",
        sha256="abc123",
        liczba_wydarzen=13,
        uids=("termin-2026-09-20-9f8e7d6c5b4a3921@eliczydlo.pl",),
    )
    opis = uslugi_kalendarz.opis_wyniku(wynik)
    assert "2026-09-01 do 2026-12-31" in opis
    assert "13 wydarzeń" in opis
    assert str(wynik.sciezka) in opis
    assert "SHA-256: abc123" in opis
    assert "niczego nie wysyła" in opis
    assert not opis.endswith("\n")
    assert not opis.endswith("\n")


@pytest.fixture
def spolka_zalegla_2026(tmp_path: Path):
    """Spółka z zamkniętym 2026 bez złożeń CIT-8 i sprawozdania: od 1.04.2027 oba terminy są zaległe."""
    yield from _spolka_po_pierwszym_roku(tmp_path, "kalendarz-zalegla", "maly")


def test_eksport_2027_bez_po_terminie_i_bez_dubli(spolka_zalegla_2026) -> None:
    """Eksport za cały 2027 r. nie wpisuje pozycji „Po terminie” (kalendarz liczy zestaw z dnia próbki bez
    zaległych), a każdy termin występuje raz. CIT-8 za 2026 z terminem 31.03.2027 wchodzi jako zwykły termin,
    bo w tym dniu jeszcze nie minął.

    To strażnik regresji: stary kod nie ma pozycji „Po terminie”, więc test przechodzi także na nim."""
    podmiot = spolka_zalegla_2026
    wynik = uslugi_kalendarz.terminy_w_okresie(podmiot.cfg, podmiot.conn, date(2027, 1, 1), date(2027, 12, 31))

    assert not [t for t in wynik if t.opis.startswith("Po terminie")]
    assert len({(t.data_ustawowa, t.opis) for t in wynik}) == len(wynik)
    assert [t for t in wynik if t.data == date(2027, 3, 31) and t.opis.startswith("CIT-8 za okres obrotowy „2026”")]