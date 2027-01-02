"""Usługa zaliczek uproszczonych: zeznania złożone w poprzednich latach i zapis dochodu z zeznania."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_uproszczone import PodstawyUproszczonej, ZapiszPodstaweUproszczonej, ZlozoneZeznanie
from eliczydlo.moduly.rdzen.dane_zlozenia import KanalZlozenia, StatusZlozenia
from eliczydlo.moduly.rdzen.usluga_osoby import osoba_wspolnika
from eliczydlo.moduly.rdzen.usluga_zapisy import kwoty_wpisane, wpisz_kwote
from eliczydlo.moduly.rdzen.usluga_zlozenia import deklaracje, zlozenia
from eliczydlo.silnik.baza.obliczenie import wczytaj_obliczenie
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres

# Zeznania, z których bierze się dochód z działalności do zaliczki uproszczonej.
RODZAJE_ZEZNAN: tuple[str, ...] = ("PIT-36", "PIT-36L")
# Dochód z działalności w obliczeniu zeznania i wpis dla zeznań sprzed programu.
KLUCZ_DOCHODU = "dochod_dzialalnosci"
RODZAJ_PODSTAWY = "pit.uproszczona_podstawa"
SUFIKS_KOREKTY = "/korekta"
# Wpisy sprzed programu nie mają dolnej granicy roku, więc zakres obejmuje wszystkie lata.
_OKRES_WPISOW = Okres(date(2000, 1, 1), date(9999, 12, 31))


@dataclass(frozen=True, slots=True)
class _Wpis:
    zeznanie: ZlozoneZeznanie
    # Pierwotne zeznanie to pierwsza wersja roku i rodzaju, a pozostałe to korekty.
    korekta: bool


def zlozone_zeznania(k: Kontekst, rok_zlozenia: int, wspolnik_id: str | None) -> tuple[ZlozoneZeznanie, ...]:
    osoba_id = osoba_wspolnika(k, wspolnik_id)
    zeznania = (w.zeznanie for w in _wpisy(k, osoba_id) if w.zeznanie.zlozono.year == rok_zlozenia)
    return tuple(sorted(zeznania, key=lambda z: z.zlozono))


def zeznania_do_uproszczonej(
    k: Kontekst, miesiac: Okres, wspolnik_id: str | None
) -> tuple[tuple[ZlozoneZeznanie, ...], tuple[ZlozoneZeznanie, ...]]:
    osoba_id = osoba_wspolnika(k, wspolnik_id)
    wpisy = _wpisy(k, osoba_id)
    rok = miesiac.od.year
    return (
        _zeznania_dla_roku(wpisy, rok - 1, miesiac.od),
        _zeznania_dla_roku(wpisy, rok - 2, miesiac.od),
    )


def zapisz_podstawe_uproszczonej(k: Kontekst, p: ZapiszPodstaweUproszczonej) -> PodstawyUproszczonej:
    # Zeznanie za dany rok można złożyć dopiero po jego końcu, więc data z tego roku albo wcześniejsza to błąd.
    if p.zlozono <= date(p.rok_dochodu, 12, 31):
        raise Odmowa(
            "pit.zeznanie_przed_koncem_roku",
            "Zeznanie nie mogło zostać złożone przed końcem roku.",
            "Popraw datę złożenia.",
            pole="zlozono",
        )
    osoba_id = osoba_wspolnika(k, p.wspolnik_id)
    if p.dochod is not None:
        kod = f"{p.zlozono:%Y-%m-%d}" + (SUFIKS_KOREKTY if p.korekta else "")
        wpisz_kwote(k, RODZAJ_PODSTAWY, kod, Okres.rok(p.rok_dochodu), p.dochod, "uzytkownik", osoba_id)
    # Po zapisie pokazuje się podstawy na zaliczki w roku po złożeniu, bo to one obowiązują od razu.
    rok_zaliczki = p.zlozono.year + 1
    rok_wczesniej, dwa_lata_wczesniej = zeznania_do_uproszczonej(k, Okres.miesiac(rok_zaliczki, 1), p.wspolnik_id)
    return PodstawyUproszczonej(
        rok_wczesniej=_dochod_ostatniego(rok_wczesniej),
        dwa_lata_wczesniej=_dochod_ostatniego(dwa_lata_wczesniej),
    )


def _wpisy(k: Kontekst, osoba_id: int | None) -> tuple[_Wpis, ...]:
    wpisy: list[_Wpis] = []
    for rodzaj in RODZAJE_ZEZNAN:
        po_id = {d.id: d for d in deklaracje(k, rodzaj, None, osoba_id)}
        # Pierwotne zeznanie roku to najwcześniej przyjęte złożenie, a późniejsze złożenia roku to korekty.
        przyjete_w_roku: set[int] = set()
        for z in sorted(zlozenia(k, KanalZlozenia.URZAD, rodzaj, None), key=lambda z: z.zlozono):
            if z.status is not StatusZlozenia.PRZYJETE or z.deklaracja_id is None or z.osoba_id != osoba_id:
                continue
            d = po_id[z.deklaracja_id]
            rok = d.okres.od.year
            wpisy.append(
                _Wpis(
                    ZlozoneZeznanie(rok, z.zlozono.date(), _dochod_zeznania(k, d.obliczenie_id)),
                    korekta=rok in przyjete_w_roku,
                )
            )
            przyjete_w_roku.add(rok)
    for kwota in kwoty_wpisane(k, RODZAJ_PODSTAWY, _OKRES_WPISOW, osoba_id):
        zlozono = _data_z_kodu(kwota.kod.removesuffix(SUFIKS_KOREKTY))
        # Przeniesione wiersze mają kod `przeniesione_*` bez dnia złożenia, więc nie wchodzą do zeznań.
        if zlozono is None:
            continue
        korekta = kwota.kod.endswith(SUFIKS_KOREKTY)
        wpisy.append(_Wpis(ZlozoneZeznanie(kwota.okres.od.year, zlozono, kwota.kwota), korekta=korekta))
    return tuple(wpisy)


def _zeznania_dla_roku(wpisy: tuple[_Wpis, ...], rok_zlozenia: int, przed: date) -> tuple[ZlozoneZeznanie, ...]:
    # Dla roku złożenia bierze się pierwotne zeznanie złożone w tym roku. Gdy złożono dwa, późniejszy rok dochodu.
    pierwotne = [w.zeznanie for w in wpisy if not w.korekta and w.zeznanie.zlozono.year == rok_zlozenia]
    if not pierwotne:
        return ()
    wybrane = max(pierwotne, key=lambda z: z.rok_dochodu)
    # Do wersji dołącza się korekty tego samego roku dochodu, złożone od pierwotnego zeznania do dnia przed miesiącem.
    wersje = [
        w.zeznanie
        for w in wpisy
        if w.zeznanie.rok_dochodu == wybrane.rok_dochodu and wybrane.zlozono <= w.zeznanie.zlozono < przed
    ]
    return tuple(sorted(wersje, key=lambda z: z.zlozono))


def _dochod_zeznania(k: Kontekst, obliczenie_id: int | None) -> Decimal:
    if obliczenie_id is None:
        raise ValueError("Zeznanie PIT przyjęte bez obliczenia nie ma dochodu do zaliczki.")
    obliczenie = wczytaj_obliczenie(k.conn, obliczenie_id)
    if obliczenie is None:
        raise ValueError(f"Obliczenie {obliczenie_id} zeznania przyjętego nie istnieje.")
    return obliczenie.kwota(KLUCZ_DOCHODU).wartosc


def _dochod_ostatniego(zeznania: tuple[ZlozoneZeznanie, ...]) -> Decimal | None:
    return zeznania[-1].dochod if zeznania else None


def _data_z_kodu(kod: str) -> date | None:
    try:
        return date.fromisoformat(kod)
    except ValueError:
        return None
