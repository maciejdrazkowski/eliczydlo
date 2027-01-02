"""Różnice od płac i składek CIT: koszt niepodatkowy i jego części, gdy dzień kosztu wypada w innym miesiącu niż dzień ksiąg.

Oczekiwane wiersze liczy `koszt_plac` dla każdej części kwoty. Zapis idzie przez `usluga_roznice`, a SQL zostaje w `baza_roznice`.
Ta usługa nie zmienia listy płac ani wpłat, tylko czyta je i dopasowuje wiersze różnic.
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
from eliczydlo.moduly.rdzen.dane_zapisy import RodzajWplaty
from eliczydlo.moduly.rdzen.usluga_zapisy import wplaty
from eliczydlo.moduly.zus.dane_terminy import Platnik
from eliczydlo.moduly.zus.usluga_terminy import termin_skladek
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

type _Grupa = tuple[Okres, bool]
type _Klucz = tuple[Okres | None, int | None, bool, date]
type _Czesc = tuple[date, Decimal, int | None]

_TERMIN_WYPLATY = "place.termin_wyplaty_wynagrodzenia"
_TERMIN_PPK = "place.termin_wplaty_ppk"
_KLUCZ_DZIEN = "dzien_kosztu"
_KLUCZ_POZA = "poza_kosztami"
_ZRODLO = ZrodloPrzychodow.INNE
_KATEGORIA = KategoriaNkup.WYNAGRODZENIA_I_SKLADKI
_POWOD_COFNIECIA = "Różnica nie zgadza się z listą płac."
_UWAGA_PODZIAL = "Podaj podział składek i zapisz różnice jeszcze raz."
_UWAGA_NADWYZKA = "Wpłaty są większe od należnych składek o {} zł."
_UWAGA_PPK_TERMIN = "Termin wpłaty PPK jeszcze nie minął."
_UWAGA_PPK_BRAK_KWOTY = "Starsza lista nie ma kwoty PPK. Różnicę od PPK wpisz ręcznie."

KODY_ODMOW: tuple[str, ...] = (
    "cit.skladki_przed_terminem",
    "cit.skladki_brak_listy",
    "cit.skladki_bez_kwoty",
    "cit.skladki_podzial",
)

# Przy tych odmowach nie da się policzyć składek miesiąca, więc lista różnic pokazuje go do sprawdzenia.
_KODY_NIEOBLICZALNE = frozenset({"cit.skladki_bez_kwoty", "cit.skladki_podzial", "place.koszt_plac_cit_dawny"})


@dataclass(frozen=True, slots=True)
class _Plan:
    wiersze: tuple[WierszPlac, ...]
    nalezne: Decimal
    wplacono_w_terminie: Decimal
    uwagi: tuple[str, ...]
    potrzebny_podzial: bool


@dataclass(frozen=True, slots=True)
class _Przydzial:
    # Kawałek wpłaty: grupa, dzień wpłaty i kwota. Niezapłacona reszta każdej grupy idzie osobno.
    kawalki: tuple[tuple[_Grupa, date, Decimal], ...]
    niezaplacone: tuple[tuple[_Grupa, Decimal], ...]
    nadwyzka: Decimal
    w_terminie: Decimal
    potrzebny_podzial: bool


@dataclass(frozen=True, slots=True)
class _Jednostka:
    # Jedna NKUP z jej częściami. Klucz to okres DRA, pozycja, PPK i dzień ksiąg.
    okres_dra: Okres | None
    pozycja_placy_id: int | None
    ppk: bool
    dzien_ksiag: date
    kwota: Decimal
    opis: str = field(compare=False)
    czesci: tuple[_Czesc, ...]


@dataclass(frozen=True, slots=True)
class _Czynna:
    id: int
    jednostka: _Jednostka
    czesci_id: tuple[int, ...]


def _odmowa_podzialu() -> Odmowa:
    return Odmowa(
        kod="cit.skladki_podzial",
        komunikat="Składki zapłacono w części i nie wiadomo, za kogo.",
        co_dalej="Podaj, ile zapłacono w terminie za każdą grupę.",
        pole="podzial",
    )


def _stosuje_sie(k: Kontekst, miesiac: Okres) -> bool:
    # Różnice od płac dotyczą spółki z o.o. na CIT. Przy ryczałcie od dochodów i estońskim CIT płace nie mają kosztu podatkowego.
    cechy = k.firma.na_dzien(miesiac.do)
    return cechy.forma is Forma.SPOLKA_ZOO and cechy.opodatkowanie is Opodatkowanie.CIT


def _pozycje(k: Kontekst, miesiac: Okres) -> tuple[PozycjaZatwierdzona, ...]:
    # Import w funkcji, bo moduł place importuje ten plik i import na górze zamknąłby pętlę.
    from eliczydlo.moduly.place.usluga_lista import pozycje_zatwierdzone

    return pozycje_zatwierdzone(k, miesiac)


def _skladki_pozycji(p: PozycjaZatwierdzona) -> Decimal:
    czesci = (p.emerytalna_platnik, p.rentowa_platnik, p.wypadkowa, p.fp_fs, p.fgsp, p.fep)
    if any(czesc is None for czesc in czesci):
        raise Odmowa(
            kod="cit.skladki_bez_kwoty",
            komunikat="Starsza lista płac nie ma kwoty składek.",
            co_dalej="Skoryguj tę listę i uzupełnij składki.",
            pole="miesiac",
        )
    return sum((czesc for czesc in czesci if czesc is not None), Decimal(0))


def _umowa_o_prace(p: PozycjaZatwierdzona) -> bool:
    if p.rodzaj_umowy is None:
        raise ValueError(f"Pozycja {p.pozycja_id} nie ma rodzaju umowy. To błąd danych listy.")
    return p.rodzaj_umowy is RodzajUmowy.UMOWA_O_PRACE


def _rodzaj_wynagrodzenia(rodzaj: RodzajUmowy | None, pozycja_id: int) -> RodzajKosztuPlac:
    match rodzaj:
        case RodzajUmowy.UMOWA_O_PRACE:
            return RodzajKosztuPlac.NALEZNOSC_PRACOWNIKA
        case RodzajUmowy.UMOWA_ZLECENIA | RodzajUmowy.UMOWA_O_DZIELO:
            return RodzajKosztuPlac.ZLECENIE
        case RodzajUmowy.POWOLANIE:
            return RodzajKosztuPlac.WYNAGRODZENIE_ZARZADU
        case None:
            raise ValueError(f"Pozycja {pozycja_id} nie ma rodzaju umowy. To błąd danych listy.")
        case _:
            assert_never(rodzaj)


def _sprawdz_przed_zapisem(k: Kontekst, miesiac: Okres, pozycje: tuple[PozycjaZatwierdzona, ...]) -> None:
    termin = termin_skladek(k, miesiac, Platnik.FIRMA).dzien
    if k.zegar.dzis() <= termin:
        raise Odmowa(
            kod="cit.skladki_przed_terminem",
            komunikat="Termin zapłaty składek jeszcze nie minął.",
            co_dalej="Wróć po terminie.",
            pole="miesiac",
        )
    if not pozycje:
        raise Odmowa(
            kod="cit.skladki_brak_listy",
            komunikat="Za ten miesiąc nie ma zatwierdzonej listy płac.",
            co_dalej="Wybierz inny miesiąc.",
            pole="miesiac",
        )


def _dzien_kosztu(obliczenie: Obliczenie) -> date | None:
    # Niezapłacona kwota nie ma dnia kosztu, a zapłacona ma go zawsze.
    if obliczenie.kwota(_KLUCZ_POZA).wartosc != 0:
        return None
    wartosc = obliczenie.ustalenie(_KLUCZ_DZIEN).wartosc
    if not isinstance(wartosc, date):
        raise ValueError("Dzień kosztu bez daty to błąd programu.")
    return wartosc


def _w_miesiacu(dzien: date, miesiac: Okres) -> bool:
    return miesiac.od <= dzien <= miesiac.do


def _rok_ksiag(k: Kontekst, dzien_ksiag: date, dzien_kosztu: date) -> int | None:
    # Rok ujęcia w księgach jest potrzebny, gdy koszt przypada w innym roku podatkowym niż ujęcie.
    if rok_podatkowy(k, dzien_ksiag).od.year < rok_podatkowy(k, dzien_kosztu).od.year:
        return dzien_ksiag.year
    return None


def _opis_skladek(naleznosci: Okres, miesiac: Okres) -> str:
    return f"Składki płatnika za {naleznosci.od:%m.%Y}, wypłata w {miesiac.od:%m.%Y}"


def _grupy_skladek(pozycje: tuple[PozycjaZatwierdzona, ...]) -> dict[_Grupa, Decimal]:
    grupy: dict[_Grupa, Decimal] = {}
    for p in pozycje:
        kwota = _skladki_pozycji(p)
        if kwota == 0:
            continue
        grupa = (p.miesiac_naleznosci, _umowa_o_prace(p))
        grupy[grupa] = grupy.get(grupa, Decimal(0)) + kwota
    # Kolejność: miesiąc należności, a w nim umowa o pracę pierwsza.
    return dict(sorted(grupy.items(), key=lambda para: (para[0][0].od, not para[0][1])))


def _wplaty_skladek(k: Kontekst, miesiac: Okres) -> dict[date, Decimal]:
    okres = f"{miesiac.od:%Y-%m}"
    suma: dict[date, Decimal] = {}
    # Storno ma datę oryginału, więc sumowanie po dniu daje wpłatę po cofnięciach.
    for wplata in wplaty(k, RodzajWplaty.ZUS_PLATNIKA.value, miesiac.od.year):
        if wplata.okres == okres:
            suma[wplata.data] = suma.get(wplata.data, Decimal(0)) + wplata.kwota
    return suma


def _cel_z_podzialu(
    grupy: dict[_Grupa, Decimal], w_terminie: Decimal, podzial: tuple[PodzialSkladek, ...]
) -> dict[_Grupa, Decimal]:
    cel: dict[_Grupa, Decimal] = {}
    for czesc in podzial:
        grupa = (czesc.miesiac_naleznosci, czesc.umowa_o_prace)
        if grupa in cel:
            raise _odmowa_podzialu()
        cel[grupa] = czesc.oplacone_w_terminie
    if set(cel) != set(grupy) or sum(cel.values(), Decimal(0)) != w_terminie:
        raise _odmowa_podzialu()
    if any(kwota < 0 or kwota > grupy[grupa] for grupa, kwota in cel.items()):
        raise _odmowa_podzialu()
    return cel


def _przydziel(
    grupy: dict[_Grupa, Decimal],
    wplacone: dict[date, Decimal],
    termin: date,
    podzial: tuple[PodzialSkladek, ...],
) -> _Przydzial:
    w_terminie = sum((kwota for dzien, kwota in wplacone.items() if dzien <= termin), Decimal(0))
    naleznosc = sum(grupy.values(), Decimal(0))
    cel: dict[_Grupa, Decimal]
    if w_terminie == 0:
        cel = {}
    elif w_terminie >= naleznosc:
        cel = dict(grupy)
    elif len(grupy) == 1:
        cel = {next(iter(grupy)): w_terminie}
    elif not podzial:
        return _Przydzial((), (), Decimal(0), w_terminie, True)
    else:
        cel = _cel_z_podzialu(grupy, w_terminie, podzial)
    # Wpłaty w terminie wypełniają cel po kolei, a późniejsze wpłaty zapełniają resztę grup po kolei.
    do_zaplaty = {grupa: kwota - cel.get(grupa, Decimal(0)) for grupa, kwota in grupy.items()}
    wolne_w_terminie = dict(cel)
    kawalki: list[tuple[_Grupa, date, Decimal]] = []
    nadwyzka = Decimal(0)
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
        nadwyzka += zostalo
    niezaplacone = tuple((grupa, kwota) for grupa, kwota in do_zaplaty.items() if kwota > 0)
    return _Przydzial(tuple(kawalki), niezaplacone, nadwyzka, w_terminie, False)


def _wiersze_skladek(k: Kontekst, miesiac: Okres, przydzial: _Przydzial, termin: date) -> list[WierszPlac]:
    wiersze: list[WierszPlac] = []
    for (naleznosci, umowa), dzien, kwota in przydzial.kawalki:
        if umowa:
            dane = DaneKosztuPlac(RodzajKosztuPlac.SKLADKI_PLATNIKA_PRACOWNIK, kwota, termin, dzien, None)
        else:
            # Składki od zlecenia nie mają terminu, więc koszt przypada na dzień zapłaty.
            dane = DaneKosztuPlac(RodzajKosztuPlac.SKLADKI_PLATNIKA_ZLECENIE, kwota, None, dzien, None)
        kosztu = _dzien_kosztu(koszt_plac(k, dane, naleznosci))
        if kosztu is None or _w_miesiacu(kosztu, naleznosci):
            continue
        wiersze.append(WierszPlac(_opis_skladek(naleznosci, miesiac), naleznosci.do, kosztu, kwota, miesiac, None, False))
    for (naleznosci, _umowa), kwota in przydzial.niezaplacone:
        wiersze.append(WierszPlac(_opis_skladek(naleznosci, miesiac), naleznosci.do, None, kwota, miesiac, None, False))
    return wiersze


def _wiersze_wynagrodzen(k: Kontekst, pozycje: tuple[PozycjaZatwierdzona, ...]) -> list[WierszPlac]:
    wiersze: list[WierszPlac] = []
    for p in pozycje:
        kwota = p.brutto + (p.natura or Decimal(0))
        if kwota <= 0:
            continue
        rodzaj = _rodzaj_wynagrodzenia(p.rodzaj_umowy, p.pozycja_id)
        dzien_ksiag = p.miesiac_naleznosci.do
        if rodzaj is RodzajKosztuPlac.NALEZNOSC_PRACOWNIKA:
            termin = k.przepisy.termin(_TERMIN_WYPLATY, dzien_ksiag).dzien
            dane = DaneKosztuPlac(rodzaj, kwota, termin, p.data_wyplaty, None)
        else:
            dane = DaneKosztuPlac(rodzaj, kwota, None, p.data_wyplaty, dzien_ksiag)
        kosztu = _dzien_kosztu(koszt_plac(k, dane, p.miesiac_naleznosci))
        if kosztu is None or _w_miesiacu(kosztu, p.miesiac_naleznosci):
            continue
        wiersze.append(WierszPlac(f"Wynagrodzenie, pozycja {p.pozycja_id}", dzien_ksiag, kosztu, kwota, None, p.pozycja_id, False))
    return wiersze


def _wiersze_ppk(k: Kontekst, pozycje: tuple[PozycjaZatwierdzona, ...], uwagi: list[str]) -> list[WierszPlac]:
    dzis = k.zegar.dzis()
    wiersze: list[WierszPlac] = []
    for p in pozycje:
        if p.ppk_pracodawca is None:
            uwagi.append(_UWAGA_PPK_BRAK_KWOTY)
            continue
        if p.ppk_pracodawca <= 0:
            continue
        termin = k.przepisy.termin(_TERMIN_PPK, p.data_wyplaty).dzien
        # Bez przekazania PPK ujmuje się dopiero po terminie, bo wcześniej nie wiadomo, czy zostanie przekazane w terminie.
        if p.data_przekazania_ppk is None and dzis <= termin:
            uwagi.append(_UWAGA_PPK_TERMIN)
            continue
        dane = DaneKosztuPlac(RodzajKosztuPlac.PPK, p.ppk_pracodawca, termin, p.data_przekazania_ppk, None)
        kosztu = _dzien_kosztu(koszt_plac(k, dane, p.miesiac_naleznosci))
        if kosztu is not None and _w_miesiacu(kosztu, p.miesiac_naleznosci):
            continue
        wiersze.append(
            WierszPlac(
                f"PPK pracodawcy, pozycja {p.pozycja_id}",
                p.miesiac_naleznosci.do,
                kosztu,
                p.ppk_pracodawca,
                None,
                p.pozycja_id,
                True,
            )
        )
    return wiersze


def _wyznacz(
    k: Kontekst,
    miesiac: Okres,
    pozycje: tuple[PozycjaZatwierdzona, ...],
    podzial: tuple[PodzialSkladek, ...],
) -> _Plan:
    termin = termin_skladek(k, miesiac, Platnik.FIRMA).dzien
    grupy = _grupy_skladek(pozycje)
    przydzial = _przydziel(grupy, _wplaty_skladek(k, miesiac), termin, podzial)
    uwagi: list[str] = []
    wiersze: list[WierszPlac] = []
    if przydzial.potrzebny_podzial:
        uwagi.append(_UWAGA_PODZIAL)
    else:
        wiersze.extend(_wiersze_skladek(k, miesiac, przydzial, termin))
        if przydzial.nadwyzka > 0:
            uwagi.append(_UWAGA_NADWYZKA.format(kwota_tekst(przydzial.nadwyzka)))
    wiersze.extend(_wiersze_wynagrodzen(k, pozycje))
    wiersze.extend(_wiersze_ppk(k, pozycje, uwagi))
    return _Plan(
        wiersze=tuple(wiersze),
        nalezne=sum(grupy.values(), Decimal(0)),
        wplacono_w_terminie=przydzial.w_terminie,
        uwagi=tuple(dict.fromkeys(uwagi)),
        potrzebny_podzial=przydzial.potrzebny_podzial,
    )


def _porzadek(czesc: _Czesc) -> tuple[date, Decimal, int]:
    # Sortowanie tylko ustala kolejność, więc brak roku ujęcia idzie jako zero.
    return (czesc[0], czesc[1], czesc[2] or 0)


def _jednostki_oczekiwane(k: Kontekst, wiersze: tuple[WierszPlac, ...]) -> dict[_Klucz, _Jednostka]:
    grupy: dict[_Klucz, list[WierszPlac]] = {}
    for wiersz in wiersze:
        klucz: _Klucz = (wiersz.okres_dra, wiersz.pozycja_placy_id, wiersz.ppk, wiersz.dzien_ksiag)
        grupy.setdefault(klucz, []).append(wiersz)
    jednostki: dict[_Klucz, _Jednostka] = {}
    for klucz, czesc_wierszy in grupy.items():
        czesci: list[_Czesc] = []
        for wiersz in czesc_wierszy:
            if wiersz.dzien_kosztu is not None:
                rok = _rok_ksiag(k, wiersz.dzien_ksiag, wiersz.dzien_kosztu)
                czesci.append((wiersz.dzien_kosztu, wiersz.kwota, rok))
        jednostki[klucz] = _Jednostka(
            okres_dra=klucz[0],
            pozycja_placy_id=klucz[1],
            ppk=klucz[2],
            dzien_ksiag=klucz[3],
            kwota=sum((wiersz.kwota for wiersz in czesc_wierszy), Decimal(0)),
            opis=czesc_wierszy[0].opis,
            czesci=tuple(sorted(czesci, key=_porzadek)),
        )
    return jednostki


def _okres_dra(tekst: str) -> Okres:
    return Okres.miesiac(int(tekst[:4]), int(tekst[5:7]))


def _klucz(j: _Jednostka) -> _Klucz:
    return (j.okres_dra, j.pozycja_placy_id, j.ppk, j.dzien_ksiag)


def _czynne(k: Kontekst, miesiac: Okres, pozycje: tuple[PozycjaZatwierdzona, ...]) -> dict[_Klucz, _Czynna]:
    pozycje_ids = tuple(sorted({p.pozycja_id for p in pozycje}))
    czynne: dict[_Klucz, _Czynna] = {}
    for nkup in baza_roznice.czynne_plac(k.conn, f"{miesiac.od:%Y-%m}", pozycje_ids):
        dzieci = baza_roznice.czesci(k.conn, nkup.id)
        czesci: list[_Czesc] = [(dziecko.data_ujecia, dziecko.kwota, dziecko.rok_ujecia_w_ksiegach) for dziecko in dzieci]
        jednostka = _Jednostka(
            okres_dra=None if nkup.okres_dra is None else _okres_dra(nkup.okres_dra),
            pozycja_placy_id=nkup.pozycja_placy_id,
            ppk=nkup.ppk,
            dzien_ksiag=nkup.data_ujecia,
            kwota=nkup.kwota,
            opis=nkup.opis,
            czesci=tuple(sorted(czesci, key=_porzadek)),
        )
        czynne[_klucz(jednostka)] = _Czynna(nkup.id, jednostka, tuple(dziecko.id for dziecko in dzieci))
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
            rok_ujecia_w_ksiegach=None,
            dekret_id=None,
            dotyczy_id=None,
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
                charakter=None,
                rok_ujecia_w_ksiegach=rok,
                dekret_id=None,
                dotyczy_id=nkup.id,
                okres_dra=None,
                pozycja_placy_id=None,
                ppk=False,
            ),
        )
        zapisane.append(czesc.id)
    return zapisane


def _uzgodnij(
    k: Kontekst,
    miesiac: Okres,
    pozycje: tuple[PozycjaZatwierdzona, ...],
    wiersze: tuple[WierszPlac, ...],
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    oczekiwane = _jednostki_oczekiwane(k, wiersze)
    czynne = _czynne(k, miesiac, pozycje)
    # Zgodne wiersze zostają, a niezgodne cofa się razem z częściami, bo bazie nie wolno cofnąć NKUP z czynną częścią.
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


def _rozni_sie(k: Kontekst, miesiac: Okres, pozycje: tuple[PozycjaZatwierdzona, ...], wiersze: tuple[WierszPlac, ...]) -> bool:
    oczekiwane = _jednostki_oczekiwane(k, wiersze)
    czynne = {klucz: c.jednostka for klucz, c in _czynne(k, miesiac, pozycje).items()}
    return czynne != oczekiwane


def _skutki(oczekiwane: dict[_Klucz, _Jednostka], uwagi: tuple[str, ...]) -> tuple[str, ...]:
    linie: list[str] = []
    for j in oczekiwane.values():
        linie.append(f"NKUP {kwota_tekst(j.kwota)} z {j.dzien_ksiag:%d.%m.%Y}")
        for dzien, kwota, _rok in j.czesci:
            linie.append(f"Część {kwota_tekst(kwota)} z {dzien:%d.%m.%Y}")
    return (*linie, *uwagi)


def podglad_nkup_skladek(k: Kontekst, p: PropozycjaRoznicPlac) -> PodgladRoznicPlac:
    if not _stosuje_sie(k, p.miesiac):
        return PodgladRoznicPlac(p.miesiac, Decimal(0), Decimal(0), (), ())
    pozycje = _pozycje(k, p.miesiac)
    _sprawdz_przed_zapisem(k, p.miesiac, pozycje)
    plan = _wyznacz(k, p.miesiac, pozycje, p.podzial)
    if plan.potrzebny_podzial:
        raise _odmowa_podzialu()
    oczekiwane = _jednostki_oczekiwane(k, plan.wiersze)
    return PodgladRoznicPlac(
        p.miesiac,
        plan.nalezne,
        plan.wplacono_w_terminie,
        plan.wiersze,
        _skutki(oczekiwane, plan.uwagi),
    )


def nkup_skladek(k: Kontekst, p: PropozycjaRoznicPlac) -> WynikRoznicPlac:
    if not _stosuje_sie(k, p.miesiac):
        return WynikRoznicPlac((), (), ())
    pozycje = _pozycje(k, p.miesiac)
    _sprawdz_przed_zapisem(k, p.miesiac, pozycje)
    plan = _wyznacz(k, p.miesiac, pozycje, p.podzial)
    if plan.potrzebny_podzial:
        raise _odmowa_podzialu()
    with transakcja(k.conn):
        zapisane, cofniete = _uzgodnij(k, p.miesiac, pozycje, plan.wiersze)
    return WynikRoznicPlac(zapisane, cofniete, plan.uwagi)


def odswiez_po_wplacie(k: Kontekst, miesiac: Okres) -> WynikRoznicPlac:
    """Dopasowuje różnice miesiąca po zmianie wpłaty albo przekazaniu PPK. Bez czynnego NKUP nic nie robi."""
    if not _stosuje_sie(k, miesiac):
        return WynikRoznicPlac((), (), ())
    pozycje = _pozycje(k, miesiac)
    if not any(klucz[0] is not None or klucz[2] for klucz in _czynne(k, miesiac, pozycje)):
        return WynikRoznicPlac((), (), ())
    # Bez podziału nie wiadomo, które części zostają, więc składki miesiąca wypadają z wierszy.
    plan = _wyznacz(k, miesiac, pozycje, ())
    with transakcja(k.conn):
        zapisane, cofniete = _uzgodnij(k, miesiac, pozycje, plan.wiersze)
    return WynikRoznicPlac(zapisane, cofniete, plan.uwagi)


def miesiace_do_sprawdzenia(k: Kontekst, rok: Okres) -> tuple[Okres, ...]:
    """Miesiące po terminie składek, w których oczekiwane wiersze różnią się od czynnych albo nie dają się policzyć."""
    wynik: list[Okres] = []
    dzis = k.zegar.dzis()
    for miesiac in rok.miesiace():
        if not _stosuje_sie(k, miesiac):
            continue
        if dzis <= termin_skladek(k, miesiac, Platnik.FIRMA).dzien:
            continue
        pozycje = _pozycje(k, miesiac)
        try:
            plan = _wyznacz(k, miesiac, pozycje, ())
        except Odmowa as blad:
            if blad.kod not in _KODY_NIEOBLICZALNE:
                raise
            wynik.append(miesiac)
            continue
        if plan.potrzebny_podzial or _rozni_sie(k, miesiac, pozycje, plan.wiersze):
            wynik.append(miesiac)
    return tuple(wynik)
