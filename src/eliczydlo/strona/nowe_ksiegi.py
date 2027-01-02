"""Ekran „Nowe księgi”: sprawdzenie przeniesienia i raport z dowodem zgodności.

Ekran niczego nie przełącza ani nie przenosi. Sprawdzenie idzie przez operację `przeniesienie.sprawdz`, która
buduje nowe księgi z kopii starej bazy, a stara baza się nie zmienia. Strona nic nie liczy: stan ekranu wynika
z raportu albo z odmowy tej operacji.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.background import BackgroundTask
from starlette.responses import RedirectResponse, Response

from eliczydlo.operacje.srodowisko import Srodowisko, stara_baza_firmy
from eliczydlo.operacje.wykonanie import odczytaj
from eliczydlo.przeniesienie.cel import SprawaPrzeniesienia, WyborSprawy
from eliczydlo.przeniesienie.operacje import SPRAWDZ, Sprawdz
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.stan_firmy import StanFirmy, stan_firmy
from eliczydlo.strona.firmy import config_zadania
from eliczydlo.strona.przeklad import komunikat_z_odmowy
from eliczydlo.strona.rama import renderuj, zbuduj_rame
from eliczydlo.strona.start import KOD_DOTYCHCZASOWEGO, zapisz_dalej
from eliczydlo.strona.straze import csrf_tokenu, tozsamosc
from eliczydlo.strona.ustawienia import Tryb, UstawieniaStrony, ustawienia_z_zadania
from eliczydlo.strona.widok import Komunikat, Para, Ton

SZABLON = "nowe_ksiegi.html"
# Pola odpowiedzi nazywają się po kluczu sprawy, więc odpowiedź wraca do właściwej sprawy
PREFIKS_WYBORU = "wybor-"
PREFIKS_POWODU = "powod-"
# Odmowa z tym kodem znaczy, że inny proces trzyma sprawdzenie, więc ekran czeka i odpytuje się sam
KOD_PRACA_W_TOKU = "przeniesienie.praca_w_toku"
STAN_KOMPLET = "komplet"
STAN_OCZEKIWANIE = "oczekiwanie"
STAN_BRAKUJACE = "brakujace"
STAN_SPRAWY = "sprawy"
STAN_NIEZGODNY = "niezgodny"
STAN_ZGODNY = "zgodny"
STAN_ODMOWA = "odmowa"
STAN_KONIEC = "koniec"


@dataclass(frozen=True, slots=True)
class Pytanie:
    """Sprawa otwarta do odpowiedzi. `rodzaj` to nazwa `RodzajOdpowiedzi`: WYBOR, DATA albo KWOTA."""

    opis: str
    rodzaj: str
    wybory: tuple[str, ...]
    pole_wyboru: str
    pole_powodu: str


@dataclass(frozen=True, slots=True)
class EkranNoweKsiegi:
    stan: str
    zdanie: str
    adres_sprawdz: str = ""
    adres_sprawy: str = ""
    adres_stan: str = ""
    adres_dotychczasowy: str = ""
    # Przycisk „Otwórz dotychczasowy program” stoi przy brakach, odmowie i niezgodnym raporcie
    dotychczasowy: bool = False
    komunikat: Komunikat | None = None
    sprawy: tuple[Pytanie, ...] = ()
    sumy: tuple[Para, ...] = ()
    roznice: tuple[Para, ...] = ()
    zmiany: tuple[Para, ...] = ()


def podlacz_nowe_ksiegi(aplikacja: FastAPI) -> None:
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi", _ekran, methods=["GET"], name="firmy-nowe-ksiegi")
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi/stan", _stan, methods=["GET"], name="nowe-ksiegi-stan")
    aplikacja.add_api_route(
        "/firmy/{id}/nowe-ksiegi/sprawdz", _sprawdz, methods=["POST"], name="nowe-ksiegi-sprawdz"
    )
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi/sprawy", _sprawy, methods=["POST"], name="nowe-ksiegi-sprawy")


def podlacz_dotychczasowy(aplikacja: FastAPI, ust: UstawieniaStrony, zakoncz: Callable[[int], None]) -> None:
    # Kod 22 każe ramce otworzyć dotychczasowy program. Kopia i serwer go nie mają, więc trasy tam nie ma.
    if ust.tryb is not Tryb.LOKALNY:
        return

    def dotychczasowy(request: Request, id: str) -> Response:
        config = _config(request, id)
        stan = ustawienia_z_zadania(request).stan
        if stan is None:
            raise ValueError("Strona lokalna nie ma katalogu stanu, więc nie zapisze dalej.json.")
        zapisz_dalej(stan, config)
        e = EkranNoweKsiegi(
            stan=STAN_KONIEC,
            zdanie="",
            komunikat=Komunikat(
                ton=Ton.ZWYKLY,
                co_sie_stalo="Otwieram dotychczasowy program na tej firmie.",
                co_dalej="Zamknij to okno, gdy program się uruchomi.",
            ),
        )
        odpowiedz = _strona(request, 200, e)
        odpowiedz.background = BackgroundTask(zakoncz, KOD_DOTYCHCZASOWEGO)
        return odpowiedz

    aplikacja.add_api_route(
        "/firmy/{id}/nowe-ksiegi/dotychczasowy", dotychczasowy, methods=["POST"], name="nowe-ksiegi-dotychczasowy"
    )


def _ekran(request: Request, id: str) -> Response:
    config = _config(request, id)
    # Firma ZAGUBIONA ma ekran awaryjny, a nie ekran przeniesienia, i nie wolno jej pokazać starego pliku
    if stan_firmy(stara_baza_firmy(config)) is StanFirmy.ZAGUBIONA:
        return RedirectResponse(f"/firmy/{id}/awaria", status_code=303)
    return _strona(request, 200, _ekran_komplet(id))


def _stan(request: Request, id: str) -> Response:
    # Odpytywanie z ekranu „sprawdzanie trwa” idzie tą samą drogą co sprawdzenie, więc odpowiedź jest ta sama
    return _strona(request, 200, _wynik(request, id, ()))


def _sprawdz(request: Request, id: str) -> Response:
    return _strona(request, 200, _wynik(request, id, ()))


async def _sprawy(request: Request, id: str) -> Response:
    form = await request.form()
    return _strona(request, 200, _wynik(request, id, _wybory_z_formularza(form)))


def _wynik(request: Request, id: str, wybory: tuple[WyborSprawy, ...]) -> EkranNoweKsiegi:
    config = _config(request, id)
    sr = _srodowisko(request)
    wykonawca = Wykonawca(osoba=tozsamosc(request).osoba, wejscie=Wejscie.STRONA)
    try:
        raport = odczytaj(sr, config, wykonawca, SPRAWDZ, Sprawdz(wybory=wybory, podglad=True))
    except Odmowa as blad:
        opis = blad.opis()
        if opis.kod == KOD_PRACA_W_TOKU:
            return _ekran_oczekiwanie(id)
        return _ekran_odmowy(id, opis)
    return _ekran_raportu(id, raport)


def _strona(request: Request, status: int, e: EkranNoweKsiegi) -> Response:
    ust = ustawienia_z_zadania(request)
    # Przycisk dotychczasowego programu ma trasę tylko na tym komputerze, więc gdzie indziej go nie ma
    if ust.tryb is not Tryb.LOKALNY:
        e = replace(e, adres_dotychczasowy="", dotychczasowy=False)
    rama = zbuduj_rame(request, ust, None)
    return renderuj(SZABLON, status, rama, csrf_tokenu(request), e)


def _config(request: Request, firma_id: str) -> Path:
    # Adres niesie id firmy, ale zadanie idzie na firmę z sesji, więc inne id nie może wskazać cudzego configu
    if tozsamosc(request).firma_id != firma_id:
        raise Odmowa(
            kod="strona.firma_spoza_rejestru",
            komunikat="Ten ekran dotyczy innej firmy niż otwarta w programie.",
            co_dalej="Otwórz firmę z listy firm i wróć na ekran Nowe księgi.",
        )
    return config_zadania(request)


def _srodowisko(request: Request) -> Srodowisko:
    sr: object = request.app.state.srodowisko
    if not isinstance(sr, Srodowisko):
        raise ValueError("Fabryka strony nie zapisała środowiska w app.state.srodowisko.")
    return sr


def _wybory_z_formularza(pola: Mapping[str, object]) -> tuple[WyborSprawy, ...]:
    # Sprawa bez wyboru zostaje otwarta, więc pusta odpowiedź nie trafia do operacji
    wynik: list[WyborSprawy] = []
    for nazwa, wartosc in pola.items():
        if not nazwa.startswith(PREFIKS_WYBORU) or not isinstance(wartosc, str) or wartosc == "":
            continue
        powod = pola.get(PREFIKS_POWODU + nazwa[len(PREFIKS_WYBORU) :], "")
        wynik.append(
            WyborSprawy(
                sprawa=nazwa[len(PREFIKS_WYBORU) :],
                wybor=wartosc,
                powod=powod if isinstance(powod, str) else "",
            )
        )
    return tuple(wynik)


def _adres(firma_id: str, koncowka: str) -> str:
    return f"/firmy/{firma_id}/nowe-ksiegi{koncowka}"


def _ekran_komplet(firma_id: str) -> EkranNoweKsiegi:
    return EkranNoweKsiegi(
        stan=STAN_KOMPLET,
        zdanie="Sprawdzenie zbuduje nowe księgi z kopii starej bazy i pokaże raport. Stara baza się nie zmieni.",
        adres_sprawdz=_adres(firma_id, "/sprawdz"),
        adres_sprawy=_adres(firma_id, "/sprawy"),
        adres_stan=_adres(firma_id, "/stan"),
        adres_dotychczasowy=_adres(firma_id, "/dotychczasowy"),
    )


def _ekran_oczekiwanie(firma_id: str) -> EkranNoweKsiegi:
    return replace(
        _ekran_komplet(firma_id),
        stan=STAN_OCZEKIWANIE,
        zdanie="Sprawdzenie tej firmy trwa w innym procesie. Stan odświeża się sam.",
    )


def _ekran_odmowy(firma_id: str, opis: OpisOdmowy) -> EkranNoweKsiegi:
    return EkranNoweKsiegi(
        stan=STAN_ODMOWA,
        zdanie="Przeniesienie nie może ruszyć z tym stanem firmy.",
        adres_dotychczasowy=_adres(firma_id, "/dotychczasowy"),
        dotychczasowy=True,
        komunikat=komunikat_z_odmowy(opis),
    )


def _ekran_raportu(firma_id: str, raport: Raport) -> EkranNoweKsiegi:
    bazowy = _ekran_komplet(firma_id)
    if raport.brakujace_moduly:
        return replace(
            bazowy,
            stan=STAN_BRAKUJACE,
            zdanie="Nowe księgi: czekamy na " + ", ".join(raport.brakujace_moduly) + ".",
            dotychczasowy=True,
        )
    if raport.sprawy:
        return replace(
            bazowy,
            stan=STAN_SPRAWY,
            zdanie="Sprawdzenie ma sprawy bez odpowiedzi. Odpowiedz na nie i sprawdź ponownie.",
            sprawy=tuple(_pytanie(sprawa) for sprawa in raport.sprawy),
        )
    sumy = tuple(Para(etykieta=s.nazwa, wartosc=s.po, dawniej=s.przed) for s in raport.kontrole)
    zmiany = tuple(
        Para(etykieta=f"{z.modul}, {z.pole}", wartosc=f"okresów: {len(z.wyniki)}") for z in raport.zmiany
    )
    if raport.zgodny and not raport.odmowy:
        return replace(
            bazowy,
            stan=STAN_ZGODNY,
            zdanie="Raport zgodny: sumy przed i po są takie same.",
            sumy=sumy,
            zmiany=zmiany,
        )
    if raport.odmowy:
        komunikat = Komunikat(
            ton=Ton.BLAD, co_sie_stalo=raport.odmowy[0].opis, co_dalej=raport.odmowy[0].co_dalej
        )
    else:
        komunikat = Komunikat(
            ton=Ton.BLAD,
            co_sie_stalo="Raport nie zgadza się ze starą bazą. Nowe księgi nie zostały przełączone.",
            co_dalej="Otwórz dotychczasowy program, popraw dane i sprawdź ponownie.",
        )
    roznice = tuple(
        Para(etykieta=f"{r.tabela}, {r.klucz}, {r.kolumna}", wartosc=r.po, dawniej=r.przed)
        for tabela in raport.tabele
        for r in tabela.roznice
    )
    return replace(
        bazowy,
        stan=STAN_NIEZGODNY,
        zdanie="Sumy po przeniesieniu nie zgadzają się ze starą bazą.",
        adres_dotychczasowy=_adres(firma_id, "/dotychczasowy"),
        dotychczasowy=True,
        komunikat=komunikat,
        sumy=sumy,
        roznice=roznice,
        zmiany=zmiany,
    )


def _pytanie(sprawa: SprawaPrzeniesienia) -> Pytanie:
    return Pytanie(
        opis=sprawa.opis,
        rodzaj=sprawa.rodzaj.name,
        wybory=sprawa.wybory,
        pole_wyboru=PREFIKS_WYBORU + sprawa.sprawa,
        pole_powodu=PREFIKS_POWODU + sprawa.sprawa,
    )
