"""Usługa rejestru informacji o schematach podatkowych: dodanie, przekazanie, potwierdzenie, korekta, wycofanie.

Termin informacji o schemacie liczy moduł cit, a informację o stosowaniu reguła z `reguly_mdr`. SQL jest w `baza_mdr`.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from eliczydlo.moduly.cit.dane_raportowanie import DaneMdr, InformacjaPromotora, RolaMdr
from eliczydlo.moduly.cit.reguly_raportowanie import KLUCZ_OBOWIAZKU, KLUCZ_TERMINU_MDR
from eliczydlo.moduly.cit.usluga_raportowanie import schemat_podatkowy
from eliczydlo.moduly.ordynacja import baza_mdr as baza
from eliczydlo.moduly.ordynacja.baza_mdr import WierszMdr
from eliczydlo.moduly.ordynacja.podstawy_mdr import ORD_86A_1
from eliczydlo.moduly.ordynacja.dane_mdr import (
    DaneStosowania,
    DodajMdr,
    ListaMdr,
    PodatekSchematu,
    PodstawaKorzystajacego,
    PoprawMdr,
    PotwierdzenieMdr,
    PrzekazanoMdr,
    RodzajMdr,
    RolaWMdr,
    StanMdr,
    WycofajMdr,
)
from eliczydlo.moduly.ordynacja.reguly_mdr import (
    KLUCZ_TERMINU_STOSOWANIA,
    WYBOR_STOSOWANIA_MDR,
    dzien_reguly,
)
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import na_grosze
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Termin
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

KOD_BRAK_NSP = "ordynacja.mdr_brak_nsp"
KOD_PODATEK_WYLACZONY = "ordynacja.mdr_podatek_wylaczony"
KOD_BRAK_POINFORMOWANIA = "ordynacja.mdr_brak_poinformowania"
KOD_NIEPRZEKAZANA = "ordynacja.mdr_nieprzekazana"
KOD_JUZ_PRZEKAZANA = "ordynacja.mdr_juz_przekazana"
KOD_PRZEKAZANO_DWA_RAZY = "ordynacja.mdr_przekazano_dwa_razy"
KOD_WYCOFANA = "ordynacja.mdr_wycofana"
KOD_INNY_NSP = "ordynacja.mdr_inny_nsp"
KOD_JUZ_POTWIERDZONA = "ordynacja.mdr_juz_potwierdzona"
KOD_DATA_Z_PRZYSZLOSCI = "ordynacja.data_z_przyszlosci"
KOD_BRAK_DANYCH = "ordynacja.mdr_brak_danych"
KOD_JUZ_SKORYGOWANA = "ordynacja.mdr_juz_skorygowana"
KODY_ODMOW: tuple[str, ...] = (
    KOD_BRAK_NSP,
    KOD_PODATEK_WYLACZONY,
    KOD_BRAK_POINFORMOWANIA,
    KOD_NIEPRZEKAZANA,
    KOD_JUZ_PRZEKAZANA,
    KOD_PRZEKAZANO_DWA_RAZY,
    KOD_WYCOFANA,
    KOD_INNY_NSP,
    KOD_JUZ_POTWIERDZONA,
    KOD_DATA_Z_PRZYSZLOSCI,
    KOD_BRAK_DANYCH,
    KOD_JUZ_SKORYGOWANA,
)

_TABELA = "mdr_informacja"
_OP_DODAJ = "ordynacja.mdr_dodaj"
_OP_PRZEKAZANO = "ordynacja.mdr_przekazano"
_OP_POTWIERDZENIE = "ordynacja.mdr_potwierdzenie"
_OP_POPRAW = "ordynacja.mdr_popraw"
_OP_WYCOFAJ = "ordynacja.mdr_wycofaj"
_KLUCZ_ZOBOWIAZANIA = "ordynacja.mdr"
_NAZWA_ZOBOWIAZANIA = "Przekaż informację o schemacie podatkowym"


def _odmowa(kod: str, komunikat: str, co_dalej: str, pole: str | None) -> Odmowa:
    return Odmowa(kod=kod, komunikat=komunikat, co_dalej=co_dalej, pole=pole)


def _dane_schematu(rola: RolaWMdr | None, podstawa: PodstawaKorzystajacego | None, data_zdarzenia: date | None, poinformowano: date | None) -> DaneMdr:
    # Reguła dostaje te same dane, gdy wpis jest dodawany i gdy jest czytany z bazy.
    if rola is None or podstawa is None or data_zdarzenia is None:
        raise ValueError("Schemat bez roli, podstawy albo zdarzenia, a tego nie wpuszcza tabela.")
    korzystajacy = rola is RolaWMdr.KORZYSTAJACY
    poinformowany = podstawa is PodstawaKorzystajacego.POINFORMOWANY_O_OBOWIAZKU
    return DaneMdr(
        rola=RolaMdr.KORZYSTAJACY if korzystajacy else RolaMdr.PROMOTOR,
        informacja_promotora=InformacjaPromotora.O_OBOWIAZKU if poinformowany else InformacjaPromotora.BRAK,
        dzien_informacji=poinformowano if poinformowany else None,
        udostepniono=None if korzystajacy else data_zdarzenia,
        przygotowano=None,
        pierwsza_czynnosc=data_zdarzenia if korzystajacy else None,
    )


def _obliczenie(k: Kontekst, w: WierszMdr) -> Obliczenie:
    if w.rodzaj is RodzajMdr.SCHEMAT:
        return schemat_podatkowy(
            k, _dane_schematu(w.rola, w.podstawa, w.data_zdarzenia, w.poinformowano)
        )
    if w.koniec_okresu is None or w.rok is None:
        raise ValueError(f"Stosowanie {w.id} bez końca okresu, a tego nie wpuszcza tabela.")
    dane = DaneStosowania(
        koniec_okresu=w.koniec_okresu,
        zgloszony_przed_zmiana=w.zgloszony_przed_zmiana,
        transgraniczny=w.transgraniczny,
    )
    dzien = dzien_reguly(w.koniec_okresu)
    return policz(WYBOR_STOSOWANIA_MDR, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def _klucz_terminu(w: WierszMdr) -> str:
    return KLUCZ_TERMINU_MDR if w.rodzaj is RodzajMdr.SCHEMAT else KLUCZ_TERMINU_STOSOWANIA


def _obowiazek(o: Obliczenie) -> bool:
    wartosc = o.ustalenie(KLUCZ_OBOWIAZKU).wartosc
    return wartosc is True


def _termin_wiersza(k: Kontekst, w: WierszMdr) -> Termin | None:
    o = _obliczenie(k, w)
    if not _obowiazek(o):
        return None
    return o.termin(_klucz_terminu(w))


def _stan(k: Kontekst, w: WierszMdr) -> StanMdr:
    # Wycofany wpis nie ma terminu. Brak terminu przy odmowie reguły nie ukrywa wpisu, a odmowę widać w uwadze.
    if w.wycofano is not None:
        przekaz_do = None
        uwaga = f"Wycofano: {w.powod_wycofania}"
    else:
        try:
            termin = _termin_wiersza(k, w)
            przekaz_do = None if termin is None else termin.dzien
            uwaga = "" if przekaz_do is None else f"Termin: {przekaz_do:%d.%m.%Y}"
        except Odmowa as blad:
            przekaz_do = None
            uwaga = blad.komunikat
    return StanMdr(
        id=w.id,
        rodzaj=w.rodzaj,
        przekaz_do=przekaz_do,
        przekazano=w.przekazano,
        potwierdzono=w.potwierdzono,
        nsp=w.nsp,
        wycofano=w.wycofano,
        powod_wycofania=w.powod_wycofania,
        uwaga=uwaga,
    )


def _wiersz(k: Kontekst, id_: int) -> WierszMdr:
    w = baza.wiersz(k.conn, id_)
    if w is None:
        raise Odmowa(KOD_BRAK_DANYCH, "Nie ma takiego wpisu w rejestrze.", "Wybierz wpis z listy.", pole="id")
    return w


def _przeszlosc(k: Kontekst, dzien: date, pole: str) -> None:
    if dzien > k.zegar.dzis():
        raise _odmowa(KOD_DATA_Z_PRZYSZLOSCI, "Dzień jest w przyszłości.", "Podaj dzień, który już nastąpił.", pole)


def _sprawdz_dane(p: DodajMdr) -> None:
    # Odmowy idą od pól, które użytkownik może poprawić, a podatek VAT i akcyza wyłączają się przed resztą.
    if p.podatek in (PodatekSchematu.VAT, PodatekSchematu.AKCYZA):
        raise Odmowa(
            kod=KOD_PODATEK_WYLACZONY,
            komunikat="Schematów VAT i akcyzy się nie zgłasza.",
            co_dalej="Nie musisz nic wysyłać.",
            pole="podatek",
            przepisy=(ORD_86A_1,),
        )
    if p.rodzaj is RodzajMdr.STOSOWANIE:
        if p.koniec_okresu is None or p.rok is None:
            raise _odmowa(KOD_BRAK_DANYCH, "Podaj rok i koniec okresu.", "Wpisz rok i datę końca roku.", "rok")
        if p.nsp is None or not p.nsp.strip():
            raise _odmowa(KOD_BRAK_NSP, "Podaj numer schematu NSP.", "Numer jest w potwierdzeniu od promotora albo Szefa KAS.", "nsp")
        return
    if p.rola is None or p.podstawa is None or p.data_zdarzenia is None:
        raise _odmowa(KOD_BRAK_DANYCH, "Podaj rolę, podstawę i dzień zdarzenia.", "Uzupełnij dane schematu.", "rola")
    if p.podstawa is PodstawaKorzystajacego.POINFORMOWANY_O_OBOWIAZKU and p.poinformowano is None:
        raise _odmowa(
            KOD_BRAK_POINFORMOWANIA,
            "Podaj dzień, w którym promotor poinformował o obowiązku.",
            "Dzień jest na piśmie od promotora.",
            "poinformowano",
        )


def _korzysc_gr(p: DodajMdr) -> int | None:
    # Korzyść dotyczy tylko stosowania, więc przy schemacie pole nie wchodzi do wiersza.
    if p.rodzaj is RodzajMdr.SCHEMAT or p.korzysc is None:
        return None
    return na_grosze(p.korzysc)


def _wlasciwe(p: DodajMdr) -> DodajMdr:
    # Tabela wymaga, by pola drugiego rodzaju były puste. NSP schematu przychodzi przy potwierdzeniu, nie przy dodaniu.
    if p.rodzaj is RodzajMdr.SCHEMAT:
        return replace(p, rok=None, koniec_okresu=None, nsp=None, korzysc=None)
    return replace(p, rola=None, podstawa=None, data_zdarzenia=None, poinformowano=None)


def _wstaw(k: Kontekst, p: DodajMdr, koryguje_id: int | None, przekazano: date | None) -> int:
    # Wpis powstaje roboczy i od razu się zatwierdza, bo rejestr nie przyjmuje roboczych wierszy.
    id_ = baza.wstaw(
        k.conn,
        k.zegar.teraz(),
        _wlasciwe(p),
        korzysc_gr=_korzysc_gr(p),
        koryguje_id=koryguje_id,
        przekazano=przekazano,
    )
    baza.zatwierdz(k.conn, id_, k.zegar.teraz())
    return id_


def mdr(k: Kontekst, z_wycofanymi: bool = False) -> tuple[StanMdr, ...]:
    return tuple(_stan(k, w) for w in baza.czynne(k.conn, z_wycofanymi))


def lista(k: Kontekst) -> ListaMdr:
    return ListaMdr(wiersze=mdr(k, z_wycofanymi=True))


def _wiersz_z_dodania(p: DodajMdr) -> WierszMdr:
    return WierszMdr(
        id=0,
        rodzaj=p.rodzaj,
        rola=p.rola,
        podstawa=p.podstawa,
        data_zdarzenia=p.data_zdarzenia,
        poinformowano=p.poinformowano,
        rok=p.rok,
        koniec_okresu=p.koniec_okresu,
        nsp=p.nsp,
        korzysc_gr=_korzysc_gr(p),
        korzysc_szacunkowa=p.korzysc_szacunkowa,
        transgraniczny=p.transgraniczny,
        zgloszony_przed_zmiana=p.zgloszony_przed_zmiana,
        przekazano=None,
        potwierdzono=None,
        wycofano=None,
        powod_wycofania=None,
    )


def mdr_dodaj(k: Kontekst, p: DodajMdr) -> StanMdr:
    _sprawdz_dane(p)
    # Reguła liczy termin przed zapisem, więc wpis, który nie ma terminu, nie trafi do rejestru.
    _obliczenie(k, _wiersz_z_dodania(p))
    with transakcja(k.conn):
        id_ = _wstaw(k, p, koryguje_id=None, przekazano=None)
        w = _wiersz(k, id_)
        po = _stan(k, w)
        dziennik.zapisz(k, _OP_DODAJ, _TABELA, id_, None, po)
    return po


def mdr_przekazano(k: Kontekst, p: PrzekazanoMdr) -> StanMdr:
    w = _wiersz(k, p.id)
    if w.wycofano is not None:
        raise _odmowa(KOD_WYCOFANA, "Ten wpis jest wycofany.", "Dodaj nowy wpis.", "id")
    if w.przekazano is not None:
        raise _odmowa(
            KOD_PRZEKAZANO_DWA_RAZY,
            "Ta informacja ma już dzień przekazania.",
            "Popraw ją nowym wpisem.",
            "dzien",
        )
    _przeszlosc(k, p.dzien, "dzien")
    przed = _stan(k, w)
    with transakcja(k.conn):
        baza.ustaw_przekazano(k.conn, p.id, p.dzien)
        po = _stan(k, _wiersz(k, p.id))
        dziennik.zapisz(k, _OP_PRZEKAZANO, _TABELA, p.id, przed, po)
    return po


def mdr_potwierdzenie(k: Kontekst, p: PotwierdzenieMdr) -> StanMdr:
    w = _wiersz(k, p.id)
    if w.wycofano is not None:
        raise _odmowa(KOD_WYCOFANA, "Ten wpis jest wycofany.", "Dodaj nowy wpis.", "id")
    if w.przekazano is None:
        raise _odmowa(KOD_NIEPRZEKAZANA, "Tej informacji jeszcze nie przekazano.", "Najpierw zapisz dzień przekazania.", "id")
    if w.potwierdzono is not None:
        raise _odmowa(KOD_JUZ_POTWIERDZONA, "Ta informacja ma już potwierdzenie.", "Popraw ją nowym wpisem.", "id")
    if not p.nsp.strip():
        raise _odmowa(KOD_BRAK_NSP, "Podaj numer schematu NSP.", "Numer jest w potwierdzeniu od promotora albo Szefa KAS.", "nsp")
    if w.rodzaj is RodzajMdr.STOSOWANIE and p.nsp.strip() != w.nsp:
        raise _odmowa(
            KOD_INNY_NSP,
            "Numer różni się od numeru w tej informacji.",
            "Sprawdź numer na potwierdzeniu.",
            "nsp",
        )
    _przeszlosc(k, p.dzien, "dzien")
    przed = _stan(k, w)
    # Przy schemacie numer dopina się po raz pierwszy, a przy stosowaniu jest już w wierszu, więc tylko potwierdza.
    nsp_do_dopiecia = p.nsp.strip() if w.rodzaj is RodzajMdr.SCHEMAT else None
    with transakcja(k.conn):
        baza.ustaw_potwierdzenie(k.conn, p.id, p.dzien, nsp_do_dopiecia)
        po = _stan(k, _wiersz(k, p.id))
        dziennik.zapisz(k, _OP_POTWIERDZENIE, _TABELA, p.id, przed, po)
    return po


def mdr_popraw(k: Kontekst, p: PoprawMdr) -> StanMdr:
    w = _wiersz(k, p.id)
    if w.wycofano is not None:
        raise _odmowa(KOD_WYCOFANA, "Ten wpis jest wycofany.", "Dodaj nowy wpis.", "id")
    if w.przekazano is None:
        raise _odmowa(KOD_NIEPRZEKAZANA, "Tej informacji jeszcze nie przekazano.", "Najpierw zapisz dzień przekazania.", "id")
    if baza.ma_korekte(k.conn, w.id):
        raise _odmowa(KOD_JUZ_SKORYGOWANA, "Ta informacja ma już poprawkę.", "Popraw nowszy wpis.", "id")
    _sprawdz_dane(p.dane)
    przed = _stan(k, w)
    with transakcja(k.conn):
        id_ = _wstaw(k, p.dane, koryguje_id=w.id, przekazano=p.przekazano)
        po = _stan(k, _wiersz(k, id_))
        dziennik.zapisz(k, _OP_POPRAW, _TABELA, id_, przed, po)
    return po


def mdr_wycofaj(k: Kontekst, p: WycofajMdr) -> StanMdr:
    if not p.powod.strip():
        raise Odmowa("ordynacja.brak_powodu", "Podaj powód.", "Napisz krótko, co było pomyłką.", pole="powod")
    w = _wiersz(k, p.id)
    if w.wycofano is not None:
        raise _odmowa(KOD_WYCOFANA, "Ten wpis jest już wycofany.", "Dodaj nowy wpis.", "id")
    if w.przekazano is not None:
        raise _odmowa(KOD_JUZ_PRZEKAZANA, "Tę informację już przekazano, więc nie da się jej wycofać.", "Popraw ją nowym wpisem.", "id")
    przed = _stan(k, w)
    with transakcja(k.conn):
        baza.ustaw_wycofanie(k.conn, p.id, k.zegar.dzis(), p.powod.strip())
        po = _stan(k, _wiersz(k, p.id))
        dziennik.zapisz(k, _OP_WYCOFAJ, _TABELA, p.id, przed, po)
    return po


def zobowiazania_mdr(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    """Przekazanie informacji w okresie. Wycofany wpis i wpis bez obowiązku nie daje pozycji."""
    wynik: list[Zobowiazanie] = []
    for w in baza.czynne(k.conn, z_wycofanymi=False):
        o = _obliczenie(k, w)
        if not _obowiazek(o):
            continue
        termin = o.termin(_klucz_terminu(w))
        if termin is None or not okres.od <= termin.dzien <= okres.do:
            continue
        wynik.append(
            Zobowiazanie(
                klucz=_KLUCZ_ZOBOWIAZANIA,
                nazwa=_NAZWA_ZOBOWIAZANIA,
                kwota=None,
                termin=termin,
                encja="mdr_informacja",
                encja_id=str(w.id),
                zalatwiono=w.przekazano,
            )
        )
    return tuple(wynik)

