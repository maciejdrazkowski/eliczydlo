"""Straż w czasie wykonania: żaden zapis nie wymyka się transakcji.

Reguła 1 w `test_architektura.py` jest statyczna — czyta drzewo składni
i widzi wywołania, które da się rozwiązać z importów. Nie zobaczy zapisu
zrobionego surowym SQL-em ani wywołania przez zmienną. Ten moduł domyka
tę lukę z drugiej strony: podstawia połączenie, które przy KAŻDYM
`INSERT`/`UPDATE`/`DELETE` sprawdza, czy jest otwarty blok
`core.transakcja.transakcja`, i przepuszcza przez nie prawdziwe
operacje z warstwy `uslugi/`.

Inwariant, którego pilnuje: po warstwa domenowa nie commituje
sama, więc zapis wykonany poza transakcją zostaje zatwierdzony
natychmiast i osobno (`isolation_level=None`). Taki zapis przeżyłby
wycofanie reszty operacji — czyli dokładnie ten stan pośredni, który 
miał zlikwidować.

Druga część tej samej straży pilnuje, KTO mutuje: każdy zapis musi
mieć na stosie wywołań ramkę z `eliczydlo/uslugi/`. Reguła 1 w
`test_architektura.py` twierdzi to samo statycznie, ale widzi wyłącznie
wywołania dające się rozwiązać z importów — nie zobaczy wywołania przez
zmienną, przez `getattr` ani przez adapter zbudowany w czasie działania.

Wyjęte spod straży są wyłącznie migracje (`core/db.py`) — one budują
schemat, zanim jakakolwiek transakcja domenowa ma prawo istnieć."""

from __future__ import annotations

import inspect
import re
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.transakcja import aktywna, transakcja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import podatki as uslugi_podatki
from tests.conftest import oznacz_podmiot

_MUTUJACY = re.compile(r"^\s*(INSERT|UPDATE|DELETE|REPLACE)\b", re.IGNORECASE)


class ZapisPozaTransakcjaError(AssertionError):
    """Zapis wykonany bez otwartego bloku `transakcja`."""


class MutacjaPozaUslugamiError(AssertionError):
    """Zapis wykonany bez ramki `uslugi/` na stosie wywołań."""


#: Ścieżka pliku warstwy usług, rozpoznawana po dwóch KOLEJNYCH członach
#: — sam człon "uslugi" byłby zbyt luźny (złapałby dowolny katalog o tej
#: nazwie), a ścieżka bezwzględna byłaby związana z tym repozytorium.
_CZLONY_USLUG = ("eliczydlo", "uslugi")


def _wolane_z_uslug() -> bool:
    """Czy gdziekolwiek na stosie stoi ramka z `eliczydlo/uslugi/`.

    Sprawdzana jest OBECNOŚĆ ramki, nie jej bezpośredniość: warstwa
    usług woła moduł domenowy, a ten dopiero wykonuje SQL — wymaganie
    ramki bezpośredniej zabroniłoby dokładnie tego, co jest poprawne.
    """
    for ramka in inspect.stack():
        czlony = Path(ramka.filename).parts
        for i in range(len(czlony) - 1):
            if czlony[i : i + 2] == _CZLONY_USLUG:
                return True
    return False


class _PolaczenieStraz(sqlite3.Connection):
    """Połączenie, które nie pozwala zapisać niczego poza transakcją.

    `migracje_wolno` jest podnoszone na czas `db.migruj` — schemat
    powstaje, zanim istnieje jakakolwiek transakcja domenowa."""

    migracje_wolno = False

    def execute(self, sql, *args, **kwargs):  # type: ignore[override]
        self._sprawdz(sql)
        return super().execute(sql, *args, **kwargs)

    def executemany(self, sql, *args, **kwargs):  # type: ignore[override]
        self._sprawdz(sql)
        return super().executemany(sql, *args, **kwargs)

    def _sprawdz(self, sql: object) -> None:
        if self.migracje_wolno or not isinstance(sql, str):
            return
        if not _MUTUJACY.match(sql):
            return
        if not aktywna(self):
            raise ZapisPozaTransakcjaError(
                "Zapis wykonany poza blokiem `core.transakcja.transakcja()`:\n"
                f"    {sql.strip().splitlines()[0]}\n"
                "Bez transakcji ten zapis zatwierdza się natychmiast i osobno, "
                "więc przeżyje wycofanie reszty operacji."
            )
        if not _wolane_z_uslug():
            raise MutacjaPozaUslugamiError(
                "Zapis bez ramki `eliczydlo/uslugi/` na stosie:\n"
                f"    {sql.strip().splitlines()[0]}\n"
                "Operację biznesową składa warstwa usług — zapis wykonany "
                "z pominięciem jej trafia do bazy bez reszty operacji, "
                "która miała mu towarzyszyć."
            )


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = sqlite3.connect(
        tmp_path / "straz.db", factory=_PolaczenieStraz, isolation_level=None
    )
    polaczenie.execute("PRAGMA foreign_keys = ON")
    polaczenie.execute("PRAGMA busy_timeout = 5000")
    polaczenie.migracje_wolno = True
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    polaczenie.migracje_wolno = False
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nip": "1122003017", "nazwa": "Testowa", "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"biezace": "biezace", "eksport": "eksport"},
        },
    )


def test_straz_lapie_zapis_poza_transakcja(conn):
    """Najpierw dowód, że straż w ogóle działa — bez tego wszystkie
    testy niżej przechodziłyby także na zepsutym kodzie."""
    conn.migracje_wolno = True
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.migracje_wolno = False

    with pytest.raises(ZapisPozaTransakcjaError, match="poza blokiem"):
        conn.execute("INSERT INTO t VALUES (1)")


def test_straz_lapie_mutacje_z_pominieciem_uslug(cfg, conn):
    """Drugi dowód działania straży: poprawna transakcja, poprawny
    moduł domenowy — i mimo to odmowa, bo nikt z `uslugi/` tego nie
    zlecił.

    To jest właśnie obejście, którego reguła statyczna może nie
    zobaczyć: wywołanie przez zmienną zamiast przez zaimportowaną
    nazwę."""
    zaksieguj = getattr(kpir_model, "zapisz_remanent_poczatkowy")
    with pytest.raises(MutacjaPozaUslugamiError, match="uslugi"):
        with transakcja(conn):
            zaksieguj(
                conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
            )


def test_remanent_poczatkowy_nie_wymyka_sie_transakcji(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )


def test_zaksiegowanie_przychodu_nie_wymyka_sie_transakcji(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa",
        kwota_netto=Decimal("1000.00"),
        nip_pracodawcow=[],
        nr_dowodu="FV 1/TEST",
        kontekst=kontekst,
    )


def test_srodek_trwaly_i_odpis_nie_wymykaja_sie_transakcji(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    wynik = uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
        cfg,
        conn,
        nazwa="Laptop",
        kst="487",
        data_przyjecia=date(2026, 8, 1),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.30"),
        kontekst=kontekst,
    )
    # Środek przyjęty 2026-08-01 ma pierwszą ratę za WRZESIEŃ — art. 22h
    # ust. 1 pkt 1 ustawy o PIT liczy od miesiąca następującego po
    # wprowadzeniu do ewidencji.
    uslugi_kpir.zaksieguj_odpis_i_eksportuj(
        cfg, conn, wynik.srodek_trwaly_id, "2026-09", kontekst=kontekst
    )


def test_zamkniecie_miesiaca_nie_wymyka_sie_transakcji(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    uslugi_kpir.zamknij_miesiac_i_eksportuj(cfg, conn, "2026-07", kontekst=kontekst)


def test_wplaty_nie_wymykaja_sie_transakcji(cfg, conn, kontekst):
    id_wplaty = uslugi_podatki.zapisz_wplate(
        cfg,
        conn,
        rodzaj="skladka_zdrowotna",
        data_tekst="2026-08-20",
        okres="2026-07",
        kwota_tekst="432,54",
        kontekst=kontekst,
    )
    uslugi_podatki.usun_wplate(cfg, conn, id_wplaty, kontekst=kontekst)


def test_zbycie_skladnika_nie_wymyka_sie_transakcji(cfg, conn, kontekst):
    uslugi_kpir.zapisz_remanent_i_eksportuj(
        cfg, conn, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0"), kontekst=kontekst
    )
    wynik = uslugi_kpir.przyjmij_srodek_trwaly_i_eksportuj(
        cfg,
        conn,
        nazwa="Laptop",
        kst="487",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("6000"),
        stawka_amortyzacji_roczna=Decimal("0.30"),
        kontekst=kontekst,
    )
    uslugi_kpir.zaksieguj_odpis_i_eksportuj(
        cfg, conn, wynik.srodek_trwaly_id, "2026-08", kontekst=kontekst
    )
    # Zbycie zapisuje naraz w trzech tabelach: `kpir_wpis`,
    # `wylaczenie_ze_skladki` i `srodek_trwaly`. Rozdzielenie ich na
    # osobne transakcje dawałoby stan, w którym składnik jest zbyty, a
    # kwota kosztu nie weszła do księgi — albo odwrotnie.
    wynik_zbycia = uslugi_kpir.zbadz_skladnik_i_eksportuj(
        cfg,
        conn,
        wynik.srodek_trwaly_id,
        kontekst=kontekst,
        data_zbycia=date(2026, 8, 25),
        przyczyna="S",
        dokument="Umowa sprzedaży",
        przychod=Decimal("4000"),
    )
    assert wynik_zbycia.zbycie.wylaczenie_id is not None
