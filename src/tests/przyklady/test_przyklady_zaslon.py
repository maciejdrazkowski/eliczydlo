from __future__ import annotations

import hashlib
import re
from decimal import Decimal

import pytest

from przyklady.format import Przyklad, plik_przykladu, wczytaj, wczytaj_opis
from przyklady.kontrola import main, zaslon


def _wydruk(modul: str, regula: str, nr: str) -> tuple[Przyklad, str]:
    p = wczytaj(plik_przykladu(f"{modul}/{regula}/{nr}"))
    return p, zaslon(p, wczytaj_opis(modul, regula))


def test_zus_001_i_002_roznia_sie_tylko_id_podstawa_i_skrotem() -> None:
    p1, w1 = _wydruk("zus", "podstawa_preferencyjna", "001")
    p2, w2 = _wydruk("zus", "podstawa_preferencyjna", "002")

    assert "id: zus/podstawa_preferencyjna/001\n" in w1
    assert "id: zus/podstawa_preferencyjna/002\n" in w2
    assert "  podstawa_zadeklarowana = 1485.00\n" in w1
    assert "  podstawa_zadeklarowana = 1441.80\n" in w2

    linie1 = w1.splitlines()
    linie2 = w2.splitlines()
    assert len(linie1) == len(linie2)
    dozwolone = ("id: ", "  podstawa_zadeklarowana = ", "skrot: ")
    for a, b in zip(linie1, linie2, strict=True):
        if a != b:
            assert a.startswith(dozwolone), a
            assert b.startswith(dozwolone), b


def test_zus_001_i_002_maja_pelna_liste_kodow_odmow() -> None:
    opis = wczytaj_opis("zus", "podstawa_preferencyjna")
    assert set(opis.odmowy) == {"zus.brak_odpowiedzi", "zus.podstawa_ponizej_minimum"}

    for nr in ("001", "002"):
        _, wydruk = _wydruk("zus", "podstawa_preferencyjna", nr)
        for kod in opis.odmowy:
            assert f"{kod} = " in wydruk, (nr, kod)


def test_vat_001_nie_pokazuje_slowa_przekracza_z_opisu_przykladu() -> None:
    p, wydruk = _wydruk("vat", "zwolnienie_limit_wzorzec", "001")
    assert "przekracza" in p.opis  # warunek testu: opis przykładu ma to słowo
    assert re.search(r"\bprzekracza\b", wydruk) is None
    # Klucz ze słownika zawiera ten rdzeń słowa, ale to inne słowo i jest dozwolony.
    assert "  czynnosc_przekraczajaca = " in wydruk


def test_vat_001_nie_pokazuje_jednostek_z_podstaw_przykladu() -> None:
    _, wydruk = _wydruk("vat", "zwolnienie_limit_wzorzec", "001")
    # „art. 113 ust. 1” jest w tekście opisu reguły (ustalenie `zwolnienie`), więc wydruk go
    # pokazuje. Sprawdza się tylko jednostki z podstaw przykładu, których opis nie cytuje.
    for jednostka in ("art. 113 ust. 1a", "art. 113 ust. 5", "art. 5"):
        assert jednostka not in wydruk, jednostka


def test_vat_001_wypisuje_nazwy_aktow_bez_jednostek() -> None:
    _, wydruk = _wydruk("vat", "zwolnienie_limit_wzorzec", "001")
    sekcja = wydruk.split("akty:\n", 1)[1].split("skrot:", 1)[0]
    assert sekcja == "  DU/2004/535\n  DU/2026/1270\n"


def test_pit_001_nie_pokazuje_zaliczki_6021() -> None:
    p, wydruk = _wydruk("pit", "zaliczka_skala", "001")
    assert ("zaliczka", Decimal("6021")) in p.oczekiwane.kwoty  # warunek testu: wynik przykładu
    assert "6021" not in wydruk


@pytest.mark.parametrize(
    ("modul", "regula", "nr"),
    [
        ("zus", "podstawa_preferencyjna", "001"),
        ("zus", "podstawa_preferencyjna", "002"),
        ("vat", "zwolnienie_limit_wzorzec", "001"),
        ("pit", "zaliczka_skala", "001"),
    ],
)
def test_zaslon_nie_wypisuje_opisu_przykladu_ani_sekcji_z_rachunkiem(
    modul: str, regula: str, nr: str
) -> None:
    p, wydruk = _wydruk(modul, regula, nr)
    assert p.opis not in wydruk
    ukryte = re.compile(
        r"^(fakt|podstawa|rachunek|wynik|odmowa|pominiete|dni_wolne|autor|sprawdzenie|uzgodnienie):",
        re.MULTILINE,
    )
    assert ukryte.search(wydruk) is None


def test_skrot_to_sha256_tresci_wydruku_bez_wiersza_skrotu() -> None:
    _, wydruk = _wydruk("zus", "podstawa_preferencyjna", "001")
    tresc, _, skrot = wydruk.rpartition("skrot: ")
    assert hashlib.sha256(tresc.encode("utf-8")).hexdigest() == skrot.strip()


def test_skrot_rozni_sie_miedzy_zus_001_i_002() -> None:
    _, w1 = _wydruk("zus", "podstawa_preferencyjna", "001")
    _, w2 = _wydruk("zus", "podstawa_preferencyjna", "002")
    assert w1.rpartition("skrot: ")[2] != w2.rpartition("skrot: ")[2]


def test_polecenie_zaslon_wypisuje_to_samo_co_funkcja(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["zaslon", "zus/podstawa_preferencyjna/001"]) == 0
    _, wydruk = _wydruk("zus", "podstawa_preferencyjna", "001")
    assert capsys.readouterr().out == wydruk


@pytest.mark.parametrize("id", ["zus/podstawa_preferencyjna/999", "zus/podstawa_preferencyjna"])
def test_polecenie_zaslon_zle_id_daje_kod_2(id: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["zaslon", id]) == 2
    assert capsys.readouterr().err != ""
