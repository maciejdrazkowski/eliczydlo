"""Usługa pozycji sprawozdania: źródło przypisania dla każdej pary układu i strony, zapis i cofnięcie przypisania.

Zapis idzie przez `silnik.transakcja`, a każdy skutek ma wpis w dzienniku w tej samej transakcji.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.ksiegi import baza_konto, baza_polityka, baza_pozycje
from eliczydlo.moduly.ksiegi.dane_konto import KontoPlanu, RodzajKonta
from eliczydlo.moduly.ksiegi.dane_pozycje import (
    POR_EMERYTALNE,
    POR_POZOSTALE_405,
    POZA,
    POZYCJE,
    POZYCJE_NADRZEDNE,
    POZYCJE_Z_PODZIALEM_NA_12,
    WZORCE_BILANSU,
    WZORCE_KAL,
    WZORCE_POR,
    Czesc,
    KontoPozycje,
    ListaPozycji,
    PokazPozycje,
    Przypisanie,
    PrzypiszKonto,
    StronaPrzypisania,
    Uklad,
    WierszPozycjiKonta,
    WycofajPrzypisanie,
    ZrodloPrzypisania,
)
from eliczydlo.moduly.ksiegi.usluga_okres import wymagaj_ksiag
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "konto_pozycja"
_POZYCJE_PO_KODZIE = {p.kod: p for p in POZYCJE}

KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.pozycja_nieznana",
    "ksiegi.pozycja_wyliczana",
    "ksiegi.pozycja_zly_uklad",
    "ksiegi.pozycja_po_12_zbedna",
    "ksiegi.strona_zajeta",
)


@dataclass(frozen=True, slots=True)
class _Tlo:
    """Dane wspólne dla wszystkich kont jednego odczytu: polityka na dzień i to, czy rodzina 405 ma już własny wiersz RZiS."""

    konto_emerytalne: str | None
    rodzina_405_ma_wiersz_por: bool


@dataclass(frozen=True, slots=True)
class _Ustalenie:
    pozycja: str | None
    pozycja_po_12: str | None
    powiazana: bool
    zrodlo: ZrodloPrzypisania


def przypisania(k: Kontekst, dzien: date) -> tuple[KontoPozycje, ...]:
    tlo = _tlo(k, dzien)
    return tuple(_konto_pozycje(k, konto, tlo) for konto in baza_konto.lista(k.conn))


def pokaz_pozycje(k: Kontekst, p: PokazPozycje) -> ListaPozycji:
    wymagaj_ksiag(k, p.dzien)
    wiersze: list[WierszPozycjiKonta] = []
    for konto in przypisania(k, p.dzien):
        for przyp in konto.przypisania:
            if p.tylko_bez_pozycji and przyp.zrodlo is not ZrodloPrzypisania.BRAK:
                continue
            wiersze.append(
                WierszPozycjiKonta(
                    konto_id=konto.id,
                    numer=konto.numer,
                    nazwa=konto.nazwa,
                    uklad=przyp.uklad,
                    strona=przyp.strona,
                    pozycja=przyp.pozycja,
                    pozycja_po_12=przyp.pozycja_po_12,
                    powiazana=przyp.powiazana,
                    zrodlo=przyp.zrodlo,
                )
            )
    return ListaPozycji(wiersze=tuple(wiersze))


def przypisz_konto(k: Kontekst, p: PrzypiszKonto) -> KontoPozycje:
    with transakcja(k.conn):
        wymagaj_ksiag(k, k.zegar.dzis())
        konto = _wczytaj_konto(k, p.konto_id)
        _sprawdz_pozycje(konto, p.uklad, p.pozycja, p.pozycja_po_12)
        _sprawdz_strone(k, konto.id, p.uklad, p.strona)
        teraz = chwila_utc(k.zegar.teraz())
        # Poprzedni czynny wiersz tej samej pary wycofuje się, a nowy zapisuje w tej samej transakcji.
        przed = baza_pozycje.aktywny_w_parze(k.conn, konto.id, p.uklad, p.strona)
        if przed is not None:
            baza_pozycje.wycofaj(k.conn, przed.id, teraz)
        nowy_id = baza_pozycje.dodaj(
            k.conn, konto.id, p.uklad, p.strona, p.pozycja, p.pozycja_po_12, p.powiazana, teraz
        )
        po = baza_pozycje.wczytaj(k.conn, nowy_id)
        dziennik.zapisz(k, "ksiegi.konto_przypisz", _TABELA, nowy_id, przed, po)
        return _konto_pozycje(k, konto, _tlo(k, k.zegar.dzis()))


def wycofaj_przypisanie(k: Kontekst, p: WycofajPrzypisanie) -> KontoPozycje:
    with transakcja(k.conn):
        wymagaj_ksiag(k, k.zegar.dzis())
        konto = _wczytaj_konto(k, p.konto_id)
        przed = baza_pozycje.aktywny_w_parze(k.conn, konto.id, p.uklad, p.strona)
        # Bez czynnego wiersza w tej parze nie ma czego cofać, więc zwraca stan konta bez zmian.
        if przed is not None:
            baza_pozycje.wycofaj(k.conn, przed.id, chwila_utc(k.zegar.teraz()))
            dziennik.zapisz(k, "ksiegi.konto_przypisanie_wycofaj", _TABELA, przed.id, przed, None)
        return _konto_pozycje(k, konto, _tlo(k, k.zegar.dzis()))


def _konto_pozycje(k: Kontekst, konto: KontoPlanu, tlo: _Tlo) -> KontoPozycje:
    aktywne = baza_pozycje.aktywne(k.conn, konto.id)
    wynik: list[Przypisanie] = []
    for uklad in _uklady(konto):
        # Źródło liczy się osobno dla Wn i Ma, nawet gdy obie strony mają tę samą pozycję.
        for strona in (StronaPrzypisania.WN, StronaPrzypisania.MA):
            wynik.append(_przypisanie(uklad, strona, _ustal(k, konto, uklad, strona, aktywne, tlo)))
    return KontoPozycje(id=konto.id, numer=konto.numer, nazwa=konto.nazwa, przypisania=tuple(wynik))


def _ustal(
    k: Kontekst,
    konto: KontoPlanu,
    uklad: Uklad,
    strona: StronaPrzypisania,
    aktywne: tuple[baza_pozycje.WierszPozycji, ...],
    tlo: _Tlo,
) -> _Ustalenie:
    # Kolejność źródeł: własny wiersz, najbliższe konto nadrzędne, konto emerytalne z polityki, tabela wzorcowa, brak.
    wlasny = _wiersz_strony(aktywne, uklad, strona)
    if wlasny is not None:
        return _Ustalenie(wlasny.pozycja, wlasny.pozycja_po_12, wlasny.powiazana, ZrodloPrzypisania.WLASNE)
    rodzic = _rodzic(k, konto)
    if rodzic is not None:
        wiersz = _wiersz_strony(baza_pozycje.aktywne(k.conn, rodzic.id), uklad, strona)
        if wiersz is not None:
            return _Ustalenie(wiersz.pozycja, wiersz.pozycja_po_12, wiersz.powiazana, ZrodloPrzypisania.NADRZEDNE)
    if uklad is Uklad.RZIS_POR:
        emerytalna = _pozycja_emerytalna(konto, tlo)
        if emerytalna is not None:
            return _Ustalenie(emerytalna, None, False, ZrodloPrzypisania.POLITYKA)
    wzorcowa = _wzorzec(konto.numer, uklad, strona)
    if wzorcowa is not None:
        pozycja, po_12 = wzorcowa
        return _Ustalenie(pozycja, po_12, False, ZrodloPrzypisania.WZORCOWE)
    return _Ustalenie(None, None, False, ZrodloPrzypisania.BRAK)


def _wiersz_strony(
    wiersze: tuple[baza_pozycje.WierszPozycji, ...], uklad: Uklad, strona: StronaPrzypisania
) -> baza_pozycje.WierszPozycji | None:
    for wiersz in wiersze:
        if wiersz.uklad is uklad and wiersz.strona in (strona, StronaPrzypisania.OBIE):
            return wiersz
    return None


def _rodzic(k: Kontekst, konto: KontoPlanu) -> KontoPlanu | None:
    if "." not in konto.numer:
        return None
    return baza_konto.po_numerze(k.conn, konto.numer.split(".", 1)[0])


def _pozycja_emerytalna(konto: KontoPlanu, tlo: _Tlo) -> str | None:
    # Gdy któreś konto 405 ma już własny wiersz RZiS, polityka się nie dokłada, żeby nie nadpisać wpisu użytkownika.
    if tlo.konto_emerytalne is None or tlo.rodzina_405_ma_wiersz_por:
        return None
    if konto.numer == tlo.konto_emerytalne:
        return POR_EMERYTALNE
    if konto.numer.startswith("405."):
        return POR_POZOSTALE_405
    return None


def _wzorzec(numer: str, uklad: Uklad, strona: StronaPrzypisania) -> tuple[str, str | None] | None:
    klucze = [numer]
    if "." in numer:
        klucze.append(numer.split(".", 1)[0])
    for klucz in klucze:
        wzorzec = _wzorzec_klucza(klucz, uklad, strona)
        if wzorzec is not None:
            return wzorzec
    return None


def _wzorzec_klucza(klucz: str, uklad: Uklad, strona: StronaPrzypisania) -> tuple[str, str | None] | None:
    if uklad is Uklad.BILANS:
        wpis = WZORCE_BILANSU.get(klucz)
        if wpis is None:
            return None
        wn = strona is StronaPrzypisania.WN
        pozycja = wpis.wn if wn else wpis.ma
        z_podzialem = wpis.po_12_wn if wn else wpis.po_12_ma
        return pozycja, _sasiad(pozycja) if z_podzialem else None
    slownik = WZORCE_POR if uklad is Uklad.RZIS_POR else WZORCE_KAL
    kod = slownik.get(klucz)
    return None if kod is None else (kod, None)


def _sasiad(pozycja: str) -> str:
    # Para „2” do pozycji „1” z podziałem na 12 miesięcy.
    return pozycja[:-1] + "2"


def _przypisanie(uklad: Uklad, strona: StronaPrzypisania, u: _Ustalenie) -> Przypisanie:
    return Przypisanie(
        uklad=uklad,
        strona=strona,
        pozycja=u.pozycja,
        pozycja_po_12=u.pozycja_po_12,
        powiazana=u.powiazana,
        zrodlo=u.zrodlo,
    )


def _uklady(konto: KontoPlanu) -> tuple[Uklad, ...]:
    if konto.rodzaj is RodzajKonta.BILANSOWE:
        return (Uklad.BILANS,)
    if konto.rodzaj is RodzajKonta.WYNIKOWE:
        return (Uklad.RZIS_POR, Uklad.RZIS_KALK)
    return ()


def _uklad_pozycji(kod: str) -> Uklad:
    if kod.startswith("POR."):
        return Uklad.RZIS_POR
    if kod.startswith("KAL."):
        return Uklad.RZIS_KALK
    return Uklad.BILANS


def _zgodny_uklad(konto: KontoPlanu, uklad: Uklad) -> bool:
    return uklad in _ukllady(konto)


def _sprawdz_pozycje(konto: KontoPlanu, uklad: Uklad, pozycja: str, po_12: str | None) -> None:
    if pozycja == POZA:
        # POZA wyłącza konto z rachunku zysków i strat, więc pasuje tylko do wynikowego konta w RZiS.
        if uklad is Uklad.BILANS or not _zgodny_uklad(konto, uklad):
            raise _zly_uklad(konto)
        if po_12 is not None:
            raise _po_12_zbedna()
        return
    wpis = _POZYCJE_PO_KODZIE.get(pozycja)
    if wpis is None:
        raise Odmowa(
            "ksiegi.pozycja_nieznana",
            f"W załączniku nr 1 nie ma pozycji {pozycja}.",
            "Wybierz pozycję z listy.",
            pole="pozycja",
        )
    # Sumy nie przyjmują kont, bo kwotę sumy liczy się ze składowych.
    if pozycja in POZYCJE_NADRZEDNE or wpis.czesc is Czesc.WYNIK:
        raise Odmowa(
            "ksiegi.pozycja_wyliczana",
            f"Pozycja {pozycja} jest wyliczana i nie przyjmuje kont.",
            "Wybierz pozycję składową.",
            pole="pozycja",
        )
    if _uklad_pozycji(pozycja) is not uklad or not _zgodny_uklad(konto, uklad):
        raise _zly_uklad(konto)
    if po_12 is None:
        return
    if pozycja not in POZYCJE_Z_PODZIALEM_NA_12:
        raise _po_12_zbedna()
    if po_12 != _sasiad(pozycja):
        raise Odmowa(
            "ksiegi.pozycja_nieznana",
            f"W załączniku nr 1 nie ma pozycji {po_12}.",
            "Wybierz pozycję z listy.",
            pole="pozycja_po_12",
        )


def _sprawdz_strone(k: Kontekst, konto_id: int, uklad: Uklad, strona: StronaPrzypisania) -> None:
    zajete = {w.strona for w in baza_pozycje.aktywne(k.conn, konto_id) if w.uklad is uklad}
    if strona is StronaPrzypisania.OBIE:
        kolizja = bool(zajete & {StronaPrzypisania.WN, StronaPrzypisania.MA})
    else:
        kolizja = StronaPrzypisania.OBIE in zajete
    if kolizja:
        raise Odmowa(
            "ksiegi.strona_zajeta",
            "Konto ma już przypisanie dla obu stron.",
            "Najpierw wycofaj przypisanie dla obu stron.",
            pole="strona",
        )


def _zly_uklad(konto: KontoPlanu) -> Odmowa:
    return Odmowa(
        "ksiegi.pozycja_zly_uklad",
        f"Konto {konto.numer} nie pasuje do tej części sprawozdania.",
        "Konto wynikowe przypisz do rachunku zysków i strat, a bilansowe do bilansu.",
        pole="pozycja",
    )


def _po_12_zbedna() -> Odmowa:
    return Odmowa(
        "ksiegi.pozycja_po_12_zbedna",
        "Podział na 12 miesięcy mają tylko należności i zobowiązania z dostaw i usług.",
        "Zostaw to pole puste.",
        pole="pozycja_po_12",
    )


def _tlo(k: Kontekst, dzien: date) -> _Tlo:
    polityka = baza_polityka.na_dzien(k.conn, dzien)
    emerytalne = None if polityka is None else polityka.konto_emerytalne
    rodzina = {konto.id for konto in baza_konto.lista(k.conn) if konto.numer == "405" or konto.numer.startswith("405.")}
    zajete = any(
        w.uklad is Uklad.RZIS_POR and w.konto_id in rodzina for w in baza_pozycje.aktywne_wszystkie(k.conn)
    )
    return _Tlo(konto_emerytalne=emerytalne, rodzina_405_ma_wiersz_por=zajete)


def _wczytaj_konto(k: Kontekst, konto_id: int) -> KontoPlanu:
    wiersz = baza_konto.wczytaj(k.conn, konto_id)
    if wiersz is None:
        raise Odmowa("ksiegi.brak_konta", "W planie kont nie ma takiego konta.", "Wybierz konto z planu.", pole="konto_id")
    return wiersz
