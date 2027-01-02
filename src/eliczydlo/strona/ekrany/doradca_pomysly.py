"""Ekran „Sprawdź pomysł”: lista sposobów po frazie i formie firmy, panel wybranego sposobu z odsyłaczami do kart.

Ekran nic nie liczy. Zdania, oceny, liczby i części panelu przychodzą z usługi `doradca.usluga_pomysly`,
a zastrzeżenie stoi zawsze w szablonie.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from eliczydlo.moduly.doradca import usluga_pomysly
from eliczydlo.moduly.doradca.dane_pomysly import PokazPomysl, PokazPomysly, SzczegolyPomyslu, WierszPomyslu
from eliczydlo.moduly.doradca.dane_sposoby import Zakladka
from eliczydlo.moduly.doradca.usluga_pomysly import ZDANIE_PUSTO
from eliczydlo.operacje.deklaracja import Menu
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.strona.ekrany import Ekran, WidokEkranu
from eliczydlo.strona.widok import (
    Czynnosc,
    Filtr,
    Kolumna,
    Komorka,
    Komunikat,
    Para,
    Pusto,
    PrzepisWidoku,
    RodzajKolumny,
    Szukanie,
    Tabela,
    Ton,
    Wiersz,
)

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst
    from eliczydlo.strona.ekrany import StanEkranu

ADRES = "/doradca/pomysly"
_NAZWA = "Sprawdź pomysł"
_SZUKANIE = "Wpisz pomysł, na przykład z filmu"
_ROZMIAR_STRONY = 100
_ZAKLADKA_UWAZAJ = "uwazaj"
_WSZYSTKIE_TAK = "1"


@dataclass(frozen=True, slots=True)
class CzescWybranego:
    # Część panelu, np. „Za”; każda pozycja to teza w etykiecie i źródło w wartości
    tytul: str
    pozycje: tuple[Para, ...]


@dataclass(frozen=True, slots=True)
class WybranyPomysl:
    # Dane panelu wybranego sposobu; `opis` to zdanie z przepisami po rozwinięciu
    tytul: str
    opis: Komunikat
    dane: tuple[Para, ...]
    czesci: tuple[CzescWybranego, ...]
    karty: tuple[Czynnosc, ...]


@dataclass(frozen=True, slots=True)
class DaneEkranuPomyslow:
    # Dane szablonu `ekrany/doradca_pomysly.html`; `baza.html` czyta `komunikat`
    komunikat: Komunikat | None
    zdanie: str
    tabela: Tabela
    wszystkie: Czynnosc
    wybrany: WybranyPomysl | None
    stopka: str
    stan_prawny: date
    adres_listy: str


def widok(k: Kontekst, s: StanEkranu) -> WidokEkranu:
    # Import w czasie pracy: `strona.operacje` importuje pakiet `strona.ekrany`, więc na poziomie modułu byłby cykl
    from eliczydlo.strona.przeklad import komunikat_z_odmowy

    parametry = dict(s.parametry)
    szukaj = parametry.get("szukaj", "")
    zakladka = Zakladka.UWAZAJ if parametry.get("zakladka") == _ZAKLADKA_UWAZAJ else Zakladka.MOZNA
    wszystkie = parametry.get("wszystkie") == _WSZYSTKIE_TAK
    od = int(parametry["od"]) if parametry.get("od", "").isdecimal() else 0
    kod = parametry.get("kod", "")

    wynik = usluga_pomysly.pomysly(k, PokazPomysly(szukaj=szukaj, zakladka=zakladka, wszystkie=wszystkie, dzien=None))
    komunikat = s.komunikat
    wybrany: WybranyPomysl | None = None
    sprawdzono = wynik.sprawdzono_od
    if kod:
        try:
            szczegoly = usluga_pomysly.pomysl(k, PokazPomysl(kod=kod, dzien=None))
        except Odmowa as odmowa:
            # Nieznany kod zostawia listę na miejscu, a odmowa stoi nad nią
            if komunikat is None:
                komunikat = komunikat_z_odmowy(odmowa.opis())
        else:
            wybrany = _wybrany(szczegoly)
            sprawdzono = szczegoly.sprawdzono

    koniec = od + _ROZMIAR_STRONY
    tabela = Tabela(
        id="pomysly",
        podpis="Sposoby",
        kolumny=(
            Kolumna(klucz="nazwa", naglowek="Pomysł"),
            Kolumna(klucz="etykieta", naglowek="Ocena", rodzaj=RodzajKolumny.STAN),
        ),
        wiersze=tuple(_wiersz(w, szukaj, zakladka, wszystkie, kod) for w in wynik.wiersze[od:koniec]),
        pusto=Pusto(zdanie=ZDANIE_PUSTO),
        filtry=(
            Filtr(
                etykieta="Można",
                liczba=wynik.ile_mozna,
                adres=_adres(_pary(szukaj, Zakladka.MOZNA, wszystkie, kod)),
                aktywny=zakladka is Zakladka.MOZNA,
            ),
            Filtr(
                etykieta="Uważaj",
                liczba=wynik.ile_uwazaj,
                adres=_adres(_pary(szukaj, Zakladka.UWAZAJ, wszystkie, kod)),
                aktywny=zakladka is Zakladka.UWAZAJ,
            ),
        ),
        szukanie=Szukanie(
            adres=ADRES,
            etykieta=_SZUKANIE,
            wartosc=szukaj,
            pola=_pary("", zakladka, wszystkie, kod),
        ),
        nastepne=_adres(_pary(szukaj, zakladka, wszystkie, kod, koniec)) if koniec < len(wynik.wiersze) else "",
        panel=True,
    )
    return WidokEkranu(
        szablon="ekrany/doradca_pomysly.html",
        dane=DaneEkranuPomyslow(
            komunikat=komunikat,
            zdanie=wynik.zdanie,
            tabela=tabela,
            wszystkie=Czynnosc(
                etykieta="Pokaż tylko dla mojej firmy" if wszystkie else "Pokaż wszystkie",
                adres=_adres(_pary(szukaj, zakladka, not wszystkie, kod)),
            ),
            wybrany=wybrany,
            stopka=f"Przepisy sprawdzono {_data(sprawdzono)}." if sprawdzono else "",
            stan_prawny=k.przepisy.stan_prawny,
            adres_listy=_adres(_pary(szukaj, zakladka, wszystkie, "")),
        ),
    )


def _pary(szukaj: str, zakladka: Zakladka, wszystkie: bool, kod: str, od: int = 0) -> tuple[tuple[str, str], ...]:
    # Pusta wartość nie trafia do adresu, więc zwykły widok ma adres bez parametrów
    wartosci = (
        ("szukaj", szukaj),
        ("zakladka", _ZAKLADKA_UWAZAJ if zakladka is Zakladka.UWAZAJ else ""),
        ("wszystkie", _WSZYSTKIE_TAK if wszystkie else ""),
        ("kod", kod),
        ("od", str(od) if od else ""),
    )
    return tuple(para for para in wartosci if para[1])


def _adres(pary: tuple[tuple[str, str], ...]) -> str:
    return f"{ADRES}?{urlencode(pary)}" if pary else ADRES


def _data(d: date) -> str:
    # Dzień bez zera z przodu, miesiąc i rok w pełnej postaci, jak w zdaniu „Przepisy sprawdzono …”
    return f"{d.day}.{d.month:02d}.{d.year}"


def _wiersz(w: WierszPomyslu, szukaj: str, zakladka: Zakladka, wszystkie: bool, wybrany_kod: str) -> Wiersz:
    uwaga = w.zakladka is Zakladka.UWAZAJ
    # Przy „Pokaż wszystkie” od razu widać, dla kogo pomysł jest, bo lista nie ukrywa sposobów spoza firmy
    dotyczy = f"Dotyczy: {w.dotyczy}" if w.dotyczy else ""
    podtekst = " ".join(c for c in (w.zdanie, dotyczy if wszystkie else "") if c)
    return Wiersz(
        id=w.kod,
        adres=_adres(_pary(szukaj, zakladka, wszystkie, w.kod)),
        komorki=(
            Komorka(tekst=w.nazwa, podtekst=podtekst),
            Komorka(tekst=w.etykieta, podtekst=w.komunikat, ton=Ton.UWAGA if uwaga else Ton.ZWYKLY),
        ),
        kod=w.kod,
        wybrany=w.kod == wybrany_kod,
    )


def _wybrany(s: SzczegolyPomyslu) -> WybranyPomysl:
    dane = [Para(etykieta="Ocena", wartosc=s.etykieta)]
    if s.komunikat:
        dane.append(Para(etykieta="Uwaga", wartosc=s.komunikat))
    if s.dotyczy:
        dane.append(Para(etykieta="Dotyczy", wartosc=s.dotyczy))
    return WybranyPomysl(
        tytul=s.nazwa,
        opis=Komunikat(
            ton=Ton.ZWYKLY,
            co_sie_stalo=s.zdanie,
            przepisy=tuple(PrzepisWidoku(nazwa=p.nazwa, tresc=p.tresc) for p in s.przepisy),
        ),
        dane=tuple(dane),
        czesci=tuple(
            CzescWybranego(
                tytul=czesc.tytul,
                pozycje=tuple(Para(etykieta=p.tekst, wartosc=p.zrodlo) for p in czesc.pozycje),
            )
            for czesc in s.czesci
        ),
        # Karty przychodzą z usługi już po filtrze formy, więc sposób bez karty dla firmy nie dostaje odsyłacza
        karty=tuple(Czynnosc(etykieta=f"Karta {karta.kod}: {karta.nazwa}", adres=karta.adres) for karta in s.karty),
    )


EKRAN = Ekran(
    adres=ADRES,
    nazwa=_NAZWA,
    operacje=("doradca.pomysly", "doradca.pomysl"),
    widok=widok,
    menu=Menu("Doradca", 80),
)
