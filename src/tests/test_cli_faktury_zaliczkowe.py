"""Faktury zaliczkowe przez wiersz polecenia na spółce z o.o.

`faktury zaliczka` i `faktury rozliczenie` idą tą samą drogą co okno i strona (adapter
`klienci.polecenia.wystaw_zaliczke_lub_rozliczenie`). Odmowy KPiR dla spółki już nie ma;
dekret ZAL i ROZ sprawdzają `tests/test_zaliczki_spolka.py`. Tutaj zostaje to, że rozliczenie
z nieistniejącą zaliczką nie rezerwuje numeru."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.test_cli_faktury_wystaw_spolka import spolka  # noqa: F401  (fixture spółki)
from tests.test_cli_faktury_offline24 import jdg  # noqa: F401  (fixture JDG na KPiR)

_WSPOLNE = (
    "--rok", "2027",
    "--data", "2027-03-10",
    "--miejsce", "Warszawa",
    "--sprzedawca-adres-l1", "ul. Testowa 1",
    "--sprzedawca-adres-l2", "00-001 Testowo",
    "--nip", "1111111111",
    "--nazwa", "Nabywca Testowy",
    "--adres-l1", "ul. Nabywcy 5",
    "--adres-l2", "00-002 Testowo",
    "--pozycja", "Projekt:1:szt:3000.00:23",
    "--jst", "nie", "--gv", "nie",
    "--tryb-vat", "vat",
)


def _ile(plik: Path, tabela: str) -> int:
    conn = db.polacz(plik.parent / "dane" / "eliczydlo.db")
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0])
    finally:
        conn.close()


def test_rozliczenie_na_spolce_nie_rezerwuje_numeru(spolka, capsys):
    kod = main(["--config", str(spolka), "faktury", "rozliczenie", *_WSPOLNE, "--zaliczka", "ZAL/2027/1"])
    assert kod == 1
    assert "Nie ma faktury zaliczkowej ZAL/2027/1" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 0


def test_zaliczka_bez_daty_otrzymania_odmawia_przed_numerem(spolka, capsys):
    """Data otrzymania zapłaty to P_6 zaliczki i nie ma wartości zastępczej: bez niej argparse odmawia."""
    with pytest.raises(SystemExit) as blad:
        main(["--config", str(spolka), "faktury", "zaliczka", *_WSPOLNE, "--kwota-zaplaty", "1230.00", "--stawka", "23"])
    assert blad.value.code == 2
    assert "--data-otrzymania" in capsys.readouterr().err
    assert _ile(spolka, "faktura_sprzedazy") == 0


def test_zaliczka_z_kwota_zero_odmawia_bez_sladu_stosu(spolka, capsys):
    """Nowa zaliczka z kwotą 0,00 to odmowa `BŁĄD:` przed numerem: zero niesie tylko korekta KOR_ZAL. Przed
    poprawką `DaneFaktury` rzucał ValueError dopiero przy budowie treści, czyli jako ślad stosu."""
    kod = main([
        "--config", str(spolka), "faktury", "zaliczka", *_WSPOLNE,
        "--kwota-zaplaty", "0", "--stawka", "23", "--data-otrzymania", "2027-03-10",
    ])
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD:" in wyjscie
    assert "musi być dodatnia" in wyjscie
    assert _ile(spolka, "faktura_sprzedazy") == 0


def test_zaliczka_offline_z_awaria_przekazuje_przypadek_do_uslugi(spolka, monkeypatch):
    """`--tryb offline --awaria komunikat` nie może zostać zwykłym offline24: przy komunikacie o awarii
    faktury nie przesyła się do KSeF (art. 106nha pkt 2). Test sprawdza przekazanie przypadek do usługi:
    szpieg zapisuje argumenty i kończy wołanie wyjątkiem, bo do zapisu tu nie dochodzi."""
    from eliczydlo.klienci import polecenia as klienci_polecenia

    wolania: list[dict] = []

    def szpieg(*_args, **kwargs):
        wolania.append(kwargs)
        raise RuntimeError("szpieg")

    monkeypatch.setattr(klienci_polecenia, "wystaw_zaliczke_lub_rozliczenie", szpieg)
    with pytest.raises(RuntimeError, match="szpieg"):
        main([
            "--config", str(spolka), "faktury", "zaliczka", *_WSPOLNE,
            "--kwota-zaplaty", "1230.00", "--stawka", "23", "--data-otrzymania", "2027-03-10",
            "--tryb", "offline", "--awaria", "komunikat",
        ])
    assert len(wolania) == 1
    assert wolania[0]["tryb"] == "offline"
    assert wolania[0]["offline_przypadek"] == "komunikat"


@pytest.mark.parametrize("flaga, oczekiwane", [([], False), (["--potwierdz-9a"], True)], ids=["bez-flagi", "z-flaga"])
def test_zaliczka_przekazuje_potwierdzenie_9a_do_adaptera(spolka, monkeypatch, flaga, oczekiwane):
    """Art. 9a ust. 3 PIT: `--potwierdz-9a` idzie do adaptera jako `potwierdzono_9a=True`, bez flagi jako False.
    Szpieg kończy wołanie wyjątkiem, bo do zapisu w tym teście nie dochodzi."""
    from eliczydlo.klienci import polecenia as klienci_polecenia

    wolania: list[dict] = []

    def szpieg(*_args, **kwargs):
        wolania.append(kwargs)
        raise RuntimeError("szpieg")

    monkeypatch.setattr(klienci_polecenia, "wystaw_zaliczke_lub_rozliczenie", szpieg)
    with pytest.raises(RuntimeError, match="szpieg"):
        main([
            "--config", str(spolka), "faktury", "zaliczka", *_WSPOLNE,
            "--kwota-zaplaty", "1230.00", "--stawka", "23", "--data-otrzymania", "2027-03-10",
            *flaga,
        ])
    assert wolania[0]["potwierdzono_9a"] is oczekiwane


def test_zaliczka_z_potwierdzeniem_9a_na_spolce_odmawia_przed_numerem(spolka, capsys):
    """Potwierdzenie art. 9a dotyczy JDG. Spółka dostaje odmowę z adaptera, zanim powstanie numer faktury."""
    kod = main([
        "--config", str(spolka), "faktury", "zaliczka", *_WSPOLNE,
        "--kwota-zaplaty", "1230.00", "--stawka", "23", "--data-otrzymania", "2027-03-10",
        "--forma-zaplaty", "rachunek", "--potwierdz-9a",
    ])
    assert kod == 1
    assert "Potwierdzenie art. 9a ust. 3 ustawy o PIT dotyczy JDG" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 0


def test_rozliczenie_okresowe_bez_data_sprzedazy_odmawia_przed_numerem(spolka, capsys):
    """Usługa okresowa na ROZ bez jawnej --data-sprzedazy to odmowa przed numerem: koniec okresu (art. 14 ust. 1e
    PIT) nie jest data wystawienia, a program nie zgaduje jej. Bez poprawki argparse nie zna flagi (kod 2)."""
    kod = main(["--config", str(spolka), "faktury", "rozliczenie", *_WSPOLNE, "--zaliczka", "ZAL/2027/1", "--usluga-okresowa"])
    assert kod == 1
    assert "jawnej --data-sprzedazy" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 0


@pytest.mark.parametrize("termin", [[], ["--termin", "2027-04-10"]])
def test_zaliczka_z_usluga_art19a_odmawia_przed_numerem(spolka, capsys, termin):
    """ZAL ze znacznikiem art. 19a ust. 5 pkt 4 to odmowa z wyjaśnieniem (art. 19a ust. 8 pkt 2), także z terminem.
    Bez poprawki z terminem odmawiał warunek „Faktura ZAL nie ma terminu płatności” (`wystaw_zaliczke_lub_rozliczenie`),
    bez wyjaśnienia o art. 19a. Bez terminu odmawiało przygotowanie danych: `DaneFaktury` wymaga terminu dla art. 19a."""
    kod = main([
        "--config", str(spolka), "faktury", "zaliczka", *_WSPOLNE,
        "--kwota-zaplaty", "123.00", "--stawka", "23", "--data-otrzymania", "2027-03-10",
        "--usluga-art19a-5pkt4", *termin,
    ])
    assert kod == 1
    assert "art. 19a ust. 8 pkt 2" in capsys.readouterr().out
    assert _ile(spolka, "faktura_sprzedazy") == 0


_JDG_WSPOLNE = (
    "--jst", "nie", "--gv", "nie",
    "--nip", "1111111111",
    "--nazwa", "Nabywca Testowy",
    "--adres-l1", "ul. Nabywcy 5",
    "--adres-l2", "00-002 Testowo",
    "--miejsce", "Warszawa",
    "--sprzedawca-adres-l1", "ul. Testowa 1",
    "--sprzedawca-adres-l2", "00-001 Testowo",
    "--pozycja", "Czynsz:1:szt:1000.00:23",
    "--tryb-vat", "vat",
    "--tryb", "offline",
)


def test_rozliczenie_okresowe_z_data_sprzedazy_wpisuje_przychod_na_koniec_okresu(jdg, capsys):
    """Czynsz za październik 2026 przez wiersz poleceń (JDG na KPiR). Zaliczka ZAL 123,00 zł brutto (netto 100,00,
    VAT 23,00) wystawiona 28.09.2026. ROZ 28.09.2026 z datą sprzedaży 31.10.2026 (koniec okresu, art. 14 ust. 1e PIT)
    i pozycją 1000,00 zł netto: przychód to pełne netto zamówienia, bo zaliczka nie jest przychodem (art. 14 ust. 3
    pkt 1 ustawy o PIT). Wpis KPiR: miesiąc 2026-10, data zdarzenia 2026-10-31, kol. 9 = 1000,00 zł.
    Bez `--usluga-okresowa` przychód ROZ idzie z min(data sprzedaży, data wystawienia), czyli 28.09 i wpis w 2026-09
    (`podatki.momenty.dzien_przychodu_faktury`), więc test pada bez tej flagi. Z flagą bez `--data-sprzedazy` odmowa
    jest przed numerem (test wyżej)."""
    assert main([
        "--config", str(jdg), "faktury", "zaliczka", "--rok", "2026", "--data", "2026-09-28",
        "--kwota-zaplaty", "123.00", "--stawka", "23", "--data-otrzymania", "2026-09-28",
        *_JDG_WSPOLNE,
    ]) == 0
    capsys.readouterr()
    kod = main([
        "--config", str(jdg), "faktury", "rozliczenie", "--rok", "2026", "--data", "2026-09-28",
        "--zaliczka", "ZAL/2026/1", "--usluga-okresowa", "--data-sprzedazy", "2026-10-31",
        *_JDG_WSPOLNE,
    ])
    assert kod == 0, capsys.readouterr().out
    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        wpisy = conn.execute(
            "SELECT miesiac, data_zdarzenia, kol9_wartosc_sprzedanych_towarow FROM kpir_wpis "
            "WHERE zrodlo_typ = 'faktura_sprzedazy'"
        ).fetchall()
    finally:
        conn.close()
    assert [(m, d, Decimal(k)) for m, d, k in wpisy] == [("2026-10", "2026-10-31", Decimal("1000.00"))]


def test_rozliczenie_z_ust3_4_przez_cli_zapisuje_flage_mimo_60_dni(jdg, capsys):
    """`faktury rozliczenie --usluga-art19a-ust3-4` z okresem do 31.12.2026, wystawiona 28.09.2026 (94 dni przed
    końcem okresu): art. 106i ust. 8 zdejmuje limit 60 dni, a flaga trafia do kolumny faktury ROZ."""
    assert main([
        "--config", str(jdg), "faktury", "zaliczka", "--rok", "2026", "--data", "2026-09-28",
        "--kwota-zaplaty", "123.00", "--stawka", "23", "--data-otrzymania", "2026-09-28",
        *_JDG_WSPOLNE,
    ]) == 0
    capsys.readouterr()
    kod = main([
        "--config", str(jdg), "faktury", "rozliczenie", "--rok", "2026", "--data", "2026-09-28",
        "--zaliczka", "ZAL/2026/1", "--usluga-art19a-ust3-4", "--data-sprzedazy", "2026-12-31",
        "--okres-od", "2026-10-01", "--okres-do", "2026-12-31",
        *_JDG_WSPOLNE,
    ])
    assert kod == 0, capsys.readouterr().out
    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        flaga = conn.execute("SELECT usluga_art19a_ust3_4 FROM faktura_sprzedazy WHERE seria = 'ROZ'").fetchone()[0]
    finally:
        conn.close()
    assert flaga == 1


def test_cofniecie_wykonania_przez_cli_pyta_bez_potwierdzenia_i_stornuje_z_potwierdzeniem(jdg, capsys):
    """Zaliczka 1230,00 zł brutto (1000,00 zł netto) wpłacona 25.08.2026, wykonana 26.08.2026 i cofnięta z powodem.
    Bez `--potwierdzam` polecenie pokazuje pytanie i kończy kodem 1, KPiR zostaje z jednym wpisem. Z potwierdzeniem storno
    -1000,00 zł idzie w tym samym miesiącu sierpniu. Test pokrywa polecenie dodane wcześniej w tej gałęzi, więc przechodzi
    na obecnym kodzie; chroni przed regresją pytania i storna."""
    assert main([
        "--config", str(jdg), "faktury", "zaliczka", "--rok", "2026", "--data", "2026-08-25",
        "--kwota-zaplaty", "1230.00", "--stawka", "23", "--data-otrzymania", "2026-08-25",
        *_JDG_WSPOLNE,
    ]) == 0
    capsys.readouterr()
    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        zal_id = conn.execute("SELECT id FROM faktura_sprzedazy WHERE seria = 'ZAL'").fetchone()[0]
    finally:
        conn.close()
    assert main([
        "--config", str(jdg), "faktury", "wykonanie-zaliczki", "--zaliczka", str(zal_id), "--data", "2026-08-26",
    ]) == 0
    capsys.readouterr()

    kod = main([
        "--config", str(jdg), "faktury", "cofnij-wykonanie", "--zaliczka", str(zal_id), "--powod", "pomyłka",
    ])
    assert kod == 1
    assert "Aby wykonać, dodaj --potwierdzam." in capsys.readouterr().out
    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM kpir_wpis WHERE zrodlo_id = ?", (zal_id,)).fetchone()[0] == 1
    finally:
        conn.close()

    kod = main([
        "--config", str(jdg), "faktury", "cofnij-wykonanie", "--zaliczka", str(zal_id), "--powod", "pomyłka",
        "--potwierdzam",
    ])
    assert kod == 0, capsys.readouterr().out
    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        wpisy = conn.execute(
            "SELECT miesiac, kol11_razem_przychod FROM kpir_wpis WHERE zrodlo_id = ? ORDER BY id", (zal_id,)
        ).fetchall()
    finally:
        conn.close()
    assert [(m, Decimal(k)) for m, k in wpisy] == [("2026-08", Decimal("1000.00")), ("2026-08", Decimal("-1000.00"))]


def test_lista_zaliczek_z_przychodem_przez_cli_pokazuje_wykonana_i_pusta_po_cofnieciu(jdg, capsys):
    """Zaliczka 1230,00 zł brutto (1000,00 zł netto) wykonana 26.08.2026. `faktury cofnij-wykonanie-lista` wypisuje ją z
    numerem, kwotą netto i miesiącem KPiR, którego dotyczy storno. Po cofnięciu z potwierdzeniem lista jest pusta. Przed
    poprawką podpolecenia nie ma: argparse kończy się kodem 2 i komunikatem o nieznanym poleceniu."""
    assert main([
        "--config", str(jdg), "faktury", "zaliczka", "--rok", "2026", "--data", "2026-08-25",
        "--kwota-zaplaty", "1230.00", "--stawka", "23", "--data-otrzymania", "2026-08-25",
        *_JDG_WSPOLNE,
    ]) == 0
    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        zal_id = conn.execute("SELECT id FROM faktura_sprzedazy WHERE seria = 'ZAL'").fetchone()[0]
    finally:
        conn.close()
    assert main([
        "--config", str(jdg), "faktury", "wykonanie-zaliczki", "--zaliczka", str(zal_id), "--data", "2026-08-26",
    ]) == 0
    capsys.readouterr()

    assert main(["--config", str(jdg), "faktury", "cofnij-wykonanie-lista"]) == 0
    wyjscie = capsys.readouterr().out
    assert "1000.00" in wyjscie and "2026-08" in wyjscie, wyjscie

    assert main([
        "--config", str(jdg), "faktury", "cofnij-wykonanie", "--zaliczka", str(zal_id), "--powod", "pomyłka",
        "--potwierdzam",
    ]) == 0
    capsys.readouterr()
    assert main(["--config", str(jdg), "faktury", "cofnij-wykonanie-lista"]) == 0
    assert "brak" in capsys.readouterr().out.lower()
