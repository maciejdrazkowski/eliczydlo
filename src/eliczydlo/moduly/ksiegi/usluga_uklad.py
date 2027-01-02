"""Usługa sprawozdania okresu: salda z kont, rozrachunków i poprzedniego roku, dane porównawcze i wydruk.

Układ liczy `reguly_uklad` przez `policz`. Tu są tylko dane wejściowe i wyjście do wydruku, bez wzorów.
Zapis danych porównawczych idzie w transakcji i z wpisem w dzienniku.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi import baza_uklad, baza_zestawienie, usluga_okres, usluga_polityka, usluga_pozycje
from eliczydlo.moduly.ksiegi import usluga_rozrachunki, usluga_zestawienie
from eliczydlo.moduly.ksiegi.baza_uklad import WierszPorownawczy
from eliczydlo.moduly.ksiegi.dane_dekret import Strona, ZrodloDekretu
from eliczydlo.moduly.ksiegi.dane_okres import OkresObrotowy, Poczatek
from eliczydlo.moduly.ksiegi.dane_pozycje import (
    POZYCJE,
    POZYCJE_NADRZEDNE,
    POZA,
    Czesc,
    KontoPozycje,
    Przypisanie,
    StronaPrzypisania,
    Uklad,
)
from eliczydlo.moduly.ksiegi.dane_polityka import WariantRzis, ZalacznikSprawozdania
from eliczydlo.moduly.ksiegi.dane_rozrachunki import OtwartyRozrachunek
from eliczydlo.moduly.ksiegi.dane_uklad import (
    DaneUkladu,
    Kolumna,
    KwotaPorownawcza,
    PokazSprawozdanie,
    Sprawozdanie,
    SaldoPozycji,
    WielkosciBilansowe,
    WierszSprawozdania,
    ZapiszPorownawcze,
    opisy,
)
from eliczydlo.moduly.ksiegi.reguly_uklad import WYBOR_UKLAD
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst, na_grosze, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_przed
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "sprawozdanie_porownawcze"
_POZYCJE_PO_KODZIE = {p.kod: p for p in POZYCJE}
_ZERO = Decimal(0)

KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.dzien_poza_okresem",
    "ksiegi.brak_zapisow_okresu",
    "ksiegi.rozrachunki_niezgodne",
    "ksiegi.konto_bez_pozycji",
    "ksiegi.brak_roku_poprzedniego",
    "ksiegi.brak_analogicznego_okresu",
    "ksiegi.porownawcze_zbedne",
    "ksiegi.porownawcze_powtorzona",
)


@dataclass(frozen=True, slots=True)
class _Pokrycie:
    """Pozycja, na którą idzie strona konta w układzie. Przypisanie bez pozycji się tu nie dostaje."""

    pozycja: str
    pozycja_po_12: str | None
    powiazana: bool


@dataclass(frozen=True, slots=True)
class _Salda:
    salda: tuple[SaldoPozycji, ...]
    # Rozrachunki bez terminu, liczone tylko dla bilansu.
    bez_terminu: int
    # Prawda, gdy poprzedni rok nie jest zamknięty, więc jego wynik jest w saldzie otwarcia konta 860.
    bo_wstepny: bool


def sprawozdanie_finansowe(k: Kontekst, okres_obrotowy_id: int, dzien: date | None = None) -> Sprawozdanie:
    okres = usluga_okres.okres_obrotowy(k, okres_obrotowy_id)
    dzien = _dzien(okres, dzien)
    _sprawdz_zapisy(k, okres, dzien)
    polityka = usluga_polityka.polityka_na_dzien(k, okres.do)
    brak: list[str] = []
    biezaca, bilans_biezacy = _biezaca(k, okres, dzien, polityka.wariant_rzis, brak)
    poprzednia, bez_terminu_poprzedniego = _poprzednia(k, okres, dzien, polityka.wariant_rzis, brak)
    _sprawdz_brak(brak)
    obliczenie = policz(
        WYBOR_UKLAD,
        DaneUkladu(
            zalacznik=polityka.zalacznik_sprawozdania,
            wariant=polityka.wariant_rzis,
            biezacy=biezaca,
            poprzedni=poprzednia,
        ),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    uwagi: list[str] = []
    if bilans_biezacy.bo_wstepny:
        uwagi.append("Poprzedni rok nie jest zamknięty, kwoty mogą się zmienić.")
    bez_terminu = bilans_biezacy.bez_terminu + bez_terminu_poprzedniego
    if bez_terminu:
        uwagi.append(f"{bez_terminu} rozrachunków nie ma terminu; pokazano je jako płatne do 12 miesięcy.")
    kwoty = {kwota.klucz: kwota.wartosc for kwota in obliczenie.kwoty}
    aktywa: list[WierszSprawozdania] = []
    pasywa: list[WierszSprawozdania] = []
    rzis: list[WierszSprawozdania] = []
    for wiersz in opisy(polityka.zalacznik_sprawozdania, polityka.wariant_rzis):
        if obliczenie.ustalenie(f"pokazana.{wiersz.klucz}").wartosc is not True:
            continue
        pozycja = WierszSprawozdania(
            kod=wiersz.klucz,
            oznaczenie=wiersz.oznaczenie,
            tytul=wiersz.tytul,
            poziom=wiersz.poziom,
            biezacy=kwoty[f"{wiersz.klucz}.biezacy"],
            poprzedni=kwoty[f"{wiersz.klucz}.poprzedni"] if poprzednia is not None else None,
        )
        match _czesc_wiersza(wiersz.klucz):
            case "akt":
                aktywa.append(pozycja)
            case "pas":
                pasywa.append(pozycja)
            case _:
                rzis.append(pozycja)
    return Sprawozdanie(
        okres_obrotowy_id=okres.id,
        dzien=dzien,
        zalacznik=polityka.zalacznik_sprawozdania,
        wariant=polityka.wariant_rzis,
        aktywa=tuple(aktywa),
        pasywa=tuple(pasywa),
        rzis=tuple(rzis),
        uwagi=tuple(uwagi),
        obliczenie=obliczenie,
    )


def pokaz_sprawozdanie(k: Kontekst, p: PokazSprawozdanie) -> Sprawozdanie:
    return sprawozdanie_finansowe(k, p.okres_obrotowy_id, p.dzien)


def sprawozdanie_wydruk(k: Kontekst, p: PokazSprawozdanie) -> Plik:
    sprawozdanie = sprawozdanie_finansowe(k, p.okres_obrotowy_id, p.dzien)
    return Plik(
        nazwa=f"sprawozdanie-{sprawozdanie.dzien.isoformat()}.html",
        typ_mime="text/html",
        tresc=_html(sprawozdanie).encode("utf-8"),
    )


def salda_pozycji(k: Kontekst, okres_obrotowy_id: int, dzien: date, uklad: Uklad) -> tuple[SaldoPozycji, ...]:
    okres = usluga_okres.okres_obrotowy(k, okres_obrotowy_id)
    dzien = _dzien(okres, dzien)
    _sprawdz_zapisy(k, okres, dzien)
    brak: list[str] = []
    salda = _salda(k, okres, okres.od, dzien, uklad, _przypisania_dnia(k, okres.do), brak).salda
    _sprawdz_brak(brak)
    return salda


def wielkosci_bilansowe(k: Kontekst, okres_obrotowy_id: int) -> WielkosciBilansowe:
    okres = usluga_okres.okres_obrotowy(k, okres_obrotowy_id)
    polityka = usluga_polityka.polityka_na_dzien(k, okres.do)
    # Suma aktywów i przychody netto nie zależą od załącznika, więc bierze się ten, który wymaga najmniej danych.
    if polityka.wariant_rzis is WariantRzis.KALKULACYJNY:
        zalacznik, wariant = ZalacznikSprawozdania.ZAL_5, WariantRzis.KALKULACYJNY
    else:
        zalacznik, wariant = ZalacznikSprawozdania.ZAL_4, WariantRzis.POROWNAWCZY
    brak: list[str] = []
    biezaca, _ = _biezaca(k, okres, okres.do, wariant, brak)
    _sprawdz_brak(brak)
    obliczenie = policz(
        WYBOR_UKLAD,
        DaneUkladu(zalacznik=zalacznik, wariant=wariant, biezacy=biezaca, poprzedni=None),
        cechy=k.firma.na_dzien(okres.do),
        na_dzien=okres.do,
        przepisy=k.przepisy,
    )
    return WielkosciBilansowe(
        suma_aktywow=obliczenie.kwota("suma_aktywow.biezacy").wartosc,
        przychody_netto=obliczenie.kwota("przychody_netto.biezacy").wartosc,
    )


def zapisz_porownawcze(k: Kontekst, p: ZapiszPorownawcze) -> ZapiszPorownawcze:
    with transakcja(k.conn):
        okres = usluga_okres.okres_obrotowy(k, p.okres_obrotowy_id)
        usluga_okres.wymagaj_ksiag(k, okres.od)
        if _poprzedni_okres(k, okres) is not None:
            raise _porownawcze_zbedne()
        _sprawdz_pozycje_porownawcze(p.pozycje)
        teraz = chwila_utc(k.zegar.teraz())
        # Poprzedni zestaw wycofuje się w tej samej transakcji, więc czynny jest zawsze tylko ostatni.
        for wiersz in baza_uklad.aktywne(k.conn, okres.id):
            baza_uklad.wycofaj(k.conn, wiersz.id, teraz)
        for kwota in p.pozycje:
            baza_uklad.dodaj(k.conn, okres.id, kwota.pozycja, na_grosze(kwota.kwota), teraz)
        dziennik.zapisz(k, "ksiegi.porownawcze_zapisz", _TABELA, okres.id, None, p)
    return p


def _biezaca(
    k: Kontekst, okres: OkresObrotowy, dzien: date, wariant: WariantRzis, brak: list[str]
) -> tuple[Kolumna, _Salda]:
    przypisania = _przypisania_dnia(k, okres.do)
    bilans = _salda(k, okres, okres.od, dzien, Uklad.BILANS, przypisania, brak)
    rzis = _salda(k, okres, okres.od, dzien, _uklad_rzis(wariant), przypisania, brak)
    return Kolumna(dzien=dzien, salda=(*bilans.salda, *rzis.salda)), bilans


def _poprzednia(
    k: Kontekst, okres: OkresObrotowy, dzien: date, wariant: WariantRzis, brak: list[str]
) -> tuple[Kolumna | None, int]:
    # Zwraca kolumnę poprzednią i liczbę rozrachunków bez terminu w niej.
    poprzedni = _poprzedni_okres(k, okres)
    wpisane = baza_uklad.aktywne(k.conn, okres.id)
    if poprzedni is None:
        if wpisane:
            # Kwoty wpisane są za cały rok, więc RZiS za inny dzień nie ma z czego się wyliczyć.
            if dzien != okres.do:
                raise _brak_analogicznego(dzien)
            return Kolumna(dzien=dzien_przed(okres.od), salda=_z_wpisanych(wpisane)), 0
        if usluga_okres.poczatek_okresu(k, okres.id) is Poczatek.BRAK:
            raise Odmowa(
                "ksiegi.brak_roku_poprzedniego",
                "Firma działała przed tym rokiem, a program nie zna danych porównawczych.",
                "Wpisz kwoty z poprzedniego sprawozdania.",
                pole="okres_obrotowy_id",
            )
        return None, 0
    if wpisane:
        raise _porownawcze_zbedne()
    przypisania = _przypisania_dnia(k, poprzedni.do)
    bilans = _salda(k, poprzedni, poprzedni.od, poprzedni.do, Uklad.BILANS, przypisania, brak)
    if dzien == okres.do:
        rzis_od, rzis_do = poprzedni.od, poprzedni.do
    else:
        rzis_od, rzis_do = _rok_wczesniej(okres.od), _rok_wczesniej(dzien)
        if rzis_od < poprzedni.od or rzis_do > poprzedni.do:
            raise _brak_analogicznego(dzien)
    rzis = _salda(k, poprzedni, rzis_od, rzis_do, _uklad_rzis(wariant), przypisania, brak)
    return Kolumna(dzien=poprzedni.do, salda=(*bilans.salda, *rzis.salda)), bilans.bez_terminu


def _salda(
    k: Kontekst,
    rok: OkresObrotowy,
    od: date,
    dzien: date,
    uklad: Uklad,
    przypisania: dict[str, KontoPozycje],
    brak: list[str],
) -> _Salda:
    # Bilans bierze stan na dzień, RZiS obroty od `od` do `dzien`. Zestawienie zawsze bez zamknięcia roku.
    bilans = uklad is Uklad.BILANS
    zestawienie = usluga_zestawienie.zestawienie_obrotow_i_sald(k, Okres(od, dzien), bez_zamkniecia=True)
    ruch = _ruch(baza_zestawienie.zapisy_roku(k.conn, rok.id), od, dzien, bilans)
    rozrachunki = usluga_rozrachunki.otwarte_rozrachunki(k, dzien) if bilans else ()
    salda: list[SaldoPozycji] = []
    bez_terminu = 0
    for wiersz in zestawienie.wiersze:
        konto = przypisania.get(wiersz.konto)
        if konto is None:
            continue
        w_ukladzie = tuple(p for p in konto.przypisania if p.uklad is uklad)
        if not w_ukladzie:
            # Konto tego układu nie dotyczy, np. konto wynikowe w bilansie.
            continue
        wn, ma = (wiersz.saldo_wn, wiersz.saldo_ma) if bilans else (wiersz.obroty_wn, wiersz.obroty_ma)
        wystapilo = wiersz.konto in ruch
        if wn == 0 and ma == 0 and not wystapilo:
            continue
        wn_pokrycie = _pokrycie(w_ukladzie, StronaPrzypisania.WN)
        ma_pokrycie = _pokrycie(w_ukladzie, StronaPrzypisania.MA)
        if (
            (wn != 0 and wn_pokrycie is None)
            or (ma != 0 and ma_pokrycie is None)
            or (wn == 0 and ma == 0 and wn_pokrycie is None and ma_pokrycie is None)
        ):
            brak.append(wiersz.konto)
            continue
        rozdzielone = bilans and (_ma_podzial_na_12(w_ukladzie) or _rozne_pozycje(wn_pokrycie, ma_pokrycie))
        rozrachunki_konta = tuple(r for r in rozrachunki if r.konto == wiersz.konto) if bilans else ()
        if bilans and (rozdzielone or rozrachunki_konta):
            _sprawdz_sume_rozrachunkow(wiersz.konto, wn - ma, rozrachunki_konta)
        if rozdzielone and rozrachunki_konta:
            for rozrachunek in rozrachunki_konta:
                strona = wn_pokrycie if rozrachunek.strona is Strona.WN else ma_pokrycie
                if strona is None:
                    brak.append(wiersz.konto)
                    continue
                kwota = rozrachunek.kwota
                salda.append(
                    SaldoPozycji(
                        konto=wiersz.konto,
                        pozycja=strona.pozycja,
                        wn=kwota if rozrachunek.strona is Strona.WN else _ZERO,
                        ma=kwota if rozrachunek.strona is Strona.MA else _ZERO,
                        wystapilo=wystapilo,
                        termin=rozrachunek.termin,
                        pozycja_po_12=strona.pozycja_po_12,
                        powiazana=strona.powiazana,
                    )
                )
                if rozrachunek.termin is None:
                    bez_terminu += 1
            continue
        salda.extend(_saldo_konta(wiersz.konto, wn, ma, wystapilo, wn_pokrycie, ma_pokrycie))
    return _Salda(salda=tuple(salda), bez_terminu=bez_terminu, bo_wstepny=zestawienie.bo_wstepny)


def _saldo_konta(
    konto: str,
    wn: Decimal,
    ma: Decimal,
    wystapilo: bool,
    wn_pokrycie: _Pokrycie | None,
    ma_pokrycie: _Pokrycie | None,
) -> tuple[SaldoPozycji, ...]:
    # Obie strony z różnymi pozycjami dzielą się na dwa wiersze, bo każda strona idzie na własną pozycję.
    if wn != 0 and ma != 0 and wn_pokrycie is not None and ma_pokrycie is not None and _rozne_pozycje(
        wn_pokrycie, ma_pokrycie
    ):
        return (
            _saldo(konto, wn_pokrycie, wn, _ZERO, wystapilo),
            _saldo(konto, ma_pokrycie, _ZERO, ma, wystapilo),
        )
    if wn != 0:
        pokrycie = wn_pokrycie
    elif ma != 0:
        pokrycie = ma_pokrycie
    else:
        pokrycie = wn_pokrycie if wn_pokrycie is not None else ma_pokrycie
    if pokrycie is None:
        # Brak pokrycia z sumy wyłapany jest wyżej, więc to błąd programu, a nie dane.
        raise ValueError(f"Saldo konta {konto} nie ma pozycji po kontroli pokrycia.")
    return (_saldo(konto, pokrycie, wn, ma, wystapilo),)


def _saldo(konto: str, pokrycie: _Pokrycie, wn: Decimal, ma: Decimal, wystapilo: bool) -> SaldoPozycji:
    return SaldoPozycji(
        konto=konto,
        pozycja=pokrycie.pozycja,
        wn=wn,
        ma=ma,
        wystapilo=wystapilo,
        termin=None,
        pozycja_po_12=pokrycie.pozycja_po_12,
        powiazana=pokrycie.powiazana,
    )


def _pokrycie(przypisania: tuple[Przypisanie, ...], strona: StronaPrzypisania) -> _Pokrycie | None:
    for przypisanie in przypisania:
        if przypisanie.pozycja is not None and przypisanie.strona in (strona, StronaPrzypisania.OBIE):
            return _Pokrycie(przypisanie.pozycja, przypisanie.pozycja_po_12, przypisanie.powiazana)
    return None


def _ma_podzial_na_12(przypisania: tuple[Przypisanie, ...]) -> bool:
    return any(p.pozycja_po_12 is not None for p in przypisania)


def _rozne_pozycje(wn: _Pokrycie | None, ma: _Pokrycie | None) -> bool:
    return wn is not None and ma is not None and wn.pozycja != ma.pozycja


def _sprawdz_sume_rozrachunkow(konto: str, saldo: Decimal, rozrachunki: tuple[OtwartyRozrachunek, ...]) -> None:
    # Rozrachunki zapisują się ze znakiem: Wn dodatnio, Ma ujemnie, tak jak saldo konta.
    suma = sum(
        (r.kwota if r.strona is Strona.WN else -r.kwota for r in rozrachunki),
        _ZERO,
    )
    if suma != saldo:
        raise Odmowa(
            "ksiegi.rozrachunki_niezgodne",
            f"Rozrachunki konta {konto} różnią się od salda o {kwota_tekst(abs(saldo - suma))} zł.",
            "Uzgodnij rozrachunki tego konta.",
        )


def _z_wpisanych(wiersze: tuple[WierszPorownawczy, ...]) -> tuple[SaldoPozycji, ...]:
    salda: list[SaldoPozycji] = []
    for wiersz in wiersze:
        kwota = z_groszy(wiersz.kwota_gr)
        wn = _POZYCJE_PO_KODZIE[wiersz.pozycja].czesc in (Czesc.AKTYWA, Czesc.KOSZT)
        salda.append(
            SaldoPozycji(
                konto="",
                pozycja=wiersz.pozycja,
                wn=kwota if wn else _ZERO,
                ma=_ZERO if wn else kwota,
                wystapilo=True,
                termin=None,
                pozycja_po_12=None,
                powiazana=False,
            )
        )
    return tuple(salda)


def _ruch(zapisy: tuple[baza_zestawienie.ZapisRoku, ...], od: date, dzien: date, bilans: bool) -> frozenset[str]:
    # Konto z zapisem w okresie, nawet gdy jego obroty się zerują przez storno. Bilans otwarcia wchodzi tylko do bilansu.
    return frozenset(
        zapis.konto_numer
        for zapis in zapisy
        if od <= zapis.data_ujecia <= dzien
        and zapis.zrodlo is not ZrodloDekretu.PRZENIESIENIE_WYNIKU
        and (bilans or zapis.zrodlo is not ZrodloDekretu.BILANS_OTWARCIA)
    )


def _przypisania_dnia(k: Kontekst, dzien: date) -> dict[str, KontoPozycje]:
    return {konto.numer: konto for konto in usluga_pozycje.przypisania(k, dzien)}


def _poprzedni_okres(k: Kontekst, okres: OkresObrotowy) -> OkresObrotowy | None:
    koniec = dzien_przed(okres.od)
    return next((o for o in usluga_okres.okresy_obrotowe(k) if o.do == koniec), None)


def _uklad_rzis(wariant: WariantRzis) -> Uklad:
    return Uklad.RZIS_POR if wariant is WariantRzis.POROWNAWCZY else Uklad.RZIS_KALK


def _czesc_wiersza(klucz: str) -> str:
    # Klucze zał. 4 i 5 mają przedrostek `zal4_` albo `zal5_`, a zał. 1 zaczyna się od części.
    bez_zalacznika = klucz.removeprefix("zal5_").removeprefix("zal4_")
    return bez_zalacznika.split("_", 1)[0]


def _dzien(okres: OkresObrotowy, dzien: date | None) -> date:
    if dzien is None:
        return okres.do
    if not okres.od <= dzien <= okres.do:
        raise Odmowa(
            "ksiegi.dzien_poza_okresem",
            f"Dzień {dzien:%d.%m.%Y} nie należy do roku obrotowego {okres.nazwa}.",
            f"Podaj dzień od {okres.od:%d.%m.%Y} do {okres.do:%d.%m.%Y}.",
            pole="dzien",
        )
    return dzien


def _sprawdz_zapisy(k: Kontekst, okres: OkresObrotowy, dzien: date) -> None:
    zapisy = baza_zestawienie.zapisy_roku(k.conn, okres.id)
    if not any(zapis.data_ujecia <= dzien for zapis in zapisy):
        raise Odmowa(
            "ksiegi.brak_zapisow_okresu",
            "W tym roku obrotowym nie ma zapisów.",
            "Zaksięguj bilans otwarcia i dokumenty.",
            pole="okres_obrotowy_id",
        )


def _sprawdz_brak(brak: list[str]) -> None:
    if brak:
        raise Odmowa(
            "ksiegi.konto_bez_pozycji",
            f"Bez pozycji w sprawozdaniu: {', '.join(sorted(set(brak)))}.",
            "Przypisz konta operacją „Przypisz konto”.",
        )


def _sprawdz_pozycje_porownawcze(pozycje: tuple[KwotaPorownawcza, ...]) -> None:
    widziane: set[str] = set()
    for kwota in pozycje:
        wpis = _POZYCJE_PO_KODZIE.get(kwota.pozycja)
        if kwota.pozycja == POZA or wpis is None:
            raise Odmowa(
                "ksiegi.pozycja_nieznana",
                f"W załączniku nr 1 nie ma pozycji {kwota.pozycja}.",
                "Wybierz pozycję z listy.",
                pole="pozycje",
            )
        # Sumy i wynik wylicza reguła ze składowych, więc wpisana kwota zostałaby policzona podwójnie.
        if kwota.pozycja in POZYCJE_NADRZEDNE or wpis.czesc is Czesc.WYNIK:
            raise Odmowa(
                "ksiegi.pozycja_wyliczana",
                f"Pozycja {kwota.pozycja} jest wyliczana i nie przyjmuje kont.",
                "Wybierz pozycję składową.",
                pole="pozycje",
            )
        if kwota.pozycja in widziane:
            raise Odmowa(
                "ksiegi.porownawcze_powtorzona",
                f"Pozycja {kwota.pozycja} jest podana dwa razy.",
                "Podaj każdą pozycję raz.",
                pole="pozycje",
            )
        widziane.add(kwota.pozycja)


def _porownawcze_zbedne() -> Odmowa:
    return Odmowa(
        "ksiegi.porownawcze_zbedne",
        "Poprzedni rok jest w programie.",
        "Popraw księgi, nie dane porównawcze.",
        pole="okres_obrotowy_id",
    )


def _brak_analogicznego(dzien: date) -> Odmowa:
    return Odmowa(
        "ksiegi.brak_analogicznego_okresu",
        "Brakuje rachunku zysków i strat za te same miesiące poprzedniego roku.",
        "Sporządź sprawozdanie na koniec roku.",
        pole="dzien",
    )


def _rok_wczesniej(dzien: date) -> date:
    try:
        return dzien.replace(year=dzien.year - 1)
    except ValueError:
        # 29 lutego w roku bez takiego dnia daje ostatni dzień lutego.
        return date(dzien.year - 1, 2, 28)


def _html(sprawozdanie: Sprawozdanie) -> str:
    czesci = [f"<h1>Sprawozdanie na dzień {sprawozdanie.dzien:%d.%m.%Y}</h1>"]
    sekcje = (
        ("Aktywa", sprawozdanie.aktywa),
        ("Pasywa", sprawozdanie.pasywa),
        ("Rachunek zysków i strat", sprawozdanie.rzis),
    )
    for tytul, wiersze in sekcje:
        czesci.append(f"<h2>{html.escape(tytul)}</h2><table>")
        for wiersz in wiersze:
            czesci.append(
                f"<tr><td>{html.escape(wiersz.oznaczenie)}</td><td>{html.escape(wiersz.tytul)}</td>"
                f"<td>{kwota_tekst(wiersz.biezacy)}</td>"
                f"<td>{'' if wiersz.poprzedni is None else kwota_tekst(wiersz.poprzedni)}</td></tr>"
            )
        czesci.append("</table>")
    if sprawozdanie.uwagi:
        czesci.append("<ul>" + "".join(f"<li>{html.escape(uwaga)}</li>" for uwaga in sprawozdanie.uwagi) + "</ul>")
    return (
        '<!DOCTYPE html>\n<html lang="pl"><head><meta charset="utf-8"><title>Sprawozdanie</title></head><body>'
        + "".join(czesci)
        + "</body></html>"
    )
