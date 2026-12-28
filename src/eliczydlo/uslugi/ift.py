"""Zestawienie IFT-1R i IFT-2R za rok: wypłaty nierezydentom do przepisania we wzorze, pytanie o wypłaty
bez wpisanej rezydencji i rozbieżności zaliczek z list. Jedna usługa dla CLI, okna i strony; skrzynka czyta ten sam podział.

Wypłaty to dywidendy, zaliczki i odsetki wspólników oraz zlecenie, dzieło i powołanie z zatwierdzonych list płac.
Płatności dla kontrahentów spoza list (art. 21 ust. 1 CIT) zestawienie nie obejmuje: sprawdza je osobno.
Podział dywidend i odsetek idzie po rezydencji zapisanej na wypłacie w dniu wypłaty, a wypłat z umów po rezydencji
osoby z kartoteki płacowej (`uslugi.rezydencja`): osoba fizyczna nierezydent to IFT-1R
(art. 42 ust. 2 pkt 2 PIT), osoba prawna nierezydent to IFT-2R (CIT, po okresie obrotowym spółki), rezydent Polski nie wchodzi nigdzie.
Wypłata bez rezydencji nie jest zgadywana, tylko trafia do pytania.

Zaliczka z listy idzie według podstawy zapisanej na pozycji, nie według bieżącej rezydencji: ryczałt 20 %
(art. 29 ust. 1 pkt 1 PIT) wykazuje IFT, a zaliczka rezydenta nie. Gdy bieżąca rezydencja nie zgadza się z podstawą
pozycji, wypłata trafia do rozbieżności: program jej nie przelicza i nie przenosi kwoty między deklaracjami.
Zestawienie go nie przelicza. Rezydencję osoby z listy czyta się po numerze z kartoteki płacowej, bo nazwa nie jest
jednoznaczna."""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.place import lista as lista_plac
from eliczydlo.uslugi import dywidenda as uslugi_dywidenda
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe

#: Rodzaje wypłat z umów cywilnoprawnych w zestawieniu (kolumna „rodzaj”).
RODZAJ_ZLECENIE = "zlecenie"
RODZAJ_DZIELO = "dzielo"
RODZAJ_POWOLANIE = "powolanie"
RODZAJE_CYWILNE = (RODZAJ_ZLECENIE, RODZAJ_DZIELO, RODZAJ_POWOLANIE)
_RODZAJ_UMOWY = {
    "umowa_zlecenia": RODZAJ_ZLECENIE,
    "umowa_o_dzielo": RODZAJ_DZIELO,
    "powolanie": RODZAJ_POWOLANIE,
}


@dataclass(frozen=True)
class GrupaIft2r:
    """Wypłaty nierezydentów osób prawnych z jednego okresu obrotowego (roku podatkowego spółki). Termin to koniec
    trzeciego miesiąca po końcu okresu (art. 26 ust. 3a CIT), nie koniec marca."""

    okres: ksiegi_model.OkresObrotowy
    termin: date
    wyplaty: tuple[uslugi_dywidenda.WyplataWspolnika, ...]


@dataclass(frozen=True)
class ZestawienieIft:
    """Wypłaty roku podzielone według formularza. Wypłaty rezydentów Polski nie występują.

    IFT-1R i wypłaty bez rezydencji idą po roku kalendarzowym (PIT), IFT-2R po okresie obrotowym spółki, który kończy
    się w tym roku (CIT). Wypłata z okresu nieobjętego żadnym okresem obrotowym nie ma roku podatkowego: trafia do
    `bez_okresu`, a program jej nie przypisuje."""

    rok: int
    ift1r: tuple[uslugi_dywidenda.WyplataWspolnika, ...]
    ift2r: tuple[GrupaIft2r, ...]
    bez_rezydencji: tuple[uslugi_dywidenda.WyplataWspolnika, ...]
    #: Zaliczka z listy, której podstawa nie zgadza się z rezydencją osoby w kartotece. Decyzja należy do człowieka.
    rozbiezne: tuple[uslugi_dywidenda.WyplataWspolnika, ...]
    #: Osoba prawna nierezydent z wypłatą poza każdym okresem obrotowym: nie wiadomo, do którego IFT-2R.
    bez_okresu: tuple[uslugi_dywidenda.WyplataWspolnika, ...] = ()
    #: Id pozycji zatwierdzonych list bez rodzaju umowy w oknie zestawienia. Pusta, gdy zestawienie odmawia (domyślnie).
    bez_rodzaju: tuple[int, ...] = ()


def _zl(kwota: Decimal) -> Decimal:
    """Kwota w złotych do wiersza: co do grosza, bez zer po przecinku."""
    return Decimal(int((kwota * 100).to_integral_value(rounding=ROUND_HALF_UP))) / 100


def _wyplaty_umow_cywilnych(
    conn: sqlite3.Connection, od: date, do: date
) -> tuple[uslugi_dywidenda.WyplataWspolnika, ...]:
    """Zlecenie, dzieło i powołanie z zatwierdzonych list z datami wypłaty od `od` do `do`, po dacie wypłaty. Kwota to
    brutto pozycji, podatek to zaliczka zapisana na pozycji listy (faktycznie potrącona), a podstawa to ta zapisana na pozycji."""
    rodzaje = ", ".join(f"'{rodzaj}'" for rodzaj in lista_plac.RODZAJE_RYCZALTU_NIEREZYDENTA)
    wiersze = conn.execute(
        "SELECT p.rodzaj_umowy, ub.id, ub.imie, ub.nazwisko, l.data_wyplaty, p.brutto, p.zaliczka, p.podstawa_zaliczki "
        "FROM pozycja_listy_plac p "
        "JOIN lista_plac l ON l.id = p.lista_plac_id "
        "JOIN umowa_placowa u ON u.id = p.umowa_placowa_id "
        "JOIN ubezpieczony ub ON ub.id = u.ubezpieczony_id "
        f"WHERE l.status = 'zatwierdzona' AND p.rodzaj_umowy IN ({rodzaje}) "
        "AND l.data_wyplaty BETWEEN ? AND ? "
        "ORDER BY l.data_wyplaty, ub.nazwisko, ub.imie",
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    wyplaty: list[uslugi_dywidenda.WyplataWspolnika] = []
    for rodzaj_umowy, ubezpieczony_id, imie, nazwisko, data_wyplaty, brutto, zaliczka, podstawa in wiersze:
        data = date.fromisoformat(str(data_wyplaty))
        kwota = Decimal(str(brutto))
        wyplaty.append(
            uslugi_dywidenda.WyplataWspolnika(
                rodzaj=_RODZAJ_UMOWY[str(rodzaj_umowy)],
                wspolnik=f"{imie} {nazwisko}",
                data_wyplaty=data,
                kwota=_zl(kwota),
                pit=_zl(Decimal(str(zaliczka))),
                rezydencja=uslugi_rezydencja.dla_ubezpieczonego(conn, int(ubezpieczony_id)),
                ubezpieczony_id=int(ubezpieczony_id),
                podstawa_zaliczki=None if podstawa is None else str(podstawa),
            )
        )
    return tuple(wyplaty)


def termin_ift2r(okres: ksiegi_model.OkresObrotowy) -> date:
    """Ustawowy termin IFT-2R: koniec trzeciego miesiąca po końcu roku podatkowego (art. 26 ust. 3a CIT). Rok podatkowy
    to kolejne dwanaście miesięcy (art. 8 ust. 1 CIT), więc dla roku kończącego się 30.06 termin to 30.09, a dla 31.12 to 31.03."""
    miesiac = okres.data_do.month + 3
    rok = okres.data_do.year + (miesiac - 1) // 12
    miesiac = (miesiac - 1) % 12 + 1
    return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])


def _pozycje_bez_rodzaju(conn: sqlite3.Connection, od: date, do: date) -> tuple[int, ...]:
    """Id pozycji zatwierdzonych list bez rodzaju umowy z wypłatą od `od` do `do`: te same, które odmawia
    `place.lista.odmow_bez_rodzaju`. Nie zgadujemy rodzaju z karty, więc taka pozycja nie wchodzi do zestawienia."""
    wiersze = conn.execute(
        "SELECT p.id FROM pozycja_listy_plac AS p JOIN lista_plac AS l ON l.id = p.lista_plac_id "
        "WHERE l.status = 'zatwierdzona' AND p.rodzaj_umowy IS NULL AND l.data_wyplaty BETWEEN ? AND ? ORDER BY p.id",
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple(int(wiersz[0]) for wiersz in wiersze)


def zestawienie(
    cfg: Konfiguracja, conn: sqlite3.Connection, rok: int, *, pomin_bez_rodzaju: bool = False
) -> ZestawienieIft:
    """Zestawienie roku. Pozycja zatwierdzonej listy bez rodzaju umowy: domyślnie odmowa z poleceniem naprawy (CLI, okno,
    strona). Skrzynka podaje `pomin_bez_rodzaju=True`: wtedy zestawienie nie liczy takiej pozycji i zwraca jej id w
    `bez_rodzaju`, a reszta terminów zostaje."""
    okresy_2r = tuple(o for o in ksiegi_model.okresy(conn) if o.data_do.year == rok)
    # Wypłaty dla IFT-2R mogą leżeć w roku poprzednim (lipiec–grudzień w okresie kończącym się w `rok`), więc okno jest szersze.
    od = min((date(rok, 1, 1), *(o.data_od for o in okresy_2r)))
    do = max((date(rok, 12, 31), *(o.data_do for o in okresy_2r)))
    if pomin_bez_rodzaju:
        bez_rodzaju = _pozycje_bez_rodzaju(conn, od, do)
    else:
        lista_plac.odmow_bez_rodzaju(conn, wyplaty_od=od, wyplaty_do=do)
        bez_rodzaju = ()
    # Dywidendy i odsetki są tylko spółki (`wymagaj_spolki_wspolnika`), więc JDG dostaje z zestawienia wypłaty z umów.
    wspolnicy = uslugi_dywidenda.wyplaty_wspolnikow_miedzy(cfg, conn, od, do) if prowadzi_ksiegi_handlowe(cfg) else ()
    wyplaty = sorted(
        (*wspolnicy, *_wyplaty_umow_cywilnych(conn, od, do)),
        key=lambda w: (w.data_wyplaty, w.wspolnik, w.rodzaj),
    )
    ift1r: list[uslugi_dywidenda.WyplataWspolnika] = []
    ift2r_wg_okresu: dict[int, list[uslugi_dywidenda.WyplataWspolnika]] = {}
    bez: list[uslugi_dywidenda.WyplataWspolnika] = []
    rozbiezne: list[uslugi_dywidenda.WyplataWspolnika] = []
    bez_okresu: list[uslugi_dywidenda.WyplataWspolnika] = []
    for wyplata in wyplaty:
        # IFT-1R i zaliczki z list to PIT, czyli rok kalendarzowy. IFT-2R to CIT, czyli okres obrotowy spółki.
        w_roku = wyplata.data_wyplaty.year == rok
        okres = ksiegi_model.okres_dla_daty(conn, wyplata.data_wyplaty)
        w_okresie_2r = okres is not None and okres.data_do.year == rok
        rezydencja = wyplata.rezydencja
        ryczalt = wyplata.podstawa_zaliczki == lista_plac.PODSTAWA_RYCZALT_NIEREZYDENTA
        if rezydencja is None:
            if w_roku or w_okresie_2r:
                bez.append(wyplata)
        elif wyplata.podstawa_zaliczki is not None and ryczalt != rezydencja.nierezydent:
            # Ryczałt bez nierezydenta w kartotece albo zaliczka rezydenta przy nierezydencie: nie wiadomo, która
            # deklaracja, więc program nie wpisuje kwoty do IFT.
            if w_roku:
                rozbiezne.append(wyplata)
        elif not rezydencja.nierezydent:
            continue
        elif rezydencja.osoba == "fizyczna":
            if w_roku:
                ift1r.append(wyplata)
        elif okres is None:
            if w_roku:
                bez_okresu.append(wyplata)
        elif w_okresie_2r:
            ift2r_wg_okresu.setdefault(okres.id, []).append(wyplata)
    ift2r = tuple(
        GrupaIft2r(okres=o, termin=termin_ift2r(o), wyplaty=tuple(ift2r_wg_okresu[o.id]))
        for o in okresy_2r
        if o.id in ift2r_wg_okresu
    )
    return ZestawienieIft(
        rok=rok,
        ift1r=tuple(ift1r),
        ift2r=ift2r,
        bez_rezydencji=tuple(bez),
        rozbiezne=tuple(rozbiezne),
        bez_okresu=tuple(bez_okresu),
        bez_rodzaju=bez_rodzaju,
    )


def _wiersz_nierezydenta(wyplata: uslugi_dywidenda.WyplataWspolnika) -> str:
    rezydencja = wyplata.rezydencja
    assert rezydencja is not None, "wiersz nierezydenta bez rezydencji"
    return (
        f"  {wyplata.data_wyplaty.isoformat()}  {wyplata.rodzaj:<9} {wyplata.wspolnik}  kraj {rezydencja.kraj}  "
        f"kwota {wyplata.kwota} zł  podatek {wyplata.pit} zł  {uslugi_rezydencja.opis_certyfikatu(rezydencja)}"
    )


def _wiersz_rozbiezny(wyplata: uslugi_dywidenda.WyplataWspolnika) -> str:
    rezydencja = wyplata.rezydencja
    assert rezydencja is not None, "rozbieżność bez rezydencji"
    if wyplata.podstawa_zaliczki == lista_plac.PODSTAWA_RYCZALT_NIEREZYDENTA:
        podstawa = "policzona jako ryczałt 20 % nierezydenta"
    else:
        podstawa = "policzona jak dla rezydenta"
    return (
        f"  {wyplata.data_wyplaty.isoformat()}  {wyplata.rodzaj:<9} {wyplata.wspolnik}  kwota {wyplata.kwota} zł  "
        f"podatek z listy {wyplata.pit} zł ({podstawa}), a rezydencja w kartotece: kraj {rezydencja.kraj}"
    )


def _wiersz_bez_rezydencji(wyplata: uslugi_dywidenda.WyplataWspolnika) -> str:
    if wyplata.rodzaj in RODZAJE_CYWILNE:
        if wyplata.podstawa_zaliczki == lista_plac.PODSTAWA_RYCZALT_NIEREZYDENTA:
            podatek = f"ryczałt 20 % z listy {wyplata.pit} zł"
        else:
            podatek = f"zaliczka z listy {wyplata.pit} zł (policzona jak dla rezydenta)"
        osoba = f"  osoba nr {wyplata.ubezpieczony_id}"
    else:
        podatek = f"podatek {wyplata.pit} zł"
        osoba = ""
    return (
        f"  {wyplata.data_wyplaty.isoformat()}  {wyplata.rodzaj:<9} {wyplata.wspolnik}  kwota {wyplata.kwota} zł  "
        f"{podatek}{osoba}"
    )


def linie_zestawienia(zestawienie: ZestawienieIft) -> tuple[str, ...]:
    """Zestawienie do przepisania we wzorach IFT: wiersze wypłat nierezydentów, rozbieżności i pytanie o wypłaty bez
    rezydencji. Ten sam tekst pokazuje CLI, okno i strona. Kwoty pochodzą z wypłat, bez obliczeń w kliencie."""
    rok = zestawienie.rok
    if not (
        zestawienie.ift1r or zestawienie.ift2r or zestawienie.bez_rezydencji or zestawienie.rozbiezne or zestawienie.bez_okresu
    ):
        return (
            f"W {rok} r. zestawienie nie znalazło wypłat wspólników ani z list płac, które wchodzą do IFT. Zestawienie nie czyta "
            "płatności dla kontrahentów (np. reklama, doradztwo: art. 21 ust. 1 CIT), więc sprawdź je osobno, zanim uznasz, "
            "że IFT ich nie dotyczą.",
        )
    linie: list[str] = []
    if zestawienie.ift1r:
        linie.append(
            f"IFT-1R za {rok} r. (osoba fizyczna nierezydent, art. 42 ust. 2 pkt 2 PIT), do końca lutego; "
            "kwoty do przepisania:"
        )
        linie.extend(_wiersz_nierezydenta(w) for w in zestawienie.ift1r)
    for grupa in zestawienie.ift2r:
        okres = grupa.okres
        linie.append(
            f"IFT-2R za okres {okres.data_od:%d.%m.%Y}–{okres.data_do:%d.%m.%Y} (osoba prawna nierezydent, art. 26 ust. 3 "
            f"pkt 2 i ust. 3a CIT), termin ustawowy {grupa.termin:%d.%m.%Y}; kwoty do przepisania:"
        )
        linie.extend(_wiersz_nierezydenta(w) for w in grupa.wyplaty)
    ryczalt = [w for w in zestawienie.rozbiezne if w.podstawa_zaliczki == lista_plac.PODSTAWA_RYCZALT_NIEREZYDENTA]
    rezydent = [w for w in zestawienie.rozbiezne if w.podstawa_zaliczki != lista_plac.PODSTAWA_RYCZALT_NIEREZYDENTA]
    if ryczalt:
        linie.append(
            f"Ryczałt 20 % z list płac za {rok} r. przy osobie, która w kartotece jest rezydentem: jest w wierszu 1 "
            "PIT-8AR, a brakuje go w IFT-1R. Na czas przygotowania IFT wpisz osobie kraj z dnia wypłaty "
            "(`place rezydencja ustaw`), a zestawienie sprawdź ponownie:"
        )
        linie.extend(_wiersz_rozbiezny(w) for w in ryczalt)
    if rezydent:
        linie.append(
            f"Zaliczka jak dla rezydenta z list płac za {rok} r. przy osobie, która w kartotece jest nierezydentem: jest w PIT-4R "
            "i PIT-11 (niska umowa zlecenia w PIT-8AR), a nie w IFT. Sprawdź rezydencję z dnia wypłaty "
            "(`place rezydencja lista`):"
        )
        linie.extend(_wiersz_rozbiezny(w) for w in rezydent)
    wspolnicy = [w for w in zestawienie.bez_rezydencji if w.rodzaj not in RODZAJE_CYWILNE]
    z_umow = [w for w in zestawienie.bez_rezydencji if w.rodzaj in RODZAJE_CYWILNE]
    if wspolnicy:
        linie.append(
            f"Wypłaty wspólników bez wpisanej rezydencji w {rok} r. (wpisz: place rezydencja ustaw --odbiorca "
            "NAZWA --osoba fizyczna albo prawna --kraj KOD):"
        )
        linie.extend(_wiersz_bez_rezydencji(w) for w in wspolnicy)
    if z_umow:
        linie.append(
            f"Wypłaty z umów zlecenia, dzieła albo powołania bez wpisanej rezydencji w {rok} r. Sama nazwa nie łączy "
            "wypłaty z umową: wpisz osobę z jej numerem z `place umowa lista` (osoba nr N), np. `place rezydencja ustaw "
            "--odbiorca NAZWA --osoba fizyczna --kraj KOD --ubezpieczony N`:"
        )
        linie.extend(_wiersz_bez_rezydencji(w) for w in z_umow)
    if zestawienie.bez_okresu:
        linie.append(
            f"Osoby prawne nierezydenci z wypłatą bez okresu obrotowego obejmującego dzień wypłaty w {rok} r. Bez okresu "
            "nie wiadomo, który rok podatkowy spółki i który IFT-2R; program nie zgaduje. Załóż okres (`ksiegi okres "
            "lista`, `ksiegi okres otworz`) i sprawdź zestawienie:"
        )
        linie.extend(_wiersz_nierezydenta(w) for w in zestawienie.bez_okresu)
    return tuple(linie)
