"""Stan faktury sprzedaży dla innych modułów: gdzie jest w drodze do KSeF, termin dosłania i daty z reguły.

Odczyt wierszy jest w `baza.py`. Tutaj są wybory ze stanu, termin z reguły `faktury.termin_doslania` i dzień w Polsce.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum, auto
from typing import TypeVar

from eliczydlo.moduly.faktury import baza
from eliczydlo.moduly.faktury.baza import RodzajKomunikatu, WierszKomunikatu
from eliczydlo.moduly.faktury.dane import SposobWystawienia
from eliczydlo.moduly.faktury.dane_daty import DaneDatFaktury
from eliczydlo.moduly.faktury.dane_doslanie import DaneDoslania, KomunikatAwarii, TrybOffline
from eliczydlo.moduly.faktury.reguly import DATY, TERMIN_DOSLANIA
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.zegar import WARSZAWA

_T = TypeVar("_T")

# Odmowa reguły dosłania, gdy awaria albo niedostępność jeszcze trwa. Wtedy termin jest nieznany, a nie błędny.
KOD_PRZYCZYNA_TRWA = "faktury.przyczyna_trwa"

# Tryby, w których faktura wymaga dosłania. Awaria całkowita i poza KSeF do tej listy nie wchodzą.
_TRYB_DOSLANIA: dict[SposobWystawienia, TrybOffline] = {
    SposobWystawienia.OFFLINE24: TrybOffline.OFFLINE24,
    SposobWystawienia.NIEDOSTEPNOSC: TrybOffline.NIEDOSTEPNOSC,
    SposobWystawienia.AWARIA: TrybOffline.AWARIA,
}

_RODZAJE_AWARII = (RodzajKomunikatu.AWARIA, RodzajKomunikatu.AWARIA_CALKOWITA)


class StanFaktury(Enum):
    SZKIC = auto()
    POZA_KSEF = auto()
    DO_WYSLANIA = auto()
    DO_DOSLANIA = auto()
    W_TOKU = auto()
    NIEROZSTRZYGNIETA = auto()
    PRZYJETA = auto()
    ODRZUCONA = auto()
    BEZ_DOSYLKI = auto()


@dataclass(frozen=True, slots=True)
class StanDoslania:
    faktura_id: int
    stan: StanFaktury
    # Ostatni dzień dosłania. None bez terminu: szkic, brak dosyłki albo przyczyna jeszcze trwa.
    termin: date | None
    # Dni po terminie liczone od podanego dnia; 0 w terminie, None bez terminu.
    po_terminie_dni: int | None


def wymagane(wartosc: _T | None, pole: str) -> _T:
    """Pole, które zatwierdzona faktura ma zawsze. Brak oznacza błąd zapisu, nie sytuację dla użytkownika."""
    if wartosc is None:
        raise ValueError(f"Pole {pole} zatwierdzonej faktury jest puste: błąd programu.")
    return wartosc


def wczytaj_fakture(k: Kontekst, faktura_id: int) -> baza.WierszFaktury:
    wiersz = baza.faktura(k.conn, faktura_id)
    if wiersz is None:
        raise ValueError(f"Nie ma faktury sprzedaży o numerze {faktura_id}: błąd wywołania.")
    return wiersz


def sposob_faktury(wiersz: baza.WierszFaktury) -> SposobWystawienia:
    return SposobWystawienia[wymagane(wiersz.sposob, "sposob")]


def data_wystawienia(wiersz: baza.WierszFaktury) -> date:
    return date.fromisoformat(wymagane(wiersz.data_wystawienia, "data_wystawienia"))


def dzien_polski(chwila: str) -> date:
    """Dzień w Polsce z chwili zapisanej w bazie, np. `2026-03-31T22:30:00.000Z`. Chwila bez strefy to błąd programu."""
    wartosc = datetime.fromisoformat(chwila)
    if wartosc.tzinfo is None:
        raise ValueError(f"Chwila {chwila} nie ma strefy: błąd programu.")
    return wartosc.astimezone(WARSZAWA).date()


def przeslano_do_ksef(k: Kontekst, wiersz: baza.WierszFaktury) -> date | None:
    """Dzień przesłania do KSeF. Bez przyjętej próby liczy się dzień nadania numeru, np. przy przeniesionej fakturze."""
    ostatnia = baza.ostatnia_wysylka(k.conn, wymagane(wiersz.id, "id"))
    if ostatnia is not None and ostatnia.wynik == "przyjete" and ostatnia.wyslano is not None:
        return dzien_polski(ostatnia.wyslano)
    if wiersz.nr_ksef_nadano is not None:
        return dzien_polski(wiersz.nr_ksef_nadano)
    return None


def stan_doslania(k: Kontekst, faktura_id: int, dzien: date) -> StanDoslania:
    wiersz = wczytaj_fakture(k, faktura_id)
    if wiersz.zatwierdzono is None:
        return StanDoslania(faktura_id, StanFaktury.SZKIC, None, None)
    if wiersz.nr_ksef is not None:
        return StanDoslania(faktura_id, StanFaktury.PRZYJETA, None, None)
    sposob = sposob_faktury(wiersz)
    if sposob in (SposobWystawienia.POZA_KSEF, SposobWystawienia.AWARIA_CALKOWITA):
        return StanDoslania(faktura_id, StanFaktury.POZA_KSEF, None, None)
    ostatnia = baza.ostatnia_wysylka(k.conn, faktura_id)
    if ostatnia is not None and ostatnia.wynik == "odrzucone":
        return StanDoslania(faktura_id, StanFaktury.ODRZUCONA, None, None)
    if ostatnia is not None and ostatnia.zakonczono is None:
        # Otwarta próba bez numeru referencyjnego nie wie jeszcze, czy KSeF ją przyjął.
        stan = StanFaktury.W_TOKU if ostatnia.numer_referencyjny is not None else StanFaktury.NIEROZSTRZYGNIETA
        return StanDoslania(faktura_id, stan, None, None)
    if sposob is SposobWystawienia.KSEF:
        return StanDoslania(faktura_id, StanFaktury.DO_WYSLANIA, None, None)

    wynik = _termin_doslania(k, wiersz, _kolejne(k, wiersz))
    if wynik is None:
        return StanDoslania(faktura_id, StanFaktury.DO_DOSLANIA, None, None)
    if not _bool(wynik, "dosylka_wymagana"):
        return StanDoslania(faktura_id, StanFaktury.BEZ_DOSYLKI, None, None)
    termin = _data(wynik, "termin_doslania")
    return StanDoslania(faktura_id, StanFaktury.DO_DOSLANIA, termin, max(0, (dzien - termin).days))


def daty(k: Kontekst, faktura_id: int) -> Obliczenie:
    wiersz = wczytaj_fakture(k, faktura_id)
    sposob = sposob_faktury(wiersz)
    awaria = False
    if sposob is SposobWystawienia.OFFLINE24:
        kolejne = _kolejne(k, wiersz)
        awaria = _awaria_po_wystawieniu(_termin_doslania(k, wiersz, kolejne), kolejne)
    numer_nadano = None if wiersz.nr_ksef_nadano is None else dzien_polski(wiersz.nr_ksef_nadano)
    otrzymano = None if wiersz.otrzymano_poza_ksef is None else date.fromisoformat(wiersz.otrzymano_poza_ksef)
    dane = DaneDatFaktury(
        sposob=sposob,
        przeslano=przeslano_do_ksef(k, wiersz),
        numer_nadano=numer_nadano,
        otrzymano_poza_ksef=otrzymano,
        # NULL w `nabywca_ust4` to faktura przeniesiona bez zapisanej zgody, a ta liczy się jak fałsz.
        nabywca_ust4=wiersz.nabywca_ust4 == 1,
        awaria_po_wystawieniu=awaria,
    )
    dzien = data_wystawienia(wiersz)
    return policz(DATY, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _przyczyna(k: Kontekst, wiersz: baza.WierszFaktury) -> WierszKomunikatu | None:
    """Komunikat, z którego liczy się termin. Cofnięty zastępuje czynny tego rodzaju na dzień wystawienia."""
    if wiersz.komunikat_id is None:
        return None
    przyczyna = baza.komunikat(k.conn, wiersz.komunikat_id)
    if przyczyna is None or baza.jest_czynny(k.conn, przyczyna.id):
        return przyczyna
    # Faktury nie przepina się na inny komunikat, więc zastępcę szuka się po rodzaju i dniu wystawienia.
    return baza.czynny_na_dzien(k.conn, przyczyna.rodzaj, data_wystawienia(wiersz))


def _kolejne(k: Kontekst, wiersz: baza.WierszFaktury) -> tuple[WierszKomunikatu, ...]:
    """Czynne awarie zamieszczone od wystawienia, bez przyczyny. Kolejność jak w bazie: po dniu zamieszczenia."""
    dzien = data_wystawienia(wiersz)
    przyczyna = _przyczyna(k, wiersz)
    return tuple(
        komunikat
        for komunikat in baza.czynne_komunikaty(k.conn)
        if komunikat.rodzaj in _RODZAJE_AWARII
        and komunikat.zamieszczono >= dzien
        and (przyczyna is None or komunikat.id != przyczyna.id)
    )


def _termin_doslania(
    k: Kontekst, wiersz: baza.WierszFaktury, kolejne: tuple[WierszKomunikatu, ...]
) -> Obliczenie | None:
    """Wynik reguły dosłania. None, gdy przyczyna jeszcze trwa, bo wtedy granicy nie ma."""
    tryb = _TRYB_DOSLANIA[sposob_faktury(wiersz)]
    przyczyna = _przyczyna(k, wiersz)
    koniec = None if przyczyna is None else przyczyna.zakonczono
    dane = DaneDoslania(
        tryb=tryb,
        koniec_przyczyny=koniec,
        kolejne=tuple(
            KomunikatAwarii(
                zamieszczono=komunikat.zamieszczono,
                koniec=komunikat.zakonczono,
                srodki_przekazu=komunikat.rodzaj is RodzajKomunikatu.AWARIA_CALKOWITA,
            )
            for komunikat in kolejne
        ),
    )
    dzien = data_wystawienia(wiersz)
    try:
        return policz(TERMIN_DOSLANIA, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)
    except Odmowa as odmowa:
        if odmowa.kod == KOD_PRZYCZYNA_TRWA:
            return None
        raise


def _awaria_po_wystawieniu(wynik: Obliczenie | None, kolejne: tuple[WierszKomunikatu, ...]) -> bool:
    """Prawda, gdy czynna awaria BIP zamieszczona po wystawieniu jest w terminie dosłania faktury offline24."""
    if wynik is None:
        return False
    return any(
        komunikat.rodzaj is RodzajKomunikatu.AWARIA and _wartosc(wynik, f"w_terminie.{i}") is True
        for i, komunikat in enumerate(kolejne)
    )


def _wartosc(wynik: Obliczenie, klucz: str) -> object:
    # Brak ustalenia to nie błąd: reguła nie ocenia każdego komunikatu, np. po komunikacie w środkach przekazu.
    for ustalenie in wynik.ustalenia:
        if ustalenie.klucz == klucz:
            return ustalenie.wartosc
    return None


def _bool(wynik: Obliczenie, klucz: str) -> bool:
    wartosc = wynik.ustalenie(klucz).wartosc
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ustalenie {klucz} nie jest prawdą ani fałszem: błąd reguły.")
    return wartosc


def _data(wynik: Obliczenie, klucz: str) -> date:
    wartosc = wynik.ustalenie(klucz).wartosc
    if not isinstance(wartosc, date):
        raise ValueError(f"Ustalenie {klucz} nie jest datą: błąd reguły.")
    return wartosc
