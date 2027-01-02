"""Reguły warunków umowy, które nie czytają bazy: koszt, wymiar, normę dobową i zakres składek.

Każda odmowa wskazuje pole formularza, żeby ekran pokazał ją przy właściwym polu.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.place.dane_umowa import Kup, RodzajUmowy, WarunkiUmowy
from eliczydlo.moduly.zus.dane_kartoteka import Skladka
from eliczydlo.silnik.odmowa import Odmowa

_KUP_PRACA = frozenset({Kup.PODSTAWOWE, Kup.PODWYZSZONE, Kup.TWORCA, Kup.BRAK})
_KUP_ZLECENIE = frozenset({Kup.PROCENT20, Kup.TWORCA, Kup.BRAK})
_KUP_DZIELO = frozenset({Kup.PROCENT20, Kup.TWORCA})
_KUP_DOZWOLONE: dict[RodzajUmowy, frozenset[Kup]] = {
    RodzajUmowy.UMOWA_O_PRACE: _KUP_PRACA,
    RodzajUmowy.POWOLANIE: _KUP_PRACA,
    RodzajUmowy.UMOWA_ZLECENIA: _KUP_ZLECENIE,
    RodzajUmowy.UMOWA_O_DZIELO: _KUP_DZIELO,
}
_WSZYSTKIE_SKLADKI = frozenset(Skladka)
_NORMA_NAJWIEKSZA = Decimal(24)


def sprawdz(rodzaj: RodzajUmowy, p: WarunkiUmowy) -> None:
    """Pierwsza odmowa wygrywa, w kolejności pól formularza."""
    _sprawdz_oswiadczenie(rodzaj, p)
    _sprawdz_pit2(p)
    _sprawdz_kup(rodzaj, p.kup)
    _sprawdz_wymiar(rodzaj, p.wymiar_licznik, p.wymiar_mianownik)
    _sprawdz_norme(rodzaj, p.norma_dobowa)
    _sprawdz_skladki(rodzaj, p)


def _sprawdz_oswiadczenie(rodzaj: RodzajUmowy, p: WarunkiUmowy) -> None:
    # Oświadczenie o innym tytule idzie z datą i tylko przy zleceniu. Baza przyjmuje tylko takie zestawienie.
    if p.inny_tytul is None and p.inny_tytul_data is None:
        return
    if p.inny_tytul is None or p.inny_tytul_data is None or rodzaj is not RodzajUmowy.UMOWA_ZLECENIA:
        raise Odmowa(
            "place.umowa_oswiadczenie",
            "Oświadczenie o innym tytule dotyczy tylko umowy zlecenia i ma datę.",
            "Zaznacz oświadczenie i podaj jego datę, albo usuń oba pola.",
            pole="inny_tytul",
        )


def _sprawdz_pit2(p: WarunkiUmowy) -> None:
    # PIT-2 to liczba płatników, a bez PIT-2 pole jest puste.
    if p.pit2 == (p.pit2_platnikow is not None):
        return
    raise Odmowa(
        "place.umowa_pit2",
        "Przy PIT-2 trzeba podać liczbę płatników, a bez PIT-2 zostawić ją pustą.",
        "Wpisz liczbę płatników albo odznacz PIT-2.",
        pole="pit2_platnikow",
    )


def _sprawdz_kup(rodzaj: RodzajUmowy, kup: Kup) -> None:
    if kup not in _KUP_DOZWOLONE[rodzaj]:
        raise Odmowa(
            "place.umowa_kup",
            "Ten koszt uzyskania przychodu nie pasuje do rodzaju umowy.",
            "Dla pracy i powołania wybierz podstawowe, podwyższone, twórcy albo brak, dla zlecenia i dzieła "
            "20 %, twórcy albo brak (brak tylko przy zleceniu).",
            pole="kup",
        )


def _sprawdz_wymiar(rodzaj: RodzajUmowy, licznik: int | None, mianownik: int | None) -> None:
    # Wymiar to ułamek: obie liczby albo żadna, a tylko przy umowie o pracę.
    para_niepelna = (licznik is None) != (mianownik is None)
    niepoprawny = licznik is not None and mianownik is not None and licznik > mianownik
    wymagany = rodzaj is RodzajUmowy.UMOWA_O_PRACE
    if para_niepelna or niepoprawny or (wymagany != (licznik is not None)):
        raise Odmowa(
            "place.umowa_wymiar",
            "Umowa o pracę wymaga wymiaru czasu pracy, a inne umowy go nie mają.",
            "Wpisz wymiar jako ułamek, np. 1/2, albo usuń go.",
            pole="wymiar_licznik",
        )


def _sprawdz_norme(rodzaj: RodzajUmowy, norma: Decimal | None) -> None:
    # Brak normy nie blokuje zapisu. Norma spoza zakresu albo przy innej umowie niż o pracę to odmowa.
    if norma is None:
        return
    if rodzaj is not RodzajUmowy.UMOWA_O_PRACE or not Decimal(0) < norma <= _NORMA_NAJWIEKSZA:
        raise Odmowa(
            "place.umowa_norma",
            "Norma dobowa musi być większa od 0 i nie większa niż 24 godziny.",
            "Wpisz normę z umowy albo zostaw puste pole.",
            pole="norma_dobowa",
        )


def _sprawdz_skladki(rodzaj: RodzajUmowy, p: WarunkiUmowy) -> None:
    powod = _powod_skladek(rodzaj, p)
    if powod is not None:
        raise Odmowa(
            "place.umowa_skladki",
            f"Zakres składek nie pasuje do umowy: {powod}.",
            "Popraw zaznaczone składki.",
            pole="skladki",
        )


def _powod_skladek(rodzaj: RodzajUmowy, p: WarunkiUmowy) -> str | None:
    skladki = set(p.skladki)
    if rodzaj is RodzajUmowy.UMOWA_O_PRACE and skladki != _WSZYSTKIE_SKLADKI:
        return "umowa o pracę podlega wszystkim ubezpieczeniom"
    # Umowa bez tytułu do ubezpieczeń nie niesie składek. Dzieło tytuł ma tylko dla pracodawcy, u którego osoba
    # ma etat, a powołanie nieodpłatne tylko ze zdrowotną.
    bez_tytulu = (rodzaj is RodzajUmowy.UMOWA_O_DZIELO and p.dzielo_na_rzecz_pracodawcy is not True) or (
        rodzaj is RodzajUmowy.POWOLANIE and not p.wynagradzany and not (skladki <= {Skladka.ZDROWOTNE})
    )
    if bez_tytulu and skladki:
        return "umowa bez tytułu do ubezpieczeń nie ma składek"
    if (Skladka.EMERYTALNE in skladki) != (Skladka.RENTOWE in skladki):
        return "emerytalne i rentowe idą razem"
    return None
