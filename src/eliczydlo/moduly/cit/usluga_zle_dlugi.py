"""Usługa ulgi na złe długi CIT (art. 18f): odpowiedzi i wpisy, korekta roku i zaliczki, zatwierdzenie rozliczenia."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from eliczydlo.moduly.cit.dane_roznice import ZrodloPrzychodow
from eliczydlo.moduly.cit.dane_zle_dlugi import (
    CofnijZlyDlug,
    DaneZlychDlugow,
    KandydatZlegoDlugu,
    ListaZlychDlugow,
    PokazZleDlugi,
    PowrotZlegoDlugu,
    PozycjaZlegoDlugu,
    ResztaZlegoDlugu,
    StronaDlugu,
    UjmijZlyDlug,
)
from eliczydlo.moduly.cit.reguly_zle_dlugi import WYBOR_ZLE_DLUGI_ROK, WYBOR_ZLE_DLUGI_ZALICZKA
from eliczydlo.moduly.cit.usluga_rok import data_zlozenia_zeznania, rok_podatkowy, termin_zeznania
from eliczydlo.moduly.ksiegi.dane_dekret import Strona
from eliczydlo.moduly.ksiegi.dane_rozrachunki import RozrachunekZWplatami
from eliczydlo.moduly.ksiegi.usluga import rozrachunki_z_wplatami
from eliczydlo.moduly.rdzen.usluga import kontrahent
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza import zapis
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze, z_groszy
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "cit_zly_dlug"
_OP_UJMIJ = "cit.zly_dlug_ujmij"
_OP_COFNIJ = "cit.zly_dlug_cofnij"
_OP_ROZLICZ = "cit.zly_dlug_rozlicz"
_POWOD_PONOWNEGO = "Ponowne zatwierdzenie roku."

# Grupy wierszy odliczających. Nazwy są tylko do podziału w pamięci, w bazie zapisuje się etap.
_GRUPA_RESZTA = "reszta"
_GRUPA_POWROT_DLUZNIKA = "powrot_dluznika"
_GRUPA_BIEZACA = "biezaca"
# Kolejność, w jakiej odliczona kwota wypełnia grupy (ustawa jej nie podaje, patrz opis kroku).
_KOLEJNOSC_GRUP: dict[str, int] = {_GRUPA_RESZTA: 0, _GRUPA_POWROT_DLUZNIKA: 1, _GRUPA_BIEZACA: 2}

KODY_ODMOW: tuple[str, ...] = (
    "cit.zly_dlug_brak_danych_dokumentu",
    "cit.zly_dlug_rok_zamkniety",
    "cit.zly_dlug_brak_rozrachunku",
    "cit.zly_dlug_brak_wpisu",
)

ZRODLA_ZLYCH_DLUGOW: tuple[ZrodloPrzychodow, ...] = (ZrodloPrzychodow.INNE, ZrodloPrzychodow.KAPITALOWE)

type Wiersz = dict[str, int | str | None]


@dataclass(frozen=True, slots=True)
class _Odpowiedz:
    # NULL w bazie to brak odpowiedzi, a nie „nie”, więc zostaje None i reguła odmawia.
    postepowanie: bool | None
    opodatkowana_w_polsce: bool | None
    w_kosztach_inaczej: bool
    wybrana: bool
    data_dokumentu: date | None
    kwota_ujeta_gr: int | None


@dataclass(frozen=True, slots=True)
class _Dane:
    dane: DaneZlychDlugow
    # Rok powstania każdego powrotu, w kolejności `dane.powroty`.
    lata_powrotow: tuple[int, ...]
    # Nieuregulowane na koniec okresu, po rozrachunku.
    na_koniec: dict[int, Decimal]
    odpowiedzi: dict[int, _Odpowiedz]


@dataclass(frozen=True, slots=True)
class _Odliczane:
    # Wiersz, który odlicza kwotę roku. `kwota_gr` to najwyższa kwota, jaką można odliczyć z tego wiersza.
    rozrachunek_id: int
    grupa: str
    rok: int
    kwota_gr: int
    wiersz: Wiersz


@dataclass(frozen=True, slots=True)
class _Plan:
    # Wiersze roku, które nic nie odliczają: powroty i ujęcia dłużnika.
    inne: tuple[Wiersz, ...]
    # Wiersze odliczające, posortowane w kolejności podziału.
    odliczane: tuple[_Odliczane, ...]
    # Najwyższa kwota, jaką źródło może odliczyć w roku, w groszach.
    pojemnosc: int


def _iso(dzien: date) -> str:
    return dzien.isoformat()


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str | None) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole)


def _tak_nie(wartosc: bool | None) -> int | None:
    return None if wartosc is None else int(wartosc)


def _sprawdz_rok_otwarty(k: Kontekst, rok: Okres) -> None:
    if data_zlozenia_zeznania(k, rok) is not None:
        raise _odmowa(
            "cit.zly_dlug_rok_zamkniety",
            "Rok jest zamknięty, ulgi nie można zmienić.",
            "Skoryguj zeznanie za ten rok.",
            "okres",
        )


def _strona(strona: Strona) -> StronaDlugu:
    return StronaDlugu.WIERZYCIEL if strona is Strona.WN else StronaDlugu.DLUZNIK


def _nieuregulowane(r: RozrachunekZWplatami, dzien: date) -> Decimal:
    wplacono = sum((w.kwota for w in r.wplaty if w.dzien <= dzien), Decimal(0))
    return max(Decimal(0), r.kwota - wplacono)


def _dzien_90(k: Kontekst, termin: date, na_dzien: date) -> date:
    # Ustawa liczy od dnia następnego po terminie, więc 90. dzień to termin plus 90 dni (art. 18f ust. 11).
    dni = k.przepisy.wartosc("cit.zle_dlugi_dni", na_dzien)
    return termin + timedelta(days=int(dni.wartosc))


def _blokuje_rok(dzien_90: date, okres: Okres, ma_wczesniejszy_wpis: bool) -> bool:
    # Brak odpowiedzi blokuje rok tylko wtedy, gdy 90. dzień przypada w okresie albo rozrachunek ma wpis z wcześniejszego roku.
    return okres.od <= dzien_90 <= okres.do or ma_wczesniejszy_wpis


def _uwaga_starszego(r: RozrachunekZWplatami, dzien_90: date) -> str:
    numer = r.numer_dokumentu or str(r.id)
    return f"Rozrachunek {numer} ma 90. dzień w {dzien_90.year} r. i nie ma odpowiedzi; nie wpływa na ten rok."


def _rozliczone_wczesniej(k: Kontekst, okres: Okres) -> frozenset[int]:
    wiersze = k.conn.execute(
        f"SELECT DISTINCT z.rozrachunek_id FROM {sql_czynne(_TABELA)} AS z WHERE z.okres_do < ?",
        (_iso(okres.od),),
    ).fetchall()
    return frozenset(int(rid) for (rid,) in wiersze)


def _odpowiedzi(k: Kontekst, okres: Okres, zrodlo: ZrodloPrzychodow) -> dict[int, _Odpowiedz]:
    wiersze = k.conn.execute(
        "SELECT z.rozrachunek_id, z.postepowanie, z.opodatkowana_w_polsce, z.w_kosztach_inaczej, z.wybrana, "
        f"z.data_dokumentu, z.kwota_ujeta_gr FROM {sql_czynne(_TABELA)} AS z "
        "WHERE z.etap = 'odpowiedz' AND z.okres_od = ? AND z.okres_do = ? AND z.zrodlo = ?",
        (_iso(okres.od), _iso(okres.do), zrodlo.value),
    ).fetchall()
    return {
        int(rid): _Odpowiedz(
            postepowanie=None if pos is None else bool(pos),
            opodatkowana_w_polsce=None if opod is None else bool(opod),
            w_kosztach_inaczej=bool(wkos),
            wybrana=bool(wyb),
            data_dokumentu=None if dok is None else date.fromisoformat(str(dok)),
            kwota_ujeta_gr=None if kwota is None else int(kwota),
        )
        for rid, pos, opod, wkos, wyb, dok, kwota in wiersze
    }


def _dzien_oceny_roku(k: Kontekst, rok: Okres) -> date:
    zlozono = data_zlozenia_zeznania(k, rok)
    return zlozono if zlozono is not None else termin_zeznania(k, rok).dzien


def _pozycja(k: Kontekst, r: RozrachunekZWplatami, odp: _Odpowiedz | None, dzien_oceny: date) -> PozycjaZlegoDlugu:
    data_dokumentu = r.data_dokumentu
    if data_dokumentu is None and odp is not None:
        data_dokumentu = odp.data_dokumentu
    if data_dokumentu is None:
        raise _odmowa(
            "cit.zly_dlug_brak_danych_dokumentu",
            "Pozycja z bilansu otwarcia nie ma faktury.",
            "Podaj datę dokumentu i kwotę ujętą w przychodach albo kosztach.",
            "data_dokumentu",
        )
    kwota_ujeta = r.kwota_ujeta
    if kwota_ujeta is None and odp is not None and odp.kwota_ujeta_gr is not None:
        kwota_ujeta = z_groszy(odp.kwota_ujeta_gr)
    if kwota_ujeta is None:
        raise _odmowa(
            "cit.zly_dlug_brak_danych_dokumentu",
            "Pozycja z bilansu otwarcia nie ma faktury.",
            "Podaj datę dokumentu i kwotę ujętą w przychodach albo kosztach.",
            "kwota_ujeta",
        )
    if r.termin is None:
        raise ValueError("Rozrachunek bez terminu nie trafia do ulgi.")
    powiazany = None if r.kontrahent_id is None else kontrahent(k, r.kontrahent_id).powiazany
    return PozycjaZlegoDlugu(
        rozrachunek_id=r.id,
        strona=_strona(r.strona),
        kwota_ujeta=kwota_ujeta,
        kwota_transakcji=r.kwota,
        nieuregulowane=_nieuregulowane(r, dzien_oceny),
        termin=r.termin,
        data_dokumentu=data_dokumentu,
        powiazany=powiazany,
        postepowanie=None if odp is None else odp.postepowanie,
        opodatkowana_w_polsce=None if odp is None else odp.opodatkowana_w_polsce,
        w_kosztach_inaczej=False if odp is None else odp.w_kosztach_inaczej,
        wybrana=False if odp is None else odp.wybrana,
    )


def _historia(
    k: Kontekst, okres: Okres, zrodlo: ZrodloPrzychodow, na_koniec: dict[int, Decimal]
) -> tuple[tuple[PowrotZlegoDlugu, ...], tuple[int, ...], tuple[ResztaZlegoDlugu, ...]]:
    """Powroty z poprzedniego roku i reszty z wcześniejszych lat, z wierszy czynnych przed okresem."""
    poprzedni_koniec = okres.od - timedelta(days=1)
    wiersze = k.conn.execute(
        "SELECT z.id, z.rozrachunek_id, z.etap, z.strona, z.rok_powstania, z.kwota_gr, z.uzyto_gr, "
        f"z.okres_do, z.podstawa_korekty_gr FROM {sql_czynne(_TABELA)} AS z "
        "WHERE z.zrodlo = ? AND z.etap IN ('dzien_90', 'reszta') AND z.okres_do < ? "
        "ORDER BY z.okres_do, z.rozrachunek_id, z.id",
        (zrodlo.value, _iso(okres.od)),
    ).fetchall()

    # Powrót powstaje tylko z wierszy poprzedniego roku. Dłużnik odlicza się z ujęcia (pełna kwota), wierzyciel z części odliczonej.
    powroty: list[PowrotZlegoDlugu] = []
    lata: list[int] = []
    for _id, rid, etap, strona_tekst, rok_pow, kwota, uzyto, okres_do, podstawa in wiersze:
        strona = StronaDlugu(str(strona_tekst))
        if str(okres_do) != _iso(poprzedni_koniec) or podstawa is None:
            continue
        if strona is StronaDlugu.DLUZNIK and etap == "reszta":
            continue
        skorygowano = int(kwota) if strona is StronaDlugu.DLUZNIK else int(uzyto or 0)
        if skorygowano <= 0:
            continue
        podstawa_zl = z_groszy(int(podstawa))
        # Uregulowano = nieuregulowane na dzień oceny roku korekty minus to, co zostało nieuregulowane na koniec okresu.
        uregulowano = max(Decimal(0), podstawa_zl - na_koniec.get(int(rid), Decimal(0)))
        powroty.append(
            PowrotZlegoDlugu(
                rozrachunek_id=int(rid),
                strona=strona,
                skorygowano=z_groszy(skorygowano),
                podstawa_korekty=podstawa_zl,
                uregulowano=uregulowano,
            )
        )
        lata.append(int(rok_pow))

    # Reszta to kwota minus użyte w ostatnim czynnym wierszu tego samego rozrachunku, strony i roku powstania.
    # Ujęcie dłużnika nie niesie reszty, bo jego kwota jest już w całości odliczona albo doliczona.
    ostatnie: dict[tuple[int, str, int], tuple[object, ...]] = {}
    for wiersz in wiersze:
        _id, rid, etap, strona_tekst, rok_pow, _kwota, _uzyto, _okres_do, _podstawa = wiersz
        if etap == "dzien_90" and strona_tekst == StronaDlugu.DLUZNIK.value:
            continue
        ostatnie[(int(rid), str(strona_tekst), int(rok_pow))] = wiersz
    reszty: list[ResztaZlegoDlugu] = []
    for (rid, strona_tekst, rok_pow), wiersz in sorted(ostatnie.items()):
        _id, _rid, _etap, _strona, _rok, kwota, uzyto, _okres_do, podstawa = wiersz
        reszta_gr = int(str(kwota)) - int(str(uzyto or 0))
        if reszta_gr <= 0 or podstawa is None:
            continue
        reszty.append(
            ResztaZlegoDlugu(
                rozrachunek_id=rid,
                strona=StronaDlugu(strona_tekst),
                koniec_roku_powstania=date(rok_pow, 12, 31),
                reszta=z_groszy(reszta_gr),
                podstawa_korekty=z_groszy(int(str(podstawa))),
                nieuregulowane=na_koniec.get(rid, Decimal(0)),
            )
        )
    return tuple(powroty), tuple(lata), tuple(reszty)


def _dane(k: Kontekst, okres: Okres, dzien_oceny: date, zrodlo: ZrodloPrzychodow) -> _Dane:
    rozrachunki = rozrachunki_z_wplatami(k, dzien_oceny)
    odpowiedzi = _odpowiedzi(k, okres, zrodlo)
    wczesniej = _rozliczone_wczesniej(k, okres)
    na_koniec = {r.id: _nieuregulowane(r, okres.do) for r in rozrachunki}
    pozycje: list[PozycjaZlegoDlugu] = []
    for r in rozrachunki:
        if r.termin is None or r.termin > okres.do:
            continue
        odp = odpowiedzi.get(r.id)
        # Rozrachunek bez wpisu należy do źródła „inne”, bo tam trafia każdy nowy dług.
        if odp is None and zrodlo is not ZrodloPrzychodow.INNE:
            continue
        dzien_90 = _dzien_90(k, r.termin, okres.do)
        if odp is None and not _blokuje_rok(dzien_90, okres, r.id in wczesniej):
            continue
        pozycje.append(_pozycja(k, r, odp, dzien_oceny))
    powroty, lata, reszty = _historia(k, okres, zrodlo, na_koniec)
    dane = DaneZlychDlugow(
        poczatek_roku=okres.od,
        koniec_okresu=okres.do,
        dzien_oceny=dzien_oceny,
        pozycje=tuple(pozycje),
        powroty=powroty,
        reszty=reszty,
    )
    return _Dane(dane=dane, lata_powrotow=lata, na_koniec=na_koniec, odpowiedzi=odpowiedzi)


def korekta_zlych_dlugow(
    k: Kontekst, okres: Okres, rok: Okres, dzien_oceny: date, na_zaliczke: bool, zrodlo: ZrodloPrzychodow
) -> Obliczenie:
    """Pełne kwoty ulgi z wyboru roku albo zaliczki. Limit do dochodu robi usługa roku, nie ta funkcja."""
    dane = _dane(k, okres, dzien_oceny, zrodlo).dane
    wybor = WYBOR_ZLE_DLUGI_ZALICZKA if na_zaliczke else WYBOR_ZLE_DLUGI_ROK
    return policz(wybor, dane, cechy=k.firma.na_dzien(rok.do), na_dzien=rok.do, przepisy=k.przepisy)


def podziel_odliczenie(odliczono: int, kwoty: tuple[int, ...]) -> tuple[int, ...]:
    """Dzieli odliczoną sumę po kolei na kwoty grup, od pierwszej. Sumy ponad kwoty grup nie przydziela."""
    pozostalo = odliczono
    wynik: list[int] = []
    for kwota in kwoty:
        czesc = min(kwota, max(pozostalo, 0))
        wynik.append(czesc)
        pozostalo -= czesc
    return tuple(wynik)


def rozloz_odliczenie(odliczono: Mapping[ZrodloPrzychodow, int], pojemnosci: Mapping[ZrodloPrzychodow, int]) -> dict[ZrodloPrzychodow, int]:
    """Kwota odliczona z każdego źródła idzie najpierw na jego pozycje. Nadwyżka jednego źródła przechodzi na pozycje drugiego (ust. 1a)."""
    przydzial = {z: min(odliczono[z], pojemnosci[z]) for z in ZRODLA_ZLYCH_DLUGOW}
    nadwyzka = sum(odliczono[z] - przydzial[z] for z in ZRODLA_ZLYCH_DLUGOW)
    wynik = dict(przydzial)
    for z in ZRODLA_ZLYCH_DLUGOW:
        dolozone = min(pojemnosci[z] - przydzial[z], nadwyzka)
        wynik[z] += dolozone
        nadwyzka -= dolozone
    return wynik


def _okres_zrodlo(rok: Okres, zrodlo: ZrodloPrzychodow) -> Wiersz:
    return {"okres_od": _iso(rok.od), "okres_do": _iso(rok.do), "zrodlo": zrodlo.value}


def _wiersz_dzien_90(dane: _Dane, baza: Wiersz, p: PozycjaZlegoDlugu, kwota_gr: int, rok: Okres) -> Wiersz:
    odp = dane.odpowiedzi.get(p.rozrachunek_id)
    return {
        **baza,
        "rozrachunek_id": p.rozrachunek_id,
        "strona": p.strona.value,
        "etap": "dzien_90",
        "rok_powstania": rok.od.year,
        "kwota_gr": kwota_gr,
        "uzyto_gr": None,
        "podstawa_korekty_gr": na_grosze(p.nieuregulowane),
        "postepowanie": _tak_nie(p.postepowanie),
        "opodatkowana_w_polsce": _tak_nie(p.opodatkowana_w_polsce),
        "w_kosztach_inaczej": int(p.w_kosztach_inaczej),
        "wybrana": int(p.wybrana),
        "data_dokumentu": _iso(p.data_dokumentu),
        "kwota_ujeta_gr": None if odp is None or odp.kwota_ujeta_gr is None else odp.kwota_ujeta_gr,
    }


def _plan(k: Kontekst, rok: Okres, dzien_oceny: date, zrodlo: ZrodloPrzychodow) -> _Plan:
    dane = _dane(k, rok, dzien_oceny, zrodlo)
    wynik = policz(WYBOR_ZLE_DLUGI_ROK, dane.dane, cechy=k.firma.na_dzien(rok.do), na_dzien=rok.do, przepisy=k.przepisy)
    baza = _okres_zrodlo(rok, zrodlo)
    inne: list[Wiersz] = []
    odliczane: list[_Odliczane] = []

    for j, p in enumerate(dane.dane.powroty):
        kwota = na_grosze(wynik.kwota(f"powrot.{j}").wartosc)
        inne.append(
            {
                **baza,
                "rozrachunek_id": p.rozrachunek_id,
                "strona": p.strona.value,
                "etap": "rozliczenie",
                "rok_powstania": dane.lata_powrotow[j],
                "kwota_gr": kwota,
                "uzyto_gr": None,
                "podstawa_korekty_gr": na_grosze(p.podstawa_korekty),
            }
        )
        # Powrót dłużnika odlicza się razem z resztami. Niewykorzystana część wchodzi do reszty z rokiem zapłaty.
        if p.strona is StronaDlugu.DLUZNIK and kwota > 0:
            odliczane.append(
                _Odliczane(
                    rozrachunek_id=p.rozrachunek_id,
                    grupa=_GRUPA_POWROT_DLUZNIKA,
                    rok=rok.od.year,
                    kwota_gr=kwota,
                    wiersz={
                        **baza,
                        "rozrachunek_id": p.rozrachunek_id,
                        "strona": p.strona.value,
                        "etap": "reszta",
                        "rok_powstania": rok.od.year,
                        "kwota_gr": kwota,
                        "uzyto_gr": None,
                        "podstawa_korekty_gr": na_grosze(p.podstawa_korekty),
                    },
                )
            )

    for j, r in enumerate(dane.dane.reszty):
        kwota = na_grosze(wynik.kwota(f"reszta_z_lat.{j}").wartosc)
        odliczane.append(
            _Odliczane(
                rozrachunek_id=r.rozrachunek_id,
                grupa=_GRUPA_RESZTA,
                rok=r.koniec_roku_powstania.year,
                kwota_gr=kwota,
                wiersz={
                    **baza,
                    "rozrachunek_id": r.rozrachunek_id,
                    "strona": r.strona.value,
                    "etap": "reszta",
                    "rok_powstania": r.koniec_roku_powstania.year,
                    "kwota_gr": na_grosze(r.reszta),
                    "uzyto_gr": None,
                    "podstawa_korekty_gr": na_grosze(r.podstawa_korekty),
                },
            )
        )

    for i, p in enumerate(dane.dane.pozycje):
        kwota = na_grosze(wynik.kwota(f"kwota.{i}").wartosc)
        if kwota <= 0:
            continue
        wiersz = _wiersz_dzien_90(dane, baza, p, kwota, rok)
        if p.strona is StronaDlugu.WIERZYCIEL:
            odliczane.append(
                _Odliczane(
                    rozrachunek_id=p.rozrachunek_id,
                    grupa=_GRUPA_BIEZACA,
                    rok=rok.od.year,
                    kwota_gr=kwota,
                    wiersz=wiersz,
                )
            )
        else:
            # Ujęcie dłużnika nie odlicza się: to zwiększenie podstawy, więc zostaje poza podziałem.
            inne.append(wiersz)

    posortowane = tuple(sorted(odliczane, key=lambda o: (_KOLEJNOSC_GRUP[o.grupa], o.rok, o.rozrachunek_id)))
    return _Plan(
        inne=tuple(inne),
        odliczane=posortowane,
        pojemnosc=sum(o.kwota_gr for o in posortowane),
    )


def _zapisz(k: Kontekst, wiersz: Wiersz) -> None:
    wid = zapis.dodaj_zapis(k.conn, _TABELA, wiersz, teraz=k.zegar.teraz())
    dziennik.zapisz(k, _OP_ROZLICZ, _TABELA, wid, None, wiersz)


def _zapisz_zrodlo(k: Kontekst, plan: _Plan, odliczono_gr: int) -> None:
    udzialy = podziel_odliczenie(odliczono_gr, tuple(o.kwota_gr for o in plan.odliczane))
    for wiersz in plan.inne:
        _zapisz(k, wiersz)
    for o, uzyto in zip(plan.odliczane, udzialy, strict=True):
        # Reszta bez użycia nie tworzy wiersza: ostatni czynny wiersz nadal niesie tę samą resztę.
        if o.grupa == _GRUPA_RESZTA and uzyto == 0:
            continue
        _zapisz(k, {**o.wiersz, "uzyto_gr": uzyto})


def _cofnij_rok(k: Kontekst, rok: Okres) -> None:
    wiersze = k.conn.execute(
        f"SELECT z.id FROM {sql_czynne(_TABELA)} AS z WHERE z.okres_od = ? AND z.okres_do = ? "
        "AND z.etap IN ('dzien_90', 'reszta', 'rozliczenie') ORDER BY z.id",
        (_iso(rok.od), _iso(rok.do)),
    ).fetchall()
    for (wid,) in wiersze:
        zapis.cofnij(k.conn, _TABELA, int(wid), powod=_POWOD_PONOWNEGO, teraz=k.zegar.teraz())
        dziennik.zapisz(k, _OP_ROZLICZ, _TABELA, int(wid), None, None, powod=_POWOD_PONOWNEGO)


def zapisz_rozliczenie_zlych_dlugow(k: Kontekst, rok: Okres, odliczono: Mapping[ZrodloPrzychodow, Decimal]) -> None:
    """Zapisuje ujęcia 90. dnia, reszty i powroty roku. W transakcji wołającego, przy zatwierdzeniu zeznania.

    `odliczono` to kwota faktycznie odliczona w zeznaniu na każde źródło, po limicie do dochodu (N09-1-4).
    Brak źródła w słowniku to błąd programu, nie zero.
    """
    gr = {z: na_grosze(odliczono[z]) for z in ZRODLA_ZLYCH_DLUGOW}
    if any(kwota < 0 for kwota in gr.values()):
        raise ValueError("Odliczona kwota złych długów nie może być ujemna.")
    _cofnij_rok(k, rok)
    dzien_oceny = _dzien_oceny_roku(k, rok)
    plany = {z: _plan(k, rok, dzien_oceny, z) for z in ZRODLA_ZLYCH_DLUGOW}
    przydzial = rozloz_odliczenie(gr, {z: plan.pojemnosc for z, plan in plany.items()})
    for z, plan in plany.items():
        _zapisz_zrodlo(k, plan, przydzial[z])


def ujmij_zly_dlug(k: Kontekst, p: UjmijZlyDlug) -> int:
    with transakcja(k.conn):
        _sprawdz_rok_otwarty(k, rok_podatkowy(k, p.okres.do))
        rozrachunek = _rozrachunek(k, p.rozrachunek_id, p.okres.do)
        data_dokumentu = rozrachunek.data_dokumentu if rozrachunek.data_dokumentu is not None else p.data_dokumentu
        kwota_ujeta = rozrachunek.kwota_ujeta if rozrachunek.kwota_ujeta is not None else p.kwota_ujeta
        if data_dokumentu is None:
            raise _odmowa(
                "cit.zly_dlug_brak_danych_dokumentu",
                "Pozycja z bilansu otwarcia nie ma faktury.",
                "Podaj datę dokumentu i kwotę ujętą w przychodach albo kosztach.",
                "data_dokumentu",
            )
        if kwota_ujeta is None:
            raise _odmowa(
                "cit.zly_dlug_brak_danych_dokumentu",
                "Pozycja z bilansu otwarcia nie ma faktury.",
                "Podaj datę dokumentu i kwotę ujętą w przychodach albo kosztach.",
                "kwota_ujeta",
            )
        naglowek: Wiersz = {
            "rozrachunek_id": p.rozrachunek_id,
            "strona": _strona(rozrachunek.strona).value,
            "etap": "odpowiedz",
            "okres_od": _iso(p.okres.od),
            "okres_do": _iso(p.okres.do),
            "zrodlo": p.zrodlo.value,
            "postepowanie": _tak_nie(p.postepowanie),
            "opodatkowana_w_polsce": _tak_nie(p.opodatkowana_w_polsce),
            "w_kosztach_inaczej": int(p.w_kosztach_inaczej),
            "wybrana": int(p.wybrana),
            "data_dokumentu": _iso(data_dokumentu),
            "kwota_ujeta_gr": na_grosze(kwota_ujeta),
        }
        wid = zapis.dodaj_zapis(k.conn, _TABELA, naglowek, teraz=k.zegar.teraz())
        dziennik.zapisz(k, _OP_UJMIJ, _TABELA, wid, None, naglowek)
        return wid


def _rozrachunek(k: Kontekst, rozrachunek_id: int, do: date) -> RozrachunekZWplatami:
    for r in rozrachunki_z_wplatami(k, do):
        if r.id == rozrachunek_id:
            return r
    raise _odmowa(
        "cit.zly_dlug_brak_rozrachunku",
        "Nie ma takiego rozrachunku.",
        "Podaj numer rozrachunku z listy kandydatów.",
        "rozrachunek_id",
    )


def cofnij_zly_dlug(k: Kontekst, p: CofnijZlyDlug) -> None:
    with transakcja(k.conn):
        wiersz = k.conn.execute(
            f"SELECT z.okres_od, z.etap FROM {sql_czynne(_TABELA)} AS z WHERE z.id = ?", (p.id,)
        ).fetchone()
        # Cofa się tylko wpis odpowiedzi. Ujęcia i reszty zmienia zatwierdzenie roku, więc ręczne cofnięcie by je rozjechało.
        if wiersz is None or str(wiersz[1]) != "odpowiedz":
            raise _odmowa(
                "cit.zly_dlug_brak_wpisu",
                "Nie ma czynnego wpisu odpowiedzi o tym numerze.",
                "Podaj numer z listy wpisów.",
                "id",
            )
        _sprawdz_rok_otwarty(k, rok_podatkowy(k, date.fromisoformat(str(wiersz[0]))))
        zapis.cofnij(k.conn, _TABELA, p.id, powod=p.powod, teraz=k.zegar.teraz())
        dziennik.zapisz(k, _OP_COFNIJ, _TABELA, p.id, None, None, powod=p.powod)


def zle_dlugi(k: Kontekst, p: PokazZleDlugi) -> ListaZlychDlugow:
    """Rozrachunki, przy których ulga czeka na wpis odpowiedzi: 90. dzień w okresie albo wpis z lat wcześniejszych."""
    odpowiedzi = frozenset(rid for z in ZRODLA_ZLYCH_DLUGOW for rid in _odpowiedzi(k, p.okres, z))
    wczesniej = _rozliczone_wczesniej(k, p.okres)
    kandydaci: list[KandydatZlegoDlugu] = []
    uwagi: list[str] = []
    for r in rozrachunki_z_wplatami(k, p.okres.do):
        if r.termin is None:
            uwagi.append("Brakuje terminu zapłaty.")
            continue
        if r.termin > p.okres.do or r.id in odpowiedzi:
            continue
        dzien_90 = _dzien_90(k, r.termin, p.okres.do)
        if not _blokuje_rok(dzien_90, p.okres, r.id in wczesniej):
            if dzien_90 < p.okres.od:
                uwagi.append(_uwaga_starszego(r, dzien_90))
            continue
        kandydaci.append(
            KandydatZlegoDlugu(
                rozrachunek_id=r.id,
                kontrahent_id=r.kontrahent_id,
                numer_dokumentu=r.numer_dokumentu,
                strona=_strona(r.strona),
                termin=r.termin,
                dzien_90=dzien_90,
                kwota_ujeta=r.kwota_ujeta,
                nieuregulowane=_nieuregulowane(r, p.okres.do),
                odpowiedzi_pelne=False,
                uwaga=None,
            )
        )
    return ListaZlychDlugow(kandydaci=tuple(kandydaci), uwagi=tuple(dict.fromkeys(uwagi)))
