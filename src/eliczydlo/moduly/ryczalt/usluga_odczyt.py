"""Odczyt ewidencji ryczałtu: wiersze okresu z częściami stawek, sumy, liczba wpisów, numery dowodów i dostępność.

Wiersze są takie, jak zapisano w bazie, także storna i poprawki. Części liczy `silnik.licz.policz` tymi samymi
regułami co przychód podatnika, ale z kwot sprzed zmniejszeń: zmniejszenia nie obniżają narastającego przychodu
punktu 4. Ewidencja jest całej firmy, przed udziałem i podziałem.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.rdzen.dane_zapisy import KwotaWpisana, Oswiadczenie
from eliczydlo.moduly.ryczalt import baza
from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu, RodzajZapisu
from eliczydlo.moduly.ryczalt.dane_odczyt import CzescWiersza, Ewidencja, PokazEwidencje, WierszEwidencji
from eliczydlo.moduly.ryczalt.dane_przychod import DaneUdzialu
from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki
from eliczydlo.moduly.ryczalt.dane_ustalenia import KolejnoscDnia, RozliczenieNajmu, UstalenieNajmu
from eliczydlo.moduly.ryczalt.podstawy import INNA_FORMA, INNA_KSIEGA, SPOLKA_ZOO
from eliczydlo.moduly.ryczalt.reguly_przychod_wpisu import PRZYCHOD_UDZIALU
from eliczydlo.moduly.ryczalt.reguly_stawki import STAWKA_PRZYCHODU
from eliczydlo.moduly.ryczalt.usluga_ustalenia import RODZAJ_KWOT_POZA_FIRMA, RODZAJ_POTWIERDZENIA, rozliczenie_najmu
from eliczydlo.moduly.ryczalt.usluga_zmniejszenia import POCZATEK
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Dostepnosc, Stan

UWAGA_PRZED_POCZATKIEM = "Wpis sprzed 1 stycznia 2025 r. nie ma części stawek w tym programie."
UWAGA_MALZONEK = "Najem rozlicza małżonek."
# Limit punktu 4 w spółce cywilnej ustala się u wspólnika, więc tu nie narasta.
UWAGA_U_WSPOLNIKA = "Limit punktu 4 ustala się u wspólnika."
UWAGA_BEZ_CZESCI = "Zmniejszenie nie ma części, do których się odnosi."
UWAGA_ZA_DUZE = "Zmniejszenie jest większe niż części wpisu, którego dotyczy."

_KOMUNIKAT_BRAK_ODPOWIEDZI = (
    "Limit punktu 4 jest wspólny dla wszystkich firm podatnika, a brakuje odpowiedzi o przychodach spoza tej firmy."
)
_CO_DALEJ_BRAK_ODPOWIEDZI = "Odpowiedz w ustaleniach ryczałtu."

# Kolejność w tym samym dniu: kwota spoza firmy jest przed wpisem firmy albo po nim, jak w przychodzie podatnika.
_RANGA_WPISU = 1
_RANGA_KOLEJNOSCI: dict[KolejnoscDnia, int] = {KolejnoscDnia.PRZED: 0, KolejnoscDnia.PO: 2}
_ZRODLA: dict[str, ZrodloPrzychodu] = {zrodlo.value: zrodlo for zrodlo in ZrodloPrzychodu}
_RODZAJE_DOWODU = (RodzajWpisu.PRZYCHOD, RodzajWpisu.ZBYCIE)

_KOLUMNY = (
    "r.id, r.data_wpisu, r.data_uzyskania, r.numer_dowodu, r.rodzaj_wpisu, r.zrodlo, r.punkt, r.kwota_gr, "
    "r.podmiot_powiazany, r.dotyczy_id, r.nr_ksef, r.kontrahent_kraj, r.kontrahent_numer, r.bez_kontrahenta, "
    "r.data_otrzymania, r.uwagi, r.rodzaj_zapisu, r.koryguje_id"
)

type _Wiersz = tuple[
    int,
    str,
    str,
    str,
    str,
    str,
    str,
    int,
    int | None,
    int | None,
    str | None,
    str | None,
    str | None,
    int | None,
    str | None,
    str | None,
    str,
    int | None,
]


@dataclass(frozen=True, slots=True)
class _Wpis:
    # Wiersz tabeli po zamianie typów. Kwota ze znakiem, w złotych.
    id: int
    data_wpisu: date
    data_uzyskania: date
    numer_dowodu: str
    rodzaj: RodzajWpisu
    zrodlo: ZrodloPrzychodu
    punkt: Punkt
    kwota: Decimal
    powiazany: bool | None
    dotyczy_id: int | None
    nr_ksef: str | None
    kontrahent_kraj: str | None
    kontrahent_numer: str | None
    bez_kontrahenta: bool | None
    data_otrzymania: date | None
    uwagi: str | None
    zapis: RodzajZapisu
    koryguje_id: int | None


@dataclass(frozen=True, slots=True)
class _Wyliczenie:
    czesci: tuple[CzescWiersza, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Stan:
    # Stan przebiegu liczenia. Słowniki zmieniają się w miejscu, a sama dataklasa jest niezmienna.
    k: Kontekst
    # Wpisy, które storno znosi. Nie podnoszą narastającego punktu 4 ani nie przyjmują zmniejszeń.
    storniki: frozenset[int]
    # Części każdego policzonego wpisu, także storna i wpisy odmówione, które mają `()`.
    czesci: dict[int, tuple[CzescWiersza, ...]]
    # Części dodatnich wpisów, od których zmniejszenia zdejmują kwoty.
    pozostale: dict[int, tuple[CzescWiersza, ...]]
    # Przychód punktu 4 od 1 stycznia, osobno dla roku i źródła.
    wczesniej: dict[tuple[int, ZrodloPrzychodu], Decimal]


def ewidencja(k: Kontekst, p: PokazEwidencje) -> Ewidencja:
    okres = p.okres
    wpisy = _wpisy(k, okres.do)
    storniki = _storniki(wpisy)
    wyliczone = _przelicz(k, okres, wpisy, storniki)
    lp = _numery_lp(wpisy)
    widoczne = tuple(w for w in wpisy if okres.od <= w.data_uzyskania <= okres.do)
    return Ewidencja(
        wiersze=tuple(_wiersz(w, lp.get(w.id), wyliczone[w.id], storniki) for w in widoczne),
        suma=_suma(widoczne, ZrodloPrzychodu.DZIALALNOSC),
        suma_najmu=_suma(widoczne, ZrodloPrzychodu.NAJEM_PRYWATNY),
        uwagi=tuple(dict.fromkeys(uwaga for w in widoczne for uwaga in wyliczone[w.id].uwagi)),
    )


def liczba_wpisow(k: Kontekst, okres: Okres) -> int:
    wpisy = _wpisy(k, okres.do)
    storniki = _storniki(wpisy)
    return sum(
        1
        for w in wpisy
        if _czynny(w, storniki)
        and w.zrodlo is ZrodloPrzychodu.DZIALALNOSC
        and okres.od <= w.data_uzyskania <= okres.do
    )


def numery_dowodow(k: Kontekst, okres: Okres) -> tuple[str, ...]:
    wpisy = _wpisy(k, okres.do)
    storniki = _storniki(wpisy)
    return tuple(
        dict.fromkeys(
            w.numer_dowodu
            for w in wpisy
            if _czynny(w, storniki)
            and w.zrodlo is ZrodloPrzychodu.DZIALALNOSC
            and w.rodzaj in _RODZAJE_DOWODU
            and okres.od <= w.data_uzyskania <= okres.do
        )
    )


def dostepnosc_ewidencji(k: Kontekst, dzien: date) -> Dostepnosc:
    cechy = k.firma.na_dzien(dzien)
    if cechy.forma is Forma.SPOLKA_ZOO:
        return Dostepnosc(stan=Stan.NIE_DOTYCZY, odmowa=SPOLKA_ZOO)
    if cechy.forma is Forma.SPOLKA_CYWILNA:
        if cechy.ksiega is Ksiega.EWIDENCJA_RYCZALTU:
            return Dostepnosc(stan=Stan.LICZY, odmowa=None)
        return Dostepnosc(stan=Stan.NIE_DOTYCZY, odmowa=INNA_FORMA)
    # Najem prywatny u JDG na skali i podatku liniowym zapisuje się w tej ewidencji, więc ona też się liczy.
    if cechy.opodatkowanie in (Opodatkowanie.SKALA, Opodatkowanie.LINIOWY):
        return Dostepnosc(stan=Stan.LICZY, odmowa=None)
    if cechy.ksiega is Ksiega.EWIDENCJA_RYCZALTU:
        return Dostepnosc(stan=Stan.LICZY, odmowa=None)
    return Dostepnosc(stan=Stan.NIE_DOTYCZY, odmowa=INNA_KSIEGA)


def _wpisy(k: Kontekst, koniec: date) -> tuple[_Wpis, ...]:
    # Cała historia do końca okresu: zmniejszenie może wskazywać wpis z wcześniejszego roku.
    wiersze: list[_Wiersz] = k.conn.execute(
        f"SELECT {_KOLUMNY} FROM {sql_czynne(baza.TABELA)} AS r "
        "WHERE r.data_uzyskania <= ? ORDER BY r.data_uzyskania, r.id",
        (koniec.isoformat(),),
    ).fetchall()
    return tuple(_z_wiersza(wiersz) for wiersz in wiersze)


def _z_wiersza(wiersz: _Wiersz) -> _Wpis:
    (
        id_,
        data_wpisu,
        data_uzyskania,
        numer,
        rodzaj,
        zrodlo,
        punkt,
        kwota_gr,
        powiazany,
        dotyczy_id,
        nr_ksef,
        kraj,
        numer_kontrahenta,
        bez_kontrahenta,
        data_otrzymania,
        uwagi,
        zapis,
        koryguje_id,
    ) = wiersz
    return _Wpis(
        id=id_,
        data_wpisu=date.fromisoformat(data_wpisu),
        data_uzyskania=date.fromisoformat(data_uzyskania),
        numer_dowodu=numer,
        rodzaj=RodzajWpisu(rodzaj),
        zrodlo=ZrodloPrzychodu(zrodlo),
        punkt=Punkt(punkt),
        # Kwota w groszach, ze znakiem, zamieniona na złote bez zaokrąglania.
        kwota=Decimal(kwota_gr).scaleb(-2),
        powiazany=None if powiazany is None else bool(powiazany),
        dotyczy_id=dotyczy_id,
        nr_ksef=nr_ksef,
        kontrahent_kraj=kraj,
        kontrahent_numer=numer_kontrahenta,
        bez_kontrahenta=None if bez_kontrahenta is None else bool(bez_kontrahenta),
        data_otrzymania=None if data_otrzymania is None else date.fromisoformat(data_otrzymania),
        uwagi=uwagi,
        zapis=RodzajZapisu(zapis),
        koryguje_id=koryguje_id,
    )


def _storniki(wpisy: tuple[_Wpis, ...]) -> frozenset[int]:
    return frozenset(w.koryguje_id for w in wpisy if w.zapis is RodzajZapisu.STORNO and w.koryguje_id is not None)


def _czynny(w: _Wpis, storniki: frozenset[int]) -> bool:
    # Storno nie jest czynne, a wpis, który storno znosi, już nie jest czynny. Poprawka jest czynna.
    return w.zapis is not RodzajZapisu.STORNO and w.id not in storniki


def _numery_lp(wpisy: tuple[_Wpis, ...]) -> dict[int, int]:
    # Lp. liczy się od 1 w roku, tylko dla działalności, także dla storna i poprawki.
    numery: dict[int, int] = {}
    licznik: dict[int, int] = {}
    for w in wpisy:
        if w.zrodlo is ZrodloPrzychodu.DZIALALNOSC:
            rok = w.data_uzyskania.year
            licznik[rok] = licznik.get(rok, 0) + 1
            numery[w.id] = licznik[rok]
    return numery


def _suma(wpisy: tuple[_Wpis, ...], zrodlo: ZrodloPrzychodu) -> Decimal:
    return sum((w.kwota for w in wpisy if w.zrodlo is zrodlo), Decimal(0))


def _przelicz(
    k: Kontekst, okres: Okres, wpisy: tuple[_Wpis, ...], storniki: frozenset[int]
) -> dict[int, _Wyliczenie]:
    st = _Stan(k=k, storniki=storniki, czesci={}, pozostale={}, wczesniej={})
    wyliczone: dict[int, _Wyliczenie] = {}
    for zdarzenie in _zdarzenia(k, okres, wpisy):
        if isinstance(zdarzenie, KwotaWpisana):
            _dodaj_poza_firma(st, zdarzenie)
        else:
            wyliczone[zdarzenie.id] = _wylicz(st, zdarzenie)
    return wyliczone


def _zdarzenia(k: Kontekst, okres: Okres, wpisy: tuple[_Wpis, ...]) -> tuple[_Wpis | KwotaWpisana, ...]:
    # Wpisy firmy i kwoty spoza firmy idą jedną osią, bo od nich zależy narastający punkt 4.
    klucze: list[tuple[tuple[date, int, int], _Wpis | KwotaWpisana]] = [
        ((w.data_uzyskania, _RANGA_WPISU, w.id), w) for w in wpisy
    ]
    for rok in sorted({w.data_uzyskania.year for w in wpisy if w.data_uzyskania >= POCZATEK}):
        kwoty = rdzen_zapisy.kwoty_wpisane(
            k, RODZAJ_KWOT_POZA_FIRMA, Okres(date(rok, 1, 1), _koniec_roku(rok, okres))
        )
        for kwota in kwoty:
            klucze.append(((kwota.okres.od, _RANGA_KOLEJNOSCI[_kolejnosc(kwota)], kwota.id), kwota))
    klucze.sort(key=lambda para: para[0])
    return tuple(zdarzenie for _, zdarzenie in klucze)


def _kolejnosc(kwota: KwotaWpisana) -> KolejnoscDnia:
    return KolejnoscDnia(kwota.kod.split("/")[1])


def _dodaj_poza_firma(st: _Stan, kwota: KwotaWpisana) -> None:
    zrodlo = _ZRODLA.get(kwota.kod.split("/", 1)[0])
    if zrodlo is None:
        return
    klucz = (kwota.okres.od.year, zrodlo)
    st.wczesniej[klucz] = st.wczesniej.get(klucz, Decimal(0)) + kwota.kwota


def _wylicz(st: _Stan, w: _Wpis) -> _Wyliczenie:
    if w.data_uzyskania < POCZATEK:
        return _Wyliczenie(czesci=(), uwagi=(UWAGA_PRZED_POCZATKIEM,))
    try:
        czesci, uwagi = _wylicz_czesci(st, w)
    except Odmowa as odmowa:
        # Odmowa zostaje w wierszu, a wiersz bez części nie wchodzi do stanu ani do zmniejszeń.
        czesci, uwagi = (), (_tekst_odmowy(odmowa),)
    st.czesci[w.id] = czesci
    # Wpis zniesiony stornem nie jest już czynny, więc zmniejszenie nie może go obniżyć.
    if w.kwota > 0 and w.id not in st.storniki:
        st.pozostale[w.id] = czesci
    return _Wyliczenie(czesci=czesci, uwagi=uwagi)


def _wylicz_czesci(st: _Stan, w: _Wpis) -> tuple[tuple[CzescWiersza, ...], tuple[str, ...]]:
    if w.zapis is RodzajZapisu.STORNO:
        return _storno(st, w), ()
    k = st.k
    dzien = w.data_uzyskania
    firma = k.firma.na_dzien(dzien)
    rozliczenie: UstalenieNajmu | None = None
    if w.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY:
        rozliczenie = rozliczenie_najmu(k, dzien)
        if rozliczenie is None:
            raise Odmowa(
                "ryczalt.brak_rozliczenia_najmu",
                "Nie wiadomo, kto rozlicza najem prywatny.",
                "Zapisz w ustaleniach, czy rozliczasz go sam, czy z małżonkiem.",
                pole="wspolnik_id",
            )
        if rozliczenie.sposob is RozliczenieNajmu.CALOSC_MALZONEK:
            return (), (UWAGA_MALZONEK,)
    cechy = _cechy_stawki(k, firma, dzien)
    if w.kwota < 0:
        return _ujemne(st, w, firma, cechy)
    return _dodatnie(st, w, firma, cechy, rozliczenie)


def _storno(st: _Stan, w: _Wpis) -> tuple[CzescWiersza, ...]:
    # Storno ma części wpisu, który znosi, ze zmienionym znakiem.
    if w.koryguje_id is None:
        return ()
    return tuple(CzescWiersza(stawka=c.stawka, kwota=-c.kwota) for c in st.czesci.get(w.koryguje_id, ()))


def _dodatnie(
    st: _Stan,
    w: _Wpis,
    firma: Cechy,
    cechy: Cechy,
    rozliczenie: UstalenieNajmu | None,
) -> tuple[tuple[CzescWiersza, ...], tuple[str, ...]]:
    k = st.k
    dzien = w.data_uzyskania
    przychod = w.kwota
    limit = False
    if rozliczenie is not None:
        # Limit małżonków dotyczy całości najmu podatnika, a przy udziale liczy się udział podatnika.
        limit = rozliczenie.sposob is RozliczenieNajmu.CALOSC_PODATNIK
        if rozliczenie.sposob is RozliczenieNajmu.WEDLUG_UDZIALU:
            if rozliczenie.udzial_licznik is None or rozliczenie.udzial_mianownik is None:
                raise ValueError("Najem według udziału bez udziału to błąd programu.")
            przychod = _udzial(k, w.kwota, cechy, dzien, rozliczenie.udzial_licznik, rozliczenie.udzial_mianownik)
    if w.punkt is Punkt.P4 and firma.forma is Forma.SPOLKA_CYWILNA:
        czesc = CzescWiersza(stawka=_stawka_punktu4(k, dzien), kwota=przychod)
        return _skaluj((czesc,), przychod, w.kwota), (UWAGA_U_WSPOLNIKA,)
    if w.punkt is Punkt.P4:
        _sprawdz_potwierdzenie(k, w.zrodlo, dzien)
        klucz = (dzien.year, w.zrodlo)
        wczesniej = st.wczesniej.get(klucz, Decimal(0))
        obliczenie = policz(
            STAWKA_PRZYCHODU,
            DaneStawki(
                punkt=Punkt.P4,
                zrodlo=w.zrodlo,
                przychod=przychod,
                wczesniej_punkt4=wczesniej,
                powiazany=w.powiazany,
                limit_malzonkow=limit,
            ),
            cechy=cechy,
            na_dzien=dzien,
            przepisy=k.przepisy,
        )
        # Wpis zniesiony stornem dostaje części według stanu przed sobą, ale stanu nie podnosi.
        if w.id not in st.storniki:
            st.wczesniej[klucz] = wczesniej + przychod
    else:
        obliczenie = policz(
            STAWKA_PRZYCHODU,
            DaneStawki(
                punkt=w.punkt,
                zrodlo=w.zrodlo,
                przychod=przychod,
                wczesniej_punkt4=None,
                powiazany=w.powiazany,
                limit_malzonkow=limit,
            ),
            cechy=cechy,
            na_dzien=dzien,
            przepisy=k.przepisy,
        )
    return _skaluj(_czesci_stawki(obliczenie), przychod, w.kwota), ()


def _ujemne(
    st: _Stan, w: _Wpis, firma: Cechy, cechy: Cechy
) -> tuple[tuple[CzescWiersza, ...], tuple[str, ...]]:
    if w.dotyczy_id is not None:
        # Zmniejszenie zdejmuje kwoty z części wpisu, którego dotyczy, najpierw z wyższą stawką.
        pozostale = st.pozostale.get(w.dotyczy_id)
        if pozostale is None:
            return (), (UWAGA_BEZ_CZESCI,)
        zdjete, nowe, zostalo = _zdejmij(pozostale, -w.kwota)
        if zostalo > 0:
            return (), (UWAGA_ZA_DUZE,)
        if w.id not in st.storniki:
            st.pozostale[w.dotyczy_id] = nowe
        return zdjete, ()
    # Ujemny wiersz bez wskazania ma jedną część ze stawką punktu. Nie zużywa limitu punktu 4.
    if w.punkt is Punkt.P4:
        czesc = CzescWiersza(stawka=_stawka_punktu4(st.k, w.data_uzyskania), kwota=w.kwota)
        if firma.forma is Forma.SPOLKA_CYWILNA:
            return (czesc,), (UWAGA_U_WSPOLNIKA,)
        return (czesc,), ()
    obliczenie = policz(
        STAWKA_PRZYCHODU,
        DaneStawki(
            punkt=w.punkt,
            zrodlo=w.zrodlo,
            przychod=-w.kwota,
            wczesniej_punkt4=None,
            powiazany=w.powiazany,
            limit_malzonkow=False,
        ),
        cechy=cechy,
        na_dzien=w.data_uzyskania,
        przepisy=st.k.przepisy,
    )
    return (CzescWiersza(stawka=obliczenie.kwota("stawka").wartosc, kwota=w.kwota),), ()


def _zdejmij(
    pozostale: tuple[CzescWiersza, ...], kwota: Decimal
) -> tuple[tuple[CzescWiersza, ...], tuple[CzescWiersza, ...], Decimal]:
    # Zmniejszenie zdejmuje najpierw część z wyższą stawką, potem z niższą. Zwraca zdjęte części ze znakiem minus,
    # części, które zostały, i kwotę, której nie udało się zdjąć.
    zostalo = kwota
    zdjete: list[CzescWiersza] = []
    nowe: list[CzescWiersza] = []
    for czesc in sorted(pozostale, key=lambda c: c.stawka, reverse=True):
        biore = min(czesc.kwota, zostalo)
        zostalo -= biore
        if biore > 0:
            zdjete.append(CzescWiersza(stawka=czesc.stawka, kwota=-biore))
        if czesc.kwota - biore > 0:
            nowe.append(CzescWiersza(stawka=czesc.stawka, kwota=czesc.kwota - biore))
    return tuple(zdjete), tuple(nowe), zostalo


def _skaluj(
    czesci: tuple[CzescWiersza, ...], przychod_udzialu: Decimal, kwota_wpisu: Decimal
) -> tuple[CzescWiersza, ...]:
    # Bez udziału części są już w kwocie wpisu. Z udziałem część to kwota wpisu razy jej udział w przychodzie
    # podatnika, a ostatnia część jest różnicą, żeby suma części równała się kwocie wpisu co do grosza.
    if przychod_udzialu == kwota_wpisu:
        return czesci
    wyjscie: list[CzescWiersza] = []
    zostalo = kwota_wpisu
    for numer, czesc in enumerate(czesci):
        kwota_czesci = zostalo if numer == len(czesci) - 1 else kwota_wpisu * czesc.kwota / przychod_udzialu
        zostalo -= kwota_czesci
        wyjscie.append(CzescWiersza(stawka=czesc.stawka, kwota=kwota_czesci))
    return tuple(wyjscie)


def _czesci_stawki(wynik: Obliczenie) -> tuple[CzescWiersza, ...]:
    czesci: list[CzescWiersza] = []
    for klucz_przychodu, klucz_stawki in (
        ("przychod_podstawowy", "stawka"),
        ("przychod_nadwyzka", "stawka_nadwyzki"),
    ):
        przychod = wynik.kwota(klucz_przychodu).wartosc
        if przychod > 0:
            czesci.append(CzescWiersza(stawka=wynik.kwota(klucz_stawki).wartosc, kwota=przychod))
    return tuple(czesci)


def _udzial(
    k: Kontekst, przychod: Decimal, cechy: Cechy, dzien: date, licznik: int, mianownik: int
) -> Decimal:
    wynik = policz(
        PRZYCHOD_UDZIALU,
        DaneUdzialu(przychod=przychod, udzial_licznik=licznik, udzial_mianownik=mianownik),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )
    return wynik.kwota("przychod_podatnika").wartosc


def _stawka_punktu4(k: Kontekst, dzien: date) -> Decimal:
    return k.przepisy.wartosc("ryczalt.punkt4_stawka", dzien).wartosc


def _cechy_stawki(k: Kontekst, firma: Cechy, dzien: date) -> Cechy:
    # W spółce cywilnej stawkę liczy się z cech pierwszego wspólnika na ryczałcie, tak jak przy zapisie.
    if firma.forma is not Forma.SPOLKA_CYWILNA:
        return firma
    wspolnik = next(
        (w for w in k.firma.wspolnicy if w.opodatkowanie is Opodatkowanie.RYCZALT and w.okno.zawiera(dzien)),
        None,
    )
    if wspolnik is None:
        raise Odmowa(
            "ryczalt.brak_wspolnika_na_ryczalcie",
            "Żaden wspólnik nie rozlicza ryczałtu na ten dzień.",
            "Dopisz wspólnika na ryczałcie, którego okres obejmuje ten dzień.",
        )
    return k.firma.cechy_wspolnika(wspolnik.id, dzien)


def _koniec_roku(rok: int, okres: Okres) -> date:
    return okres.do if rok == okres.do.year else date(rok, 12, 31)


def _sprawdz_potwierdzenie(k: Kontekst, zrodlo: ZrodloPrzychodu, dzien: date) -> None:
    # Lista przychodów spoza firmy musi być pełna do dnia wpisu, tak jak w przychodzie podatnika.
    poczatek = date(dzien.year, 1, 1)
    potwierdzenia = [
        wiersz
        for wiersz in rdzen_zapisy.oswiadczenia(k, RODZAJ_POTWIERDZENIA, Okres(poczatek, dzien))
        if wiersz.kod == zrodlo.value and wiersz.osoba_id is None and wiersz.od <= poczatek
    ]
    najpozniejsze = max(potwierdzenia, key=_koniec_potwierdzenia, default=None)
    if najpozniejsze is None or _koniec_potwierdzenia(najpozniejsze) < dzien:
        raise Odmowa("ryczalt.brak_odpowiedzi_punkt4", _KOMUNIKAT_BRAK_ODPOWIEDZI, _CO_DALEJ_BRAK_ODPOWIEDZI)


def _koniec_potwierdzenia(wiersz: Oswiadczenie) -> date:
    return date.max if wiersz.do is None else wiersz.do


def _tekst_odmowy(odmowa: Odmowa) -> str:
    return f"{odmowa.komunikat} {odmowa.co_dalej}"


def _wiersz(w: _Wpis, lp: int | None, wyliczenie: _Wyliczenie, storniki: frozenset[int]) -> WierszEwidencji:
    return WierszEwidencji(
        id=w.id,
        lp=lp,
        data_wpisu=w.data_wpisu,
        data_uzyskania=w.data_uzyskania,
        nr_ksef=w.nr_ksef,
        numer_dowodu=w.numer_dowodu,
        kontrahent_kraj=w.kontrahent_kraj,
        kontrahent_numer=w.kontrahent_numer,
        bez_kontrahenta=w.bez_kontrahenta,
        zrodlo=w.zrodlo,
        punkt=w.punkt,
        rodzaj_wpisu=w.rodzaj,
        rodzaj_zapisu=w.zapis,
        kwota=w.kwota,
        czesci=wyliczenie.czesci,
        nabywca=_nabywca(w),
        stawki=_stawki(wyliczenie.czesci),
        wycofany=w.id in storniki,
        data_otrzymania=w.data_otrzymania,
        uwagi=_tekst_uwag(w.uwagi, wyliczenie.uwagi),
    )


def _nabywca(w: _Wpis) -> str | None:
    if w.bez_kontrahenta:
        return "bez NIP"
    czesci = [czesc for czesc in (w.kontrahent_kraj, w.kontrahent_numer) if czesc]
    return " ".join(czesci) if czesci else None


def _stawki(czesci: tuple[CzescWiersza, ...]) -> str | None:
    if not czesci:
        return None
    return " i ".join(dict.fromkeys(wartosc_tekst(c.stawka, Jednostka.ULAMEK) for c in czesci))


def _tekst_uwag(uwagi: str | None, wyliczone: tuple[str, ...]) -> str | None:
    czesci = [czesc for czesc in (uwagi, *wyliczone) if czesc]
    return " ".join(czesci) if czesci else None
