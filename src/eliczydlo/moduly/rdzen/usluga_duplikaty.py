"""Usługa rozstrzygania duplikatów: pary podobnych dokumentów, odpowiedź użytkownika i skutek w Do załatwienia.

Podobieństwo jest wskazówką, nie wyrokiem. Odpowiedź zapisuje się jako osobny wiersz rozstrzygniecie_duplikatu
i nie rusza wiersza dokumentu. Skutek „duplikat” liczy się z przypięć dokumentów, a nie z zapisu.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from datetime import date
from itertools import combinations

from eliczydlo.moduly.rdzen import baza_duplikaty, usluga_dokument_szukaj, usluga_dokumenty
from eliczydlo.moduly.rdzen.dane_dokumenty import CzescDokumentow, Dokument, PokazDokumenty
from eliczydlo.moduly.rdzen.dane_duplikaty import (
    CofnijRozstrzygniecie,
    ListaPar,
    ListaRozstrzygnietych,
    nazwa_dokumentu,
    ParaDokumentow,
    PodgladPary,
    PokazPary,
    PokazRozstrzygniete,
    PowodPary,
    Rozstrzygniecie,
    RozstrzygnietaPara,
    RozstrzygnijPare,
    WierszRozstrzygniecia,
    WynikPary,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja, wymagaj_aktywnej

KODY_ODMOW: tuple[str, ...] = (
    "rdzen.duplikat_ten_sam",
    "rdzen.dokumentu_nie_ma",
    "rdzen.duplikat_rozstrzygniety",
    "rdzen.rozstrzygniecia_nie_ma",
    "rdzen.powod_pusty",
)

# Id pary składa się z numeru młodszego i starszego, więc dwa różne numery nigdy nie dają tego samego id.
_MNOZNIK_ID = 10**9

_UWAGA_PODOBIENSTWA = "Podobieństwo jest wskazówką, nie wyrokiem: ten sam numer mogą mieć faktura i jej korekta."
_UWAGA_DWA_RAZY = "Ten sam zakup jest wpisany dwa razy. Wystornuj wpis {numer}."


def _numer_klucz(numer: str | None) -> str | None:
    # Spacje i wielkość liter nie zmieniają numeru, a pusty napis to brak numeru.
    if numer is None:
        return None
    return "".join(numer.split()).casefold() or None


def _nip_klucz(nip: str | None) -> str | None:
    # Kreski, spacje i prefiks PL nie zmieniają NIP-u.
    if nip is None:
        return None
    cyfry = "".join(znak for znak in nip if not znak.isspace() and znak != "-")
    if cyfry[:2].upper() == "PL":
        cyfry = cyfry[2:]
    return cyfry or None


def _tekst_klucz(tekst: str | None) -> str | None:
    if tekst is None:
        return None
    return tekst.strip() or None


def _klucz_ksef(dokument: Dokument) -> Hashable | None:
    return _tekst_klucz(dokument.nr_ksef)


def _klucz_numer_nip(dokument: Dokument) -> Hashable | None:
    numer = _numer_klucz(dokument.numer_dokumentu)
    nip = _nip_klucz(dokument.kontrahent_nip)
    if numer is None or nip is None:
        return None
    return numer, nip


def _klucz_numer_kwota(dokument: Dokument) -> Hashable | None:
    numer = _numer_klucz(dokument.numer_dokumentu)
    if numer is None or dokument.kwota_brutto is None:
        return None
    return numer, dokument.kwota_brutto


def _klucz_kontrahent_kwota_data(dokument: Dokument) -> Hashable | None:
    nip = _nip_klucz(dokument.kontrahent_nip)
    if nip is None or dokument.kwota_brutto is None or dokument.data_dokumentu is None:
        return None
    return nip, dokument.kwota_brutto, dokument.data_dokumentu


def _zawsze(_a: Dokument, _b: Dokument) -> bool:
    return True


def _brak_nip_w_jednym(a: Dokument, b: Dokument) -> bool:
    # Ten sam numer i kwota z dwoma różnymi NIP-ami to dwa różne kontrahenty, więc para wymaga braku NIP-u w jednym.
    return _nip_klucz(a.kontrahent_nip) is None or _nip_klucz(b.kontrahent_nip) is None


# Kolejność tej krotki to kolejność sprawdzania z `PowodPary`.
_WARUNKI: tuple[
    tuple[PowodPary, Callable[[Dokument], Hashable | None], Callable[[Dokument, Dokument], bool]],
    ...,
] = (
    (PowodPary.NUMER_KSEF, _klucz_ksef, _zawsze),
    (PowodPary.NUMER_I_KONTRAHENT, _klucz_numer_nip, _zawsze),
    (PowodPary.NUMER_I_KWOTA, _klucz_numer_kwota, _brak_nip_w_jednym),
    (PowodPary.KONTRAHENT_KWOTA_I_DATA, _klucz_kontrahent_kwota_data, _zawsze),
)

# Pola porównania z nazwami z opisu. Pole puste w obu dokumentach nie jest ani zgodne, ani różne.
_POLA: tuple[tuple[str, Callable[[Dokument], object]], ...] = (
    ("rodzaj", lambda d: d.rodzaj.value),
    ("numer", lambda d: _numer_klucz(d.numer_dokumentu)),
    ("numer KSeF", lambda d: _tekst_klucz(d.nr_ksef)),
    ("kontrahent", lambda d: _nip_klucz(d.kontrahent_nip)),
    ("data", lambda d: d.data_dokumentu),
    ("kwota", lambda d: d.kwota_brutto),
    ("źródło", lambda d: d.zrodlo.value),
)


def _czynne(k: Kontekst) -> tuple[Dokument, ...]:
    # Trzy części listy dają wszystkie czynne dokumenty, bo każdy jest w dokładnie jednej z nich.
    dokumenty: list[Dokument] = []
    for czesc in CzescDokumentow:
        dokumenty.extend(usluga_dokumenty.dokumenty(k, PokazDokumenty(czesc)).wiersze)
    return tuple(sorted(dokumenty, key=lambda d: d.id))


def _mapa_czynnych(k: Kontekst) -> dict[int, Dokument]:
    return {dokument.id: dokument for dokument in _czynne(k)}


def _powody(dokumenty: tuple[Dokument, ...]) -> dict[tuple[int, int], PowodPary]:
    """Powód każdej pary podobnych dokumentów. Klucz to (starszy, młodszy) po id, bo lista jest posortowana po id."""
    wynik: dict[tuple[int, int], PowodPary] = {}
    for powod, klucz, pasuje in _WARUNKI:
        grupy: dict[Hashable, list[Dokument]] = {}
        for dokument in dokumenty:
            wartosc = klucz(dokument)
            if wartosc is not None:
                grupy.setdefault(wartosc, []).append(dokument)
        for grupa in grupy.values():
            for a, b in combinations(grupa, 2):
                # Pierwszy powód wygrywa, więc para już znaleziona przez wcześniejszy warunek zostaje.
                if (a.id, b.id) not in wynik and pasuje(a, b):
                    wynik[(a.id, b.id)] = powod
    return wynik


def _porownanie(a: Dokument, b: Dokument) -> tuple[tuple[str, ...], tuple[str, ...]]:
    zgodne: list[str] = []
    rozne: list[str] = []
    for nazwa, wartosc in _POLA:
        x = wartosc(a)
        y = wartosc(b)
        if x is None and y is None:
            continue
        if x is not None and x == y:
            zgodne.append(nazwa)
        else:
            rozne.append(nazwa)
    return tuple(zgodne), tuple(rozne)


def rozne_pola(a: Dokument, b: Dokument) -> tuple[str, ...]:
    return _porownanie(a, b)[1]


def _w_okresie(okres: Okres | None, a: Dokument, b: Dokument) -> bool:
    # Para wchodzi, gdy choć jeden dokument ma datę w okresie, albo gdy któregoś daty brak.
    if okres is None:
        return True
    daty: tuple[date | None, ...] = (a.data_dokumentu, b.data_dokumentu)
    return any(data is None or okres.od <= data <= okres.do for data in daty)


def _para(a: Dokument, b: Dokument, powod: PowodPary) -> ParaDokumentow:
    zgodne, rozne = _porownanie(a, b)
    return ParaDokumentow(
        id=b.id * _MNOZNIK_ID + a.id,
        a=a,
        b=b,
        powod=powod,
        zgodne=zgodne,
        rozne=rozne,
    )


def _rozklad(starszy: Dokument, mlodszy: Dokument) -> tuple[int | None, int | None]:
    """Który dokument zostaje w Do załatwienia i który znika przy odpowiedzi „duplikat”: (zostaje, znika).

    Przypięty dokument zostaje. Gdy przypięte są oba, nic nie znika, a księgę trzeba poprawić stornem.
    """
    starszy_przypiety = starszy.wiersz_id is not None
    mlodszy_przypiety = mlodszy.wiersz_id is not None
    if starszy_przypiety and mlodszy_przypiety:
        return None, None
    if mlodszy_przypiety:
        return mlodszy.id, starszy.id
    return starszy.id, mlodszy.id


def _numer_wpisu(k: Kontekst, dokument: Dokument) -> str:
    wpis = None
    if dokument.cel is not None and dokument.wiersz_id is not None:
        wpis = usluga_dokument_szukaj.wpis_dokumentu(k, dokument.cel, dokument.wiersz_id)
    if wpis is None:
        return nazwa_dokumentu(dokument)
    return wpis.numer or wpis.opis


def skutek_pary(k: Kontekst, a: Dokument, b: Dokument) -> PodgladPary:
    """Skutek odpowiedzi „duplikat” dla pary w dowolnej kolejności."""
    starszy, mlodszy = sorted((a, b), key=lambda d: d.id)
    zostaje, _znika = _rozklad(starszy, mlodszy)
    if starszy.wiersz_id is not None and mlodszy.wiersz_id is not None:
        numer = _numer_wpisu(k, mlodszy)
        return PodgladPary(
            skutki=(
                "Żaden dokument nie znika z Do załatwienia.",
                _UWAGA_DWA_RAZY.format(numer=numer),
            ),
            a=starszy,
            b=mlodszy,
            zostaje_id=None,
            do_stornowania=numer,
        )
    if starszy.wiersz_id is not None or mlodszy.wiersz_id is not None:
        skutki = ("Zostaje dokument przypięty do wpisu.", "Drugi dokument znika z Do załatwienia.")
    else:
        skutki = ("Zostaje starszy dokument.", "Młodszy dokument znika z Do załatwienia.")
    return PodgladPary(skutki=skutki, a=starszy, b=mlodszy, zostaje_id=zostaje, do_stornowania=None)


def pary_duplikatow(k: Kontekst, p: PokazPary) -> ListaPar:
    dokumenty = _czynne(k)
    mapa = {dokument.id: dokument for dokument in dokumenty}
    rozstrzygniete = {(w.dokument_a_id, w.dokument_b_id) for w in baza_duplikaty.czynne(k.conn)}
    wiersze = [
        _para(mapa[a_id], mapa[b_id], powod)
        for (a_id, b_id), powod in _powody(dokumenty).items()
        if (a_id, b_id) not in rozstrzygniete and _w_okresie(p.okres, mapa[a_id], mapa[b_id])
    ]
    wiersze.sort(key=lambda para: para.id)
    return ListaPar(wiersze=tuple(wiersze), uwagi=(_UWAGA_PODOBIENSTWA,) if wiersze else ())


def nierozstrzygniete_pary(k: Kontekst, okres: Okres) -> int:
    """Ile par czeka na odpowiedź w okresie. Kontrola przed zamknięciem miesiąca liczy te pary."""
    return len(pary_duplikatow(k, PokazPary(okres)).wiersze)


def ukryte(k: Kontekst) -> frozenset[int]:
    """Numery dokumentów, które odpowiedź „duplikat” odjęła z Do załatwienia."""
    mapa = _mapa_czynnych(k)
    wynik: set[int] = set()
    for odpowiedz in baza_duplikaty.czynne(k.conn):
        if odpowiedz.rozstrzygniecie is not Rozstrzygniecie.DUPLIKAT:
            continue
        a = mapa.get(odpowiedz.dokument_a_id)
        b = mapa.get(odpowiedz.dokument_b_id)
        if a is None or b is None:
            continue
        _zostaje, znika = _rozklad(a, b)
        if znika is not None:
            wynik.add(znika)
    return frozenset(wynik)


def powod_ukrycia(k: Kontekst, dokument_id: int) -> str | None:
    """Zdanie dla blokady „Przypnij”, gdy dokument znika z Do załatwienia. `None` znaczy, że nie znika."""
    if dokument_id not in ukryte(k):
        return None
    return "To duplikat innego dokumentu. Najpierw cofnij odpowiedź „duplikat” przy tej parze."


def _nie_ma(pole: str) -> Odmowa:
    return Odmowa(
        kod="rdzen.dokumentu_nie_ma",
        komunikat="Nie ma czynnego dokumentu o tym numerze.",
        co_dalej="Wybierz go z listy.",
        pole=pole,
    )


def _sprawdz_pare(k: Kontekst, dokument_a_id: int, dokument_b_id: int) -> tuple[Dokument, Dokument]:
    """Dwa różne czynne dokumenty bez rozstrzygnięcia. Zwraca (starszy, młodszy)."""
    if dokument_a_id == dokument_b_id:
        raise Odmowa(
            kod="rdzen.duplikat_ten_sam",
            komunikat="To ten sam dokument.",
            co_dalej="Wybierz dwa różne dokumenty.",
            pole="dokument_b_id",
        )
    mapa = _mapa_czynnych(k)
    a = mapa.get(dokument_a_id)
    if a is None:
        raise _nie_ma("dokument_a_id")
    b = mapa.get(dokument_b_id)
    if b is None:
        raise _nie_ma("dokument_b_id")
    starszy, mlodszy = sorted((a, b), key=lambda d: d.id)
    if baza_duplikaty.czynne_dla_pary(k.conn, starszy.id, mlodszy.id) is not None:
        raise Odmowa(
            kod="rdzen.duplikat_rozstrzygniety",
            komunikat="Ta para jest już rozstrzygnięta.",
            co_dalej="Najpierw cofnij poprzednią odpowiedź.",
            pole="dokument_a_id",
        )
    return starszy, mlodszy


def podglad_rozstrzygnij(k: Kontekst, p: RozstrzygnijPare) -> PodgladPary:
    starszy, mlodszy = _sprawdz_pare(k, p.dokument_a_id, p.dokument_b_id)
    if p.rozstrzygniecie is Rozstrzygniecie.NIE_DUPLIKAT:
        return PodgladPary(
            skutki=("Para znika z listy duplikatów.", "Oba dokumenty zostają w Do załatwienia."),
            a=starszy,
            b=mlodszy,
            zostaje_id=None,
            do_stornowania=None,
        )
    return skutek_pary(k, starszy, mlodszy)


def rozstrzygnij(k: Kontekst, p: RozstrzygnijPare) -> WynikPary:
    with transakcja(k.conn):
        return _rozstrzygnij(k, p)


def rozstrzygnij_pare_w_transakcji(k: Kontekst, p: RozstrzygnijPare) -> int:
    """Zapisuje odpowiedź w transakcji wołającego i zwraca jej numer."""
    wymagaj_aktywnej(k.conn, "rdzen.duplikat_rozstrzygnij")
    return _rozstrzygnij(k, p).id


def _rozstrzygnij(k: Kontekst, p: RozstrzygnijPare) -> WynikPary:
    starszy, mlodszy = _sprawdz_pare(k, p.dokument_a_id, p.dokument_b_id)
    teraz = k.zegar.teraz()
    rozstrzygniecie_id = baza_duplikaty.wstaw(k.conn, teraz, starszy.id, mlodszy.id, p.rozstrzygniecie)
    dziennik.zapisz(
        k,
        "rdzen.duplikat_rozstrzygnij",
        "rozstrzygniecie_duplikatu",
        rozstrzygniecie_id,
        None,
        WierszRozstrzygniecia(
            id=rozstrzygniecie_id,
            dokument_a_id=starszy.id,
            dokument_b_id=mlodszy.id,
            rozstrzygniecie=p.rozstrzygniecie,
            utworzono=teraz,
        ),
    )
    uwagi: tuple[str, ...] = ()
    if (
        p.rozstrzygniecie is Rozstrzygniecie.DUPLIKAT
        and starszy.wiersz_id is not None
        and mlodszy.wiersz_id is not None
    ):
        uwagi = (_UWAGA_DWA_RAZY.format(numer=_numer_wpisu(k, mlodszy)),)
    return WynikPary(id=rozstrzygniecie_id, uwagi=uwagi)


def cofnij_rozstrzygniecie(k: Kontekst, p: CofnijRozstrzygniecie) -> None:
    with transakcja(k.conn):
        wymagaj_aktywnej(k.conn, "rdzen.duplikat_cofnij")
        if not p.powod.strip():
            raise Odmowa(
                kod="rdzen.powod_pusty",
                komunikat="Wpisz powód.",
                co_dalej="Uzupełnij pole.",
                pole="powod",
            )
        przed = baza_duplikaty.czynne_po_id(k.conn, p.rozstrzygniecie_id)
        if przed is None:
            raise Odmowa(
                kod="rdzen.rozstrzygniecia_nie_ma",
                komunikat="Nie ma czynnej odpowiedzi o tym numerze.",
                co_dalej="Wybierz ją z listy.",
                pole="rozstrzygniecie_id",
            )
        baza_duplikaty.cofnij(k.conn, p.rozstrzygniecie_id, p.powod, k.zegar.teraz())
        dziennik.zapisz(
            k,
            "rdzen.duplikat_cofnij",
            "rozstrzygniecie_duplikatu",
            p.rozstrzygniecie_id,
            przed,
            None,
            powod=p.powod,
        )


def rozstrzygniete(k: Kontekst, _p: PokazRozstrzygniete) -> ListaRozstrzygnietych:
    mapa = _mapa_czynnych(k)
    wiersze: list[RozstrzygnietaPara] = []
    for odpowiedz in baza_duplikaty.czynne(k.conn):
        a = mapa.get(odpowiedz.dokument_a_id)
        b = mapa.get(odpowiedz.dokument_b_id)
        # Para, której dokument wycofano, nie ma czynnego dokumentu do pokazania, więc na liście jej nie ma.
        if a is None or b is None:
            continue
        wiersze.append(
            RozstrzygnietaPara(
                id=odpowiedz.id,
                a=a,
                b=b,
                rozstrzygniecie=odpowiedz.rozstrzygniecie,
                kiedy=odpowiedz.utworzono,
            )
        )
    return ListaRozstrzygnietych(wiersze=tuple(wiersze), uwagi=())
