"""Gotowość modułu: warunki Z1 do Z7. Z8 potwierdza człowiek linkiem, maszyna go nie sprawdza.

Każdy warunek zwraca opisy braków, a pusta krotka znaczy spełnienie. Warunek bez źródła
dowodu zwraca brak i nie przechodzi po cichu, bo moduł bez dowodu nie może być gotowy.
"""

import tomllib
from collections.abc import Callable
from pathlib import Path

import eliczydlo
from eliczydlo.operacje.deklaracja import WynikKarta, WynikLista
from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.przeniesienie.opis import OpisModulu, TypKolumny
from eliczydlo.przeniesienie.opis import wczytaj as wczytaj_opis
from porownanie import pliki_urzedowe, rozstrzygniecia, stare_operacje
from porownanie.model import Przypadek, Roznica
from porownanie.zapis import wczytaj
from przyklady.format import KATALOG_MODULOW as PRZYKLADY
from przyklady.format import BladPrzykladu, wczytaj_modul

PLIK_PRZYPADKOW = "przypadki.json"
PLIK_ROZNIC = "roznice.json"
Z8_OPIS = "Z8: prywatny golden z pola potwierdza link, tego nie sprawdza maszyna"

# Zamknięta lista modułów. Nazwa spoza listy to błąd wejścia, nie brak warunku.
MODULY: tuple[str, ...] = (
    "rdzen",
    "pit",
    "ryczalt",
    "kpir",
    "vat",
    "faktury",
    "bank",
    "place",
    "zus",
    "ksiegi",
    "cit",
    "pcc",
    "ordynacja",
    "doradca",
)

_PAKIET = Path(eliczydlo.__file__).resolve().parent
OPISY = _PAKIET / "przeniesienie" / "opisy"
LOS_TABEL = _PAKIET / "silnik" / "baza" / "los_tabel.tsv"
FIRMY = Path(__file__).resolve().parent / "firmy"
PLIKI_URZEDOWE = Path(__file__).resolve().parent / "pliki_urzedowe"
MODULY_KODU = _PAKIET / "moduly"
SCHEMATY_WSPOLNE = _PAKIET / "przepisy" / "schematy"

# Spisy starych funkcji i poleceń leżą w repozytorium, a nie w pakiecie, bo są częścią testów przeniesienia.
REPO = Path(__file__).resolve().parents[2]
SPIS_FUNKCJI = REPO / "src" / "tests" / "dane" / "funkcje_przeniesienia.tsv"
SPIS_POLECEN = REPO / "src" / "tests" / "dane" / "polecenia_cli.tsv"

_KWOTOWE = frozenset((TypKolumny.KWOTA, TypKolumny.KWOTA_GR, TypKolumny.KWOTA_WAL))

type Warunek = Callable[[str, Path], tuple[str, ...]]


def sprawdz_modul(modul: str, katalog: Path) -> tuple[str, ...]:
    """Zwraca braki z nazwą warunku na początku, np. `Z3: ...`. Pusta krotka znaczy gotowy moduł."""
    if modul not in MODULY:
        raise ValueError(f"nieznany moduł {modul}")
    wynik: list[str] = []
    for nazwa, warunek in WARUNKI:
        try:
            braki = warunek(modul, katalog)
        except (OSError, ValueError, BladPrzykladu, rozstrzygniecia.BladRozstrzygniecia) as blad:
            # Nieczytelny dowód to brak warunku, a nie wyjątek, żeby lista objęła wszystkie warunki naraz.
            braki = (f"nie da się odczytać dowodu: {blad}",)
        wynik.extend(f"{nazwa}: {brak}" for brak in braki)
    return tuple(wynik)


def _z1(modul: str, katalog: Path) -> tuple[str, ...]:
    """Każda reguła ma przykład ze sprawdzeniem, który trafił do porównania."""
    reguly = _reguly(modul)
    if not reguly:
        return ("moduł nie ma reguł z przykładami",)
    plik = katalog / PLIK_PRZYPADKOW
    if not plik.is_file():
        return (f"brak {PLIK_PRZYPADKOW} w katalogu wykonania",)
    prefiks = f"przyklad:{modul}/"
    pokryte = {
        przypadek.id.removeprefix(prefiks).split("/")[0]
        for przypadek in wczytaj(plik, Przypadek)
        if przypadek.id.startswith(prefiks)
    }
    return tuple(f"reguła {regula} nie ma przykładu ze sprawdzeniem" for regula in reguly if regula not in pokryte)


def _z2(modul: str, katalog: Path) -> tuple[str, ...]:
    """Każda różnica ma rozstrzygnięcie, a rozstrzygnięcia są aktualne."""
    plik = katalog / PLIK_ROZNIC
    if not plik.is_file():
        return (f"brak {PLIK_ROZNIC} w katalogu wykonania",)
    roznice = wczytaj(plik, Roznica)
    rozstrzygniete = rozstrzygniecia.wczytaj(modul)
    braki = [
        f"różnica {roznica.przypadek} {roznica.pole} bez rozstrzygnięcia"
        for roznica in roznice
        if not _rozstrzygnieta(roznica, rozstrzygniete)
    ]
    braki.extend(
        rozstrzygniecia.zastosuj(
            roznice, rozstrzygniete, wczytaj_modul(modul), _przypadki_biegu(katalog, roznice)
        )
    )
    return tuple(braki)


def _przypadki_biegu(katalog: Path, roznice: tuple[Roznica, ...]) -> frozenset[str]:
    """Przypadki, które ten bieg porwnywa: przykłady z pliku przypadków, a w biegu firmy same różnice."""
    plik = katalog / PLIK_PRZYPADKOW
    if plik.is_file():
        return frozenset(p.id for p in wczytaj(plik, Przypadek))
    return frozenset(r.przypadek for r in roznice)


def _z3(modul: str, katalog: Path) -> tuple[str, ...]:
    """Każda stara tabela modułu ma opis, a moduł ma niepuste dane w fikcyjnej firmie."""
    opis = _opis(modul)
    if opis is None:
        return (f"brak opisu opisy/{modul}.toml",)
    opisane = {tabela.stara for tabela in opis.tabele}
    braki = [f"stara tabela {stara} bez opisu" for stara in _stare_tabele(modul) if stara not in opisane]
    if not _ma_dane_w_firmie(modul):
        braki.append("brak niepustych zdarzeń albo pytań w fikcyjnych firmach")
    return tuple(braki)


def _z4(modul: str, katalog: Path) -> tuple[str, ...]:
    """Każda kolumna kwotowa stoi w co najmniej jednej kontroli. Wykrycie zmiany o grosz sprawdza osobny dowód."""
    opis = _opis(modul)
    if opis is None:
        return (f"brak opisu opisy/{modul}.toml",)
    kontrolowane = {kolumna for kontrola in opis.kontrole for kolumna in kontrola.kolumny}
    return tuple(
        f"kwota {tabela.stara}.{kolumna} nie stoi w żadnej kontroli"
        for tabela in opis.tabele
        for kolumna, typ in tabela.kolumny.items()
        if typ in _KWOTOWE and f"{tabela.stara}.{kolumna}" not in kontrolowane
    )


def _z5(modul: str, katalog: Path) -> tuple[str, ...]:
    """Każda stara operacja modułu ma nową albo powód, czemu znika. Spisy są w repozytorium, nie w katalogu wykonania."""
    wiersze = stare_operacje.wczytaj(SPIS_FUNKCJI, SPIS_POLECEN, MODULY)
    return stare_operacje.braki(modul, wiersze, _pola_operacji(), REPO)


def _z6(modul: str, katalog: Path) -> tuple[str, ...]:
    """Pliki do urzędów przechodzą XSD i mają opis, nawet gdy moduł nic nie składa."""
    plik = PLIKI_URZEDOWE / modul / "opis.toml"
    if not plik.is_file():
        return (f"brak opisu pliki_urzedowe/{modul}/opis.toml",)
    return pliki_urzedowe.braki(
        pliki_urzedowe.wczytaj(plik),
        PLIKI_URZEDOWE / modul,
        MODULY_KODU / modul / "schematy",
        SCHEMATY_WSPOLNE,
        _pytania_modulu(modul),
        REPO,
    )


def _z7(modul: str, katalog: Path) -> tuple[str, ...]:
    """Moduł ma `[[blokada_cofniecia]]` w opisie. Kompletności wpisów dla dokumentów nie sprawdza się jeszcze."""
    opis = _opis(modul)
    if opis is None:
        return (f"brak opisu opisy/{modul}.toml",)
    if not opis.blokady_cofniecia:
        return ("brak [[blokada_cofniecia]] w opisie modułu",)
    return ()


WARUNKI: tuple[tuple[str, Warunek], ...] = (
    ("Z1", _z1),
    ("Z2", _z2),
    ("Z3", _z3),
    ("Z4", _z4),
    ("Z5", _z5),
    ("Z6", _z6),
    ("Z7", _z7),
)


def _reguly(modul: str) -> tuple[str, ...]:
    katalog = PRZYKLADY / modul
    if not katalog.is_dir():
        return ()
    return tuple(sorted(p.name for p in katalog.iterdir() if p.is_dir() and (p / "opis.toml").is_file()))


def _rozstrzygnieta(roznica: Roznica, wpisy: tuple[rozstrzygniecia.Rozstrzygniecie, ...]) -> bool:
    return any(
        miejsce.przypadek == roznica.przypadek and miejsce.pole == roznica.pole
        for wpis in wpisy
        for miejsce in wpis.miejsca
    )


def _opis(modul: str) -> OpisModulu | None:
    plik = OPISY / f"{modul}.toml"
    if not plik.is_file():
        return None
    return wczytaj_opis(plik)


def _stare_tabele(modul: str) -> tuple[str, ...]:
    # Pierwszy wiersz to nagłówek: stara|los|nowa|modul|powod. Kolumna `modul` wskazuje moduł ładujący tabelę.
    wiersze = (w.split("|") for w in LOS_TABEL.read_text(encoding="utf-8").splitlines()[1:])
    return tuple(kolumny[0] for kolumny in wiersze if len(kolumny) == 5 and kolumny[3] == modul)


def _pola_operacji() -> dict[str, frozenset[str]]:
    """Nazwy pól każdej operacji rejestru: wejścia, wyniku i potwierdzenia."""
    wynik: dict[str, frozenset[str]] = {}
    for op in REJESTR.wszystkie():
        nazwy = {pole.nazwa for pole in op.pola}
        if isinstance(op.wynik, WynikLista):
            nazwy.update(kolumna.nazwa for kolumna in (*op.wynik.kolumny, *op.wynik.panel))
        elif isinstance(op.wynik, WynikKarta):
            nazwy.update(kolumna.nazwa for kolumna in op.wynik.pola)
        if op.potwierdzenie is not None:
            nazwy.update(kolumna.nazwa for kolumna in op.potwierdzenie.dane)
        wynik[op.klucz] = frozenset(nazwy)
    return wynik


def _pytania_modulu(modul: str) -> frozenset[str]:
    return frozenset(
        str(pytanie["co"])
        for plik in FIRMY.glob(f"*/{modul}.toml")
        for pytanie in tomllib.loads(plik.read_text(encoding="utf-8")).get("pytanie", ())
        if "co" in pytanie
    )


def _ma_dane_w_firmie(modul: str) -> bool:
    for plik in sorted(FIRMY.glob(f"*/{modul}.toml")):
        tab = tomllib.loads(plik.read_text(encoding="utf-8"))
        if tab.get("zdarzenie") or tab.get("pytanie"):
            return True
    return False
