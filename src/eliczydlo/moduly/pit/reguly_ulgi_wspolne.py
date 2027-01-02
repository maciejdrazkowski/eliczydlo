"""Wspólne części reguł ulg firmy: tabela wyboru dla zestawu A i rozliczenie z resztami z lat wcześniejszych."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_ulgi_firmy import ResztaUlgiZLat
from eliczydlo.moduly.pit.podstawy import ULGA_NIE_DLA_SPOLKI
from eliczydlo.silnik.firma import Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota
from eliczydlo.silnik.wybor import Brak, Gdy, Regula, Stan, Wiersz


def zestaw_a[D](od: date, regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    # Ulgi związane z działalnością liczą się na skali i liniowym. Na ryczałcie, u wspólnika i w spółkach odmawiają.
    return (
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY)), regula, Okno(od, None)),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.RYCZALT,)),
            stan=Stan.NIE_DOTYCZY,
            kod="pit.ulga_nie_na_ryczalcie",
            komunikat="Ta ulga nie przysługuje przy ryczałcie od przychodów.",
            co_dalej="Na ryczałcie odliczysz termomodernizację, zabytki i terminal.",
            okno=Okno(od, None),
        ),
        *_braki_spolek(od),
    )


def zestaw_b[D](od: date, regula: Regula[D]) -> tuple[Wiersz[D] | Brak, ...]:
    # Termomodernizacja i zabytki liczą się też na ryczałcie (art. 11 ust. 1 i 2 ustawy o ryczałcie).
    return (
        Wiersz(Gdy(opodatkowanie=(Opodatkowanie.SKALA, Opodatkowanie.LINIOWY, Opodatkowanie.RYCZALT)), regula,
               Okno(od, None)),
        *_braki_spolek(od),
    )


def _braki_spolek(od: date) -> tuple[Brak, Brak]:
    # U wspólnika spółki cywilnej i w spółkach kapitałowych ulgi odmawiają tak samo w obu zestawach.
    return (
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.U_WSPOLNIKOW,)),
            stan=Stan.NIE_DOTYCZY,
            kod="pit.ulga_u_wspolnika",
            komunikat="Ulgę rozlicza wspólnik, a nie spółka cywilna.",
            co_dalej="Wybierz wspólnika.",
            okno=Okno(od, None),
        ),
        Brak(
            gdy=Gdy(opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            stan=Stan.NIE_DOTYCZY,
            kod=ULGA_NIE_DLA_SPOLKI[0],
            komunikat=ULGA_NIE_DLA_SPOLKI[1],
            co_dalej=ULGA_NIE_DLA_SPOLKI[2],
            okno=Okno(od, None),
        ),
    )


def _kwota_klucza(r: Rachunek, klucz: str) -> Kwota:
    # Kwota policzona w `rozlicz` wraca do reguły po kluczu, bo `rozlicz` oddaje tylko odliczenie.
    for kwota in r.kwoty:
        if kwota.klucz == klucz:
            return kwota
    raise ValueError(f"Brak kwoty {klucz} w rachunku.")


def kwota_reszty_roku(r: Rachunek, j: int) -> Kwota:
    """Część kwoty roku `j`, która nie weszła w odliczenie i przechodzi na kolejne lata."""
    return _kwota_klucza(r, f"reszta_roku.{j}")


def kwota_odliczenia_roku(r: Rachunek, j: int) -> Kwota:
    """Odliczenie z kwoty roku `j` w tym roku."""
    return _kwota_klucza(r, f"odliczenie_roku.{j}")


def _biezace(
    r: Rachunek, biezace: tuple[Kwota, ...], limit: Kwota, odliczenia: list[Kwota], p: tuple[Podstawa, ...]
) -> Kwota:
    for j, kwota in enumerate(biezace):
        odliczenie = r.mniejsza(f"odliczenie_roku.{j}", "Odliczenie z kwoty roku", kwota, limit, przepisy=p)
        odliczenia.append(odliczenie)
        r.roznica(f"reszta_roku.{j}", "Kwota roku, której nie odliczono", kwota, odliczenie, przepisy=p)
        limit = r.roznica(f"limit_po_roku.{j}", "Limit po odliczeniu z roku", limit, odliczenie, przepisy=p)
    return limit


def _reszty(
    r: Rachunek,
    reszty: tuple[ResztaUlgiZLat, ...],
    w_terminie: list[bool],
    limit: Kwota,
    odliczenia: list[Kwota],
    p: tuple[Podstawa, ...],
) -> Kwota:
    for i, reszta in enumerate(reszty):
        kwota = r.dana(f"reszta.{i}", "Kwota ulgi z lat wcześniejszych", reszta.kwota, Jednostka.ZL)
        if not w_terminie[i]:
            # Po terminie reszta przepada: nie zajmuje limitu i nie wchodzi do odliczenia.
            odliczenia.append(r.zero(f"odliczenie_reszty.{i}", "Reszta po terminie", "Termin odliczenia minął.", p))
            continue
        odliczenie = r.mniejsza(f"odliczenie_reszty.{i}", "Odliczenie z reszty", kwota, limit, przepisy=p)
        odliczenia.append(odliczenie)
        limit = r.roznica(f"limit_po_reszcie.{i}", "Limit po odliczeniu z reszty", limit, odliczenie, przepisy=p)
    return limit


def rozlicz(
    r: Rachunek,
    reszty: tuple[ResztaUlgiZLat, ...],
    biezace: tuple[Kwota, ...],
    limit: Kwota,
    lata: Kwota | None,
    p: tuple[Podstawa, ...],
    *,
    najpierw_biezace: bool = False,
) -> Kwota:
    """Odliczenie w roku z resztami z lat wcześniejszych i kwotami roku.

    Kolejność wynika z `najpierw_biezace`. Kwoty, które zostają na kolejne lata, czyta reguła po kluczach
    `reszta_roku.{j}` i `reszta.{i}`.
    """
    w_terminie: list[bool] = []
    if reszty:
        if lata is None:
            raise ValueError("Reszty ulgi wymagają liczby lat odliczenia.")
        for i, reszta in enumerate(reszty):
            ostatni = r.przesun(
                f"ostatni_dzien.{i}", "Ostatni dzień odliczenia z reszty", reszta.koniec_roku_liczenia, lata, p
            )
            w_terminie.append(
                r.porownaj_dni(
                    f"w_terminie.{i}", "Reszta w terminie odliczenia", r.dzien, Relacja.NIE_WIEKSZE, ostatni, p
                )
            )
    odliczenia: list[Kwota] = []
    if najpierw_biezace:
        limit = _biezace(r, biezace, limit, odliczenia, p)
        _reszty(r, reszty, w_terminie, limit, odliczenia, p)
    else:
        limit = _reszty(r, reszty, w_terminie, limit, odliczenia, p)
        _biezace(r, biezace, limit, odliczenia, p)
    return r.suma("odliczenie", "Odliczenie w roku", *odliczenia, przepisy=p)


def doliczenia_roku(
    r: Rachunek, kwoty_roku: dict[int, list[Kwota]], typ: str, p: tuple[Podstawa, ...]
) -> list[Kwota]:
    """Doliczenie z każdego roku jako `doliczenie_rok.{rok}.{typ}`. Zera się pomija, żeby nie było pustych kluczy."""
    wynik: list[Kwota] = []
    for rok, kwoty in sorted(kwoty_roku.items()):
        suma = r.suma(f"doliczenie_rok.{rok}.{typ}", "Doliczenie z roku odliczenia", *kwoty, przepisy=p)
        if suma.wartosc > 0:
            wynik.append(suma)
    return wynik
