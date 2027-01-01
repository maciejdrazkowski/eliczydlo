"""Zapłaty faktury z czterech starych źródeł i ich łączenie przed przeniesieniem.

Zapłata pochodzi z dopasowania wprost na wyciągu, z przydziału rozdzielonej wpłaty, z ręcznego
wpisu metody kasowej VAT albo z gotówki bez rachunku. Dwa wpisy z tego samego dnia i z tą samą
kwotą mogą być jedną wpłatą zapisaną dwa razy, więc łączy je program albo pyta użytkownika.
"""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.przeniesienie.cel import Pochodzenie
from eliczydlo.przeniesienie.kwoty import na_gr
from eliczydlo.przeniesienie.zrodlo import Zrodlo

_WALUTA = "PLN"
_PREFIKS_WYBORU = "zaplat_"


class Strona(Enum):
    """Po której stronie faktury leży zapłata. Od tego zależy znak kwoty przy wyciągu."""

    SPRZEDAZ = auto()
    ZAKUP = auto()


class ZrodloZaplaty(Enum):
    WYCIAG = auto()
    PRZYDZIAL = auto()
    BEZ_RACHUNKU = auto()
    VAT_KASOWY = auto()


@dataclass(frozen=True, slots=True)
class StaraZaplata:
    zrodlo: Pochodzenie
    rodzaj: ZrodloZaplaty
    data: date
    kwota_gr: int | None
    waluta: str
    kwota_wal: Decimal | None


@dataclass(frozen=True, slots=True)
class Polaczenie:
    zaplaty: tuple[tuple[StaraZaplata, ...], ...]
    niejasne: tuple[tuple[StaraZaplata, ...], ...]


def zbierz(z: Zrodlo, strona: Strona, faktura_id: int) -> tuple[StaraZaplata, ...]:
    """Zapłaty brutto faktury z czterech źródeł, w kolejności tabel.

    Kwota jest wyrażona jako skutek dla faktury: przy sprzedaży wpływ jest dodatni, a przy zakupie
    wydatek jest dodatni, więc zwrot od dostawcy daje kwotę ujemną. Sprzedaż nie ma zapłat bez
    rachunku, bo stary program nie zapisywał ich dla tej strony.
    """
    sprzedaz = strona is Strona.SPRZEDAZ
    klucz = "faktura_sprzedazy_id" if sprzedaz else "faktura_zakupu_id"
    pozycje = list(z.wiersze("wyciag_pozycja"))
    po_id = {str(p["id"]): p for p in pozycje}
    zaplaty: list[StaraZaplata] = []

    for p in pozycje:
        if p[klucz] == faktura_id:
            kwota = _skutek(_grosze(p["kwota"]), sprzedaz)
            zaplaty.append(
                _zaplata(
                    Pochodzenie("wyciag_pozycja", str(p["id"])),
                    ZrodloZaplaty.WYCIAG,
                    _data(p["data_waluty"]),
                    kwota,
                )
            )

    # Przydział to część pozycji wyciągu. Jego znak bierze się ze znaku pozycji, bo przydział
    # sam nie ma znaku, a kwota w tabeli jest zawsze dodatnia.
    przypisanie = "wyciag_pozycja_przypisanie" if sprzedaz else "wyciag_pozycja_przypisanie_zakup"
    for a in z.wiersze(przypisanie):
        if a[klucz] == faktura_id:
            pozycja = po_id[str(a["pozycja_id"])]
            znak = 1 if _grosze(pozycja["kwota"]) >= 0 else -1
            kwota = _skutek(znak * _liczba(a["kwota_grosze"]), sprzedaz)
            zaplaty.append(
                _zaplata(
                    Pochodzenie(przypisanie, str(a["id"])),
                    ZrodloZaplaty.PRZYDZIAL,
                    _data(pozycja["data_waluty"]),
                    kwota,
                )
            )

    if not sprzedaz:
        for b in z.wiersze("zaplata_bez_rachunku"):
            if b["faktura_zakupu_id"] == faktura_id:
                zaplaty.append(
                    _zaplata(
                        Pochodzenie("zaplata_bez_rachunku", str(b["id"])),
                        ZrodloZaplaty.BEZ_RACHUNKU,
                        _data(b["data"]),
                        _grosze(b["kwota"]),
                    )
                )

    # Wpis ręczny jest dodatni niezależnie od strony, bo zapisuje samą kwotę zapłaty.
    vat = "vat_kasowy_zaplata" if sprzedaz else "vat_kasowy_zaplata_zakup"
    for v in z.wiersze(vat):
        if v[klucz] == faktura_id:
            zaplaty.append(
                _zaplata(
                    Pochodzenie(vat, str(v["id"])),
                    ZrodloZaplaty.VAT_KASOWY,
                    _data(v["data_zaplaty"]),
                    _grosze(v["kwota_brutto"]),
                )
            )

    return tuple(zaplaty)


def polacz(
    zaplaty: tuple[StaraZaplata, ...],
    brutto_gr: int,
    pytaj: Callable[[tuple[StaraZaplata, ...], tuple[str, ...]], str | None],
) -> Polaczenie:
    """Grupuje wiersze jednej faktury w zapłaty. Jedna grupa to jedna wpłata, także gdy ma kilka wierszy.

    Wiersze łączy się tylko w obrębie klastra: ten sam dzień, ta sama kwota i różne źródła. Dwa wiersze
    tego samego źródła to dwie różne operacje, więc się nie łączą. Gdy suma zapłat przekracza brutto,
    jednoznaczny podział łączy program sam. W pozostałych przypadkach pyta `pytaj` o liczbę zapłat, a
    odpowiedź `None` albo podział, którego nie da się wskazać jednoznacznie, trafia do `niejasne`.
    Brak odpowiedzi nie jest zerem, więc takie wiersze nie wchodzą do `zaplaty`.
    """
    suma = _suma(zaplaty)
    przekracza = suma is not None and suma > brutto_gr
    wynik: list[tuple[StaraZaplata, ...]] = []
    niejasne: list[tuple[StaraZaplata, ...]] = []

    for klaster in _klastry(zaplaty):
        najwiecej_z_zrodla = max(Counter(w.rodzaj for w in klaster).values())
        if najwiecej_z_zrodla == len(klaster):
            wynik.extend((w,) for w in klaster)
            continue

        najmniej_zaplat = najwiecej_z_zrodla
        if przekracza:
            podzialy = _podzialy(klaster, najmniej_zaplat)
            if len(podzialy) == 1:
                wynik.extend(podzialy[0])
                continue

        opcje = tuple(f"{_PREFIKS_WYBORU}{n}" for n in range(najmniej_zaplat, len(klaster) + 1))
        odpowiedz = pytaj(tuple(klaster), opcje)
        if odpowiedz is None:
            niejasne.append(tuple(klaster))
            continue
        podzialy = _podzialy(klaster, _liczba_zaplat(odpowiedz, opcje))
        if len(podzialy) == 1:
            wynik.extend(podzialy[0])
        else:
            niejasne.append(tuple(klaster))

    return Polaczenie(zaplaty=tuple(wynik), niejasne=tuple(niejasne))


def _zaplata(zrodlo: Pochodzenie, rodzaj: ZrodloZaplaty, data: date, kwota_gr: int) -> StaraZaplata:
    return StaraZaplata(zrodlo=zrodlo, rodzaj=rodzaj, data=data, kwota_gr=kwota_gr, waluta=_WALUTA, kwota_wal=None)


def _skutek(kwota_wyciagu_gr: int, sprzedaz: bool) -> int:
    """Przy zakupie wypływ z wyciągu jest wydatkiem, więc znak się odwraca."""
    return kwota_wyciagu_gr if sprzedaz else -kwota_wyciagu_gr


def _grosze(wartosc: object) -> int:
    grosze = na_gr(_tekst(wartosc))
    if grosze is None:
        raise ValueError("Kwota zapłaty jest pusta, a kolumna jest NOT NULL.")
    return grosze


def _data(wartosc: object) -> date:
    return date.fromisoformat(_tekst(wartosc))


def _tekst(wartosc: object) -> str:
    if not isinstance(wartosc, str):
        raise TypeError(f"Oczekiwano tekstu z bazy, jest {type(wartosc).__name__}.")
    return wartosc


def _liczba(wartosc: object) -> int:
    if not isinstance(wartosc, int) or isinstance(wartosc, bool):
        raise TypeError(f"Oczekiwano liczby całkowitej z bazy, jest {type(wartosc).__name__}.")
    return wartosc


def _suma(zaplaty: tuple[StaraZaplata, ...]) -> int | None:
    """Suma kwot w groszach albo `None`, gdy któraś kwota jest nieznana."""
    if any(z.kwota_gr is None for z in zaplaty):
        return None
    return sum(z.kwota_gr for z in zaplaty if z.kwota_gr is not None)


def _klastry(zaplaty: tuple[StaraZaplata, ...]) -> list[list[StaraZaplata]]:
    """Wiersze o tym samym dniu i tej samej kwocie. Wiersz bez kwoty stoi sam."""
    klastry: list[list[StaraZaplata]] = []
    for z in zaplaty:
        if z.kwota_gr is not None:
            for k in klastry:
                if k[0].data == z.data and k[0].kwota_gr == z.kwota_gr:
                    k.append(z)
                    break
            else:
                klastry.append([z])
        else:
            klastry.append([z])
    return klastry


def _podzialy(wiersze: list[StaraZaplata], n: int) -> list[tuple[tuple[StaraZaplata, ...], ...]]:
    """Podziały wierszy na `n` zapłat. Żadna zapłata nie ma dwóch wierszy tego samego źródła."""
    wynik: list[tuple[tuple[StaraZaplata, ...], ...]] = []
    grupy: list[list[StaraZaplata]] = []

    def idz(i: int) -> None:
        if i == len(wiersze):
            if len(grupy) == n:
                wynik.append(tuple(tuple(g) for g in grupy))
            return
        w = wiersze[i]
        for g in grupy:
            if all(x.rodzaj is not w.rodzaj for x in g):
                g.append(w)
                idz(i + 1)
                g.pop()
        if len(grupy) < n:
            grupy.append([w])
            idz(i + 1)
            grupy.pop()

    idz(0)
    return wynik


def _liczba_zaplat(odpowiedz: str, opcje: tuple[str, ...]) -> int:
    if odpowiedz not in opcje:
        raise ValueError(f"Odpowiedź {odpowiedz!r} nie jest wśród wyborów {opcje}.")
    return int(odpowiedz.removeprefix(_PREFIKS_WYBORU))
