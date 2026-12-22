"""Test — bramka krok 1 (`uslugi.rozliczenie._problemy_duplikatow`)
czytała `uslugi.dokumenty.mozliwe_duplikaty_okresu` zamiast
`nierozstrzygniete_duplikaty_okresu` — dokładnie ta pomyłka, przed którą
ostrzega docstring tej drugiej funkcji wprost (`uslugi/dokumenty.py`,
`nierozstrzygniete_duplikaty_okresu`: „Ta funkcja, nie `mozliwe_
duplikaty_okresu`, jest tym, co ma czytać bramka zamknięcia miesiąca —
inaczej rozstrzygnięcie nigdy nie zdejmie blokady, którą
miało zdjąć"). Skutek: użytkownik klika „To różne dokumenty"
(`uslugi.dokumenty.oznacz_nie_duplikat`), para znika z listy w
dzienniku, a bramka `stan_miesiaca`/`waliduj_gotowosc_miesiaca` dalej ją
pokazuje jako blokadę — bo `mozliwe_duplikaty_okresu` nie wie nic o
rozstrzygnięciach, zwraca WSZYSTKICH kandydatów zawsze (to jest jej
świadomy, udokumentowany kontrakt — dla ekranu „Kontrola", kafla
„Duplikaty", który celowo chce widzieć też już obejrzane pary).

Zasada (droga, którą program sam wskazuje, nie może donikąd
prowadzić): FUNKCJA ZBUDOWANA POD KONKRETNEGO
ODBIORCĘ WYMAGA TESTU OD STRONY TEGO ODBIORCY, NIE OD STRONY WŁASNEGO
KONTRAKTU. `nierozstrzygniete_duplikaty_okresu` miała komplet testów na
poziomie `uslugi.dokumenty` (`tests/test_uslugi_dokumenty_duplikaty.py`)
i defekt i tak wystąpił, bo żaden z nich nie pytał jedynego miejsca,
które miało jej faktycznie użyć — bramki. Docstring przewidział ten
dokładny błąd co do słowa, zanim się zdarzył, i to nie wystarczyło: opis
nie chroni przed niczym, dopóki nie ma testu na poziomie odbiorcy.

Dwa osobne testy, nie jeden złożony (sklejone w
jeden test, pierwsza asercja przesłania drugą i nie wiadomo, czy druga
w ogóle działa): pierwszy dowodzi, że bramka BLOKUJE nierozstrzygnięty
duplikat — to prawda niezależnie od tego, którą z dwóch funkcji bramka
czyta, więc ten test nie łapie defektu, tylko dokumentuje punkt
wyjścia. Drugi dowodzi, że ROZSTRZYGNIĘCIE FAKTYCZNIE ZDEJMUJE tę
blokadę — to jest dokładnie warunek, którego dotyczy: czerwony przed
poprawką (`mozliwe_duplikaty_okresu` zwraca parę dalej, bo nie wie o
rozstrzygnięciu), zielony po (`nierozstrzygniete_duplikaty_okresu` ją
odfiltrowuje)."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import rozliczenie
from tests.conftest import kontekst_testowy, oznacz_podmiot

OKRES = "2026-08"

@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

def _cfg(data_rozpoczecia: date = date(2026, 1, 1)) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=Path("."),
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Test", "nip": "1111111111", "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": data_rozpoczecia},
            "podatki": {},
            "jpk": {},
        },
    )

def _krok(stan: rozliczenie.StanRozliczenia, numer: int) -> rozliczenie.StanKroku:
    return stan.kroki[numer - 1]

def _dwa_zaksiegowane_dokumenty(
    conn: sqlite3.Connection, *, data: str = "2026-08-15"
) -> tuple[int, int]:
    """Dwa dowody o jednym numerze od jednego kontrahenta, OBA już
    zaksięgowane (`encja_typ` wypełnione) — tak samo jak w
    `tests/test_uslugi_rozliczenie.py::_dwa_zaksiegowane_dokumenty`, bo
    to jest fixture dokładnie tego samego kandydata na duplikat, jakiego
    ten plik testuje na poziomie GATE zamiast poziomu dokumentów.
    Zaksięgowanie jest konieczne: dokument leżący bez wpisu jest osobną,
    nieobchodzalną blokadą (`dokument_niezaksiegowany`) i przykryłby
    miękki sygnał duplikatu, o który w tym pliku chodzi."""
    identyfikatory: list[int] = []
    for i in (1, 2):
        kursor = conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                                  data_dokumentu, hash_sha256, sciezka, zrodlo,
                                  encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'FZ/2026/0700', '4444444444', ?, ?, ?,
                    'recznie', 'faktura_zakupu', ?)
            """,
            (data, f"hash-bramka-dup-{i}", f"bramka-dup{i}.pdf", i),
        )
        identyfikatory.append(int(kursor.lastrowid or 0))
    conn.commit()
    return identyfikatory[0], identyfikatory[1]

def test_bramka_blokuje_nierozstrzygniety_duplikat(conn):
    """Punkt wyjścia, nie dowód: bez żadnego rozstrzygnięcia bramka
    ma pokazać `duplikat_dokumentu` jako blokadę obchodzalną — to samo
    zachowanie sprzed i po poprawce, bo obie funkcje (`mozliwe_
    duplikaty_okresu` i `nierozstrzygniete_duplikaty_okresu`) zwracają tę
    samą nierozstrzygniętą parę."""
    pierwszy, drugi = _dwa_zaksiegowane_dokumenty(conn)

    with pytest.raises(rozliczenie.RozliczenieError) as blad:
        rozliczenie.waliduj_gotowosc_miesiaca(_cfg(), conn, OKRES)
    # Blokady z tego samego zrodla, co bramka (`stan_miesiaca`).
    (problem,) = [
        p
        for p in rozliczenie.stan_miesiaca(_cfg(), conn, OKRES).problemy
        if p.kod == "duplikat_dokumentu" and p.blokuje_zamkniecie
    ]
    assert str(pierwszy) in problem.opis and str(drugi) in problem.opis
    assert problem.blokuje_zamkniecie is True
    assert problem.obchodzalna is True

def test_rozstrzygniecie_pary_faktycznie_zdejmuje_blokade_bramki(conn):
    """To jest: `oznacz_nie_duplikat` (przycisk „To różne dokumenty")
    MUSI zdjąć blokadę, którą sam sygnał wywołał — inaczej
    mechanizm rozstrzygania jest zbudowany, przetestowany na własnym
    poziomie i bezużyteczny dla jedynego odbiorcy, dla którego powstał.

    Przed poprawką: `_problemy_duplikatow` czyta `mozliwe_duplikaty_
    okresu`, która o rozstrzygnięciu nie wie nic z definicji (kontrakt
    dla ekranu „Kontrola" — patrz docstring tej funkcji) — ten test
    kończy się w `pytest.raises`, czyli bramka BLOKUJE MIMO
    rozstrzygnięcia, dokładnie tak jak opisuje.
    Po poprawce: `_problemy_duplikatow` czyta `nierozstrzygniete_
    duplikaty_okresu`, para znika z listy, `waliduj_gotowosc_miesiaca`
    przechodzi cicho."""
    pierwszy, drugi = _dwa_zaksiegowane_dokumenty(conn)

    uslugi_dokumenty.oznacz_nie_duplikat(
        conn, pierwszy, drugi, kontekst=kontekst_testowy()
    )

    rozliczenie.waliduj_gotowosc_miesiaca(_cfg(), conn, OKRES)  # cicho — bez wyjątku
    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)
    assert [] == [p for p in _krok(stan, 1).problemy if p.kod == "duplikat_dokumentu"]
