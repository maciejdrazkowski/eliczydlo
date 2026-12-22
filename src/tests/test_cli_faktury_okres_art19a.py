"""Okres rozliczeniowy usługi z art. 19a ust. 5 pkt 4 przez `faktury wystaw` (CLI).

Art. 106i ust. 8 ustawy o VAT: okres (`OkresFa`) zastępuje `P_6`, więc program przyjmuje go od człowieka
i nie wyprowadza z daty sprzedaży. Z okresem faktura przechodzi i w XML niesie `OkresFa` (P_6_Od, P_6_Do),
bez `P_6`. Bez okresu przy tej usłudze program odmawia kodem 1 przed rezerwacją numeru: w bazie nie ma
żadnej faktury.

Ręcznie: najem 1000,00 zł netto, VAT 23 % = 230,00 zł, brutto 1230,00 zł. Okres 01.10.2026 do 31.10.2026,
data sprzedaży 31.10.2026 (koniec okresu). Wystawienie offline, żeby nic nie poszło do KSeF.
Dowody czytane z bazy i z pliku XML, nie z komunikatu.
"""

from __future__ import annotations

from pathlib import Path

from lxml import etree

from eliczydlo.__main__ import main
from eliczydlo.core import db
from tests.test_cli_faktury_brak_id import jdg  # noqa: F401  (fixture JDG na KPiR z remanentem i rachunkiem)

_FS = "{http://crd.gov.pl/wzor/2025/06/25/13775/}"


def _wystaw(plik: Path, *dodatkowe: str, data_sprzedazy: str = "2026-10-31") -> int:
    # Znaczniki JST i GV są wymagane (brak odpowiedzi to odmowa, program nie zgaduje). Najem nie dotyczy jednostki
    # podrzędnej JST ani członka grupy VAT, więc odpowiedź to „nie”.
    return main([
        "--config", str(plik), "faktury", "wystaw",
        "--rok", "2026",
        "--data", "2026-10-01",
        "--data-sprzedazy", data_sprzedazy,
        "--miejsce", "Warszawa",
        "--sprzedawca-adres-l1", "ul. Testowa 1",
        "--sprzedawca-adres-l2", "00-001 Warszawa",
        "--nip", "1111111111",
        "--nazwa", "Najemca Testowy",
        "--adres-l1", "ul. Najemcy 2",
        "--adres-l2", "00-002 Warszawa",
        "--pozycja", "Najem biura:1:mies:1000,00:23",
        "--jst", "nie", "--gv", "nie",
        "--tryb-vat", "vat",
        "--tryb", "offline",
        "--termin", "2026-11-15",
        *dodatkowe,
    ])


def _liczba_faktur(plik: Path) -> int:
    conn = db.polacz(plik.parent / "dane" / "k.db")
    try:
        return conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0]
    finally:
        conn.close()


def test_okres_podany_w_cli_trafia_do_xml_jako_okresfa(jdg, capsys):
    kod = _wystaw(
        jdg, "--usluga-art19a-5pkt4", "--okres-od", "2026-10-01", "--okres-do", "2026-10-31",
    )
    assert kod == 0, capsys.readouterr().out
    capsys.readouterr()

    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        okres_od, okres_do, flaga, sciezka = conn.execute(
            "SELECT okres_od, okres_do, usluga_art19a_5pkt4, sciezka_xml FROM faktura_sprzedazy"
        ).fetchone()
    finally:
        conn.close()
    assert (okres_od, okres_do, flaga) == ("2026-10-01", "2026-10-31", 1)

    fa = etree.parse(str(Path(sciezka))).find(f"{_FS}Fa")
    assert fa.find(f"{_FS}P_6") is None
    okres = fa.find(f"{_FS}OkresFa")
    assert okres.find(f"{_FS}P_6_Od").text == "2026-10-01"
    assert okres.find(f"{_FS}P_6_Do").text == "2026-10-31"


def test_usluga_art19a_bez_okresu_odmawia_kodem_i_nie_zostawia_faktury(jdg, capsys):
    kod = _wystaw(jdg, "--usluga-art19a-5pkt4")
    wydruk = capsys.readouterr().out

    assert kod == 1
    assert "okresu" in wydruk
    assert _liczba_faktur(jdg) == 0


def test_ust3_4_roczny_okres_z_flaga_przechodzi_mimo_60_dni(jdg, capsys):
    # Wystawienie 01.10.2026, koniec okresu 31.12.2026: 91 dni po wystawieniu. Flaga ust. 3 i 4 z okresem zwalnia
    # z limitu (art. 106i ust. 8). Ręcznie: 01.10 do 31.12 to 30 + 30 + 31 = 91 dni.
    kod = _wystaw(
        jdg, "--usluga-art19a-ust3-4", "--okres-od", "2026-01-01", "--okres-do", "2026-12-31",
        data_sprzedazy="2026-12-31",
    )
    assert kod == 0, capsys.readouterr().out
    capsys.readouterr()

    conn = db.polacz(jdg.parent / "dane" / "k.db")
    try:
        okres_od, okres_do, ust3_4, ust5, sciezka = conn.execute(
            "SELECT okres_od, okres_do, usluga_art19a_ust3_4, usluga_art19a_5pkt4, sciezka_xml FROM faktura_sprzedazy"
        ).fetchone()
    finally:
        conn.close()
    assert (okres_od, okres_do, ust3_4, ust5) == ("2026-01-01", "2026-12-31", 1, 0)

    fa = etree.parse(str(Path(sciezka))).find(f"{_FS}Fa")
    assert fa.find(f"{_FS}P_6") is None
    assert fa.find(f"{_FS}OkresFa").find(f"{_FS}P_6_Do").text == "2026-12-31"


def test_ust3_4_bez_flagi_odmawia_z_60_dniami_przed_numerem(jdg, capsys):
    # Data sprzedaży 31.12.2026 przy wystawieniu 01.10.2026: 91 dni po wystawieniu, bez flagi i bez okresu, więc
    # art. 106i ust. 7 odmawia przed rezerwacją numeru. Okres podany bez flagi odmawia wcześniej, innym komunikatem
    # (`_sprawdz_okres`), więc ta scena go nie zawiera.
    kod = _wystaw(jdg, data_sprzedazy="2026-12-31")
    wydruk = capsys.readouterr().out

    assert kod == 1
    assert "60. dnia" in wydruk
    assert _liczba_faktur(jdg) == 0


def test_ust3_4_flaga_bez_okresu_odmawia_i_nie_zostawia_faktury(jdg, capsys):
    kod = _wystaw(jdg, "--usluga-art19a-ust3-4", data_sprzedazy="2026-12-31")
    wydruk = capsys.readouterr().out

    assert kod == 1
    assert "okresu" in wydruk
    assert _liczba_faktur(jdg) == 0
