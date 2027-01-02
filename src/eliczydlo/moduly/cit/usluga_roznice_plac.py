"""Różnice od płac i składek CIT: NKUP za składki, wynagrodzenia i PPK oraz ich części w dniu kosztu podatkowego.

Dzień kosztu liczy `place.koszt_plac`. Tu tylko dopasowuje się wiersze do czynnych różnic. Zapis idzie przez
`usluga_roznice`, a SQL zostaje w `baza_roznice`. Płac ani wpłat ta usługa nie zmienia.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import assert_never

from eliczydlo.moduly.cit import baza_roznice, usluga_roznice
from eliczydlo.moduly.cit.dane_roznice import (
    CharakterRoznicy,
    CofnijRoznice,
    DodajRoznice,
    KategoriaNkup,
    RodzajRoznicy,
    ZrodloPrzychodow,
)
from eliczydlo.moduly.cit.dane_roznice_plac import (
    PodgladRoznicPlac,
    PodzialSkladek,
    PropozycjaRoznicPlac,
    WierszPlac,
    WynikRoznicPlac,
)
from eliczydlo.moduly.cit.usluga_rok import rok_podatkowy
from eliczydlo.moduly.place.dane_koszt_plac import DaneKosztuPlac, RodzajKosztuPlac
from eliczydlo.moduly.place.dane_lista import PozycjaZatwierdzona
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.place.usluga_koszt_plac import koszt_plac
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import KwotaWpisana, RodzajWplaty
from eliczydlo.moduly.zus.dane_terminy import Platnik
from eliczydlo.moduly.zus.usluga_terminy import termin_skladek
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = (
    "cit.skladki_przed_terminem",
    "cit.skladki_brak_listy",
    "cit.skladki_bez_kwoty",
    "cit.skladki_podzial",
)

# Rodzaj kwoty wpisanej, w którym zapisuje się odpowiedź o podziale wpłat na grupy.
RODZAJ_PODZIALU = "cit.skladki_podzial"

# Kody, przy których miesiąc nie daje się policzyć. Lista różnic pokazuje go do sprawdzenia, zamiast przerywać cały rok.
_KODY_NIEOBLICZALNE = frozenset({"cit.skladki_bez_kwoty", "place.koszt_plac_cit_dawny"})

_KLUCZ_DZIEN = "dzien_kosztu"
_KLUCZ_POZA = "poza_kosztami"
_TERMIN_PPK = "place.termin_wplaty_ppk"
_ZRODLO = ZrodloPrzychodow.INNE
_KATEGORIA = KategoriaNkup.WYNAGRODZENIA_I_SKLADKI
_ZRODLO_KWOTY = "cit.roznice_plac"
_POWOD_COFNIECIA = "Różnica nie zgadza się z listą płac."
_POWOD_PODZIALU = "Podział składek zmieniono."
_UWAGA_PODZIAL = "Podaj podział składek i zapisz różnice jeszcze raz."
_UWAGA_PPK_TERMIN = "Termin wpłaty PPK jeszcze nie minął."
_UWAGA_PPK_BRAK_KWOTY = "Starsza lista nie ma kwoty PPK. Różnicę od PPK wpisz ręcznie."

# Grupa składek to miesiąc należności i to, czy umowa jest o pracę. Klucz wiersza: DRA, pozycja, PPK i dzień ujęcia w księgach.
type _Grupa = tuple[Okres, bool]
type _Klucz = tuple[Okres | None, int | None, bool, date]
# Jedna część: dzień kosztu, kwota i rok ujęcia w księgach, gdy był w wcześniejszym roku podatkowym.
type _Czesc = tuple[date, Decimal, int | None]


@dataclass(frozen=True, slots=True)
class _Przydzial:
    # Kawałki wpłat przypisane do grup i nie zapłacone reszty grup. Gdy podziału brak, oba są puste.
    kawalki: tuple[tuple[_Grupa, date, Decimal], ...]
    niezaplacone: tuple[tuple[_Grupa, Decimal], ...]
    w_terminie: Decimal
    potrzebny_podzial: bool


@dataclass(frozen=True, slots=True)
class _Plan:
    wiersze: tuple[WierszPlac, ...]
    nalezne: Decimal
    wplacono_w_terminie: Decimal
    uwagi: tuple[str, ...]
    potrzebny_podzial: bool


@dataclass(frozen=True, slots=True)
class _Jednostka:
    # Jeden czynny NKUP z jego częściami. Opis nie bierze udziału w porównaniu, bo zmiana tekstu nie zmienia kwoty.
    okres_dra: Okres | None
    pozycja_placy_id: int | None
    ppk: bool
    dzien_ksiag: date
    kwota: Decimal
    czesci: tuple[_Czesc, ...]
    opis: str = field(compare=False)


@dataclass(frozen=True, slots=True)
class _Czynna:
    id: int
    jednostka: _Jednostka
    czesci_id: tuple[int, ...]


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole)


def _odmowa_podzialu() -> Odmowa:
    return _odmowa(
        "cit.skladki_podzial",
        "Składki zapłacono w części i nie wiadomo, za kogo.",
        "Podaj, ile zapłacono w terminie za każdą grupę.",
        "podzial",
    )


def _stosuje_sie(k: Kontekst, miesiac: Okres) -> bool:
    # Płace są kosztem podatkowym tylko w spółce z o.o. na CIT. Przy ryczałcie i estońskim CIT usługa nic nie wpisuje.
    cechy = k.firma.na_dzien(miesiac.do)
    return cechy.forma is Forma.SPOLKA_ZOO and cechy.opodatkowanie is Opodatkowanie.CIT


def _pozycje(k: Kontekst, miesiac: Okres) -> tuple[PozycjaZatwierdzona, ...]:
    # Import w funkcji: `place` importuje ten plik, więc import na górze zamknąłby pętlę.
    from eliczydlo.moduly.place.usluga import pozycje_zatwierdzone

    return pozycje_zatwierdzone(k, miesiac)


def _rodzaj(p: PozycjaZatwierdzona) -> RodzajUmowy:
    if p.rodzaj_umowy is None:
        raise ValueError(f"Pozycja {p.pozycja_id} nie ma rodzaju umowy. To błąd danych listy.")
    return p.rodzaj_umowy


def _termin_wyplaty(k: Kontekst, miesiac: Okres) -> date:
    # Termin liczy `place` z KP art. 85 tak samo jak przy zapisie listy. Import w funkcji jak przy `_pozycje`.
    from eliczydlo.moduly.place.usluga import termin_wyplaty_dzien

    return termin_wyplaty_dzien(k, miesiac)


def _skladki_pozycji(p: PozycjaZatwierdzona) -> Decimal:
    czesci = (p.emerytalna_platnik, p.rentowa_platnik, p.wypadkowa, p.fp_fs, p.fgsp, p.fep)
    if any(czesc is None for czesc in czesci):
        raise _odmowa(
            "cit.skladki_bez_kwoty",
            "Starsza lista płac nie ma kwoty składek.",
            "Skoryguj tę listę i uzupełnij składki.",
            "miesiac",
        )
    return sum((czesc for czesc in czesci if czesc is not None), Decimal(0))


def _rodzaj_wynagrodzenia(rodzaj: RodzajUmowy) -> RodzajKosztuPlac:
    match rodzaj:
        case RodzajUmowy.UMOWA_O_PRACE:
            return RodzajKosztuPlac.NALEZNOSC_PRACOWNIKA
        case RodzajUmowy.UMOWA_ZLECENIA | RodzajUmowy.UMOWA_O_DZIELO:
            return RodzajKosztuPlac.ZLECENIE
        case RodzajUmowy.POWOLANIE:
            return RodzajKosztuPlac.WYNAGRODZENIE_ZARZADU
        case _ as nieznana:
            assert_never(nieznana)


def _sprawdz_przed_zapisem(k: Kontekst, miesiac: Okres, pozycje: tuple[PozycjaZatwierdzona, ...]) -> None:
    if k.zegar.dzis() <= termin_skladek(k, miesiac, Platnik.FIRMA).dzien:
        raise _odmowa(
            "cit.skladki_przed_terminem",
            "Termin zapłaty składek jeszcze nie minął.",
            "Wróć po terminie.",
            "miesiac",
        )
    if not pozycje:
        raise _odmowa(
            "cit.skladki_brak_listy",
            "Za ten miesiąc nie ma zatwierdzonej listy płac.",
            "Wybierz inny miesiąc.",
            "miesiac",
        )


def _grupy(pozycje: tuple[PozycjaZatwierdzona, ...]) -> dict[_Grupa, Decimal]:
    grupy: dict[_Grupa, Decimal] = {}
    for p in pozycje:
        kwota = _skladki_pozycji(p)
        if kwota == 0:
            continue
        grupa: _Grupa = (p.miesiac_naleznosci, _rodzaj(p) is RodzajUmowy.UMOWA_O_PRACE)
        grupy[grupa] = grupy.get(grupa, Decimal(0)) + kwota
    # Kolejność z opisu kroku: miesiąc należności, a w nim umowa o pracę pierwsza.
    return dict(sorted(grupy.items(), key=lambda para: (para[0][0].od, not para[0][1])))


def _wplacone(k: Kontekst, miesiac: Okres) -> dict[date, Decimal]:
    okres = f"{miesiac.od:%Y-%m}"
    suma: dict[date, Decimal] = {}
    # Storno ma kwotę ujemną i datę oryginału, więc suma po dniu daje wpłaty już po cofnięciach.
    for wplata in usluga_zapisy.wplaty(k, RodzajWplaty.ZUS_PLATNIKA.value, miesiac.od.year):
        if wplata.okres == okres:
            suma[wplata.data] = suma.get(wplata.data, Decimal(0)) + wplata.kwota
    return suma


def _cel_wplat(
    grupy: dict[_Grupa, Decimal], w_terminie: Decimal, podzial: tuple[PodzialSkladek, ...]
) -> dict[_Grupa, Decimal] | None:
    """Ile z wpłaty w terminie przypada na każdą grupę. None, gdy trzeba podziału, a podziału brak albo jest zły."""
    naleznosc = sum(grupy.values(), Decimal(0))
    if w_terminie == 0:
        return {}
    if w_terminie >= naleznosc:
        return dict(grupy)
    if len(grupy) == 1:
        return {next(iter(grupy)): w_terminie}
    cel: dict[_Grupa, Decimal] = {}
    for czesc in podzial:
        grupa: _Grupa = (czesc.miesiac_naleznosci, czesc.umowa_o_prace)
        if grupa in cel:
            return None
        cel[grupa] = czesc.oplacone_w_terminie
    if set(cel) != set(grupy):
        return None
    if any(kwota < 0 or kwota > grupy[grupa] for grupa, kwota in cel.items()):
        return None
    if sum(cel.values(), Decimal(0)) != w_terminie:
        return None
    return cel


def _przydziel(
    grupy: dict[_Grupa, Decimal],
    wplacone: dict[date, Decimal],
    termin: date,
    podzial: tuple[PodzialSkladek, ...],
) -> _Przydzial:
    w_terminie = sum((kwota for dzien, kwota in wplacone.items() if dzien <= termin), Decimal(0))
    cel = _cel_wplat(grupy, w_terminie, podzial)
    if cel is None:
        return _Przydzial((), (), w_terminie, True)
    # Wpłaty w terminie wypełniają cel po kolei, a późniejsze zapełniają resztę grup po kolei.
    do_zaplaty = {grupa: kwota - cel.get(grupa, Decimal(0)) for grupa, kwota in grupy.items()}
    wolne_w_terminie = dict(cel)
    kawalki: list[tuple[_Grupa, date, Decimal]] = []
    for dzien, kwota in sorted(wplacone.items()):
        if kwota <= 0:
            continue
        kolejka = wolne_w_terminie if dzien <= termin else do_zaplaty
        zostalo = kwota
        for grupa in grupy:
            wolne = kolejka.get(grupa, Decimal(0))
            if zostalo == 0 or wolne <= 0:
                continue
            wziete = min(zostalo, wolne)
            kolejka[grupa] = wolne - wziete
            kawalki.append((grupa, dzien, wziete))
            zostalo -= wziete
    niezaplacone = tuple((grupa, kwota) for grupa, kwota in do_zaplaty.items() if kwota > 0)
    return _Przydzial(tuple(kawalki), niezaplacone, w_terminie, False)


def _dzien_kosztu(o: Obliczenie) -> date | None:
    # Niezapłacona kwota nie ma dnia kosztu, bo `koszt_plac` wtedy go nie ustala.
    if o.kwota(_KLUCZ_POZA).wartosc != 0:
        return None
    wartosc = o.ustalenie(_KLUCZ_DZIEN).wartosc
    if not isinstance(wartosc, date):
        raise ValueError("Dzień kosztu bez daty to błąd programu.")
    return wartosc


def _wymaga_wiersza(kosztu: date | None, naleznosci: Okres) -> bool:
    # Bez dnia kosztu albo z dniem poza miesiącem należności kwota różni się od ksiąg.
    return kosztu is None or not naleznosci.od <= kosztu <= naleznosci.do


def _opis_skladek(naleznosci: Okres) -> str:
    return f"Składki płatnika za {naleznosci.od:%m.%Y}"


def _wiersze_skladek(k: Kontekst, miesiac: Okres, przydzial: _Przydzial, termin: date) -> list[WierszPlac]:
    wiersze: list[WierszPlac] = []
    for (naleznosci, umowa), dzien, kwota in przydzial.kawalki:
        if umowa:
            dane = DaneKosztuPlac(RodzajKosztuPlac.SKLADKI_PLATNIKA_PRACOWNIK, kwota, termin, dzien, None)
        else:
            # Składki od zlecenia nie mają terminu, więc koszt przypada na dzień zapłaty.
            dane = DaneKosztuPlac(RodzajKosztuPlac.SKLADKI_PLATNIKA_ZLECENIE, kwota, None, dzien, None)
        kosztu = _dzien_kosztu(koszt_plac(k, dane, naleznosci))
        if _wymaga_wiersza(kosztu, naleznosci):
            wiersze.append(WierszPlac(_opis_skladek(naleznosci), naleznosci.do, kosztu, kwota, miesiac, None, False))
    for (naleznosci, _umowa), kwota in przydzial.niezaplacone:
        wiersze.append(WierszPlac(_opis_skladek(naleznosci), naleznosci.do, None, kwota, miesiac, None, False))
    return wiersze


def _wiersze_wynagrodzen(k: Kontekst, miesiac: Okres, pozycje: tuple[PozycjaZatwierdzona, ...]) -> list[WierszPlac]:
    wiersze: list[WierszPlac] = []
    for p in pozycje:
        # Wiersz świadczenia w liście zawsze niesie kwotę (kwota_gr NOT NULL), więc `natura` None znaczy brak wiersza i zero.
        kwota = p.brutto + (p.natura or Decimal(0))
        if kwota <= 0:
            continue
        rodzaj = _rodzaj_wynagrodzenia(_rodzaj(p))
        dzien_ksiag = p.miesiac_naleznosci.do
        if rodzaj is RodzajKosztuPlac.NALEZNOSC_PRACOWNIKA:
            termin = _termin_wyplaty(k, p.miesiac_naleznosci)
            dane = DaneKosztuPlac(rodzaj, kwota, termin, p.data_wyplaty, dzien_ksiag)
        else:
            dane = DaneKosztuPlac(rodzaj, kwota, None, p.data_wyplaty, dzien_ksiag)
        kosztu = _dzien_kosztu(koszt_plac(k, dane, p.miesiac_naleznosci))
        if _wymaga_wiersza(kosztu, p.miesiac_naleznosci):
            opis = f"Wynagrodzenie, pozycja {p.pozycja_id}"
            wiersze.append(WierszPlac(opis, dzien_ksiag, kosztu, kwota, miesiac, p.pozycja_id, False))
    return wiersze


def _wiersze_ppk(
    k: Kontekst, miesiac: Okres, pozycje: tuple[PozycjaZatwierdzona, ...], uwagi: list[str]
) -> list[WierszPlac]:
    dzis = k.zegar.dzis()
    wiersze: list[WierszPlac] = []
    for p in pozycje:
        # Lista przeniesiona ze starego programu nie ma kwoty PPK. Brak to nie zero, więc nie liczy się różnicy.
        if p.ppk_pracodawca is None:
            uwagi.append(_UWAGA_PPK_BRAK_KWOTY)
            continue
        if p.ppk_pracodawca <= 0:
            continue
        termin = k.przepisy.termin(_TERMIN_PPK, p.data_wyplaty).dzien
        # Bez przekazania PPK nie wiadomo jeszcze, czy wpłata pójdzie w terminie, więc wiersz czeka na termin.
        if p.data_przekazania_ppk is None and dzis <= termin:
            uwagi.append(_UWAGA_PPK_TERMIN)
            continue
        dane = DaneKosztuPlac(RodzajKosztuPlac.PPK, p.ppk_pracodawca, termin, p.data_przekazania_ppk, None)
        kosztu = _dzien_kosztu(koszt_plac(k, dane, p.miesiac_naleznosci))
        if _wymaga_wiersza(kosztu, p.miesiac_naleznosci):
            opis = f"PPK pracodawcy, pozycja {p.pozycja_id}"
            wiersze.append(WierszPlac(opis, p.miesiac_naleznosci.do, kosztu, p.ppk_pracodawca, miesiac, p.pozycja_id, True))
    return wiersze


def _wyznacz(
    k: Kontekst,
    miesiac: Okres,
    pozycje: tuple[PozycjaZatwierdzona, ...],
    podzial: tuple[PodzialSkladek, ...],
) -> _Plan:
    termin = termin_skladek(k, miesiac, Platnik.FIRMA).dzien
    grupy = _grupy(pozycje)
    przydzial = _przydziel(grupy, _wplacone(k, miesiac), termin, podzial)
    uwagi: list[str] = []
    wiersze: list[WierszPlac] = []
    if przydzial.potrzebny_podzial:
        # Bez podziału nie wiadomo, które części składek są różnicą, więc składki miesiąca nie wchodzą do wierszy.
        uwagi.append(_UWAGA_PODZIAL)
    else:
        wiersze.extend(_wiersze_skladek(k, miesiac, przydzial, termin))
    wiersze.extend(_wiersze_wynagrodzen(k, miesiac, pozycje))
    wiersze.extend(_wiersze_ppk(k, miesiac, pozycje, uwagi))
    return _Plan(
        wiersze=tuple(wiersze),
        nalezne=sum(grupy.values(), Decimal(0)),
        wplacono_w_terminie=przydzial.w_terminie,
        uwagi=tuple(dict.fromkeys(uwagi)),
        potrzebny_podzial=przydzial.potrzebny_podzial,
    )


def _porzadek(czesc: _Czesc) -> tuple[date, Decimal, int]:
    # Sortowanie tylko ustala kolejność, więc brak roku ujęcia idzie jako zero.
    return (czesc[0], czesc[1], czesc[2] if czesc[2] is not None else 0)


def _rok_ksiag(k: Kontekst, dzien_ksiag: date, dzien_kosztu: date) -> int | None:
    # Rok ujęcia w księgach podaje się tylko wtedy, gdy ujęcie było w wcześniejszym roku podatkowym niż koszt.
    if rok_podatkowy(k, dzien_ksiag).od.year < rok_podatkowy(k, dzien_kosztu).od.year:
        return dzien_ksiag.year
    return None


def _oczekiwane(k: Kontekst, wiersze: tuple[WierszPlac, ...]) -> dict[_Klucz, _Jednostka]:
    grupy: dict[_Klucz, list[WierszPlac]] = {}
    for w in wiersze:
        grupy.setdefault((w.okres_dra, w.pozycja_placy_id, w.ppk, w.dzien_ksiag), []).append(w)
    jednostki: dict[_Klucz, _Jednostka] = {}
    for klucz, ws in grupy.items():
        czesci: list[_Czesc] = []
        for w in ws:
            if w.dzien_kosztu is not None:
                czesci.append((w.dzien_kosztu, w.kwota, _rok_ksiag(k, w.dzien_ksiag, w.dzien_kosztu)))
        jednostki[klucz] = _Jednostka(
            okres_dra=klucz[0],
            pozycja_placy_id=klucz[1],
            ppk=klucz[2],
            dzien_ksiag=klucz[3],
            kwota=sum((w.kwota for w in ws), Decimal(0)),
            czesci=tuple(sorted(czesci, key=_porzadek)),
            opis=ws[0].opis,
        )
    return jednostki


def _klucz(j: _Jednostka) -> _Klucz:
    return (j.okres_dra, j.pozycja_placy_id, j.ppk, j.dzien_ksiag)


def _okres_dra(tekst: str) -> Okres:
    return Okres.miesiac(int(tekst[:4]), int(tekst[5:7]))


def _czynne(k: Kontekst, miesiac: Okres) -> dict[_Klucz, _Czynna]:
    czynne: dict[_Klucz, _Czynna] = {}
    for nkup in baza_roznice.czynne_plac(k.conn, f"{miesiac.od:%Y-%m}"):
        dzieci = baza_roznice.czesci(k.conn, nkup.id)
        jednostka = _Jednostka(
            okres_dra=None if nkup.okres_dra is None else _okres_dra(nkup.okres_dra),
            pozycja_placy_id=nkup.pozycja_placy_id,
            ppk=nkup.ppk,
            dzien_ksiag=nkup.data_ujecia,
            kwota=nkup.kwota,
            czesci=tuple(sorted(((d.data_ujecia, d.kwota, d.rok_ujecia_w_ksiegach) for d in dzieci), key=_porzadek)),
            opis=nkup.opis,
        )
        czynne[_klucz(jednostka)] = _Czynna(nkup.id, jednostka, tuple(d.id for d in dzieci))
    return czynne


def _zapisz_jednostke(k: Kontekst, j: _Jednostka) -> list[int]:
    nkup = usluga_roznice.dodaj_roznice(
        k,
        DodajRoznice(
            rodzaj=RodzajRoznicy.NKUP,
            zrodlo=_ZRODLO,
            kategoria=_KATEGORIA,
            data_ujecia=j.dzien_ksiag,
            kwota=j.kwota,
            opis=j.opis,
            charakter=CharakterRoznicy.PRZEJSCIOWY,
            okres_dra=j.okres_dra,
            pozycja_placy_id=j.pozycja_placy_id,
            ppk=j.ppk,
        ),
    )
    zapisane = [nkup.id]
    for dzien, kwota, rok in j.czesci:
        czesc = usluga_roznice.dodaj_roznice(
            k,
            DodajRoznice(
                rodzaj=RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG,
                zrodlo=_ZRODLO,
                kategoria=_KATEGORIA,
                data_ujecia=dzien,
                kwota=kwota,
                opis=f"Część: {j.opis}",
                rok_ujecia_w_ksiegach=rok,
                dotyczy_id=nkup.id,
            ),
        )
        zapisane.append(czesc.id)
    return zapisane


def _uzgodnij(k: Kontekst, miesiac: Okres, wiersze: tuple[WierszPlac, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    oczekiwane = _oczekiwane(k, wiersze)
    czynne = _czynne(k, miesiac)
    # Zgodny NKUP zostaje, a niezgodny cofa się razem z częściami, bo NKUP z czynną częścią nie da się cofnąć.
    zostaja = {klucz for klucz, c in czynne.items() if oczekiwane.get(klucz) == c.jednostka}
    cofniete: list[int] = []
    for klucz, c in czynne.items():
        if klucz in zostaja:
            continue
        for czesc_id in c.czesci_id:
            usluga_roznice.cofnij_roznice(k, CofnijRoznice(roznica_id=czesc_id, powod=_POWOD_COFNIECIA))
            cofniete.append(czesc_id)
        usluga_roznice.cofnij_roznice(k, CofnijRoznice(roznica_id=c.id, powod=_POWOD_COFNIECIA))
        cofniete.append(c.id)
    zapisane: list[int] = []
    for klucz, jednostka in oczekiwane.items():
        if klucz not in zostaja:
            zapisane.extend(_zapisz_jednostke(k, jednostka))
    return tuple(zapisane), tuple(cofniete)


def _kod_podzialu(czesc: PodzialSkladek) -> str:
    rodzaj = "praca" if czesc.umowa_o_prace else "zlecenie"
    return f"{czesc.miesiac_naleznosci.od:%Y-%m}:{rodzaj}"


def _z_kwoty(wpis: KwotaWpisana) -> PodzialSkladek:
    miesiac, _, rodzaj = wpis.kod.partition(":")
    return PodzialSkladek(
        miesiac_naleznosci=Okres.miesiac(int(miesiac[:4]), int(miesiac[5:7])),
        umowa_o_prace=rodzaj == "praca",
        oplacone_w_terminie=wpis.kwota,
    )


def _zapisany_podzial(k: Kontekst, miesiac: Okres) -> tuple[PodzialSkladek, ...]:
    return tuple(_z_kwoty(wpis) for wpis in usluga_zapisy.kwoty_wpisane(k, RODZAJ_PODZIALU, miesiac))


def _zapisz_podzial(k: Kontekst, miesiac: Okres, podzial: tuple[PodzialSkladek, ...]) -> None:
    # Odpowiedź idzie do kwot wpisanych. Gdy zapis się nie zmienił, nic nie dopisuje się drugi raz.
    zapisane = {wpis.kod: wpis for wpis in usluga_zapisy.kwoty_wpisane(k, RODZAJ_PODZIALU, miesiac)}
    for czesc in podzial:
        kod = _kod_podzialu(czesc)
        wpis = zapisane.pop(kod, None)
        if wpis is not None and wpis.kwota == czesc.oplacone_w_terminie:
            continue
        if wpis is not None:
            usluga_zapisy.cofnij_kwote(k, wpis.id, _POWOD_PODZIALU)
        usluga_zapisy.wpisz_kwote(k, RODZAJ_PODZIALU, kod, miesiac, czesc.oplacone_w_terminie, _ZRODLO_KWOTY)
    for wpis in zapisane.values():
        usluga_zapisy.cofnij_kwote(k, wpis.id, _POWOD_PODZIALU)


def _rozni_sie(k: Kontekst, miesiac: Okres, wiersze: tuple[WierszPlac, ...]) -> bool:
    oczekiwane = _oczekiwane(k, wiersze)
    czynne = {klucz: c.jednostka for klucz, c in _czynne(k, miesiac).items()}
    return oczekiwane != czynne


def _skutki(jednostki: dict[_Klucz, _Jednostka], uwagi: tuple[str, ...]) -> tuple[str, ...]:
    linie: list[str] = []
    for j in jednostki.values():
        linie.append(f"NKUP {kwota_tekst(j.kwota)} zł z {j.dzien_ksiag:%d.%m.%Y}")
        for dzien, kwota, _rok in j.czesci:
            linie.append(f"Część {kwota_tekst(kwota)} zł z {dzien:%d.%m.%Y}")
    return (*linie, *uwagi)


def podglad_nkup_skladek(k: Kontekst, p: PropozycjaRoznicPlac) -> PodgladRoznicPlac:
    if not _stosuje_sie(k, p.miesiac):
        return PodgladRoznicPlac(p.miesiac, Decimal(0), Decimal(0), (), ())
    pozycje = _pozycje(k, p.miesiac)
    _sprawdz_przed_zapisem(k, p.miesiac, pozycje)
    plan = _wyznacz(k, p.miesiac, pozycje, p.podzial or _zapisany_podzial(k, p.miesiac))
    if plan.potrzebny_podzial:
        raise _odmowa_podzialu()
    return PodgladRoznicPlac(
        miesiac=p.miesiac,
        nalezne=plan.nalezne,
        wplacono_w_terminie=plan.wplacono_w_terminie,
        wiersze=plan.wiersze,
        skutki=_skutki(_oczekiwane(k, plan.wiersze), plan.uwagi),
    )


def nkup_skladek(k: Kontekst, p: PropozycjaRoznicPlac) -> WynikRoznicPlac:
    if not _stosuje_sie(k, p.miesiac):
        return WynikRoznicPlac((), (), ())
    pozycje = _pozycje(k, p.miesiac)
    _sprawdz_przed_zapisem(k, p.miesiac, pozycje)
    plan = _wyznacz(k, p.miesiac, pozycje, p.podzial or _zapisany_podzial(k, p.miesiac))
    if plan.potrzebny_podzial:
        raise _odmowa_podzialu()
    with transakcja(k.conn):
        if p.podzial:
            _zapisz_podzial(k, p.miesiac, p.podzial)
        zapisane, cofniete = _uzgodnij(k, p.miesiac, plan.wiersze)
    return WynikRoznicPlac(zapisane, cofniete, plan.uwagi)


def odswiez_po_wplacie(k: Kontekst, miesiac: Okres) -> WynikRoznicPlac:
    """Dopasowuje różnice miesiąca po zmianie wpłaty albo przekazaniu PPK. Bez czynnego NKUP nic nie robi."""
    if not _stosuje_sie(k, miesiac) or not _czynne(k, miesiac):
        return WynikRoznicPlac((), (), ())
    plan = _wyznacz(k, miesiac, _pozycje(k, miesiac), _zapisany_podzial(k, miesiac))
    with transakcja(k.conn):
        zapisane, cofniete = _uzgodnij(k, miesiac, plan.wiersze)
    return WynikRoznicPlac(zapisane, cofniete, plan.uwagi)


def miesiace_do_sprawdzenia(k: Kontekst, rok: Okres) -> tuple[Okres, ...]:
    """Miesiące po terminie składek, w których oczekiwane wiersze różnią się od czynnych albo nie dają się policzyć."""
    dzis = k.zegar.dzis()
    wynik: list[Okres] = []
    for miesiac in rok.miesiace():
        if not _stosuje_sie(k, miesiac) or dzis <= termin_skladek(k, miesiac, Platnik.FIRMA).dzien:
            continue
        try:
            plan = _wyznacz(k, miesiac, _pozycje(k, miesiac), _zapisany_podzial(k, miesiac))
        except Odmowa as blad:
            if blad.kod not in _KODY_NIEOBLICZALNE:
                raise
            wynik.append(miesiac)
            continue
        if plan.potrzebny_podzial or _rozni_sie(k, miesiac, plan.wiersze):
            wynik.append(miesiac)
    return tuple(wynik)


def czynne_nkup(k: Kontekst, miesiac: Okres) -> bool:
    """Czy miesiąc ma czynny NKUP płac. Pozycja propozycji pokazuje skutek tylko wtedy."""
    return bool(_czynne(k, miesiac))


def cofnij_nkup_miesiaca(k: Kontekst, miesiac: Okres, powod: str) -> tuple[str, ...]:
    """W transakcji wołającego: cofa części, potem NKUP płac miesiąca. Zwraca opisy cofniętych NKUP."""
    # Części idzą pierwsze, bo NKUP z czynną częścią nie da się cofnąć (cit.roznica_ma_czesci).
    opisy: list[str] = []
    for c in _czynne(k, miesiac).values():
        for czesc_id in c.czesci_id:
            usluga_roznice.cofnij_roznice(k, CofnijRoznice(roznica_id=czesc_id, powod=powod))
        usluga_roznice.cofnij_roznice(k, CofnijRoznice(roznica_id=c.id, powod=powod))
        opisy.append(c.jednostka.opis)
    return tuple(opisy)
