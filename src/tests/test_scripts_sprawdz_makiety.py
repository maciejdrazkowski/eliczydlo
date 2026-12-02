"""Sprawdzarka kotwicy makiet — czy w ogóle łapie rozjazd.

Makiety leżą poza gitem (`.gitignore` blokuje `*.png`), więc jedynym
śladem ich tożsamości jest manifest z sumami SHA-256. Sprawdzarka, która
przepuszcza podmieniony plik, jest gorsza niż jej brak — dawałaby fałszywe
poczucie, że ustalenia o makietach nadal dotyczą tych samych obrazów.

Testy budują własny, miniaturowy katalog makiet w `tmp_path`, a nie
dotykają prawdziwej serii: bieg testów ma być niezależny od tego, czy na
danej maszynie te 42 MB obrazów w ogóle są.
"""

from __future__ import annotations

import hashlib
import importlib.util
import struct
import zlib
from pathlib import Path
from types import ModuleType

import pytest

#: `scripts/` celowo NIE jest pakietem (`pyproject.toml`, sekcja `[tool
#: .mypy]` wyklucza ten katalog — to narzędzia deweloperskie, nie kod
#: programu). Ładowanie po ścieżce jest ceną za to rozdzielenie; zwykły
#: `import` wciągnąłby katalog wykluczony z kontroli typów z powrotem do
#: grafu zależności testów.
SCIEZKA_SKRYPTU = Path(__file__).resolve().parent.parent / "scripts" / "sprawdz_makiety.py"


def _zaladuj_skrypt() -> ModuleType:
    specyfikacja = importlib.util.spec_from_file_location("sprawdz_makiety", SCIEZKA_SKRYPTU)
    assert specyfikacja is not None and specyfikacja.loader is not None
    modul = importlib.util.module_from_spec(specyfikacja)
    specyfikacja.loader.exec_module(modul)
    return modul


sprawdz_makiety = _zaladuj_skrypt()


def _png(szerokosc: int, wysokosc: int, wypelnienie: bytes = b"\x00") -> bytes:
    """Najmniejszy poprawny PNG o zadanych wymiarach.

    Prawdziwe makiety ważą po ~1,2 MB. Test potrzebuje wyłącznie tego, co
    czyta sprawdzarka: sygnatury, nagłówka IHDR z wymiarami i bajtów, które
    da się zahaszować. `wypelnienie` pozwala zrobić dwa pliki o tych samych
    wymiarach i różnej zawartości.
    """

    def kawalek(typ: bytes, dane: bytes) -> bytes:
        naglowek = typ + dane
        return struct.pack(">I", len(dane)) + naglowek + struct.pack(">I", zlib.crc32(naglowek))

    ihdr = struct.pack(">IIBBBBB", szerokosc, wysokosc, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + kawalek(b"IHDR", ihdr)
        + kawalek(b"IDAT", zlib.compress(wypelnienie))
        + kawalek(b"IEND", b"")
    )


def _katalog_makiet(tmp_path: Path, pliki: dict[str, bytes]) -> tuple[Path, Path]:
    """Buduje katalog z obrazami i pasującym do nich manifestem."""
    katalog = tmp_path / "prezentacja"
    katalog.mkdir()
    wiersze = []
    for nazwa, zawartosc in pliki.items():
        (katalog / nazwa).write_bytes(zawartosc)
        szerokosc, wysokosc = struct.unpack(">II", zawartosc[16:24])
        suma = hashlib.sha256(zawartosc).hexdigest()
        wiersze.append(f"| {nazwa} | {szerokosc}×{wysokosc} | Widok | {suma} | 2026-08-27 | APPROVE |")

    manifest = katalog / "00_MANIFEST.md"
    manifest.write_text(
        "# Manifest testowy\n\n"
        "| Plik | Wymiary | Aktywny widok | SHA-256 | Data | Werdykt |\n"
        "|---|---:|---|---|---|---|\n" + "\n".join(wiersze) + "\n",
        encoding="utf-8",
    )
    return katalog, manifest


def test_zgodny_katalog_nie_ma_zastrzezen(tmp_path: Path):
    katalog, manifest = _katalog_makiet(
        tmp_path, {"01-pulpit.png": _png(1672, 941), "02-bank.png": _png(1536, 1024)}
    )
    assert sprawdz_makiety.sprawdz(katalog, manifest) == []


def test_podmieniona_zawartosc_jest_wykryta(tmp_path: Path):
    """Powód istnienia całej sprawdzarki: ten sam wymiar, inne piksele."""
    katalog, manifest = _katalog_makiet(tmp_path, {"01-pulpit.png": _png(1672, 941)})
    (katalog / "01-pulpit.png").write_bytes(_png(1672, 941, wypelnienie=b"\xff" * 32))

    zastrzezenia = sprawdz_makiety.sprawdz(katalog, manifest)
    assert len(zastrzezenia) == 1
    assert "inna zawartość" in zastrzezenia[0]


def test_zmiana_samych_wymiarow_jest_wykryta(tmp_path: Path):
    katalog, manifest = _katalog_makiet(tmp_path, {"01-pulpit.png": _png(1672, 941)})
    (katalog / "01-pulpit.png").write_bytes(_png(1280, 720))

    zastrzezenia = sprawdz_makiety.sprawdz(katalog, manifest)
    assert any("inne wymiary" in z for z in zastrzezenia)


def test_brak_pliku_z_manifestu_jest_wykryty(tmp_path: Path):
    katalog, manifest = _katalog_makiet(tmp_path, {"01-pulpit.png": _png(1672, 941)})
    (katalog / "01-pulpit.png").unlink()

    assert sprawdz_makiety.sprawdz(katalog, manifest) == ["01-pulpit.png: wpis w manifescie, brak pliku"]


def test_plik_spoza_manifestu_jest_wykryty(tmp_path: Path):
    """Dołożony obraz bez wpisu to makieta, o której manifest milczy."""
    katalog, manifest = _katalog_makiet(tmp_path, {"01-pulpit.png": _png(1672, 941)})
    (katalog / "99-podrzucony.png").write_bytes(_png(800, 600))

    zastrzezenia = sprawdz_makiety.sprawdz(katalog, manifest)
    assert zastrzezenia == ["99-podrzucony.png: plik w katalogu, brak wpisu w manifescie"]


def test_plik_ktory_nie_jest_png_jest_wykryty(tmp_path: Path):
    katalog, manifest = _katalog_makiet(tmp_path, {"01-pulpit.png": _png(1672, 941)})
    (katalog / "01-pulpit.png").write_bytes("to nie jest PNG, tylko tekst udający obraz".encode())

    zastrzezenia = sprawdz_makiety.sprawdz(katalog, manifest)
    assert any("to nie jest plik PNG" in z for z in zastrzezenia)


def test_pusty_manifest_konczy_sie_odmowa_a_nie_cicha_zgoda(tmp_path: Path):
    """Manifest bez sum przepuściłby wszystko — to musi być błąd, nie OK."""
    katalog = tmp_path / "prezentacja"
    katalog.mkdir()
    manifest = katalog / "00_MANIFEST.md"
    manifest.write_text("# Manifest bez tabeli\n", encoding="utf-8")

    zastrzezenia = sprawdz_makiety.sprawdz(katalog, manifest)
    assert len(zastrzezenia) == 1
    assert "ani jednego wiersza z sumą" in zastrzezenia[0]


def test_brak_manifestu_konczy_sie_odmowa(tmp_path: Path):
    zastrzezenia = sprawdz_makiety.sprawdz(tmp_path, tmp_path / "00_MANIFEST.md")
    assert len(zastrzezenia) == 1
    assert "brak manifestu" in zastrzezenia[0]


@pytest.mark.parametrize(
    "wzorzec, przyklad",
    [
        (
            "WIERSZ_GLOWNY",
            "| 11-a.png | 1672×941 | Księgowość / Środki trwałe | "
            + "d" * 64
            + " | 2026-08-27 19:53:30 | APPROVE |",
        ),
        (
            "WIERSZ_PLANSZY",
            "| 00-plansza.png | pełna prezentacja 01–32 | 1540×2092 | " + "8" * 64 + " |",
        ),
    ],
)
def test_oba_uklady_tabel_manifestu_sa_czytane(wzorzec: str, przyklad: str):
    """Manifest ma dwie tabele o różnej kolejności kolumn — obie się liczą."""
    dopasowanie = getattr(sprawdz_makiety, wzorzec).search(przyklad)
    assert dopasowanie is not None
    assert dopasowanie["plik"].endswith(".png")
    assert len(dopasowanie["suma"]) == 64
