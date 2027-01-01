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
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.kpir import model as kpir_model
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import rozliczenie
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot
from tests.test_uslugi_rozliczenie import zaksiegowana_faktura_zakupu

OKRES = "2026-08"

def _remanent_poczatkowy(conn: sqlite3.Connection) -> None:
    """Remanent początkowy 2026 (pozycja nr 1 księgi): bez niego `zaksieguj_fakture_zakupu` odmawia, a każdy
    scenariusz tego pliku zaczyna się od zaksięgowanych faktur."""
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))


@pytest.fixture
def conn(tmp_path: Path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    _remanent_poczatkowy(polaczenie)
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
        faktura_id = zaksiegowana_faktura_zakupu(
            conn, nr_ksef=f"9999999999-2026080{i}-ABCDEF123456-E{i}", data=data
        )
        kursor = conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                                  data_dokumentu, hash_sha256, sciezka, zrodlo,
                                  encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'FZ/2026/0700', '4444444444', ?, ?, ?,
                    'recznie', 'faktura_zakupu', ?)
            """,
            (data, f"hash-bramka-dup-{i}", f"bramka-dup{i}.pdf", faktura_id),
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


def test_wskazowka_dwoch_zapisow_podaje_nie_duplikat_i_duplikat(conn):
    """Dwa zapisy w księdze: wskazówka wymienia obie decyzje, bo para bez werdyktu zostaje na liście nawet po stornie.
    Różne faktury zamyka `dokumenty nie-duplikat`, ta sama faktura po stornie `dokumenty duplikat`."""
    pierwszy, drugi = _dwa_zaksiegowane_dokumenty(conn)

    (problem,) = [
        p
        for p in rozliczenie.stan_miesiaca(_cfg(), conn, OKRES).problemy
        if p.kod == "duplikat_dokumentu" and p.blokuje_zamkniecie
    ]
    rozwiazanie = problem.rozwiazanie
    assert (
        f"dokumenty nie-duplikat --dokument {pierwszy} --porownany-z {drugi}" in rozwiazanie
        or f"dokumenty nie-duplikat --dokument {drugi} --porownany-z {pierwszy}" in rozwiazanie
    )
    assert "dokumenty duplikat --dokument <id zdjętego> --duplikat-z <id zostawionego>" in rozwiazanie


def _wstaw_dokument(
    conn: sqlite3.Connection, *, nazwa: str, numer: str, nip: str, encja_id: int | None
) -> int:
    """Faktura zakupu z 2026-08-15. `encja_id` ustawione = już w księdze, `None` = leży bez wpisu."""
    kursor = conn.execute(
        """
        INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                              data_dokumentu, hash_sha256, sciezka, zrodlo,
                              encja_typ, encja_id)
        VALUES ('faktura_zakupu', ?, ?, '2026-08-15', ?, ?, 'recznie', ?, ?)
        """,
        (
            numer,
            nip,
            f"hash-{nazwa}",
            nazwa,
            None if encja_id is None else "faktura_zakupu",
            encja_id,
        ),
    )
    conn.commit()
    return int(kursor.lastrowid or 0)


def test_kopia_zaksiegowanej_faktury_nie_blokuje_zamkniecia(conn):
    """C103#7: „To duplikat” na parze (faktura już w księdze, jej kopia z maila bez wpisu) zdejmuje blokadę
    kopii. Przed poprawką bramka zgłasza kopię jako `dokument_niepowiazany` (blokada nieobchodzalna), mimo że
    werdykt `duplikat` już stoi, bo krok 1 nie czytał rozstrzygnięcia. Po poprawce kopia nie ma problemu."""
    # Scena musi mieć prawdziwy wpis w księdze: `encja_id` bez faktury w tabeli nie jest zapisem, więc
    # bramka słusznie uznałaby kopię za koszt bez wpisu.
    faktura_id = zaksiegowana_faktura_zakupu(
        conn, nr_ksef="9999999999-20260807-ABCDEF123456-C1", data="2026-08-15"
    )
    zaksiegowana = _wstaw_dokument(
        conn, nazwa="faktura.xml", numer="FZ/2026/0701", nip="5555555555", encja_id=faktura_id
    )
    kopia = _wstaw_dokument(
        conn, nazwa="faktura.pdf", numer="FZ/2026/0701", nip="5555555555", encja_id=None
    )
    uslugi_dokumenty.oznacz_duplikat(
        conn, zaksiegowana, kopia, kontekst=kontekst_testowy()
    )

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert [] == [p for p in _krok(stan, 1).problemy if p.kod == "dokument_niepowiazany"]


def test_werdykt_miedzy_dwiema_niezaksiegowanymi_kopiami_nie_zdejmuje_blokad(conn):
    """Granica reguły: `duplikat` zdejmuje kopię tylko wobec dokumentu już w księdze. Gdy obie kopie leżą
    bez wpisu, werdykt niczego nie zmienia: obie zgłaszane są jako `dokument_niepowiazany`, czyli 2 blokady."""
    a = _wstaw_dokument(conn, nazwa="a.pdf", numer="FZ/2026/0702", nip="5555555555", encja_id=None)
    b = _wstaw_dokument(conn, nazwa="b.xml", numer="FZ/2026/0702", nip="5555555555", encja_id=None)
    uslugi_dokumenty.oznacz_duplikat(conn, a, b, kontekst=kontekst_testowy())

    stan = rozliczenie.stan_miesiaca(_cfg(), conn, OKRES)

    assert len([p for p in _krok(stan, 1).problemy if p.kod == "dokument_niepowiazany"]) == 2


def _dwie_zaksiegowane_z_kwota(conn: sqlite3.Connection, *, kwota: str) -> tuple[int, int]:
    """Dwie faktury zakupu o jednym numerze i kontrahencie, OBIE już w księdze, z kwotą brutto `kwota`.
    Kwota z dokumentu, nie z wyliczenia: 1000,00 zł netto + 230,00 zł VAT = 1230,00 zł brutto."""
    identyfikatory: list[int] = []
    for i in (1, 2):
        faktura_id = zaksiegowana_faktura_zakupu(
            conn,
            nr_ksef=f"9999999999-2026080{i}-ABCDEF123456-F{i}",
            data="2026-08-15",
            netto=str(Decimal(kwota) - Decimal("230.00")),
        )
        kursor = conn.execute(
            """
            INSERT INTO dokument (rodzaj, numer_dokumentu, kontrahent_nip,
                                  data_dokumentu, kwota_brutto, hash_sha256,
                                  sciezka, zrodlo, encja_typ, encja_id)
            VALUES ('faktura_zakupu', 'FZ/2026/0800', '6666666666', '2026-08-15', ?,
                    ?, ?, 'recznie', 'faktura_zakupu', ?)
            """,
            (kwota, f"hash-podwojny-{i}", f"podwojny{i}.pdf", faktura_id),
        )
        identyfikatory.append(int(kursor.lastrowid or 0))
    conn.commit()
    return identyfikatory[0], identyfikatory[1]


def test_werdykt_duplikat_dwoch_zaksiegowanych_nie_zdejmuje_blokady(conn):
    """R156#1: werdykt `duplikat` nie cofa podwójnego wpisu. Dwie faktury po 1230,00 zł brutto (1000,00 zł
    netto + 230,00 zł VAT), obie już w księdze: koszt jest policzony dwa razy. Przed poprawką
    `nierozstrzygniete_duplikaty_okresu` odfiltrowywało parę przy każdym werdykcie, więc bramka przepuszczała
    miesiąc bez ostrzeżenia. Po poprawce para zostaje, a blokada opisuje podwojony koszt 1230,00 zł."""
    pierwszy, drugi = _dwie_zaksiegowane_z_kwota(conn, kwota="1230.00")
    uslugi_dokumenty.oznacz_duplikat(
        conn, pierwszy, drugi, kontekst=kontekst_testowy()
    )

    with pytest.raises(rozliczenie.RozliczenieError):
        rozliczenie.waliduj_gotowosc_miesiaca(_cfg(), conn, OKRES)
    (problem,) = [
        p
        for p in rozliczenie.stan_miesiaca(_cfg(), conn, OKRES).problemy
        if p.kod == "duplikat_dokumentu"
    ]
    assert problem.blokuje_zamkniecie is True
    assert "koszt jest podwojony (kwota brutto 1230,00 zł)" in problem.opis
    assert "wystornowany" in problem.opis


def test_werdykt_nie_duplikat_dwoch_zaksiegowanych_zdejmuje_blokade(conn):
    """Granica poprawki: `nie_duplikat` nadal zdejmuje parę także wobec dwóch wpisów w księdze (świadome
    odrzucenie fałszywego tropu). Gdyby poprawka zabrała również tę gałąź, miesiąc nie dałby się zamknąć."""
    pierwszy, drugi = _dwie_zaksiegowane_z_kwota(conn, kwota="1230.00")
    uslugi_dokumenty.oznacz_nie_duplikat(
        conn, pierwszy, drugi, kontekst=kontekst_testowy()
    )

    rozliczenie.waliduj_gotowosc_miesiaca(_cfg(), conn, OKRES)
