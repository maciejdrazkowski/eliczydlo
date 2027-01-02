"""Usługa pism organu: doręczenie, termin odpowiedzi, zapisy z dziennikiem i zgoda w e-Urzędzie Skarbowym."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.moduly.ordynacja import baza_pisma as baza
from eliczydlo.moduly.ordynacja import usluga_postepowania
from eliczydlo.moduly.ordynacja.baza_pisma import WierszOdpowiedzi, WierszPisma
from eliczydlo.moduly.ordynacja.dane_pisma import (
    DaneDoreczeniaElektronicznego,
    DaneDoreczeniaPapierowego,
    DaneTerminuOdpowiedzi,
    DaneZlozeniaEus,
    DowodOdpowiedzi,
    JednostkaTerminu,
    ListaPisma,
    OdbierzPismo,
    PodgladPisma,
    PokazPisma,
    SposobElektroniczny,
    SposobOdpowiedzi,
    SposobPapierowy,
    SposobPisma,
    StanPisma,
    StanZgody,
    WycofajZgode,
    ZalatwPismo,
    WycofajPismo,
    ZapisanaZgoda,
    ZapiszOdpowiedz,
    ZapiszPismo,
    ZapiszZgode,
)
from eliczydlo.moduly.ordynacja.dane_pismo_termin import DanePisma, DrogaPisma
from eliczydlo.moduly.ordynacja.dane_postepowania import PokazPostepowania
from eliczydlo.moduly.ordynacja.podstawy import OP_12_5
from eliczydlo.moduly.ordynacja.reguly_pisma import (
    DOREZENIE_ELEKTRONICZNE,
    DOREZENIE_PAPIEROWE,
    TERMIN_ODPOWIEDZI,
    ZLOZENIE_E_US,
)
from eliczydlo.moduly.ordynacja.reguly_pismo_termin import KODY_ODMOW as KODY_ODMOW_TERMINU
from eliczydlo.moduly.ordynacja.usluga_pismo_termin import zachowanie_terminu
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_przed
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie, Ustalenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KODY_ODMOW: tuple[str, ...] = (
    "ordynacja.pismo_nieznane",
    "ordynacja.pismo_ma_odpowiedz",
    "ordynacja.pismo_bez_odpowiedzi",
    "ordynacja.dowod_nie_dotyczy",
    "ordynacja.termin_poza_zakresem",
    "ordynacja.data_z_przyszlosci",
    "ordynacja.brak_powodu",
)

_TABELA = "pismo_organu"
_KLUCZ_ZGODY = "ordynacja.zgoda_e_us"
_ZGODA_TAK = "tak"
_KLUCZ_ZOBOWIAZANIA = "ordynacja.odpowiedz_na_pismo"
_KOMUNIKAT_DATY = "Uzupełnij datę z potwierdzenia."
# Pismo wręczone albo odmówione nie ma fikcji, więc nie ma dnia, do którego można czekać na odbiór.
_BEZ_FIKCJI = (SposobPisma.DO_RAK, SposobPisma.ODMOWA_PRZYJECIA)
# Kody, przy których pismo nie ma daty potrzebnej do oceny terminu.
_BRAK_DATY = KODY_ODMOW_TERMINU


@dataclass(frozen=True, slots=True)
class _Ocena:
    stan: StanPisma
    # Termin odpowiedzi jako zobowiązanie; None, gdy pismo czeka na odbiór albo nie ma terminu.
    termin: Termin | None


def _data(dzien: date) -> str:
    # Dzień bez zera na początku, miesiąc z zerem, tak jak w komunikatach programu.
    return f"{dzien.day}.{dzien.month:02d}.{dzien.year}"


def _dzien(u: Ustalenie) -> date:
    if not isinstance(u.wartosc, date):
        raise ValueError(f"Ustalenie {u.klucz} nie jest datą.")
    return u.wartosc


def _prawda(u: Ustalenie) -> bool:
    if not isinstance(u.wartosc, bool):
        raise ValueError(f"Ustalenie {u.klucz} nie jest wartością logiczną.")
    return u.wartosc


def _zgoda(k: Kontekst, dzien: date) -> StanZgody:
    # Zgoda liczy się od dnia wyrażenia, więc sprawdza się dzień wpływu i dzień wcześniej.
    tak_w_dniu = rdzen_zapisy.ustawienie_na(k, _KLUCZ_ZGODY, dzien) == _ZGODA_TAK
    tak_dzien_wczesniej = rdzen_zapisy.ustawienie_na(k, _KLUCZ_ZGODY, dzien_przed(dzien)) == _ZGODA_TAK
    if not tak_w_dniu:
        return StanZgody.BRAK
    if not tak_dzien_wczesniej:
        return StanZgody.OD_TEGO_DNIA
    return StanZgody.WCZESNIEJ


def _doreczenie(k: Kontekst, w: WierszPisma) -> Obliczenie:
    if w.sposob in (SposobPisma.E_DORECZENIE, SposobPisma.E_US):
        d = DaneDoreczeniaElektronicznego(
            sposob=SposobElektroniczny[w.sposob.name],
            nadawca=w.nadawca,
            wplynelo=w.data_zdarzenia,
            odebrano=w.data_odebrania,
            zgoda=_zgoda(k, w.data_zdarzenia),
            obowiazek_konta=w.obowiazek_konta,
            automatyczne=w.automatyczne,
        )
        return policz(
            DOREZENIE_ELEKTRONICZNE, d, cechy=k.firma.na_dzien(w.data_zdarzenia),
            na_dzien=w.data_zdarzenia, przepisy=k.przepisy,
        )
    papierowe = DaneDoreczeniaPapierowego(
        sposob=SposobPapierowy[w.sposob.name], zdarzenie=w.data_zdarzenia, odebrano=w.data_odebrania
    )
    return policz(
        DOREZENIE_PAPIEROWE, papierowe, cechy=k.firma.na_dzien(w.data_zdarzenia),
        na_dzien=w.data_zdarzenia, przepisy=k.przepisy,
    )


def _termin(k: Kontekst, w: WierszPisma, doreczono: date | None) -> tuple[date | None, Termin | None]:
    if doreczono is None or w.termin_jednostka is None or w.termin_liczba is None:
        return None, None
    obliczenie = policz(
        TERMIN_ODPOWIEDZI,
        DaneTerminuOdpowiedzi(doreczono=doreczono, jednostka=w.termin_jednostka, liczba=w.termin_liczba),
        cechy=k.firma.na_dzien(doreczono),
        na_dzien=doreczono,
        przepisy=k.przepisy,
    )
    odpowiedz_do = _dzien(obliczenie.ustalenie("odpowiedz_do"))
    koniec = _dzien(obliczenie.ustalenie("koniec"))
    termin = Termin(
        klucz=_KLUCZ_ZOBOWIAZANIA,
        nazwa="Odpowiedź na pismo organu",
        najwczesniej=None,
        dzien_ustawowy=koniec,
        dzien=odpowiedz_do,
        podstawy=(OP_12_5,),
    )
    return odpowiedz_do, termin


def _w_terminie(
    k: Kontekst, w: WierszPisma, o: WierszOdpowiedzi, termin: date | None, uwagi: list[str]
) -> bool | None:
    if termin is None:
        return None
    if o.sposob is SposobOdpowiedzi.E_US:
        zlozenie = policz(
            ZLOZENIE_E_US,
            DaneZlozeniaEus(
                zarejestrowano=o.data_zdarzenia,
                termin=termin,
                zgoda=_zgoda(k, o.data_zdarzenia),
                obowiazek_konta=w.obowiazek_konta,
            ),
            cechy=k.firma.na_dzien(o.data_zdarzenia),
            na_dzien=o.data_zdarzenia,
            przepisy=k.przepisy,
        )
        return _prawda(zlozenie.ustalenie("w_terminie"))
    droga = DrogaPisma[o.sposob.name]
    # Dowód otrzymania dotyczy tylko e-Doręczeń i tylko wtedy, gdy zapisano jego datę.
    dowod = True if droga is DrogaPisma.E_DORECZENIA and o.dowod_otrzymania is not None else None
    # Urząd przyjmuje pismo od ręki, więc brak daty dotarcia znaczy dzień wysłania.
    dotarlo = o.dotarlo
    if droga is DrogaPisma.URZAD and dotarlo is None:
        dotarlo = o.data_zdarzenia
    try:
        zachowanie = zachowanie_terminu(
            k,
            DanePisma(
                droga=droga,
                termin=termin,
                wyslano=o.data_zdarzenia,
                dowod_otrzymania=dowod,
                dotarlo=dotarlo,
            ),
        )
    except Odmowa as odmowa:
        if odmowa.kod not in _BRAK_DATY:
            raise
        uwagi.append(_KOMUNIKAT_DATY)
        return None
    return _prawda(zachowanie.ustalenie("zachowany"))


def _ocen(k: Kontekst, w: WierszPisma, odpowiedz: WierszOdpowiedzi | None) -> _Ocena:
    doreczenie = _doreczenie(k, w)
    fikcja = _dzien(doreczenie.ustalenie("fikcja"))
    czeka = w.data_odebrania is None and fikcja > k.zegar.dzis()
    uwagi: list[str] = []
    if czeka:
        doreczono = None
        zalozone = False
        uwagi.append(f"Pismo czeka na odbiór. Bez odbioru doręczenie nastąpi {_data(fikcja)}.")
    else:
        doreczono = _dzien(doreczenie.ustalenie("doreczono"))
        zalozone = _prawda(doreczenie.ustalenie("zalozone"))
        # Dzień odbioru podany przez użytkownika, także po terminie, już nie wymaga dopytania.
        if zalozone and w.data_odebrania is None:
            uwagi.append("Przyjęto doręczenie bez odbioru. Podaj dzień odbioru, jeżeli pismo odebrano wcześniej.")
    odpowiedz_do, termin = _termin(k, w, doreczono)
    odpowiedziano = None
    w_terminie = None
    if odpowiedz is not None:
        odpowiedziano = odpowiedz.data_zdarzenia
        w_terminie = _w_terminie(k, w, odpowiedz, odpowiedz_do, uwagi)
    stan = StanPisma(
        id=w.id,
        nadawca=w.nadawca,
        organ=w.organ,
        znak=w.znak,
        doreczono=doreczono,
        zalozone=zalozone,
        doreczenie_najpozniej=None if w.sposob in _BEZ_FIKCJI else fikcja,
        odpowiedz_do=odpowiedz_do,
        odpowiedziano=odpowiedziano,
        w_terminie=w_terminie,
        zalatwiono=w.zalatwiono,
        uwaga=" ".join(uwagi),
        sposob=w.sposob,
        data_odebrania=w.data_odebrania,
    )
    return _Ocena(stan=stan, termin=termin)


def _ocen_listy(k: Kontekst, w: WierszPisma, odpowiedz: WierszOdpowiedzi | None) -> _Ocena:
    try:
        return _ocen(k, w, odpowiedz)
    except Odmowa as odmowa:
        # Zmieniona zgoda albo zły wpis nie może przerwać całej listy, więc pismo pokazuje komunikat.
        stan = StanPisma(
            id=w.id,
            nadawca=w.nadawca,
            organ=w.organ,
            znak=w.znak,
            doreczono=None,
            zalozone=False,
            doreczenie_najpozniej=None,
            odpowiedz_do=None,
            odpowiedziano=None if odpowiedz is None else odpowiedz.data_zdarzenia,
            w_terminie=None,
            zalatwiono=w.zalatwiono,
            uwaga=odmowa.komunikat,
            sposob=w.sposob,
            data_odebrania=w.data_odebrania,
        )
        return _Ocena(stan=stan, termin=None)


def _pismo_czynne(k: Kontekst, pismo_id: int) -> WierszPisma:
    w = baza.pismo(k.conn, pismo_id)
    if w is None:
        raise Odmowa("ordynacja.pismo_nieznane", "Nie ma takiego pisma.", "Wybierz pismo z listy.", pole="pismo_id")
    return w


def _wczytaj(k: Kontekst, pismo_id: int) -> _Ocena:
    w = _pismo_czynne(k, pismo_id)
    return _ocen_listy(k, w, baza.odpowiedz_czynna(k.conn, pismo_id))


def _wiersz_z_zapisu(p: ZapiszPismo) -> WierszPisma:
    # Pismo przed zapisem nie ma numeru, więc dostaje zero, którego żadna ścieżka nie zapisuje.
    return WierszPisma(
        id=0,
        nadawca=p.nadawca,
        organ=p.organ,
        znak=p.znak,
        sposob=p.sposob,
        data_zdarzenia=p.data_zdarzenia,
        data_odebrania=p.data_odebrania,
        automatyczne=p.automatyczne,
        obowiazek_konta=p.obowiazek_konta,
        termin_jednostka=p.termin_jednostka,
        termin_liczba=p.termin_liczba,
        zalatwiono=None,
    )


def _sprawdz_termin(jednostka: JednostkaTerminu | None, liczba: int | None) -> None:
    if jednostka is None and liczba is None:
        return
    if jednostka is None or liczba is None:
        raise Odmowa(
            "ordynacja.termin_poza_zakresem",
            "Termin ma od 1 do 366 dni albo od 1 do 24 miesięcy.",
            "Przepisz liczbę z pisma.",
            pole="termin_liczba",
        )
    najwyzej = 366 if jednostka is JednostkaTerminu.DNI else 24
    if not 1 <= liczba <= najwyzej:
        raise Odmowa(
            "ordynacja.termin_poza_zakresem",
            "Termin ma od 1 do 366 dni albo od 1 do 24 miesięcy.",
            "Przepisz liczbę z pisma.",
            pole="termin_liczba",
        )


def _sprawdz_przyszlosc(k: Kontekst, dzien: date | None, pole: str) -> None:
    if dzien is not None and dzien > k.zegar.dzis():
        raise Odmowa("ordynacja.data_z_przyszlosci", "Ta data jeszcze nie nadeszła.", "Popraw datę.", pole=pole)


def _sprawdz_powod(powod: str, pole: str) -> None:
    if not powod.strip():
        raise Odmowa("ordynacja.brak_powodu", "Podaj powód.", "Napisz krótko, co było pomyłką.", pole=pole)


def _sprawdz_zapis(k: Kontekst, p: ZapiszPismo) -> None:
    _sprawdz_termin(p.termin_jednostka, p.termin_liczba)
    _sprawdz_przyszlosc(k, p.data_zdarzenia, "data_zdarzenia")
    _sprawdz_przyszlosc(k, p.data_odebrania, "data_odebrania")


def _sprawdz_dowod(sposob: SposobOdpowiedzi, dowod: date | None) -> None:
    if dowod is not None and sposob is not SposobOdpowiedzi.E_DORECZENIA:
        raise Odmowa(
            "ordynacja.dowod_nie_dotyczy",
            "Dowód otrzymania wydaje tylko system e-Doręczeń.",
            "Wyczyść to pole.",
            pole="dowod_otrzymania",
        )


def _podglad(stan: StanPisma, termin_podany: bool) -> PodgladPisma:
    skutki: list[str] = []
    if stan.doreczono is not None:
        skutki.append(f"Dzień doręczenia: {_data(stan.doreczono)}.")
    if stan.zalozone:
        skutki.append("Doręczenie przyjęte bez odbioru.")
    if stan.doreczono is None:
        skutki.append("Pismo czeka na odbiór.")
    if not termin_podany:
        skutki.append("Pismo nie ma terminu odpowiedzi.")
    elif stan.odpowiedz_do is not None:
        skutki.append(f"Odpowiedz do: {_data(stan.odpowiedz_do)}.")
    return PodgladPisma(
        doreczono=stan.doreczono,
        zalozone=stan.zalozone,
        doreczenie_najpozniej=stan.doreczenie_najpozniej,
        odpowiedz_do=stan.odpowiedz_do,
        skutki=tuple(skutki),
    )


def _oceny(k: Kontekst) -> tuple[_Ocena, ...]:
    return tuple(
        _ocen_listy(k, w, baza.odpowiedz_czynna(k.conn, w.id)) for w in baza.pisma_od_organu(k.conn)
    )


def pisma(k: Kontekst) -> tuple[StanPisma, ...]:
    return tuple(o.stan for o in _oceny(k))


def lista_pism(k: Kontekst, p: PokazPisma) -> ListaPisma:
    return ListaPisma(wiersze=pisma(k), uwagi=())


def podglad_zapisz_pismo(k: Kontekst, p: ZapiszPismo) -> PodgladPisma:
    _sprawdz_zapis(k, p)
    stan = _ocen(k, _wiersz_z_zapisu(p), None).stan
    return _podglad(stan, termin_podany=p.termin_liczba is not None)


def zapisz_pismo(k: Kontekst, p: ZapiszPismo) -> StanPisma:
    _sprawdz_zapis(k, p)
    # Sprawdzenie przed zapisem odrzuca pismo, którego zgoda albo odbiór nie pasują do dat.
    _ocen(k, _wiersz_z_zapisu(p), None)
    with transakcja(k.conn):
        pismo_id = baza.wstaw_pismo(k.conn, k.zegar.teraz(), p)
        stan = _wczytaj(k, pismo_id).stan
        dziennik.zapisz(k, "ordynacja.pismo_zapisz", _TABELA, pismo_id, None, stan)
    return stan


def zapisz_odpowiedz(k: Kontekst, p: ZapiszOdpowiedz) -> StanPisma:
    w = _pismo_czynne(k, p.pismo_id)
    if baza.odpowiedz_czynna(k.conn, w.id) is not None:
        raise Odmowa("ordynacja.pismo_ma_odpowiedz", "Do tego pisma jest już odpowiedź.", "Najpierw wycofaj odpowiedź.", pole="pismo_id")
    _sprawdz_dowod(p.sposob, p.dowod_otrzymania)
    _sprawdz_przyszlosc(k, p.data_zdarzenia, "data_zdarzenia")
    _sprawdz_przyszlosc(k, p.dotarlo, "dotarlo")
    _sprawdz_przyszlosc(k, p.dowod_otrzymania, "dowod_otrzymania")
    if p.sposob is SposobOdpowiedzi.E_US:
        # Bez terminu nie ma czego dotrzymać, więc zostaje sprawdzenie zgody i dnia złożenia.
        termin = _ocen(k, w, None).stan.odpowiedz_do
        if termin is not None:
            policz(
                ZLOZENIE_E_US,
                DaneZlozeniaEus(
                    zarejestrowano=p.data_zdarzenia,
                    termin=termin,
                    zgoda=_zgoda(k, p.data_zdarzenia),
                    obowiazek_konta=w.obowiazek_konta,
                ),
                cechy=k.firma.na_dzien(p.data_zdarzenia),
                na_dzien=p.data_zdarzenia,
                przepisy=k.przepisy,
            )
    with transakcja(k.conn):
        odpowiedz_id = baza.wstaw_odpowiedz(k.conn, k.zegar.teraz(), w.id, w.organ, p)
        stan = _wczytaj(k, w.id).stan
        dziennik.zapisz(k, "ordynacja.pismo_odpowiedz", _TABELA, odpowiedz_id, None, stan)
    return stan


def dowod_odpowiedzi(k: Kontekst, p: DowodOdpowiedzi) -> StanPisma:
    odpowiedz = baza.odpowiedz_czynna(k.conn, p.pismo_id)
    if odpowiedz is None:
        raise Odmowa("ordynacja.pismo_bez_odpowiedzi", "Do tego pisma nie zapisano odpowiedzi.", "Najpierw zapisz odpowiedź.", pole="pismo_id")
    _sprawdz_dowod(odpowiedz.sposob, p.dowod_otrzymania)
    _sprawdz_przyszlosc(k, p.dowod_otrzymania, "dowod_otrzymania")
    _sprawdz_przyszlosc(k, p.dotarlo, "dotarlo")
    with transakcja(k.conn):
        baza.ustaw_dowod(k.conn, odpowiedz.id, p.dowod_otrzymania, p.dotarlo)
        nowa = baza.odpowiedz(k.conn, odpowiedz.id)
        dziennik.zapisz(k, "ordynacja.odpowiedz_dowod", _TABELA, odpowiedz.id, odpowiedz, nowa)
    return _wczytaj(k, p.pismo_id).stan


def odbierz_pismo(k: Kontekst, p: OdbierzPismo) -> StanPisma:
    w = _pismo_czynne(k, p.pismo_id)
    _sprawdz_przyszlosc(k, p.dzien, "data_odebrania")
    if p.dzien < w.data_zdarzenia:
        raise Odmowa("ordynacja.odebrano_przed_wplywem", "Dzień odbioru jest przed wpływem pisma.", "Popraw daty.", pole="data_odebrania")
    przed = _wczytaj(k, w.id).stan
    with transakcja(k.conn):
        baza.ustaw_odebrano(k.conn, w.id, p.dzien)
        po = _wczytaj(k, w.id).stan
        dziennik.zapisz(k, "ordynacja.pismo_odbierz", _TABELA, w.id, przed, po)
    return po


def zalatw_pismo(k: Kontekst, p: ZalatwPismo) -> StanPisma:
    _sprawdz_powod(p.powod, "powod")
    w = _pismo_czynne(k, p.pismo_id)
    przed = _wczytaj(k, w.id).stan
    with transakcja(k.conn):
        baza.ustaw_zalatwiono(k.conn, w.id, k.zegar.dzis(), p.powod)
        po = _wczytaj(k, w.id).stan
        dziennik.zapisz(k, "ordynacja.pismo_zalatw", _TABELA, w.id, przed, po)
    return po


def wycofaj_pismo(k: Kontekst, p: WycofajPismo) -> StanPisma | None:
    _sprawdz_powod(p.powod, "powod")
    rodzaj = baza.kierunek(k.conn, p.id)
    if rodzaj is None:
        raise Odmowa("ordynacja.pismo_nieznane", "Nie ma takiego wpisu.", "Wybierz wpis z listy.", pole="id")
    if rodzaj == "od_organu":
        if baza.odpowiedz_czynna(k.conn, p.id) is not None:
            raise Odmowa("ordynacja.pismo_ma_odpowiedz", "Do tego pisma jest już odpowiedź.", "Najpierw wycofaj odpowiedź.", pole="id")
        przed = _wczytaj(k, p.id).stan
        with transakcja(k.conn):
            baza.wycofaj(k.conn, p.id, k.zegar.teraz(), p.powod)
            dziennik.zapisz(k, "ordynacja.pismo_wycofaj", _TABELA, p.id, przed, None)
        # Wycofane pismo nie ma już stanu do pokazania.
        return None
    odpowiedz = baza.odpowiedz(k.conn, p.id)
    if odpowiedz is None:
        raise Odmowa("ordynacja.pismo_nieznane", "Nie ma takiego wpisu.", "Wybierz wpis z listy.", pole="id")
    przed = _wczytaj(k, odpowiedz.pismo_id).stan
    with transakcja(k.conn):
        baza.wycofaj(k.conn, p.id, k.zegar.teraz(), p.powod)
        po = _wczytaj(k, odpowiedz.pismo_id).stan
        dziennik.zapisz(k, "ordynacja.pismo_wycofaj", _TABELA, p.id, przed, po)
    return po


def podpowiedzi_organow(k: Kontekst) -> tuple[str, ...]:
    # Nazwy z pism przed nazwami z kartoteki postępowań, bez powtórek i bez względu na wielkość liter.
    nazwy: list[str] = []
    widziane: set[str] = set()
    kandydaci = [w.organ for w in baza.pisma_od_organu(k.conn)]
    kandydaci += [p.organ for p in usluga_postepowania.lista_postepowan(k, PokazPostepowania()).wiersze]
    for organ in kandydaci:
        czysta = organ.strip()
        klucz = czysta.casefold()
        if not czysta or klucz in widziane:
            continue
        widziane.add(klucz)
        nazwy.append(czysta)
        if len(nazwy) == 20:
            break
    return tuple(nazwy)


def zapisz_zgode(k: Kontekst, p: ZapiszZgode) -> ZapisanaZgoda:
    rdzen_zapisy.zmien_ustawienie(k, _KLUCZ_ZGODY, _ZGODA_TAK, p.od)
    return ZapisanaZgoda(dzien=p.od)


def wycofaj_zgode(k: Kontekst, p: WycofajZgode) -> ZapisanaZgoda:
    # Dzień wycofania jeszcze należy do zgody, więc skutek zaczyna się dzień później.
    rdzen_zapisy.zakoncz_ustawienie(k, _KLUCZ_ZGODY, p.dzien)
    return ZapisanaZgoda(dzien=p.dzien)


def zobowiazania_pism(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    wynik: list[Zobowiazanie] = []
    for o in _oceny(k):
        termin = o.termin
        if termin is None or not okres.od <= termin.dzien <= okres.do:
            continue
        wynik.append(
            Zobowiazanie(
                klucz=_KLUCZ_ZOBOWIAZANIA,
                nazwa=f"Odpowiedz na pismo {o.stan.znak}",
                kwota=None,
                termin=termin,
                encja="pismo_organu",
                encja_id=str(o.stan.id),
                zalatwiono=o.stan.odpowiedziano or o.stan.zalatwiono,
            )
        )
    return tuple(wynik)
