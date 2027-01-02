"""Usługa polityki rachunkowości: ustalenie wersji, podgląd, osoba odpowiedzialna i dokumentacja.

Zapis idzie przez `silnik.transakcja`, a każdy skutek ma wpis w dzienniku w tej samej transakcji.
"""

from __future__ import annotations

from datetime import date
from html import escape

from eliczydlo import __version__
from eliczydlo.moduly.ksiegi import baza_polityka, opis_systemu, usluga_konto, usluga_okres
from eliczydlo.moduly.ksiegi.dane_konto import KontoPlanu
from eliczydlo.moduly.ksiegi.dane_korekta import DaneFormy
from eliczydlo.moduly.ksiegi.dane_okres import OkresObrotowy
from eliczydlo.moduly.ksiegi.dane_polityka import (
    DaneOstroznosci,
    DaneZmianyPolityki,
    DokumentacjaPolityki,
    KartaPolityki,
    MetodaZapasow,
    PodgladPolityki,
    PokazPolityke,
    Polityka,
    UstalPolityke,
    UstawOsobe,
    WariantRzis,
    ZalacznikSprawozdania,
)
from eliczydlo.moduly.ksiegi.podstawy import UOR_32_8_2
from eliczydlo.moduly.ksiegi.reguly_polityka import WYBOR_OSTROZNOSC, WYBOR_ZMIANA_POLITYKI
from eliczydlo.moduly.ksiegi.reguly_uproszczenia_formy import WYBOR_UPROSZCZENIA_FORMY
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.silnik import dziennik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import kwota_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.pliki import Plik
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.transakcja import transakcja

_TABELA = "polityka_rachunkowosci"
KLUCZ_OSOBY = "ksiegi.osoba_odpowiedzialna"
DO_UZUPELNIENIA = "DO UZUPEŁNIENIA"

KODY_ODMOW: tuple[str, ...] = (
    "ksiegi.brak_polityki",
    "ksiegi.polityka_niepelna",
    "ksiegi.uproszczenie_formy",
    "ksiegi.osoba_pusta",
    "ksiegi.prog_rmk_zla_kwota",
)

# Nazwy pól w podglądzie zmian. Kolejność to kolejność wyświetlania.
_ETYKIETY: dict[str, str] = {
    "uchwala_data": "data uchwały",
    "uchwala_oznaczenie": "oznaczenie uchwały",
    "zalacznik_sprawozdania": "załącznik sprawozdania",
    "wariant_rzis": "wariant RZiS",
    "odroczony_podatek": "odroczony podatek",
    "amortyzacja_podatkowa": "amortyzacja podatkowa",
    "prog_rmk": "próg RMK",
    "leasing_podatkowy": "leasing podatkowy",
    "rachunek_przeplywow": "rachunek przepływów pieniężnych",
    "bez_sprawozdania_z_dzialalnosci": "bez sprawozdania z działalności",
    "konto_emerytalne": "konto emerytalne",
    "metoda_wyceny": "metoda wyceny",
    "metoda_zapasow": "metoda zapasów",
    "rezygnacja_z_ostroznosci": "rezygnacja z zasady ostrożności",
    "eksploatacja_od": "dzień rozpoczęcia eksploatacji",
    "ochrona_danych": "ochrona danych",
}

_ZALACZNIKI: dict[ZalacznikSprawozdania, str] = {
    ZalacznikSprawozdania.ZAL_1: "załącznik nr 1",
    ZalacznikSprawozdania.ZAL_4: "załącznik nr 4",
    ZalacznikSprawozdania.ZAL_5: "załącznik nr 5",
}
_WARIANTY: dict[WariantRzis, str] = {
    WariantRzis.POROWNAWCZY: "porównawczy",
    WariantRzis.KALKULACYJNY: "kalkulacyjny",
}
_METODY_ZAPASOW: dict[MetodaZapasow, str] = {
    MetodaZapasow.ILOSCIOWO_WARTOSCIOWA: "ilościowo-wartościowa",
    MetodaZapasow.ILOSCIOWA: "ilościowa",
    MetodaZapasow.WARTOSCIOWA: "wartościowa",
    MetodaZapasow.ODPIS_W_KOSZTY: "odpis w koszty",
}


def polityka_na_dzien(k: Kontekst, dzien: date) -> Polityka:
    wiersz = baza_polityka.na_dzien(k.conn, dzien)
    if wiersz is None:
        raise Odmowa(
            "ksiegi.brak_polityki",
            f"Nie ma polityki rachunkowości na {dzien:%d.%m.%Y}.",
            "Ustal politykę rachunkowości.",
        )
    return wiersz


def biezaca_polityka(k: Kontekst) -> Polityka | None:
    return baza_polityka.na_dzien(k.conn, k.zegar.dzis())


def pokaz_polityke(k: Kontekst, p: PokazPolityke) -> KartaPolityki:
    return KartaPolityki(polityka=polityka_na_dzien(k, p.dzien), osoba=osoba_odpowiedzialna(k, p.dzien))


def ustal_polityke(k: Kontekst, p: UstalPolityke) -> Polityka:
    with transakcja(k.conn):
        _sprawdz(k, p)
        przed = baza_polityka.na_dzien(k.conn, p.od)
        wiersz_id = baza_polityka.zapisz(k.conn, p, k.zegar.teraz())
        polityka = baza_polityka.wczytaj(k.conn, wiersz_id)
        if polityka is None:
            raise ValueError(f"Polityka {wiersz_id} zapisana w transakcji nie wraca z bazy.")
        dziennik.zapisz(k, "ksiegi.polityka_ustal", _TABELA, wiersz_id, przed, polityka)
        return polityka


def podglad_ustal_polityke(k: Kontekst, p: UstalPolityke) -> PodgladPolityki:
    zmiana, ostroznosc = _sprawdz(k, p)
    przed = baza_polityka.na_dzien(k.conn, p.od)
    return PodgladPolityki(
        skutki=_skutki(zmiana, ostroznosc, p.od, przed is not None),
        od=p.od,
        zmienione=_zmienione(p, przed),
    )


def ustaw_osobe(k: Kontekst, p: UstawOsobe) -> None:
    osoba = p.osoba.strip()
    if not osoba:
        raise Odmowa(
            "ksiegi.osoba_pusta",
            "Podaj osobę odpowiedzialną za zapisy.",
            "Wpisz imię i nazwisko.",
            pole="osoba",
        )
    usluga_zapisy.zmien_ustawienie(k, KLUCZ_OSOBY, osoba, p.od)


def osoba_odpowiedzialna(k: Kontekst, dzien: date) -> str | None:
    return usluga_zapisy.ustawienie_na(k, KLUCZ_OSOBY, dzien)


def dokumentacja_polityki(k: Kontekst, p: DokumentacjaPolityki) -> Plik:
    polityka = polityka_na_dzien(k, p.dzien)
    rok = usluga_okres.okres_obrotowy_na_dzien(k, p.dzien)
    braki: list[str] = []
    tresc = _strona(p.dzien, polityka, rok, usluga_konto.konta(k), braki)
    return Plik(
        nazwa=f"polityka-rachunkowosci-{p.dzien.isoformat()}.html",
        typ_mime="text/html",
        tresc=tresc.encode("utf-8"),
    )


def _sprawdz(k: Kontekst, p: UstalPolityke) -> tuple[Obliczenie, Obliczenie]:
    _sprawdz_pola(p)
    rok = usluga_okres.okres_obrotowy_na_dzien(k, p.od)
    if rok.zamkniety:
        raise Odmowa("baza.okres_zamkniety", "Okres jest zamknięty.", "Zamkniętego roku nie zmienia się.")
    cechy = k.firma.na_dzien(p.od)
    zmiana = policz(
        WYBOR_ZMIANA_POLITYKI,
        DaneZmianyPolityki(od=p.od, rok=rok.okres, uchwala_data=p.uchwala_data),
        cechy=cechy,
        na_dzien=p.od,
        przepisy=k.przepisy,
    )
    # Kategorii jednostki nie ma w formularzu, więc rezygnacja przy osobie zostaje warunkowa do zamknięcia roku.
    ostroznosc = policz(
        WYBOR_OSTROZNOSC,
        DaneOstroznosci(rezygnuje=p.rezygnacja_z_ostroznosci, kategoria=None),
        cechy=cechy,
        na_dzien=p.od,
        przepisy=k.przepisy,
    )
    uproszczenia = policz(WYBOR_UPROSZCZENIA_FORMY, DaneFormy(), cechy=cechy, na_dzien=p.od, przepisy=k.przepisy)
    # Spółka kapitałowa nie amortyzuje według zasad podatkowych, a pole mówi o tym wprost, więc odmowa idzie do pola.
    if p.amortyzacja_podatkowa and not uproszczenia.ustalenie("forma_dopuszcza_amortyzacje_podatkowa").wartosc:
        raise Odmowa(
            "ksiegi.uproszczenie_formy",
            "Ta forma firmy nie może użyć tego uproszczenia.",
            "Odznacz to pole.",
            pole="amortyzacja_podatkowa",
            przepisy=(UOR_32_8_2,),
        )
    return zmiana, ostroznosc


def _sprawdz_pola(p: UstalPolityke) -> None:
    for pole, wartosc in (
        ("uchwala_oznaczenie", p.uchwala_oznaczenie),
        ("metoda_wyceny", p.metoda_wyceny),
        ("ochrona_danych", p.ochrona_danych),
    ):
        if not wartosc.strip():
            raise Odmowa(
                "ksiegi.polityka_niepelna",
                "Polityka nie ma wszystkich wymaganych opisów.",
                "Uzupełnij wskazane pole.",
                pole=pole,
            )
    grosze = p.prog_rmk.scaleb(2)
    if p.prog_rmk < 0 or grosze != grosze.to_integral_value():
        raise Odmowa(
            "ksiegi.prog_rmk_zla_kwota",
            "Próg RMK nie może być ujemny i ma mieć pełne grosze.",
            "Popraw kwotę.",
            pole="prog_rmk",
        )


def _skutki(zmiana: Obliczenie, ostroznosc: Obliczenie, od: date, byla_poprzednia: bool) -> tuple[str, ...]:
    skutki: list[str] = []
    if zmiana.ustalenie("decyzja_po_poczatku").wartosc is True:
        skutki.append(
            f"Uchwała zapadła po początku roku obrotowego, ale zmiana działa od {od:%d.%m.%Y}."
        )
    if ostroznosc.ustalenie("warunkowo").wartosc is True:
        skutki.append(
            "Rezygnacja z zasady ostrożności jest warunkowa: obowiązuje dla jednostki mikro albo małej. "
            "Kategorię podaje się przy zamknięciu roku."
        )
    if byla_poprzednia:
        skutki.append("W informacji dodatkowej opisz przyczynę zmiany i jej wpływ na wynik.")
    return tuple(skutki)


def _zmienione(p: UstalPolityke, przed: Polityka | None) -> tuple[str, ...]:
    nowe = _wartosci_ustalenia(p)
    if przed is None:
        return tuple(_ETYKIETY[nazwa] for nazwa in _ETYKIETY)
    stare = _wartosci_polityki(przed)
    return tuple(_ETYKIETY[nazwa] for nazwa in _ETYKIETY if nowe[nazwa] != stare[nazwa])


def _wartosci_ustalenia(p: UstalPolityke) -> dict[str, object]:
    return {
        "uchwala_data": p.uchwala_data,
        "uchwala_oznaczenie": p.uchwala_oznaczenie,
        "zalacznik_sprawozdania": p.zalacznik_sprawozdania,
        "wariant_rzis": p.wariant_rzis,
        "odroczony_podatek": p.odroczony_podatek,
        "amortyzacja_podatkowa": p.amortyzacja_podatkowa,
        "prog_rmk": p.prog_rmk,
        "leasing_podatkowy": p.leasing_podatkowy,
        "rachunek_przeplywow": p.rachunek_przeplywow,
        "bez_sprawozdania_z_dzialalnosci": p.bez_sprawozdania_z_dzialalnosci,
        "konto_emerytalne": p.konto_emerytalne,
        "metoda_wyceny": p.metoda_wyceny,
        "metoda_zapasow": p.metoda_zapasow,
        "rezygnacja_z_ostroznosci": p.rezygnacja_z_ostroznosci,
        "eksploatacja_od": p.eksploatacja_od,
        "ochrona_danych": p.ochrona_danych,
    }


def _wartosci_polityki(p: Polityka) -> dict[str, object]:
    return {
        "uchwala_data": p.uchwala_data,
        "uchwala_oznaczenie": p.uchwala_oznaczenie,
        "zalacznik_sprawozdania": p.zalacznik_sprawozdania,
        "wariant_rzis": p.wariant_rzis,
        "odroczony_podatek": p.odroczony_podatek,
        "amortyzacja_podatkowa": p.amortyzacja_podatkowa,
        "prog_rmk": p.prog_rmk,
        "leasing_podatkowy": p.leasing_podatkowy,
        "rachunek_przeplywow": p.rachunek_przeplywow,
        "bez_sprawozdania_z_dzialalnosci": p.bez_sprawozdania_z_dzialalnosci,
        "konto_emerytalne": p.konto_emerytalne,
        "metoda_wyceny": p.metoda_wyceny,
        "metoda_zapasow": p.metoda_zapasow,
        "rezygnacja_z_ostroznosci": p.rezygnacja_z_ostroznosci,
        "eksploatacja_od": p.eksploatacja_od,
        "ochrona_danych": p.ochrona_danych,
    }


def _strona(
    dzien: date,
    polityka: Polityka,
    rok: OkresObrotowy,
    konta: tuple[KontoPlanu, ...],
    braki: list[str],
) -> str:
    rozdzialy = [
        _rozdzial(
            "Rok obrotowy i okresy sprawozdawcze",
            _tabela(
                (
                    ("Rok obrotowy", escape(rok.nazwa)),
                    ("Pierwszy dzień roku", rok.od.isoformat()),
                    ("Ostatni dzień roku", rok.do.isoformat()),
                    ("Okresy sprawozdawcze", _miesiace(rok)),
                    ("Polityka obowiązuje od", polityka.okno.od.isoformat()),
                )
            ),
        ),
        _rozdzial("Metody wyceny i ustalania wyniku", _tabela(_wiersze_metod(polityka, braki))),
        _rozdzial("Plan kont", _plan_kont(konta, braki)),
        # Program nie przechowuje tych zasad w polityce, więc drukuje brak i wpisuje go do listy braków.
        _rozdzial(
            "Zasady klasyfikacji zdarzeń i kont pomocniczych",
            _tekst(_wartosc("zasady klasyfikacji zdarzeń", None, braki))
            + _tekst(_wartosc("zasady prowadzenia kont ksiąg pomocniczych", None, braki)),
        ),
        _rozdzial("Wykaz ksiąg i zbiorów", _wykaz(opis_systemu.ZBIORY)),
        _rozdzial("Opis systemu", _opis_systemu(polityka, braki)),
        _rozdzial(
            "Ochrona danych",
            _tekst(_wartosc("ochrona danych", polityka.ochrona_danych, braki))
            + _tekst(_wartosc("metody zabezpieczenia dostępu do danych", None, braki)),
        ),
        _rozdzial("Podpis", "<p>Podpis kierownika jednostki: ............................................</p>"),
    ]
    lista_braków = (
        "<ul>" + "".join(f"<li>{escape(brak)}</li>" for brak in braki) + "</ul>"
        if braki
        else "<p>Brak braków.</p>"
    )
    return (
        "<!DOCTYPE html>\n<html lang=\"pl\">\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>Polityka rachunkowości na dzień {dzien:%d.%m.%Y}</title>\n</head>\n<body>\n"
        f"<h1>Polityka rachunkowości na dzień {dzien:%d.%m.%Y}</h1>\n"
        f"<h2>Lista braków</h2>\n{lista_braków}\n"
        + "\n".join(rozdzialy)
        + "\n</body>\n</html>\n"
    )


def _miesiace(rok: OkresObrotowy) -> str:
    # Program nie zapisuje okresów krótszych od roku obrotowego, więc okresami są miesiące kalendarzowe, które rok obejmuje.
    miesiace: list[str] = []
    rok_nr, miesiac = rok.od.year, rok.od.month
    while (rok_nr, miesiac) <= (rok.do.year, rok.do.month):
        miesiace.append(f"{miesiac:02d}.{rok_nr}")
        rok_nr, miesiac = (rok_nr + 1, 1) if miesiac == 12 else (rok_nr, miesiac + 1)
    return "miesiące: " + ", ".join(miesiace)


def _wiersze_metod(polityka: Polityka, braki: list[str]) -> tuple[tuple[str, str], ...]:
    zapasy = (
        "firma nie ma zapasów"
        if polityka.metoda_zapasow is None
        else _METODY_ZAPASOW[polityka.metoda_zapasow]
    )
    return (
        ("Metoda wyceny", _wartosc("metoda wyceny", polityka.metoda_wyceny, braki)),
        ("Metoda zapasów", escape(zapasy)),
        ("Próg RMK", f"{kwota_tekst(polityka.prog_rmk)} zł"),
        ("Wariant RZiS", escape(_WARIANTY[polityka.wariant_rzis])),
        ("Załącznik sprawozdania", escape(_ZALACZNIKI[polityka.zalacznik_sprawozdania])),
        ("Odroczony podatek", _tak_nie(polityka.odroczony_podatek)),
        ("Amortyzacja podatkowa", _tak_nie(polityka.amortyzacja_podatkowa)),
        ("Leasing podatkowy", _tak_nie(polityka.leasing_podatkowy)),
        ("Rachunek przepływów pieniężnych", _tak_nie(polityka.rachunek_przeplywow)),
        ("Bez sprawozdania z działalności", _tak_nie(polityka.bez_sprawozdania_z_dzialalnosci)),
        ("Rezygnacja z zasady ostrożności", _tak_nie(polityka.rezygnacja_z_ostroznosci)),
        ("Konto emerytalne", _wartosc("konto emerytalne", polityka.konto_emerytalne, braki)),
    )


def _plan_kont(konta: tuple[KontoPlanu, ...], braki: list[str]) -> str:
    if not konta:
        braki.append("plan kont")
        return f"<p>{DO_UZUPELNIENIA}</p>"
    wiersze = "".join(
        f"<tr><td>{escape(konto.numer)}</td><td>{escape(konto.nazwa)}</td></tr>" for konto in konta
    )
    return (
        "<p>Analityka stoi po kropce i sumuje się do syntetyki: konto 200.ABC należy do konta 200.</p>"
        f"<table><tr><th>Numer</th><th>Nazwa</th></tr>{wiersze}</table>"
    )


def _wykaz(zbiory: tuple[opis_systemu.Zbior, ...]) -> str:
    wiersze = "".join(
        f"<tr><td>{escape(zbior.tabela)}</td><td>{escape(zbior.zawartosc)}</td>"
        f"<td>{escape(zbior.powiazania)}</td></tr>"
        for zbior in zbiory
    )
    return f"<table><tr><th>Tabela</th><th>Zawartość</th><th>Powiązania</th></tr>{wiersze}</table>"


def _opis_systemu(polityka: Polityka, braki: list[str]) -> str:
    moduly = ", ".join(opis_systemu.moduly())
    algorytmy = "".join(f"<li>{escape(klucz)}</li>" for klucz in opis_systemu.algorytmy())
    return (
        _tabela(
            (
                ("Moduły", escape(moduly)),
                ("Wersja programu", escape(__version__)),
                (
                    "Dzień rozpoczęcia eksploatacji",
                    _wartosc(
                        "dzień rozpoczęcia eksploatacji",
                        None if polityka.eksploatacja_od is None else polityka.eksploatacja_od.isoformat(),
                        braki,
                    ),
                ),
            )
        )
        + f"<p>Algorytmy (klucze wyborów):</p><ul>{algorytmy}</ul>"
    )


def _rozdzial(tytul: str, tresc: str) -> str:
    return f"<h2>{escape(tytul)}</h2>\n{tresc}"


def _tekst(wartosc: str) -> str:
    return f"<p>{wartosc}</p>"


def _tabela(wiersze: tuple[tuple[str, str], ...]) -> str:
    # Wartości przychodzą już przygotowane: tekst przechodzi przez `escape`, a `DO UZUPEŁNIENIA` jest stałą.
    return "<table>" + "".join(f"<tr><th>{escape(etykieta)}</th><td>{wartosc}</td></tr>" for etykieta, wartosc in wiersze) + "</table>"


def _wartosc(etykieta: str, tekst: str | None, braki: list[str]) -> str:
    if tekst is None or not tekst.strip():
        braki.append(etykieta)
        return DO_UZUPELNIENIA
    return escape(tekst)


def _tak_nie(wartosc: bool) -> str:
    return "tak" if wartosc else "nie"
