"""Podział testów na nowy i stary zakres.

Nowe testy leżą w katalogach z `NOWE_KATALOGI` albo są wymienione w `NOWE_PLIKI`.
Wszystko inne należy do starego zakresu, który ładuje `tests.stare_fikstury`.
"""

from pathlib import Path

NOWE_KATALOGI: tuple[str, ...] = (
    "silnik",
    "przepisy",
    "moduly",
    "operacje",
    "przyklady",
    "atrapy",
    "strona",
    "okno",
    "przeniesienie",
    "porownanie",
)

NOWE_PLIKI: tuple[str, ...] = (
    "test_granice_silnika.py",
    # Testy workflow CI i narzędzia `uzycie_starego` nie importują starego kodu, tylko czytają tekst i napisy.
    "test_grupa_yml.py",
    "test_scripts_uzycie_starego.py",
    # Testy nowych modułów i skryptów. Nie importują starego kodu wprost. `akty_eli` importuje `sprawdz_przepisy`
    # dopiero w gałęzi `main zmiany`, której te testy nie wywołują.
    "sekrety/test_sekrety.py",
    "sekrety/test_sekrety_bledy.py",
    "test_okno_plik.py",
    "test_okno_przegladarka.py",
    "test_przeniesienie_dowod.py",
    "test_strona_kopia.py",
    "test_scripts_akty_eli.py",
    "test_scripts_akty_eli_zmiany.py",
    "test_scripts_brzmienia.py",
    "test_scripts_jednostki.py",
    "test_scripts_kolejnosc_galezi.py",
    "test_scripts_los_testow.py",
    "test_scripts_pokrycie_kwot.py",
    "test_scripts_przenies_zbior.py",
    "test_scripts_zakres_kroku.py",
    "test_sciezki_prywatne.py",
    # Karty i sposoby doradcy, mapa prawa, zmiany ustaw i dane ryczałtu czytają tylko nowy kod i skrypty.
    "scripts/test_karta_b01.py",
    "scripts/test_karty_doradcy.py",
    "test_licencje_czcionek.py",
    "test_mapa_prawa.py",
    "test_raport_ustawy.py",
    "test_ryczalt_dane.py",
    "test_scripts_sposoby_doradcy.py",
    "test_scripts_zmiany_ustawy.py",
)

_KATALOG_TESTOW = Path(__file__).resolve().parent


def czy_nowy(sciezka: Path) -> bool:
    """Czy plik albo katalog testów należy do nowego zakresu.

    Ścieżka spoza katalogu testów jest stara: nie ma tam nowych testów,
    a stare fikstury wolno ładować tylko dla starego zakresu."""
    try:
        wzgledna = sciezka.resolve().relative_to(_KATALOG_TESTOW)
    except ValueError:
        return False
    if wzgledna.parts and wzgledna.parts[0] in NOWE_KATALOGI:
        return True
    return wzgledna.as_posix() in NOWE_PLIKI
