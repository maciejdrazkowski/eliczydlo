"""Bilans otwarcia i amortyzacja bilansowa z wiersza poleceń.

Testy jadą przez `main(argv)`, czyli tą samą drogą, którą uruchamia
właściciel — i tą samą, którą wypisuje mu lista czynności po założeniu
spółki (`uslugi.inicjacja`). To jest jedyny powód, dla którego te
polecenia w ogóle istnieją: lista czynności właściciela mówi „wprowadź
bilans otwarcia poleceniem X", więc polecenie X musi robić dokładnie to,
co lista obiecuje. Zdanie w liście, które prowadzi do polecenia
ogólnego, dałoby dekret bez oznaczenia rodzaju — czyli bilans otwarcia
zaksięgowany jako obrót okresu.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START = date(2027, 1, 1)
_KONIEC = date(2027, 12, 31)


#: Kroki właściciela po założeniu spółki, w kolejności listy czynności (`uslugi.inicjacja`).
#: Głowa to początek polecenia na liście; argumenty to wartości, którymi test wypełnia
#: miejsca `<...>` z listy.
_KROKI_WLASCICIELA: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "ksiegi okres otworz",
        ("--nazwa", "2027", "--od", _START.isoformat(), "--do", _KONIEC.isoformat()),
    ),
    ("ksiegi osoba ustal", ("--nazwa", "Anna Testowa", "--od", _START.isoformat())),
    ("ksiegi konto zasiej", ("--od", _START.isoformat())),
)


@pytest.fixture
def spolka(tmp_path: Path) -> Path:
    """Spółka założona procedurą startu, z okresem obrotowym, osobą odpowiedzialną i planem
    kont zasianym przez CLI — kroki idą wprost z listy czynności, więc zmiana listy je zmienia."""
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START,
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    pozycje: list[int] = []
    for glowa, _argumenty in _KROKI_WLASCICIELA:
        znalezione = [i for i, czynnosc in enumerate(wynik.czynnosci_wlasciciela) if glowa in czynnosc]
        assert len(znalezione) == 1, f"lista czynności nie wymienia dokładnie jednego kroku: {glowa!r}"
        pozycje.append(znalezione[0])
    assert pozycje == sorted(pozycje), "kroki spółki idą na liście w złej kolejności"
    for glowa, argumenty in _KROKI_WLASCICIELA:
        assert main(["--config", str(plik), *glowa.split(), *argumenty]) == 0, glowa
    return plik


def _srodek(plik: Path) -> int:
    """Składnik majątku przyjęty poleceniem toru podatkowego.

    Ewidencja środków trwałych jest wspólna dla obu form prawnych (jeden
    składnik — jedna kartoteka), a jej dzisiejsze polecenie przyjęcia
    stoi pod `kpir srodek-trwaly przyjmij`. Nazwa polecenia jest dla
    spółki myląca i jest to znane ograniczenie; sama
    ewidencja działa i to ona jest tu potrzebna."""
    assert main([
        "--config", str(plik), "kpir", "srodek-trwaly", "przyjmij",
        "--nazwa", "Serwer", "--kst", "491", "--data", "2027-01-15",
        "--wartosc", "12000.00", "--stawka", "0.20",
    ]) == 0
    conn = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        return int(conn.execute("SELECT id FROM srodek_trwaly").fetchone()[0])
    finally:
        conn.close()


def test_bilans_otwarcia_z_cli(spolka: Path, capsys) -> None:
    """Polecenie z listy czynności użytkownika — dokładnie to, które
    wypisuje `inicjacja` po założeniu spółki."""
    assert main([
        "--config", str(spolka), "ksiegi", "bilans-otwarcia",
        "--okres", "1",
        "--pozycja", "130:Wn:5000,00",
        "--pozycja", "800:Ma:5000,00",
    ]) == 0
    wyjscie = capsys.readouterr().out
    assert "Bilans otwarcia zaksięgowany" in wyjscie
    assert "kolumnie bilansu otwarcia" in wyjscie

    # Zestawienie z CLI pokazuje kapitał w bilansie otwarcia i zero
    # obrotów — czyli to, co polecenie właśnie obiecało.
    assert main(["--config", str(spolka), "ksiegi", "obroty", "--okres", "1"]) == 0
    obroty = capsys.readouterr().out
    assert "Kontrola — obroty okresu: Wn 0,00 / Ma 0,00 — zgadza się" in obroty
    assert "Kontrola — salda: Wn 5000,00 / Ma 5000,00 — zgadza się" in obroty


def test_amortyzacja_stawka_plan_i_ksieguj_z_cli(spolka: Path, capsys) -> None:
    """Pełna ścieżka właściciela: stawka bilansowa → plan → rata w
    księgach. Plan pokazuje OBIE kolumny, także gdy niosą tę samą
    liczbę — bo to jest cała rzecz, o którą chodzi w decyzji."""
    srodek_id = _srodek(spolka)
    capsys.readouterr()

    assert main([
        "--config", str(spolka), "ksiegi", "amortyzacja", "stawka",
        "--srodek", str(srodek_id), "--stawka", "0.20",
    ]) == 0
    assert "polityką rachunkowości" in capsys.readouterr().out

    assert main([
        "--config", str(spolka), "ksiegi", "amortyzacja", "plan",
        "--srodek", str(srodek_id),
    ]) == 0
    plan = capsys.readouterr().out
    assert "bilansowa" in plan and "podatkowa" in plan and "różnica" in plan
    assert "2027-02" in plan

    assert main([
        "--config", str(spolka), "ksiegi", "amortyzacja", "ksieguj",
        "--srodek", str(srodek_id), "--miesiac", "2027-02",
    ]) == 0
    wyjscie = capsys.readouterr().out
    assert "200.00" in wyjscie
    assert "Ma 070" in wyjscie

    assert main(["--config", str(spolka), "ksiegi", "obroty", "--okres", "1"]) == 0
    obroty = capsys.readouterr().out
    assert "070" in obroty and "400" in obroty


def test_odpis_za_przyszly_miesiac_odmawia_przed_zapisem(spolka: Path, capsys, monkeypatch) -> None:
    """Ręcznie: zegar 15.03.2027, więc bieżący miesiąc to 2027-03. Odpis za 2027-12 to miesiąc przyszły. Polecenie
    kończy się kodem 1 z tym zdaniem, a w księgach nie ma ani wiersza odpisu, ani dekretu. Bez tej odmowy odpis
    za grudzień wszedłby do ksiąg już w marcu."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 3, 15))
    srodek_id = _srodek(spolka)
    assert main([
        "--config", str(spolka), "ksiegi", "amortyzacja", "stawka",
        "--srodek", str(srodek_id), "--stawka", "0.20",
    ]) == 0
    capsys.readouterr()

    assert main([
        "--config", str(spolka), "ksiegi", "amortyzacja", "ksieguj",
        "--srodek", str(srodek_id), "--miesiac", "2027-12",
    ]) == 1
    captured = capsys.readouterr()
    assert captured.out.startswith(
        "BŁĄD: Odpis za 2027-12 to miesiąc przyszły (bieżący: 2027-03). Odpis księguje się za miesiąc miniony albo bieżący."
    )

    conn = db.polacz(spolka.parent / "dane" / "eliczydlo.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    finally:
        conn.close()


@pytest.mark.parametrize("miesiac", ["2026-13", "2027/03"])
def test_odpis_z_miesiacem_spoza_rrrr_mm_odmawia_z_powodem_formatu(spolka: Path, capsys, monkeypatch, miesiac: str) -> None:
    """Ręcznie: zegar 15.03.2027. Przy porównaniu napisów `2026-13` wypada przed bieżącym miesiącem, a `2027/03` za nim,
    więc bez sprawdzenia formatu odmowa mówiłaby o miesiącu przyszłym albo wcale. Odmowa ma wskazać format i nic nie zapisać."""
    monkeypatch.setattr(uslugi_ksiegi, "_dzis", lambda: date(2027, 3, 15))
    srodek_id = _srodek(spolka)
    capsys.readouterr()

    assert main([
        "--config", str(spolka), "ksiegi", "amortyzacja", "ksieguj",
        "--srodek", str(srodek_id), "--miesiac", miesiac,
    ]) == 1
    captured = capsys.readouterr()
    assert captured.out == f"BŁĄD: Miesiąc {miesiac!r} w formacie RRRR-MM, np. 2027-01.\n"

    conn = db.polacz(spolka.parent / "dane" / "eliczydlo.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    finally:
        conn.close()


def test_odpis_bez_stawki_bilansowej_zatrzymuje_polecenie(spolka: Path, capsys) -> None:
    """Skrypt księgujący odpisy co miesiąc musi się o brak stawki
    ZATRZYMAĆ, a nie policzyć go za sukces.

    Odmowa wychodzi jako `BŁĄD:` z kodem 1, bez śladu stosu, tak jak
    odmowy pozostałych poleceń. Test pilnuje też, że odpisu NIE MA w księgach."""
    srodek_id = _srodek(spolka)
    capsys.readouterr()
    assert main([
        "--config", str(spolka), "ksiegi", "amortyzacja", "ksieguj",
        "--srodek", str(srodek_id), "--miesiac", "2027-02",
    ]) == 1
    captured = capsys.readouterr()
    assert captured.out.startswith("BŁĄD: ")
    assert "Traceback" not in captured.out

    conn = db.polacz(spolka.parent / "dane" / "eliczydlo.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM odpis_amortyzacyjny").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 0
    finally:
        conn.close()


def test_stawka_bez_umorzenia_z_cli_zostawia_zapisane_umorzenie(spolka: Path, capsys) -> None:
    """Zmiana stawki bez `--umorzenie-poczatkowe` nie rusza umorzenia sprzed ksiąg, które już stoi w składniku.
    Ręcznie: 2400,00 zł zapisane wcześniej zostaje, a stawka 0,25 się zapisuje. Brak flagi to brak informacji, nie zero."""
    srodek_id = _srodek(spolka)
    conn = db.polacz(spolka.parent / "dane" / "eliczydlo.db")
    try:
        conn.execute(
            "UPDATE srodek_trwaly SET umorzenie_bilansowe_poczatkowe = '2400.00' WHERE id = ?", (srodek_id,)
        )
        conn.commit()
    finally:
        conn.close()
    capsys.readouterr()

    assert main([
        "--config", str(spolka), "ksiegi", "amortyzacja", "stawka",
        "--srodek", str(srodek_id), "--stawka", "0.25",
    ]) == 0

    conn = db.polacz(spolka.parent / "dane" / "eliczydlo.db")
    try:
        wiersz = conn.execute(
            "SELECT stawka_amortyzacji_bilansowa, umorzenie_bilansowe_poczatkowe FROM srodek_trwaly WHERE id = ?",
            (srodek_id,),
        ).fetchone()
        assert tuple(wiersz) == ("0.25", "2400.00")
    finally:
        conn.close()
