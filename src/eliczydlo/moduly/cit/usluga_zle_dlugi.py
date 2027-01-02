"""Usługa ulgi na złe długi CIT (art. 18f): odpowiedzi i wpisy, korekta roku i zaliczki, zatwierdzenie rozliczenia."""

from __future__ import annotations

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
from eliczydlo.moduly.rdzen.usluga_kontrahent import kontrahent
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
_POWOD_PONOWNEGO = "Ponowne zatwierdzenie roku."

KODY_ODMOW: tuple[str, ...] = (
    "cit.zly_dlug_brak_danych_dokumentu",
    "cit.zly_dlug_rok_zamkniety",
    "cit.zly_dlug_brak_rozrachunku",
    "cit.zly_dlug_brak_wpisu",
)

ZRODLA_ZLYCH_DLUGOW: tuple[ZrodloPrzychodow, ...] = (ZrodloPrzychodow.INNE, ZrodloPrzychodow.KAPITALOWE)


@dataclass(frozen=True, slots=True)
class _Odpowiedz:
    postepowanie: bool
    opodatkowana_w_polsce: bool
    w_kosztach_inaczej: bool
    wybrana: bool
    data_dokumentu: date | None
    kwota_ujeta_gr: int | None


@dataclass(frozen=True, slots=True)
class _Dane:
    dane: DaneZlychDlugow
    # Rok powstania każdego powrotu, w kolejności `dane.powroty`, do zapisu rozliczenia.
    lata_powrotow: tuple[int, ...]
    # Nieuregulowane na koniec okresu i na dzień oceny, po rozrachunku, do zapisu wierszy.
    na_koniec: dict[int, Decimal]
    # Kwoty z odpowiedzi i wpisów, po rozrachunku, do zapisu wiersza pozycji.
    odpowiedzi: dict[int, _Odpowiedz]


def _iso(dzien: date) -> str:
    return dzien.isoformat()


def _grosze(kwota: Decimal) -> int:
    # Kwota po zaokrągleniu do groszy. Ułamek grosza oznacza błąd programu, więc `na_grosze` nie zaokrągla po cichu.
    return na_grosze(kwota)


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str | None) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole)


def _rok_zamkniety(k: Kontekst, rok: Okres) -> bool:
    return data_zlozenia_zeznania(k, rok) is not None


def _sprawdz_rok_otwarty(k: Kontekst, rok: Okres) -> None:
    if _rok_zamkniety(k, rok):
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


def _dzien_oceny(k: Kontekst, okres: Okres, rok: Okres, na_zaliczke: bool) -> date:
    if na_zaliczke:
        # Termin zaliczki liczy usługa terminów. Import jest tu, bo wołają go tylko obliczenia zaliczki.
        from eliczydlo.moduly.cit.usluga_terminy import termin_zaliczki

        return termin_zaliczki(k, okres, rok).dzien
    zlozono = data_zlozenia_zeznania(k, rok)
    return zlozono if zlozono is not None else termin_zeznania(k, rok).dzien


def _odpowiedzi(k: Kontekst, okres: Okres, zrodlo: ZrodloPrzychodow) -> dict[int, _Odpowiedz]:
    wiersze = k.conn.execute(
        "SELECT z.rozrachunek_id, z.postepowanie, z.opodatkowana_w_polsce, z.w_kosztach_inaczej, z.wybrana, "
        f"z.data_dokumentu, z.kwota_ujeta_gr FROM {sql_czynne(_TABELA)} AS z "
        "WHERE z.etap = 'odpowiedz' AND z.okres_od = ? AND z.okres_do = ? AND z.zrodlo = ?",
        (_iso(okres.od), _iso(okres.do), zrodlo.value),
    ).fetchall()
    return {
        int(rid): _Odpowiedz(
            postepowanie=bool(pos),
            opodatkowana_w_polsce=bool(opod),
            w_kosztach_inaczej=bool(wkos),
            wybrana=bool(wyb),
            data_dokumentu=None if dok is None else date.fromisoformat(str(dok)),
            kwota_ujeta_gr=None if kwota is None else int(kwota),
        )
        for rid, pos, opod, wkos, wyb, dok, kwota in wiersze
    }


def _pozycja(
    k: Kontekst, r: RozrachunekZWplatami, odp: _Odpowiedz | None, dzien_oceny: date
) -> PozycjaZlegoDlugu:
    data_dokumentu = r.data_dokumentu or (odp.data_dokumentu if odp is not None else None)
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
    powroty: list[PowrotZlegoDlugu] = []
    lata: list[int] = []
    for _id, rid, etap, strona_tekst, rok_pow, kwota, uzyto, okres_do, podstawa in wiersze:
        strona = StronaDlugu(str(strona_tekst))
        # Powrót po zapłacie jest tylko z wierszy poprzedniego roku.
        if str(okres_do) != _iso(poprzedni_koniec) or podstawa is None:
            continue
        if strona is StronaDlugu.DLUZNIK and etap == "reszta":
            continue
        skorygowano = int(kwota) if strona is StronaDlugu.DLUZNIK else int(uzyto or 0)
        if skorygowano <= 0:
            continue
        podstawa_zl = z_groszy(int(podstawa))
        nieuregulowane = na_koniec.get(int(rid), Decimal(0))
        powroty.append(
            PowrotZlegoDlugu(
                rozrachunek_id=int(rid),
                strona=strona,
                skorygowano=z_groszy(skorygowano),
                podstawa_korekty=podstawa_zl,
                uregulowano=min(podstawa_zl, max(Decimal(0), podstawa_zl - nieuregulowane)),
            )
        )
        lata.append(int(rok_pow))
    # Reszta to kwota minus użyte w ostatnim czynnym wierszu tego samego rozrachunku, strony i roku powstania.
    ostatnie: dict[tuple[int, str, int], tuple[object, ...]] = {}
    for wiersz in wiersze:
        _id, rid, _etap, strona_tekst, rok_pow, _kwota, _uzyto, _okres_do, _podstawa = wiersz
        ostatnie[(int(rid), str(strona_tekst), int(rok_pow))] = wiersz
    reszty: list[ResztaZlegoDlugu] = []
    for (rid, strona_tekst, rok_pow), wiersz in sorted(ostatnie.items(), key=lambda para: para[0]):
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


def _dane(k: Kontekst, okres: Okres, rok: Okres, na_zaliczke: bool, zrodlo: ZrodloPrzychodow) -> _Dane:
    dzien_oceny = _dzien_oceny(k, okres, rok, na_zaliczke)
    rozrachunki = rozrachunki_z_wplatami(k, dzien_oceny)
    odpowiedzi = _odpowiedzi(k, okres, zrodlo)
    na_koniec = {r.id: _nieuregulowane(r, okres.do) for r in rozrachunki}
    pozycje: list[PozycjaZlegoDlugu] = []
    for r in rozrachunki:
        if r.termin is None or r.termin > okres.do:
            continue
        odp = odpowiedzi.get(r.id)
        # Rozrachunek bez wpisu należy do źródła przychodów „inne”, bo tam trafia każdy nowy dług.
        if odp is None and zrodlo is not ZrodloPrzychodow.INNE:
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


def korekta_zlych_dlugow(k: Kontekst, okres: Okres, rok: Okres, na_zaliczke: bool, zrodlo: ZrodloPrzychodow) -> Obliczenie:
    """Pełne kwoty ulgi z wyboru roku albo zaliczki. Limit do dochodu robi usługa roku, nie ta funkcja."""
    dane = _dane(k, okres, rok, na_zaliczke, zrodlo).dane
    wybor = WYBOR_ZLE_DLUGI_ZALICZKA if na_zaliczke else WYBOR_ZLE_DLUGI_ROK
    return policz(wybor, dane, cechy=k.firma.na_dzien(rok.do), na_dzien=rok.do, przepisy=k.przepisy)


def podziel_odliczenie(odliczono: int, kwoty: tuple[int, ...]) -> tuple[int, ...]:
    """Dzieli odliczoną sumę po kolei na kwoty grup, od pierwszej. Nadwyżki nie rozdziela, bo jej nie ma."""
    pozostalo = odliczono
    wynik: list[int] = []
    for kwota in kwoty:
        czesc = min(kwota, max(pozostalo, 0))
        wynik.append(czesc)
        pozostalo -= czesc
    return tuple(wynik)


def _wstaw(k: Kontekst, naglowek: dict[str, int | str | None]) -> int:
    return zapis.dodaj_zapis(k.conn, _TABELA, naglowek, teraz=k.zegar.teraz())


def _cofnij_rok(k: Kontekst, rok: Okres) -> None:
    wiersze = k.conn.execute(
        f"SELECT z.id FROM {sql_czynne(_TABELA)} AS z WHERE z.okres_od = ? AND z.okres_do = ? "
        "AND z.etap IN ('dzien_90', 'reszta', 'rozliczenie') ORDER BY z.id",
        (_iso(rok.od), _iso(rok.do)),
    ).fetchall()
    for (wid,) in wiersze:
        zapis.cofnij(k.conn, _TABELA, int(wid), powod=_POWOD_PONOWNEGO, teraz=k.zegar.teraz())


def zapisz_rozliczenie_zlych_dlugow(k: Kontekst, rok: Okres) -> None:
    """Zapisuje ujęcia 90. dnia, reszty i powroty roku. W transakcji wołającego, przy zatwierdzeniu zeznania."""
    _cofnij_rok(k, rok)
    for zrodlo in ZRODLA_ZLYCH_DLUGOW:
        dane = _dane(k, rok, rok, False, zrodlo)
        obliczenie = policz(
            WYBOR_ZLE_DLUGI_ROK, dane.dane, cechy=k.firma.na_dzien(rok.do), na_dzien=rok.do, przepisy=k.przepisy
        )
        _zapisz_rok_zrodla(k, rok, zrodlo, dane, obliczenie)


def _zapisz_rok_zrodla(k: Kontekst, rok: Okres, zrodlo: ZrodloPrzychodow, dane: _Dane, o: Obliczenie) -> None:
    pozycje = dane.dane.pozycje
    biezace = tuple(
        (i, p) for i, p in enumerate(pozycje) if p.strona is StronaDlugu.WIERZYCIEL and o.kwota(f"kwota.{i}").wartosc > 0
    )
    dluznicy = tuple(
        (i, p) for i, p in enumerate(pozycje) if p.strona is StronaDlugu.DLUZNIK and o.kwota(f"kwota.{i}").wartosc > 0
    )
    powroty_dluznika = tuple(
        (j, p) for j, p in enumerate(dane.dane.powroty) if p.strona is StronaDlugu.DLUZNIK
    )
    reszty = tuple(enumerate(dane.dane.reszty))
    odliczono = (
        _grosze(o.kwota("zmniejszenie").wartosc)
        + _grosze(o.kwota("powrot_dluznika").wartosc)
        + _grosze(o.kwota("zmniejszenie_z_lat").wartosc)
    )
    kwoty_grup = (
        tuple(_grosze(o.kwota(f"reszta_z_lat.{j}").wartosc) for j, _ in reszty)
        + tuple(_grosze(o.kwota(f"powrot.{j}").wartosc) for j, _ in powroty_dluznika)
        + tuple(_grosze(o.kwota(f"kwota.{i}").wartosc) for i, _ in biezace)
    )
    przydzial = podziel_odliczenie(odliczono, kwoty_grup)
    przy_resztach = przydzial[: len(reszty)]
    przy_biezacych = przydzial[len(reszty) + len(powroty_dluznika) :]
    teraz_okres = {"okres_od": _iso(rok.od), "okres_do": _iso(rok.do), "zrodlo": zrodlo.value}

    for (i, p), uzyto in zip(biezace, przy_biezacych, strict=True):
        wiersz = _wiersz_pozycji(dane, i, p)
        _wstaw(k, {**teraz_okres, **wiersz, "etap": "dzien_90", "rok_powstania": rok.od.year,
                   "kwota_gr": _grosze(o.kwota(f"kwota.{i}").wartosc), "uzyto_gr": uzyto})
    for (i, p) in dluznicy:
        wiersz = _wiersz_pozycji(dane, i, p)
        kwota = _grosze(o.kwota(f"kwota.{i}").wartosc)
        _wstaw(k, {**teraz_okres, **wiersz, "etap": "dzien_90", "rok_powstania": rok.od.year,
                   "kwota_gr": kwota, "uzyto_gr": kwota})
    for (_j, r), uzyto in zip(reszty, przy_resztach, strict=True):
        kwota = _grosze(r.reszta)
        _wstaw(k, {**teraz_okres, "rozrachunek_id": r.rozrachunek_id, "strona": r.strona.value,
                   "etap": "reszta", "rok_powstania": r.koniec_roku_powstania.year, "kwota_gr": kwota,
                   "uzyto_gr": uzyto, "podstawa_korekty_gr": _grosze(r.podstawa_korekty)})
    for j, p in enumerate(dane.dane.powroty):
        _wstaw(k, {**teraz_okres, "rozrachunek_id": p.rozrachunek_id, "strona": p.strona.value,
                   "etap": "rozliczenie", "rok_powstania": dane.lata_powrotow[j],
                   "kwota_gr": _grosze(o.kwota(f"powrot.{j}").wartosc),
                   "podstawa_korekty_gr": _grosze(p.podstawa_korekty)})


def _wiersz_pozycji(dane: _Dane, i: int, p: PozycjaZlegoDlugu) -> dict[str, int | str | None]:
    odp = dane.odpowiedzi.get(p.rozrachunek_id)
    return {
        "rozrachunek_id": p.rozrachunek_id,
        "strona": p.strona.value,
        "postepowanie": None if p.postepowanie is None else int(p.postepowanie),
        "opodatkowana_w_polsce": None if p.opodatkowana_w_polsce is None else int(p.opodatkowana_w_polsce),
        "w_kosztach_inaczej": int(p.w_kosztach_inaczej),
        "wybrana": int(p.wybrana),
        "data_dokumentu": _iso(p.data_dokumentu),
        "kwota_ujeta_gr": None if odp is None or odp.kwota_ujeta_gr is None else odp.kwota_ujeta_gr,
        "podstawa_korekty_gr": _grosze(dane.na_koniec.get(p.rozrachunek_id, Decimal(0))),
    }


def ujmij_zly_dlug(k: Kontekst, p: UjmijZlyDlug) -> int:
    with transakcja(k.conn):
        _sprawdz_rok_otwarty(k, p.okres)
        rozrachunek = _rozrachunek(k, p.rozrachunek_id, p.okres.do)
        data_dokumentu = p.data_dokumentu or rozrachunek.data_dokumentu
        kwota_ujeta = p.kwota_ujeta or rozrachunek.kwota_ujeta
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
        naglowek: dict[str, int | str | None] = {
            "rozrachunek_id": p.rozrachunek_id,
            "strona": _strona(rozrachunek.strona).value,
            "etap": "odpowiedz",
            "okres_od": _iso(p.okres.od),
            "okres_do": _iso(p.okres.do),
            "zrodlo": p.zrodlo.value,
            "postepowanie": None if p.postepowanie is None else int(p.postepowanie),
            "opodatkowana_w_polsce": None if p.opodatkowana_w_polsce is None else int(p.opodatkowana_w_polsce),
            "w_kosztach_inaczej": int(p.w_kosztach_inaczej),
            "wybrana": int(p.wybrana),
            "data_dokumentu": _iso(data_dokumentu),
            "kwota_ujeta_gr": _grosze(kwota_ujeta),
        }
        wid = _wstaw(k, naglowek)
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
            f"SELECT z.okres_od FROM {sql_czynne(_TABELA)} AS z WHERE z.id = ?", (p.id,)
        ).fetchone()
        if wiersz is None:
            raise _odmowa(
                "cit.zly_dlug_brak_wpisu",
                "Nie ma czynnego wpisu o tym numerze.",
                "Podaj numer z listy wpisów.",
                "id",
            )
        rok = rok_podatkowy(k, date.fromisoformat(str(wiersz[0])))
        _sprawdz_rok_otwarty(k, rok)
        zapis.cofnij(k.conn, _TABELA, p.id, powod=p.powod, teraz=k.zegar.teraz())
        dziennik.zapisz(k, _OP_COFNIJ, _TABELA, p.id, None, None, powod=p.powod)


def zle_dlugi(k: Kontekst, p: PokazZleDlugi) -> ListaZlychDlugow:
    """Rozrachunki z terminem do końca okresu, bez czynnego wpisu odpowiedzi: to kandydaci, przy których ulga czeka."""
    odpowiedzi = _odpowiedzi(k, p.okres, ZrodloPrzychodow.INNE)
    kandydaci: list[KandydatZlegoDlugu] = []
    uwagi: list[str] = []
    for r in rozrachunki_z_wplatami(k, p.okres.do):
        if r.termin is None:
            uwagi.append("Brakuje terminu zapłaty.")
            continue
        if r.termin > p.okres.do or r.id in odpowiedzi:
            continue
        kandydaci.append(
            KandydatZlegoDlugu(
                rozrachunek_id=r.id,
                kontrahent_id=r.kontrahent_id,
                numer_dokumentu=r.numer_dokumentu,
                strona=_strona(r.strona),
                termin=r.termin,
                dzien_90=None,
                kwota_ujeta=r.kwota_ujeta,
                nieuregulowane=_nieuregulowane(r, p.okres.do),
                odpowiedzi_pelne=False,
                uwaga=None,
            )
        )
    return ListaZlychDlugow(kandydaci=tuple(kandydaci), uwagi=tuple(dict.fromkeys(uwagi)))
