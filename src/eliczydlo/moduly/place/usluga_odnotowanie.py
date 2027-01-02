"""Podgląd i odnotowanie zgłoszenia ZUA, ZZA albo ZWUA w kanale ZUS. Bez zapisu poza złożeniem."""

from __future__ import annotations

from collections.abc import Iterator

from lxml import etree

from eliczydlo.moduly.place import usluga_umowy as usluga
from eliczydlo.moduly.place import usluga_zgloszenia
from eliczydlo.moduly.place.dane_kedu_zgloszenia import PrzygotujZgloszenie
from eliczydlo.moduly.place.dane_odnotowanie import (
    ETYKIETY_POL,
    CofnijOdnotowanie,
    OdnotujZgloszenie,
    PoleTekstu,
    TekstZgloszenia,
)
from eliczydlo.moduly.rdzen import usluga_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import (
    KanalZlozenia,
    NoweZlozenie,
    StatusZlozenia,
    ZrodloZlozenia,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa


def pokaz_zgloszenie(k: Kontekst, p: PrzygotujZgloszenie) -> TekstZgloszenia:
    """Ten sam plik i te same odmowy co przy przygotowaniu, zapisane zwykłym tekstem. Niczego nie zapisuje."""
    plik = usluga_zgloszenia.przygotuj_zgloszenie(k, p)
    # Plik ma nagłówek KEDU przed dokumentem, więc dokument to ostatni element.
    dokument = etree.fromstring(plik)[-1]
    nazwa_dokumentu = etree.QName(dokument).localname
    pola = tuple(
        PoleTekstu(nazwa=ETYKIETY_POL[(nazwa_dokumentu, sciezka)], wartosc=wartosc)
        for sciezka, wartosc in _lisc(dokument, "")
    )
    return TekstZgloszenia(
        tytul=f"Zgłoszenie {p.rodzaj.value} dla umowy nr {p.umowa_id}",
        pola=pola,
        uwagi=("Podgląd niczego nie zapisuje i nie wysyła zgłoszenia.",),
    )


def odnotuj_zgloszenie(k: Kontekst, p: OdnotujZgloszenie) -> int:
    """Zapisuje złożenie w kanale ZUS i zwraca jego numer. Pozycja z listy terminów dostaje `zalatwiono`."""
    u = usluga.umowa(k, p.umowa_id)
    if p.zdarzenie not in (u.okno.od, u.okno.do):
        raise Odmowa(
            "place.zgloszenie_inny_dzien",
            "Ten dzień nie jest początkiem ani końcem umowy.",
            "Popraw dzień.",
            pole="zdarzenie",
        )
    uwagi = f"umowa {p.umowa_id}"
    juz = usluga_zlozenia.zlozenia(k, KanalZlozenia.ZUS, p.rodzaj.value, p.zdarzenie.isoformat())
    if any(z.status is not StatusZlozenia.ODRZUCONE and z.osoba_id == u.osoba_id and z.uwagi == uwagi for z in juz):
        raise Odmowa(
            "place.zgloszenie_juz_odnotowane",
            "To zgłoszenie jest już odnotowane.",
            "Cofnij poprzedni wpis, jeśli jest błędny.",
            pole="rodzaj",
        )
    return usluga_zlozenia.zapisz_zlozenie(
        k,
        NoweZlozenie(
            kanal=KanalZlozenia.ZUS,
            rodzaj=p.rodzaj.value,
            okres=p.zdarzenie.isoformat(),
            zlozono=p.zlozono,
            status=StatusZlozenia.PRZYJETE,
            zrodlo=ZrodloZlozenia.RECZNIE,
            identyfikator=p.numer,
            osoba_id=u.osoba_id,
            uwagi=uwagi,
        ),
    )


def cofnij_odnotowanie(k: Kontekst, p: CofnijOdnotowanie) -> None:
    """Cofa odnotowanie z powodem. Pozycja wraca na listę terminów."""
    if not p.powod.strip():
        raise Odmowa("place.powod_pusty", "Nie podano powodu cofnięcia.", "Wpisz powód.", pole="powod")
    usluga_zlozenia.cofnij_zlozenie(k, p.zlozenie_id, p.powod)


def _lisc(wezel: etree._Element, prefiks: str) -> Iterator[tuple[str, str]]:
    """Ścieżki i wartości liści dokumentu, np. ('V/p1/p1', '0110'). Wartość `true` zamienia się na `tak`."""
    for dziecko in wezel:
        nazwa = etree.QName(dziecko).localname
        sciezka = f"{prefiks}/{nazwa}" if prefiks else nazwa
        if len(dziecko):
            yield from _lisc(dziecko, sciezka)
        else:
            tekst = dziecko.text or ""
            yield sciezka, "tak" if tekst == "true" else tekst
