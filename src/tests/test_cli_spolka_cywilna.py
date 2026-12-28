"""CLI spółki cywilnej: `spolka wspolnik` i `spolka zaliczki` przez `main(argv)`.

Skutek widać w wyjściu i w bazie: wspólnik zapisany z udziałem, zaliczka zapisana w wierszu. Grupa
odmawia JDG przed otwarciem bazy (kod 1, zdanie o drodze, bez zapisu).
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

from eliczydlo.__main__ import main
from eliczydlo.core import db
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import inicjacja
from tests.conftest import NIP_TESTOWY, kontekst_testowy


def _zaloz(katalog: Path, forma: str) -> Path:
    wynik = inicjacja.zaloz_podmiot(
        katalog,
        kontekst=kontekst_testowy(f"test CLI {forma}"),
        nip=NIP_TESTOWY,
        nazwa="Testowa spółka",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna=forma,
    )
    return wynik.plik_config, wynik.sciezka_bazy


def test_cli_dodaje_wspolnika_i_pokazuje_liste(tmp_path: Path, capsys) -> None:
    config, _ = _zaloz(tmp_path / "spolka", "sp_cywilna")

    kod = main(
        ["--config", str(config), "spolka", "wspolnik", "dodaj", "--nazwa", "Anna Testowa",
         "--udzial", "1/2", "--forma", "liniowy", "--od-dnia", "2027-01-01"]
    )
    assert kod == 0
    capsys.readouterr()

    kod = main(["--config", str(config), "spolka", "wspolnik", "lista"])
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "Anna Testowa" in wyjscie
    assert "1/2" in wyjscie
    assert "liniowy" in wyjscie


def test_cli_odmawia_udzialu_bez_ulamka_i_nic_nie_zapisuje(tmp_path: Path, capsys) -> None:
    config, sciezka = _zaloz(tmp_path / "spolka", "sp_cywilna")

    kod = main(
        ["--config", str(config), "spolka", "wspolnik", "dodaj", "--nazwa", "X",
         "--udzial", "50%", "--forma", "liniowy", "--od-dnia", "2027-01-01"]
    )

    assert kod == 1
    assert "nie jest ułamkiem" in capsys.readouterr().out
    conn = db.polacz(sciezka)
    try:
        assert conn.execute("SELECT COUNT(*) FROM wspolnik_spolki").fetchone()[0] == 0
    finally:
        conn.close()


def test_cli_odmawia_jdg_przed_zapisem(tmp_path: Path, capsys) -> None:
    config, sciezka = _zaloz(tmp_path / "jdg", "jdg")

    kod = main(["--config", str(config), "spolka", "wspolnik", "lista"])

    assert kod == 1
    assert "Ta funkcja dotyczy spółki cywilnej" in capsys.readouterr().out
    conn = db.polacz(sciezka)
    try:
        assert conn.execute("SELECT COUNT(*) FROM wspolnik_spolki").fetchone()[0] == 0
    finally:
        conn.close()


def test_cli_liczy_zaliczke_wspolnikow_z_kpir_spolki(tmp_path: Path, capsys) -> None:
    config, sciezka = _zaloz(tmp_path / "spolka", "sp_cywilna")
    conn = db.polacz(sciezka)
    try:
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
        )
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2027,
            miesiac="2027-01",
            data_zdarzenia=date(2027, 1, 15),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Kontrahent Testowy",
            opis="Usługa",
            kwota_netto=Decimal("20000.00"),
            nip_pracodawcow=[],
        )
    finally:
        conn.close()
    for nazwa in ("Wspólnik A", "Wspólnik B"):
        main(["--config", str(config), "spolka", "wspolnik", "dodaj", "--nazwa", nazwa,
              "--udzial", "1/2", "--forma", "liniowy", "--od-dnia", "2027-01-01"])
    capsys.readouterr()
    for wspolnik_id in ("1", "2"):
        assert main(["--config", str(config), "spolka", "skladki", "zapisz", "--id", wspolnik_id,
                     "--miesiac", "2027-01", "--spoleczne", "0", "--zdrowotna", "0"]) == 0
    capsys.readouterr()

    kod = main(["--config", str(config), "spolka", "zaliczki", "policz", "--miesiac", "2027-01"])

    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert wyjscie.count("zaliczka 1900,00 zł") == 2
    kod = main(["--config", str(config), "spolka", "zaliczki", "lista", "--miesiac", "2027-01"])
    assert kod == 0
    assert capsys.readouterr().out.count("zaliczka 1900,00 zł") == 2


def test_cli_skladki_wspolnika_odmawiaja_bez_wpisu_i_odliczaja_od_zaliczki(tmp_path: Path, capsys) -> None:
    """Dwóch wspólników po 1/2 z dochodem 20 000,00 zł. Bez składek zaliczka nie liczy się i CLI pokazuje powód.
    Wspólnik nr 1 wpisał za styczeń społeczne 1 000,00 zł i zdrowotną 400,00 zł: podstawa 8 600,00 zł, zaliczka
    19 % = 1 634,00 zł. Nr 2 wpisał zero: 1 900,00 zł."""
    config, sciezka = _zaloz(tmp_path / "spolka", "sp_cywilna")
    conn = db.polacz(sciezka)
    try:
        kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0")
        )
        kpir_model.zaksieguj_przychod(
            conn,
            rok=2027,
            miesiac="2027-01",
            data_zdarzenia=date(2027, 1, 15),
            kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111",
            nazwa_kontrahenta="Kontrahent Testowy",
            opis="Usługa",
            kwota_netto=Decimal("20000.00"),
            nip_pracodawcow=[],
        )
    finally:
        conn.close()
    for nazwa in ("Wspólnik A", "Wspólnik B"):
        main(["--config", str(config), "spolka", "wspolnik", "dodaj", "--nazwa", nazwa,
              "--udzial", "1/2", "--forma", "liniowy", "--od-dnia", "2027-01-01"])
    capsys.readouterr()

    kod = main(["--config", str(config), "spolka", "zaliczki", "policz", "--miesiac", "2027-01"])
    assert kod == 1
    assert "Brak wpisanych składek wspólnika" in capsys.readouterr().out

    kod = main(["--config", str(config), "spolka", "skladki", "zapisz", "--id", "1", "--miesiac", "2027-01",
                "--spoleczne", "1000,00", "--zdrowotna", "400,00"])
    assert kod == 0
    assert "Zapisano składki wspólnika id=1 za 2027-01" in capsys.readouterr().out
    assert main(["--config", str(config), "spolka", "skladki", "zapisz", "--id", "2", "--miesiac", "2027-01",
                 "--spoleczne", "0", "--zdrowotna", "0"]) == 0
    capsys.readouterr()

    kod = main(["--config", str(config), "spolka", "zaliczki", "policz", "--miesiac", "2027-01"])
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "zaliczka 1634,00 zł" in wyjscie
    assert "zaliczka 1900,00 zł" in wyjscie
    assert "Od dochodu odliczono składki wspólnika: społeczne 1000,00 zł" in wyjscie

    kod = main(["--config", str(config), "spolka", "skladki", "lista", "--id", "1", "--rok", "2027"])
    assert kod == 0
    assert "2027-01  społeczne 1000,00 zł  zdrowotna 400,00 zł" in capsys.readouterr().out


def test_cli_kod_qr_pit_wspolnikow_odmawia_bez_bramy_pit(tmp_path: Path, capsys) -> None:
    """PIT-36L płacą wspólnicy, więc spółka cywilna nie płaci PIT. Kod QR tego rodzaju odmawia od razu,
    z powodem, że spółka nie płaci podatku dochodowego, zanim dojdzie do usługi przelewu."""
    config, _ = _zaloz(tmp_path / "spolka", "sp_cywilna")

    kod = main(
        ["--config", str(config), "podatki", "qr-przelew", "--okres", "2027-01",
         "--rodzaj", wplaty.RODZAJ_ZALICZKA_PIT]
    )

    assert kod == 1
    wyjscie = capsys.readouterr().out
    assert "nie płaci podatku dochodowego" in wyjscie
    assert "Plik NIE powstał" in wyjscie


def _dodaj_anne(config: Path) -> int:
    return main(
        ["--config", str(config), "spolka", "wspolnik", "dodaj", "--nazwa", "Anna Testowa",
         "--udzial", "1/2", "--forma", "liniowy", "--od-dnia", "2027-01-01"]
    )


def test_cli_popraw_wspolnika_zmienia_udzial_i_zapisuje_dziennik(tmp_path: Path, capsys) -> None:
    config, sciezka = _zaloz(tmp_path / "spolka", "sp_cywilna")
    assert _dodaj_anne(config) == 0
    capsys.readouterr()

    kod = main(
        ["--config", str(config), "spolka", "wspolnik", "popraw", "--id", "1", "--udzial", "1/3",
         "--forma", "liniowy", "--od-dnia", "2027-01-01"]
    )

    assert kod == 0
    conn = db.polacz(sciezka)
    try:
        udzial = conn.execute("SELECT udzial_licznik, udzial_mianownik FROM wspolnik_spolki WHERE id = 1").fetchone()
        wpisy = conn.execute("SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'spolka.wspolnik.popraw'").fetchone()
    finally:
        conn.close()
    assert tuple(udzial) == (1, 3)
    assert wpisy[0] == 1


def test_cli_zakoncz_wspolnika_ustawia_koniec_okresu_i_lista_go_pokazuje(tmp_path: Path, capsys) -> None:
    config, sciezka = _zaloz(tmp_path / "spolka", "sp_cywilna")
    assert _dodaj_anne(config) == 0
    capsys.readouterr()

    kod = main(["--config", str(config), "spolka", "wspolnik", "zakoncz", "--id", "1", "--do-dnia", "2027-06-30"])
    assert kod == 0
    capsys.readouterr()

    kod = main(["--config", str(config), "spolka", "wspolnik", "lista"])
    assert kod == 0
    assert "do 2027-06-30" in capsys.readouterr().out
    conn = db.polacz(sciezka)
    try:
        do = conn.execute("SELECT obowiazuje_do FROM wspolnik_spolki WHERE id = 1").fetchone()[0]
    finally:
        conn.close()
    assert do == "2027-06-30"


def test_cli_zakoncz_bez_daty_odmawia_i_nic_nie_zmienia(tmp_path: Path, capsys) -> None:
    config, sciezka = _zaloz(tmp_path / "spolka", "sp_cywilna")
    assert _dodaj_anne(config) == 0
    capsys.readouterr()

    kod = main(["--config", str(config), "spolka", "wspolnik", "zakoncz", "--id", "1", "--do-dnia", ""])

    assert kod == 1
    assert "nie jest datą" in capsys.readouterr().out
    conn = db.polacz(sciezka)
    try:
        do = conn.execute("SELECT obowiazuje_do FROM wspolnik_spolki WHERE id = 1").fetchone()[0]
    finally:
        conn.close()
    assert do is None


def test_cli_usuwa_pomylkowego_wspolnika_i_zostawia_slad(tmp_path: Path, capsys) -> None:
    config, sciezka = _zaloz(tmp_path / "spolka", "sp_cywilna")
    main(
        ["--config", str(config), "spolka", "wspolnik", "dodaj", "--nazwa", "Anna Testowa",
         "--udzial", "1/2", "--forma", "liniowy", "--od-dnia", "2027-01-01"]
    )
    capsys.readouterr()

    kod = main(["--config", str(config), "spolka", "wspolnik", "usun", "--id", "1"])

    assert kod == 0
    assert "Usunięto wspólnika id=1 Anna Testowa" in capsys.readouterr().out
    polaczenie = sqlite3.connect(sciezka)
    try:
        assert polaczenie.execute("SELECT COUNT(*) FROM wspolnik_spolki").fetchone()[0] == 0
        assert polaczenie.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen WHERE operacja = 'spolka.wspolnik.usun'"
        ).fetchone()[0] == 1
    finally:
        polaczenie.close()


def test_cli_uwaga_zmiany_kpir_bez_zaliczek_mowi_brak_uwagi(tmp_path: Path, capsys) -> None:
    """`spolka zaliczki uwaga` idzie tą samą funkcją adaptera co okno i strona. Bez policzonych zaliczek uwagi nie ma:
    CLI wypisuje „Brak uwagi” i kończy się kodem 0. Na starym kodzie polecenia nie ma, więc parser kończy się kodem 2."""
    config, _ = _zaloz(tmp_path / "spolka", "sp_cywilna")

    kod = main(["--config", str(config), "spolka", "zaliczki", "uwaga", "--miesiac", "2027-06"])
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "Brak uwagi o zmianie KPiR za 2027-06." in wyjscie


def test_cli_uwaga_zmiany_kpir_odmawia_zlego_miesiaca(tmp_path: Path, capsys) -> None:
    """`spolka zaliczki uwaga --miesiac 2027-1` ma dać odmowę z kodem 1, jak `zaliczki lista`. Na starym kodzie
    polecenie wypisuje „Brak uwagi o zmianie KPiR za 2027-1.” i kończy się kodem 0."""
    config, _ = _zaloz(tmp_path / "spolka", "sp_cywilna")

    kod = main(["--config", str(config), "spolka", "zaliczki", "uwaga", "--miesiac", "2027-1"])
    wyjscie = capsys.readouterr().out
    assert kod == 1
    assert "BŁĄD" in wyjscie
    assert "Brak uwagi" not in wyjscie


def test_cli_uwaga_zmiany_kpir_po_zmianie_przychodu_pokazuje_uwage(tmp_path: Path, capsys) -> None:
    """Zaliczki za 2027-01 policzone od przychodu 20 000,00 zł: dwóch wspólników po 1/2, dochód udziału 10 000,00 zł,
    zaliczka 19 % = 1 900,00 zł. Po dopisaniu 5 000,00 zł przychodu z tego samego miesiąca dochód spółki wynosi
    25 000,00 zł, udział 12 500,00 zł, więc zapisana zaliczka nie zgadza się z KPiR i CLI ma pokazać uwagę.
    Na starym kodzie uwaga jest zawsze pusta, więc wyjście to „Brak uwagi” i asercja na treść pada."""
    config, sciezka = _zaloz(tmp_path / "spolka", "sp_cywilna")
    conn = db.polacz(sciezka)
    try:
        kpir_model.zapisz_remanent_poczatkowy(conn, rok=2027, data_spisu=date(2027, 1, 1), wartosc=Decimal("0"))
        kpir_model.zaksieguj_przychod(
            conn, rok=2027, miesiac="2027-01", data_zdarzenia=date(2027, 1, 15), kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111", nazwa_kontrahenta="Kontrahent Testowy", opis="Usługa",
            kwota_netto=Decimal("20000.00"), nip_pracodawcow=[],
        )
    finally:
        conn.close()
    for nazwa in ("Wspólnik A", "Wspólnik B"):
        main(["--config", str(config), "spolka", "wspolnik", "dodaj", "--nazwa", nazwa,
              "--udzial", "1/2", "--forma", "liniowy", "--od-dnia", "2027-01-01"])
    for wspolnik_id in ("1", "2"):
        assert main(["--config", str(config), "spolka", "skladki", "zapisz", "--id", wspolnik_id,
                     "--miesiac", "2027-01", "--spoleczne", "0", "--zdrowotna", "0"]) == 0
    assert main(["--config", str(config), "spolka", "zaliczki", "policz", "--miesiac", "2027-01"]) == 0
    capsys.readouterr()

    conn = db.polacz(sciezka)
    try:
        kpir_model.zaksieguj_przychod(
            conn, rok=2027, miesiac="2027-01", data_zdarzenia=date(2027, 1, 20), kraj_kontrahenta="PL",
            nip_kontrahenta="1111111111", nazwa_kontrahenta="Kontrahent Testowy", opis="Usługa",
            kwota_netto=Decimal("5000.00"), nip_pracodawcow=[],
        )
    finally:
        conn.close()

    kod = main(["--config", str(config), "spolka", "zaliczki", "uwaga", "--miesiac", "2027-01"])
    wyjscie = capsys.readouterr().out
    assert kod == 0
    assert "KPiR zmieniła się po policzeniu, cofnij i policz ponownie." in wyjscie

