"""Usługa wydruków ksiąg: dziennik, księga główna, zestawienie i salda pomocnicze w HTML albo CSV.

Odczyt nic nie zapisuje. Liczby biorą się z usług zestawień, a tu tylko układa się wiersze, strony i plik.
Sumy przeniesienia idą z kwot wierszy. Bilans otwarcia drukuje się osobno i w sumach nie uczestniczy.
"""

from __future__ import annotations

import csv
import html
import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo import __version__
from eliczydlo.moduly.ksiegi import usluga_zestawienie
from eliczydlo.moduly.ksiegi.dane_okres import OkresObrotowy
from eliczydlo.moduly.ksiegi.dane_wydruk import (
    PostacWydruku,
    RodzajKsiegi,
    StronaWydruku,
    WierszWydruku,
    WydrukKsiegi,
)
from eliczydlo.moduly.ksiegi.dane_zestawienie import PokazDziennik, WierszDziennika, WierszZestawienia
from eliczydlo.moduly.ksiegi.usluga_okres import okres_obrotowy_na_dzien
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.pliki import Plik

_ZERO = Decimal(0)

_NAGLOWKI_DZIENNIKA = (
    "Nr",
    "Data ujęcia",
    "Dowód",
    "Opis",
    "Konto",
    "Wn",
    "Ma",
    "Wn narastająco",
    "Ma narastająco",
    "Storno",
)
_NAGLOWKI_ZESTAWIENIA = (
    "Konto",
    "Nazwa",
    "Otwarcie Wn",
    "Otwarcie Ma",
    "Obroty Wn",
    "Obroty Ma",
    "Narastająco Wn",
    "Narastająco Ma",
    "Saldo Wn",
    "Saldo Ma",
)
_NAGLOWKI_KSIEGI_GLOWNEJ = ("Konto", "Nr", "Data ujęcia", "Opis", "Wn", "Ma", "Saldo (Wn dodatnie, Ma ujemne)")
_NAGLOWKI_SALD = ("Konto syntetyczne", "Konto", "Nazwa", "Saldo Wn", "Saldo Ma")


@dataclass(frozen=True, slots=True)
class _Tabela:
    naglowki: tuple[str, ...]
    wiersze: tuple[WierszWydruku, ...]
    # Bilans otwarcia drukuje się przed obrotami i nie wchodzi do sum stron.
    otwarcie: tuple[tuple[str, ...], ...]
    uwagi: tuple[str, ...]
    start_wn: Decimal
    start_ma: Decimal


def wydruk_ksiegi(k: Kontekst, p: WydrukKsiegi) -> Plik:
    tabela = _tabela(k, p)
    # Rok bierze się po tabeli, żeby odmowy usług (brak ksiąg, okres poza rokiem) wypadły pierwsze.
    rok = okres_obrotowy_na_dzien(k, p.okres.od)
    nazwa = f"{p.rodzaj.name.lower()}_{p.okres.od:%Y%m%d}_{p.okres.do:%Y%m%d}"
    match p.postac:
        case PostacWydruku.HTML:
            return Plik(nazwa=f"{nazwa}.html", typ_mime="text/html", tresc=_html(k, p, rok, tabela).encode("utf-8"))
        case PostacWydruku.CSV:
            return Plik(nazwa=f"{nazwa}.csv", typ_mime="text/csv", tresc=_csv(k, p, rok, tabela).encode("utf-8"))
        case _:
            assert_never(p.postac)


def podziel_na_strony(
    wiersze: tuple[WierszWydruku, ...], *, na_strone: int = 40, start_wn: Decimal, start_ma: Decimal
) -> tuple[StronaWydruku, ...]:
    """Dzieli wiersze na strony po `na_strone`, a sumy przenosi z jednej strony na następną.

    Pusta lista daje jedną stronę bez wierszy, z sumami równymi startowi.
    """
    if na_strone < 1:
        raise ValueError("Na stronie musi być co najmniej jeden wiersz.")
    porcje: list[tuple[WierszWydruku, ...]] = [wiersze[i : i + na_strone] for i in range(0, len(wiersze), na_strone)]
    if not porcje:
        porcje.append(())
    strony: list[StronaWydruku] = []
    wn, ma = start_wn, start_ma
    for numer, porcja in enumerate(porcje, start=1):
        z_wn, z_ma = wn, ma
        wn += sum((w.wn for w in porcja), _ZERO)
        ma += sum((w.ma for w in porcja), _ZERO)
        strony.append(
            StronaWydruku(
                numer=numer,
                wiersze=tuple(w.komorki for w in porcja),
                z_przeniesienia_wn=z_wn,
                z_przeniesienia_ma=z_ma,
                do_przeniesienia_wn=wn,
                do_przeniesienia_ma=ma,
                ostatnia=numer == len(porcje),
            )
        )
    return tuple(strony)


# --- Tabele ---


def _tabela(k: Kontekst, p: WydrukKsiegi) -> _Tabela:
    match p.rodzaj:
        case RodzajKsiegi.DZIENNIK:
            return _dziennik(k, p.okres)
        case RodzajKsiegi.KSIEGA_GLOWNA:
            return _ksiega_glowna(k, p.okres)
        case RodzajKsiegi.ZESTAWIENIE:
            return _zestawienie(k, p.okres)
        case RodzajKsiegi.SALDA_POMOCNICZE:
            return _salda(k, p.okres)
        case _:
            assert_never(p.rodzaj)


def _dziennik(k: Kontekst, okres: Okres) -> _Tabela:
    d = usluga_zestawienie.dziennik(k, PokazDziennik(okres=okres))
    # Narastanie od początku roku to suma do końca okresu bez obrotów okresu. Bilans otwarcia w niej nie ma udziału.
    return _Tabela(
        naglowki=_NAGLOWKI_DZIENNIKA,
        wiersze=tuple(WierszWydruku(komorki=_komorki_dziennika(w), wn=w.wn, ma=w.ma) for w in d.wiersze),
        otwarcie=tuple(_komorki_dziennika(w) for w in d.otwarcie),
        uwagi=d.uwagi,
        start_wn=d.narastajaco_wn - d.obroty_wn,
        start_ma=d.narastajaco_ma - d.obroty_ma,
    )


def _ksiega_glowna(k: Kontekst, okres: Okres) -> _Tabela:
    wiersze: list[WierszWydruku] = []
    uwagi: list[str] = []
    for zs in usluga_zestawienie.konta_z_saldami(k, okres.do):
        # Konto bez obrotów i bez salda nie ma czego drukować.
        if zs.obroty_wn == _ZERO and zs.obroty_ma == _ZERO and zs.saldo_wn == _ZERO and zs.saldo_ma == _ZERO:
            continue
        karta = usluga_zestawienie.karta_konta(k, zs.konto.numer, okres)
        numer = karta.konto
        wiersze.append(
            WierszWydruku(
                komorki=(numer, "", "", f"{karta.nazwa}: saldo początkowe", "", "", _kwota(karta.saldo_poczatkowe)),
                wn=_ZERO,
                ma=_ZERO,
            )
        )
        for w in karta.wiersze:
            wiersze.append(
                WierszWydruku(
                    komorki=(
                        numer,
                        str(w.numer),
                        _data(w.data_ujecia),
                        w.opis,
                        _kwota(w.wn),
                        _kwota(w.ma),
                        _kwota(w.saldo),
                    ),
                    wn=w.wn,
                    ma=w.ma,
                )
            )
        wiersze.append(
            WierszWydruku(
                komorki=(numer, "", "", f"{karta.nazwa}: saldo końcowe", "", "", _kwota(karta.saldo_koncowe)),
                wn=_ZERO,
                ma=_ZERO,
            )
        )
        for uwaga in karta.uwagi:
            if uwaga not in uwagi:
                uwagi.append(uwaga)
    return _Tabela(
        naglowki=_NAGLOWKI_KSIEGI_GLOWNEJ,
        wiersze=tuple(wiersze),
        otwarcie=(),
        uwagi=tuple(uwagi),
        start_wn=_ZERO,
        start_ma=_ZERO,
    )


def _zestawienie(k: Kontekst, okres: Okres) -> _Tabela:
    z = usluga_zestawienie.zestawienie_obrotow_i_sald(k, okres)
    wiersze = tuple(WierszWydruku(komorki=_komorki_zestawienia(w), wn=w.obroty_wn, ma=w.obroty_ma) for w in z.wiersze)
    # Wiersz „Razem” jest sumą stron, więc jego kwoty nie wchodzą do nich drugi raz.
    razem = WierszWydruku(komorki=_komorki_zestawienia(z.razem), wn=_ZERO, ma=_ZERO)
    uwagi = ("Saldo otwarcia zawiera wynik poprzedniego roku, bo on nie jest zamknięty.",) if z.bo_wstepny else ()
    return _Tabela(
        naglowki=_NAGLOWKI_ZESTAWIENIA,
        wiersze=(*wiersze, razem),
        otwarcie=(),
        uwagi=uwagi,
        start_wn=z.razem.narastajaco_wn - z.razem.obroty_wn,
        start_ma=z.razem.narastajaco_ma - z.razem.obroty_ma,
    )


def _salda(k: Kontekst, okres: Okres) -> _Tabela:
    grupy = usluga_zestawienie.salda_pomocnicze(k, okres.do)
    wiersze = tuple(
        WierszWydruku(
            komorki=(g.syntetyka, s.konto, s.nazwa, _kwota(s.saldo_wn), _kwota(s.saldo_ma)),
            wn=s.saldo_wn,
            ma=s.saldo_ma,
        )
        for g in grupy
        for s in g.salda
    )
    return _Tabela(
        naglowki=_NAGLOWKI_SALD,
        wiersze=wiersze,
        otwarcie=(),
        uwagi=(),
        start_wn=_ZERO,
        start_ma=_ZERO,
    )


def _komorki_dziennika(w: WierszDziennika) -> tuple[str, ...]:
    # Bilans otwarcia nie ma numeru w narastaniu, więc jego kolumny narastające i numer zostają puste.
    bo = w.bilans_otwarcia
    return (
        "" if bo else str(w.numer),
        _data(w.data_ujecia),
        _dowod(w),
        w.opis,
        w.konto,
        _kwota(w.wn),
        _kwota(w.ma),
        "" if bo else _kwota(w.wn_narastajaco),
        "" if bo else _kwota(w.ma_narastajaco),
        _storno(w),
    )


def _komorki_zestawienia(w: WierszZestawienia) -> tuple[str, ...]:
    return (
        w.konto,
        w.nazwa,
        _kwota(w.bo_wn),
        _kwota(w.bo_ma),
        _kwota(w.obroty_wn),
        _kwota(w.obroty_ma),
        _kwota(w.narastajaco_wn),
        _kwota(w.narastajaco_ma),
        _kwota(w.saldo_wn),
        _kwota(w.saldo_ma),
    )


def _dowod(w: WierszDziennika) -> str:
    if w.rodzaj_dowodu is None:
        return "brak dowodu"
    return w.numer_dowodu or ""


def _storno(w: WierszDziennika) -> str:
    if w.wystornowany_przez is not None:
        return f"wystornowany przez nr {w.wystornowany_przez.numer} z dnia {_data(w.wystornowany_przez.dzien)}"
    if w.storno_do is not None:
        return f"storno nr {w.storno_do.numer} z dnia {_data(w.storno_do.dzien)}"
    return ""


# --- Postać HTML ---


def _html(k: Kontekst, p: WydrukKsiegi, rok: OkresObrotowy, t: _Tabela) -> str:
    nazwa = _nazwa_ksiegi(p.rodzaj)
    strony = podziel_na_strony(t.wiersze, start_wn=t.start_wn, start_ma=t.start_ma)
    czesci: list[str] = []
    for strona in strony:
        sekcja = [
            '<section class="strona">',
            f'<p class="firma">{html.escape(k.firma.nazwa)}</p>',
            f"<p>{html.escape(nazwa)}, rok obrotowy {html.escape(rok.nazwa)}, okres od {_data(p.okres.od)} "
            f"do {_data(p.okres.do)}</p>",
            f"<p>eLiczydło {__version__}, dzień sporządzenia {_data(k.zegar.dzis())}</p>",
            f"<p>{_znaczniki(strona, len(strony))}</p>",
        ]
        if strona.numer == 1:
            sekcja.extend(f"<p>{html.escape(u)}</p>" for u in t.uwagi)
            if t.otwarcie:
                sekcja.append(f"<h2>Bilans otwarcia</h2>{_tabela_html(t.naglowki, t.otwarcie)}")
        sekcja.append(
            f"<p>Z przeniesienia: Wn {_kwota(strona.z_przeniesienia_wn)}, Ma {_kwota(strona.z_przeniesienia_ma)}</p>"
        )
        sekcja.append(_tabela_html(t.naglowki, strona.wiersze))
        sekcja.append(
            f"<p>Do przeniesienia: Wn {_kwota(strona.do_przeniesienia_wn)}, Ma {_kwota(strona.do_przeniesienia_ma)}</p>"
        )
        sekcja.append("</section>")
        czesci.append("\n".join(sekcja))
    tytul = html.escape(f"{nazwa}, {k.firma.nazwa}")
    return (
        '<!DOCTYPE html>\n<html lang="pl">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{tytul}</title>\n"
        "<style>table{border-collapse:collapse}td,th{border:1px solid #888;padding:2px 4px}"
        ".strona{page-break-after:always}</style>\n"
        "</head>\n<body>\n" + "\n".join(czesci) + "\n</body>\n</html>\n"
    )


def _znaczniki(strona: StronaWydruku, liczba_stron: int) -> str:
    slowa = [f"strona {strona.numer} z {liczba_stron}"]
    if strona.numer == 1:
        slowa.append("pierwsza strona")
    if strona.ostatnia:
        slowa.append("ostatnia strona")
    return ", ".join(slowa)


def _tabela_html(naglowki: tuple[str, ...], wiersze: tuple[tuple[str, ...], ...]) -> str:
    glowa = "".join(f"<th>{html.escape(n)}</th>" for n in naglowki)
    cialo = "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in w) + "</tr>" for w in wiersze)
    return f"<table><thead><tr>{glowa}</tr></thead><tbody>{cialo}</tbody></table>"


# --- Postać CSV ---


def _csv(k: Kontekst, p: WydrukKsiegi, rok: OkresObrotowy, t: _Tabela) -> str:
    # Trzy pierwsze wiersze niosą te same oznaczenia co nagłówek strony w HTML, a CSV nie ma stron.
    bufor = io.StringIO()
    pisarz = csv.writer(bufor, delimiter=";")
    pisarz.writerow(["Firma", k.firma.nazwa])
    pisarz.writerow(["Księga", _nazwa_ksiegi(p.rodzaj), "Rok obrotowy", rok.nazwa])
    pisarz.writerow(
        [
            "Okres",
            f"od {_data(p.okres.od)} do {_data(p.okres.do)}",
            "eLiczydło",
            __version__,
            "Dzień sporządzenia",
            _data(k.zegar.dzis()),
        ]
    )
    for uwaga in t.uwagi:
        pisarz.writerow(["Uwaga", uwaga])
    if t.otwarcie:
        pisarz.writerow(["Bilans otwarcia"])
        pisarz.writerows(t.otwarcie)
    pisarz.writerow(t.naglowki)
    pisarz.writerows(w.komorki for w in t.wiersze)
    return bufor.getvalue()


# --- Wspólne ---


def _nazwa_ksiegi(rodzaj: RodzajKsiegi) -> str:
    match rodzaj:
        case RodzajKsiegi.DZIENNIK:
            return "Dziennik"
        case RodzajKsiegi.KSIEGA_GLOWNA:
            return "Księga główna"
        case RodzajKsiegi.ZESTAWIENIE:
            return "Zestawienie obrotów i sald"
        case RodzajKsiegi.SALDA_POMOCNICZE:
            return "Salda ksiąg pomocniczych"
        case _:
            assert_never(rodzaj)


def _kwota(kwota: Decimal) -> str:
    # Przecinek jak w polskich dokumentach, a bez separatora tysięcy, żeby kwotę dało się przepisać bez zgadywania.
    return f"{kwota:.2f}".replace(".", ",")


def _data(dzien: date) -> str:
    return f"{dzien:%d.%m.%Y}"
