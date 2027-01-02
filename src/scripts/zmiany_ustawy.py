"""Odczyt ustawy zmieniającej: które jednostki innych aktów zmienia i które artykuły są jej własne.

Wejściem jest pełny tekst aktu ze znakami końca strony, bez ręcznych poprawek. Artykuł „W ustawie z dnia …”
wiąże się z aktem z `akty` po tytule. Artykuł zmieniający akt spoza `akty` pomija się. Pozostałe artykuły
są własne ustawy i nie są czytane.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
import re

from mapa_prawa import Miejsce, RodzajMiejsca, miejsca, numer_jednostki


class RodzajZmiany(StrEnum):
    ZMIANA = "ZMIANA"
    DODANIE = "DODANIE"
    UCHYLENIE = "UCHYLENIE"


@dataclass(frozen=True, slots=True)
class ZmianaJednostki:
    eli_bazowy: str
    jednostka: str
    rodzaj: RodzajZmiany
    szczegoly: tuple[str, ...]
    fragment: str


@dataclass(frozen=True, slots=True)
class OdczytUstawy:
    zmiany: tuple[ZmianaJednostki, ...]
    nieodczytane: tuple[str, ...]
    wejscie_w_zycie: str
    wlasne_artykuly: tuple[str, ...]


_BRAK_WEJSCIA = "nie odczytano, sprawdź w tekście aktu"
_DLUGOSC_FRAGMENTU = 300
# Poziomy punktów: 0 to wstęp artykułu, 1 to „1)”, 2 to „a)”, 3 to myślnik. Punkt wyższego poziomu
# zamyka kontekst poziomów niższych, bo nowy zakres nie dziedziczy po poprzednim.
_POZIOMY = 4

# Nagłówek, który pdf drukuje na każdej stronie. Dopasowanie od początku wiersza.
_NAGLOWEK_STRONY = re.compile(r"Dziennik Ustaw Rzeczypospolitej Polskiej|–\s*\d+\s*–$")
# Adnotacja korpusu „[przypis N)]” przy przypisie z dołu strony. To nie jest treść aktu, więc nie trafia do punktów.
_ADNOTACJA_PRZYPISU = re.compile(r"\[przypis \d+\)\]")
# Przypis na dole strony. Wypada od tego wiersza do końca strony, bo treść przypisu nie jest punktem aktu.
_PRZYPIS = re.compile(r"\d+\) (?:Zmiany tekstu jednolitego|Niniejsz[ąa] ustaw)")
# Odesłanie do Dziennika Ustaw w nawiasie, także z odnośnikiem przypisu w środku, np. `zm.1))`.
_DZIENNIK = re.compile(r"\(Dz\. U\.[^()]*(?:\d+\))?\)")
# Podpis kończy ustawę i nie jest częścią żadnego artykułu.
_PODPIS = re.compile(r"^(?:Prezydent|Marszałek Sejmu|Premier) Rzeczypospolitej", re.MULTILINE)
_ARTYKUL = re.compile(r"^Art\. (\d+[a-z]*)\. ?", re.MULTILINE)
_WEJSCIE = re.compile(r"Ustawa wchodzi w życie")
_PUNKT = re.compile(r"(?:(?P<cyfra>\d+[a-z]*)\)|(?P<litera>[a-z]{1,2})\)|(?P<myslnik>[–—-]))")

_ART = r"art\. \d+[a-z]*(?:[–-]\d+[a-z]*)?"
_SZCZEGOL = r"(?:\bust\.|\bpkt|\blit\.|§)\s*\d+[a-z]*(?:[–-]\d+[a-z]*)?(?:\s+lit\. [a-z])?"
_ARTYKUL_RE = re.compile(_ART)
_SZCZEGOL_RE = re.compile(_SZCZEGOL)
# Obiekt czasownika: zaraz za czasownikiem stoi artykuł albo jednostka niższa niż artykuł.
_OBIEKT = re.compile(rf"\s*(?:(?P<art>{_ART})|(?P<szcz>{_SZCZEGOL}))")
# „w art. N” ustawia artykuł, którego dotyczą punkty niższego poziomu.
_W_ARTYKULE = re.compile(rf"\bw (?P<art>{_ART})")
_CZASOWNIK = re.compile(
    r"(?P<uchylenie>\buchyla się\b)"
    r"|(?P<dodanie>\bdodaje się(?= (?:art\.|ust\.|pkt\b|lit\.|§)))"
    r"|(?P<zmiana>\botrzymuj(?:e|ą) brzmienie\b|\bzastępuje się\b|\bskreśla się\b"
    r"|\bdodaje się(?= (?:wyrazy|przecinek)\b))"
)


def zmienione_artykuly(tekst: str, akty: Mapping[str, str]) -> OdczytUstawy:
    """Czyta ustawę zmieniającą. `akty` to ELI na tytuł aktu, np. `Ustawa z dnia 26 lipca 1991 r. ...`."""
    tekst = _zamien_cytaty(_oczysc(tekst.replace("\r\n", "\n")))
    zbior: dict[tuple[str, str, RodzajZmiany], tuple[str, list[str]]] = {}
    nieodczytane: list[str] = []
    wlasne: list[str] = []
    wejscie: str | None = None
    for numer, tresc in _artykuly(tekst):
        if not tresc.lstrip().startswith("W ustawie z dnia "):
            wlasne.append(f"art. {numer}")
            if wejscie is None:
                m = _WEJSCIE.search(tresc)
                if m is not None:
                    wejscie = _spacje(tresc[m.start() :])
            continue
        tresc = tresc.lstrip()
        eli = _akt_dla_naglowka(_klucz(tresc[len("W ustawie ") :]), akty)
        if eli is None:
            continue
        if "„" in tresc:
            # Niedomknięty cudzysłów: nie wiadomo, gdzie kończy się nowa treść, więc nie czyta się żadnego punktu.
            nieodczytane.append(_spacje(f"Art. {numer}. {tresc}"))
            continue
        _czytaj_punkty(eli, tresc, zbior, nieodczytane)
    zmiany = tuple(
        ZmianaJednostki(
            eli_bazowy=eli,
            jednostka=jednostka,
            rodzaj=rodzaj,
            szczegoly=tuple(szczegoly),
            fragment=fragment,
        )
        for (eli, jednostka, rodzaj), (fragment, szczegoly) in zbior.items()
    )
    return OdczytUstawy(
        zmiany=zmiany,
        nieodczytane=tuple(nieodczytane),
        wejscie_w_zycie=wejscie if wejscie is not None else _BRAK_WEJSCIA,
        wlasne_artykuly=tuple(wlasne),
    )


def _oczysc(tekst: str) -> str:
    """Usuwa nagłówki stron i przypisy do końca strony, a potem odesłania do Dziennika Ustaw.

    Dzielone wyrazy scala się przed czytaniem punktów, żeby nazwa aktu i treść zmiany nie rozpadały się w wierszach.
    """
    strony: list[str] = []
    for strona in tekst.split("\f"):
        wiersze = [
            w
            for w in strona.split("\n")
            if _NAGLOWEK_STRONY.match(w.strip()) is None and _ADNOTACJA_PRZYPISU.match(w.strip()) is None
        ]
        for i, wiersz in enumerate(wiersze):
            if _PRZYPIS.match(wiersz.strip()) is not None:
                del wiersze[i:]
                break
        strony.append("\n".join(wiersze))
    wynik = re.sub(r"(?<=\w)-\n(?=\w)", "", "\n".join(strony))
    wynik = _DZIENNIK.sub("", wynik)
    podpis = _PODPIS.search(wynik)
    if podpis is not None:
        wynik = wynik[: podpis.start()]
    return wynik


def _zamien_cytaty(tekst: str) -> str:
    """Zamienia najwyższy poziom „…” na znak miejsca, z liczeniem zagnieżdżeń.

    Cytat nowej treści nie jest ani punktem, ani artykułem własnym. Niedomknięty cudzysłów zostaje w tekście,
    a jego artykuł trafia do nieodczytanych. Jeden niedomknięty cudzysłów w nagłówku nie psuje parowania reszty.
    """
    wynik: list[str] = []
    pozycja = 0
    poczatek = tekst.find("„")
    while poczatek != -1:
        koniec = _koniec_cytatu(tekst, poczatek)
        if koniec is None:
            poczatek = tekst.find("„", poczatek + 1)
            continue
        wynik.append(tekst[pozycja:poczatek])
        wynik.append(" ")
        pozycja = koniec
        poczatek = tekst.find("„", koniec)
    wynik.append(tekst[pozycja:])
    return "".join(wynik)


def _koniec_cytatu(tekst: str, poczatek: int) -> int | None:
    """Koniec cytatu: po domykającym „”” albo przed nagłówkiem następnego artykułu.

    Cytat, który sam zaczyna wiersz od „Art. N.”, to jeden artykuł. Następny nagłówek artykułu go kończy,
    nawet bez domknięcia. Cytat rozdziału albo punktu może zawierać całe artykuły, więc tam nagłówek go nie kończy.
    Bez domknięcia i bez takiego nagłówka zwraca `None`, a cudzysłów zostaje w tekście.
    """
    cytat_artykulu = (poczatek == 0 or tekst[poczatek - 1] == "\n") and tekst.startswith("Art. ", poczatek + 1)
    granica = _ARTYKUL.search(tekst, poczatek) if cytat_artykulu else None
    koniec = len(tekst) if granica is None else granica.start()
    glebokosc = 0
    for i in range(poczatek, koniec):
        znak = tekst[i]
        if znak == "„":
            glebokosc += 1
        elif znak == "”":
            glebokosc -= 1
            if glebokosc == 0:
                return i + 1
    # Koniec przed znakiem nowego wiersza: nagłówek artykułu ma dalej zaczynać wiersz, żeby `_artykuly` go znalazł.
    return None if granica is None else granica.start() - 1


def _artykuly(tekst: str) -> list[tuple[str, str]]:
    trafienia = list(_ARTYKUL.finditer(tekst))
    wynik: list[tuple[str, str]] = []
    for i, trafienie in enumerate(trafienia):
        koniec = trafienia[i + 1].start() if i + 1 < len(trafienia) else len(tekst)
        wynik.append((trafienie.group(1), tekst[trafienie.end() : koniec]))
    return wynik


def _punkty(tresc: str) -> list[tuple[int, str]]:
    """Dzieli artykuł na wstęp (poziom 0) i punkty, każdy z wierszami kontynuacji."""
    grupy: list[tuple[int, list[str]]] = [(0, [])]
    for wiersz in tresc.split("\n"):
        wiersz = wiersz.strip()
        if not wiersz:
            continue
        m = _PUNKT.match(wiersz)
        if m is None:
            grupy[-1][1].append(wiersz)
            continue
        if m.group("cyfra") is not None:
            poziom = 1
        elif m.group("litera") is not None:
            poziom = 2
        else:
            poziom = 3
        grupy.append((poziom, [wiersz]))
    return [(poziom, _spacje(" ".join(wiersze))) for poziom, wiersze in grupy if wiersze]


def _czytaj_punkty(
    eli: str,
    tresc: str,
    zbior: dict[tuple[str, str, RodzajZmiany], tuple[str, list[str]]],
    nieodczytane: list[str],
) -> None:
    kontekst: list[str | None] = [None] * _POZIOMY
    for poziom, punkt in _punkty(tresc):
        for i in range(poziom, _POZIOMY):
            kontekst[i] = None
        m_art = _W_ARTYKULE.search(punkt)
        if m_art is not None:
            kontekst[poziom] = m_art.group("art")
        if _CZASOWNIK.search(punkt) is None:
            # Nagłówek kończy się dwukropkiem i zapowiada punkty niżej, więc nie jest zmianą do odczytu.
            if not punkt.endswith(":"):
                nieodczytane.append(punkt)
            continue
        wpisy: list[tuple[str, RodzajZmiany, tuple[str, ...]]] = []
        nierozpoznane = False
        zmiana = False
        for czasownik in _CZASOWNIK.finditer(punkt):
            if czasownik.lastgroup == "zmiana":
                zmiana = True
                continue
            rodzaj = (
                RodzajZmiany.UCHYLENIE if czasownik.lastgroup == "uchylenie" else RodzajZmiany.DODANIE
            )
            obiekt = _OBIEKT.match(punkt, czasownik.end())
            if obiekt is not None and obiekt.group("art") is not None:
                wpisy.append((obiekt.group("art"), rodzaj, ()))
                continue
            jednostka = _kontekst(kontekst, poziom)
            if jednostka is None:
                nierozpoznane = True
                break
            if obiekt is not None and obiekt.group("szcz") is not None:
                wpisy.append((jednostka, rodzaj, (obiekt.group("szcz"),)))
            elif rodzaj is RodzajZmiany.UCHYLENIE:
                wpisy.append((jednostka, rodzaj, ()))
            else:
                nierozpoznane = True
                break
        if zmiana and not nierozpoznane:
            arty = list(_ARTYKUL_RE.finditer(punkt))
            if arty:
                # Każdy artykuł w punkcie ma własne szczegóły, np. „w art. 12 w ust. 1, w art. 13 w ust. 4”.
                for i, art in enumerate(arty):
                    koniec = arty[i + 1].start() if i + 1 < len(arty) else len(punkt)
                    wpisy.append(
                        (art.group(0), RodzajZmiany.ZMIANA, _szczegoly(punkt[art.start() : koniec]))
                    )
            else:
                jednostka = _kontekst(kontekst, poziom)
                if jednostka is None:
                    nierozpoznane = True
                else:
                    wpisy.append((jednostka, RodzajZmiany.ZMIANA, _szczegoly(punkt)))
        if nierozpoznane or not wpisy:
            nieodczytane.append(punkt)
            continue
        for jednostka, rodzaj, szczegoly in wpisy:
            _dodaj(zbior, eli, jednostka, rodzaj, szczegoly, punkt[:_DLUGOSC_FRAGMENTU])


def _kontekst(kontekst: list[str | None], poziom: int) -> str | None:
    for i in range(poziom, -1, -1):
        wartosc = kontekst[i]
        if wartosc is not None:
            return wartosc
    return None


def _szczegoly(tekst: str) -> tuple[str, ...]:
    return tuple(m.group(0) for m in _SZCZEGOL_RE.finditer(tekst))


def _dodaj(
    zbior: dict[tuple[str, str, RodzajZmiany], tuple[str, list[str]]],
    eli: str,
    jednostka: str,
    rodzaj: RodzajZmiany,
    szczegoly: tuple[str, ...],
    fragment: str,
) -> None:
    """Jeden wpis na akt, artykuł i rodzaj. Szczegóły zbiera się bez powtórzeń, w kolejności tekstu."""
    klucz = (eli, jednostka, rodzaj)
    if klucz not in zbior:
        zbior[klucz] = (fragment, [])
    lista = zbior[klucz][1]
    for szczegol in szczegoly:
        if szczegol not in lista:
            lista.append(szczegol)


def _akt_dla_naglowka(naglowek: str, akty: Mapping[str, str]) -> str | None:
    """Akt o najdłuższym tytule, od którego zaczyna się nagłówek „W ustawie z dnia …”."""
    wybrany: str | None = None
    dlugosc = -1
    for eli, tytul in akty.items():
        klucz = _klucz(re.sub(r"^\s*ustawa\s+", "", tytul, flags=re.IGNORECASE))
        if (naglowek == klucz or naglowek.startswith(klucz + " ")) and len(klucz) > dlugosc:
            wybrany, dlugosc = eli, len(klucz)
    return wybrany


def _klucz(tekst: str) -> str:
    """Porównanie nazw: bez myślników, bez nadmiaru spacji, małymi literami, bez kropki na końcu."""
    return " ".join(re.sub(r"[-–—]", " ", tekst).split()).lower().strip(" .")


def _spacje(tekst: str) -> str:
    return " ".join(tekst.split())


@dataclass(frozen=True, slots=True)
class RaportUstawy:
    tresc: str
    etykiety: tuple[str, ...]
    odczytano: bool


_ETYKIETA_MOZLIWOSCI = "nowa-mozliwosc"
_MIEJSC_W_WIERSZU = 10
_ROZPOZNANE_W_PROGRAMIE = (RodzajMiejsca.WARTOSC, RodzajMiejsca.REGULA)
_NAGLOWKI = (
    "Nowe przepisy i zmiany bez miejsca w programie",
    "Do poprawy w programie",
    "Karty, sposoby i ostrzeżenia do sprawdzenia",
    "Nieodczytane, do ręcznego sprawdzenia",
)
_BRAK_ZMIAN = "Nie odczytano żadnej zmiany."


def raport(tytul: str, tekst: str, akty: Mapping[str, str], wszystkie: tuple[Miejsce, ...]) -> RaportUstawy:
    """Raport o ustawie: co zmienia w programie, co wymaga poprawy i co trzeba sprawdzić ręcznie.

    Każda zmiana stoi w dokładnie jednym dziale. DODANIE idzie do pierwszego działu zawsze, a ZMIANA i UCHYLENIE
    bez miejsca w programie też. `odczytano` jest fałszem, gdy ustawa zmieniająca nie ma odczytanej żadnej zmiany.
    """
    odczyt = zmienione_artykuly(tekst, akty)
    nowa = _nowa_ustawa(tytul, odczyt.wlasne_artykuly)
    nowe: list[str] = []
    if nowa:
        nowe.append(f"Nowa ustawa: {tytul}, {len(odczyt.wlasne_artykuly)} własnych artykułów.")
    poprawa: list[str] = []
    karty: list[str] = []
    for zmiana in odczyt.zmiany:
        miejsca_zmiany = _miejsca_zmiany(zmiana, wszystkie)
        wiersz = _wiersz(zmiana, miejsca_zmiany)
        if zmiana.rodzaj is RodzajZmiany.DODANIE or not miejsca_zmiany:
            nowe.append(wiersz)
        elif any(m.rodzaj in _ROZPOZNANE_W_PROGRAMIE for m in miejsca_zmiany):
            poprawa.append(wiersz)
        else:
            karty.append(wiersz)
    # Nowa ustawa bez zmian w innych aktach jest odczytana, bo jej przepisy są w tekście.
    odczytano = bool(odczyt.zmiany) or nowa
    nieodczytane = list(odczyt.nieodczytane)
    if not odczytano and not nieodczytane:
        nieodczytane.append(_BRAK_ZMIAN)
    linie = [odczyt.wejscie_w_zycie]
    for naglowek, wiersze in zip(_NAGLOWKI, (nowe, poprawa, karty, nieodczytane), strict=True):
        if wiersze:
            linie.append(naglowek)
            linie.extend(wiersze)
    etykiety = (
        (_ETYKIETA_MOZLIWOSCI,)
        if nowa or any(z.rodzaj is RodzajZmiany.DODANIE for z in odczyt.zmiany)
        else ()
    )
    return RaportUstawy(tresc="\n".join(linie), etykiety=etykiety, odczytano=odczytano)


def _nowa_ustawa(tytul: str, wlasne: tuple[str, ...]) -> bool:
    """Ustawa bez „o zmianie” w tytule, z własnymi artykułami, wprowadza przepisy zamiast zmieniać cudze."""
    nazwa = tytul.casefold()
    return bool(wlasne) and "o zmianie ustawy" not in nazwa and "o zmianie niektórych ustaw" not in nazwa


def _miejsca_zmiany(zmiana: ZmianaJednostki, wszystkie: tuple[Miejsce, ...]) -> tuple[Miejsce, ...]:
    numer = numer_jednostki(zmiana.jednostka)
    return () if numer is None else miejsca(zmiana.eli_bazowy, numer, wszystkie)


def _wiersz(zmiana: ZmianaJednostki, miejsca_zmiany: tuple[Miejsce, ...]) -> str:
    """Akt, artykuł, rodzaj, szczegóły i fragment. Do 10 miejsc, potem „i jeszcze k”; na końcu pełna lista aktu."""
    czesci = [zmiana.eli_bazowy, zmiana.jednostka, zmiana.rodzaj.value]
    if zmiana.szczegoly:
        czesci.append(", ".join(zmiana.szczegoly))
    czesci.append(f"„{zmiana.fragment}”")
    wiersz = ", ".join(czesci)
    if miejsca_zmiany:
        pokazane = [f"{m.rodzaj.value} {m.nazwa}" for m in miejsca_zmiany[:_MIEJSC_W_WIERSZU]]
        if len(miejsca_zmiany) > _MIEJSC_W_WIERSZU:
            pokazane.append(f"i jeszcze {len(miejsca_zmiany) - _MIEJSC_W_WIERSZU}")
        wiersz += " | miejsca: " + "; ".join(pokazane)
    return f"{wiersz} | pełna lista: python scripts/mapa_prawa.py --akt {zmiana.eli_bazowy}"
