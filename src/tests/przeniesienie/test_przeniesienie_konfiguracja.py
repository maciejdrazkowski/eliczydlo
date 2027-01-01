"""Zły format wartości firmy w config.toml przy przeniesieniu: odmowa z nazwą pola, wartością i co_dalej, nie wyjątek."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.moduly import rdzen as rdzen_modul
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik import baza
from eliczydlo.silnik.zegar import Zegar

ZEGAR = Zegar(datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc))


def _cel() -> Cel:
    return Cel(sqlite3.connect(":memory:"), (), ZEGAR)


def test_nip_dziesiec_cyfr_przechodzi() -> None:
    assert odczyt.nip_konfiguracji("firma.nip", "1122003017") == "1122003017"


@pytest.mark.parametrize("zly", ["112200301", "11220030170", "11220030A7", "112 2003017", 1122003017])
def test_nip_zlego_ksztaltu_to_zla_konfiguracja(zly: object) -> None:
    with pytest.raises(odczyt.ZlaWartosc) as blad:
        odczyt.nip_konfiguracji("firma.nip", zly)
    assert blad.value.kod == odczyt.KOD_ZLA_KONFIGURACJI


def test_data_konfiguracji_z_toml_daty_przechodzi() -> None:
    assert odczyt.data_konfiguracji("dzialalnosc.data_rozpoczecia", date(2026, 7, 14)) == date(2026, 7, 14)


def test_data_konfiguracji_z_tekstu_przechodzi() -> None:
    assert odczyt.data_konfiguracji("dzialalnosc.data_rozpoczecia", "2026-07-14") == date(2026, 7, 14)


@pytest.mark.parametrize("zla", ["14.07.2026", "2026-13-01", "2026-02-30", "wczoraj", 20260714])
def test_zla_data_konfiguracji_to_zla_konfiguracja(zla: object) -> None:
    with pytest.raises(odczyt.ZlaWartosc) as blad:
        odczyt.data_konfiguracji("dzialalnosc.data_rozpoczecia", zla)
    assert blad.value.kod == odczyt.KOD_ZLA_KONFIGURACJI


def test_blok_konfiguracji_daje_odmowe_z_nazwa_pola_wartoscia_i_co_dalej() -> None:
    cel = _cel()

    with odczyt.konfiguracja(cel, "dzialalnosc.data_rozpoczecia"):
        odczyt.data_konfiguracji("dzialalnosc.data_rozpoczecia", "14.07.2026")

    assert [o.kod for o in cel.odmowy] == [odczyt.KOD_ZLA_KONFIGURACJI]
    odmowa = cel.odmowy[0]
    assert odmowa.zrodla == (Pochodzenie("config", "dzialalnosc.data_rozpoczecia"),)
    assert "pole dzialalnosc.data_rozpoczecia ma wartość '14.07.2026'" in odmowa.opis
    assert "oczekiwano: data RRRR-MM-DD" in odmowa.opis
    assert odmowa.co_dalej.startswith("Popraw dzialalnosc.data_rozpoczecia w config.toml")


def test_blok_konfiguracji_bez_bledu_nie_zglasza_odmowy() -> None:
    cel = _cel()

    with odczyt.konfiguracja(cel, "firma.nip"):
        odczyt.nip_konfiguracji("firma.nip", "1122003017")

    assert cel.odmowy == ()


def test_pracodawcy_poprawne_dane_nie_daja_odmowy() -> None:
    cel = _cel()

    rdzen_modul._pracodawcy({"podatki.nip_pracodawcow": ["1122003017"], "podatki.brak_pracodawcow": False}, cel)

    assert cel.odmowy == ()
    assert [s.kod for s in cel.sprawy] == ["rdzen.nip_pracodawcow_od"]


@pytest.mark.parametrize(
    ("dane", "pole", "wartosc"),
    [
        ({"podatki.nip_pracodawcow": "1122003017"}, "podatki.nip_pracodawcow", "'1122003017'"),
        ({"podatki.nip_pracodawcow": 1122003017}, "podatki.nip_pracodawcow", "1122003017"),
        ({"podatki.nip_pracodawcow": ["1122003017", 1122003017]}, "podatki.nip_pracodawcow", "1122003017"),
        ({"podatki.nip_pracodawcow": ["112200301"]}, "podatki.nip_pracodawcow", "'112200301'"),
        ({"podatki.brak_pracodawcow": "tak"}, "podatki.brak_pracodawcow", "'tak'"),
        ({"podatki.brak_pracodawcow": 1}, "podatki.brak_pracodawcow", "1"),
    ],
)
def test_zly_typ_pracodawcow_to_odmowa_z_polem_i_wartoscia(dane: dict[str, object], pole: str, wartosc: str) -> None:
    cel = _cel()

    rdzen_modul._pracodawcy(dane, cel)

    assert [o.kod for o in cel.odmowy] == [odczyt.KOD_ZLA_KONFIGURACJI]
    assert cel.odmowy[0].zrodla == (Pochodzenie("config", pole),)
    assert f"pole {pole} ma wartość {wartosc}" in cel.odmowy[0].opis
    assert cel.odmowy[0].co_dalej.startswith(f"Popraw {pole} w config.toml")
    assert cel.sprawy == ()


@pytest.mark.parametrize("zly", ["regon", "krs"])
@pytest.mark.parametrize("wartosc", [True, ["x"], 1.5])
def test_regon_i_krs_zlego_typu_to_odmowa_bez_podmiotu(
    tmp_path: Path, zly: str, wartosc: object
) -> None:
    stara = sqlite3.connect(tmp_path / "stara.sqlite")
    stara.execute("CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT, nazwa TEXT, utworzono_ts TEXT)")
    stara.execute("INSERT INTO podmiot VALUES (1, '1122003017', 'Firma', '2026-01-01T00:00:00.000Z')")
    stara.execute("CREATE TABLE profil_podatkowy (id INTEGER PRIMARY KEY, wczesniejsza_dzialalnosc INTEGER)")
    nowa = baza.otworz(tmp_path / "nowa.sqlite")
    baza.migruj(nowa, teraz=datetime(2026, 1, 1, tzinfo=timezone.utc))
    klucz = "firma.regon" if zly == "regon" else "spolka.krs"
    sekcja, pole = klucz.split(".")
    # Klucz dokłada się do sekcji. Podstawienie całej sekcji `firma` usunęłoby z niej `nip`.
    konfiguracja: dict[str, dict[str, object]] = {
        "firma": {"nip": "1122003017"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1), "status_vat": "niezarejestrowany"},
    }
    konfiguracja.setdefault(sekcja, {})[pole] = wartosc
    cel = Cel(nowa, (), ZEGAR)

    rdzen_modul._podmiot(Zrodlo(polaczenie=stara, konfiguracja=konfiguracja), cel)

    assert [o.kod for o in cel.odmowy] == [odczyt.KOD_ZLA_KONFIGURACJI]
    assert cel.odmowy[0].zrodla == (Pochodzenie("config", klucz),)
    assert nowa.execute("SELECT COUNT(*) FROM podmiot").fetchone() == (0,)


@pytest.mark.parametrize("zla", [7, ["a", "b"], True])
def test_tekst_ustawienia_zlego_typu_nie_rzuca_wyjatku(zla: object) -> None:
    # Ustawienia są tekstem bez CHECK w schemacie, więc liczba, lista i logiczna idą jako tekst i nie są wyjątkiem.
    cel = _cel()

    rdzen_modul._ustawienia(
        Zrodlo(polaczenie=sqlite3.connect(":memory:"), konfiguracja={"firma": {"osoba_odpowiedzialna": zla}}),
        cel,
    )

    assert cel.odmowy == ()


def test_status_vat_lista_to_odmowa_a_nie_pytanie_o_pusty_status() -> None:
    stara = sqlite3.connect(":memory:")
    stara.execute("CREATE TABLE profil_podatkowy (id INTEGER PRIMARY KEY)")
    stara.execute("CREATE TABLE profil_vat_spolki (id INTEGER PRIMARY KEY)")
    cel = _cel()

    rdzen_modul._status_vat_z_configu(
        Zrodlo(polaczenie=stara, konfiguracja={"dzialalnosc": {"status_vat": ["czynny"]}}),
        cel,
    )

    assert [o.kod for o in cel.odmowy] == [odczyt.KOD_ZLA_KONFIGURACJI]
    assert cel.sprawy == ()


@pytest.mark.parametrize(
    ("sekcja", "pole", "wartosc"),
    [("firma", "nip", "112-200-30-17"), ("dzialalnosc", "data_zakonczenia", "31.12.2026")],
)
def test_zly_nip_i_zla_data_zakonczenia_to_odmowa_bez_podmiotu(
    tmp_path: Path, sekcja: str, pole: str, wartosc: str
) -> None:
    stara = sqlite3.connect(tmp_path / "stara.sqlite")
    stara.execute("CREATE TABLE podmiot (id INTEGER PRIMARY KEY, entity_id TEXT, nazwa TEXT, utworzono_ts TEXT)")
    stara.execute("INSERT INTO podmiot VALUES (1, '1122003017', 'Firma', '2026-01-01T00:00:00.000Z')")
    nowa = baza.otworz(tmp_path / "nowa.sqlite")
    baza.migruj(nowa, teraz=datetime(2026, 1, 1, tzinfo=timezone.utc))
    konfiguracja: dict[str, dict[str, object]] = {
        "firma": {"nip": "1122003017"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
    }
    konfiguracja[sekcja][pole] = wartosc
    cel = Cel(nowa, (), ZEGAR)

    rdzen_modul._podmiot(Zrodlo(polaczenie=stara, konfiguracja=konfiguracja), cel)

    assert [(o.kod, o.zrodla) for o in cel.odmowy] == [
        (odczyt.KOD_ZLA_KONFIGURACJI, (Pochodzenie("config", f"{sekcja}.{pole}"),))
    ]
    assert nowa.execute("SELECT COUNT(*) FROM podmiot").fetchone() == (0,)
