"""Punkty „Przyjęcie” kroku FC-5 dla `ZbiorPrzepisow.brzmienie` na małym katalogu fikcyjnych plików.

Katalog `dane/` jest pusty, bo brzmienia czytane są z `jednostki/` obok niego. Treści są zmyślone,
suma SHA-256 liczona jest z treści w UTF-8, tak jak przy zapisie.
"""

import hashlib
import json
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa

ELI_VAT = "DU/2004/535"
TRESC_1A = "1a. Fikcyjny ustęp dodany od nowego roku."
TRESC_146EF_1 = "1. Fikcyjna stawka wynosi 23 %."


def _wersja(od: str, tresc: str, do: str | None = None) -> str:
    sha256 = hashlib.sha256(tresc.encode("utf-8")).hexdigest()
    linie = [f"od = {od}"]
    if do is not None:
        linie.append(f"do = {do}")
    linie += [
        'eli_tekstu = "DU/2026/1270"',
        f"stan_prawny = {od}",
        f'sha256 = "{sha256}"',
        f"tresc = {json.dumps(tresc, ensure_ascii=False)}",
    ]
    return "[[jednostka.wersja]]\n" + "\n".join(linie) + "\n"


def _jednostka(klucz: str, *wersje: str) -> str:
    return f'[[jednostka]]\njednostka = "{klucz}"\n' + "".join(wersje)


def _katalog(tmp_path: Path, nazwa_pliku: str, tresc_pliku: str) -> Path:
    (tmp_path / "dane").mkdir()
    (tmp_path / "jednostki").mkdir()
    (tmp_path / "jednostki" / nazwa_pliku).write_text(tresc_pliku, encoding="utf-8")
    return tmp_path / "dane"


def _plik_vat(tmp_path: Path) -> Path:
    return _katalog(
        tmp_path,
        "DU-2004-535.toml",
        _jednostka("art. 113 ust. 1a", _wersja("2027-01-01", TRESC_1A))
        + _jednostka("art. 146ef ust. 1", _wersja("2024-01-01", TRESC_146EF_1)),
    )


def _podstawa(jednostka: str) -> Podstawa:
    return Podstawa(eli=ELI_VAT, jednostka=jednostka)


def test_ust_1a_na_31_12_2026_to_brak_brzmienia(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        wczytaj(_plik_vat(tmp_path)).brzmienie(_podstawa("art. 113 ust. 1a"), date(2026, 12, 31))
    assert blad.value.kod == "przepisy.brak_brzmienia"


def test_ust_1a_na_1_01_2027_daje_tresc(tmp_path: Path) -> None:
    brzmienie = wczytaj(_plik_vat(tmp_path)).brzmienie(_podstawa("art. 113 ust. 1a"), date(2027, 1, 1))
    assert brzmienie.tresc == TRESC_1A
    assert brzmienie.jednostka == "art. 113 ust. 1a"
    assert brzmienie.eli_tekstu == "DU/2026/1270"
    assert brzmienie.stan_prawny == date(2027, 1, 1)
    assert brzmienie.sha256 == hashlib.sha256(TRESC_1A.encode("utf-8")).hexdigest()


def test_punkt_z_podstawy_zwraca_caly_ustep(tmp_path: Path) -> None:
    brzmienie = wczytaj(_plik_vat(tmp_path)).brzmienie(
        _podstawa("art. 146ef ust. 1 pkt 1"), date(2025, 6, 1)
    )
    assert brzmienie.jednostka == "art. 146ef ust. 1"
    assert brzmienie.tresc == TRESC_146EF_1
    assert brzmienie.podstawa == _podstawa("art. 146ef ust. 1 pkt 1")


def test_zmiana_znaku_w_tresci_bez_zmiany_sumy_nie_wczytuje_sie(tmp_path: Path) -> None:
    zbior = _plik_vat(tmp_path)
    plik = tmp_path / "jednostki" / "DU-2004-535.toml"
    plik.write_text(plik.read_text(encoding="utf-8").replace("23 %", "24 %"), encoding="utf-8")
    with pytest.raises(ValueError):
        wczytaj(zbior).brzmienie(_podstawa("art. 146ef ust. 1"), date(2025, 6, 1))


def test_jednostki_nie_ma_w_pliku_to_brak_brzmienia(tmp_path: Path) -> None:
    with pytest.raises(Odmowa) as blad:
        wczytaj(_plik_vat(tmp_path)).brzmienie(_podstawa("art. 999"), date(2027, 1, 1))
    assert blad.value.kod == "przepisy.brak_brzmienia"


def test_aktu_bez_pliku_jednostek_to_brak_brzmienia(tmp_path: Path) -> None:
    zbior = _plik_vat(tmp_path)
    with pytest.raises(Odmowa) as blad:
        wczytaj(zbior).brzmienie(Podstawa(eli="DU/1998/887", jednostka="art. 1"), date(2027, 1, 1))
    assert blad.value.kod == "przepisy.brak_brzmienia"


def test_wersja_dziala_do_dnia_wlacznie_a_przed_pierwsza_to_brak(tmp_path: Path) -> None:
    zbior = _katalog(
        tmp_path,
        "DU-2004-535.toml",
        _jednostka(
            "art. 1 ust. 1",
            _wersja("2025-01-01", "1. Treść z roku 2025.", do="2025-12-31"),
            _wersja("2026-01-01", "1. Treść z roku 2026."),
        ),
    )
    przepisy = wczytaj(zbior)
    podstawa = _podstawa("art. 1 ust. 1")
    assert przepisy.brzmienie(podstawa, date(2025, 12, 31)).tresc == "1. Treść z roku 2025."
    assert przepisy.brzmienie(podstawa, date(2026, 1, 1)).tresc == "1. Treść z roku 2026."
    with pytest.raises(Odmowa) as blad:
        przepisy.brzmienie(podstawa, date(2024, 12, 31))
    assert blad.value.kod == "przepisy.brak_brzmienia"


def test_nakladajace_sie_wersje_jednostki_to_blad_wczytania(tmp_path: Path) -> None:
    zbior = _katalog(
        tmp_path,
        "DU-2004-535.toml",
        _jednostka(
            "art. 1 ust. 1",
            _wersja("2025-01-01", "1. Pierwsza.", do="2026-06-30"),
            _wersja("2026-01-01", "1. Druga."),
        ),
    )
    with pytest.raises(ValueError):
        wczytaj(zbior).brzmienie(_podstawa("art. 1 ust. 1"), date(2026, 2, 1))
