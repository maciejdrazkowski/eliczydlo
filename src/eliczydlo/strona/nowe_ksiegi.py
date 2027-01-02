"""Ekran „Nowe księgi”: sprawdzenie przeniesienia, raport i podgląd nowych ksiąg.

Ekran niczego nie przełącza ani nie przenosi. Sprawdzenie idzie przez operację `przeniesienie.sprawdz`, która
buduje nowe księgi z kopii starej bazy, a stara baza się nie zmienia. Strona nic nie liczy: stan ekranu wynika
z raportu zapisanego przez sprawdzenie albo z odmowy tej operacji.
"""

from __future__ import annotations

import secrets
import shlex
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.background import BackgroundTask
from starlette.responses import RedirectResponse, Response

from eliczydlo.operacje.blokada import zajmij, zwolnij
from eliczydlo.operacje.srodowisko import Srodowisko, stara_baza_firmy
from eliczydlo.operacje.wykonanie import odczytaj
from eliczydlo.przeniesienie.cel import SprawaPrzeniesienia, WyborSprawy
from eliczydlo.przeniesienie.operacje import SPRAWDZ, Sprawdz
from eliczydlo.przeniesienie.przelaczenie import (
    BLOKADA_SPRAWDZENIA,
    NAZWA_PODGLADU,
    NAZWA_RAPORTU,
    katalog_przeniesienia,
)
from eliczydlo.przeniesienie.raport import Raport
from eliczydlo.przeniesienie.zlecenie import CZYNNOSC_COFNIJ, CZYNNOSC_WYKONAJ, stan_po_zleceniu
from eliczydlo.silnik.baza import oczekujace_migracje, otworz
from eliczydlo.silnik.kodek import z_json
from eliczydlo.silnik.kontekst import Wejscie, Wykonawca
from eliczydlo.silnik.odmowa import Odmowa, OpisOdmowy
from eliczydlo.stan_firmy import StanFirmy, sciezka_nowej, stan_firmy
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
# Brak raportu albo podglądu znaczy, że sprawdzenia jeszcze nie było
KOD_BRAK_RAPORTU = "przeniesienie.raport_nieaktualny"
STAN_KOMPLET = "komplet"
STAN_OCZEKIWANIE = "oczekiwanie"
STAN_BRAKUJACE = "brakujace"
STAN_SPRAWY = "sprawy"
STAN_NIEZGODNY = "niezgodny"
STAN_ZGODNY = "zgodny"
STAN_ODMOWA = "odmowa"
STAN_PODGLAD = "podglad"
STAN_KONIEC = "koniec"
STAN_WYNIK = "wynik"
STAN_AKTUALIZACJA = "aktualizacja"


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
    adres_ekran: str = ""
    adres_sprawdz: str = ""
    adres_sprawy: str = ""
    adres_stan: str = ""
    adres_raport: str = ""
    adres_podglad: str = ""
    adres_zatwierdz: str = ""
    # Skrót raportu, na który użytkownik patrzy: zgoda na raport idzie po tym skrócie
    skrot: str = ""
    adres_dotychczasowy: str = ""
    # Przycisk „Otwórz dotychczasowy program” stoi przy brakach, odmowie i niezgodnym raporcie
    dotychczasowy: bool = False
    komunikat: Komunikat | None = None
    sprawy: tuple[Pytanie, ...] = ()
    sumy: tuple[Para, ...] = ()
    roznice: tuple[Para, ...] = ()
    zmiany: tuple[Para, ...] = ()
    # Tabele podglądu nowych ksiąg: nazwa i liczba wierszy, tylko do odczytu
    podglad: tuple[Para, ...] = ()
    # Przyciski po starcie: wynik poprzedniego zlecenia, aktualizacja bazy i polecenia dla administratora
    id_polecenia: str = ""
    adres_dalej: str = ""
    adres_otworz: str = ""
    adres_cofnij: str = ""
    adres_aktualizuj: str = ""
    migracje: tuple[str, ...] = ()
    polecenia: tuple[str, ...] = ()


def podlacz_nowe_ksiegi(aplikacja: FastAPI) -> None:
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi", _ekran, methods=["GET"], name="firmy-nowe-ksiegi")
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi/stan", _stan, methods=["GET"], name="nowe-ksiegi-stan")
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi/sprawdz", _sprawdz, methods=["POST"], name="nowe-ksiegi-sprawdz")
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi/sprawy", _sprawy, methods=["POST"], name="nowe-ksiegi-sprawy")
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi/raport", _raport, methods=["GET"], name="nowe-ksiegi-raport")
    aplikacja.add_api_route("/firmy/{id}/nowe-ksiegi/podglad", _podglad, methods=["GET"], name="nowe-ksiegi-podglad")
    # Podgląd jest tylko do odczytu, więc zapis na tym adresie odrzuca operacja 409, a nie cicho nic nie robi
    aplikacja.add_api_route(
        "/firmy/{id}/nowe-ksiegi/podglad", _podglad_zapis, methods=["POST"], name="nowe-ksiegi-podglad-zapis"
    )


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
    if (przekierowanie := _przekierowanie_zagubiona(config, id)) is not None:
        return przekierowanie
    # Wynik i zlecenie leżą w katalogu stanu okna, więc pokazuje je tylko strona lokalna, i tylko ich firmie
    ust = ustawienia_z_zadania(request)
    if ust.stan is not None:
        po = stan_po_zleceniu(ust.stan, config)
        if po.wynik is not None:
            return _strona(request, 200, _ekran_wyniku(id, po.wynik))
        if po.zlecenie_czeka:
            return _strona(request, 200, _ekran_przerwany(id, stan_firmy(stara_baza_firmy(config))))
    migracje = _migracje_do_zrobienia(stara_baza_firmy(config))
    if migracje:
        return _strona(request, 200, _ekran_aktualizacji(id, migracje))
    return _strona(request, 200, _ekran_komplet(id))


def _stan(request: Request, id: str) -> Response:
    # Odpytywanie co 2 s czyta stan zapisany przez sprawdzenie, a nie uruchamia je od nowa
    config = _config(request, id)
    if (przekierowanie := _przekierowanie_zagubiona(config, id)) is not None:
        return przekierowanie
    return _strona(request, 200, _ekran_zapisany(id, config))


def _sprawdz(request: Request, id: str) -> Response:
    return _strona(request, 200, _wynik(request, id, ()))


async def _sprawy(request: Request, id: str) -> Response:
    form = await request.form()
    return _strona(request, 200, _wynik(request, id, _wybory_z_formularza(form)))


def _raport(request: Request, id: str) -> Response:
    config = _config(request, id)
    if (przekierowanie := _przekierowanie_zagubiona(config, id)) is not None:
        return przekierowanie
    return _strona(request, 200, _ekran_raportu(id, _raport_zapisany(config)))


def _podglad(request: Request, id: str) -> Response:
    config = _config(request, id)
    if (przekierowanie := _przekierowanie_zagubiona(config, id)) is not None:
        return przekierowanie
    return _strona(request, 200, _ekran_podgladu(id, _tabele_podgladu(_plik_podgladu(config))))


def _podglad_zapis(request: Request, id: str) -> Response:
    raise Odmowa(
        kod="strona.tylko_odczyt",
        komunikat="Podgląd nowych ksiąg jest tylko do odczytu. Nic nie zapisano.",
        co_dalej="Wróć do ekranu Nowe księgi, żeby sprawdzić przeniesienie jeszcze raz.",
    )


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
    # Na serwerze nie ma przełączenia, więc administrator dostaje polecenia tekstem zamiast przycisku
    if ust.tryb is Tryb.SERWER and e.stan == STAN_ZGODNY and e.skrot:
        e = replace(e, polecenia=_polecenia_administratora(config_zadania(request), e.skrot))
    if ust.tryb is not Tryb.LOKALNY:
        e = replace(e, adres_zatwierdz="", adres_dotychczasowy="", dotychczasowy=False)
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


def _przekierowanie_zagubiona(config: Path, firma_id: str) -> Response | None:
    # Firma ZAGUBIONA ma ekran awaryjny, a nie ekran przeniesienia, i nie wolno jej pokazać starego pliku
    if stan_firmy(stara_baza_firmy(config)) is StanFirmy.ZAGUBIONA:
        return RedirectResponse(f"/firmy/{firma_id}/awaria", status_code=303)
    return None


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
        sprawa = nazwa[len(PREFIKS_WYBORU) :]
        powod = pola.get(PREFIKS_POWODU + sprawa, "")
        wynik.append(WyborSprawy(sprawa=sprawa, wybor=wartosc, powod=powod if isinstance(powod, str) else ""))
    return tuple(wynik)


def _raport_zapisany(config: Path) -> Raport:
    # Raport zapisuje sprawdzenie, a strona tylko go czyta, tak samo jak CLI
    katalog = katalog_przeniesienia(stara_baza_firmy(config))
    try:
        tekst = (katalog / NAZWA_RAPORTU).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise Odmowa(
            kod=KOD_BRAK_RAPORTU,
            komunikat="Nie ma raportu sprawdzenia tej firmy.",
            co_dalej="Uruchom sprawdzenie przeniesienia.",
        ) from None
    return z_json(Raport, tekst)


def _plik_podgladu(config: Path) -> Path:
    # Podgląd leży obok starej bazy, tam gdzie zostawia go sprawdzenie z podglądem
    return stara_baza_firmy(config).parent / NAZWA_PODGLADU


def _tabele_podgladu(plik: Path) -> tuple[Para, ...]:
    if not plik.is_file():
        raise Odmowa(
            kod=KOD_BRAK_RAPORTU,
            komunikat="Nie ma podglądu nowych ksiąg.",
            co_dalej="Uruchom sprawdzenie przeniesienia, które zostawia podgląd.",
        )
    # Połączenie tylko do odczytu: podgląd nie może się zmienić przez ten ekran
    conn = otworz(plik, tylko_odczyt=True)
    try:
        nazwy = tuple(
            str(wiersz[0])
            for wiersz in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        )
        return tuple(
            Para(etykieta=nazwa, wartosc=str(conn.execute(f"SELECT COUNT(*) FROM {_cytuj(nazwa)}").fetchone()[0]))
            for nazwa in nazwy
        )
    finally:
        conn.close()


def _cytuj(nazwa: str) -> str:
    # Nazwa tabeli z bazy idzie w cudzysłowie, a wewnętrzny cudzysłów podwaja się, jak przy każdym identyfikatorze SQL
    return '"' + nazwa.replace('"', '""') + '"'


def _sprawdzenie_trwa(config: Path) -> bool:
    stara = stara_baza_firmy(config)
    if not stara.is_file():
        # Bez starej bazy nie ma czego blokować, więc nie zakładam blokady
        return False
    # Blokadę zakłada i od razu zwalnia, bo tylko tak widać, czy inny proces trzyma sprawdzenie
    blokada = zajmij(stara, BLOKADA_SPRAWDZENIA)
    if blokada is None:
        return True
    zwolnij(blokada)
    return False


def _ekran_zapisany(firma_id: str, config: Path) -> EkranNoweKsiegi:
    if _sprawdzenie_trwa(config):
        return _ekran_oczekiwanie(firma_id)
    try:
        raport = _raport_zapisany(config)
    except Odmowa:
        return _ekran_komplet(firma_id)
    return _ekran_raportu(firma_id, raport)


def _adres(firma_id: str, koncowka: str) -> str:
    return f"/firmy/{firma_id}/nowe-ksiegi{koncowka}"


def _ekran_komplet(firma_id: str) -> EkranNoweKsiegi:
    return EkranNoweKsiegi(
        stan=STAN_KOMPLET,
        zdanie="Sprawdzenie zbuduje nowe księgi z kopii starej bazy i pokaże raport. Stara baza się nie zmieni.",
        adres_ekran=_adres(firma_id, ""),
        adres_sprawdz=_adres(firma_id, "/sprawdz"),
        adres_sprawy=_adres(firma_id, "/sprawy"),
        adres_stan=_adres(firma_id, "/stan"),
        adres_raport=_adres(firma_id, "/raport"),
        adres_podglad=_adres(firma_id, "/podglad"),
        adres_dotychczasowy=_adres(firma_id, "/dotychczasowy"),
    )


def _ekran_oczekiwanie(firma_id: str) -> EkranNoweKsiegi:
    return replace(
        _ekran_komplet(firma_id),
        stan=STAN_OCZEKIWANIE,
        zdanie="Sprawdzenie tej firmy trwa w innym procesie. Stan odświeża się sam.",
    )


def _ekran_podgladu(firma_id: str, tabele: tuple[Para, ...]) -> EkranNoweKsiegi:
    return replace(
        _ekran_komplet(firma_id),
        stan=STAN_PODGLAD,
        zdanie="Podgląd nowych ksiąg: tylko do odczytu. Stara baza się nie zmienia.",
        podglad=tabele,
    )


def _nowy_id() -> str:
    return secrets.token_hex(16)


def _migracje_do_zrobienia(stara: Path) -> tuple[str, ...]:
    # Nowa baza czeka na migracje, gdy po otwarciu tylko do odczytu brakuje którejś z nich
    nowa = sciezka_nowej(stara)
    if not nowa.is_file():
        return ()
    conn = otworz(nowa, tylko_odczyt=True)
    try:
        return oczekujace_migracje(conn)
    finally:
        conn.close()


def _ekran_wyniku(firma_id: str, wynik: Mapping[str, object]) -> EkranNoweKsiegi:
    # Wynik zapisuje ramka po zleceniu, a jego pierwsze pole mówi, która czynność go dała
    czynnosc = wynik.get("czynnosc")
    stan_wyniku = wynik.get("stan")
    dane = wynik.get("wynik")
    bazowy = EkranNoweKsiegi(
        stan=STAN_WYNIK,
        zdanie="",
        adres_dalej=_adres(firma_id, "/dalej"),
        id_polecenia=_nowy_id(),
    )
    if stan_wyniku == "wykonane" and czynnosc == CZYNNOSC_WYKONAJ:
        powtorzone = isinstance(dane, dict) and dane.get("powtorzone") is True
        return replace(
            bazowy,
            zdanie="Firma jest w nowych księgach.",
            komunikat=Komunikat(
                ton=Ton.ZWYKLY,
                co_sie_stalo=(
                    "Przełączenie było już wykonane wcześniej." if powtorzone else "Przełączenie się udało."
                ),
                co_dalej="Otwórz księgi. Cofnięcie wróci firmę do starego programu, dopóki stary plik się nie zmienił.",
            ),
            adres_otworz=f"/firmy/{firma_id}/otworz",
            adres_cofnij=_adres(firma_id, "/cofnij"),
        )
    if stan_wyniku == "wykonane" and czynnosc == CZYNNOSC_COFNIJ:
        odsunieta = dane.get("odsunieta") if isinstance(dane, dict) else None
        zdanie_pliku = f"Nowe księgi odsunięte do pliku {odsunieta}." if isinstance(odsunieta, str) else ""
        return replace(
            bazowy,
            zdanie="Firma wróciła do starego programu.",
            komunikat=Komunikat(
                ton=Ton.ZWYKLY, co_sie_stalo=zdanie_pliku or "Nowe księgi odsunięte.", co_dalej="Wróć do listy firm."
            ),
        )
    odmowa = wynik.get("odmowa")
    if stan_wyniku == "odmowa" and isinstance(odmowa, list) and odmowa and isinstance(odmowa[0], dict):
        pierwsza = odmowa[0]
        return replace(
            bazowy,
            zdanie="Zlecenie ksiąg nie zostało wykonane.",
            komunikat=Komunikat(
                ton=Ton.BLAD,
                co_sie_stalo=str(pierwsza.get("komunikat", "")) or "Zlecenie ksiąg nie zostało wykonane.",
                co_dalej=str(pierwsza.get("co_dalej", "")) or "Sprawdź stan firmy na liście firm.",
            ),
        )
    return replace(
        bazowy,
        zdanie="Nie wiadomo, czy przełączenie się udało.",
        komunikat=Komunikat(
            ton=Ton.BLAD,
            co_sie_stalo="Program nie potwierdził wyniku przełączenia.",
            co_dalej="Sprawdź stan firmy na liście firm, zanim zaczniesz pracę.",
        ),
    )


def _ekran_przerwany(firma_id: str, stan: StanFirmy) -> EkranNoweKsiegi:
    # Zlecenie bez wyniku znaczy, że ramka nie dokończyła przełączenia. Nic nie uruchamia go samo, więc trzeba je
    # zatwierdzić ponownie od sprawdzenia.
    opisy = {
        StanFirmy.STARA: "firma jest w starym programie",
        StanFirmy.NOWA: "firma jest w nowych księgach",
        StanFirmy.BRAK: "firma nie ma starego pliku bazy",
    }
    return replace(
        _ekran_komplet(firma_id),
        komunikat=Komunikat(
            ton=Ton.BLAD,
            co_sie_stalo="Przełączanie zostało przerwane.",
            co_dalej=f"Bieżący stan firmy: {opisy.get(stan, 'stan nieznany')}. Sprawdź przeniesienie i zatwierdź raport jeszcze raz.",
        ),
    )


def _ekran_aktualizacji(firma_id: str, migracje: tuple[str, ...]) -> EkranNoweKsiegi:
    return EkranNoweKsiegi(
        stan=STAN_AKTUALIZACJA,
        zdanie="Nowa baza firmy czeka na migracje. Przed otwarciem ksiąg zrób kopię i zaktualizuj bazę.",
        adres_ekran=_adres(firma_id, ""),
        adres_aktualizuj=_adres(firma_id, "/aktualizuj"),
        id_polecenia=_nowy_id(),
        migracje=migracje,
    )


def _polecenia_administratora(config: Path, skrot: str) -> tuple[str, ...]:
    # Serwer nie ma przełączenia z przeglądarki. Polecenia idą do wiersza poleceń, gdzie admin potwierdzi podgląd TAK
    cfg = shlex.quote(str(config))
    return (
        f"eliczydlo przeniesienie zatwierdz --config {cfg} --skrot {skrot} --id-polecenia {_nowy_id()}",
        f"eliczydlo przeniesienie wykonaj --config {cfg} --skrot-raportu {skrot} --id-polecenia {_nowy_id()}",
    )


def _ekran_odmowy(firma_id: str, opis: OpisOdmowy) -> EkranNoweKsiegi:
    return EkranNoweKsiegi(
        stan=STAN_ODMOWA,
        zdanie="Przeniesienie nie może ruszyć z tym stanem firmy.",
        adres_ekran=_adres(firma_id, ""),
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
            adres_zatwierdz=_adres(firma_id, "/zatwierdz"),
            # Ponowne wysłanie zgody z tym samym id daje zapisany wynik, a nie drugie zatwierdzenie
            id_polecenia=_nowy_id(),
            skrot=raport.skrot,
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
