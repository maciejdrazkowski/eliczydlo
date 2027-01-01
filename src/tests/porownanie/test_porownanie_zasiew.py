"""Zasiew firm starym programem: plan z `firma.toml` i zakładanie przez usługi starego programu.

Plan (`porownanie.zasiew.planuj`) czyta tylko `firma.toml` i działa bez starego drzewa. Zakładanie
(`zasiej`) wymaga starego drzewa na ścieżce importu, bo config, bazę i kartoteki zakładają usługi starego
programu. Uruchamia się je pod interpreterem starej wersji, jak w `grupa.yml`. Dane firm są fikcyjne.
Wartości oczekiwane są przepisane ręcznie z `firma.toml`, nie liczone przez testowany kod.
"""

from __future__ import annotations

import base64
import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from porownanie.zasiew import BrakDanychZasiewu, planuj, wczytaj_firme, zasiej

#: Firmy ze starym programem (`stary_program = true` w `firma.toml`). F06 i F14 mają wspólnika na ryczałcie.
STARY_PROGRAM: tuple[str, ...] = ("F01", "F02", "F03", "F04", "F05", "F07", "F08", "F09", "F10", "F11", "F12", "F13", "F15")
WSZYSTKIE: tuple[str, ...] = tuple(f"F{n:02d}" for n in range(1, 22))

# Zasiew idzie interpreterem starego programu z kopią pakietu bez `conftest.py`, patrz job `porownanie` w grupa.yml.
pytestmark = pytest.mark.stary_program


def _wiersze(baza: Path, zapytanie: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(baza)) as conn:
        return [tuple(w) for w in conn.execute(zapytanie).fetchall()]


def _bez_klucza(dane: dict[str, Any], tabela: str, klucz: str) -> dict[str, Any]:
    kopia = {k: v for k, v in dane.items()}
    kopia[tabela] = {k: v for k, v in dane[tabela].items() if k != klucz}
    return kopia


def test_stary_program_ma_dokladnie_trzynascie_firm() -> None:
    flagi = {f: wczytaj_firme(f)["stary_program"] for f in WSZYSTKIE}

    assert tuple(f for f, stary in flagi.items() if stary) == STARY_PROGRAM
    assert tuple(f for f, stary in flagi.items() if stary is False) == ("F06", "F14", "F16", "F17", "F18", "F19", "F20", "F21")


@pytest.mark.parametrize("firma", STARY_PROGRAM)
def test_kazda_firma_ze_starym_programem_planuje_sie_bez_odmowy(firma: str) -> None:
    plan = planuj(firma, wczytaj_firme(firma))

    assert plan.braki == ()


def test_wspolnik_na_ryczalcie_nie_przechodzi_do_starego_programu() -> None:
    # F06 i F14: stary program nie zna wspólnika na ryczałcie, więc to firmy bez starego programu.
    for firma in ("F06", "F14"):
        dane = wczytaj_firme(firma)
        plan = planuj(firma, dane)

        assert dane["stary_program"] is False
        assert len([b for b in plan.braki if b.startswith("wspólnik")]) == 2


def test_zasiew_firmy_bez_starego_programu_odmawia_przed_zapisem(tmp_path: Path) -> None:
    katalog = tmp_path / "f06"

    with pytest.raises(ValueError, match="nie jest w starym programie"):
        zasiej("F06", katalog)

    assert not katalog.exists()


def test_ryczalt_jdg_wplaty_miesieczne_i_kwartalne_w_dwoch_firmach() -> None:
    # F03 i F12 mają oba warianty ryczałtu w porównaniu. Wartości z firma.toml, nie z kodu.
    assert wczytaj_firme("F03")["ryczalt"]["wplaty_ryczaltu"] == "miesieczna"
    assert wczytaj_firme("F12")["ryczalt"]["wplaty_ryczaltu"] == "kwartalna"
    assert any(n.startswith("ewidencja przychodów") for n in planuj("F03", wczytaj_firme("F03")).niezasiane)
    assert any(n.startswith("ewidencja przychodów") for n in planuj("F12", wczytaj_firme("F12")).niezasiane)


def test_metoda_kasowa_tylko_f10_z_jpk_kwartalnym() -> None:
    f10 = wczytaj_firme("F10")["vat"]
    assert (f10["czestotliwosc_jpk"], f10["metoda_kasowa"]) == ("kwartalna", True)
    for firma in ("F07", "F08", "F09"):
        vat = wczytaj_firme(firma)["vat"]
        assert (vat["czestotliwosc_jpk"], vat["metoda_kasowa"]) == ("miesieczna", False)


def test_cit_statusy_i_zaliczki_z_cech() -> None:
    assert (wczytaj_firme("F07")["cit"]["status_podatnika"], wczytaj_firme("F07")["cit"]["czestotliwosc_zaliczek"]) == (
        "maly",
        "miesieczna",
    )
    assert wczytaj_firme("F09")["cit"]["status_podatnika"] == "pozostaly"
    assert wczytaj_firme("F10")["cit"]["czestotliwosc_zaliczek"] == "kwartalna"
    # Estoński CIT (CIT_ESTONSKI) to status „ryczalt” w kartotece CIT.
    assert wczytaj_firme("F08")["cit"]["status_podatnika"] == "ryczalt"
    assert wczytaj_firme("F15")["cit"]["status_podatnika"] == "ryczalt"


def test_cit_pozostaly_z_kwartalnymi_zaliczkami_odmawia() -> None:
    dane = wczytaj_firme("F09")
    dane["cit"]["czestotliwosc_zaliczek"] = "kwartalna"

    plan = planuj("F09", dane)

    assert any(brak.startswith("[cit] czestotliwosc_zaliczek: pozostały") for brak in plan.braki)


def test_cit_status_sprzeczny_z_cecha_odmawia() -> None:
    # CIT_ESTONSKI z statusem „maly” to sprzeczność z opisem firmy, nie wybór programu.
    dane = wczytaj_firme("F15")
    dane["cit"]["status_podatnika"] = "maly"

    plan = planuj("F15", dane)

    assert any(brak.startswith("[cit] status_podatnika: cecha CIT_ESTONSKI") for brak in plan.braki)


def test_spolka_cywilna_nie_ma_profilu_i_zglasza_jpk_jako_niezasiane() -> None:
    # F05 jest czynna, więc JPK i metoda kasowa trafiają do niezasiane. F13 jest zwolniona: JPK jej nie dotyczy.
    czynna = planuj("F05", wczytaj_firme("F05"))
    assert czynna.braki == ()
    assert any(n.startswith("JPK i metoda kasowa spółki cywilnej") for n in czynna.niezasiane)

    zwolniona = planuj("F13", wczytaj_firme("F13"))
    assert zwolniona.braki == ()
    assert not any(n.startswith("JPK i metoda kasowa spółki cywilnej") for n in zwolniona.niezasiane)
    assert any(n.startswith("zwolnienie z VAT spółki cywilnej") for n in zwolniona.niezasiane)


def test_zwolniony_jdg_bez_odpowiedzi_o_wylaczeniach_odmawia() -> None:
    dane = _bez_klucza(wczytaj_firme("F04"), "vat", "wylaczenia_art113")

    plan = planuj("F04", dane)

    assert any(brak.startswith("[vat] wylaczenia_art113") for brak in plan.braki)


def test_jdg_kwartalny_bez_metody_kasowej_odmawia() -> None:
    dane = wczytaj_firme("F02")
    dane["vat"]["czestotliwosc_jpk"] = "kwartalna"

    plan = planuj("F02", dane)

    assert any(brak.startswith("[vat] metoda_kasowa") for brak in plan.braki)


def test_zasiew_jdg_f02_zaklada_profil_przez_usluge(tmp_path: Path) -> None:
    wynik = zasiej("F02", tmp_path)

    assert wynik.config == tmp_path / "config.toml"
    assert wynik.baza == tmp_path / "stara.sqlite"
    assert _wiersze(
        wynik.baza,
        "SELECT forma_opodatkowania, status_vat, obowiazuje_od, kod_urzedu_skarbowego FROM profil_podatkowy",
    ) == [("liniowy", "czynny", "2026-01-01", "1207")]
    assert 'status_vat = "czynny"' in wynik.config.read_text(encoding="utf-8")


def test_zasiew_jdg_ryczalt_zapisuje_wplaty_z_pliku(tmp_path: Path) -> None:
    wynik = zasiej("F03", tmp_path)

    assert _wiersze(
        wynik.baza,
        "SELECT forma_opodatkowania, status_vat, wplaty_ryczaltu FROM profil_podatkowy",
    ) == [("ryczalt", "zwolniony", "miesieczna")]


def test_zasiew_jdg_dwa_okresy_domyka_pierwszy_profil(tmp_path: Path) -> None:
    # F11: skala 2025 i liniowy 2026, oba zwolnione z VAT. Drugi okres domyka pierwszy dniem przed swoim.
    wynik = zasiej("F11", tmp_path)

    assert _wiersze(
        wynik.baza,
        "SELECT forma_opodatkowania, status_vat, obowiazuje_od, obowiazuje_do FROM profil_podatkowy "
        "ORDER BY obowiazuje_od",
    ) == [
        ("skala", "zwolniony", "2025-01-01", "2025-12-31"),
        ("liniowy", "zwolniony", "2026-01-01", None),
    ]


def test_zasiew_spolki_zoo_kartoteka_vat_i_cit_miesieczny(tmp_path: Path) -> None:
    wynik = zasiej("F07", tmp_path)

    assert _wiersze(
        wynik.baza,
        "SELECT status_vat, czestotliwosc_jpk, metoda_kasowa FROM profil_vat_spolki",
    ) == [("czynny", "miesieczna", 0)]
    assert _wiersze(
        wynik.baza,
        "SELECT status_podatnika, czestotliwosc_zaliczek FROM profil_cit",
    ) == [("maly", "miesieczna")]


def test_zasiew_spolki_zoo_metoda_kasowa_f10_kwartalna(tmp_path: Path) -> None:
    wynik = zasiej("F10", tmp_path)

    assert _wiersze(
        wynik.baza,
        "SELECT czestotliwosc_jpk, metoda_kasowa FROM profil_vat_spolki",
    ) == [("kwartalna", 1)]
    assert _wiersze(wynik.baza, "SELECT status_podatnika, czestotliwosc_zaliczek FROM profil_cit") == [
        ("maly", "kwartalna"),
    ]


def test_zasiew_estonski_zapisuje_status_ryczalt_w_kartotece_cit(tmp_path: Path) -> None:
    wynik = zasiej("F15", tmp_path)

    assert _wiersze(wynik.baza, "SELECT status_podatnika, czestotliwosc_zaliczek FROM profil_cit") == [
        ("ryczalt", "miesieczna"),
    ]
    assert _wiersze(wynik.baza, "SELECT status_vat, obowiazuje_od, obowiazuje_do FROM profil_vat_spolki") == [
        ("zwolniony", "2025-01-01", None),
    ]
    assert 'status_vat = "niezarejestrowany"' in wynik.config.read_text(encoding="utf-8")
    assert wynik.niezasiane == ()


def test_zasiew_spolki_cywilnej_zaklada_wspolnikow_bez_profilu(tmp_path: Path) -> None:
    wynik = zasiej("F13", tmp_path)

    assert _wiersze(wynik.baza, "SELECT COUNT(*) FROM profil_podatkowy") == [(0,)]
    assert _wiersze(wynik.baza, "SELECT COUNT(*) FROM wspolnik_spolki") == [(4,)]


@pytest.mark.parametrize("firma", STARY_PROGRAM)
def test_zasiew_kazdej_firmy_ze_starym_programem_bez_odmowy(firma: str, tmp_path: Path) -> None:
    wynik = zasiej(firma, tmp_path / firma)

    assert wynik.baza.is_file()
    assert wynik.config.is_file()


def test_odmowa_nie_zapisuje_niczego(tmp_path: Path) -> None:
    # Kopia firmy F03 bez wpłat ryczałtu: plan odmawia i na dysku nic nie powstaje.
    katalog_firm = tmp_path / "firmy"
    (katalog_firm / "F03").mkdir(parents=True)
    tekst = (Path(__file__).resolve().parents[2] / "porownanie" / "firmy" / "F03" / "firma.toml").read_text(
        encoding="utf-8"
    )
    (katalog_firm / "F03" / "firma.toml").write_text(
        tekst.replace('wplaty_ryczaltu = "miesieczna"', ""), encoding="utf-8"
    )
    katalog = tmp_path / "f03"

    with pytest.raises(BrakDanychZasiewu) as odmowa:
        zasiej("F03", katalog, katalog_firm)

    assert any(brak.startswith("[ryczalt] wplaty_ryczaltu") for brak in odmowa.value.braki)
    assert not (katalog / "config.toml").exists()
    assert not (katalog / "stara.sqlite").exists()


def test_zasiew_spolki_zaklada_dokument_z_plikiem_i_zlozenie(tmp_path: Path) -> None:
    # F10: faktura zakupu z plikiem w katalogu zasiewu i złożenie ZUS RCA za okres, który firma ma.
    wynik = zasiej("F10", tmp_path)
    tresc = (tmp_path / "dokumenty" / "faktura-zakupu-fz-06-2026.txt").read_bytes()

    assert _wiersze(
        wynik.baza,
        "SELECT rodzaj, numer_dokumentu, kontrahent_nip, data_dokumentu, kwota_brutto, zrodlo, encja_typ, "
        "hash_sha256, rozmiar_bajtow, sciezka FROM dokument",
    ) == [
        (
            "faktura_zakupu",
            "FZ/06/2026",
            "1132145121",
            "2026-06-10",
            "1230.00",
            "recznie",
            None,
            base64.b64encode(hashlib.sha256(tresc).digest()).decode("ascii"),
            len(tresc),
            str((tmp_path / "dokumenty" / "faktura-zakupu-fz-06-2026.txt").resolve()),
        ),
    ]
    assert _wiersze(
        wynik.baza,
        "SELECT kanal, rodzaj, okres, kwota, zlozono, status, zrodlo FROM zlozenie",
    ) == [("inny", "ZUS RCA", "2026-06", "957.00", "2026-07-10", "przyjete", "recznie")]


def test_zlozenie_poza_okresami_firmy_odmawia() -> None:
    # Złożenie za miesiąc sprzed początku firmy nie ma okresu, do którego się odnosi.
    dane = wczytaj_firme("F10")
    dane["zlozenie"][0]["okres"] = "2024-06"

    plan = planuj("F10", dane)

    assert any(brak == "[[zlozenie]] ZUS RCA: okres 2024-06 poza okresami firmy" for brak in plan.braki)


def test_zasiew_zlozenia_z_kwota_bez_groszy_odmawia_przed_zapisem(tmp_path: Path) -> None:
    katalog_firm = tmp_path / "firmy"
    (katalog_firm / "F10").mkdir(parents=True)
    tekst = (Path(__file__).resolve().parents[2] / "porownanie" / "firmy" / "F10" / "firma.toml").read_text(
        encoding="utf-8"
    )
    zepsuty = tekst.replace('kwota = "957.00"', 'kwota = "957"')
    (katalog_firm / "F10" / "firma.toml").write_text(zepsuty, encoding="utf-8")
    katalog = tmp_path / "f10"

    with pytest.raises(BrakDanychZasiewu) as odmowa:
        zasiej("F10", katalog, katalog_firm)

    assert any(brak.startswith("[[zlozenie]] ZUS RCA: zlozono to data, kwota") for brak in odmowa.value.braki)
    assert not katalog.exists()
