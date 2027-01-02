"""Polecenia kontroli przykładów. `zaslon` daje wydruk bez wyniku dla sesji sprawdzającej."""

import argparse
import hashlib
import re
import sys
import tomllib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal
from functools import lru_cache
from pathlib import Path
from types import NoneType
from typing import TYPE_CHECKING, Never, get_args, get_type_hints

from eliczydlo.moduly.spis import wybory
from eliczydlo.przepisy import zbior
from eliczydlo.silnik.kwoty import Zaokraglenie
from eliczydlo.silnik.licz import Przebieg, przebieg
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Podstawa, Przepisy
from eliczydlo.silnik.slad import Ustalenie
from eliczydlo.silnik.wybor import Brak, Wybor
from przyklady.format import (
    KATALOGI,
    KATALOG_MODULOW,
    BladPrzykladu,
    FaktPrzykladu,
    Oczekiwane,
    OpisReguly,
    Przyklad,
    WartoscDanej,
    plik_przykladu,
    rozbij_id,
    wczytaj,
    wczytaj_modul,
    wczytaj_opis,
)
from przyklady.uruchom import (
    PrzepisySledzone,
    PrzepisyZmienione,
    cechy_przykladu,
    krok_zmiany,
    sprawdz,
    sprawdz_wynik,
    typ_danych,
    wybor_katalogu,
    zbuduj_dane,
)

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

# Kod wyjścia dla błędu wejścia, np. nieznanego id, odróżnia go od wydruku bez błędu.
KOD_BLEDU_WEJSCIA = 2
# Kod wyjścia dla przykładów, które nie zgadzają się z `[sprawdzenie]` albo z tekstem aktu.
KOD_BLEDU_KONTROLI = 1

# Moduły z listy zamkniętej w planie. Nazwa spoza listy to błąd wejścia.
MODULY = frozenset(
    {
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
    }
)

# Wykaz aktów pakietu. `plik` w nim jest względny do katalogu podanego w `--teksty`.
AKTY_TOML = Path(__file__).resolve().parent.parent / "eliczydlo" / "przepisy" / "akty.toml"


def zaslon(p: Przyklad, opis: OpisReguly) -> str:
    """Wydruk przykładu bez faktów, podstaw, rachunku, wyniku i autora.

    Opis reguły idzie w całości, bo sam zadaje pytanie, na które sesja ma odpowiedzieć.
    Skrót liczy się z treści wydruku bez wiersza `skrot`, więc każda zmiana danych albo
    opisu daje inny skrót i unieważnia dawne sprawdzenie.
    """
    linie = [
        f"id: {p.id}",
        f"na_dzien: {p.na_dzien.isoformat()}",
        *_sekcja("cechy", [f"{k} = {v}" for k, v in p.cechy.items()]),
        *_sekcja("dane", _wiersze_danych(p.dane)),
        *_sekcja("brak", list(p.brak)),
        f"pytanie: {opis.pytanie}",
        f"dzien: {opis.dzien}",
        *_sekcja("pola", _pary(opis.pola)),
        *_sekcja("kwoty", _pary(opis.kwoty)),
        *_sekcja("ustalenia", _pary(opis.ustalenia)),
        *_sekcja("odmowy", _pary(opis.odmowy)),
        *_sekcja(
            "nieosiagalne",
            [f"{n.klucz}: {n.strona}, {n.powod}" for n in opis.nieosiagalne],
        ),
        *_sekcja(
            "watpliwosc",
            [f"{w.pole} ({w.jednostka}): {w.opis}" for w in opis.watpliwosc],
        ),
        # Same nazwy aktów: sesja wie, które teksty czytać, ale nie widzi, które ustępy są w grze.
        *_sekcja("akty", list(dict.fromkeys(pod.eli for pod in p.podstawy))),
    ]
    tresc = "\n".join(linie) + "\n"
    skrot = hashlib.sha256(tresc.encode("utf-8")).hexdigest()
    return f"{tresc}skrot: {skrot}\n"


def _sekcja(tytul: str, wiersze: Sequence[str]) -> list[str]:
    # Pusta sekcja dostaje myślnik w linii tytułu, żeby brak danych nie wyglądał jak następna sekcja.
    if not wiersze:
        return [f"{tytul}: -"]
    return [f"{tytul}:", *(f"  {w}" for w in wiersze)]


def _pary(mapa: Mapping[str, str]) -> list[str]:
    return [f"{k} = {v}" for k, v in mapa.items()]


def _wiersze_danych(dane: Mapping[str, WartoscDanej], prefiks: str = "") -> list[str]:
    # Wiersze tabeli wypisuje się z numerem, bo wykonawca sprawdza je po pozycji. Lista napisów idzie tak samo.
    wiersze: list[str] = []
    for klucz, wartosc in dane.items():
        wiersze.extend(_wiersze_wartosci(f"{prefiks}{klucz}", wartosc))
    return wiersze


def _wiersze_wartosci(nazwa: str, wartosc: WartoscDanej) -> list[str]:
    # Tabela dostaje kropkę przed kluczami, a pozycja listy numer od zera, tak jak w `przyklady.format`.
    if isinstance(wartosc, Mapping):
        return _wiersze_danych(wartosc, f"{nazwa}.")
    if isinstance(wartosc, tuple):
        wiersze: list[str] = []
        for numer, element in enumerate(wartosc):
            wiersze.extend(_wiersze_wartosci(f"{nazwa}.{numer}", element))
        return wiersze
    return [f"{nazwa} = {_tekst(wartosc)}"]


def _tekst(wartosc: Decimal | bool | date | str) -> str:
    # Wartości logiczne jak w pliku TOML, żeby wydruk nie mieszał ich z napisem „True”.
    if isinstance(wartosc, bool):
        return "true" if wartosc else "false"
    if isinstance(wartosc, date):
        return wartosc.isoformat()
    return str(wartosc)


def _zaslon_id(id: str) -> str:
    modul, regula, _ = rozbij_id(id)
    return zaslon(wczytaj(plik_przykladu(id)), wczytaj_opis(modul, regula))


def bledy_sprawdzenia(p: Przyklad, opis: OpisReguly) -> tuple[str, ...]:
    """Porównuje `[sprawdzenie]` z przykładem: sesję, skrót wydruku, wynik i jednostki.

    Jednostki różne od podstaw są błędem bez `[uzgodnienie]`, bo bez niego nie wiadomo,
    czy sesja czytała inny przepis.
    """
    if p.sprawdzenie is None:
        return ("brak [sprawdzenie]",)
    s = p.sprawdzenie
    bledy: list[str] = []
    if p.autor is None:
        bledy.append("brak [autor]")
    elif s.sesja == p.autor.sesja:
        bledy.append(f"sprawdzenie i autor to ta sama sesja: {s.sesja}")
    skrot = _skrot_wydruku(p, opis)
    if s.skrot != skrot:
        bledy.append(f"skrót {s.skrot} nie zgadza się z wydrukiem zaslon {skrot}")
    bledy.extend(_roznice_wyniku(p.oczekiwane, s.oczekiwane))
    # Zbiory, bo przykład może cytować dwa fragmenty tej samej jednostki.
    jednostki = sorted({f"{pod.eli} {pod.jednostka}" for pod in p.podstawy})
    jednostki_sprawdzenia = sorted(set(s.podstawy))
    if p.uzgodnienie is None and jednostki != jednostki_sprawdzenia:
        bledy.append(
            f"jednostki sprawdzenia {jednostki_sprawdzenia} różnią się od podstaw "
            f"{jednostki}, potrzebne [uzgodnienie]"
        )
    return tuple(bledy)


def bledy_cytatow(
    p: Przyklad,
    teksty: Path,
    wykaz: Mapping[str, tuple[tuple[date | None, str], ...]],
    przepisy: Przepisy,
    zmiany: Mapping[str, tuple[tuple[date, str], ...]] = {},
) -> tuple[str, ...]:
    """Każdy cytat z podstawy ma być w tekście aktu, który obowiązywał w dniu przykładu.

    Przepis zmieniony między dwoma tekstami jednolitymi ma nowe brzmienie tylko w ustawie zmieniającej. Cytat
    może więc pochodzić z jej tekstu, gdy zmiana weszła w życie po stanie tekstu aktu i nie później niż w dniu
    przykładu.

    Tekst bez `stan_prawny` bierze się tylko wtedy, gdy żaden tekst z datą nie obowiązuje tego dnia. Jego stan
    prawny jest nieznany, więc przykład na nim oparty dostaje komunikat o tym, nawet gdy cytat się zgadza.

    Gdy na dzień przykđadu nie ma tekstu, cytat sprawdza się w najbliższym późniejszym tekście, ale tylko dla aktu,
    który jest w podstawach wersji albo terminu z faktu przykładu (`_akty_wersji_faktow`), albo gdy odmowa
    ma kod braku tekstu. Innego aktu bez tekstu na dzień nie wolno przepuścić.
    """
    bledy: list[str] = []
    akty_wersji = _akty_wersji_faktow(p, przepisy)
    for pod in p.podstawy:
        wybrany = _tekst_na_dzien(wykaz.get(pod.eli, ()), p.na_dzien)
        if wybrany is None and (_odmowa_braku_tekstu(p) or pod.eli in akty_wersji):
            # Na dzień nie ma przeczytanego tekstu, a akt tworzy wersję wartości z faktu, więc jego najbliższy późniejszy tekst
            # zastępuje brak. Cytat dalej musi być w tym tekście.
            wybrany = _tekst_najblizszy_pozniejszy(wykaz.get(pod.eli, ()), p.na_dzien)
        if wybrany is None:
            bledy.append(
                f"{pod.eli} {pod.jednostka}: brak tekstu aktu na {p.na_dzien.isoformat()}"
            )
            continue
        plik, stan = wybrany
        if not (teksty / plik).is_file():
            bledy.append(f"{pod.eli}: brak pliku {plik} w {teksty}")
            continue
        zgodny = _normalizuj(pod.cytat) in _tekst_aktu(teksty / plik)
        if stan is not None and not zgodny:
            zgodny = any(
                stan < od <= p.na_dzien and _normalizuj(pod.cytat) in _tekst_aktu(teksty / zmieniajacy)
                for od, zmieniajacy in zmiany.get(pod.eli, ())
            )
        if stan is not None and not zgodny:
            bledy.append(f"{pod.eli} {pod.jednostka}: cytatu nie ma w {plik}")
        elif stan is None and not zgodny:
            bledy.append(
                f"{pod.eli} {pod.jednostka}: cytatu nie ma w {plik}, a stanu prawnego tekstu nie znamy"
            )
        elif stan is None:
            bledy.append(
                f"{pod.eli} {pod.jednostka}: stanu prawnego tekstu {plik} nie znamy, "
                "cytat sprawdzono w tekście bez daty"
            )
    return tuple(bledy)


def czytaj_wykaz_aktow(plik: Path) -> Mapping[str, tuple[tuple[date | None, str], ...]]:
    """Czyta `akty.toml`: dla każdego eli listę (stan prawny albo `None`, plik tekstu).

    Tekst bez `stan_prawny` jest co najwyżej jeden na akt, bo przy kilku nie wiadomo, który obowiązywał.
    """
    with plik.open("rb") as f:
        tab: Mapping[str, object] = tomllib.load(f)
    wykaz: dict[str, tuple[tuple[date | None, str], ...]] = {}
    for akt in _tabele(tab.get("akt", [])):
        eli = _napis_wykazu(akt, "eli")
        teksty = tuple(
            (_data_wykazu(t, "stan_prawny"), _napis_wykazu(t, "plik"))
            for t in _tabele(akt.get("tekst", []))
        )
        if sum(1 for stan, _ in teksty if stan is None) > 1:
            raise ValueError(f"akty.toml: {eli} ma więcej niż jeden tekst bez stan_prawny")
        wykaz[eli] = teksty
    return wykaz


def czytaj_zmiany_aktow(plik: Path) -> Mapping[str, tuple[tuple[date, str], ...]]:
    """Czyta z `akty.toml` zmiany aktu: dzień wejścia zmiany w życie i plik tekstu ustawy zmieniającej.

    `[[akt.zmiana]]` ma `eli` ustawy zmieniającej z tego samego wykazu i dzień `od`.
    """
    wykaz = czytaj_wykaz_aktow(plik)
    with plik.open("rb") as f:
        tab: Mapping[str, object] = tomllib.load(f)
    zmiany: dict[str, tuple[tuple[date, str], ...]] = {}
    for akt in _tabele(tab.get("akt", [])):
        eli = _napis_wykazu(akt, "eli")
        pozycje: list[tuple[date, str]] = []
        for zmiana in _tabele(akt.get("zmiana", [])):
            zmieniajacy = _napis_wykazu(zmiana, "eli")
            od = _data_wykazu(zmiana, "od")
            teksty = wykaz.get(zmieniajacy, ())
            if od is None or not teksty:
                raise ValueError(f"akty.toml: zmiana {eli} przez {zmieniajacy} nie ma dnia albo tekstu w wykazie")
            pozycje.extend((od, plik_tekstu) for _, plik_tekstu in teksty)
        zmiany[eli] = tuple(pozycje)
    return zmiany


def _przyklady(modul: str | None) -> tuple[Przyklad, ...]:
    return tuple(p for m in _moduly(modul) for p in wczytaj_modul(m))


def dotkniete(eli: str, jednostka: str) -> tuple[str, ...]:
    """Id przykładów, których podstawy cytują dokładnie tę jednostkę."""
    return tuple(
        sorted(
            {
                p.id
                for p in _przyklady(None)
                for pod in p.podstawy
                if pod.eli == eli and pod.jednostka == jednostka
            }
        )
    )


def sprawdz_przyklady(modul: str | None, teksty: Path | None) -> tuple[str, ...]:
    """Błędy przykładów jako `id: opis`; pusta krotka znaczy zgodne.

    Każdy katalog z regułą albo wierszem Brak liczy się przez nią. Katalog bez reguły to błąd z nazwą, który
    nie przerywa sprawdzania pozostałych. Wzorzec modułu bez kodu nie jest liczony, patrz `niesprawdzone_katalogi`.
    """
    wykaz = None if teksty is None else czytaj_wykaz_aktow(AKTY_TOML)
    zmiany = {} if teksty is None else czytaj_zmiany_aktow(AKTY_TOML)
    przepisy = zbior.wczytaj()
    bledy: list[str] = []
    for m in _moduly(modul):
        podzial = _podzial_modulu(m)
        bledy.extend(podzial.bledy)
        przyklady = wczytaj_modul(m)
        for wybor, nazwy in podzial.przypisane:
            for p in przyklady:
                if p.id.split("/")[1] in nazwy:
                    # `sprawdz` podpisuje każdy komunikat id przykładu, więc nie dokleja się go drugi raz.
                    bledy.extend(sprawdz(p, wybor, przepisy))
        for p in przyklady:
            _, regula, _ = rozbij_id(p.id)
            bledy.extend(f"{p.id}: {b}" for b in bledy_sprawdzenia(p, wczytaj_opis(m, regula)))
            if teksty is not None and wykaz is not None:
                bledy.extend(f"{p.id}: {b}" for b in bledy_cytatow(p, teksty, wykaz, przepisy, zmiany))
    return tuple(bledy)


def _moduly(modul: str | None) -> tuple[str, ...]:
    if modul is None:
        return tuple(sorted({d.name for k in KATALOGI for d in k.iterdir() if d.name in MODULY}))
    if modul in MODULY:
        return (modul,)
    raise BladPrzykladu(modul, "modul", "nieznany moduł")


def _roznice_wyniku(a: Oczekiwane, b: Oczekiwane) -> list[str]:
    # Wynik, ustalenia i odmowa mają być równe co do kluczy i wartości, bez tolerancji.
    bledy: list[str] = []
    if _odmowa_tekst(a) != _odmowa_tekst(b):
        bledy.append(f"odmowa: przykład {_odmowa_tekst(a)}, sprawdzenie {_odmowa_tekst(b)}")
    if dict(a.kwoty) != dict(b.kwoty):
        bledy.append(f"wynik: przykład {dict(a.kwoty)}, sprawdzenie {dict(b.kwoty)}")
    if dict(a.ustalenia) != dict(b.ustalenia):
        bledy.append(f"ustalenia: przykład {dict(a.ustalenia)}, sprawdzenie {dict(b.ustalenia)}")
    return bledy


def _odmowa_tekst(o: Oczekiwane) -> str:
    if o.odmowa is None:
        return "brak"
    return f"{o.odmowa.kod} pole={o.odmowa.pole}"


def _skrot_wydruku(p: Przyklad, opis: OpisReguly) -> str:
    return zaslon(p, opis).rpartition("skrot: ")[2].strip()


_NAGLOWEK_STRONY = re.compile(
    r"(?:\d{4}-\d{2}-\d{2}\s+)?©\s?Kancelaria Sejmu\s+s\.\s*\d+/\d+(?:\s+\d{4}-\d{2}-\d{2})?"
)
_LACZNIK = re.compile(r"[-\u00ad\u2010\u2011]")


def _normalizuj(tekst: str) -> str:
    # Teksty aktów pochodzą z PDF: wiersz dzieli słowo łącznikiem, nagłówek strony wchodzi w środek zdania, a odstęp
    # bywa zgubiony („niepóźniej”). Porównuje się więc same znaki, bez odstępów, łączników i nagłówków stron.
    bez_naglowkow = _NAGLOWEK_STRONY.sub(" ", tekst)
    return "".join(_LACZNIK.sub("", bez_naglowkow).split())


@lru_cache(maxsize=None)
def _tekst_aktu(plik: Path) -> str:
    # Ten sam akt powtarza się w setkach przykładów, a ustawa ma do kilku megabajtów.
    return _normalizuj(plik.read_text(encoding="utf-8"))


# Kody odmów, które znaczą, że na dzień przykładu nie ma przeczytanego tekstu.
_KODY_BRAKU_TEKSTU = frozenset({"przepisy.brak_wartosci", "przepisy.brak_reguly"})


def _odmowa_braku_tekstu(p: Przyklad) -> bool:
    return p.oczekiwane.odmowa is not None and p.oczekiwane.odmowa.kod in _KODY_BRAKU_TEKSTU


def _akty_wersji_faktow(p: Przyklad, przepisy: Przepisy) -> frozenset[str]:
    """Akty, które są w podstawach wersji wartości, terminu albo komórki tabeli z faktu przykładu.

    Wersja obowiązująca w dniu faktu ma w podstawach akt, który ją wprowadził, więc dane przepisów same
    wskazują, który brak tekstu na dzień jest tym, czego wymaga przykład. Fakt, którego dane nie znają, nic nie wnosi.
    """
    akty: set[str] = set()
    for fakt in p.fakty:
        dzien = p.na_dzien if fakt.dzien is None else fakt.dzien
        try:
            akty.update(pod.eli for pod in _podstawy_faktu(przepisy, fakt, dzien))
        except (KeyError, ValueError, Odmowa):
            continue
    for okres in p.okresy:
        dzien = p.na_dzien if okres.dzien is None else okres.dzien
        try:
            akty.update(pod.eli for pod in przepisy.obowiazuje(okres.klucz, dzien).podstawy)
        except (KeyError, ValueError, Odmowa):
            continue
    return frozenset(akty)


def _podstawy_faktu(przepisy: Przepisy, fakt: FaktPrzykladu, dzien: date) -> tuple[Podstawa, ...]:
    """Podstawy wersji, którą dane podają dla klucza faktu w dniu: termin, wartość, komórka albo wiersz tabeli."""
    klucz = fakt.klucz
    if fakt.czesc is not None:
        return przepisy.termin(klucz, dzien).podstawy
    bazowy, _, reszta = klucz.partition("/")
    if not reszta:
        try:
            return przepisy.wartosc(klucz, dzien).podstawy
        except KeyError:
            # Tabela bez kolumn: fakt niesie kod wiersza, a podstawy bierze tabela na ten dzień. Brak wiersza
            # (`obecny = false`) nie ma czego szukać, więc kod nie jest sprawdzany.
            tabela = przepisy.tabela(klucz, dzien)
            if fakt.obecny:
                tabela.dla_kodu(str(fakt.wartosc))
            return tabela.podstawy
    kod, _, kolumna = reszta.partition("/")
    wiersz = przepisy.tabela(bazowy, dzien).dla_kodu(kod)
    for wartosc in wiersz.wartosci:
        if wartosc.klucz.rpartition("/")[2] == kolumna:
            return wartosc.podstawy
    raise KeyError(f"Wiersz {kod} tabeli {bazowy} nie ma kolumny {kolumna}.")


def _tekst_najblizszy_pozniejszy(
    teksty: tuple[tuple[date | None, str], ...], dzien: date
) -> tuple[str, date] | None:
    """Najstarszy tekst z datą późniejszą niż dzień, bo to jego stan prawny jest najbliższy dniu przykładu."""
    pozniejsze = [(stan, plik) for stan, plik in teksty if stan is not None and stan > dzien]
    if not pozniejsze:
        return None
    stan, plik = min(pozniejsze)
    return plik, stan


def _tekst_na_dzien(
    teksty: tuple[tuple[date | None, str], ...], dzien: date
) -> tuple[str, date | None] | None:
    """Tekst obowiązujący w dniu i jego stan prawny.

    Obowiązuje najnowszy tekst z datą nie późniejszą niż dzień przykładu. Tekst bez daty wchodzi dopiero,
    gdy żaden tekst z datą nie obowiązuje tego dnia, a jego stan prawny to `None`.
    """
    wczesniej: list[tuple[date, str]] = []
    for stan, plik in teksty:
        if stan is not None and stan <= dzien:
            wczesniej.append((stan, plik))
    if wczesniej:
        stan, plik = max(wczesniej)
        return plik, stan
    for stan, plik in teksty:
        if stan is None:
            return plik, None
    return None


def _tabele(v: object) -> list[Mapping[str, object]]:
    if not isinstance(v, list):
        raise ValueError("akty.toml: oczekiwano listy tabel")
    tabele: list[Mapping[str, object]] = []
    for t in v:
        if not isinstance(t, Mapping):
            raise ValueError("akty.toml: oczekiwano tabeli")
        tabele.append(t)
    return tabele


def _napis_wykazu(t: Mapping[str, object], klucz: str) -> str:
    v = t.get(klucz)
    if not isinstance(v, str):
        raise ValueError(f"akty.toml: brak napisu {klucz}")
    return v


def _data_wykazu(t: Mapping[str, object], klucz: str) -> date | None:
    # Brak daty jest dozwolony, ale zły typ to błąd pliku.
    if klucz not in t:
        return None
    v = t[klucz]
    if not isinstance(v, date):
        raise ValueError(f"akty.toml: {klucz} nie jest datą")
    return v


def _sprawdz_polecenie(modul: str | None, teksty: Path | None) -> int:
    try:
        bledy = sprawdz_przyklady(modul, teksty)
        niesprawdzone = niesprawdzone_katalogi(modul)
    except (BladPrzykladu, OSError, ValueError) as blad:
        print(blad, file=sys.stderr)
        return KOD_BLEDU_WEJSCIA
    if niesprawdzone:
        print(f"niesprawdzone katalogi wzorców bez reguły w programie: {len(niesprawdzone)}: {', '.join(niesprawdzone)}")
    for wada in bledy:
        print(wada)
    return KOD_BLEDU_KONTROLI if bledy else 0


def _dotkniete_polecenie(eli: str, jednostka: str) -> int:
    try:
        ids = dotkniete(eli, jednostka)
    except (BladPrzykladu, OSError, ValueError) as blad:
        print(blad, file=sys.stderr)
        return KOD_BLEDU_WEJSCIA
    for id in ids:
        print(id)
    return 0


# Zaokrąglenie do pełnej jednostki od połowy: końcówkę 0,50 trzeba pokazać przy parzystej części całkowitej.
_ZAOKRAGLENIA_JEDNOSTKOWE = frozenset({Zaokraglenie.ZLOTY_OD_50_GR, Zaokraglenie.JEDNOSC_OD_POLOWY})
_KIERUNKI = (1, -1)
_STRONY = ("ponizej", "rowna", "powyzej")
_NAZWY_STRON = {"ponizej": "poniżej", "rowna": "równa", "powyzej": "powyżej"}
_KIERUNEK_NAZWA = {1: "w górę", -1: "w dół"}


def braki_pokrycia[D: DataclassInstance](
    wybor: Wybor[D], opis: OpisReguly, przyklady: tuple[Przyklad, ...], przepisy: Przepisy
) -> tuple[str, ...]:
    """Czego brakuje przykładom reguły.

    Wszystko wylicza maszyna z przebiegu, autor niczego nie wpisuje. Wersje przepisów
    czyta się z `ZbiorPrzepisow`, bo tylko on zna następne okna wartości.
    """
    if not isinstance(przepisy, zbior.ZbiorPrzepisow):
        raise TypeError("pokrycie czyta wersje przepisów, więc potrzebuje ZbiorPrzepisow")
    sledzone = PrzepisySledzone(przepisy)
    biegi = tuple((p, _przebieg_przykladu(p, wybor, sledzone)) for p in przyklady)
    return (
        *_brak_wierszy(wybor, biegi),
        *_brak_odmow(wybor, opis, biegi),
        *_brak_pustych_pol(wybor, opis, przyklady),
        *_brak_stron_porownan(wybor, opis, biegi),
        *_brak_wersji(wybor, opis, przyklady, sledzone, przepisy),
        *_brak_zaokraglen(wybor, biegi),
    )


def braki_wrazliwosci[D](
    wybor: Wybor[D], przyklady: tuple[Przyklad, ...], przepisy: Przepisy
) -> tuple[str, ...]:
    """Każdy odczytany klucz przepisów musi wywracać przykład przy zmianie w obie strony.

    Zmiana idzie o jednostkę: setną dla ułamka, jeden dla reszty. Przykład liczy się tylko,
    gdy przechodzi przed zmianą, bo wtedy to zmiana go wywraca, a nie zły przykład.
    Tabela bez kolumn nie ma wartości do przesunięcia, więc sprawdza ją `_brak_tabel_bez_kolumn`.
    """
    bazowe: dict[str, tuple[str, ...]] = {}
    czytane: dict[str, frozenset[str]] = {}
    odczyty: list[tuple[str, date]] = []
    for p in przyklady:
        sledzone = PrzepisySledzone(przepisy)
        bazowe[p.id] = sprawdz_wynik(p, wybor, sledzone)
        czytane[p.id] = frozenset(klucz for klucz, _ in sledzone.odczyty)
        odczyty.extend(sledzone.odczyty)
    tabele = tuple(dict.fromkeys(klucz for klucz, dzien in odczyty if _bez_kolumn(przepisy, klucz, dzien)))
    braki: list[str] = list(_brak_tabel_bez_kolumn(wybor, przyklady, czytane, bazowe, tabele))
    klucze = tuple(dict.fromkeys(klucz for klucz, _ in odczyty))
    for klucz in _klucze_wrazliwosci(przyklady, klucze, tabele):
        brak_kierunkow = [
            _KIERUNEK_NAZWA[kierunek]
            for kierunek in _KIERUNKI
            if not _wywraca(wybor, przyklady, bazowe, przepisy, klucz, kierunek)
        ]
        if brak_kierunkow:
            braki.append(
                f"{wybor.klucz}: {klucz}: żaden przykład nie wywraca się przy zmianie "
                f"{' i '.join(brak_kierunkow)}"
            )
    return tuple(braki)


def _klucze_wrazliwosci(
    przyklady: tuple[Przyklad, ...], klucze: tuple[str, ...], tabele: tuple[str, ...]
) -> tuple[str, ...]:
    """Klucze, które zmienia się przy wrażliwości: zwykły klucz albo komórka tabeli, której używa przykład.

    Tabelę czytaną jako całość zmienia się przez jej komórki, więc sama nie jest kluczem zmiany.
    Tabela bez kolumn nie ma komórek, więc też nie jest kluczem, a sprawdza ją `_brak_tabel_bez_kolumn`.
    Komórki są w faktach przykładów, bo fakty wymagają każdego klucza, który reguła czyta.
    """
    komorki = tuple(dict.fromkeys(f.klucz for p in przyklady for f in p.fakty if "/" in f.klucz))
    zwykle = (k for k in klucze if k not in tabele and not any(c.startswith(f"{k}/") for c in komorki))
    return (*dict.fromkeys(zwykle), *komorki)


def _bez_kolumn(przepisy: Przepisy, klucz: str, dzien: date) -> bool:
    # Klucz z ukośnikiem to komórka, a klucz bez tabeli to KeyError. Wiersz tabeli z kolumnami ma wartości.
    if "/" in klucz:
        return False
    try:
        tabela = przepisy.tabela(klucz, dzien)
    except (KeyError, ValueError, Odmowa):
        return False
    return not any(wiersz.wartosci for wiersz in tabela.wiersze)


# Tabele bez kolumn, których reguła nie odrzuca kodem spoza tabeli. Kod bierze z wyliczenia, które test zgodności
# trzyma w tabeli, więc brak kodu kończy się wyjątkiem KeyError, a nie odmową przebiegu.
TABELY_BEZ_KODU_SPOZA = frozenset({"vat.wylaczenia_zwolnienia"})


def _brak_tabel_bez_kolumn[D](
    wybor: Wybor[D],
    przyklady: tuple[Przyklad, ...],
    czytane: Mapping[str, frozenset[str]],
    bazowe: Mapping[str, tuple[str, ...]],
    tabele: tuple[str, ...],
) -> list[str]:
    """Wrażliwość tabeli bez kolumn z przebiegu: przykład z kodem w tabeli i przykład z kodem spoza niej.

    Tabela bez kolumn nie ma wartości do przesunięcia. Przykład z kodem w tabeli czyta ją i przechodzi bez
    odmowy. Przykład z kodem spoza tabeli czyta ją i kończy się odmową, bo reguła odrzuca nieznany kod. Liczy
    się tylko przykład, który przechodzi przed zmianą kodu, czyli zgodny ze swoim zapisem.
    """
    braki: list[str] = []
    for tabela in tabele:
        zgodne = [p for p in przyklady if tabela in czytane[p.id] and bazowe[p.id] == ()]
        if not any(p.oczekiwane.odmowa is None for p in zgodne):
            braki.append(f"{wybor.klucz}: {tabela}: brak przykładu z kodem, który jest w tabeli")
        if tabela not in TABELY_BEZ_KODU_SPOZA and not any(p.oczekiwane.odmowa is not None for p in zgodne):
            braki.append(f"{wybor.klucz}: {tabela}: brak przykładu z kodem, którego nie ma w tabeli")
    return braki


def _wywraca[D](
    wybor: Wybor[D],
    przyklady: tuple[Przyklad, ...],
    bazowe: Mapping[str, tuple[str, ...]],
    przepisy: Przepisy,
    klucz: str,
    kierunek: int,
) -> bool:
    zmienione = PrzepisyZmienione(przepisy, klucz, kierunek)
    return any(
        bazowe[p.id] == () and sprawdz_wynik(p, wybor, zmienione) != () for p in przyklady
    )


def _przebieg_przykladu[D](p: Przyklad, wybor: Wybor[D], przepisy: Przepisy) -> Przebieg:
    dane = zbuduj_dane(typ_danych(wybor), p.dane, p.brak)
    return przebieg(
        wybor, dane, cechy=cechy_przykladu(p), na_dzien=p.na_dzien, przepisy=przepisy
    )


def _brak_wierszy[D](
    wybor: Wybor[D], biegi: tuple[tuple[Przyklad, Przebieg], ...]
) -> list[str]:
    braki: list[str] = []
    for numer, wiersz in enumerate(wybor.wiersze, start=1):
        if any(wynik.wiersz == numer for _, wynik in biegi):
            continue
        if isinstance(wiersz, Brak):
            braki.append(f"{wybor.klucz}: brak przykładu dla braku {wiersz.kod} (wiersz {numer})")
        else:
            braki.append(f"{wybor.klucz}: brak przykładu dla wiersza {numer}")
    return braki


def _brak_odmow[D](
    wybor: Wybor[D], opis: OpisReguly, biegi: tuple[tuple[Przyklad, Przebieg], ...]
) -> list[str]:
    kody = {wynik.odmowa.kod for _, wynik in biegi if wynik.odmowa is not None}
    return [
        f"{wybor.klucz}: brak przykładu z odmową {kod}"
        for kod in opis.odmowy
        if kod not in kody
    ]


def _brak_pustych_pol[D: DataclassInstance](
    wybor: Wybor[D], opis: OpisReguly, przyklady: tuple[Przyklad, ...]
) -> list[str]:
    typ = typ_danych(wybor)
    wskazowki = get_type_hints(typ)
    braki: list[str] = []
    for pole in fields(typ):
        # Pole spoza opis.toml nie dotyczy reguły, więc nie wymaga przykładu z pustym polem.
        if pole.name not in opis.pola or NoneType not in get_args(wskazowki[pole.name]):
            continue
        if not any(pole.name in p.brak for p in przyklady):
            braki.append(f"{wybor.klucz}: brak przykładu, w którym pole {pole.name} jest puste")
    return braki


def _porownanie(u: Ustalenie) -> tuple[str, Decimal, Decimal] | None:
    """Strona, odległość i krok porównania. Porównanie dat idzie po dniach, kwot po jednostce."""
    if len(u.dni) == 2:
        lewy, prawy = u.dni
        odleglosc = Decimal(abs((lewy - prawy).days))
        return _strona(lewy, prawy), odleglosc, Decimal(1)
    if len(u.skladniki) == 2:
        lewa, prawa = u.skladniki
        # Składniki o różnych jednostkach to informacja, np. lata i złote, a nie porównanie kwot.
        if lewa.jednostka != prawa.jednostka:
            return None
        odleglosc = abs(lewa.wartosc - prawa.wartosc)
        return _strona(lewa.wartosc, prawa.wartosc), odleglosc, krok_zmiany(lewa.jednostka)
    return None


def _strona[T: (Decimal, date)](lewa: T, prawa: T) -> str:
    if lewa < prawa:
        return "ponizej"
    if lewa == prawa:
        return "rowna"
    return "powyzej"


def _brak_stron_porownan[D](
    wybor: Wybor[D], opis: OpisReguly, biegi: tuple[tuple[Przyklad, Przebieg], ...]
) -> list[str]:
    # Klucz porównania to część klucza przed pierwszą kropką, .
    pokryte: set[tuple[str, str]] = set()
    grupy: list[str] = []
    for _, wynik in biegi:
        for u in wynik.ustalenia:
            porownanie = _porownanie(u)
            if porownanie is None:
                continue
            grupa = u.klucz.partition(".")[0]
            if grupa not in grupy:
                grupy.append(grupa)
            strona, odleglosc, krok = porownanie
            if strona == "rowna" or odleglosc <= krok:
                pokryte.add((grupa, strona))
    nieosiagalne = {(n.klucz, n.strona) for n in opis.nieosiagalne}
    braki: list[str] = []
    for grupa in grupy:
        for strona in _STRONY:
            if (grupa, strona) in pokryte or (grupa, strona) in nieosiagalne:
                continue
            braki.append(
                f"{wybor.klucz}: {grupa}: brak przykładu, w którym lewa strona jest "
                f"{_NAZWY_STRON[strona]} prawej"
            )
    return braki


def _brak_wersji[D](
    wybor: Wybor[D],
    opis: OpisReguly,
    przyklady: tuple[Przyklad, ...],
    sledzone: PrzepisySledzone,
    przepisy: zbior.ZbiorPrzepisow,
) -> list[str]:
    braki: list[str] = []
    for klucz in dict.fromkeys(k for k, _ in sledzone.odczyty):
        okna = sorted(przepisy.wersje(klucz), key=lambda okno: okno.od)
        # Pierwsza wersja to początek wpisu, a zmianą jest dopiero kolejna i tylko od startu reguły.
        for okno in okna[1:]:
            if okno.od <= wybor.od:
                continue
            if not _para_przed_i_po(opis, przyklady, okno.od):
                braki.append(
                    f"{wybor.klucz}: {klucz}: brak pary przykładów z tymi samymi danymi "
                    f"przed zmianą {okno.od:%d.%m.%Y} i po niej"
                )
    return braki


def _para_przed_i_po(opis: OpisReguly, przyklady: tuple[Przyklad, ...], zmiana: date) -> bool:
    # Przy okresie przykład po zmianie wystarczy od pierwszego dnia, bo jego koniec leży dalej.
    okresowy = opis.dzien == "koniec_okresu"
    przed = [p for p in przyklady if p.na_dzien == zmiana - timedelta(days=1)]
    po = [
        p
        for p in przyklady
        if (p.na_dzien >= zmiana if okresowy else p.na_dzien == zmiana)
    ]
    return any(_rowne_poza_datami(a, b) for a in przed for b in po)


def _rowne_poza_datami(a: Przyklad, b: Przyklad) -> bool:
    return a.cechy == b.cechy and a.brak == b.brak and _bez_dat(a.dane) == _bez_dat(b.dane)


def _bez_dat(dane: Mapping[str, WartoscDanej]) -> dict[str, WartoscDanej]:
    # Daty wypadają na każdym poziomie, także w tabeli zagnieżdżonej w polu (np. `miesiac`) i w liście tabel.
    return {klucz: _bez_dat_wartosci(wartosc) for klucz, wartosc in dane.items() if not isinstance(wartosc, date)}


def _bez_dat_wartosci(wartosc: WartoscDanej) -> WartoscDanej:
    if isinstance(wartosc, Mapping):
        return _bez_dat(wartosc)
    if isinstance(wartosc, tuple):
        # Daty w liście to pola typu data, więc wypadają tak samo jak w polach bez listy.
        return tuple(_bez_dat_wartosci(w) for w in wartosc if not isinstance(w, date))
    return wartosc


def _brak_zaokraglen[D](
    wybor: Wybor[D], biegi: tuple[tuple[Przyklad, Przebieg], ...]
) -> list[str]:
    # Pre-zaokrągleniową kwotę niesie pierwszy składnik kwoty zaokrąglonej.
    wartosci = [
        kwota.skladniki[0].wartosc
        for _, wynik in biegi
        for kwota in wynik.kwoty
        if kwota.zaokraglenie in _ZAOKRAGLENIA_JEDNOSTKOWE and kwota.skladniki
    ]
    if not wartosci:
        return []
    czesci = [
        (x - x.to_integral_value(rounding=ROUND_FLOOR), int(x.to_integral_value(rounding=ROUND_FLOOR)))
        for x in wartosci
    ]
    braki: list[str] = []
    if not any(Decimal("0.40") <= ulamek < Decimal("0.50") for ulamek, _ in czesci):
        braki.append(
            f"{wybor.klucz}: brak przykładu z końcówką od 0,40 do poniżej 0,50 zaokrąglenia do jednostki"
        )
    if not any(ulamek == Decimal("0.50") and calkowita % 2 == 0 for ulamek, calkowita in czesci):
        braki.append(
            f"{wybor.klucz}: brak przykładu z równo 0,50 przy parzystej części całkowitej"
        )
    return braki


# Wzorce, których reguła w programie jeszcze nie powstała, choć moduł ma już kod. Katalog z tej listy jest
# wypisywany jako niesprawdzony. Gdy reguła powstanie, kontrola każe go stąd usunąć, więc nie zostanie pominięty.
WZORCE_BEZ_REGULY = frozenset(
    {
        "pit/prog_zaliczki",
        "pit/termin_zaliczki_miesiecznej",
        "pit/zaliczka_skala",
        "vat/zwolnienie_limit_wzorzec",
        "zus/podstawa_preferencyjna",
    }
)


@dataclass(frozen=True, slots=True)
class _Podzial:
    """Katalogi jednego modułu: przypisane do wyborów, błędy i katalogi wzorców bez kodu."""

    # Każdy wybór z nazwami jego katalogów, także pustą, gdy żaden katalog go nie wskazuje.
    przypisane: tuple[tuple[Wybor[Never], tuple[str, ...]], ...]
    bledy: tuple[str, ...]
    niesprawdzone: tuple[str, ...]


def _podzial_modulu(modul: str) -> _Podzial:
    """Dzieli katalogi modułu na przypisane do wyborów, błędne i niesprawdzone.

    Wzorzec modułu, którego kodu nie ma, nie jest błędem: jego regułą jest test, a nie program. Tak samo
    wzorzec z `WZORCE_BEZ_REGULY`. Każdy inny katalog bez reguły to błąd z jego nazwą, a nie wyjątek, żeby kontrola sprawdziła też pozostałe katalogi.
    """
    wybory_mod = tuple(w for w in wybory() if w.klucz.partition(".")[0] == modul)
    nazwy: dict[str, list[str]] = {w.klucz: [] for w in wybory_mod}
    bledy: list[str] = []
    niesprawdzone: list[str] = []
    for nazwa, korzenie in _katalogi_modulu(modul):
        if not wybory_mod:
            if KATALOG_MODULOW in korzenie:
                bledy.append(f"{modul}/{nazwa}: moduł nie ma kodu, a katalog jest w src/przyklady")
            else:
                niesprawdzone.append(f"{modul}/{nazwa}")
            continue
        czeka = f"{modul}/{nazwa}" in WZORCE_BEZ_REGULY
        try:
            wybor = wybor_katalogu(nazwa, wybory_mod)
        except ValueError as blad:
            if czeka and KATALOG_MODULOW not in korzenie:
                niesprawdzone.append(f"{modul}/{nazwa}")
            else:
                bledy.append(f"{modul}/{nazwa}: {blad}")
            continue
        if czeka:
            bledy.append(f"{modul}/{nazwa}: reguła już jest, usuń katalog z WZORCE_BEZ_REGULY")
        nazwy[wybor.klucz].append(nazwa)
    return _Podzial(
        przypisane=tuple((w, tuple(nazwy[w.klucz])) for w in wybory_mod),
        bledy=tuple(bledy),
        niesprawdzone=tuple(niesprawdzone),
    )


def niesprawdzone_katalogi(modul: str | None) -> tuple[str, ...]:
    """Katalogi wzorców bez reguły w programie, których kontrola nie liczy. Wypisuje je polecenie, nie błąd."""
    return tuple(n for m in _moduly(modul) for n in _podzial_modulu(m).niesprawdzone)


def wybory_modulu(modul: str) -> Iterator[tuple[Wybor[Never], OpisReguly, tuple[Przyklad, ...]]]:
    """Wybory modułu z sumą opisów i przykładów ich katalogów.

    Wybór bez katalogu dostaje pusty opis i puste przykłady, więc pokrycie zgłasza jego brak.
    Błąd katalogu to wyjątek, bo pokrycie i testy modułu mają się wywrócić.
    """
    podzial = _podzial_modulu(modul)
    if podzial.bledy:
        raise ValueError("; ".join(podzial.bledy))
    przyklady = wczytaj_modul(modul)
    for wybor, nazwy in podzial.przypisane:
        na_katalogi = tuple(p for p in przyklady if p.id.split("/")[1] in nazwy)
        yield wybor, _suma_opisow(modul, nazwy), na_katalogi


def _katalogi_modulu(modul: str) -> tuple[tuple[str, tuple[Path, ...]], ...]:
    """Nazwy katalogów przykładów modułu z korzeniami, w których leżzą: wzorcami, programem albo obydwoma."""
    korzenie: dict[str, list[Path]] = {}
    for k in KATALOGI:
        if (k / modul).is_dir():
            for d in (k / modul).iterdir():
                if d.is_dir() and d.name != "__pycache__":
                    korzenie.setdefault(d.name, []).append(k)
    return tuple((nazwa, tuple(k)) for nazwa, k in sorted(korzenie.items()))


def _suma_opisow(modul: str, katalogi: Sequence[str]) -> OpisReguly:
    """Suma opisów katalogów jednego wyboru, którą pokrycie czyta jak opis jednej reguły."""
    if not katalogi:
        return OpisReguly(
            pytanie="", dzien="", pola={}, kwoty={}, ustalenia={}, odmowy={}, nieosiagalne=(), watpliwosc=()
        )
    opisy = [wczytaj_opis(modul, k) for k in katalogi]
    dni = {o.dzien for o in opisy}
    if len(dni) > 1:
        raise ValueError(f"Katalogi {', '.join(katalogi)} mają różne dni odczytu: {sorted(dni)}.")
    return OpisReguly(
        pytanie=" / ".join(dict.fromkeys(o.pytanie for o in opisy)),
        dzien=opisy[0].dzien,
        pola=_zlacz([o.pola for o in opisy]),
        kwoty=_zlacz([o.kwoty for o in opisy]),
        ustalenia=_zlacz([o.ustalenia for o in opisy]),
        odmowy=_zlacz([o.odmowy for o in opisy]),
        nieosiagalne=tuple(n for o in opisy for n in o.nieosiagalne),
        watpliwosc=tuple(w for o in opisy for w in o.watpliwosc),
    )


def _zlacz(slowniki: Sequence[Mapping[str, str]]) -> dict[str, str]:
    # Ten sam klucz w dwóch katalogach może mieć inny opis, np. pole dla innej formy. Zachowujemy oba.
    wynik: dict[str, list[str]] = {}
    for slownik in slowniki:
        for klucz, tekst in slownik.items():
            teksty = wynik.setdefault(klucz, [])
            if tekst not in teksty:
                teksty.append(tekst)
    return {klucz: "; ".join(teksty) for klucz, teksty in wynik.items()}


def _pokrycie_modulu(modul: str) -> tuple[str, ...]:
    przepisy = zbior.wczytaj()
    braki: list[str] = []
    for wybor, opis, na_regule in wybory_modulu(modul):
        braki.extend(braki_pokrycia(wybor, opis, na_regule, przepisy))
        braki.extend(braki_wrazliwosci(wybor, na_regule, przepisy))
    return tuple(braki)


def _pokrycie_polecenie(modul: str) -> int:
    try:
        braki = _pokrycie_modulu(modul)
    except (BladPrzykladu, OSError, ValueError) as blad:
        print(blad, file=sys.stderr)
        return KOD_BLEDU_WEJSCIA
    for linia in braki:
        print(linia)
    # Kod 1 znaczy, że kontrola coś znalazła, a kod 0, że pokrycie jest pełne.
    return 1 if braki else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m przyklady.kontrola")
    polecenia = parser.add_subparsers(dest="polecenie", required=True)
    zaslon_parser = polecenia.add_parser("zaslon", help="wypisz przykład bez wyniku")
    zaslon_parser.add_argument("id", help="id przykładu, np. zus/podstawa_preferencyjna/001")
    pokrycie_parser = polecenia.add_parser("pokrycie", help="wypisz braki pokrycia i wrażliwości modułu")
    pokrycie_parser.add_argument("--modul", required=True, help="nazwa modułu, np. pcc")
    sprawdz_parser = polecenia.add_parser("sprawdz", help="porównaj [sprawdzenie] i cytaty")
    sprawdz_parser.add_argument("--modul", help="tylko ten moduł, np. zus")
    sprawdz_parser.add_argument("--teksty", type=Path, help="katalog z tekstami aktów, np. /root/akty-eli")
    dotkniete_parser = polecenia.add_parser("dotkniete", help="przykłady cytujące jednostkę")
    dotkniete_parser.add_argument("--eli", required=True, help="np. DU/1998/887")
    dotkniete_parser.add_argument("--jednostka", required=True, help='np. "art. 18a ust. 1"')
    args = parser.parse_args(argv)
    if args.polecenie == "pokrycie":
        return _pokrycie_polecenie(args.modul)
    if args.polecenie == "sprawdz":
        return _sprawdz_polecenie(args.modul, args.teksty)
    if args.polecenie == "dotkniete":
        return _dotkniete_polecenie(args.eli, args.jednostka)

    id: str = args.id
    try:
        wydruk = _zaslon_id(id)
    except (BladPrzykladu, OSError) as blad:
        print(blad, file=sys.stderr)
        return KOD_BLEDU_WEJSCIA
    sys.stdout.write(wydruk)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
