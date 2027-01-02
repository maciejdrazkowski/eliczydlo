"""Usługa roku podatkowego CIT: okres roku, odpowiedzi o roku, ustawienia CIT i sprawdzenie jednego roku w roku kalendarzowym.

Zapisy idą przez oświadczenia rdzenia i kartotekę `profil_cit`. Każdy zapis sprawdza stan po zmianie w tej samej
transakcji, więc odmowa cofa zmianę.
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.cit.dane import (
    DaneRokPodatkowy,
    DaneTerminuZeznania,
    OdpowiedziRok,
    OpiszRok,
    PodgladProfilu,
    PokazRok,
    PoprawProfil,
    ProfilCit,
    RodzajPodatnika,
    RodzajRoku,
    SposobZaliczek,
    StatusCit,
    WynikRok,
    WynikZapisu,
    ZapiszProfil,
)
from eliczydlo.moduly.cit.reguly_rok import WYBOR_ROK_PODATKOWY
from eliczydlo.moduly.cit.reguly_zeznanie import KLUCZ_USTALENIA, WYBOR_ZEZNANIE
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen import usluga_zlozenia as rdzen_zlozenia
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, StatusZlozenia, Zlozenie
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.baza import okno
from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.silnik.okres import Okres, dzien_po, dzien_przed
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.wybor import Stan
from eliczydlo.silnik.zegar import WARSZAWA

KODY_ODMOW: tuple[str, ...] = (
    "cit.brak_roku_podatkowego",
    "cit.brak_odpowiedzi",
    "cit.brak_profilu",
    "cit.rodzaj_podatnika_nieobslugiwany",
    "cit.dwa_lata_w_roku",
    "cit.zaliczki_kwartalne_niedozwolone",
    "cit.profil_podstawa_pusta",
)

# Rodzaj oświadczeń o roku. Kod oświadczenia to nazwa pola, a okres to dokładnie rok podatkowy.
RODZAJ_ROK = "cit.rok"
_POLA_ODPOWIEDZI = ("rodzaj_roku", "rodzaj_podatnika", "dzien_rozpoczecia", "numer_roku")
_POWOD_NOWEJ_ODPOWIEDZI = "Nowa odpowiedź"
_TABELA_PROFILU = "profil_cit"
_STATUSY_KWARTALNE = (StatusCit.MALY, StatusCit.ROZPOCZYNAJACY)


def rok_podatkowy(k: Kontekst, dzien: date) -> Okres:
    """Rok podatkowy dla dnia: okres obrotowy, sprawdzony regułą art. 8 ustawy o CIT. Niczego nie zapisuje."""
    okres = _okres_obrotowy(k, dzien)
    cechy = k.firma.na_dzien(okres.do)
    dostepnosc = WYBOR_ROK_PODATKOWY.dostepnosc(cechy, okres.do)
    if dostepnosc.stan is not Stan.LICZY:
        # Odmowa formy idzie przed odpowiedziami, bo dla JDG i spółki cywilnej nie ma roku do sprawdzenia.
        if dostepnosc.odmowa is None:
            raise ValueError("Wybór bez liczenia musi mieć odmowę.")
        raise _odmowa_z_opisu(dostepnosc.odmowa)
    odpowiedzi = odpowiedzi_roku(k, okres)
    policz(
        WYBOR_ROK_PODATKOWY,
        DaneRokPodatkowy(okres, odpowiedzi.rodzaj_roku),
        cechy=cechy,
        na_dzien=okres.do,
        przepisy=k.przepisy,
    )
    return okres


def rok_numer(k: Kontekst, rok: Okres, przesuniecie: int) -> Okres:
    """Rok oddalony o `przesuniecie` lat podatkowych: w przód przez dzień po końcu, w tył przez dzień przed początkiem."""
    wynik = rok
    for _ in range(abs(przesuniecie)):
        if przesuniecie > 0:
            wynik = rok_podatkowy(k, dzien_po(wynik.do))
        else:
            wynik = rok_podatkowy(k, dzien_przed(wynik.od))
    return wynik


def profil(k: Kontekst, dzien: date) -> ProfilCit:
    wiersz = okno.na_dzien(k.conn, _TABELA_PROFILU, dzien)
    if wiersz is None:
        raise Odmowa(
            kod="cit.brak_profilu",
            komunikat="Nie ma ustawień CIT na ten dzień.",
            co_dalej="Zapisz status podatnika i sposób wpłacania zaliczek.",
            pole="status",
        )
    return _profil_z_wiersza(wiersz)


def odpowiedzi_roku(k: Kontekst, rok: Okres) -> OdpowiedziRok:
    wartosci = {kod: _odpowiedz(k, rok, kod) for kod in _POLA_ODPOWIEDZI}
    return OdpowiedziRok(
        rodzaj_roku=RodzajRoku(wartosci["rodzaj_roku"]),
        rodzaj_podatnika=RodzajPodatnika(wartosci["rodzaj_podatnika"]),
        dzien_rozpoczecia=date.fromisoformat(wartosci["dzien_rozpoczecia"]),
        numer_roku=int(wartosci["numer_roku"]),
    )


def sprawdz_podatnika(k: Kontekst, rok: Okres) -> None:
    """Program liczy tylko zwykły CIT. Banki, SKOK, grupy kapitałowe i fundacje rodzinne dostają odmowę przed kwotami."""
    rodzaj = RodzajPodatnika(_odpowiedz(k, rok, "rodzaj_podatnika"))
    if rodzaj is not RodzajPodatnika.ZWYKLY:
        raise Odmowa(
            kod="cit.rodzaj_podatnika_nieobslugiwany",
            komunikat="Program nie rozlicza banków, SKOK, podatkowych grup kapitałowych ani fundacji rodzinnych.",
            co_dalej="Rozlicz ten podmiot poza programem.",
            pole="rodzaj",
        )


def sprawdz_jeden_rok_w_roku(k: Kontekst, rok_kalendarzowy: int) -> None:
    """Dwa lata podatkowe rozliczane tym samym zeznaniem nie mogą kończyć się w tym samym roku kalendarzowym.

    Zeznanie zależy od formy: ryczałt od dochodów spółek (CIT-8E) albo pozostałe (CIT-8). Bez ustawień to pozostałe.
    """
    liczniki = {True: 0, False: 0}
    for okres_obrotowy in ksiegi_usluga.okresy_obrotowe(k):
        if okres_obrotowy.okres.do.year == rok_kalendarzowy:
            liczniki[_ryczalt(k, okres_obrotowy.okres)] += 1
    if any(liczba > 1 for liczba in liczniki.values()):
        raise Odmowa(
            kod="cit.dwa_lata_w_roku",
            komunikat=(
                f"Dwa lata podatkowe rozliczane tym samym zeznaniem kończą się w {rok_kalendarzowy} roku. "
                "Program tego nie obsługuje."
            ),
            co_dalej="Popraw okres obrotowy w księgach albo rozlicz te lata poza programem.",
            pole="okres",
        )


def pokaz_rok(k: Kontekst, p: PokazRok) -> WynikRok:
    okres = rok_podatkowy(k, p.dzien)
    return WynikRok(
        okres=okres,
        zdanie=f"Rok podatkowy od {okres.od:%d.%m.%Y} do {okres.do:%d.%m.%Y}.",
    )


def opisz_rok(k: Kontekst, p: OpiszRok) -> WynikZapisu:
    okres = _okres_obrotowy(k, p.rok)
    wartosci = {
        "rodzaj_roku": p.rodzaj_roku.value,
        "rodzaj_podatnika": p.rodzaj_podatnika.value,
        "dzien_rozpoczecia": p.dzien_rozpoczecia.isoformat(),
        "numer_roku": str(p.numer_roku),
    }
    with transakcja(k.conn):
        for kod in wartosci:
            stary = rdzen_zapisy.oswiadczenie(k, RODZAJ_ROK, kod, okres)
            if stary is not None:
                rdzen_zapisy.cofnij_oswiadczenie(k, stary.id, _POWOD_NOWEJ_ODPOWIEDZI)
        ids = {
            kod: rdzen_zapisy.zapisz_oswiadczenie(k, RODZAJ_ROK, kod, okres, wartosc, k.zegar.dzis())
            for kod, wartosc in wartosci.items()
        }
        _sprawdz_wszystkie_lata(k)
    return WynikZapisu(
        id=ids["rodzaj_roku"],
        zdanie=f"Zapisano odpowiedzi o roku od {okres.od:%d.%m.%Y} do {okres.do:%d.%m.%Y}.",
    )


def podglad_zapisu_profilu(k: Kontekst, p: ZapiszProfil) -> PodgladProfilu:
    _sprawdz_profilu(p.status, p.zaliczki, p.podstawa)
    return PodgladProfilu(od=p.od, status=p.status, zaliczki=p.zaliczki, podstawa=p.podstawa)


def podglad_poprawy_profilu(k: Kontekst, p: PoprawProfil) -> PodgladProfilu:
    _sprawdz_profilu(p.status, p.zaliczki, p.podstawa)
    return PodgladProfilu(od=p.od, status=p.status, zaliczki=p.zaliczki, podstawa=p.podstawa)


def zapisz_profil(k: Kontekst, p: ZapiszProfil) -> WynikZapisu:
    _sprawdz_profilu(p.status, p.zaliczki, p.podstawa)
    with transakcja(k.conn):
        profil_id = okno.zmien_od(
            k.conn,
            _TABELA_PROFILU,
            p.od,
            {"status": p.status.value, "zaliczki": p.zaliczki.value, "podstawa": p.podstawa},
            teraz=k.zegar.teraz(),
        )
        po = _wczytaj_profil(k.conn, profil_id)
        if po is None:
            raise ValueError(f"Zapisany profil CIT {profil_id} nie istnieje.")
        dziennik.zapisz(k, "cit.profil_zapisz", _TABELA_PROFILU, profil_id, None, po)
        _sprawdz_wszystkie_lata(k)
    return WynikZapisu(id=profil_id, zdanie=f"Zapisano ustawienia CIT od {p.od:%d.%m.%Y}.")


def popraw_profil(k: Kontekst, p: PoprawProfil) -> WynikZapisu:
    _sprawdz_profilu(p.status, p.zaliczki, p.podstawa)
    with transakcja(k.conn):
        przed = _wczytaj_profil(k.conn, p.profil_id)
        if przed is None:
            raise Odmowa(
                kod="cit.brak_profilu",
                komunikat="Nie ma ustawień CIT o tym numerze.",
                co_dalej="Wybierz ustawienie z listy.",
                pole="profil_id",
            )
        _przesun_poczatek(k.conn, przed, p.od)
        k.conn.execute(
            "UPDATE profil_cit SET status = ?, zaliczki = ?, podstawa = ? WHERE id = ?",
            (p.status.value, p.zaliczki.value, p.podstawa, p.profil_id),
        )
        po = _wczytaj_profil(k.conn, p.profil_id)
        if po is None:
            raise ValueError(f"Poprawiony profil CIT {p.profil_id} nie istnieje.")
        dziennik.zapisz(k, "cit.profil_popraw", _TABELA_PROFILU, p.profil_id, przed, po)
        _sprawdz_wszystkie_lata(k)
    return WynikZapisu(id=p.profil_id, zdanie=f"Poprawiono ustawienia CIT od {p.od:%d.%m.%Y}.")


def _przesun_poczatek(conn: sqlite3.Connection, przed: ProfilCit, od: date) -> None:
    # Okno przed poprawianym kończy się dzień przed jego początkiem, więc zmiana początku przesuwa też jego koniec.
    # Przy przesuwaniu w przód najpierw rusza się poprawiane okno, przy cofaniu poprzednie, żeby okna nie nachodziły.
    if od == przed.od:
        return
    if przed.do is not None and od > przed.do:
        raise Odmowa(
            kod="cit.profil_poczatek_po_koncu",
            komunikat="Nowy początek jest po końcu tych ustawień.",
            co_dalej="Wybierz dzień, w którym te ustawienia jeszcze obowiązują.",
            pole="od",
        )
    poprzedni = okno.na_dzien(conn, _TABELA_PROFILU, dzien_przed(przed.od))
    if poprzedni is not None and od <= date.fromisoformat(poprzedni["od"]):
        raise Odmowa(
            kod="cit.profil_poczatek_przed_poprzednim",
            komunikat="Nowy początek wypadłby przed początek poprzednich ustawień.",
            co_dalej="Wybierz dzień po początku poprzednich ustawień.",
            pole="od",
        )
    if poprzedni is None:
        _zapisz_okno(conn, "UPDATE profil_cit SET od = ? WHERE id = ?", (od.isoformat(), przed.id))
    elif od > przed.od:
        _zapisz_okno(conn, "UPDATE profil_cit SET od = ? WHERE id = ?", (od.isoformat(), przed.id))
        _zapisz_okno(conn, "UPDATE profil_cit SET do = ? WHERE id = ?", (dzien_przed(od).isoformat(), poprzedni["id"]))
    else:
        _zapisz_okno(conn, "UPDATE profil_cit SET do = ? WHERE id = ?", (dzien_przed(od).isoformat(), poprzedni["id"]))
        _zapisz_okno(conn, "UPDATE profil_cit SET od = ? WHERE id = ?", (od.isoformat(), przed.id))


def _zapisz_okno(conn: sqlite3.Connection, sql: str, wartosci: tuple[str | int, ...]) -> None:
    # Wyzwalacz nakładania okien podaje powód jako tekst, więc zamieniamy go na odmowę, a nie surowy błąd bazy.
    try:
        conn.execute(sql, wartosci)
    except sqlite3.IntegrityError as blad:
        odmowa = jako_odmowa(blad)
        if odmowa is None:
            raise
        raise odmowa from blad


def _okres_obrotowy(k: Kontekst, dzien: date) -> Okres:
    # Bez okresu obrotowego dzień z przyszłości dostaje kolejne lata po ostatnim okresie, a dzień miniony to odmowa.
    try:
        return ksiegi_usluga.okres_obrotowy_na_dzien(k, dzien).okres
    except Odmowa as blad:
        if blad.kod != "ksiegi.brak_okresu_obrotowego":
            raise
        okresy = ksiegi_usluga.okresy_obrotowe(k)
        if dzien <= k.zegar.dzis() or not okresy:
            raise _brak_roku(dzien) from blad
        okres = okresy[-1].okres
        while okres.do < dzien:
            okres = _rok_po(okres)
        return okres


def _rok_po(rok: Okres) -> Okres:
    od = dzien_po(rok.do)
    return Okres(od, dzien_przed(_dwanascie_miesiecy_po(od)))


def _dwanascie_miesiecy_po(dzien: date) -> date:
    # Dzień 29 lutego w roku bez takiego dnia schodzi na ostatni dzień miesiąca, a nie wpada w następny miesiąc.
    rok = dzien.year + 1
    return date(rok, dzien.month, min(dzien.day, calendar.monthrange(rok, dzien.month)[1]))


def _brak_roku(dzien: date) -> Odmowa:
    return Odmowa(
        kod="cit.brak_roku_podatkowego",
        komunikat=f"Nie ma roku podatkowego dla dnia {dzien:%d.%m.%Y}.",
        co_dalej="Dodaj okres obrotowy w księgach.",
        pole="dzien",
    )


def _odpowiedz(k: Kontekst, rok: Okres, kod: str) -> str:
    wpis = rdzen_zapisy.oswiadczenie(k, RODZAJ_ROK, kod, rok)
    if wpis is None:
        raise Odmowa(
            kod="cit.brak_odpowiedzi",
            komunikat="Brakuje odpowiedzi potrzebnej do rozliczenia tego roku.",
            co_dalej="Uzupełnij odpowiedzi za ten rok podatkowy.",
            pole=kod,
        )
    return wpis.wartosc


def _ryczalt(k: Kontekst, okres: Okres) -> bool:
    try:
        return profil(k, okres.do).status is StatusCit.RYCZALT
    except Odmowa as blad:
        if blad.kod != "cit.brak_profilu":
            raise
        return False


def _sprawdz_wszystkie_lata(k: Kontekst) -> None:
    for rok in sorted({okres.okres.do.year for okres in ksiegi_usluga.okresy_obrotowe(k)}):
        sprawdz_jeden_rok_w_roku(k, rok)


def _sprawdz_profilu(status: StatusCit, zaliczki: SposobZaliczek, podstawa: str) -> None:
    if zaliczki is SposobZaliczek.KWARTALNA and status not in _STATUSY_KWARTALNE:
        raise Odmowa(
            kod="cit.zaliczki_kwartalne_niedozwolone",
            komunikat="Zaliczki kwartalne może płacić mały podatnik albo podatnik w pierwszym roku działalności.",
            co_dalej="Wybierz zaliczki miesięczne albo popraw status.",
            pole="zaliczki",
        )
    if not podstawa.strip():
        raise Odmowa(
            kod="cit.profil_podstawa_pusta",
            komunikat="Wpisz, skąd wiadomo, że status jest taki.",
            co_dalej="Podaj podstawę statusu, np. dokument albo stan z ksiąg.",
            pole="podstawa",
        )


def _wczytaj_profil(conn: sqlite3.Connection, profil_id: int) -> ProfilCit | None:
    kursor = conn.cursor()
    kursor.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = kursor.execute(
        f"SELECT * FROM {_TABELA_PROFILU} WHERE id = ?", (profil_id,)
    ).fetchone()
    if wiersz is None:
        return None
    return _profil_z_wiersza(wiersz)


def _profil_z_wiersza(wiersz: sqlite3.Row) -> ProfilCit:
    do: str | None = wiersz["do"]
    return ProfilCit(
        id=wiersz["id"],
        status=StatusCit(wiersz["status"]),
        zaliczki=SposobZaliczek(wiersz["zaliczki"]),
        podstawa=wiersz["podstawa"],
        od=date.fromisoformat(wiersz["od"]),
        do=None if do is None else date.fromisoformat(do),
    )


def _odmowa_z_opisu(opis: OpisOdmowy) -> Odmowa:
    return Odmowa(
        kod=opis.kod,
        komunikat=opis.komunikat,
        co_dalej=opis.co_dalej,
        pole=opis.pole,
        przepisy=opis.przepisy,
    )


# Rodzaj zeznania w rejestrze złożeń urzędu, pod którym program zapisuje CIT-8.
RODZAJ_ZLOZENIA_CIT8 = "CIT-8"
_STATUSY_PIERWOTNEGO = (StatusZlozenia.WYSLANE, StatusZlozenia.PRZYJETE)


def termin_zeznania(k: Kontekst, rok: Okres) -> Termin:
    """Termin zeznania za rok: koniec trzeciego miesiąca roku następnego, art. 27 ust. 1 ustawy o CIT."""
    obliczenie = policz(
        WYBOR_ZEZNANIE,
        DaneTerminuZeznania(koniec_roku=rok.do),
        cechy=k.firma.na_dzien(rok.do),
        na_dzien=rok.do,
        przepisy=k.przepisy,
    )
    termin = obliczenie.termin(KLUCZ_USTALENIA)
    if termin is None:
        raise ValueError("Zeznanie CIT bez terminu to błąd programu.")
    return termin


def data_zlozenia_zeznania(k: Kontekst, rok: Okres) -> date | None:
    """Dzień pierwotnego zeznania: najstarsze czynne złożenie wysłane albo przyjęte. Odrzucone pomija się."""
    pierwotne = [z for z in _zlozenia_cit8(k, rok) if z.status in _STATUSY_PIERWOTNEGO]
    if not pierwotne:
        return None
    return _dzien(min(pierwotne, key=lambda z: z.zlozono).zlozono)


def daty_zeznan(k: Kontekst, rok: Okres) -> tuple[date, ...]:
    """Dni wszystkich nieodrzuconych złożeń CIT-8 za rok, rosnąco."""
    return tuple(
        sorted(_dzien(z.zlozono) for z in _zlozenia_cit8(k, rok) if z.status is not StatusZlozenia.ODRZUCONE)
    )


def _zlozenia_cit8(k: Kontekst, rok: Okres) -> tuple[Zlozenie, ...]:
    return rdzen_zlozenia.zlozenia(k, KanalZlozenia.URZAD, RODZAJ_ZLOZENIA_CIT8, f"{rok.do.year:04d}")


def _dzien(zlozono: datetime) -> date:
    # Złożenie zapisane w UTC ma dzień w Polsce, bo tam leży urząd i termin.
    return zlozono.astimezone(WARSZAWA).date()

