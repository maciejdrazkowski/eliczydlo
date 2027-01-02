"""Usługa inwentaryzacji: plan, zapis spisu z różnicami, rozliczenie różnicy dekretem i storno spisu.

Zapis, rozliczenie i storno idą w jednej transakcji. Każdy zapis ma wpis w dzienniku, a różnica ma ślad obliczenia.
Odczyt planu nic nie zapisuje. Sprawdzenie przed stornem wiersze nie zmienia, więc podgląd go używa bez zapisu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ksiegi import baza_inwentaryzacja
from eliczydlo.moduly.ksiegi.baza_inwentaryzacja import WierszNaglowka, WierszPozycji
from eliczydlo.moduly.ksiegi.dane_dekret import PozycjaDekretu, RodzajDowodu, Strona, ZapiszDekret
from eliczydlo.moduly.ksiegi.dane_inwentaryzacja import (
    DaneInwentaryzacji,
    DaneRoznicy,
    PlanInwentaryzacji,
    PowodInwentaryzacji,
    PozycjaInwentaryzacji,
    RodzajSkladnika,
    RozliczRoznice,
    StornujInwentaryzacje,
    WierszPlanu,
    WynikInwentaryzacji,
    WynikRozliczenia,
    ListaPlanu,
    ZapiszInwentaryzacje,
)
from eliczydlo.moduly.ksiegi.dane_zestawienie import KontoZSaldem
from eliczydlo.moduly.ksiegi.reguly_inwentaryzacja import WYBOR_INWENTARYZACJA, WYBOR_ROZNICA
from eliczydlo.moduly.ksiegi.reguly_okres import dodaj_miesiace
from eliczydlo.moduly.ksiegi.usluga_dekret import zapisz_dekret_w_transakcji
from eliczydlo.moduly.ksiegi.usluga_konto import konto as konto_planu
from eliczydlo.moduly.ksiegi.usluga_okres import okres_obrotowy, wymagaj_ksiag
from eliczydlo.moduly.ksiegi.usluga_zapis_salda import czynny_dekret
from eliczydlo.moduly.ksiegi.usluga_zestawienie import dekrety_okresu, konta_z_saldami
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.obliczenie import zapisz_obliczenie
from eliczydlo.silnik.baza.zapis import dodaj_zapis, stornuj
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

# Kody odmów zgłaszanych przez usługę. Kody reguł inwentaryzacji i rozliczeń leżą w ich modułach.
KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.inwentaryzacja_bez_pozycji",
    "ksiegi.inwentaryzacja_poza_oknem",
    "ksiegi.konto_powtorzone",
    "ksiegi.ruch_ujemny",
    "ksiegi.brak_daty_zdarzenia",
    "ksiegi.brak_inwentaryzacji",
    "ksiegi.brak_pozycji_inwentaryzacji",
    "ksiegi.brak_roznicy",
    "ksiegi.roznica_rozliczona",
    "ksiegi.inwentaryzacja_rozliczona",
    "ksiegi.inwentaryzacja_nieczynna",
    "ksiegi.storno_bez_powodu",
)

_ROZNICA = "ksiegi.roznica_inwentaryzacyjna"


def plan_inwentaryzacji(k: Kontekst, p: PlanInwentaryzacji) -> ListaPlanu:
    okres = okres_obrotowy(k, p.okres_obrotowy_id)
    koniec = okres.okres.do
    wymagaj_ksiag(k, koniec)
    nastepny = dodaj_miesiace(koniec, 12)
    wiersze: list[WierszPlanu] = []
    for rodzaj in RodzajSkladnika:
        poprzednia = baza_inwentaryzacja.ostatni_dzien(k.conn, _nazwa(rodzaj))
        obl = _inwentaryzacja(
            k,
            DaneInwentaryzacji(
                rodzaj=rodzaj,
                powod=PowodInwentaryzacji.KONIEC_ROKU,
                data_zdarzenia=koniec,
                nastepny_dzien_bilansowy=nastepny,
                data_poprzedniej=poprzednia,
                metoda_podstawowa_niemozliwa=False,
            ),
        )
        wiersze.append(
            WierszPlanu(
                rodzaj=rodzaj,
                metoda=_tekst(obl, "metoda"),
                wymagana=_prawda(obl, "wymagana"),
                rozpocznij_od=_data(obl, "rozpocznij_od"),
                zakoncz_do=_data(obl, "zakoncz_do"),
                poprzednia=poprzednia,
            )
        )
    return ListaPlanu(wiersze=tuple(wiersze))


def zapisz_inwentaryzacje(k: Kontekst, p: ZapiszInwentaryzacje) -> WynikInwentaryzacji:
    with transakcja(k.conn):
        return _zapisz_w_transakcji(k, p)


def rozlicz_roznice(k: Kontekst, p: RozliczRoznice) -> WynikRozliczenia:
    with transakcja(k.conn):
        return _rozlicz_w_transakcji(k, p)


def stornuj_inwentaryzacje(k: Kontekst, p: StornujInwentaryzacje) -> int:
    with transakcja(k.conn):
        return _stornuj_w_transakcji(k, p)


def podglad_stornuj_inwentaryzacje(k: Kontekst, p: StornujInwentaryzacje) -> WynikInwentaryzacji:
    # Podgląd liczy to samo co storno, ale nic nie zapisuje, więc potwierdzenie pokazuje stan sprzed zmiany.
    naglowek = _sprawdz_do_storna(k, p)
    pozycje = baza_inwentaryzacja.pozycje(k.conn, naglowek.id)
    liczba_roznic = sum(1 for poz in pozycje if _wartosc(_roznica_zapisana(k, poz, naglowek.dzien)) != 0)
    return WynikInwentaryzacji(id=naglowek.id, liczba_pozycji=len(pozycje), liczba_roznic=liczba_roznic)


def _zapisz_w_transakcji(k: Kontekst, p: ZapiszInwentaryzacje) -> WynikInwentaryzacji:
    okres = okres_obrotowy(k, p.okres_obrotowy_id)
    zdarzenie = _dzien_zdarzenia(p, okres.okres.do)
    wymagaj_ksiag(k, zdarzenie)
    if not p.pozycje:
        raise Odmowa(
            "ksiegi.inwentaryzacja_bez_pozycji",
            "Spis nie ma żadnej pozycji.",
            "Dodaj co najmniej jedną pozycję.",
            pole="pozycje",
        )
    nastepny = dodaj_miesiace(okres.okres.do, 12)
    spisy = tuple(_sprawdz_pozycje(k, p, i, poz, zdarzenie, nastepny) for i, poz in enumerate(p.pozycje))
    _sprawdz_zestaw(p)
    # Dzień ustalenia stanu zależy tylko od powodu i daty zdarzenia, więc jest jeden dla całego spisu.
    dzien = _data(spisy[0], "dzien_inwentaryzacji")
    salda = {zs.konto.numer: zs for zs in konta_z_saldami(k, dzien)}
    roznice: list[Obliczenie] = []
    wiersze: list[dict[str, SqlWartosc]] = []
    for poz, spis in zip(p.pozycje, spisy, strict=True):
        ksiegowy = _stan_ksiegowy(salda[poz.konto], poz.strona)
        roznice.append(
            _roznica(
                k,
                poz.data_spisu,
                dzien,
                poz.stan_stwierdzony,
                poz.zwiekszenia,
                poz.zmniejszenia,
                ksiegowy,
            )
        )
        wiersze.append(
            {
                "rodzaj": poz.rodzaj.name.lower(),
                "metoda": _tekst(spis, "metoda").lower(),
                "opis": poz.opis,
                "konto": poz.konto,
                "strona": poz.strona.name,
                "data_spisu": poz.data_spisu.isoformat(),
                "stan_stwierdzony_gr": na_grosze(poz.stan_stwierdzony),
                "zwiekszenia_gr": na_grosze(poz.zwiekszenia),
                "zmniejszenia_gr": na_grosze(poz.zmniejszenia),
                "stan_ksiegowy_gr": na_grosze(ksiegowy),
                "wyjasnienie": poz.wyjasnienie,
            }
        )
    rodzaj_zapisu, koryguje_id, powod_korekty = _rodzaj_zapisu(k, okres.id, p.powod)
    naglowek: dict[str, SqlWartosc] = {
        "okres_obrotowy_id": okres.id,
        "powod": p.powod.name.lower(),
        "dzien": dzien.isoformat(),
        "osoba": p.osoba,
        "rodzaj_zapisu": rodzaj_zapisu,
        "koryguje_id": koryguje_id,
        "powod_korekty": powod_korekty,
    }
    spis_id = dodaj_zapis(
        k.conn, "inwentaryzacja", naglowek, {"inwentaryzacja_pozycja": wiersze}, teraz=k.zegar.teraz()
    )
    for roz in roznice:
        zapisz_obliczenie(k.conn, roz, rodzaj=_ROZNICA, okres=okres.okres, teraz=k.zegar.teraz())
    wynik = WynikInwentaryzacji(
        id=spis_id,
        liczba_pozycji=len(p.pozycje),
        liczba_roznic=sum(1 for roz in roznice if _wartosc(roz) != 0),
    )
    dziennik.zapisz(k, "ksiegi.inwentaryzacja_zapisz", "inwentaryzacja", spis_id, None, wynik)
    return wynik


def _rozlicz_w_transakcji(k: Kontekst, p: RozliczRoznice) -> WynikRozliczenia:
    poz = _pozycja(k, p.pozycja_id)
    naglowek = _czynna(k, poz.inwentaryzacja_id)
    wymagaj_ksiag(k, naglowek.dzien)
    roznica = _roznica_zapisana(k, poz, naglowek.dzien)
    kwota = _wartosc(roznica)
    if kwota == 0:
        raise Odmowa("ksiegi.brak_roznicy", "Ta pozycja nie ma różnicy.", "Nie musisz nic księgować.", pole="pozycja_id")
    czynny = czynny_dekret(dekrety_okresu(k, naglowek.okres_obrotowy_id), f"INW/{poz.id}")
    if czynny is not None:
        raise Odmowa(
            "ksiegi.roznica_rozliczona",
            "Ta różnica jest już rozliczona.",
            f"Najpierw wystornuj dekret {czynny.numer}.",
            pole="pozycja_id",
        )
    # Plan wzorcowy nie ma odpowiednika każdego konta rozliczenia, więc brak konta odmawia z prośbą o dodanie do planu.
    _konto_rozliczenia(k, p.konto_rozliczenia)
    # Nadwyżka leży po stronie pozycji, a niedobór po przeciwnej, więc konto rozliczenia idzie po drugiej stronie.
    strona_pozycji = Strona[poz.strona] if kwota > 0 else _przeciwna(Strona[poz.strona])
    dekret = zapisz_dekret_w_transakcji(
        k,
        ZapiszDekret(
            data_operacji=naglowek.dzien,
            data_ujecia=naglowek.dzien,
            rodzaj_dowodu=RodzajDowodu.WEWNETRZNY,
            numer_dowodu=f"INW/{poz.id}",
            data_dowodu=None,
            opis=p.wyjasnienie,
            osoba_odpowiedzialna=k.wykonawca.osoba,
            pozycje=(
                PozycjaDekretu(konto=poz.konto, strona=strona_pozycji, kwota=abs(kwota)),
                PozycjaDekretu(konto=p.konto_rozliczenia, strona=_przeciwna(strona_pozycji), kwota=abs(kwota)),
            ),
        ),
    )
    wynik = WynikRozliczenia(pozycja_id=poz.id, dekret_id=dekret.id, roznica=kwota)
    zapisz_obliczenie(
        k.conn,
        roznica,
        rodzaj=_ROZNICA,
        okres=okres_obrotowy(k, naglowek.okres_obrotowy_id).okres,
        teraz=k.zegar.teraz(),
    )
    dziennik.zapisz(k, "ksiegi.inwentaryzacja_rozlicz", "inwentaryzacja_pozycja", poz.id, None, wynik)
    return wynik


def _stornuj_w_transakcji(k: Kontekst, p: StornujInwentaryzacje) -> int:
    naglowek = _sprawdz_do_storna(k, p)
    storno_id = stornuj(
        k.conn, "inwentaryzacja", naglowek.id, naglowek={}, powod=p.powod.strip(), teraz=k.zegar.teraz()
    )
    dziennik.zapisz(k, "ksiegi.inwentaryzacja_stornuj", "inwentaryzacja", storno_id, None, p)
    return storno_id


def _sprawdz_do_storna(k: Kontekst, p: StornujInwentaryzacje) -> WierszNaglowka:
    naglowek = _czynna(k, p.inwentaryzacja_id)
    if not p.powod.strip():
        raise Odmowa("ksiegi.storno_bez_powodu", "Storno wymaga powodu.", "Wpisz powód storna.", pole="powod")
    dekrety = dekrety_okresu(k, naglowek.okres_obrotowy_id)
    for poz in baza_inwentaryzacja.pozycje(k.conn, naglowek.id):
        czynny = czynny_dekret(dekrety, f"INW/{poz.id}")
        if czynny is not None:
            raise Odmowa(
                "ksiegi.inwentaryzacja_rozliczona",
                "Różnica z tej inwentaryzacji jest zaksięgowana.",
                f"Najpierw wystornuj dekret {czynny.numer}.",
                pole="inwentaryzacja_id",
            )
    return naglowek


def _sprawdz_pozycje(
    k: Kontekst, p: ZapiszInwentaryzacje, i: int, poz: PozycjaInwentaryzacji, zdarzenie: date, nastepny: date
) -> Obliczenie:
    try:
        konto_planu(k, poz.konto)
    except Odmowa as blad:
        raise blad.z_polem(f"pozycje.{i}.konto") from None
    obl = _inwentaryzacja(
        k,
        DaneInwentaryzacji(
            rodzaj=poz.rodzaj,
            powod=p.powod,
            data_zdarzenia=zdarzenie,
            nastepny_dzien_bilansowy=nastepny,
            data_poprzedniej=baza_inwentaryzacja.ostatni_dzien(k.conn, _nazwa(poz.rodzaj)),
            metoda_podstawowa_niemozliwa=p.metoda_podstawowa_niemozliwa,
        ),
    )
    dzien = _data(obl, "dzien_inwentaryzacji")
    if poz.wylaczone_z_okna:
        # Składnik spoza okna liczy się tylko na dzień inwentaryzacji, bo jego stan nie zmienia się w ciągu roku.
        od = do = dzien
    else:
        od, do = _data(obl, "rozpocznij_od"), _data(obl, "zakoncz_do")
    if not od <= poz.data_spisu <= do:
        raise Odmowa(
            "ksiegi.inwentaryzacja_poza_oknem",
            f"Spis z dnia {poz.data_spisu:%d.%m.%Y} jest poza dozwolonym okresem.",
            f"Podaj datę od {od:%d.%m.%Y} do {do:%d.%m.%Y}.",
            pole=f"pozycje.{i}.data_spisu",
        )
    return obl


def _sprawdz_zestaw(p: ZapiszInwentaryzacje) -> None:
    # Stan księgowy to saldo całego konta, więc dwie pozycje na jednym koncie dałyby dwa razy ten sam stan.
    widziane: set[str] = set()
    for i, poz in enumerate(p.pozycje):
        if poz.konto in widziane:
            raise Odmowa(
                "ksiegi.konto_powtorzone",
                "To konto jest już w spisie.",
                "Połącz pozycje albo załóż konta analityczne.",
                pole=f"pozycje.{i}.konto",
            )
        widziane.add(poz.konto)
    for i, poz in enumerate(p.pozycje):
        if poz.zwiekszenia < 0:
            raise Odmowa(
                "ksiegi.ruch_ujemny",
                "Ta kwota nie może być ujemna.",
                "Wpisz przychód jako zwiększenie, a rozchód jako zmniejszenie.",
                pole=f"pozycje.{i}.zwiekszenia",
            )
        if poz.zmniejszenia < 0:
            raise Odmowa(
                "ksiegi.ruch_ujemny",
                "Ta kwota nie może być ujemna.",
                "Wpisz przychód jako zwiększenie, a rozchód jako zmniejszenie.",
                pole=f"pozycje.{i}.zmniejszenia",
            )


def _dzien_zdarzenia(p: ZapiszInwentaryzacje, koniec: date) -> date:
    if p.data_zdarzenia is not None:
        return p.data_zdarzenia
    if p.powod is PowodInwentaryzacji.KONIEC_ROKU:
        return koniec
    raise Odmowa(
        "ksiegi.brak_daty_zdarzenia",
        "Brakuje dnia zdarzenia.",
        "Podaj dzień zakończenia działalności, otwarcia likwidacji albo ogłoszenia upadłości.",
        pole="data_zdarzenia",
    )


def _rodzaj_zapisu(k: Kontekst, okres_id: int, powod: PowodInwentaryzacji) -> tuple[str, int | None, str | None]:
    # Spis po wystornowanym spisie tego powodu jest poprawką: wskazuje go i przejmuje powód storna.
    storno = baza_inwentaryzacja.ostatnie_storno(k.conn, okres_id, powod.name.lower())
    if storno is None:
        return "pierwotny", None, None
    return "poprawka", storno.koryguje_id, storno.powod_korekty


def _stan_ksiegowy(zs: KontoZSaldem, strona: Strona) -> Decimal:
    # Saldo liczy się po stronie pozycji, a saldo przeciwnej strony odejmuje się ze znakiem minus.
    return zs.saldo_wn - zs.saldo_ma if strona is Strona.WN else zs.saldo_ma - zs.saldo_wn


def _roznica(
    k: Kontekst,
    data_spisu: date,
    dzien: date,
    stwierdzony: Decimal,
    zwiekszenia: Decimal,
    zmniejszenia: Decimal,
    ksiegowy: Decimal,
) -> Obliczenie:
    dane = DaneRoznicy(
        data_spisu=data_spisu,
        dzien=dzien,
        stan_stwierdzony=stwierdzony,
        zwiekszenia=zwiekszenia,
        zmniejszenia=zmniejszenia,
        stan_ksiegowy=ksiegowy,
    )
    return policz(WYBOR_ROZNICA, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _roznica_zapisana(k: Kontekst, poz: WierszPozycji, dzien: date) -> Obliczenie:
    return _roznica(
        k,
        poz.data_spisu,
        dzien,
        z_groszy(poz.stan_stwierdzony_gr),
        z_groszy(poz.zwiekszenia_gr),
        z_groszy(poz.zmniejszenia_gr),
        z_groszy(poz.stan_ksiegowy_gr),
    )


def _inwentaryzacja(k: Kontekst, d: DaneInwentaryzacji) -> Obliczenie:
    return policz(
        WYBOR_INWENTARYZACJA, d, cechy=k.firma.na_dzien(d.data_zdarzenia), na_dzien=d.data_zdarzenia, przepisy=k.przepisy
    )


def _naglowek(k: Kontekst, inwentaryzacja_id: int) -> WierszNaglowka:
    wiersz = baza_inwentaryzacja.naglowek(k.conn, inwentaryzacja_id)
    if wiersz is None:
        raise Odmowa(
            "ksiegi.brak_inwentaryzacji",
            "Nie ma takiej inwentaryzacji.",
            "Wybierz spis z planu inwentaryzacji.",
            pole="inwentaryzacja_id",
        )
    return wiersz


def _czynna(k: Kontekst, inwentaryzacja_id: int) -> WierszNaglowka:
    wiersz = _naglowek(k, inwentaryzacja_id)
    if wiersz.rodzaj_zapisu == "storno" or baza_inwentaryzacja.storno_dla(k.conn, wiersz.id) is not None:
        raise Odmowa(
            "ksiegi.inwentaryzacja_nieczynna",
            "Ta inwentaryzacja jest już wystornowana.",
            "Zapisz inwentaryzację ponownie.",
            pole="inwentaryzacja_id",
        )
    return wiersz


def _pozycja(k: Kontekst, pozycja_id: int) -> WierszPozycji:
    wiersz = baza_inwentaryzacja.pozycja(k.conn, pozycja_id)
    if wiersz is None:
        raise Odmowa(
            "ksiegi.brak_pozycji_inwentaryzacji",
            "Nie ma takiej pozycji spisu.",
            "Wybierz pozycję z inwentaryzacji.",
            pole="pozycja_id",
        )
    return wiersz


def _konto_rozliczenia(k: Kontekst, numer: str) -> None:
    try:
        konto_planu(k, numer)
    except Odmowa as blad:
        raise blad.z_polem("konto_rozliczenia") from None


def _przeciwna(strona: Strona) -> Strona:
    return Strona.MA if strona is Strona.WN else Strona.WN


def _nazwa(rodzaj: RodzajSkladnika) -> str:
    # Nazwa w bazie to nazwa wyliczenia małymi literami, bo tak zapisuje ją CHECK w tabeli.
    return rodzaj.name.lower()


def _wartosc(obl: Obliczenie) -> Decimal:
    return obl.kwota("roznica").wartosc


def _ustalenie(obl: Obliczenie, klucz: str) -> date | bool | str:
    return obl.ustalenie(klucz).wartosc


def _tekst(obl: Obliczenie, klucz: str) -> str:
    wartosc = _ustalenie(obl, klucz)
    if not isinstance(wartosc, str):
        raise TypeError(f"Ustalenie {klucz} nie jest tekstem.")
    return wartosc


def _data(obl: Obliczenie, klucz: str) -> date:
    wartosc = _ustalenie(obl, klucz)
    if not isinstance(wartosc, date):
        raise TypeError(f"Ustalenie {klucz} nie jest datą.")
    return wartosc


def _prawda(obl: Obliczenie, klucz: str) -> bool:
    wartosc = _ustalenie(obl, klucz)
    if not isinstance(wartosc, bool):
        raise TypeError(f"Ustalenie {klucz} nie jest wartością prawda albo fałsz.")
    return wartosc
