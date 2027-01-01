"""Operacje przeniesienia ksiąg: sprawdzenie, zgoda, przełączenie, cofnięcie i odtworzenie kopii.

Wszystkie działają bez otwartej firmy, bo przełączenie zmienia pliki firmy, zanim firma ma bazę
w nowym programie. Przełączenie, cofnięcie i odtworzenie wykonują się tylko w osobnym procesie wiersza poleceń,
więc strona daje dla nich sam podgląd.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from eliczydlo.operacje.deklaracja import (
    KolumnaWyniku,
    KrokPotwierdzenia,
    Operacja,
    PoleWejscia,
    Skutek,
    WynikKarta,
    Zakres,
)
from eliczydlo.przeniesienie import cofniecie, przelaczenie
from eliczydlo.przeniesienie.cel import WyborSprawy
from eliczydlo.przeniesienie.cofniecie import PodgladCofniecia, PolecenieCofnij, WynikCofniecia
from eliczydlo.przeniesienie.liczenie import ZmianaLiczenia
from eliczydlo.przeniesienie.przelaczenie import (
    KATALOG_KOPII,
    PodgladWykonania,
    PolecenieWykonaj,
    WynikPrzelaczenia,
)
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik import potwierdzenie
from eliczydlo.silnik.baza.kopia import Kopia, kopie, odtworz_kopie, ostatni_wpis, sprawdz_kopie
from eliczydlo.silnik.kontekst import KontekstProgramu
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.stan_firmy import sciezka_nowej, sciezka_starej


@dataclass(frozen=True, slots=True)
class Sprawdz:
    wybory: tuple[WyborSprawy, ...]
    podglad: bool


@dataclass(frozen=True, slots=True)
class Zatwierdz:
    skrot: str
    wybory: tuple[WyborSprawy, ...]


@dataclass(frozen=True, slots=True)
class OdtworzKopie:
    # Nazwa z listy kopii, a nie ścieżka, żeby wiersz poleceń nie wskazał pliku spoza katalogu kopii
    kopia: str


@dataclass(frozen=True, slots=True)
class ZatwierdzonyRaport:
    skrot: str


@dataclass(frozen=True, slots=True)
class OdtworzonaKopia:
    kopia: str


@dataclass(frozen=True, slots=True)
class PodgladOdtworzenia:
    skutki: tuple[str, ...]
    kopia: str
    utworzono: str
    ostatni_wpis: str


_POLA_WYBORU = (
    PoleWejscia("sprawa", "Sprawa"),
    PoleWejscia("wybor", "Wybór"),
    PoleWejscia("powod", "Powód"),
)


def _config(k: KontekstProgramu) -> Path:
    # Bez configu nie wiadomo, która firma ma się przenieść, więc to odmowa dla użytkownika
    if k.config is None:
        raise Odmowa(
            kod="operacje.bez_firmy",
            komunikat="Ta operacja działa na firmie, a nie wskazano jej configu.",
            co_dalej="Wskaż firmę, z którą ma działać ta operacja.",
        )
    return k.config


def _wybrana_kopia(stara: Path, nazwa: str) -> Kopia:
    for kopia in kopie(stara.parent / KATALOG_KOPII):
        if kopia.nazwa == nazwa:
            return kopia
    raise Odmowa(
        kod="przeniesienie.kopia_nieznana",
        komunikat=f"W katalogu {KATALOG_KOPII} nie ma kopii {nazwa}.",
        co_dalej="Podaj nazwę pliku kopii z listy kopii tej firmy.",
    )


def _sprawdz(k: KontekstProgramu, d: Sprawdz) -> Raport:
    _config(k)
    return przelaczenie.sprawdz(k, d.wybory, podglad=d.podglad)


def _zatwierdz(k: KontekstProgramu, d: Zatwierdz) -> ZatwierdzonyRaport:
    _config(k)
    przelaczenie.zatwierdz(k, d.skrot, d.wybory)
    return ZatwierdzonyRaport(skrot=d.skrot)


def _podglad_wykonaj(k: KontekstProgramu, p: PolecenieWykonaj) -> PodgladWykonania:
    _config(k)
    return przelaczenie.podglad_wykonaj(k, p)


def _wykonaj(k: KontekstProgramu, p: PolecenieWykonaj) -> WynikPrzelaczenia:
    _config(k)
    return przelaczenie.wykonaj(k, p)


def _podglad_cofnij(k: KontekstProgramu, p: PolecenieCofnij) -> PodgladCofniecia:
    _config(k)
    return cofniecie.podglad_cofnij(k, p)


def _cofnij(k: KontekstProgramu, p: PolecenieCofnij) -> WynikCofniecia:
    _config(k)
    return cofniecie.cofnij(k, p)


def _odtworz_podglad(k: KontekstProgramu, d: OdtworzKopie) -> PodgladOdtworzenia:
    stara = sciezka_starej(_config(k))
    kopia = _wybrana_kopia(stara, d.kopia)
    # Odmowy wychodzą już w podglądzie, zanim użytkownik potwierdzi. Warunki są te same co w `odtworz_kopie`.
    sprawdz_kopie(kopia.plik)
    nowa = sciezka_nowej(stara)
    if nowa.exists():
        try:
            sprawdz_kopie(nowa)
        except Odmowa:
            pass
        else:
            raise Odmowa(
                kod="baza.nowa_baza_sprawna",
                komunikat=f"Nowa baza {nowa.name} jest sprawna, więc kopia jej nie zastąpi.",
                co_dalej="Odtworzenie działa tylko przy braku albo uszkodzeniu nowej bazy.",
            )
    wpis = ostatni_wpis(kopia.plik)
    # Odtworzenie cofa dane do chwili kopii, więc ostatni wpis trzeba pokazać przed potwierdzeniem.
    return PodgladOdtworzenia(
        skutki=(
            f"Nowa baza {nowa.name} powstanie z kopii {kopia.nazwa}.",
            "Uszkodzona nowa baza zostanie odsunięta pod nową nazwę, nie skasowana.",
        ),
        kopia=kopia.nazwa,
        utworzono=kopia.utworzono.isoformat(),
        ostatni_wpis="brak wpisów" if wpis is None else wpis.isoformat(),
    )


def _odtworz(k: KontekstProgramu, d: OdtworzKopie) -> OdtworzonaKopia:
    potwierdzenie.sprawdz(k, _odtworz_podglad(k, d))
    stara = sciezka_starej(_config(k))
    kopia = _wybrana_kopia(stara, d.kopia)
    odtworz_kopie(stara, kopia.plik, k.zegar)
    return OdtworzonaKopia(kopia=kopia.nazwa)


def _zdanie_sprawdzenia(w: Raport) -> str:
    # Zmiany w liczeniu idą za dowodem, tak samo w CLI i na stronie, bo oba wołają tę samą operację.
    return " ".join((_zdanie_dowodu(w), *(_zdanie_zmiany(z) for z in w.zmiany)))


def _zdanie_dowodu(w: Raport) -> str:
    if not w.zgodny:
        return "Dowód niezgodny z kopią. Nowe księgi się nie przełączą."
    if w.sprawy:
        return f"Otwarte sprawy: {len(w.sprawy)}. Rozstrzygnij je i sprawdź ponownie."
    return "Dowód zgodny, bez otwartych spraw."


def _zdanie_zmiany(z: ZmianaLiczenia) -> str:
    return f"Zmiana w liczeniu {z.modul}, {z.pole}: okresów {len(z.wyniki)}."


def _zdanie_zgody(w: ZatwierdzonyRaport) -> str:
    return f"Zgoda na raport {w.skrot} zapisana."


def _zdanie_przelaczenia(w: WynikPrzelaczenia) -> str:
    if w.powtorzone:
        return "Firma była już w nowych księgach. Przerwane przełączenie zostało dokończone."
    return "Firma przełączona na nowe księgi."


def _pytanie_przelaczenia(p: PodgladWykonania) -> str:
    return f"Przełączyć firmę na nowe księgi według raportu {p.skrot_raportu}?"


def _zdanie_cofniecia(w: WynikCofniecia) -> str:
    if w.powtorzone:
        return f"Przełączenie było już cofnięte. Nowe księgi są w pliku {w.odsunieta}."
    return f"Firma wróciła do starego programu. Nowe księgi odsunięte do pliku {w.odsunieta}."


def _pytanie_cofniecia(p: PodgladCofniecia) -> str:
    return f"Cofnąć przełączenie na stary program? Wpisów do ręcznego przeniesienia: {len(p.wpisy)}."


def _zdanie_odtworzenia(w: OdtworzonaKopia) -> str:
    return f"Nowe księgi odtworzone z kopii {w.kopia}."


def _pytanie_odtworzenia(p: PodgladOdtworzenia) -> str:
    return f"Odtworzyć nowe księgi z kopii {p.kopia}?"


SPRAWDZ = Operacja(
    klucz="przeniesienie.sprawdz",
    nazwa="Sprawdzenie przeniesienia",
    opis="Buduje nowe księgi z kopii starej bazy i pokazuje raport z dowodem zgodności. Stara baza się nie zmienia.",
    skutek=Skutek.ODCZYT,
    polecenie=Sprawdz,
    wykonaj=_sprawdz,
    pola=(
        PoleWejscia("wybory", "Wybory spraw", pozycje=_POLA_WYBORU),
        PoleWejscia("podglad", "Zostaw podgląd do odczytu"),
    ),
    wynik=WynikKarta(
        zdanie=_zdanie_sprawdzenia,
        pola=(
            KolumnaWyniku("skrot", "Skrót raportu"),
            KolumnaWyniku("zgodny", "Zgodny"),
            KolumnaWyniku("pelny", "Pełny"),
        ),
    ),
    zakres=Zakres.PROGRAM,
)

ZATWIERDZ = Operacja(
    klucz="przeniesienie.zatwierdz",
    nazwa="Zgoda na raport",
    opis="Zapisuje zgodę na raport ostatniego sprawdzenia. Inny skrót albo otwarta sprawa niczego nie zapisują.",
    skutek=Skutek.ZAPIS,
    polecenie=Zatwierdz,
    wykonaj=_zatwierdz,
    pola=(
        PoleWejscia("skrot", "Skrót raportu"),
        PoleWejscia("wybory", "Wybory spraw", pozycje=_POLA_WYBORU),
    ),
    wynik=WynikKarta(zdanie=_zdanie_zgody),
    cofniecie="Zgody nie cofa się w programie. Nowe sprawdzenie zastępuje raport, a zgoda działa tylko dla raportu o tym skrócie.",
    zakres=Zakres.PROGRAM,
)

WYKONAJ = Operacja(
    klucz="przeniesienie.wykonaj",
    nazwa="Przełączenie na nowe księgi",
    opis="Przełącza firmę na nowe księgi według zgodnego raportu. Działa tylko w osobnym procesie wiersza poleceń.",
    skutek=Skutek.ZAPIS,
    polecenie=PolecenieWykonaj,
    wykonaj=_wykonaj,
    pola=(PoleWejscia("skrot_raportu", "Skrót raportu"),),
    wynik=WynikKarta(
        zdanie=_zdanie_przelaczenia,
        pola=(KolumnaWyniku("powtorzone", "Powtórzone"),),
    ),
    cofniecie="Cofnięcie w osobnym procesie wiersza poleceń, przez operację przeniesienia cofnij.",
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_wykonaj,
        pytanie=_pytanie_przelaczenia,
        dane=(KolumnaWyniku("skrot_raportu", "Skrót raportu"),),
        przycisk="Przełącz",
    ),
    zakres=Zakres.PROGRAM,
    osobny_proces=True,
)

COFNIJ = Operacja(
    klucz="przeniesienie.cofnij",
    nazwa="Cofnięcie przełączenia",
    opis="Cofa przełączenie na stary program i odsuwa nowe księgi. Działa tylko w osobnym procesie wiersza poleceń.",
    skutek=Skutek.ZAPIS,
    polecenie=PolecenieCofnij,
    wykonaj=_cofnij,
    pola=(),
    wynik=WynikKarta(zdanie=_zdanie_cofniecia),
    cofniecie=(
        "Wpisy zrobione w nowych księgach po przełączeniu trzeba wprowadzić ręcznie w starym programie. "
        "Nowy plik zostaje odsunięty, nie skasowany."
    ),
    potwierdzenie=KrokPotwierdzenia(
        podglad=_podglad_cofnij,
        pytanie=_pytanie_cofniecia,
        dane=(),
        przycisk="Cofnij",
    ),
    zakres=Zakres.PROGRAM,
    osobny_proces=True,
)

ODTWORZ_KOPIE = Operacja(
    klucz="przeniesienie.odtworz_kopie",
    nazwa="Odtworzenie nowych ksiąg z kopii",
    opis="Zakłada nową bazę firmy z wybranej kopii, gdy nowej bazy nie ma albo jest uszkodzona.",
    skutek=Skutek.ZAPIS,
    polecenie=OdtworzKopie,
    wykonaj=_odtworz,
    pola=(PoleWejscia("kopia", "Nazwa kopii"),),
    wynik=WynikKarta(zdanie=_zdanie_odtworzenia),
    cofniecie="Odtworzona baza zastępuje nową bazę firmy. Uszkodzona nowa baza zostaje odsunięta, nie kasowana.",
    potwierdzenie=KrokPotwierdzenia(
        podglad=_odtworz_podglad,
        pytanie=_pytanie_odtworzenia,
        dane=(
            KolumnaWyniku("kopia", "Kopia"),
            KolumnaWyniku("utworzono", "Utworzono"),
            KolumnaWyniku("ostatni_wpis", "Ostatni wpis w kopii"),
        ),
        przycisk="Odtwórz",
    ),
    zakres=Zakres.PROGRAM,
    osobny_proces=True,
)

OPERACJE = (SPRAWDZ, ZATWIERDZ, WYKONAJ, COFNIJ, ODTWORZ_KOPIE)
