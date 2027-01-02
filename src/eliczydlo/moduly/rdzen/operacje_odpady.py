"""Operacje odpadów i BDO: ewidencja odpadów roku, sprawdzenie obowiązków, zakończenie i złożenie sprawozdania.

Żadnych reguł, SQL ani sieci. Każda operacja wywołuje funkcję z `usluga_odpady`.
"""

from __future__ import annotations

from datetime import date
from typing import Never

from eliczydlo.moduly.rdzen import usluga_odpady
from eliczydlo.moduly.rdzen.dane_odpady import (
    SprawdzBdo,
    SprawdzZakonczenieBdo,
    WycofajOdpad,
    WynikBdo,
    ZapiszOdpad,
    ZapiszZlozenieBdo,
)
from eliczydlo.operacje.deklaracja import Operacja, PoleWejscia, Skutek, WynikKarta
from eliczydlo.silnik.slad import Obliczenie


def _zdanie_zapisu(_: int) -> str:
    return "Zapisano odpad w ewidencji roku."


def _zdanie_wycofania(_: None) -> str:
    return "Wycofano wpis odpadu z ewidencji roku."


def _zdanie_zlozenia(_: int) -> str:
    return "Złożenie sprawozdania BDO zostało odnotowane."


def _zdanie_bdo(w: WynikBdo) -> str:
    czesci = [
        (
            "Wpis do rejestru BDO z tytułu wytwarzania i transportu odpadów jest wymagany."
            if w.wpis_wymagany
            else "Z tytułu wytwarzania i transportu odpadów wpisu do rejestru BDO nie trzeba."
        ),
        "Program nie sprawdza wpisu z tytułu opakowań, toreb, sprzętu, baterii i pojazdów.",
        "Prowadzi się ewidencję wytwórcy." if w.ewidencja_wytworcy else "Ewidencji wytwórcy nie ma.",
        "Prowadzi się ewidencję transportu." if w.ewidencja_transportu else "Ewidencji transportu nie ma.",
    ]
    if w.uproszczona is not None:
        czesci.append("Ewidencja jest uproszczona." if w.uproszczona else "Ewidencja nie jest uproszczona.")
    if w.sprawozdanie is not None:
        czesci.append(f"Sprawozdanie składa się do {w.sprawozdanie.dzien:%d.%m.%Y}.")
    else:
        czesci.append("Sprawozdania wytwórcy nie ma.")
    return " ".join(czesci)


def _zdanie_zakonczenia(o: Obliczenie) -> str:
    czesci: list[str] = []
    for klucz, nazwa in (("wykreslic", "Wykreślenie z rejestru"), ("zlozyc_sprawozdanie", "Sprawozdanie")):
        wartosc = next((u.wartosc for u in o.ustalenia if u.klucz == klucz), None)
        if isinstance(wartosc, date):
            czesci.append(f"{nazwa}: do {wartosc:%d.%m.%Y}.")
        elif isinstance(wartosc, str):
            czesci.append(f"{nazwa}: {wartosc}.")
    return " ".join(czesci)


def _dzien_roku(p: SprawdzBdo) -> date:
    return date(p.rok, 12, 31)


def _dzien_zlozenia(p: ZapiszZlozenieBdo) -> date:
    return p.dzien_zlozenia


# Bez jawnego typu mypy nie wnioskuje typu operacji, której R albo P zostaje Never.
type OperacjaOdpadow = (
    Operacja[ZapiszOdpad, int, Never, Never]
    | Operacja[WycofajOdpad, None, Never, Never]
    | Operacja[SprawdzBdo, WynikBdo, Never, Never]
    | Operacja[ZapiszZlozenieBdo, int, Never, Never]
    | Operacja[SprawdzZakonczenieBdo, Obliczenie, Never, Never]
)

OPERACJE_ODPADOW: tuple[OperacjaOdpadow, ...] = (
    Operacja(
        klucz="rdzen.odpad_zapisz",
        nazwa="Dodaj odpad do ewidencji",
        opis="Zapisuje masę odpadu wytworzonego w roku. Odpad komunalny wpisuje się bez ewidencji.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszOdpad,
        wykonaj=usluga_odpady.zapisz_odpad,
        pola=(
            PoleWejscia("rok", "Rok"),
            PoleWejscia("kod", "Kod odpadu, np. 17 01 01"),
            PoleWejscia("niebezpieczny", "Odpad niebezpieczny"),
            PoleWejscia("komunalny", "Odpad komunalny"),
            PoleWejscia("masa_kg", "Masa w kilogramach"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_zapisu),
        cofniecie="Wycofaj wpis.",
    ),
    Operacja(
        klucz="rdzen.odpad_wycofaj",
        nazwa="Wycofaj wpis odpadu",
        opis="Wycofuje czynny wpis z ewidencji roku. Zapis zostaje w dzienniku.",
        skutek=Skutek.ZAPIS,
        polecenie=WycofajOdpad,
        wykonaj=usluga_odpady.wycofaj_odpad,
        pola=(
            PoleWejscia("id", "Numer wpisu"),
            PoleWejscia("powod", "Powód wycofania"),
        ),
        wynik=WynikKarta(zdanie=_zdanie_wycofania),
        cofniecie="Dodaj wpis ponownie.",
    ),
    Operacja(
        klucz="rdzen.bdo_sprawdz",
        nazwa="Obowiązki BDO",
        opis=(
            "Sprawdza, czy firma ma wpis do BDO z tytułu wytwarzania i transportu odpadów, ewidencję i sprawozdanie "
            "roczne za wybrany rok. Wpisu z tytułu opakowań, toreb, sprzętu, baterii i pojazdów program nie sprawdza."
        ),
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzBdo,
        wykonaj=usluga_odpady.sprawdz_bdo,
        pola=(
            PoleWejscia("rok", "Rok"),
            PoleWejscia("transport_cudzych", "Wozi odpady cudze"),
            PoleWejscia("pozwolenie", "Ma pozwolenie zintegrowane albo na wytwarzanie odpadów"),
        ),
        dzien=_dzien_roku,
        wynik=WynikKarta(zdanie=_zdanie_bdo),
    ),
    Operacja(
        klucz="rdzen.bdo_zlozone",
        nazwa="Złożono sprawozdanie BDO",
        opis="Odnotowuje złożenie sprawozdania BDO za rok w urzędzie.",
        skutek=Skutek.ZAPIS,
        polecenie=ZapiszZlozenieBdo,
        wykonaj=usluga_odpady.zapisz_zlozenie_bdo,
        pola=(
            PoleWejscia("rok", "Rok sprawozdania"),
            PoleWejscia("dzien_zlozenia", "Dzień złożenia"),
        ),
        dzien=_dzien_zlozenia,
        wynik=WynikKarta(zdanie=_zdanie_zlozenia),
        cofniecie="Cofnij złożenie na liście złożeń.",
    ),
    Operacja(
        klucz="rdzen.bdo_zakonczenie",
        nazwa="Zakończenie działalności w BDO",
        opis="Pokazuje termin wykreślenia z BDO i sprawozdania po zaprzestaniu działalności.",
        skutek=Skutek.ODCZYT,
        polecenie=SprawdzZakonczenieBdo,
        wykonaj=usluga_odpady.sprawdz_zakonczenie_bdo,
        pola=(
            PoleWejscia("dzien", "Dzień trwałego zaprzestania"),
            PoleWejscia("ma_wpis", "Ma wpis do BDO"),
            PoleWejscia("sklada_sprawozdanie", "Składa sprawozdanie"),
        ),
        dzien=lambda p: p.dzien,
        wynik=WynikKarta(zdanie=_zdanie_zakonczenia),
    ),
)
