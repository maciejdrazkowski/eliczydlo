"""Kształt pliku przykładu reguły: odczyt TOML, typy wartości i zgodność z opis.toml."""

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

# Wzorce z rozdziału 3 leżą w testach, przykłady modułów w pakiecie. Id ma być tylko w jednym z nich.
KATALOG_WZORCOW = Path(__file__).resolve().parent.parent / "tests" / "przyklady" / "wzorce"
KATALOG_MODULOW = Path(__file__).resolve().parent
KATALOGI = (KATALOG_WZORCOW, KATALOG_MODULOW)

# Nazwy dnia odczytu takie same jak `czytaj_na` w rejestrze faktów.
DZIEN_OPISU = frozenset(
    {
        "dzien_zdarzenia",
        "koniec_okresu",
        "poczatek_roku_podatkowego",
        "koniec_roku_podatkowego",
        "poczatek_roku_obrotowego",
        "dzien_bilansowy",
    }
)
STRONY_NIEOSIAGALNE = frozenset(
    {"ponizej", "rowna", "powyzej", "koncowka_od_040", "koncowka_050"}
)
CECHY = frozenset({"forma", "ksiega", "opodatkowanie", "vat"})
PRZYKLAD_KLUCZE = frozenset(
    {
        "opis",
        "na_dzien",
        "cechy",
        "dane",
        "brak",
        "dni_wolne",
        "fakt",
        "okres",
        "podstawa",
        "rachunek",
        "pominiete",
        "wynik",
        "ustalenia",
        "odmowa",
        "autor",
        "sprawdzenie",
        "uzgodnienie",
    }
)
OPIS_KLUCZE = frozenset(
    {"pytanie", "dzien", "pola", "kwoty", "ustalenia", "odmowy"}
)
OPIS_OPCJONALNE = frozenset({"nieosiagalne", "watpliwosc"})

#: Napis zapisu kwoty albo liczby. W `[dane]` taki napis zostaje napisem; typ pola w regule decyduje, czy to liczba.
KWOTA_NAPISU = re.compile(r"-?\d+(\.\d+)?")

WartoscPrzykladu = Decimal | bool | date | str
# Pole dataclassy to pojedyncza tabela, pole listy to lista tabel.
type WartoscDanej = Decimal | bool | date | str | Mapping[str, WartoscDanej] | tuple[WartoscDanej, ...]


class BladPrzykladu(Exception):
    """Błąd kształtu przykładu. `pole` wskazuje miejsce w pliku, np. `dane.dochod`."""

    def __init__(self, id: str, pole: str, opis: str) -> None:
        super().__init__(f"{id}: {pole}: {opis}")
        self.id = id
        self.pole = pole
        self.opis = opis


@dataclass(frozen=True, slots=True)
class FaktPrzykladu:
    id: str
    klucz: str
    wartosc: WartoscPrzykladu
    dzien: date | None
    czesc: str | None
    podstawy: tuple[int, ...]
    # Dla tabeli bez kolumn: `False` potwierdza, że wiersz z kodem na dzień przykładu w tabeli nie ma.
    obecny: bool = True


@dataclass(frozen=True, slots=True)
class OkresPrzykladu:
    """Obowiązywanie okresu na dzień przykładu: `[[okres]]` z kluczem, którego wartością jest bool."""

    id: str
    klucz: str
    wartosc: bool
    dzien: date | None
    podstawy: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PodstawaPrzykladu:
    eli: str
    jednostka: str
    cytat: str
    tekst: str | None


@dataclass(frozen=True, slots=True)
class KrokRachunku:
    krok: str
    dzialanie: str
    z: tuple[str, ...]
    wynik: WartoscPrzykladu
    podstawy: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PominietaDana:
    pole: str
    powod: str
    podstawy: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class OdmowaPrzykladu:
    kod: str
    pole: str | None
    z: tuple[str, ...]
    podstawy: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Oczekiwane:
    kwoty: tuple[tuple[str, Decimal], ...]
    ustalenia: tuple[tuple[str, date | bool | str], ...]
    odmowa: OdmowaPrzykladu | None


@dataclass(frozen=True, slots=True)
class Autor:
    sesja: str
    dzien: date


@dataclass(frozen=True, slots=True)
class Sprawdzenie:
    sesja: str
    dzien: date
    skrot: str
    podstawy: tuple[str, ...]
    rachunek: str
    oczekiwane: Oczekiwane


@dataclass(frozen=True, slots=True)
class Uzgodnienie:
    sesja: str
    powod: str


@dataclass(frozen=True, slots=True)
class Przyklad:
    id: str
    opis: str
    na_dzien: date
    cechy: Mapping[str, str]
    dane: Mapping[str, WartoscDanej]
    brak: tuple[str, ...]
    dni_wolne: tuple[date, ...]
    fakty: tuple[FaktPrzykladu, ...]
    okresy: tuple[OkresPrzykladu, ...]
    podstawy: tuple[PodstawaPrzykladu, ...]
    pominiete: tuple[PominietaDana, ...]
    rachunek: tuple[KrokRachunku, ...]
    oczekiwane: Oczekiwane
    autor: Autor | None
    sprawdzenie: Sprawdzenie | None
    uzgodnienie: Uzgodnienie | None


@dataclass(frozen=True, slots=True)
class Nieosiagalne:
    klucz: str
    strona: str
    powod: str


@dataclass(frozen=True, slots=True)
class Watpliwosc:
    pole: str
    jednostka: str
    opis: str


@dataclass(frozen=True, slots=True)
class OpisReguly:
    pytanie: str
    dzien: str
    pola: Mapping[str, str]
    kwoty: Mapping[str, str]
    ustalenia: Mapping[str, str]
    odmowy: Mapping[str, str]
    nieosiagalne: tuple[Nieosiagalne, ...]
    watpliwosc: tuple[Watpliwosc, ...]


def wczytaj(plik: Path) -> Przyklad:
    """Czyta jeden przykład i sprawdza go wobec `opis.toml` z tego samego katalogu."""
    id = f"{plik.parent.parent.name}/{plik.parent.name}/{plik.stem}"
    tab = _toml(id, plik)
    opis = _czytaj_opis(id, plik.parent / "opis.toml")
    _klucze(id, "", tab, frozenset({"opis", "na_dzien", "cechy"}), PRZYKLAD_KLUCZE)

    cechy_tab = _tabela(id, "cechy", tab["cechy"])
    _klucze(id, "cechy", cechy_tab, CECHY)
    cechy = {k: _napis(id, f"cechy.{k}", v) for k, v in cechy_tab.items()}

    dane = {
        k: _dana(id, f"dane.{k}", v)
        for k, v in _tabela(id, "dane", tab.get("dane", {})).items()
    }
    brak = _napisy(id, "brak", tab.get("brak", []))
    for pole in brak:
        if pole in dane:
            raise BladPrzykladu(id, f"brak.{pole}", "pole jest i w [dane], i w brak")

    dni_wolne = tuple(
        _data(id, "dni_wolne", d) for d in _lista(id, "dni_wolne", tab.get("dni_wolne", []))
    )
    podstawy = tuple(
        _podstawa(id, f"podstawa.{n}", t)
        for n, t in enumerate(_tablice(id, "podstawa", tab.get("podstawa", [])), start=1)
    )
    liczba = len(podstawy)
    fakty = tuple(
        _fakt(id, f"fakt.{n}", t, liczba)
        for n, t in enumerate(_tablice(id, "fakt", tab.get("fakt", [])), start=1)
    )
    okresy = tuple(
        _okres(id, f"okres.{n}", t, liczba)
        for n, t in enumerate(_tablice(id, "okres", tab.get("okres", [])), start=1)
    )
    # Fakt i okres dzielą jedną przestrzeń id, bo w `z` obie nazwy są źródłami `fakt.<id>` i `okres.<id>`.
    _unikalne(id, "fakt.id", [*(f.id for f in fakty), *(o.id for o in okresy)])
    napisowe = _ustalenia_napisowe(tab.get("ustalenia", {}))
    rachunek = tuple(
        _krok(id, f"rachunek.{n}", t, liczba, napisowe)
        for n, t in enumerate(_tablice(id, "rachunek", tab.get("rachunek", [])), start=1)
    )
    _unikalne(id, "rachunek.krok", [k.krok for k in rachunek])
    pominiete = tuple(
        _pominieta(id, f"pominiete.{n}", t, liczba)
        for n, t in enumerate(_tablice(id, "pominiete", tab.get("pominiete", [])), start=1)
    )

    ma_wynik = "wynik" in tab
    ma_ustalenia = "ustalenia" in tab
    kwoty = tuple(
        (k, _kwota(id, f"wynik.{k}", v))
        for k, v in _tabela(id, "wynik", tab.get("wynik", {})).items()
    )
    ustalenia = tuple(
        (k, _ustalenie(id, f"ustalenia.{k}", v))
        for k, v in _tabela(id, "ustalenia", tab.get("ustalenia", {})).items()
    )
    odmowa = (
        _odmowa(id, "odmowa", _tabela(id, "odmowa", tab["odmowa"]), liczba)
        if "odmowa" in tab
        else None
    )
    if odmowa is not None and (ma_wynik or ma_ustalenia):
        pole = "wynik" if ma_wynik else "ustalenia"
        raise BladPrzykladu(id, pole, "[wynik] i [ustalenia] nie łączą się z [odmowa]")
    if odmowa is None and not ma_wynik and not ma_ustalenia:
        raise BladPrzykladu(id, "wynik", "brak [wynik], [ustalenia] i [odmowa]")

    autor = _autor(id, tab["autor"]) if "autor" in tab else None
    sprawdzenie = (
        _sprawdzenie(id, tab["sprawdzenie"]) if "sprawdzenie" in tab else None
    )
    uzgodnienie = _uzgodnienie(id, tab["uzgodnienie"]) if "uzgodnienie" in tab else None

    _zgodnosc_z_opisem(id, opis, dane, brak, kwoty, ustalenia, odmowa)

    return Przyklad(
        id=id,
        opis=_napis(id, "opis", tab["opis"]),
        na_dzien=_data(id, "na_dzien", tab["na_dzien"]),
        cechy=cechy,
        dane=dane,
        brak=brak,
        dni_wolne=dni_wolne,
        fakty=fakty,
        okresy=okresy,
        podstawy=podstawy,
        pominiete=pominiete,
        rachunek=rachunek,
        oczekiwane=Oczekiwane(kwoty=kwoty, ustalenia=ustalenia, odmowa=odmowa),
        autor=autor,
        sprawdzenie=sprawdzenie,
        uzgodnienie=uzgodnienie,
    )


def rozbij_id(id: str) -> tuple[str, str, str]:
    """Dzieli id `modul/regula/nr`. Zły kształt to błąd wejścia, nie błąd programu."""
    czesci = id.split("/")
    if len(czesci) != 3 or not all(czesci) or ".." in czesci:
        raise BladPrzykladu(
            id, "id", "oczekiwano modul/regula/nr, np. zus/podstawa_preferencyjna/001"
        )
    modul, regula, nr = czesci
    return modul, regula, nr


def plik_przykladu(id: str, katalogi: tuple[Path, ...] = KATALOGI) -> Path:
    """Plik przykładu o danym id; brak albo dwa pliki o tym samym id to błąd."""
    modul, regula, nr = rozbij_id(id)
    return _jedno_miejsce(id, Path(modul) / regula / f"{nr}.toml", katalogi)


def wczytaj_opis(
    modul: str, regula: str, katalogi: tuple[Path, ...] = KATALOGI
) -> OpisReguly:
    """Czyta `opis.toml` reguły `<modul>/<regula>` z jednego z `katalogi`."""
    id = f"{modul}/{regula}"
    return _czytaj_opis(id, _jedno_miejsce(id, Path(modul) / regula / "opis.toml", katalogi))


def wczytaj_modul(modul: str, katalogi: tuple[Path, ...] = KATALOGI) -> tuple[Przyklad, ...]:
    """Czyta przykłady modułu z wszystkich `katalogi`, posortowane według id.

    To samo id w dwóch miejscach jest błędem, bo wynik zależałby od kolejności odczytu.
    """
    pliki = [p for k in katalogi for p in (k / modul).glob("*/*.toml") if p.stem != "opis"]
    przyklady = sorted((wczytaj(p) for p in pliki), key=lambda p: p.id)
    for poprzedni, nastepny in zip(przyklady, przyklady[1:], strict=False):
        if poprzedni.id == nastepny.id:
            raise BladPrzykladu(nastepny.id, "id", "to samo id jest w wzorcach i w przykładach modułu")
    return tuple(przyklady)


def _jedno_miejsce(id: str, wzgledna: Path, katalogi: tuple[Path, ...]) -> Path:
    znalezione = [k / wzgledna for k in katalogi if (k / wzgledna).is_file()]
    if len(znalezione) > 1:
        raise BladPrzykladu(id, "id", "to samo id jest w wzorcach i w przykładach modułu")
    if not znalezione:
        raise BladPrzykladu(id, wzgledna.name, "brak pliku")
    return znalezione[0]


def _czytaj_opis(id: str, plik: Path) -> OpisReguly:
    tab = _toml(id, plik)
    _klucze(id, "", tab, OPIS_KLUCZE, OPIS_OPCJONALNE)
    dzien = _napis(id, "dzien", tab["dzien"])
    if dzien not in DZIEN_OPISU:
        raise BladPrzykladu(id, "dzien", f"nieznany dzień odczytu: {dzien}")
    odmowy = _mapa_napisow(id, "odmowy", tab["odmowy"])
    return OpisReguly(
        pytanie=_napis(id, "pytanie", tab["pytanie"]),
        dzien=dzien,
        pola=_mapa_napisow(id, "pola", tab["pola"]),
        kwoty=_mapa_napisow(id, "kwoty", tab["kwoty"]),
        ustalenia=_mapa_napisow(id, "ustalenia", tab["ustalenia"]),
        odmowy=odmowy,
        nieosiagalne=tuple(
            _nieosiagalne(id, f"nieosiagalne.{n}", t)
            for n, t in enumerate(
                _tablice(id, "nieosiagalne", tab.get("nieosiagalne", [])), start=1
            )
        ),
        watpliwosc=tuple(
            _watpliwosc(id, f"watpliwosc.{n}", t)
            for n, t in enumerate(
                _tablice(id, "watpliwosc", tab.get("watpliwosc", [])), start=1
            )
        ),
    )


def _zgodnosc_z_opisem(
    id: str,
    opis: OpisReguly,
    dane: Mapping[str, WartoscDanej],
    brak: tuple[str, ...],
    kwoty: tuple[tuple[str, Decimal], ...],
    ustalenia: tuple[tuple[str, date | bool | str], ...],
    odmowa: OdmowaPrzykladu | None,
) -> None:
    for pole in (*dane, *brak):
        if pole not in opis.pola:
            raise BladPrzykladu(id, f"dane.{pole}", "pola nie ma w opis.toml")
    for pole in opis.pola:
        if pole not in dane and pole not in brak:
            raise BladPrzykladu(
                id, f"dane.{pole}", "pole z opis.toml nie ma w [dane] ani w brak"
            )
    for klucz, _ in kwoty:
        if klucz not in opis.kwoty:
            raise BladPrzykladu(id, f"wynik.{klucz}", "klucza nie ma w opis.toml")
    for klucz, _ in ustalenia:
        if klucz not in opis.ustalenia:
            raise BladPrzykladu(id, f"ustalenia.{klucz}", "klucza nie ma w opis.toml")
    if odmowa is not None and odmowa.kod not in opis.odmowy:
        raise BladPrzykladu(id, "odmowa.kod", "kodu nie ma w opis.toml")


def _fakt(id: str, pole: str, t: Mapping[str, object], liczba: int) -> FaktPrzykladu:
    _klucze(
        id,
        pole,
        t,
        frozenset({"id", "klucz", "wartosc", "podstawy"}),
        frozenset({"dzien", "czesc", "obecny"}),
    )
    obecny = _obecny(id, pole, t)
    klucz = _napis(id, f"{pole}.klucz", t["klucz"])
    wartosc = _skalar(id, f"{pole}.wartosc", t["wartosc"])
    if "obecny" in t:
        # `obecny` dotyczy tylko tabeli bez kolumn: kod wiersza jest wtedy napisem, a klucz nie wskazuje komórki ani terminu.
        if "/" in klucz or "czesc" in t:
            raise BladPrzykladu(id, f"{pole}.obecny", "obecny dotyczy tabeli bez kolumn, a nie komórki ani terminu")
        if not obecny and not isinstance(wartosc, str):
            raise BladPrzykladu(id, f"{pole}.wartosc", "przy obecny = false wartością jest kod wiersza, napis")
    return FaktPrzykladu(
        id=_napis(id, f"{pole}.id", t["id"]),
        klucz=klucz,
        wartosc=wartosc,
        dzien=_data(id, f"{pole}.dzien", t["dzien"]) if "dzien" in t else None,
        czesc=_napis(id, f"{pole}.czesc", t["czesc"]) if "czesc" in t else None,
        podstawy=_numery_podstaw(id, f"{pole}.podstawy", t["podstawy"], liczba),
        obecny=obecny,
    )


def _obecny(id: str, pole: str, t: Mapping[str, object]) -> bool:
    if "obecny" not in t:
        return True
    wartosc = t["obecny"]
    if not isinstance(wartosc, bool):
        raise BladPrzykladu(id, f"{pole}.obecny", "obecny ma wartość true albo false, np. obecny = false")
    return wartosc


def _okres(id: str, pole: str, t: Mapping[str, object], liczba: int) -> OkresPrzykladu:
    _klucze(
        id,
        pole,
        t,
        frozenset({"id", "klucz", "wartosc", "podstawy"}),
        frozenset({"dzien"}),
    )
    wartosc = t["wartosc"]
    if not isinstance(wartosc, bool):
        raise BladPrzykladu(id, f"{pole}.wartosc", "okres ma wartość true albo false, np. wartosc = true")
    return OkresPrzykladu(
        id=_napis(id, f"{pole}.id", t["id"]),
        klucz=_napis(id, f"{pole}.klucz", t["klucz"]),
        wartosc=wartosc,
        dzien=_data(id, f"{pole}.dzien", t["dzien"]) if "dzien" in t else None,
        podstawy=_numery_podstaw(id, f"{pole}.podstawy", t["podstawy"], liczba),
    )


def _podstawa(id: str, pole: str, t: Mapping[str, object]) -> PodstawaPrzykladu:
    _klucze(id, pole, t, frozenset({"eli", "jednostka", "cytat"}), frozenset({"tekst"}))
    return PodstawaPrzykladu(
        eli=_napis(id, f"{pole}.eli", t["eli"]),
        jednostka=_napis(id, f"{pole}.jednostka", t["jednostka"]),
        cytat=_napis(id, f"{pole}.cytat", t["cytat"]),
        tekst=_napis(id, f"{pole}.tekst", t["tekst"]) if "tekst" in t else None,
    )


def _ustalenia_napisowe(ustalenia: object) -> frozenset[str]:
    """Nazwy ustaleń zapisanych w [ustalenia] jako napis, np. numer rachunku."""
    if not isinstance(ustalenia, Mapping):
        return frozenset()
    return frozenset(k for k, v in ustalenia.items() if isinstance(v, str))


def _krok(
    id: str, pole: str, t: Mapping[str, object], liczba: int, napisowe: frozenset[str]
) -> KrokRachunku:
    _klucze(
        id,
        pole,
        t,
        frozenset({"krok", "dzialanie", "z", "wynik", "podstawy"}),
    )
    krok = _napis(id, f"{pole}.krok", t["krok"])
    dzialanie = _napis(id, f"{pole}.dzialanie", t["dzialanie"])
    surowy = t["wynik"]
    # Ustalenie napisowe zostaje napisem, nawet gdy zapisano same cyfry, bo porównuje się je dokładnie jak napis.
    wynik: WartoscPrzykladu
    if dzialanie == "ustal" and krok in napisowe and isinstance(surowy, str):
        wynik = surowy
    else:
        wynik = _skalar(id, f"{pole}.wynik", surowy)
    return KrokRachunku(
        krok=krok,
        dzialanie=dzialanie,
        z=_napisy(id, f"{pole}.z", t["z"]),
        wynik=wynik,
        podstawy=_numery_podstaw(id, f"{pole}.podstawy", t["podstawy"], liczba),
    )


def _pominieta(
    id: str, pole: str, t: Mapping[str, object], liczba: int
) -> PominietaDana:
    _klucze(id, pole, t, frozenset({"pole", "powod", "podstawy"}))
    return PominietaDana(
        pole=_napis(id, f"{pole}.pole", t["pole"]),
        powod=_napis(id, f"{pole}.powod", t["powod"]),
        podstawy=_numery_podstaw(id, f"{pole}.podstawy", t["podstawy"], liczba),
    )


def _odmowa(
    id: str, pole: str, t: Mapping[str, object], liczba: int
) -> OdmowaPrzykladu:
    _klucze(id, pole, t, frozenset({"kod", "z", "podstawy"}), frozenset({"pole"}))
    return OdmowaPrzykladu(
        kod=_napis(id, f"{pole}.kod", t["kod"]),
        pole=_napis(id, f"{pole}.pole", t["pole"]) if "pole" in t else None,
        z=_napisy(id, f"{pole}.z", t["z"]),
        podstawy=_numery_podstaw(id, f"{pole}.podstawy", t["podstawy"], liczba),
    )


def _sprawdzenie(id: str, t: object) -> Sprawdzenie:
    tab = _tabela(id, "sprawdzenie", t)
    _klucze(
        id,
        "sprawdzenie",
        tab,
        frozenset({"sesja", "dzien", "skrot", "podstawy", "rachunek"}),
        frozenset({"wynik", "ustalenia", "odmowa"}),
    )
    if "odmowa" in tab and ("wynik" in tab or "ustalenia" in tab):
        raise BladPrzykladu(id, "sprawdzenie.odmowa", "nie łączy się z wynikiem")
    if "odmowa" not in tab and "wynik" not in tab and "ustalenia" not in tab:
        raise BladPrzykladu(id, "sprawdzenie.wynik", "brak wyniku, ustaleń i odmowy")
    odmowa: OdmowaPrzykladu | None = None
    if "odmowa" in tab:
        odmowa_tab = _tabela(id, "sprawdzenie.odmowa", tab["odmowa"])
        _klucze(id, "sprawdzenie.odmowa", odmowa_tab, frozenset({"kod"}), frozenset({"pole"}))
        odmowa = OdmowaPrzykladu(
            kod=_napis(id, "sprawdzenie.odmowa.kod", odmowa_tab["kod"]),
            pole=_napis(id, "sprawdzenie.odmowa.pole", odmowa_tab["pole"])
            if "pole" in odmowa_tab
            else None,
            z=(),
            podstawy=(),
        )
    kwoty = tuple(
        (k, _kwota(id, f"sprawdzenie.wynik.{k}", v))
        for k, v in _tabela(id, "sprawdzenie.wynik", tab.get("wynik", {})).items()
    )
    ustalenia = tuple(
        (k, _ustalenie(id, f"sprawdzenie.ustalenia.{k}", v))
        for k, v in _tabela(id, "sprawdzenie.ustalenia", tab.get("ustalenia", {})).items()
    )
    return Sprawdzenie(
        sesja=_napis(id, "sprawdzenie.sesja", tab["sesja"]),
        dzien=_data(id, "sprawdzenie.dzien", tab["dzien"]),
        skrot=_napis(id, "sprawdzenie.skrot", tab["skrot"]),
        podstawy=_napisy(id, "sprawdzenie.podstawy", tab["podstawy"]),
        rachunek=_napis(id, "sprawdzenie.rachunek", tab["rachunek"]),
        oczekiwane=Oczekiwane(kwoty=kwoty, ustalenia=ustalenia, odmowa=odmowa),
    )


def _autor(id: str, t: object) -> Autor:
    tab = _tabela(id, "autor", t)
    _klucze(id, "autor", tab, frozenset({"sesja", "dzien"}))
    return Autor(
        sesja=_napis(id, "autor.sesja", tab["sesja"]),
        dzien=_data(id, "autor.dzien", tab["dzien"]),
    )


def _uzgodnienie(id: str, t: object) -> Uzgodnienie:
    tab = _tabela(id, "uzgodnienie", t)
    _klucze(id, "uzgodnienie", tab, frozenset({"sesja", "powod"}))
    return Uzgodnienie(
        sesja=_napis(id, "uzgodnienie.sesja", tab["sesja"]),
        powod=_napis(id, "uzgodnienie.powod", tab["powod"]),
    )


def _nieosiagalne(id: str, pole: str, t: Mapping[str, object]) -> Nieosiagalne:
    _klucze(id, pole, t, frozenset({"klucz", "strona", "powod"}))
    strona = _napis(id, f"{pole}.strona", t["strona"])
    if strona not in STRONY_NIEOSIAGALNE:
        raise BladPrzykladu(id, f"{pole}.strona", f"nieznana strona: {strona}")
    return Nieosiagalne(
        klucz=_napis(id, f"{pole}.klucz", t["klucz"]),
        strona=strona,
        powod=_napis(id, f"{pole}.powod", t["powod"]),
    )


def _watpliwosc(id: str, pole: str, t: Mapping[str, object]) -> Watpliwosc:
    _klucze(id, pole, t, frozenset({"pole", "jednostka", "opis"}))
    return Watpliwosc(
        pole=_napis(id, f"{pole}.pole", t["pole"]),
        jednostka=_napis(id, f"{pole}.jednostka", t["jednostka"]),
        opis=_napis(id, f"{pole}.opis", t["opis"]),
    )


def _toml(id: str, plik: Path) -> Mapping[str, object]:
    try:
        with plik.open("rb") as f:
            return tomllib.load(f)
    except FileNotFoundError as blad:
        raise BladPrzykladu(id, plik.name, "brak pliku") from blad
    except tomllib.TOMLDecodeError as blad:
        raise BladPrzykladu(id, plik.name, f"niepoprawny TOML: {blad}") from blad


def _klucze(
    id: str,
    prefiks: str,
    tab: Mapping[str, object],
    wymagane: frozenset[str],
    opcjonalne: frozenset[str] = frozenset(),
) -> None:
    for klucz in tab:
        if klucz not in wymagane and klucz not in opcjonalne:
            raise BladPrzykladu(id, _pole(prefiks, klucz), "nieznane pole")
    for klucz in sorted(wymagane):
        if klucz not in tab:
            raise BladPrzykladu(id, _pole(prefiks, klucz), "brak pola")


def _pole(prefiks: str, klucz: str) -> str:
    return f"{prefiks}.{klucz}" if prefiks else klucz


def _tabela(id: str, pole: str, v: object) -> Mapping[str, object]:
    if not isinstance(v, Mapping):
        raise BladPrzykladu(id, pole, "oczekiwano tabeli")
    return v


def _tablice(id: str, pole: str, v: object) -> list[Mapping[str, object]]:
    return [_tabela(id, pole, t) for t in _lista(id, pole, v)]


def _lista(id: str, pole: str, v: object) -> list[object]:
    if not isinstance(v, list):
        raise BladPrzykladu(id, pole, "oczekiwano listy")
    return v


def _napis(id: str, pole: str, v: object) -> str:
    if not isinstance(v, str) or not v.strip():
        raise BladPrzykladu(id, pole, "oczekiwano niepustego napisu")
    return v


def _napisy(id: str, pole: str, v: object) -> tuple[str, ...]:
    return tuple(_napis(id, pole, x) for x in _lista(id, pole, v))


def _mapa_napisow(id: str, pole: str, v: object) -> Mapping[str, str]:
    return {k: _napis(id, f"{pole}.{k}", x) for k, x in _tabela(id, pole, v).items()}


def _data(id: str, pole: str, v: object) -> date:
    if isinstance(v, datetime) or not isinstance(v, date):
        raise BladPrzykladu(id, pole, "oczekiwano daty")
    return v


def _numery_podstaw(
    id: str, pole: str, v: object, liczba: int
) -> tuple[int, ...]:
    numery: list[int] = []
    for n in _lista(id, pole, v):
        if not isinstance(n, int) or isinstance(n, bool):
            raise BladPrzykladu(id, pole, "numer podstawy musi być liczbą całkowitą")
        if not 1 <= n <= liczba:
            raise BladPrzykladu(id, pole, f"podstawy {n} nie ma w tym przykładzie")
        numery.append(n)
    return tuple(numery)


def _unikalne(id: str, pole: str, klucze: list[str]) -> None:
    if len(set(klucze)) != len(klucze):
        raise BladPrzykladu(id, pole, "powtórzony klucz")


def _skalar(id: str, pole: str, v: object) -> Decimal | bool | date | str:
    """Wynik i fakt: napis z liczbą staje się `Decimal`, bo kwoty w plikach są zapisane jako napisy."""
    if isinstance(v, bool):
        return v
    if isinstance(v, datetime):
        raise BladPrzykladu(id, pole, "oczekiwano daty bez godziny")
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        return Decimal(v) if KWOTA_NAPISU.fullmatch(v) else v
    if isinstance(v, int | float):
        raise BladPrzykladu(id, pole, "liczba musi być zapisana jako napis")
    raise BladPrzykladu(id, pole, "niedozwolona wartość")


def _kwota(id: str, pole: str, v: object) -> Decimal:
    if isinstance(v, str) and KWOTA_NAPISU.fullmatch(v):
        return Decimal(v)
    raise BladPrzykladu(id, pole, "kwota musi być napisem z liczbą")


def _ustalenie(id: str, pole: str, v: object) -> date | bool | str:
    if isinstance(v, bool | str):
        return v
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    raise BladPrzykladu(id, pole, "ustalenie musi być bool, datą albo napisem")


def _dana(id: str, pole: str, v: object) -> WartoscDanej:
    # Napis zostaje napisem, bo numer taki jak REGON nie jest kwotą. Czy pole jest liczbą, ustala typ reguły.
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return _lista_danych(id, pole, v)
    if isinstance(v, Mapping):
        return _wiersz(id, pole, v)
    return _skalar(id, pole, v)


def _lista_danych(id: str, pole: str, v: list[object]) -> tuple[WartoscDanej, ...]:
    """Lista w `[dane]` to same tabele, same napisy albo same daty. Mieszanka to błąd z nazwą pola.

    Liczba bez cudzysłowu też jest błędem, bo kwoty i liczby w pliku zapisuje się napisem.
    """
    rodzaje = {_rodzaj_elementu(w) for w in v}
    if len(rodzaje) > 1:
        raise BladPrzykladu(id, pole, "lista ma same tabele, same napisy albo same daty, nie mieszankę")
    if not rodzaje:
        return ()
    (rodzaj,) = rodzaje
    if rodzaj == "tabela":
        return tuple(_wiersz(id, f"{pole}.{n}", w) for n, w in enumerate(v, start=1))
    if rodzaj == "napis":
        return tuple(w for w in v if isinstance(w, str))
    if rodzaj == "data":
        return tuple(w for w in v if isinstance(w, date))
    raise BladPrzykladu(id, pole, "element listy ma być tabelą, napisem albo datą; liczba bez cudzysłowu jest błędem")


def _rodzaj_elementu(w: object) -> str:
    if isinstance(w, Mapping):
        return "tabela"
    if isinstance(w, str):
        return "napis"
    if isinstance(w, date) and not isinstance(w, datetime):
        return "data"
    return "inny"


def _wiersz(id: str, pole: str, v: object) -> Mapping[str, WartoscDanej]:
    return {k: _dana(id, f"{pole}.{k}", w) for k, w in _tabela(id, pole, v).items()}


def rozwin_pole_odmowy(dane: Mapping[str, WartoscDanej], brak: tuple[str, ...], pole: str) -> tuple[str, ...]:
    """Pole odmowy jako ścieżka w `[dane]`, np. `koszty.0.rodzaj` albo `wydatki.0.orzeczenie`.

    Gdy pierwszej części nie ma w `[dane]` ani w `brak`, a jest tabela `[dane.polecenie]`, pole szuka się w niej.
    Dotyczy to też braku odpowiedzi w poleceniu, bo wówczas klucza w tabeli też nie ma. Tak zapisuje się reguły,
    których dane niosą polecenie, np. dekret, gdzie pozycje leżą w poleceniu.
    """
    czesci = tuple(pole.split("."))
    if czesci[0] not in dane and czesci[0] not in brak and isinstance(dane.get("polecenie"), Mapping):
        return ("polecenie", *czesci)
    return czesci
