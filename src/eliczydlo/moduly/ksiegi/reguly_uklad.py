"""Układ sprawozdania: bilans, rachunek zysków i strat oraz załączniki nr 1, 4 i 5 z sald kolumn.

ZOO liczy układ z sald. Osoby (JDG i spółka cywilna) liczą to samo, ale podatek dochodowy właściciela nie może
obciążać wyniku firmy. Kwoty wierszy zał. 1, 4 i 5 zostają w obliczeniu, a wydruk i XML biorą je z `dane_uklad.opisy`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.ksiegi.dane_polityka import WariantRzis, ZalacznikSprawozdania
from eliczydlo.moduly.ksiegi.dane_pozycje import POZA, POZYCJE, Czesc
from eliczydlo.moduly.ksiegi.dane_uklad import (
    DaneUkladu,
    Kolumna,
    OpisWiersza,
    SaldoPozycji,
    klucz_pozycji,
    opisy,
    podzialy,
)
from eliczydlo.moduly.ksiegi.podstawy import (
    UOR_42_1_4,
    UOR_46_1,
    UOR_46_2,
    UOR_47_1,
    UOR_ZAL_1,
    UOR_ZAL_4,
    UOR_ZAL_5,
)
from eliczydlo.moduly.ksiegi.reguly_wspolne import brak_ksiag
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.kwoty import Jednostka, kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Kwota, Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

OD_UKLADU = date(2024, 1, 1)

_CZESC = {p.kod: p.czesc for p in POZYCJE}
_TYTUL = {p.kod: p.tytul for p in POZYCJE}
_KODY = frozenset(_CZESC)
_DZIECI: dict[str, tuple[str, ...]] = {
    rodzic: tuple(p.kod for p in POZYCJE if p.nadrzedna == rodzic) for rodzic in {p.nadrzedna for p in POZYCJE if p.nadrzedna}
}

# Wiersze wyliczane według wzorów z N08-3-1: znak + dodaje składnik, znak − odejmuje.
_WZORY: dict[str, tuple[tuple[str, int], ...]] = {
    "POR.C": (("POR.A", 1), ("POR.B", -1)),
    "POR.F": (("POR.C", 1), ("POR.D", 1), ("POR.E", -1)),
    "POR.I": (("POR.F", 1), ("POR.G", 1), ("POR.H", -1)),
    "POR.L": (("POR.I", 1), ("POR.J", -1), ("POR.K", -1)),
    "KAL.C": (("KAL.A", 1), ("KAL.B", -1)),
    "KAL.F": (("KAL.C", 1), ("KAL.D", -1), ("KAL.E", -1)),
    "KAL.I": (("KAL.F", 1), ("KAL.G", 1), ("KAL.H", -1)),
    "KAL.L": (("KAL.I", 1), ("KAL.J", 1), ("KAL.K", -1)),
    "KAL.O": (("KAL.L", 1), ("KAL.M", -1), ("KAL.N", -1)),
}

_PODSTAWY_WYNIKU = (UOR_42_1_4, UOR_47_1)
_PODSTAWY_BILANSU = (UOR_46_1, UOR_46_2)
_PODSTAWY_ZAL = (UOR_ZAL_1, UOR_ZAL_4, UOR_ZAL_5)


@dataclass(frozen=True, slots=True)
class _Wyniki:
    # Suma aktywów, suma pasywów, wynik netto i przychody netto dla każdej kolumny
    wynikowe: tuple[Kwota, ...]
    # POR.J albo KAL.M dla każdej kolumny, czyli podatek, który w osobie nie może być w wyniku firmy
    podatek: tuple[Kwota, ...]


@dataclass(frozen=True, slots=True)
class _Efekty:
    # Saldo z pozycją po podziale na 12 miesięcy; konta POZA idą osobno i nie wchodzą do żadnej pozycji
    saldy: tuple[tuple[int, SaldoPozycji, str], ...]
    poza: tuple[tuple[int, SaldoPozycji], ...]


@dataclass(frozen=True, slots=True)
class _Pokaz:
    # Kody, które mają saldo z wystąpieniem, i tak samo dla kont jednostek powiązanych, oraz wiersze zał. 4 i 5 po kluczu
    wystapilo: frozenset[str]
    wystapilo_powiazane: frozenset[str]
    wiersze: dict[str, OpisWiersza]


def uklad_zoo(r: Rachunek, d: DaneUkladu) -> Obliczenie:
    return r.wynik(*_uklad(r, d).wynikowe)


def uklad_osoby(r: Rachunek, d: DaneUkladu) -> Obliczenie:
    wyniki = _uklad(r, d)
    for podatek in wyniki.podatek:
        if podatek.wartosc != 0:
            raise Odmowa(
                "ksiegi.podatek_wlasciciela",
                "Podatek dochodowy właściciela nie obciąża wyniku firmy.",
                "Przeksięguj podatek z konta 870 na rozrachunki z właścicielem.",
                pole="biezacy.salda",
                przepisy=(UOR_42_1_4,),
            )
    return r.wynik(*wyniki.wynikowe)


def _uklad(r: Rachunek, d: DaneUkladu) -> _Wyniki:
    if d.zalacznik is ZalacznikSprawozdania.ZAL_4 and d.wariant is WariantRzis.KALKULACYJNY:
        raise Odmowa(
            "ksiegi.kalkulacyjny_w_zal_4",
            "Załącznik nr 4 ma tylko układ rodzajowy kosztów.",
            "Wybierz wariant porównawczy albo załącznik nr 5.",
            pole="wariant",
            przepisy=(UOR_ZAL_4,),
        )
    kolumny: list[tuple[str, Kolumna]] = [("biezacy", d.biezacy)]
    if d.poprzedni is not None:
        kolumny.append(("poprzedni", d.poprzedni))

    efekty = {nazwa: _efekty(r, d, nazwa, kolumna) for nazwa, kolumna in kolumny}
    wszystkie = [(s, eff) for e in efekty.values() for _, s, eff in e.saldy]
    aktywne = frozenset(eff for _, eff in wszystkie)
    powiazane = frozenset(eff for s, eff in wszystkie if s.powiazana)
    pokaz = _Pokaz(
        wystapilo=frozenset(eff for s, eff in wszystkie if s.wystapilo),
        wystapilo_powiazane=frozenset(eff for s, eff in wszystkie if s.wystapilo and s.powiazana),
        wiersze={w.klucz: w for w in opisy(d.zalacznik, d.wariant)},
    )

    liczone = {nazwa: _Kolumna(r, d, nazwa, efekty[nazwa], aktywne, powiazane, pokaz) for nazwa, _ in kolumny}
    for wiersz in opisy(d.zalacznik, d.wariant):
        _pokaz_wiersz(r, wiersz, liczone, pokaz)

    wynikowe: list[Kwota] = []
    podatek: list[Kwota] = []
    for nazwa, _ in kolumny:
        k = liczone[nazwa]
        aktywa = r.suma(
            f"suma_aktywow.{nazwa}",
            "Suma aktywów",
            k.pozycja_zawsze("AKT.A"),
            k.pozycja_zawsze("AKT.B"),
            k.pozycja_zawsze("AKT.C"),
            k.pozycja_zawsze("AKT.D"),
            przepisy=_PODSTAWY_BILANSU,
        )
        pasywa = r.suma(
            f"suma_pasywow.{nazwa}",
            "Suma pasywów",
            k.pozycja_zawsze("PAS.A"),
            k.pozycja_zawsze("PAS.B"),
            przepisy=_PODSTAWY_BILANSU,
        )
        if not r.porownaj(
            f"bilans_zgodny.{nazwa}",
            "Suma aktywów równa się sumie pasywów",
            aktywa,
            Relacja.ROWNE,
            pasywa,
            _PODSTAWY_BILANSU,
        ):
            raise Odmowa(
                "ksiegi.bilans_niezgodny",
                f"Suma aktywów różni się od sumy pasywów o {kwota_tekst(abs(aktywa.wartosc - pasywa.wartosc))} zł.",
                "Sprawdź zestawienie obrotów i sald.",
                pole=f"{nazwa}.salda",
                przepisy=_PODSTAWY_BILANSU,
            )
        if d.wariant is WariantRzis.POROWNAWCZY:
            przychody = r.suma(
                f"przychody_netto.{nazwa}",
                "Przychody netto ze sprzedaży",
                k.pozycja_zawsze("POR.A.I"),
                k.pozycja_zawsze("POR.A.IV"),
                przepisy=_PODSTAWY_WYNIKU,
            )
            podatek.append(k.pozycja_zawsze("POR.J"))
        else:
            przychody = r.suma(
                f"przychody_netto.{nazwa}",
                "Przychody netto ze sprzedaży",
                k.pozycja_zawsze("KAL.A"),
                przepisy=_PODSTAWY_WYNIKU,
            )
            podatek.append(k.pozycja_zawsze("KAL.M"))
        wynikowe.extend((aktywa, pasywa, k.wynik_netto(), przychody))

    return _Wyniki(wynikowe=tuple(wynikowe), podatek=tuple(podatek))


def _efekty(r: Rachunek, d: DaneUkladu, nazwa: str, kolumna: Kolumna) -> _Efekty:
    ile = r.przepis("ksiegi.granica_12_miesiecy", kolumna.dzien, jako=f"granica_ile.{nazwa}")
    granica = r.przesun(f"granica.{nazwa}", "Granica 12 miesięcy od dnia bilansowego", kolumna.dzien, ile, (UOR_ZAL_5,))
    podzial = podzialy(d.zalacznik, d.wariant)
    saldy: list[tuple[int, SaldoPozycji, str]] = []
    poza: list[tuple[int, SaldoPozycji]] = []
    for idx, s in enumerate(kolumna.salda):
        if s.pozycja == POZA:
            poza.append((idx, s))
            continue
        if s.pozycja not in _KODY:
            raise ValueError(f"Pozycja {s.pozycja} spoza układu sprawozdania.")
        if s.pozycja in podzial:
            raise Odmowa(
                "ksiegi.pozycja_zbyt_ogolna",
                f"Konto {s.konto} stoi na pozycji {s.pozycja}, a załącznik wymaga podziału.",
                "Załóż konta analityczne i przypisz je do pozycji szczegółowych.",
                pole=f"{nazwa}.salda.{idx}.pozycja",
                przepisy=_PODSTAWY_ZAL,
            )
        eff = s.pozycja
        # Brak terminu zostawia pozycję do 12 miesięcy, a uwagę zgłasza usługa.
        if s.pozycja_po_12 is not None and s.termin is not None:
            if r.porownaj_dni(
                f"po_12.{nazwa}.{idx}",
                "Termin spłaty jest później niż 12 miesięcy od dnia bilansowego",
                s.termin,
                Relacja.WIEKSZE,
                granica,
                _PODSTAWY_ZAL,
            ):
                eff = s.pozycja_po_12
        saldy.append((idx, s, eff))
    if poza:
        _sprawdz_poza(r, nazwa, tuple(poza))
    return _Efekty(saldy=tuple(saldy), poza=tuple(poza))


def _sprawdz_poza(r: Rachunek, nazwa: str, poza: tuple[tuple[int, SaldoPozycji], ...]) -> None:
    wn = r.suma(
        f"poza_wn.{nazwa}",
        "Strona Wn kont pominiętych w układzie",
        *(r.dana(f"saldo.{nazwa}.{idx}.wn", f"Wn konta {s.konto}", s.wn, Jednostka.ZL) for idx, s in poza),
    )
    ma = r.suma(
        f"poza_ma.{nazwa}",
        "Strona Ma kont pominiętych w układzie",
        *(r.dana(f"saldo.{nazwa}.{idx}.ma", f"Ma konta {s.konto}", s.ma, Jednostka.ZL) for idx, s in poza),
    )
    if not r.porownaj(f"poza_zgodne.{nazwa}", "Konta pominięte w układzie równoważą się", wn, Relacja.ROWNE, ma, _PODSTAWY_ZAL):
        raise Odmowa(
            "ksiegi.konta_poza_ukladem",
            f"Konta pominięte w tym układzie nie znoszą się: {kwota_tekst(abs(wn.wartosc - ma.wartosc))} zł.",
            "Przypisz różnicę do zmiany stanu produktów albo popraw rozliczenie kosztów.",
            pole=f"{nazwa}.salda",
            przepisy=_PODSTAWY_ZAL,
        )


def _wchodzi(kod: str, celu: str) -> bool:
    return kod == celu or kod.startswith(f"{celu}.")


def _pokaz_wiersz(r: Rachunek, wiersz: OpisWiersza, liczone: dict[str, _Kolumna], pokaz: _Pokaz) -> None:
    # Każda kolumna liczy się osobno, bo wiersz może mieć kwotę tylko w jednej z nich.
    if not any([k.wiersz(wiersz) is not None for k in liczone.values()]):
        return
    r.ustal(
        f"pokazana.{wiersz.klucz}",
        f"Pokazana: {wiersz.tytul}",
        _pokazana(wiersz, pokaz),
        "Pokazana, gdy w którejkolwiek kolumnie wystąpiło saldo tej pozycji lub jej podpozycji; sumy główne i wyliczane zawsze.",
        _PODSTAWY_ZAL,
    )


def _pokazana(wiersz: OpisWiersza, pokaz: _Pokaz) -> bool:
    if wiersz.poziom <= 1:
        return True
    if wiersz.element_xml is None:
        return _pokazana_skladnika(wiersz.skladniki[0], pokaz)
    return any(_pokazana_skladnika(skladnik.removeprefix("-"), pokaz) for skladnik in wiersz.skladniki)


def _pokazana_skladnika(skladnik: str, pokaz: _Pokaz) -> bool:
    if skladnik.startswith("powiazane:"):
        kod = skladnik.removeprefix("powiazane:")
        return any(_wchodzi(kod_w, kod) for kod_w in pokaz.wystapilo_powiazane)
    if skladnik.startswith("zal"):
        return _pokazana(pokaz.wiersze[skladnik], pokaz)
    if _CZESC[skladnik] is Czesc.WYNIK or skladnik.count(".") <= 1:
        return True
    return any(_wchodzi(kod_w, skladnik) for kod_w in pokaz.wystapilo)


class _Kolumna:
    """Kwoty jednej kolumny. Pozycja to suma składników albo saldo przypisane wprost, a wiersze zał. 4 i 5 składa się z nich."""

    def __init__(
        self,
        r: Rachunek,
        d: DaneUkladu,
        nazwa: str,
        efekty: _Efekty,
        aktywne: frozenset[str],
        powiazane: frozenset[str],
        pokaz: _Pokaz,
    ) -> None:
        self._r = r
        self._d = d
        self._nazwa = nazwa
        self._efekty = efekty
        self._aktywne = aktywne
        self._powiazane = powiazane
        self._pokaz = pokaz
        self._drzewo = _drzewo(d.wariant)
        self._memo: dict[str, Kwota | None] = {}
        self._dane: dict[tuple[int, str], Kwota] = {}

    def pozycja(self, kod: str) -> Kwota | None:
        if kod not in self._memo:
            self._memo[kod] = self._policz_pozycje(kod)
        return self._memo[kod]

    def pozycja_zawsze(self, kod: str) -> Kwota:
        wartosc = self.pozycja(kod)
        if wartosc is None:
            wartosc = self._r.suma(f"{klucz_pozycji(kod)}.{self._nazwa}", _TYTUL[kod])
            self._memo[kod] = wartosc
        return wartosc

    def wynik_netto(self) -> Kwota:
        klucz = "wynik_netto"
        if klucz not in self._memo:
            kod = "POR.L" if self._d.wariant is WariantRzis.POROWNAWCZY else "KAL.O"
            self._memo[klucz] = self._r.suma(f"wynik_netto.{self._nazwa}", "Wynik netto", self.pozycja_zawsze(kod))
        wartosc = self._memo[klucz]
        assert wartosc is not None
        return wartosc

    def wiersz(self, wiersz: OpisWiersza) -> Kwota | None:
        klucz = f"wiersz:{wiersz.klucz}"
        if klucz not in self._memo:
            if wiersz.element_xml is None:
                self._memo[klucz] = self._wiersz_zal1(wiersz)
            else:
                self._memo[klucz] = self._wiersz_zal45(wiersz)
        return self._memo[klucz]

    def _wiersz_zal1(self, wiersz: OpisWiersza) -> Kwota | None:
        skladnik = wiersz.skladniki[0]
        if skladnik.startswith("powiazane:"):
            return self._powiazane_kwota(skladnik.removeprefix("powiazane:"))
        return self.pozycja(skladnik)

    def _wiersz_zal45(self, wiersz: OpisWiersza) -> Kwota:
        plus: list[Kwota] = []
        minus: list[Kwota] = []
        for skladnik in wiersz.skladniki:
            kwota = self._skladnik(skladnik.removeprefix("-"))
            (minus if skladnik.startswith("-") else plus).append(kwota)
        return self._skladaj(wiersz.klucz, wiersz.tytul, plus, minus)

    def _skladnik(self, skladnik: str) -> Kwota:
        if skladnik.startswith("powiazane:"):
            kod = skladnik.removeprefix("powiazane:")
            kwota = self._powiazane_kwota(kod)
            return kwota if kwota is not None else self._zero(f"{klucz_pozycji(kod)}_powiazane", "od jednostek powiązanych")
        if skladnik.startswith("zal"):
            return self.wiersz(self._pokaz.wiersze[skladnik]) or self._zero(skladnik, self._pokaz.wiersze[skladnik].tytul)
        return self.pozycja_zawsze(skladnik)

    def _zero(self, klucz: str, nazwa: str) -> Kwota:
        klucz_pelny = f"{klucz}.{self._nazwa}"
        memo = f"zero:{klucz_pelny}"
        if memo not in self._memo:
            self._memo[memo] = self._r.suma(klucz_pelny, nazwa)
        wartosc = self._memo[memo]
        assert wartosc is not None
        return wartosc

    def _skladaj(self, klucz: str, nazwa: str, plus: list[Kwota], minus: list[Kwota]) -> Kwota:
        klucz_kolumny = f"{klucz}.{self._nazwa}"
        if not minus:
            return self._r.suma(klucz_kolumny, nazwa, *plus)
        odjemna = plus[0] if len(plus) == 1 else self._r.suma(f"{klucz_kolumny}.dodatnie", nazwa, *plus)
        return self._r.roznica(klucz_kolumny, nazwa, odjemna, *minus)

    def _policz_pozycje(self, kod: str) -> Kwota | None:
        if kod == "PAS.A.VI":
            return self.wynik_netto()
        if kod in _WZORY:
            return self._wzor(kod)
        dzieci = [dz for dz in _DZIECI.get(kod, ()) if dz in self._drzewo]
        if dzieci:
            skladniki: list[Kwota] = []
            if kod in self._aktywne:
                # Saldo przypisane wprost do nadrzędnej dostaje własny klucz, bo suma pozycji używa klucza pozycji.
                skladniki.append(self._bezposrednio(kod, f"{klucz_pozycji(kod)}_bezposrednio.{self._nazwa}"))
            for dziecko in dzieci:
                wartosc = self.pozycja(dziecko)
                if wartosc is not None:
                    skladniki.append(wartosc)
            return self._r.suma(f"{klucz_pozycji(kod)}.{self._nazwa}", _TYTUL[kod], *skladniki)
        if kod not in self._aktywne:
            return None
        return self._bezposrednio(kod, f"{klucz_pozycji(kod)}.{self._nazwa}")

    def _wzor(self, kod: str) -> Kwota:
        plus: list[Kwota] = []
        minus: list[Kwota] = []
        for skladnik, znak in _WZORY[kod]:
            (plus if znak > 0 else minus).append(self.pozycja_zawsze(skladnik))
        return self._skladaj(klucz_pozycji(kod), _TYTUL[kod], plus, minus)

    def _bezposrednio(self, kod: str, klucz: str) -> Kwota:
        wn: list[Kwota] = []
        ma: list[Kwota] = []
        for idx, _, eff in self._efekty.saldy:
            if eff == kod:
                wn.append(self._dana(idx, "wn"))
                ma.append(self._dana(idx, "ma"))
        suma_wn = self._r.suma(f"wn.{kod}.{self._nazwa}", f"Strona Wn: {_TYTUL[kod]}", *wn)
        suma_ma = self._r.suma(f"ma.{kod}.{self._nazwa}", f"Strona Ma: {_TYTUL[kod]}", *ma)
        if _CZESC[kod] in (Czesc.PASYWA, Czesc.PRZYCHOD):
            return self._r.roznica(klucz, _TYTUL[kod], suma_ma, suma_wn)
        return self._r.roznica(klucz, _TYTUL[kod], suma_wn, suma_ma)

    def _dana(self, idx: int, strona: str) -> Kwota:
        if (idx, strona) not in self._dane:
            s = next(s for i, s, _ in self._efekty.saldy if i == idx)
            wartosc = s.wn if strona == "wn" else s.ma
            nazwa = f"{'Strona Wn' if strona == 'wn' else 'Strona Ma'} konta {s.konto}"
            self._dane[(idx, strona)] = self._r.dana(f"saldo.{self._nazwa}.{idx}.{strona}", nazwa, wartosc, Jednostka.ZL)
        return self._dane[(idx, strona)]

    def _powiazane_kwota(self, kod: str) -> Kwota | None:
        # Kwota wiersza „od jednostek powiązanych” liczy się z kont z `powiazana` w tej pozycji, bez względu na to, skąd wiersz wołają.
        if not any(_wchodzi(pk, kod) for pk in self._powiazane):
            return None
        klucz = f"powiazane:{kod}"
        if klucz not in self._memo:
            skladniki: list[Kwota] = []
            for idx, s, eff in self._efekty.saldy:
                if s.powiazana and _wchodzi(eff, kod):
                    wn = self._dana(idx, "wn")
                    ma = self._dana(idx, "ma")
                    if _CZESC[kod] in (Czesc.PASYWA, Czesc.PRZYCHOD):
                        netto = self._r.roznica(f"saldo.{self._nazwa}.{idx}.netto.{kod}", _TYTUL[kod], ma, wn)
                    else:
                        netto = self._r.roznica(f"saldo.{self._nazwa}.{idx}.netto.{kod}", _TYTUL[kod], wn, ma)
                    skladniki.append(netto)
            self._memo[klucz] = self._r.suma(
                f"{klucz_pozycji(kod)}_powiazane.{self._nazwa}", "od jednostek powiązanych", *skladniki
            )
        return self._memo[klucz]


def _drzewo(wariant: WariantRzis) -> frozenset[str]:
    wynikowy = "POR." if wariant is WariantRzis.POROWNAWCZY else "KAL."
    return frozenset(p.kod for p in POZYCJE if p.kod.startswith(("AKT.", "PAS.", wynikowy)))


WYBOR_UKLAD = Wybor[DaneUkladu](
    klucz="ksiegi.uklad_sprawozdania",
    od=OD_UKLADU,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)),
            regula=uklad_zoo,
            okno=Okno(OD_UKLADU, None),
        ),
        Wiersz(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)),
            regula=uklad_osoby,
            okno=Okno(OD_UKLADU, None),
        ),
        brak_ksiag(OD_UKLADU),
    ),
)

KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.pozycja_zbyt_ogolna",
    "ksiegi.kalkulacyjny_w_zal_4",
    "ksiegi.bilans_niezgodny",
    "ksiegi.konta_poza_ukladem",
    "ksiegi.podatek_wlasciciela",
)
