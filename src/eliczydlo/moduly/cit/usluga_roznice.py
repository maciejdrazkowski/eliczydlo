"""Usługa różnic podatkowych CIT: zapis, cofnięcie, odwrócenie i uzupełnienie różnic oraz stan wierszy.

Każdy zapis idzie w transakcji i zostaje w dzienniku. Reguły liczy `reguly_roznice`, a SQL jest w `baza_roznice`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit import baza_roznice
from eliczydlo.moduly.cit.baza_roznice import Zapis
from eliczydlo.moduly.cit.dane_roznice import (
    CofnijRoznice,
    DaneKategorii,
    DaneRoznicOkresu,
    DodajNkup,
    DodajRoznice,
    KategoriaNkup,
    ListaRoznic,
    OdwrocRoznice,
    PokazRoznice,
    PozycjaRoznicy,
    RodzajRoznicy,
    StanRoznicy,
    UzupelnijRoznice,
    WierszRoznicy,
    ZapisanaRoznica,
)
from eliczydlo.moduly.cit.reguly_roznice import (
    WYBOR_KATEGORII_NKUP,
    WYBOR_ROZNIC_OKRESU,
    przepisy_kategorii,
)
from eliczydlo.moduly.cit.usluga_rok import data_zlozenia_zeznania, rok_podatkowy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Wybor

_TABELA = "roznica_podatkowa"
_OP_DODAJ = "cit.roznica_dodaj"
_OP_NKUP = "cit.nkup_dodaj"
_OP_COFNIJ = "cit.roznica_cofnij"
_OP_ODWROC = "cit.roznica_odwroc"
_OP_UZUPELNIJ = "cit.roznica_uzupelnij"
_UWAGA_KOREKTA = "CIT-8 za ten rok jest nieaktualny. Przygotuj korektę."

KODY_ODMOW: tuple[str, ...] = (
    "cit.roznica_kwota",
    "cit.roznica_bez_opisu",
    "cit.roznica_kategoria",
    "cit.roznica_charakter",
    "cit.roznica_pole_nie_dotyczy",
    "cit.roznica_rok_ksiag",
    "cit.roznica_odpowiedz",
    "cit.roznica_zrodlo",
    "cit.roznica_rodzaj",
    "cit.roznica_ponad_pierwotna",
    "cit.roznica_nieznana",
    "cit.roznica_bez_powodu",
    "cit.roznica_ma_czesci",
    "cit.roznica_odwrocona",
    "cit.nkup_zero",
)

# Rodzaje spoza ksiąg mogą mieć rok ujęcia w księgach, a bez niego wiersz dostaje „nigdy nieujęte”.
_SPOZA_KSIAG = frozenset({RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG, RodzajRoznicy.PRZYCHOD_PODATKOWY_SPOZA_KSIAG})
# NKUP i przychód niepodatkowy zawsze mają charakter, bo decyduje o nim podatek.
_Z_CHARAKTEREM = frozenset({RodzajRoznicy.NKUP, RodzajRoznicy.PRZYCHOD_NIEPODATKOWY})
# Odwrócenie zmienia rodzaj na przeciwny: koszt niepodatkowy z koszt spoza ksiąg, przychód z przychodem.
_PRZECIWNY: dict[RodzajRoznicy, RodzajRoznicy] = {
    RodzajRoznicy.NKUP: RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG,
    RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG: RodzajRoznicy.NKUP,
    RodzajRoznicy.PRZYCHOD_NIEPODATKOWY: RodzajRoznicy.PRZYCHOD_PODATKOWY_SPOZA_KSIAG,
    RodzajRoznicy.PRZYCHOD_PODATKOWY_SPOZA_KSIAG: RodzajRoznicy.PRZYCHOD_NIEPODATKOWY,
}

_BLOKADA_MA_CZESCI = OpisOdmowy(
    kod="cit.roznica_ma_czesci",
    komunikat="Do tej różnicy należą zapisane części.",
    co_dalej="Najpierw cofnij części.",
    pole="roznica_id",
    przepisy=(),
)
_BLOKADA_ODWROCONA = OpisOdmowy(
    kod="cit.roznica_odwrocona",
    komunikat="Ta różnica jest już odwrócona.",
    co_dalej="Najpierw cofnij odwrócenie.",
    pole="roznica_id",
    przepisy=(),
)


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str | None) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole)


def _policz_w_roku[D](k: Kontekst, wybor: Wybor[D], dane: D, dzien: date) -> Obliczenie:
    # Wynik liczy się na koniec roku podatkowego dnia, tak jak w całym CIT.
    na_dzien = rok_podatkowy(k, dzien).do
    return policz(wybor, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)


def roznice_okresu(k: Kontekst, okres: Okres) -> Obliczenie:
    """Cztery wyniki z czynnych różnic o dacie ujęcia w okresie. Pusty okres daje cztery zera."""
    wiersze = baza_roznice.czynne_w_okresie(k.conn, okres)
    dane = DaneRoznicOkresu(tuple(PozycjaRoznicy(w.rodzaj, w.zrodlo, w.kwota) for w in wiersze))
    return _policz_w_roku(k, WYBOR_ROZNIC_OKRESU, dane, okres.do)


def dodaj_roznice(k: Kontekst, p: DodajRoznice) -> ZapisanaRoznica:
    return _zapisz(k, p, _OP_DODAJ)


def nkup_dodaj(k: Kontekst, p: DodajNkup) -> ZapisanaRoznica:
    """Koszt niepodatkowy z kategorii: reguła liczy wyjątek i zapisuje resztę jako NKUP."""
    _sprawdz_kwote_i_opis(p.kwota, p.opis)
    wynik = _policz_w_roku(
        k,
        WYBOR_KATEGORII_NKUP,
        DaneKategorii(p.kategoria, p.kwota, p.kwota_wyjatku),
        p.data_ujecia,
    )
    nkup = wynik.kwota("nkup").wartosc
    if nkup == 0:
        raise _odmowa(
            "cit.nkup_zero",
            "Cały wydatek jest kosztem podatkowym.",
            "Nie dodawaj różnicy.",
            "kwota",
        )
    return _zapisz(
        k,
        DodajRoznice(
            rodzaj=RodzajRoznicy.NKUP,
            zrodlo=p.zrodlo,
            kategoria=p.kategoria,
            data_ujecia=p.data_ujecia,
            kwota=nkup,
            opis=p.opis,
            charakter=p.charakter,
            rok_ujecia_w_ksiegach=p.rok_ujecia_w_ksiegach,
            dekret_id=p.dekret_id,
        ),
        _OP_NKUP,
    )


def _zapisz(k: Kontekst, p: DodajRoznice, operacja: str) -> ZapisanaRoznica:
    _sprawdz_kwote_i_opis(p.kwota, p.opis)
    _sprawdz_kategorie(p)
    _sprawdz_charakter(p)
    rok = _sprawdz_rok_ksiag(k, p)
    if p.dotyczy_id is not None:
        _sprawdz_czesc(k, p)
    nieujete = p.rodzaj in _SPOZA_KSIAG and rok is None
    naglowek: dict[str, int | str | None] = {
        "rodzaj": p.rodzaj.value,
        "zrodlo": p.zrodlo.value,
        "kategoria": None if p.kategoria is None else p.kategoria.value,
        "charakter": None if p.charakter is None else p.charakter.value,
        "rok_ujecia_w_ksiegach": rok,
        "nieujete_w_ksiegach": 1 if nieujete else None,
        "data_ujecia": p.data_ujecia.isoformat(),
        "kwota_gr": na_grosze(p.kwota),
        "opis": p.opis.strip(),
        "podstawa_prawna": _podstawa_tekst(p.rodzaj, p.kategoria),
        "dekret_id": p.dekret_id,
        "okres_dra": None if p.okres_dra is None else f"{p.okres_dra.od:%Y-%m}",
        "pozycja_placy_id": p.pozycja_placy_id,
        "ppk": 1 if p.ppk else 0,
        "odwraca_id": None,
        "dotyczy_id": p.dotyczy_id,
    }
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        roznica_id = baza_roznice.dodaj(k.conn, naglowek, teraz)
        dziennik.zapisz(k, operacja, _TABELA, roznica_id, None, p)
    return ZapisanaRoznica(
        roznica_id,
        p.rodzaj,
        p.kwota,
        p.data_ujecia,
        uwagi_po_zlozeniu(k, p.data_ujecia),
    )


def _sprawdz_kwote_i_opis(kwota: Decimal, opis: str) -> None:
    if kwota <= 0:
        raise _odmowa(
            "cit.roznica_kwota",
            "Kwota różnicy musi być większa od zera.",
            "Wpisz kwotę dodatnią i wybierz rodzaj różnicy.",
            "kwota",
        )
    if not opis.strip():
        raise _odmowa("cit.roznica_bez_opisu", "Różnica musi mieć opis.", "Napisz, czego dotyczy.", "opis")


def _sprawdz_kategorie(p: DodajRoznice) -> None:
    # Kategoria jest wymagana przy NKUP, a przy pozostałych rodzajach dozwolona tylko w części spłaty.
    if p.rodzaj is RodzajRoznicy.NKUP and p.kategoria is None:
        raise _odmowa(
            "cit.roznica_kategoria",
            "Kategoria nie pasuje do rodzaju różnicy.",
            "Wybierz kategorię dla kosztu niepodatkowego.",
            "kategoria",
        )
    if p.dotyczy_id is None and p.rodzaj is not RodzajRoznicy.NKUP and p.kategoria is not None:
        raise _odmowa(
            "cit.roznica_kategoria",
            "Kategoria nie pasuje do rodzaju różnicy.",
            "Zostaw pole kategorii puste.",
            "kategoria",
        )


def _sprawdz_charakter(p: DodajRoznice) -> None:
    if p.rodzaj in _Z_CHARAKTEREM:
        if p.charakter is None:
            raise _odmowa(
                "cit.roznica_charakter",
                "Nie wiadomo, czy różnica jest trwała, czy przejściowa.",
                "Wybierz „trwała”, gdy kwota nigdy nie wejdzie do podatku.",
                "charakter",
            )
    elif p.charakter is not None:
        raise _odmowa(
            "cit.roznica_pole_nie_dotyczy",
            "Ten rodzaj różnicy nie ma charakteru.",
            "Zostaw pole charakteru puste.",
            "charakter",
        )


def _sprawdz_rok_ksiag(k: Kontekst, p: DodajRoznice) -> int | None:
    if p.rok_ujecia_w_ksiegach is None:
        return None
    if p.rodzaj not in _SPOZA_KSIAG:
        raise _odmowa(
            "cit.roznica_pole_nie_dotyczy",
            "Ten rodzaj różnicy nie ma roku ujęcia w księgach.",
            "Zostaw pole roku puste.",
            "rok_ujecia_w_ksiegach",
        )
    _sprawdz_rok(k, p.data_ujecia, p.rok_ujecia_w_ksiegach)
    return p.rok_ujecia_w_ksiegach


def _sprawdz_rok(k: Kontekst, data_ujecia: date, rok: int) -> None:
    # Rok ujęcia musi być wcześniejszy niż rok podatkowy, w którym różnica wystąpiła.
    poczatek = rok_podatkowy(k, data_ujecia).od.year
    if not 1990 <= rok < poczatek:
        raise _odmowa(
            "cit.roznica_rok_ksiag",
            "Rok ujęcia w księgach musi być wcześniejszy niż rok różnicy.",
            "Popraw rok albo zostaw pole puste.",
            "rok_ujecia_w_ksiegach",
        )


def _sprawdz_czesc(k: Kontekst, p: DodajRoznice) -> None:
    """Część spłaty: pierwotna czynna, ta sama kategoria i źródło, rodzaj przeciwny, suma części nie wyżej niż pierwotna."""
    if p.dotyczy_id is None:
        raise ValueError("Kontrola części wymaga numeru pierwotnej różnicy. To błąd programu.")
    pierwotna = _czynna(k, p.dotyczy_id)
    if pierwotna.kategoria != p.kategoria:
        raise _odmowa(
            "cit.roznica_kategoria",
            "Kategoria nie pasuje do pierwotnej różnicy.",
            "Wybierz tę samą kategorię co w pierwotnej różnicy.",
            "kategoria",
        )
    if pierwotna.zrodlo is not p.zrodlo:
        raise _odmowa(
            "cit.roznica_zrodlo",
            "Część różnicy ma inne źródło przychodów niż pierwotna.",
            "Wybierz to samo źródło co w pierwotnej różnicy.",
            "zrodlo",
        )
    if _PRZECIWNY[pierwotna.rodzaj] is not p.rodzaj:
        raise _odmowa(
            "cit.roznica_rodzaj",
            "Część różnicy ma rodzaj, który nie jest przeciwny do pierwotnej.",
            "Wybierz rodzaj przeciwny do rodzaju pierwotnej różnicy.",
            "rodzaj",
        )
    suma_czesci = sum((czesc.kwota for czesc in baza_roznice.czesci(k.conn, pierwotna.id)), Decimal(0))
    if suma_czesci + p.kwota > pierwotna.kwota:
        raise _odmowa(
            "cit.roznica_ponad_pierwotna",
            "Suma części przekracza pierwotną różnicę.",
            "Wpisz najwyżej pozostałą kwotę.",
            "kwota",
        )


def _podstawa_tekst(rodzaj: RodzajRoznicy, kategoria: KategoriaNkup | None) -> str:
    # Podstawę ma koszt niepodatkowy z kategorii liczonej przez program. Pozostałe wiersze mają ją pustą.
    if rodzaj is not RodzajRoznicy.NKUP or kategoria is None:
        return ""
    return "; ".join(przepis.jednostka for przepis in przepisy_kategorii(kategoria))


def _czynna(k: Kontekst, roznica_id: int) -> Zapis:
    wiersz = baza_roznice.wczytaj(k.conn, roznica_id)
    if wiersz is None or wiersz.cofnieta:
        raise _odmowa(
            "cit.roznica_nieznana",
            "Nie ma czynnej różnicy o tym numerze.",
            "Wybierz różnicę z listy.",
            "roznica_id",
        )
    return wiersz


def powod_blokady(k: Kontekst, roznica_id: int) -> OpisOdmowy | None:
    """Powód, dla którego różnicy nie wolno cofnąć ani odwrócić, albo None, gdy wolno."""
    if baza_roznice.czesci(k.conn, roznica_id):
        return _BLOKADA_MA_CZESCI
    if baza_roznice.odwrocenie(k.conn, roznica_id) is not None:
        return _BLOKADA_ODWROCONA
    return None


def cofnij_roznice(k: Kontekst, p: CofnijRoznice) -> ZapisanaRoznica:
    wiersz = _czynna(k, p.roznica_id)
    if not p.powod.strip():
        raise _odmowa("cit.roznica_bez_powodu", "Podaj powód cofnięcia.", "Wpisz jedno zdanie.", "powod")
    blokada = powod_blokady(k, p.roznica_id)
    if blokada is not None:
        raise _odmowa(blokada.kod, blokada.komunikat, blokada.co_dalej, blokada.pole)
    teraz = k.zegar.teraz()
    with transakcja(k.conn):
        cofniecie_id = baza_roznice.cofnij(k.conn, p.roznica_id, p.powod, teraz)
        dziennik.zapisz(k, _OP_COFNIJ, _TABELA, cofniecie_id, None, p, powod=p.powod)
    return ZapisanaRoznica(
        cofniecie_id,
        wiersz.rodzaj,
        wiersz.kwota,
        wiersz.data_ujecia,
        uwagi_po_zlozeniu(k, wiersz.data_ujecia),
    )


def odwroc_roznice(k: Kontekst, p: OdwrocRoznice) -> ZapisanaRoznica:
    """Jeden wiersz rodzaju przeciwnego, z pełną kwotą i `odwraca_id`. Drugie odwrócenie tej samej różnicy odmawia."""
    pierwotna = _czynna(k, p.roznica_id)
    blokada = powod_blokady(k, p.roznica_id)
    if blokada is not None:
        raise _odmowa(blokada.kod, blokada.komunikat, blokada.co_dalej, blokada.pole)
    rodzaj = _PRZECIWNY[pierwotna.rodzaj]
    if rodzaj is RodzajRoznicy.NKUP and pierwotna.kategoria is None:
        raise _odmowa(
            "cit.roznica_kategoria",
            "Ta różnica nie ma kategorii, więc jej odwrócenie nie ma jak ją opisać.",
            "Odwróć różnicę, która ma kategorię.",
            "roznica_id",
        )
    teraz = k.zegar.teraz()
    # Odwrócenie zostaje w tym samym stanie co pierwotna: charakter i odpowiedź o księgach przechodzą na nie.
    naglowek: dict[str, int | str | None] = {
        "rodzaj": rodzaj.value,
        "zrodlo": pierwotna.zrodlo.value,
        "kategoria": None if pierwotna.kategoria is None or rodzaj is not RodzajRoznicy.NKUP else pierwotna.kategoria.value,
        "charakter": None if rodzaj not in _Z_CHARAKTEREM or pierwotna.charakter is None else pierwotna.charakter.value,
        "rok_ujecia_w_ksiegach": pierwotna.rok_ujecia_w_ksiegach if rodzaj in _SPOZA_KSIAG else None,
        "nieujete_w_ksiegach": (1 if pierwotna.nieujete_w_ksiegach else None) if rodzaj in _SPOZA_KSIAG else None,
        "data_ujecia": p.data_ujecia.isoformat(),
        "kwota_gr": na_grosze(pierwotna.kwota),
        "opis": f"Odwrócenie: {pierwotna.opis}",
        "podstawa_prawna": _podstawa_tekst(rodzaj, pierwotna.kategoria),
        "dekret_id": None,
        "okres_dra": None,
        "pozycja_placy_id": None,
        "ppk": 0,
        "odwraca_id": pierwotna.id,
        "dotyczy_id": None,
    }
    with transakcja(k.conn):
        odwrocenie_id = baza_roznice.dodaj(k.conn, naglowek, teraz)
        dziennik.zapisz(k, _OP_ODWROC, _TABELA, odwrocenie_id, None, p)
    return ZapisanaRoznica(
        odwrocenie_id,
        rodzaj,
        pierwotna.kwota,
        p.data_ujecia,
        uwagi_po_zlozeniu(k, p.data_ujecia),
    )


def uzupelnij_roznice(k: Kontekst, p: UzupelnijRoznice) -> ZapisanaRoznica:
    """Dopina brakującą odpowiedź i przyjmuje tylko tę, której wierszowi brakuje."""
    wiersz = _czynna(k, p.roznica_id)
    wartosci: dict[str, int | str | None] = {}
    if wiersz.rodzaj in _Z_CHARAKTEREM and wiersz.charakter is None:
        if p.charakter is None or p.rok_ujecia_w_ksiegach is not None or p.nieujete_w_ksiegach:
            raise _odmowa(
                "cit.roznica_odpowiedz",
                "Ta różnica czeka na charakter, a nie na inną odpowiedź.",
                "Odśwież listę i uzupełnij charakter.",
                "charakter",
            )
        wartosci["charakter"] = p.charakter.value
    elif wiersz.rodzaj in _SPOZA_KSIAG and wiersz.rok_ujecia_w_ksiegach is None and not wiersz.nieujete_w_ksiegach:
        # Odpowiedź to albo rok ujęcia, albo „nigdy nieujęte”, nie obie i nie żadna.
        if p.charakter is not None or (p.rok_ujecia_w_ksiegach is not None) == p.nieujete_w_ksiegach:
            raise _odmowa(
                "cit.roznica_odpowiedz",
                "Ta różnica czeka na odpowiedź o księgach, a nie na inną.",
                "Wpisz rok ujęcia albo zaznacz „nigdy nieujęte”.",
                "rok_ujecia_w_ksiegach",
            )
        if p.nieujete_w_ksiegach:
            wartosci["nieujete_w_ksiegach"] = 1
        else:
            assert p.rok_ujecia_w_ksiegach is not None
            _sprawdz_rok(k, wiersz.data_ujecia, p.rok_ujecia_w_ksiegach)
            wartosci["rok_ujecia_w_ksiegach"] = p.rok_ujecia_w_ksiegach
    else:
        raise _odmowa(
            "cit.roznica_odpowiedz",
            "Ta różnica nie czeka na odpowiedź.",
            "Odśwież listę.",
            "roznica_id",
        )
    with transakcja(k.conn):
        baza_roznice.dopnij(k.conn, p.roznica_id, wartosci)
        dziennik.zapisz(k, _OP_UZUPELNIJ, _TABELA, p.roznica_id, None, p)
    return ZapisanaRoznica(
        wiersz.id,
        wiersz.rodzaj,
        wiersz.kwota,
        wiersz.data_ujecia,
        uwagi_po_zlozeniu(k, wiersz.data_ujecia),
    )


def _stan(k: Kontekst, w: Zapis) -> StanRoznicy:
    # Brak odpowiedzi idzie przed stanem zeznania, bo bez niej nie wiadomo, czy wiersz wchodzi do wyniku.
    if w.rodzaj in _Z_CHARAKTEREM and w.charakter is None:
        return StanRoznicy.CZEKA_NA_ODPOWIEDZ
    if w.rodzaj in _SPOZA_KSIAG and w.rok_ujecia_w_ksiegach is None and not w.nieujete_w_ksiegach:
        return StanRoznicy.CZEKA_NA_ODPOWIEDZ
    if data_zlozenia_zeznania(k, rok_podatkowy(k, w.data_ujecia)) is not None:
        return StanRoznicy.W_ZLOZONYM_CIT8
    return StanRoznicy.ZAPISANA


def _wiersz(k: Kontekst, w: Zapis) -> WierszRoznicy:
    blokada = powod_blokady(k, w.id)
    return WierszRoznicy(
        id=w.id,
        data_ujecia=w.data_ujecia,
        rodzaj=w.rodzaj,
        kategoria=w.kategoria,
        zrodlo=w.zrodlo,
        kwota=w.kwota,
        opis=w.opis,
        charakter=w.charakter,
        rok_ujecia_w_ksiegach=w.rok_ujecia_w_ksiegach,
        nieujete_w_ksiegach=w.nieujete_w_ksiegach,
        dotyczy_id=w.dotyczy_id,
        stan=_stan(k, w),
        powod_blokady="" if blokada is None else blokada.komunikat,
    )


def szczegoly_roznic(k: Kontekst, okres: Okres) -> tuple[WierszRoznicy, ...]:
    """Czynne różnice okresu ze stanem. Publiczne dla innych plików modułu i sąsiadów."""
    return tuple(_wiersz(k, w) for w in baza_roznice.czynne_w_okresie(k.conn, okres))


def pokaz_roznice(k: Kontekst, p: PokazRoznice) -> ListaRoznic:
    wiersze = szczegoly_roznic(k, p.rok)
    uwagi = tuple(dict.fromkeys(uwaga for w in wiersze for uwaga in uwagi_po_zlozeniu(k, w.data_ujecia)))
    return ListaRoznic(wiersze, uwagi)


def uwagi_po_zlozeniu(k: Kontekst, dzien: date) -> tuple[str, ...]:
    """Uwaga o korekcie, gdy CIT-8 za rok dnia został już złożony. Zapis i cofnięcie przez to nie są blokowane."""
    rok = rok_podatkowy(k, dzien)
    return (_UWAGA_KOREKTA,) if data_zlozenia_zeznania(k, rok) is not None else ()
