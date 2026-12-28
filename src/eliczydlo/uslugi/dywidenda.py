"""Usługa dywidendy, zaliczki i odsetek od pożyczki wspólnika: jedyna droga zapisu dla CLI, okna i strony.

Każda odmowa jest sprawdzana PRZED zapisem wiersza (`podatki.dywidenda.sprawdz_wpis`, daty, kartoteka
CIT). Wpis i dziennik idą w jednej transakcji. Podatek liczy się przy wpisie i zapisuje w wierszu,
żeby późniejsza zmiana stawki nie przepisała wypłaty, która już się odbyła.

Bilans spółki (KSH art. 233 § 1) sprawdza się, gdy są księgi za rok obrotowy wypłaty. Gdy ich nie
ma, wynik niesie komunikat, że warunku nie sprawdzono: brak ksiąg nie jest zgodą na wypłatę."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError, PodatkiError
from eliczydlo.core import db
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import art233
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie
from eliczydlo.podatki import dywidenda as podatki_dywidenda
from eliczydlo.podatki import estonski as podatki_estonski
from eliczydlo.podatki import pit8ar
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import cit as uslugi_cit
from eliczydlo.uslugi import estonski as uslugi_estonski
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi import rezydencja as uslugi_rezydencja
from eliczydlo.uslugi import zamkniecie_okresu
from eliczydlo.uslugi.ksiegi_dokumenty import wymagaj_spolki_wspolnika
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zlozenia import model as zlozenia_model


@dataclass(frozen=True)
class WynikDywidendy:
    """Zapisana dywidenda albo zaliczka: podatek, terminy i ostrzeżenia dla wpisującego."""

    id: int
    rodzaj: str
    wspolnik: str
    kwota: Decimal
    pit: Decimal
    termin_wplaty: date
    termin_pit8ar: date
    wiersz: pit8ar.WierszPit8ar
    ostrzezenia: tuple[str, ...]
    #: Pomniejszenie PIT z art. 30a ust. 19 przy dywidendzie z zysku ryczałtowego, zł (0 poza ryczałtem).
    pomniejszenie: Decimal = Decimal("0")
    #: Zdanie o okresie ksiąg, gdy rok obrotowy nie kończy się 31.12; przy roku kalendarzowym pusty tekst.
    okres_opis: str = ""


@dataclass(frozen=True)
class WynikOdsetek:
    """Zapisane odsetki od pożyczki wspólnika: podatek, termin wpłaty i ostrzeżenia dla wpisującego."""

    id: int
    wspolnik: str
    kwota: Decimal
    pit: Decimal
    termin_wplaty: date
    termin_pit8ar: date
    wiersz: pit8ar.WierszPit8ar
    ostrzezenia: tuple[str, ...] = ()


def _grosze(kwota: Decimal) -> int:
    return int((kwota * 100).quantize(Decimal("1")))


def _wspolnik(tekst: str) -> str:
    wspolnik = tekst.strip()
    if not wspolnik:
        raise NieprawidloweDaneError("Podaj nazwę wspólnika, której program użyje w zapisie.", kod="dywidenda.wspolnik")
    return wspolnik


def _udzial_bps(udzial: Decimal) -> int:
    """Udział wspólnika w procentach na punkty bazowe (10000 = 100 %). Ułamek poza setnymi to odmowa."""
    bps = udzial * 100
    if bps != bps.to_integral_value() or not 0 < bps <= 10000:
        raise NieprawidloweDaneError(
            f"Udział {udzial} % nie jest prawidłowy: podaj procent większy od zera i nie większy niż 100, "
            "z co najwyżej dwoma miejscami po przecinku.",
            kod="dywidenda.udzial",
        )
    return int(bps)


def _wymagaj_poza_likwidacja(conn: sqlite3.Connection, dzien_wyplaty: date) -> None:
    """KSH art. 275 § 2: w okresie likwidacji nie można, nawet częściowo, wypłacać wspólnikom zysków
    ani dokonywać podziału majątku przed spłaceniem wszystkich zobowiązań. Program nie wie, czy zobowiązania
    są spłacone, więc każda wypłata od dnia otwarcia likwidacji jest odmową."""
    otwarta = uslugi_likwidacja.stan(conn)
    if otwarta is not None and otwarta.data_otwarcia <= dzien_wyplaty:
        raise NieprawidloweDaneError(
            f"Spółka jest w likwidacji od {otwarta.data_otwarcia.isoformat()}, a wypłata przypada na "
            f"{dzien_wyplaty.isoformat()}. W okresie likwidacji nie można, nawet częściowo, wypłacać "
            "wspólnikom zysków ani dokonywać podziału majątku przed spłaceniem wszystkich zobowiązań "
            "(KSH art. 275 § 2). Program nie wpisuje takiej dywidendy ani zaliczki.",
            kod="dywidenda.likwidacja",
        )


def _wymagaj_edytowalnej_daty(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, wspolnik: str, data_wyplaty: date
) -> None:
    """Wypłata, której nie wolno ani dodać, ani cofnąć: przypada w zamkniętym miesiącu albo wchodzi do złożonego
    PIT-8AR lub IFT-1R za rok wypłaty. Program nie otwiera zamkniętego okresu i nie koryguje deklaracji."""
    miesiac = data_wyplaty.strftime("%Y-%m")
    if zamkniecie_okresu.czy_miesiac_zamkniety(cfg, conn, miesiac):
        raise NieprawidloweDaneError(
            f"Wypłata {wspolnik} z {data_wyplaty:%d.%m.%Y} przypada w zamkniętym miesiącu {miesiac}. "
            "Zapis albo usunięcie zmieniłoby podatek już rozliczony, więc wpis się nie zmienia.\n"
            "CO ZROBIĆ: zamkniętego okresu program nie otwiera; błąd poprawia się korektą deklaracji poza programem.",
            kod="dywidenda.okres_zamkniety",
        )
    rok_wyplaty = str(data_wyplaty.year)
    for warunek, nazwa in (
        (zlozenia_model.WARUNEK_PIT8AR, "PIT-8AR"),
        (zlozenia_model.WARUNEK_IFT1R, "IFT-1R"),
    ):
        if zlozenia_model.zlozono_warunkiem(conn, warunek, rok_wyplaty):
            raise PodatkiError(
                f"Wypłata {wspolnik} z {data_wyplaty:%d.%m.%Y} wchodzi do złożonego {nazwa} za {rok_wyplaty} r. "
                "Program nie koryguje złożonej deklaracji, więc wpisu nie dopisuje ani nie cofa; korektę złóż poza programem.",
                kod="dywidenda.zlozona_deklaracja",
            )


def _sprawdz_udzialy_w_podziale(conn: sqlite3.Connection, *, podzial_id: int, wspolnik: str, bps: int) -> None:
    """Udziały wspólników w jednym podziale sumują się co najwyżej do 100 %, a wspólnik ma jeden udział we
    wszystkich swoich ratach z tego podziału (art. 30a ust. 19 pkt 1 ustawy o PIT: udział w zysku podzielonym)."""
    wiersze = conn.execute(
        "SELECT wspolnik, MIN(udzial_bps), MAX(udzial_bps) FROM dywidenda WHERE podzial_id = ? GROUP BY wspolnik",
        (podzial_id,),
    ).fetchall()
    for nazwa, najmniej, najwiecej in wiersze:
        if nazwa == wspolnik and (int(najmniej) != bps or int(najwiecej) != bps):
            raise NieprawidloweDaneError(
                f"Wspólnik {wspolnik} ma w podziale nr {podzial_id} inny udział niż {bps / 100:.2f} %. Udział to stała "
                "wspólnika w podziale, więc program go nie zmienia.",
                kod="dywidenda.udzial_wspolnika",
            )
    inne = sum(int(najwiecej) for nazwa, _, najwiecej in wiersze if nazwa != wspolnik)
    if inne + bps > 10000:
        raise NieprawidloweDaneError(
            f"Udziały wspólników w podziale nr {podzial_id} razem przekroczyłyby 100 %. Wpis z udziałem "
            f"{bps / 100:.2f} % nie przejdzie, bo inni wspólnicy mają już {inne / 100:.2f} %.",
            kod="dywidenda.udzial_suma",
        )


def _wymagaj_bez_duplikatu_dywidendy(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    wspolnik: str,
    data_wyplaty: date,
    kwota_grosze: int,
    uchwala: date,
    okres: _OkresRoku,
    podzial_id: int | None,
) -> None:
    """Ta sama wypłata dywidendy albo zaliczki: ten sam rodzaj, wspólnik, dzień wypłaty i kwota, z tej samej
    uchwały, w tym samym okresie ksiąg i z tego samego podziału (`IS ?`, bo brak podziału to NULL). Okres każdego
    zapisanego wiersza wyznacza `_okres_roku` z jego roku, uchwały i rodzaju, więc ten sam okres wpisany raz jako
    2026, raz jako 2027 to duplikat. Drugi taki wpis podwoiłby podatek, a w ryczałcie zjadłby limit podziału.
    Dwie legalne wypłaty tego samego dnia i kwoty z różnych uchwał, podziałów albo okresów przechodzą.
    Odmowa, zanim zostanie wiersz."""
    kandydaci = conn.execute(
        "SELECT id, rok_obrotowy FROM dywidenda WHERE rodzaj = ? AND wspolnik = ? AND data_wyplaty = ? "
        "AND kwota_grosze = ? AND uchwala_data = ? AND podzial_id IS ?",
        (rodzaj, wspolnik, data_wyplaty.isoformat(), kwota_grosze, uchwala.isoformat(), podzial_id),
    ).fetchall()
    for wpis_id, rok_wpisu in kandydaci:
        if _okres_roku(conn, int(rok_wpisu), uchwala, rodzaj).klucz == okres.klucz:
            raise NieprawidloweDaneError(
                f"Taka wypłata już jest w rejestrze (wpis {wpis_id}): ten sam wspólnik, dzień wypłaty, kwota, "
                f"uchwała, okres ksiąg i podział. Jeśli to błąd, usuń wpis {wpis_id} (`place wyplata-usun`) i zapisz "
                "wypłatę ponownie.",
                kod="dywidenda.duplikat",
            )


def _sprawdz_duplikat_odsetek(
    conn: sqlite3.Connection, *, wspolnik: str, data_wyplaty: date, kwota_grosze: int, druga_wyplata: bool
) -> None:
    """Odsetki z tym samym wspólnikiem, dniem wypłaty i kwotą już są w rejestrze. Druga taka wypłata jest legalna,
    ale tylko gdy wpisujący ją jawnie potwierdzi (`druga_wyplata=True`); bez potwierdzenia odmowa, zanim zostanie
    wiersz. Potwierdzenie bez wcześniejszej wypłaty odmawia: nie ma wtedy czego potwierdzać, więc to pomyłka wpisu."""
    wiersz = conn.execute(
        "SELECT id FROM odsetki_wspolnika WHERE wspolnik = ? AND data_wyplaty = ? AND kwota_grosze = ?",
        (wspolnik, data_wyplaty.isoformat(), kwota_grosze),
    ).fetchone()
    if wiersz is None and druga_wyplata:
        raise NieprawidloweDaneError(
            "Potwierdzono drugą wypłatę odsetek, ale taka wypłata (ten sam wspólnik, dzień i kwota) nie jest w rejestrze. "
            "Zdejmij potwierdzenie albo popraw datę lub kwotę.",
            kod="dywidenda.druga_bez_pierwszej",
        )
    if wiersz is not None and not druga_wyplata:
        raise NieprawidloweDaneError(
            f"Taka wypłata odsetek już jest w rejestrze (wpis {wiersz[0]}): ten sam wspólnik, dzień wypłaty i kwota. "
            "Jeśli to druga, odrębna wypłata tego samego dnia i kwoty, potwierdź ją jawnie (`--druga-wyplata`). "
            f"Jeśli to błąd, usuń wpis {wiersz[0]} (`place wyplata-usun`).",
            kod="dywidenda.duplikat",
        )


def _sa_podzialy_ryczaltu(conn: sqlite3.Connection) -> bool:
    """Czy w bazie jest chociaż jeden podział zysku z okresu ryczałtu (niezależnie od tego, czy spółka jest
    na ryczałcie dziś). Od tego zależy, czy wypłata bez podziału wymaga oznaczenia zysku."""
    return conn.execute(
        "SELECT 1 FROM estonski_podstawa WHERE rodzaj = ? LIMIT 1", (podatki_estonski.RODZAJ_PODZIELONY_ZYSK,)
    ).fetchone() is not None


def _pomniejszenie_estonskie(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    kwota_grosze: int,
    uchwala: date,
    rok_obrotowy: int,
    data_wyplaty: date,
    podzial_id: int | None,
    udzial: Decimal | None,
    wspolnik: str,
    zysk_spoza_ryczaltu: bool,
) -> tuple[int, int | None, int | None]:
    """Limit pomniejszenia PIT z art. 30a ust. 19 w groszach, z numerem podziału i udziałem w bps.

    Prawo do pomniejszenia zależy od tego, skąd jest zysk, a nie od formy spółki w dniu wypłaty: wypłata
    z podziału zysku z okresu ryczałtu (`estonski_podstawa`, rodzaj podzielony_zysk) dostaje pomniejszenie
    także po wyjściu z ryczałtu. Program nie zgaduje pochodzenia zysku. Gdy spółka ma podziały z ryczałtu,
    a wypłata ich nie wskazuje, trzeba ją oznaczyć jako zysk spoza ryczałtu; bez tego odmowa. Zysk spoza
    ryczałtu nie dostaje pomniejszenia i nie wymaga podziału. Zaliczka na dywidendę nie ma podziału, a na
    ryczałcie odmawia: art. 28p ust. 3.

    Limit to należne pomniejszenie wspólnika od całego podziału (90 % albo 70 % iloczynu udziału i ryczałtu)
    minus to, co odjęły wcześniejsze raty tego wspólnika z tego podziału. Suma pomniejszeń wszystkich rat
    nie przekracza więc pomniejszenia od podziału. Przycięcie do PIT tej raty robi wołający."""
    if rodzaj != podatki_dywidenda.RODZAJ_DYWIDENDA and (
        podzial_id is not None or udzial is not None or zysk_spoza_ryczaltu
    ):
        raise NieprawidloweDaneError(
            "Pomniejszenie z art. 30a ust. 19 PIT dotyczy wypłaty dywidendy z podziału zysku. Zaliczka na dywidendę "
            "nie ma podziału ani oznaczenia zysku: podaj ją bez tych pól.",
            kod="dywidenda.zaliczka_podzial",
        )
    if zysk_spoza_ryczaltu and (podzial_id is not None or udzial is not None):
        raise NieprawidloweDaneError(
            "Wypłata nie może jednocześnie wskazywać podziału zysku z ryczałtu i być zyskiem spoza ryczałtu.",
            kod="dywidenda.zysk_i_podzial",
        )
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=data_wyplaty)
    ryczalt = profil is not None and profil.status_podatnika == "ryczalt"
    if ryczalt and rodzaj != podatki_dywidenda.RODZAJ_DYWIDENDA:
        raise NieprawidloweDaneError(
            "Zaliczka na dywidendę ze spółki na ryczałcie wymaga odliczenia ryczałtu z art. 28p ust. 3 ustawy o CIT, "
            "którego program nie liczy: rozlicza się ją poza programem.",
            kod="dywidenda.zaliczka_ryczalt",
        )
    if zysk_spoza_ryczaltu:
        return 0, None, None
    if podzial_id is None and udzial is None:
        if ryczalt:
            raise NieprawidloweDaneError(
                "Dywidenda z zysku na ryczałcie wymaga podziału (numer pozycji ryczałtu z uchwały, `estonski podstawa dodaj`) "
                "i udziału wspólnika w zysku w procentach. Od nich zależy pomniejszenie PIT z art. 30a ust. 19. "
                "Gdy wypłata idzie z zysku sprzed ryczałtu, oznacz ją jako zysk spoza ryczałtu.",
                kod="dywidenda.ryczalt_brak_podzialu",
            )
        # Zaliczka nie ma podziału, więc pytanie o źródło zysku dotyczy tylko dywidendy.
        if rodzaj == podatki_dywidenda.RODZAJ_DYWIDENDA and _sa_podzialy_ryczaltu(conn):
            raise NieprawidloweDaneError(
                "Spółka ma podziały zysku z okresu ryczałtu, więc program nie wie, czy ta wypłata idzie z takiego zysku. "
                "Podaj podział i udział wspólnika w zysku (art. 30a ust. 19 PIT), albo oznacz wypłatę jako zysk "
                "spoza ryczałtu.",
                kod="dywidenda.zysk_bez_wskazania",
            )
        return 0, None, None
    if podzial_id is None or udzial is None:
        raise NieprawidloweDaneError(
            "Podział zysku i udział wspólnika podaje się razem: podział (`estonski podstawa dodaj`) bez udziału "
            "albo udział bez podziału nie wyznaczają pomniejszenia.",
            kod="dywidenda.podzial_udzial_razem",
        )
    wiersz = conn.execute(
        "SELECT rodzaj, data, kwota_grosze, ryczalt_grosze, rok_zysku FROM estonski_podstawa WHERE id = ?",
        (podzial_id,),
    ).fetchone()
    if wiersz is None or wiersz[0] != "podzielony_zysk":
        raise NieprawidloweDaneError(f"Nie ma podziału zysku nr {podzial_id}.", kod="dywidenda.podzial")
    data_uchwaly, kwota_podzialu, ryczalt_podzialu = str(wiersz[1]), int(wiersz[2]), int(wiersz[3])
    if data_uchwaly != uchwala.isoformat():
        raise NieprawidloweDaneError(
            f"Uchwała z {uchwala.isoformat()} nie jest uchwałą podziału nr {podzial_id} z {data_uchwaly}.",
            kod="dywidenda.podzial_uchwala",
        )
    # Dywidenda wypłaca zysk roku obrotowego, z którego uchwalono podział: inny rok to inny zysk i inny limit.
    if int(wiersz[4]) != rok_obrotowy:
        raise NieprawidloweDaneError(
            f"Dywidenda za rok obrotowy {rok_obrotowy} nie może pochodzić z podziału nr {podzial_id}, "
            f"który dzieli zysk roku {wiersz[4]}.",
            kod="dywidenda.podzial_rok",
        )
    wyplacone = int(conn.execute(
        "SELECT COALESCE(SUM(kwota_grosze), 0) FROM dywidenda WHERE podzial_id = ?", (podzial_id,)
    ).fetchone()[0])
    if wyplacone + kwota_grosze > kwota_podzialu:
        raise NieprawidloweDaneError(
            f"Wypłaty z podziału nr {podzial_id} razem z tą kwotą przekroczyłyby kwotę uchwały "
            f"({kwota_podzialu / 100:.2f} zł).",
            kod="dywidenda.podzial_przekroczony",
        )
    zawiadomienie = uslugi_estonski.zawiadomienie_dla_daty(conn, uchwala)
    if zawiadomienie is None:
        raise NieprawidloweDaneError(
            f"Nie ma zawiadomienia ZAW-RD za okres uchwały {uchwala.isoformat()}, więc stawki ryczałtu nie ustalono.",
            kod="dywidenda.brak_zawiadomienia",
        )
    bps = _udzial_bps(udzial)
    _sprawdz_udzialy_w_podziale(conn, podzial_id=podzial_id, wspolnik=wspolnik, bps=bps)
    status = uslugi_estonski.wymagany_status_roku(conn, uchwala.year)
    nalezne = podatki_estonski.pomniejszenie_pit_grosze(ryczalt_podzialu, bps, status, data_wyplaty)
    od_calego_podzialu = podatki_estonski.pomniejszenie_pit_grosze(ryczalt_podzialu, 10000, status, data_wyplaty)
    juz_wspolnika = int(conn.execute(
        "SELECT COALESCE(SUM(pomniejszenie_grosze), 0) FROM dywidenda WHERE podzial_id = ? AND wspolnik = ?",
        (podzial_id, wspolnik),
    ).fetchone()[0])
    juz_podzialu = int(conn.execute(
        "SELECT COALESCE(SUM(pomniejszenie_grosze), 0) FROM dywidenda WHERE podzial_id = ?", (podzial_id,)
    ).fetchone()[0])
    # Drugi limit pilnuje, by zaokrąglenia udziałów w złotych nie dały razem więcej niż pomniejszenie od całego podziału.
    return max(0, min(nalezne - juz_wspolnika, od_calego_podzialu - juz_podzialu)), podzial_id, bps


@dataclass(frozen=True)
class _OkresRoku:
    """Okres ksiąg za rok obrotowy `rok`. `okres` to None, gdy ksiąg za ten rok nie ma; wtedy koniec roku to 31.12."""

    rok: int
    okres: ksiegi_model.OkresObrotowy | None

    @property
    def poczatek(self) -> date | None:
        return None if self.okres is None else self.okres.data_od

    @property
    def koniec(self) -> date:
        return date(self.rok, 12, 31) if self.okres is None else self.okres.data_do

    @property
    def klucz(self) -> tuple[object, ...]:
        """Identyfikator okresu do porównań: id okresu ksiąg. Bez ksiąg zostaje rok, bo tylko on jest wiadomy."""
        return ("rok", self.rok) if self.okres is None else ("okres", self.okres.id)


def _okres_roku(conn: sqlite3.Connection, rok: int, uchwala: date, rodzaj: str) -> _OkresRoku:
    """Okres ksiąg za wypłatę wpisaną z rokiem obrotowym `rok`, dniem uchwały `uchwala` i rodzajem `rodzaj`.

    Okres pasuje do roku, gdy się w nim kończy albo zaczyna (`data_do.year` albo `data_od.year` równe `rok`).
    Dla zaliczki pierwszeństwo ma pasujący okres, w którym mieści się dzień uchwały: zaliczkę wypłaca się w trakcie
    roku obrotowego, więc uchwała dotyczy okresu, który trwa. Okresy ksiąg nie nachodzą na siebie (trigger bazy),
    więc takich okresów jest co najwyżej jeden. Gdy żaden pasujący okres nie zawiera uchwały, zostaje reguła dla
    dywidendy.

    Reguła dla dywidendy: gdy w `rok` kończą się dwa okresy (zmiana roku obrotowego), bierze się ostatni zakończony
    przed uchwałą, a gdy żaden, pierwszy z nich. Gdy żaden się nie kończy, a któryś zaczyna w `rok` (pierwszy rok spółki
    od 1.07.2026 do 30.06.2027 wpisany jako 2026), bierze się ten okres. Gdy takiego okresu nie ma, nie ma ksiąg."""
    okresy = ksiegi_model.okresy(conn)
    if rodzaj == podatki_dywidenda.RODZAJ_ZALICZKA:
        for okres in okresy:
            if rok in (okres.data_do.year, okres.data_od.year) and okres.data_od <= uchwala <= okres.data_do:
                return _OkresRoku(rok, okres)
    konczace = sorted((o for o in okresy if o.data_do.year == rok), key=lambda o: o.data_do)
    if konczace:
        zakonczone_przed_uchwala = [o for o in konczace if o.data_do < uchwala]
        return _OkresRoku(rok, zakonczone_przed_uchwala[-1] if zakonczone_przed_uchwala else konczace[0])
    zaczynajace = sorted((o for o in okresy if o.data_od.year == rok), key=lambda o: o.data_od)
    return _OkresRoku(rok, zaczynajace[0] if zaczynajace else None)


def _suma_zaliczek_okresu(conn: sqlite3.Connection, okres: _OkresRoku) -> int:
    """Suma zapisanych zaliczek w groszach za ten okres ksiąg. Okres każdego wiersza wyznacza `_okres_roku` z jego
    roku, uchwały i rodzaju: zaliczka zapisana przed założeniem okresu liczy się do limitu po jego założeniu,
    a zaliczka wpisana z numerem roku 2026 albo 2027 trafia w ten sam okres, gdy daty tak wskazują."""
    wiersze = conn.execute(
        "SELECT rok_obrotowy, uchwala_data, kwota_grosze FROM dywidenda WHERE rodzaj = ?",
        (podatki_dywidenda.RODZAJ_ZALICZKA,),
    ).fetchall()
    return sum(
        int(kwota)
        for rok_wpisu, uchwala_wpisu, kwota in wiersze
        if _okres_roku(
            conn, int(rok_wpisu), date.fromisoformat(str(uchwala_wpisu)), podatki_dywidenda.RODZAJ_ZALICZKA
        ).klucz == okres.klucz
    )


def _zdanie_o_okresie(okres: _OkresRoku) -> str:
    """Zdanie, za który okres zapisano wypłatę. Przy roku kalendarzowym i przy braku ksiąg nic nie dopisuje:
    odmowa i ostrzeżenie art. 233 już mówią, co przyjęto."""
    if okres.okres is None or (okres.poczatek == date(okres.rok, 1, 1) and okres.koniec == date(okres.rok, 12, 31)):
        return ""
    return f"Rok obrotowy {okres.rok} to okres od {okres.poczatek:%d.%m.%Y} do {okres.koniec:%d.%m.%Y}."


def _ostrzezenia_art233(conn: sqlite3.Connection, okres: _OkresRoku) -> tuple[str, ...]:
    """Ostrzeżenie z bilansu okresu za rok obrotowy, albo komunikat, że bilansu nie ma i nie sprawdzono."""
    if okres.okres is None:
        return (
            (
                f"Brak ksiąg za rok {okres.rok}: ostrzeżenie z KSH art. 233 § 1 nie zostało "
                "sprawdzone z bilansu."
            ),
        )
    try:
        sprawozdanie = ksiegi_sprawozdanie.sporzadz(conn, okres=okres.okres)
    except KsiegiError as blad:
        # To ostrzeżenie, a nie warunek wypłaty: brak bilansu nie zabiera wpisu, podatku ani terminu.
        return (f"Ostrzeżenie z KSH art. 233 § 1 nie zostało sprawdzone z bilansu: {blad}",)

    tekst = art233.z_pasywow((w.pozycja, w.kwota) for w in sprawozdanie.pasywa)
    return () if tekst is None else (tekst,)


@dataclass(frozen=True)
class StanRyczaltu:
    """Czy formularz pyta o podział zysku i udział wspólnika, i jakie podziały można wskazać.

    Pyta, gdy spółka jest na ryczałcie na dzień wypłaty albo ma w bazie podziały zysku z okresu ryczałtu: wtedy
    wypłata z takiego zysku może być po wyjściu z ryczałtu."""

    pola_podzialu: bool
    podzialy: tuple[uslugi_estonski.Podstawa, ...]


def podzialy_zysku_ryczaltu(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int
) -> tuple[uslugi_estonski.Podstawa, ...]:
    """Pozycje „podział zysku” z ryczałtu za rok uchwały, chronologicznie. Czysty odczyt; JDG odmawia."""
    wymagaj_spolki_wspolnika(cfg)
    return tuple(
        p for p in uslugi_estonski.pozycje(conn, rok=rok) if p.rodzaj == podatki_estonski.RODZAJ_PODZIELONY_ZYSK
    )


def stan_ryczaltu(cfg: Konfiguracja, conn: sqlite3.Connection, *, na_dzien: date, rok: int) -> StanRyczaltu:
    """Kartoteka CIT na dzień wypłaty. Gdy formularz pyta o podział, dołącza podziały zysku za `rok`, żeby
    wpisujący wybrał podział i udział. Czysty odczyt: nie odmawia wpisu, odmowę wydaje zapis."""
    wymagaj_spolki_wspolnika(cfg)
    profil = uslugi_cit.profil_lub_brak(conn, na_dzien=na_dzien)
    ryczalt = profil is not None and profil.status_podatnika == "ryczalt"
    if not ryczalt and not _sa_podzialy_ryczaltu(conn):
        return StanRyczaltu(pola_podzialu=False, podzialy=())
    return StanRyczaltu(pola_podzialu=True, podzialy=podzialy_zysku_ryczaltu(cfg, conn, rok=rok))


def _termin_pit8ar(rok_wyplaty: int) -> date:
    """Termin PIT-8AR za rok wypłaty po przesunięciu na dzień roboczy: 31 stycznia przypadający w sobotę
    albo niedzielę przechodzi na najbliższy dzień roboczy (art. 12 § 5 Ordynacji podatkowej), tak jak w
    terminarzu. Datę ustawową podaje `terminarz_model.pit8ar_roczny`."""
    ustawowa, _opis = terminarz_model.pit8ar_roczny([rok_wyplaty])[0]
    return terminarz_model.przesun_na_dzien_roboczy(ustawowa)


def zapisz_dywidende(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rodzaj: str,
    wspolnik: str,
    rok_obrotowy: int,
    uchwala: date,
    dzien_dywidendy: date | None,
    kwota: Decimal,
    data_wyplaty: date | None,
    podstawa_zaliczki: Decimal | None = None,
    podzial_id: int | None = None,
    udzial: Decimal | None = None,
    zysk_spoza_ryczaltu: bool = False,
) -> WynikDywidendy:
    """Wpis dywidendy albo zaliczki wspólnikowi: podatek 19 % przy wypłacie, termin wpłaty i
    wiersz PIT-8AR. Odmowa, gdy podmiot nie jest spółką z o.o., gdy wspólnik jest osobą prawną (jego dywidenda
    idzie z CIT, art. 22 CIT, a nie z PIT), gdy brakuje daty wypłaty, gdy wypłata przypada w likwidacji
    (KSH art. 275 § 2), gdy dywidenda ma uchwałę przed końcem roku obrotowego (KSH art. 231) albo gdy wpis
    łamie KSH art. 193-195. Okres ksiąg wyznacza `_okres_roku` z roku, uchwały i rodzaju;
    limit zaliczek i duplikat liczą się po tym okresie, nie po numerze roku. Bez ksiąg za ten rok koniec roku to 31.12.
    Pomniejszenie PIT o ryczałt z podziału (art. 30a ust. 19) dostaje dywidenda z podziału zysku z okresu ryczałtu,
    także po wyjściu z ryczałtu. Wypłata z zysku spoza ryczałtu idzie z
    `zysk_spoza_ryczaltu=True`, bez pomniejszenia."""
    wymagaj_spolki_wspolnika(cfg)
    wspolnik_n = _wspolnik(wspolnik)
    rezydencja = uslugi_rezydencja.dla_odbiorcy(conn, wspolnik_n)
    if rezydencja is not None and rezydencja.osoba == "prawna":
        raise NieprawidloweDaneError(
            "Dywidenda wspólnika będącego osobą prawną nie podlega 19 % z PIT: ta stawka dotyczy osób fizycznych "
            "(art. 30a ust. 1 pkt 1 PIT). Dla spółki podatek to CIT (art. 22 ust. 1 CIT), a zwolnienie z art. 22 ust. 4 "
            "CIT zależy od udziału i okresu posiadania. Program tego nie liczy: rozlicz dywidendę poza programem.",
            kod="dywidenda.osoba_prawna",
        )
    kwota_g = _grosze(kwota)
    podstawa_g = None if podstawa_zaliczki is None else _grosze(podstawa_zaliczki)
    okres = _okres_roku(conn, rok_obrotowy, uchwala, rodzaj)
    zaliczki_roku_g = 0
    if rodzaj == podatki_dywidenda.RODZAJ_ZALICZKA:
        # Połowa zysku dotyczy wszystkich wspólników razem (KSH art. 195 § 1), więc liczy się suma zaliczek za ten
        # sam okres ksiąg, a nie za ten sam numer roku.
        zaliczki_roku_g = _suma_zaliczek_okresu(conn, okres)
    dzien_wyplaty = podatki_dywidenda.sprawdz_wpis(
        rodzaj=rodzaj,
        rok_obrotowy=rok_obrotowy,
        poczatek_roku=okres.poczatek,
        koniec_roku=okres.koniec,
        uchwala=uchwala,
        dzien_dywidendy=dzien_dywidendy,
        podstawa_zaliczki_grosze=podstawa_g,
        kwota_grosze=kwota_g,
        data_wyplaty=data_wyplaty,
        zaliczki_roku_grosze=zaliczki_roku_g,
    )
    _wymagaj_bez_duplikatu_dywidendy(
        conn,
        rodzaj=rodzaj,
        wspolnik=wspolnik_n,
        data_wyplaty=dzien_wyplaty,
        kwota_grosze=kwota_g,
        uchwala=uchwala,
        okres=okres,
        podzial_id=podzial_id,
    )
    _wymagaj_poza_likwidacja(conn, dzien_wyplaty)
    limit_g, podzial_n, udzial_bps = _pomniejszenie_estonskie(
        conn,
        rodzaj=rodzaj,
        kwota_grosze=kwota_g,
        uchwala=uchwala,
        rok_obrotowy=rok_obrotowy,
        data_wyplaty=dzien_wyplaty,
        podzial_id=podzial_id,
        udzial=udzial,
        wspolnik=wspolnik_n,
        zysk_spoza_ryczaltu=zysk_spoza_ryczaltu,
    )
    stawka = rejestr_regul.wartosc(rejestr_regul.DYWIDENDA_PIT_STAWKA, dzien_wyplaty)
    # Podstawa w pełnych złotych przed stawką (art. 63 § 1 OP), potem podatek zaokrąglony do złotych.
    wiersz_przed = pit8ar.wiersz_pit8ar(przychod=podatki_dywidenda.podstawa_zlote(kwota), stawka=stawka)
    # Pomniejszenie nie zejdzie PIT poniżej zera: zapisuje się kwotę faktycznie odjętą.
    pomniejszenie_g = min(limit_g, int(wiersz_przed.podatek * 100))
    wiersz = pit8ar.WierszPit8ar(
        przychod=wiersz_przed.przychod,
        stawka=stawka,
        podatek=wiersz_przed.podatek - Decimal(pomniejszenie_g) / 100,
    )
    termin = terminarz_model.termin_zryczaltowanego_podatku(dzien_wyplaty).data
    termin_8ar = _termin_pit8ar(dzien_wyplaty.year)
    ostrzezenia = _ostrzezenia_art233(conn, okres)
    if rezydencja is not None:
        tekst = uslugi_rezydencja.ostrzezenie_certyfikatu(rezydencja, dzien_wyplaty)
        if tekst is not None:
            ostrzezenia = ostrzezenia + (tekst,)

    with operacja(conn, kontekst), transakcja(conn):
        _wymagaj_edytowalnej_daty(cfg, conn, wspolnik=wspolnik_n, data_wyplaty=dzien_wyplaty)
        cur = conn.execute(
            """
            INSERT INTO dywidenda (
                rodzaj, rok_obrotowy, wspolnik, uchwala_data, dzien_dywidendy,
                podstawa_zaliczki_grosze, kwota_grosze, data_wyplaty, pit_grosze, termin_wplaty,
                podzial_id, udzial_bps, pomniejszenie_grosze,
                rezydencja_osoba, rezydencja_kraj, rezydencja_cert_data, rezydencja_cert_wazny_do
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rodzaj,
                rok_obrotowy,
                wspolnik_n,
                uchwala.isoformat(),
                None if dzien_dywidendy is None else dzien_dywidendy.isoformat(),
                podstawa_g,
                kwota_g,
                dzien_wyplaty.isoformat(),
                _grosze(wiersz.podatek),
                termin.isoformat(),
                podzial_n,
                udzial_bps,
                pomniejszenie_g,
                *uslugi_rezydencja.migawka(rezydencja),
            ),
        )
        id_wpisu = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="dywidenda_wpis",
            encja="dywidenda",
            encja_id=id_wpisu,
            dane_po={
                "rodzaj": rodzaj,
                "rok_obrotowy": rok_obrotowy,
                "kwota": str(kwota),
                "pit": str(wiersz.podatek),
                "pomniejszenie": str(Decimal(pomniejszenie_g) / 100),
                "data_wyplaty": dzien_wyplaty.isoformat(),
                "termin_wplaty": termin.isoformat(),
            },
        )

    return WynikDywidendy(
        id=id_wpisu,
        rodzaj=rodzaj,
        wspolnik=wspolnik_n,
        kwota=kwota,
        pit=wiersz.podatek,
        termin_wplaty=termin,
        termin_pit8ar=termin_8ar,
        wiersz=wiersz,
        ostrzezenia=ostrzezenia,
        pomniejszenie=Decimal(pomniejszenie_g) / 100,
        okres_opis=_zdanie_o_okresie(okres),
    )


def wpis_dywidendy(cfg: Konfiguracja, conn: sqlite3.Connection, dywidenda_id: int) -> WpisWspolnika:
    """Czysty odczyt wpisu o numerze z zapisu, żeby okno pokazało, co cofa. Brak wpisu to odmowa."""
    wymagaj_spolki_wspolnika(cfg)
    return _wpis(conn, "dywidenda", dywidenda_id)


def zapisz_odsetki_wspolnika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wspolnik: str,
    kwota: Decimal,
    data_wyplaty: date | None,
    druga_wyplata: bool = False,
) -> WynikOdsetek:
    """Wpis odsetek, które spółka wypłaca wspólnikowi od jego pożyczki: 19 % przy wypłacie
    (PIT art. 30a ust. 1 pkt 1). Odmowa, gdy podmiot nie jest spółką z o.o., gdy odbiorca jest osobą prawną
    (jego odsetki idą z CIT, nie z PIT) i bez daty wypłaty, bo od niej liczy się termin wpłaty. Taka sama wypłata
    jak zapisana wcześniej odmawia, chyba że `druga_wyplata=True` potwierdza drugą, odrębną wypłatę."""
    wymagaj_spolki_wspolnika(cfg)
    wspolnik_n = _wspolnik(wspolnik)
    kwota_g = _grosze(kwota)
    if kwota_g <= 0:
        raise NieprawidloweDaneError("Kwota odsetek musi być dodatnia.", kod="dywidenda.kwota")
    if data_wyplaty is None:
        raise NieprawidloweDaneError(
            "Brak daty wypłaty odsetek: bez niej nie ma podatku ani terminu wpłaty.",
            kod="dywidenda.brak_daty_wyplaty",
        )

    _sprawdz_duplikat_odsetek(
        conn, wspolnik=wspolnik_n, data_wyplaty=data_wyplaty, kwota_grosze=kwota_g, druga_wyplata=druga_wyplata
    )
    rezydencja = uslugi_rezydencja.dla_odbiorcy(conn, wspolnik_n)
    if rezydencja is not None and rezydencja.osoba == "prawna":
        raise NieprawidloweDaneError(
            "Odsetki od pożyczki wspólnika będącego osobą prawną nie podlegają stawce 19 % z PIT: ta stawka "
            "dotyczy osób fizycznych (art. 30a ust. 1 pkt 1 PIT). Dla odbiorcy zagranicznego ustawowa stawka to "
            "20 % z CIT (art. 21 ust. 1 pkt 1 CIT), a stawkę z umowy ustala człowiek. Program tego nie liczy: "
            "rozlicz odsetki poza programem.",
            kod="dywidenda.odsetki_osoba_prawna",
        )
    stawka = rejestr_regul.wartosc(rejestr_regul.ODSETKI_POZYCZKA_PIT_STAWKA, data_wyplaty)
    wiersz = pit8ar.wiersz_pit8ar_grosze(przychod=kwota, stawka=stawka)
    termin = terminarz_model.termin_zryczaltowanego_podatku(data_wyplaty).data
    termin_8ar = _termin_pit8ar(data_wyplaty.year)
    ostrzezenia: tuple[str, ...] = ()
    if rezydencja is not None:
        tekst = uslugi_rezydencja.ostrzezenie_certyfikatu(rezydencja, data_wyplaty)
        if tekst is not None:
            ostrzezenia = (tekst,)

    with operacja(conn, kontekst), transakcja(conn):
        _wymagaj_edytowalnej_daty(cfg, conn, wspolnik=wspolnik_n, data_wyplaty=data_wyplaty)
        cur = conn.execute(
            """
            INSERT INTO odsetki_wspolnika (
                wspolnik, kwota_grosze, data_wyplaty, pit_grosze, termin_wplaty,
                rezydencja_osoba, rezydencja_kraj, rezydencja_cert_data, rezydencja_cert_wazny_do
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                wspolnik_n, kwota_g, data_wyplaty.isoformat(), _grosze(wiersz.podatek), termin.isoformat(),
                *uslugi_rezydencja.migawka(rezydencja),
            ),
        )
        id_wpisu = db.wymagany_lastrowid(cur)
        dziennik.zapisz(
            conn,
            operacja="odsetki_wspolnika_wpis",
            encja="odsetki_wspolnika",
            encja_id=id_wpisu,
            dane_po={
                "kwota": str(kwota),
                "pit": str(wiersz.podatek),
                "data_wyplaty": data_wyplaty.isoformat(),
                "termin_wplaty": termin.isoformat(),
            },
        )

    return WynikOdsetek(
        id=id_wpisu,
        wspolnik=wspolnik_n,
        kwota=kwota,
        pit=wiersz.podatek,
        termin_wplaty=termin,
        termin_pit8ar=termin_8ar,
        wiersz=wiersz,
        ostrzezenia=ostrzezenia,
    )


@dataclass(frozen=True)
class WyplataWspolnika:
    """Jedna wypłata dla wspólnika w roku: dywidenda, zaliczka na dywidendę albo odsetki od pożyczki.
    `rezydencja` to `None`, gdy wypłata zapisana bez rezydencji (zestawienie pyta o nią)."""

    rodzaj: str
    wspolnik: str
    data_wyplaty: date
    kwota: Decimal
    pit: Decimal
    rezydencja: uslugi_rezydencja.Rezydencja | None = None
    #: Numer osoby z kartoteki płacowej, gdy wypłata idzie z umowy zlecenia albo dzieła (`None` dla wspólnika).
    ubezpieczony_id: int | None = None
    #: Podstawa zaliczki zapisana na pozycji listy (`rezydent` albo `ryczalt_20`); `None` dla dywidendy i odsetek,
    #: których podatek liczy się od bieżącej rezydencji.
    podstawa_zaliczki: str | None = None


def wyplaty_wspolnikow(cfg: Konfiguracja, conn: sqlite3.Connection, rok: int) -> tuple[WyplataWspolnika, ...]:
    """Wypłaty wspólników z datą w roku kalendarzowym `rok`, po dacie (dla PIT-u i IFT-1R)."""
    return wyplaty_wspolnikow_miedzy(cfg, conn, date(rok, 1, 1), date(rok, 12, 31))


def wyplaty_wspolnikow_miedzy(
    cfg: Konfiguracja, conn: sqlite3.Connection, od: date, do: date
) -> tuple[WyplataWspolnika, ...]:
    """Wypłaty dochodów wspólników z datą od `od` do `do` włącznie, po dacie. Rezydencja to ta zapisana na wypłacie
    w dniu wypłaty, a nie bieżąca z kartoteki: zmiana kraju po wypłacie nie przenosi jej do innego roku ani formularza."""
    wymagaj_spolki_wspolnika(cfg)
    wiersze = conn.execute(
        "SELECT rodzaj, wspolnik, data_wyplaty, kwota_grosze, pit_grosze, "
        "rezydencja_osoba, rezydencja_kraj, rezydencja_cert_data, rezydencja_cert_wazny_do FROM dywidenda "
        "WHERE data_wyplaty BETWEEN ? AND ? "
        "UNION ALL "
        "SELECT 'odsetki', wspolnik, data_wyplaty, kwota_grosze, pit_grosze, "
        "rezydencja_osoba, rezydencja_kraj, rezydencja_cert_data, rezydencja_cert_wazny_do "
        "FROM odsetki_wspolnika WHERE data_wyplaty BETWEEN ? AND ? "
        "ORDER BY data_wyplaty, wspolnik",
        (od.isoformat(), do.isoformat(), od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple(
        WyplataWspolnika(
            rodzaj=str(w[0]),
            wspolnik=str(w[1]),
            data_wyplaty=date.fromisoformat(str(w[2])),
            kwota=Decimal(int(w[3])) / 100,
            pit=Decimal(int(w[4])) / 100,
            rezydencja=uslugi_rezydencja.z_migawki(str(w[1]), w[5], w[6], w[7], w[8]),
        )
        for w in wiersze
    )


#: Nazwy tabel wpisów wspólnika, jakie przyjmuje usunięcie: dywidenda (i zaliczka) oraz odsetki od pożyczki.
_TABELE_WPISOW = {"dywidenda": "dywidenda", "odsetki": "odsetki_wspolnika"}


@dataclass(frozen=True)
class WpisWspolnika:
    """Zapisany wpis wypłaty wspólnikowi, z numerem w tabeli `tabela` ("dywidenda" albo "odsetki"), do listy
    i usunięcia. `rodzaj` to dywidenda, zaliczka albo odsetki."""

    tabela: str
    id: int
    rodzaj: str
    wspolnik: str
    data_wyplaty: date
    kwota: Decimal
    pit: Decimal
    termin_wplaty: date
    podzial_id: int | None


def _wpisy(conn: sqlite3.Connection, *, warunek: str, parametry: tuple[object, ...]) -> tuple[WpisWspolnika, ...]:
    """Wpisy dywidend, zaliczek i odsetek spełniające `warunek` (ten sam dla obu tabel: data wypłaty albo termin
    wpłaty). Posortowane po dacie wypłaty, potem wspólniku i numerze."""
    dywidendy = conn.execute(
        "SELECT id, rodzaj, wspolnik, data_wyplaty, kwota_grosze, pit_grosze, termin_wplaty, podzial_id "
        f"FROM dywidenda WHERE {warunek}",
        parametry,
    ).fetchall()
    odsetki = conn.execute(
        "SELECT id, wspolnik, data_wyplaty, kwota_grosze, pit_grosze, termin_wplaty "
        f"FROM odsetki_wspolnika WHERE {warunek}",
        parametry,
    ).fetchall()
    wpisy = [
        WpisWspolnika(
            tabela="dywidenda",
            id=int(w[0]),
            rodzaj=str(w[1]),
            wspolnik=str(w[2]),
            data_wyplaty=date.fromisoformat(str(w[3])),
            kwota=Decimal(int(w[4])) / 100,
            pit=Decimal(int(w[5])) / 100,
            termin_wplaty=date.fromisoformat(str(w[6])),
            podzial_id=None if w[7] is None else int(w[7]),
        )
        for w in dywidendy
    ]
    wpisy += [
        WpisWspolnika(
            tabela="odsetki",
            id=int(w[0]),
            rodzaj="odsetki",
            wspolnik=str(w[1]),
            data_wyplaty=date.fromisoformat(str(w[2])),
            kwota=Decimal(int(w[3])) / 100,
            pit=Decimal(int(w[4])) / 100,
            termin_wplaty=date.fromisoformat(str(w[5])),
            podzial_id=None,
        )
        for w in odsetki
    ]
    return tuple(sorted(wpisy, key=lambda w: (w.data_wyplaty, w.wspolnik, w.tabela, w.id)))


def lata_z_pit(conn: sqlite3.Connection) -> frozenset[int]:
    """Lata, w których wypłacono dywidendę, zaliczkę albo odsetki z pobranym PIT, czyli za które płatnik składa
    PIT-8AR (art. 42 ust. 1a ustawy o PIT). Czysty odczyt."""
    wiersze = conn.execute(
        "SELECT data_wyplaty FROM dywidenda WHERE pit_grosze > 0 "
        "UNION SELECT data_wyplaty FROM odsetki_wspolnika WHERE pit_grosze > 0"
    ).fetchall()
    return frozenset(int(str(w[0])[:4]) for w in wiersze)


def wpisy_wspolnikow(cfg: Konfiguracja, conn: sqlite3.Connection, *, rok: int) -> tuple[WpisWspolnika, ...]:
    """Lista wpisów dywidend, zaliczek i odsetek z wypłatą w `rok`, z numerami do usunięcia. Czysty odczyt."""
    wymagaj_spolki_wspolnika(cfg)
    return _wpisy(conn, warunek="substr(data_wyplaty, 1, 4) = ?", parametry=(str(rok),))


def wplaty_do_terminu(cfg: Konfiguracja, conn: sqlite3.Connection, *, od: date) -> tuple[WpisWspolnika, ...]:
    """Wpisy, których termin wpłaty podatku (20. dnia po wypłacie) przypada na `od` albo później. Program nie wie,
    czy wpłata poszła, więc wpis zostaje na liście do terminu. Czysty odczyt."""
    wymagaj_spolki_wspolnika(cfg)
    return _wpisy(conn, warunek="termin_wplaty >= ?", parametry=(od.isoformat(),))


def _wpis(conn: sqlite3.Connection, tabela: str, wpis_id: int) -> WpisWspolnika:
    """Wpis o numerze z rejestru `tabela` (klucz `_TABELE_WPISOW`). Brak to odmowa."""
    znalezione = [w for w in _wpisy(conn, warunek="id = ?", parametry=(wpis_id,)) if w.tabela == tabela]
    if not znalezione:
        nazwa = "dywidendy" if tabela == "dywidenda" else "odsetek"
        raise NieprawidloweDaneError(
            f"Brak {nazwa} nr {wpis_id}. Listę wpisów pokazuje `place wyplaty-lista --rok RRRR`.",
            kod="dywidenda.wpis_brak",
        )
    return znalezione[0]


def usun_wpis(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    tabela: str,
    wpis_id: int,
) -> WpisWspolnika:
    """Usuwa (cofa) błędnie wpisaną dywidendę, zaliczkę albo odsetki (zły wspólnik, kwota albo dzień): kasuje
    wiersz, a z nim jego podatek, pomniejszenie i udział w PIT-8AR i IFT-1R. Pełny stan wiersza zostaje w dzienniku.
    Jedna droga dla `place cofnij-dywidende`, `place wyplata-usun`, okna i strony. Poprawienie wpisu to usunięcie
    i zapisanie na nowo, bo zmiana kwoty przepisałaby podatek i pomniejszenie.

    Odmowa, gdy wypłata przypada w zamkniętym miesiącu (usunięcie zmieniłoby podatek już rozliczony).

    Odmowa, gdy wypłata weszła do złożonego PIT-8AR albo IFT-1R za rok wypłaty: program nie koryguje złożonej
    deklaracji, a usunięcie wiersza przepisałoby ją po fakcie. Złożenie za inny rok tej wypłaty nie dotyczy.

    Odmowa, gdy z tego samego podziału są późniejsze wpisy: ich pomniejszenie liczy się z tego wpisu (limit
    od całego podziału sumuje wszystkich wspólników), więc usunięcie zostawiłoby je obcięte. Najpierw usuwa się
    późniejsze, od ostatniego."""
    wymagaj_spolki_wspolnika(cfg)
    if tabela not in _TABELE_WPISOW:
        raise NieprawidloweDaneError(
            f"Nie ma wpisów w tabeli {tabela!r}: podaj dywidenda (także zaliczkę) albo odsetki.",
            kod="dywidenda.tabela",
        )
    with operacja(conn, kontekst), transakcja(conn):
        wpis = _wpis(conn, tabela, wpis_id)
        _wymagaj_edytowalnej_daty(cfg, conn, wspolnik=wpis.wspolnik, data_wyplaty=wpis.data_wyplaty)
        if wpis.podzial_id is not None:
            pozniejsze = [
                int(r[0])
                for r in conn.execute(
                    "SELECT id FROM dywidenda WHERE podzial_id = ? AND id > ? ORDER BY id DESC",
                    (wpis.podzial_id, wpis.id),
                ).fetchall()
            ]
            if pozniejsze:
                numery = ", ".join(str(n) for n in pozniejsze)
                raise NieprawidloweDaneError(
                    f"Dywidenda nr {wpis.id} z podziału nr {wpis.podzial_id} ma późniejsze wpisy z tego podziału: "
                    f"nr {numery}. Ich pomniejszenie PIT liczy się od tego wpisu, więc cofnięcie zostawiłoby je "
                    f"obcięte. Najpierw cofnij wpisy nr {numery}, od ostatniego, a potem nr {wpis.id}.",
                    kod="dywidenda.podzial_uzyty",
                )
        nazwa_tabeli = _TABELE_WPISOW[tabela]
        kursor = conn.execute(f"SELECT * FROM {nazwa_tabeli} WHERE id = ?", (wpis.id,))
        # Cały wiersz sprzed usunięcia, a obok niego rodzaj i kwoty w złotych, jednakowo dla obu tabel.
        dane_przed = dict(zip((k[0] for k in kursor.description), kursor.fetchone()))
        dane_przed |= {"rodzaj": wpis.rodzaj, "kwota": str(wpis.kwota), "pit": str(wpis.pit)}
        conn.execute(f"DELETE FROM {nazwa_tabeli} WHERE id = ?", (wpis.id,))
        dziennik.zapisz(
            conn,
            operacja="wyplata_wspolnika_usuniecie",
            encja=nazwa_tabeli,
            encja_id=wpis.id,
            dane_przed=dane_przed,
            dane_po=None,
        )
    return wpis
