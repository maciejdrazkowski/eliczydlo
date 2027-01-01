"""Adapter modułu pcc po stronie nowego silnika: czynności zapisuje i czyta usługa `eliczydlo.moduly.pcc.usluga`.

Kontekst bierze z `porownanie.nowe`, a połączenie zamyka po każdej funkcji, bo porównanie nie ma bloku `with`.
Każde pole przykładu, które nowy silnik zna (pola `ZapiszCzynnosc`), idzie do usługi bez zmiany. Odmowę usługi
zgłasza `Odmowa` z `eliczydlo.silnik.odmowa`, a porównanie zapisuje ją jako odmowę z kodem.
"""

from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any, get_args, get_type_hints

from eliczydlo.moduly.pcc import usluga
from eliczydlo.moduly.pcc import dane as pcc_dane
from eliczydlo.silnik.odmowa import Odmowa
from porownanie.model import Obserwacja, Pytanie, Rodzaj, Srodowisko, Zdarzenie
from porownanie.nowe import kontekst

OPERACJA_ZAPISU = "pcc.czynnosc_zapisz"
OPERACJA_WYCOFANIA = "pcc.czynnosc_wycofaj"
PYTANIE = "pcc.czynnosc"
POLE_PODATKU = "podatek"
POLE_TERMINU = "pcc.termin_zaplaty"
POLE_TERMINU_PO_POWOLANIU = "pcc.termin_po_powolaniu"
BRAK_TERMINU = "nie ma"
BRAK_KWOTY = "brak kwoty"
KLUCZ_TERMINU_ZAPLATY = "pcc.termin_zaplaty"
KLUCZ_TERMINU_PO_POWOLANIU = "pcc.termin_po_powolaniu"

# Zapisy odrzucone przez usługę w tym samym procesie co odpowiedzi (jak w `porownanie.adaptery.pcc_stary`): klucz to dzień,
# rodzaj, kwota i pożyczkodawca z danych zdarzenia, a wartość to kod odmowy usługi.
_ODRZUCONE: dict[tuple[date, str, Decimal, str | None], str] = {}


def wykonaj(s: Srodowisko, z: Zdarzenie) -> None:
    if z.operacja == OPERACJA_WYCOFANIA:
        _wycofaj(s, z)
        return
    if z.operacja != OPERACJA_ZAPISU:
        raise ValueError(f"pcc: nowy silnik nie zna operacji {z.operacja}")
    p = _zapis(z)
    # Zdarzenie liczy się w dniu, w którym zaszło, tak jak w starym programie (zegar usługi stoi na tym dniu).
    k = kontekst(Srodowisko(katalog=s.katalog, baza=s.baza, config=s.config, dzien=z.dzien))
    try:
        usluga.zapisz_czynnosc(k, p)
    except Odmowa as blad:
        # Odmowa nic nie zapisuje. Pytanie o tę czynność zgłasza ją jako odmowę (`odpowiedz`).
        dane = _dane(z.dane)
        _ODRZUCONE[(z.dzien, dane["rodzaj"], Decimal(dane["wartosc"]), dane.get("pozyczkodawca"))] = blad.kod
    finally:
        k.conn.close()


def _wycofaj(s: Srodowisko, z: Zdarzenie) -> None:
    dane = _dane(z.dane)
    k = kontekst(s)
    try:
        czynnosci = usluga.lista_czynnosci(k).wiersze
        pasujace = [c for c in czynnosci if _pasuje(c, z.dzien, dane)]
        if len(pasujace) != 1:
            raise ValueError(f"pcc: nowy silnik ma {len(pasujace)} czynności do wycofania, oczekiwano jednej")
        usluga.wycofaj_czynnosc(k, pcc_dane.WycofajCzynnosc(czynnosc_id=pasujace[0].id, powod=dane["powod"]))
    finally:
        k.conn.close()


def odpowiedz(s: Srodowisko, q: Pytanie) -> tuple[Obserwacja, ...]:
    if q.co != PYTANIE:
        raise ValueError(f"pcc: nowy silnik nie zna pytania {q.co}")
    if set(q.pola) - {POLE_PODATKU, POLE_TERMINU, POLE_TERMINU_PO_POWOLANIU}:
        raise ValueError(f"pcc: pytanie {PYTANIE} ma pola podatek, pcc.termin_zaplaty i pcc.termin_po_powolaniu, podano {q.pola}")
    dane = _dane(q.dane)
    k = kontekst(s)
    try:
        czynnosci = usluga.lista_czynnosci(k).wiersze
    finally:
        k.conn.close()
    pasujace = [c for c in czynnosci if _pasuje(c, q.na_dzien, dane)]
    if not pasujace:
        kod = _ODRZUCONE.get((q.na_dzien, dane["rodzaj"], Decimal(dane["wartosc"]), dane.get("pozyczkodawca")))
        if kod is None:
            raise ValueError(f"pcc: nowy silnik nie ma czynności i nie odrzucił zapisu dla {q.na_dzien}")
        return (Obserwacja("*", Rodzaj.ODMOWA, kod),)
    if len(pasujace) != 1:
        raise ValueError(f"pcc: nowy silnik ma {len(pasujace)} czynności pasujących do zdarzenia, oczekiwano jednej")
    c = pasujace[0]
    wynik: list[Obserwacja] = []
    for pole in q.pola:
        # Czynność przeniesiona bez kwoty nie ma podatku ani terminu, więc każde pole niesie to jawnie.
        if c.podatek is None:
            wynik.append(Obserwacja(pole, Rodzaj.TEKST, BRAK_KWOTY))
        elif pole == POLE_PODATKU:
            wynik.append(Obserwacja(pole, Rodzaj.KWOTA, str(c.podatek)))
        elif pole == POLE_TERMINU_PO_POWOLANIU:
            po_powolaniu = _termin_po_powolaniu(c)
            if po_powolaniu is None:
                wynik.append(Obserwacja(pole, Rodzaj.TEKST, BRAK_TERMINU))
            else:
                wynik.append(Obserwacja(pole, Rodzaj.DATA, po_powolaniu.isoformat()))
        elif (termin := _termin_zaplaty(c)) is None:
            wynik.append(Obserwacja(pole, Rodzaj.TEKST, BRAK_TERMINU))
        else:
            wynik.append(Obserwacja(pole, Rodzaj.DATA, termin.isoformat()))
    return tuple(wynik)


def _termin_po_powolaniu(c: pcc_dane.Czynnosc) -> date | None:
    if c.obliczenie is None:
        return None
    termin = c.obliczenie.termin(KLUCZ_TERMINU_PO_POWOLANIU)
    return None if termin is None else termin.dzien


def _termin_zaplaty(c: pcc_dane.Czynnosc) -> date | None:
    # Pole `pcc.termin_zaplaty` to termin z umowy. Gdy jest termin po powołaniu (ujawniona pożyczka po końcu pięciu
    # lat), termin z umowy już minął i nie jest terminem zapłaty, a ten ma swój klucz, więc pole jest puste.
    if c.obliczenie is None or c.obliczenie.termin(KLUCZ_TERMINU_PO_POWOLANIU) is not None:
        return None
    termin = c.obliczenie.termin(KLUCZ_TERMINU_ZAPLATY)
    return None if termin is None else termin.dzien


def _zapis(z: Zdarzenie) -> pcc_dane.ZapiszCzynnosc:
    dane = _dane(z.dane)
    typy = get_type_hints(pcc_dane.ZapiszCzynnosc)
    nieznane = sorted(k for k in dane if k not in typy and k not in ("rodzaj", "wartosc"))
    if nieznane:
        raise ValueError(f"pcc: nowy silnik nie zna pól {', '.join(nieznane)}")
    # Nazwy i typy pól idą z `get_type_hints`, a typ każdej wartości zna dopiero `_wartosc`, więc słownik ma typ `Any`.
    pola: dict[str, Any] = {
        klucz: _wartosc(_typ(typy[klucz]), klucz, tekst)
        for klucz, tekst in dane.items()
        if klucz not in ("rodzaj", "wartosc")
    }
    return pcc_dane.ZapiszCzynnosc(
        rodzaj=_enum(pcc_dane.Rodzaj, dane["rodzaj"]),
        dzien=z.dzien,
        wartosc=Decimal(dane["wartosc"]),
        **pola,
    )


def _pasuje(c: pcc_dane.Czynnosc, dzien: date, dane: dict[str, str]) -> bool:
    """Czy czynność to ta zapisana zdarzeniem: dopasowanie po dniu, rodzaju, kwocie i pożyczkodawcy."""
    pozyczkodawca = _enum(pcc_dane.Pozyczkodawca, dane["pozyczkodawca"]) if "pozyczkodawca" in dane else None
    return (
        c.dzien == dzien
        and c.dane.rodzaj is _enum(pcc_dane.Rodzaj, dane["rodzaj"])
        and c.dane.wartosc == Decimal(dane["wartosc"])
        and c.dane.pozyczkodawca is pozyczkodawca
    )


def _dane(pary: tuple[tuple[str, str], ...]) -> dict[str, str]:
    dane = dict(pary)
    if len(dane) != len(pary):
        raise ValueError("pcc: klucz danych występuje dwa razy")
    return dane


def _typ(hint: object) -> object:
    """Typ pola bez `None`: `Decimal | None` daje `Decimal`."""
    args = [a for a in get_args(hint) if a is not type(None)]
    return args[0] if args else hint


def _wartosc(typ: object, klucz: str, tekst: str) -> object:
    if typ is bool:
        return _bool(tekst)
    if typ is Decimal:
        return Decimal(tekst)
    if typ is date:
        return date.fromisoformat(tekst)
    if isinstance(typ, type) and issubclass(typ, Enum):
        return _enum(typ, tekst)
    raise TypeError(f"pcc: nieobsługiwany typ pola {klucz}: {typ!r}")


def _enum[E: Enum](typ: type[E], nazwa: str) -> E:
    if nazwa not in typ.__members__:
        raise ValueError(f"pcc: nowy silnik nie zna wartości {nazwa} typu {typ.__name__}")
    return typ[nazwa]


def _bool(tekst: str) -> bool:
    if tekst not in ("true", "false"):
        raise ValueError(f"pcc: wartość logiczna {tekst!r} spoza true i false")
    return tekst == "true"
