"""Reguły dokumentacji cen transferowych: obowiązek lokalnej i grupowej dokumentacji, analiza, terminy i żądanie.

Spółka z o.o. liczy się z art. 11k do 11s ustawy o CIT, a JDG i spółka cywilna z art. 23w do 23ze ustawy o PIT.
Obie reguły korzystają z jednego rachunku i różnią się tylko kluczami tabel i terminów oraz podstawami.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.cit.dane_dokumentacja_tp import (
    DaneDokumentacjiTp,
    RodzajTransakcji,
    StronaTransakcji,
    TransakcjaTp,
)
from eliczydlo.moduly.cit.podstawy import (
    CIT_11K_1,
    CIT_11K_2,
    CIT_11K_2A,
    CIT_11N,
    CIT_11O_1,
    CIT_11P_1,
    CIT_11P_1_2,
    CIT_11Q_3A_1,
    CIT_11Q_3A_2,
    CIT_11Q_3B,
    CIT_11R,
    CIT_11S_1,
    CIT_11S_3,
    PIT_23W_1,
    PIT_23W_2,
    PIT_23W_2A,
    PIT_23Z,
    PIT_23ZA_1,
    PIT_23ZB_1,
    PIT_23ZB_1_2,
    PIT_23ZC_3A_1,
    PIT_23ZC_3A_2,
    PIT_23ZC_3B,
    PIT_23ZD,
    PIT_23ZE_1,
    PIT_23ZE_3,
)
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Tabele i terminy od 1.04.2026, bo od tej daty program zna brzmienie przepisów dla JDG i spółki cywilnej.
OD = date(2026, 4, 1)
OKNO = Okno(OD, None)


@dataclass(frozen=True, slots=True)
class _Zestaw:
    # Klucze tabel i terminów jednej ustawy oraz podstawy jej ustępów, bo CIT i PIT różnią się tylko tym.
    progi: str
    progi_raj: str
    prog_grupy: str
    aktualizacja: str
    termin_lokalny: str
    termin_grupowy: str
    termin_zadania: str
    lokalna: tuple[Podstawa, ...]
    raj_powiazany: tuple[Podstawa, ...]
    raj_obcy: tuple[Podstawa, ...]
    zwolnienie: tuple[Podstawa, ...]
    analiza: tuple[Podstawa, ...]
    grupowa: tuple[Podstawa, ...]
    aktualizacja_podstawy: tuple[Podstawa, ...]
    zadanie: tuple[Podstawa, ...]


_ZESTAW_CIT = _Zestaw(
    progi="cit.tp_progi",
    progi_raj="cit.tp_progi_raj",
    prog_grupy="cit.tp_prog_grupy",
    aktualizacja="cit.tp_aktualizacja",
    termin_lokalny="cit.tp_lokalna_termin",
    termin_grupowy="cit.tp_grupowa_termin",
    termin_zadania="cit.tp_zadanie_termin",
    lokalna=(CIT_11K_1, CIT_11K_2),
    raj_powiazany=(CIT_11K_2A,),
    raj_obcy=(CIT_11O_1,),
    zwolnienie=(CIT_11N,),
    analiza=(CIT_11Q_3A_1, CIT_11Q_3A_2, CIT_11Q_3B),
    grupowa=(CIT_11P_1, CIT_11P_1_2),
    aktualizacja_podstawy=(CIT_11R,),
    zadanie=(CIT_11S_1, CIT_11S_3),
)

_ZESTAW_PIT = _Zestaw(
    progi="cit.tp_progi_pit",
    progi_raj="cit.tp_progi_raj_pit",
    prog_grupy="cit.tp_prog_grupy_pit",
    aktualizacja="cit.tp_aktualizacja_pit",
    termin_lokalny="cit.tp_lokalna_termin_pit",
    termin_grupowy="cit.tp_grupowa_termin_pit",
    termin_zadania="cit.tp_zadanie_termin_pit",
    lokalna=(PIT_23W_1, PIT_23W_2),
    raj_powiazany=(PIT_23W_2A,),
    raj_obcy=(PIT_23ZA_1,),
    zwolnienie=(PIT_23Z,),
    analiza=(PIT_23ZC_3A_1, PIT_23ZC_3A_2, PIT_23ZC_3B),
    grupowa=(PIT_23ZB_1, PIT_23ZB_1_2),
    aktualizacja_podstawy=(PIT_23ZD,),
    zadanie=(PIT_23ZE_1, PIT_23ZE_3),
)


type _Klucz = tuple[str, StronaTransakcji, RodzajTransakcji, bool, bool | None]


def _klucz(t: TransakcjaTp) -> _Klucz:
    # Transakcja jednorodna to jedna nazwa, strona, rodzaj i rodzaj kontrahenta (art. 11k ust. 3 pkt 1 i 2).
    return (t.nazwa, t.strona, t.rodzaj, t.powiazany, t.raj)


def _sumy(transakcje: tuple[TransakcjaTp, ...]) -> dict[_Klucz, Decimal]:
    # Wartość jednorodnej transakcji to suma wszystkich dokumentów, bez względu na ich liczbę (art. 11k ust. 4).
    # Transakcja zwolniona z art. 11n nie wchodzi do sumy (art. 11l ust. 3). Niepowiązana spoza raju nie jest kontrolowana.
    sumy: dict[_Klucz, Decimal] = {}
    for t in transakcje:
        if (t.powiazany or t.raj is True) and not (t.powiazany and t.zwolnienie):
            sumy[_klucz(t)] = sumy.get(_klucz(t), Decimal(0)) + t.wartosc
    return sumy


def _transakcja(r: Rachunek, i: int, t: TransakcjaTp, z: _Zestaw, sumy: dict[_Klucz, Decimal]) -> bool:
    if t.raj is None:
        raise Odmowa(
            "cit.tp_brak_kraju",
            "Nie wiadomo, czy kontrahent jest z kraju stosującego szkodliwą konkurencję podatkową.",
            "Podaj, czy kontrahent jest z takiego kraju.",
            pole=f"transakcje.{i}.raj",
            przepisy=z.lokalna,
        )
    # Zwolnienie dotyczy transakcji z podmiotem powiązanym, a z niepowiązanym liczy się jak zwykła transakcja.
    if t.powiazany and t.zwolnienie:
        return _ustal_nie(r, i, "Transakcja jest zwolniona z dokumentacji.", z.zwolnienie)
    # Podmiot niepowiązany spoza raju nie rodzi obowiązku, bo art. 11o dotyczy tylko kontrahentów z raju.
    if not t.powiazany and not t.raj:
        return _ustal_nie(r, i, "Podmiot niepowiązany spoza kraju z raju nie podlega obowiązkowi.", z.lokalna)
    if t.raj:
        klucz_tabeli = z.progi_raj
        kod = "finansowa" if t.rodzaj is RodzajTransakcji.FINANSOWA else "inna_niz_finansowa"
        podstawy = z.raj_powiazany if t.powiazany else z.raj_obcy
    else:
        klucz_tabeli = z.progi
        kod = t.rodzaj.value
        podstawy = z.lokalna
    prog = r.wiersz_tabeli(klucz_tabeli, kod=kod, jako=f"prog.{i}").kwota("prog")
    wartosc = r.dana(f"wartosc.{i}", "Suma wartości transakcji jednorodnej", sumy[_klucz(t)], Jednostka.ZL)
    return r.porownaj(
        f"wymagana.{i}",
        "Transakcja przekracza próg dokumentacyjny",
        wartosc,
        Relacja.WIEKSZE,
        prog,
        podstawy,
    )


def _ustal_nie(r: Rachunek, i: int, opis: str, przepisy: tuple[Podstawa, ...]) -> bool:
    r.ustal(f"wymagana.{i}", "Transakcja podlega lokalnej dokumentacji", False, opis, przepisy)
    return False


def _dokumentacja(r: Rachunek, d: DaneDokumentacjiTp, z: _Zestaw) -> Obliczenie:
    sumy = _sumy(d.transakcje)
    wymagane = tuple(_transakcja(r, i, t, z, sumy) for i, t in enumerate(d.transakcje))
    lokalna = any(wymagane)
    r.ustal(
        "lokalna_wymagana",
        "Obowiązek lokalnej dokumentacji cen transferowych",
        lokalna,
        "Obowiązek jest." if lokalna else "Obowiązku nie ma.",
        z.lokalna,
    )
    # Wielkość firmy decyduje o analizie, więc bez niej nie wolno przyjąć, że analizy nie ma.
    if lokalna and d.mikro_lub_maly is None:
        raise Odmowa(
            "cit.tp_brak_wielkosci",
            "Nie wiadomo, czy firma jest mikroprzedsiębiorcą albo małym przedsiębiorcą.",
            "Podaj wielkość firmy w ostatnim roku podatkowym.",
            pole="mikro_lub_maly",
            przepisy=z.analiza,
        )
    dzien_lokalnej = r.termin(z.termin_lokalny, d.koniec_roku, jako="termin_lokalnej").dzien if lokalna else None

    # Analizy nie ma dla mikro i małych firm w transakcjach z podmiotem powiązanym oraz dla transakcji z podmiotem spoza raju.
    wymagane_transakcje = [t for t, wymagana in zip(d.transakcje, wymagane, strict=True) if wymagana]
    tylko_obce_z_raju = bool(wymagane_transakcje) and all(
        not t.powiazany and t.raj is True for t in wymagane_transakcje
    )
    analiza = lokalna and d.mikro_lub_maly is not True and not tylko_obce_z_raju
    r.ustal(
        "analiza_wymagana",
        "Lokalna dokumentacja zawiera analizę porównawczą i analizę zgodności",
        analiza,
        "Analiza jest wymagana." if analiza else "Analizy nie ma.",
        z.analiza,
    )
    if d.dzien_ostatniej_analizy is not None:
        r.przesun(
            "aktualizacja_do",
            "Analiza wymaga aktualizacji najpóźniej do tego dnia",
            d.dzien_ostatniej_analizy,
            r.przepis(z.aktualizacja),
            z.aktualizacja_podstawy,
        )

    # Grupowa dokumentacja dotyczy grupy z konsolidacją, której przychody przekraczają próg.
    grupa = lokalna and d.konsolidacja and d.skonsolidowane_sprawozdanie
    dzien_grupowej: date | None = None
    if grupa:
        if d.przychody_grupy is None:
            raise Odmowa(
                "cit.tp_brak_przychodow_grupy",
                "Brakuje skonsolidowanych przychodów grupy.",
                "Wpisz przychody grupy z poprzedniego roku obrotowego.",
                pole="przychody_grupy",
                przepisy=z.grupowa,
            )
        grupowa = r.porownaj(
            "grupowa_wymagana",
            "Skonsolidowane przychody grupy przekraczają próg",
            r.dana("przychody_grupy", "Skonsolidowane przychody grupy", d.przychody_grupy, Jednostka.ZL),
            Relacja.WIEKSZE,
            r.przepis(z.prog_grupy),
            z.grupowa,
        )
        if grupowa:
            dzien_grupowej = r.termin(z.termin_grupowy, d.koniec_roku, jako="termin_grupowej").dzien
    else:
        grupowa = False
        r.ustal(
            "grupowa_wymagana",
            "Grupowa dokumentacja cen transferowych",
            False,
            "Grupowej dokumentacji nie ma.",
            z.grupowa,
        )

    # Urząd może żądać lokalnej po jej terminie, a grupowej po terminie grupowej (art. 11s ust. 3).
    # Żądanie przed terminem grupowej obejmuje więc tylko lokalną, a odmowa zależy od terminu lokalnej.
    if d.dzien_zadania is not None and dzien_lokalnej is not None:
        if not r.porownaj_dni(
            "zadanie_po_terminie",
            "Żądanie doręczono po terminie sporządzenia lokalnej dokumentacji",
            d.dzien_zadania,
            Relacja.WIEKSZE,
            dzien_lokalnej,
            z.zadanie,
        ):
            raise Odmowa(
                "cit.tp_zadanie_za_wczesnie",
                "Urząd może żądać dokumentacji dopiero po terminie jej sporządzenia.",
                "Sprawdź datę doręczenia.",
                pole="dzien_zadania",
                przepisy=z.zadanie,
            )
        r.termin(z.termin_zadania, d.dzien_zadania, jako="termin_zadania")
        if dzien_grupowej is not None:
            r.porownaj_dni(
                "zadanie_po_terminie_grupowej",
                "Żądanie doręczono po terminie grupowej dokumentacji, więc obejmuje też grupową",
                d.dzien_zadania,
                Relacja.WIEKSZE,
                dzien_grupowej,
                z.zadanie,
            )

    # Liczba transakcji jednorodnych, a nie dokumentów: jeden próg obejmuje wszystkie wiersze o tej samej nazwie.
    liczba = Decimal(len({_klucz(t) for t, wymagana in zip(d.transakcje, wymagane, strict=True) if wymagana}))
    return r.wynik(r.dana("liczba_wymaganych", "Liczba transakcji wymagających dokumentacji", liczba, Jednostka.SZTUKI))


def dokumentacja_tp_cit(r: Rachunek, d: DaneDokumentacjiTp) -> Obliczenie:
    return _dokumentacja(r, d, _ZESTAW_CIT)


def dokumentacja_tp_pit(r: Rachunek, d: DaneDokumentacjiTp) -> Obliczenie:
    return _dokumentacja(r, d, _ZESTAW_PIT)


# Spółka z o.o. ma oba opodatkowania CIT, a JDG i spółka cywilna wszystkie swoje księgi i formy opodatkowania.
# Wiersze obejmują wszystkie cechy z `DOPUSZCZALNE`, więc żaden `Brak` nie jest potrzebny.
WYBOR_DOKUMENTACJI: Wybor[DaneDokumentacjiTp] = Wybor(
    "cit.dokumentacja_tp",
    OD,
    (
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI)),
            regula=dokumentacja_tp_cit,
            okno=OKNO,
        ),
        Wiersz(gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), regula=dokumentacja_tp_pit, okno=OKNO),
    ),
)
